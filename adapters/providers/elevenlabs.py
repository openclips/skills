"""ElevenLabs provider adapter for the platform core: voice TTS, composed music beds, and Scribe v2 ASR.

Stands on the core's one HTTP boundary (`adapters/network.py`) and credentials (`adapters/env.py`),
so a test that closes that boundary closes this adapter too. Every paid request is sent once and
never retried blindly when billing status is ambiguous.

Supported job kinds (declared in `config/models.yaml` under `does`):
- `voice`:  Text-to-speech (`/v1/text-to-speech/{voice_id}`) -> 48 kHz mono WAV.
- `music`:  Instrumental composition plan (`/v1/music?output_format=mp3_48000_192`) -> MP3.
- `speech`: Word-level speech-to-text (`/v1/speech-to-text`, Scribe v2) -> JSON transcript
            `{text, words: [{word, start, end}], language, pace}`.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import re
import unicodedata
from pathlib import Path

from adapters import audio as audio_adapter, env, network, personal
from adapters.providers import PreSendError, Refused, format_host_error, is_pre_send_network_error, said_no

API = "https://api.elevenlabs.io/v1"
KEY = "ELEVENLABS_API_KEY"

MUSIC_URL = f"{API}/music?output_format=mp3_48000_192"
SPEECH_URL = f"{API}/speech-to-text"
SPARE_S = 5.0
CHUNK_MS = (3000, 120000)

ENERGY_MAP = {"conclusion": "lift", "offer": "lift", "cta": "close", "end": "close", "outro": "close"}
SECTION_TAG = {"open": "[Intro]", "groove": "[Verse]", "lift": "[Chorus]", "close": "[Outro]"}
DEFAULT_ENERGY_STYLES = {
    "open": ["sparse atmospheric intro", "clean rhythmic pulse", "room for voice"],
    "groove": ["steady modern groove", "warm bassline", "clean percussive pocket"],
    "lift": ["uplifting forward momentum", "bright harmonic lift", "confident energy"],
    "close": ["clean resolving outro", "gentle decay", "satisfying final chord"],
    "avoid": ["vocals", "singing", "lyrics", "spoken words", "harsh distortion"],
}

# Clear refusal HTTP statuses when accompanied by ElevenLabs' own JSON error payload
# (`{"detail": ...}` or `{"error": ...}`). 5xx, 408/409, and proxy HTML pages are never clear noes.
CLEAR_NO = {
    400: "the request is refused by ElevenLabs",
    401: "the ElevenLabs API key is not accepted",
    403: "the account may not use this ElevenLabs endpoint or model",
    404: "no such ElevenLabs model or voice id",
    422: "the request parameters failed ElevenLabs validation",
    429: "rate limit or ElevenLabs credit quota reached",
}


def _eleven_said_no(status: int, body: str) -> bool:
    """True when status is in `CLEAR_NO` and body is ElevenLabs' own JSON error object."""
    if said_no(status, body, CLEAR_NO):
        return True
    if status not in CLEAR_NO:
        return False
    try:
        parsed = json.loads(body)
    except ValueError:
        return False
    if not isinstance(parsed, dict):
        return False
    detail = parsed.get("detail")
    if isinstance(detail, str) and detail.strip():
        return True
    if isinstance(detail, dict) and bool(detail.get("status") or detail.get("message") or detail.get("code")):
        return True
    return False


def _kind(record: dict, job: dict | None = None) -> str:
    if job and isinstance(job.get("kind"), str):
        return job["kind"]
    does = record.get("does") or ()
    for candidate in ("voice", "music", "speech"):
        if candidate in does:
            return candidate
    if "usd_per_hour" in record:
        return "speech"
    if "usd_per_minute" in record:
        return "music"
    return "voice"


def _resolve_voice_id(record: dict, requested: str | None) -> str:
    voices = record.get("voices") or {}
    raw = str(requested or "").strip()
    if not raw:
        return str(voices.get("male") or next(iter(voices.values()), ""))
    if raw.lower() in voices:
        return str(voices[raw.lower()])
    return raw


_NEGATIVE_CLAUSE_RE = re.compile(
    r"^(?:no|without|avoid|zero|never|exclude|skip)\s+(.+)$",
    re.IGNORECASE,
)
_DRUMLESS_TRIGGERS = ("drum", "drums", "percussion", "beat", "beats", "groove", "hi-hat", "snare", "kick")
_RHYTHMIC_DEFAULT_TAGS = frozenset({
    "clean rhythmic pulse",
    "steady modern groove",
    "clean percussive pocket",
    "balanced engaging groove",
    "energetic punchy drive",
})


def _split_music_clauses(text: str) -> tuple[list[str], list[str]]:
    """Split prose music direction into `(positive_styles, negative_styles)`.

    Routes clauses starting with `no ...`, `without ...`, `avoid ...`, `zero ...`, `never ...`,
    or `exclude ...` strictly into `negative_styles` so directives like `"No drums, no vocals"`
    never contaminate `positive_styles`.
    """
    pos: list[str] = []
    neg: list[str] = []
    for raw in re.split(r"[,;.]", str(text or "")):
        clause = raw.strip()
        if not clause:
            continue
        m = _NEGATIVE_CLAUSE_RE.match(clause)
        if m:
            item = m.group(1).strip()
            if item and item.lower() not in {x.lower() for x in neg}:
                neg.append(item)
        else:
            if clause.lower() not in {x.lower() for x in pos}:
                pos.append(clause)
    return pos, neg


def _delivery_voice_settings(delivery: str | None, speed: float | None, *, model_id: str | None = None) -> dict:
    """Translate `delivery` direction and `speed` into natural, expressive ElevenLabs `voice_settings`.

    Keeps stability in the human-expressive band (`0.32–0.44`) with moderate-to-rich `style`
    (`0.28–0.48`) and `use_speaker_boost: True` so reads stay rich and lifelike instead of flat.
    For `eleven_v3`, snaps `stability` to ElevenLabs v3's discrete `{0.0, 0.5, 1.0}` TTD scale.
    """
    settings: dict = {}
    if speed is not None and abs(float(speed) - 1.0) > 1e-4:
        settings["speed"] = round(float(speed), 3)
    raw = str(delivery or "").strip().lower()
    is_v3 = str(model_id or "").strip().lower() == "eleven_v3"
    if raw:
        if any(tok in raw for tok in ("cinematic", "emotional", "dramatic", "luxury", "poetic", "expressive", "storytelling")):
            if is_v3:
                settings.update({"stability": 0.0})
            else:
                settings.update({"stability": 0.32, "similarity_boost": 0.78, "style": 0.48, "use_speaker_boost": True})
        elif any(tok in raw for tok in ("energetic", "enthusiastic", "punchy", "excited", "fast", "upbeat", "hype", "bold")):
            if is_v3:
                settings.update({"stability": 0.0})
            else:
                settings.update({"stability": 0.35, "similarity_boost": 0.76, "style": 0.40, "use_speaker_boost": True})
        elif any(tok in raw for tok in ("calm", "measured", "authoritative", "documentary", "whisper", "intimate", "solemn", "serious")):
            if is_v3:
                settings.update({"stability": 0.5})
            else:
                settings.update({"stability": 0.44, "similarity_boost": 0.76, "style": 0.28, "use_speaker_boost": True})
        elif any(tok in raw for tok in ("warm", "conversational", "friendly", "natural", "casual", "relaxed")):
            if is_v3:
                settings.update({"stability": 0.5})
            else:
                settings.update({"stability": 0.39, "similarity_boost": 0.75, "style": 0.34, "use_speaker_boost": True})
        else:
            if is_v3:
                settings.update({"stability": 0.5})
            else:
                settings.update({"stability": 0.41, "similarity_boost": 0.76, "style": 0.30, "use_speaker_boost": True})
    return settings


def _build_music_sections(prompt: str, seconds: float, *, energy: str | None = None, sections: list[dict] | None = None) -> list[dict]:
    """Build ElevenLabs Music composition chunks from prompt text and optional film sections.

    - Supports explicit multi-line `shared \\n open: ... \\n groove: ... \\n avoid: ...` syntax.
    - Routes prose negative directives (`no drums`, `no vocals`, `without risers`, `avoid ...`)
      into `negative_styles` instead of `positive_styles`.
    - Suppresses conflicting rhythmic/groove default tags whenever `negative_styles` forbids
      drums/percussion/beats/groove.
    - Adds `SPARE_S` (5 s) tail to the final section so generated tracks never cut short.
    """
    lines = [ln for ln in (x.strip() for x in str(prompt or "").strip().splitlines()) if ln]
    shared: list[str] = []
    styles = {k: list(v) for k, v in DEFAULT_ENERGY_STYLES.items()}
    explicit_bands: set[str] = set()

    if lines:
        p0, n0 = _split_music_clauses(lines[0])
        shared.extend(p0)
        for neg in n0:
            if neg.lower() not in {x.lower() for x in styles["avoid"]}:
                styles["avoid"].append(neg)
        for ln in lines[1:]:
            if ":" in ln:
                key, val = ln.split(":", 1)
                k_low = key.strip().lower()
                if k_low == "avoid":
                    parsed = [s.strip() for s in re.split(r"[,;.]", val) if s.strip()]
                    if parsed:
                        styles["avoid"] = list(dict.fromkeys([*styles["avoid"], *parsed]))
                else:
                    p_ln, n_ln = _split_music_clauses(val)
                    if k_low and p_ln:
                        styles[k_low] = p_ln
                        explicit_bands.add(k_low)
                    for neg in n_ln:
                        if neg.lower() not in {x.lower() for x in styles["avoid"]}:
                            styles["avoid"].append(neg)
            else:
                p_ln, n_ln = _split_music_clauses(ln)
                shared.extend(p_ln)
                for neg in n_ln:
                    if neg.lower() not in {x.lower() for x in styles["avoid"]}:
                        styles["avoid"].append(neg)
    if not shared:
        shared = ["modern editorial instrumental underscore"]

    avoid_blob = " ".join(styles.get("avoid") or ()).lower()
    forbids_drums = any(tok in avoid_blob for tok in _DRUMLESS_TRIGGERS)

    if energy in ("low", "medium", "high"):
        energy_tag = {
            "low": "subtle restrained dynamics",
            "medium": "balanced engaging groove" if not forbids_drums else "balanced warm momentum",
            "high": "energetic punchy drive" if not forbids_drums else "bright urgent momentum",
        }[energy]
        if energy_tag not in shared:
            shared.append(energy_tag)

    parts: list[tuple[str, float]] = []
    for entry in sections or ():
        if isinstance(entry, dict) and entry.get("part") and float(entry.get("seconds") or 0) > 0:
            parts.append((str(entry["part"]).strip().lower(), float(entry["seconds"])))
    if not parts:
        total = max(3.0, float(seconds or 15.0))
        if total <= 12.0:
            parts = [("open", total)]
        else:
            hook_s = round(min(4.0, total * 0.2), 2)
            outro_s = round(min(4.0, total * 0.2), 2)
            body_s = max(3.0, round(total - hook_s - outro_s, 2))
            parts = [("open", hook_s), ("body", body_s), ("cta", outro_s)]

    runs: list[list] = []
    for idx, (part_name, sec) in enumerate(parts):
        band = "open" if idx == 0 else ENERGY_MAP.get(part_name, "groove")
        ms = max(1000, round(sec * 1000))
        if runs and runs[-1][0] == band:
            runs[-1][1] += ms
        else:
            runs.append([band, ms])

    runs[-1][1] += round(SPARE_S * 1000)
    while len(runs) > 1:
        short = next((idx for idx, r in enumerate(runs) if r[1] < CHUNK_MS[0]), None)
        if short is None:
            break
        ms = runs.pop(short)[1]
        runs[max(0, short - 1)][1] += ms
    if runs and runs[0][1] < CHUNK_MS[0]:
        runs[0][1] = CHUNK_MS[0]

    chunks: list[dict] = []
    for band, ms in runs:
        band_styles = list(styles.get(band, styles["groove"]))
        if forbids_drums and band not in explicit_bands:
            band_styles = [tag for tag in band_styles if tag.lower() not in _RHYTHMIC_DEFAULT_TAGS]
        n = max(1, -(-ms // CHUNK_MS[1]))
        base_ms = ms // n
        for k in range(n):
            dur_ms = base_ms + (ms % n if k == n - 1 else 0)
            chunks.append({
                "text": SECTION_TAG.get(band, "[Verse]"),
                "duration_ms": dur_ms,
                "positive_styles": [*shared, *band_styles],
                "negative_styles": list(styles.get("avoid", DEFAULT_ENERGY_STYLES["avoid"])),
            })
    return chunks


def _bare_word(word: str) -> str:
    """Strip leading/trailing Unicode punctuation while keeping internal apostrophes/hyphens."""
    i, j = 0, len(word)
    while i < j and unicodedata.category(word[i]).startswith("P"):
        i += 1
    while j > i and unicodedata.category(word[j - 1]).startswith("P"):
        j -= 1
    return word[i:j]


def _pace_stats(words: list[dict]) -> dict:
    if not words:
        return {
            "words": 0,
            "first_word_s": None,
            "last_word_s": None,
            "wpm": 0.0,
            "longest_pause_s": 0.0,
            "longest_pause_at": None,
        }
    span = words[-1]["end"] - words[0]["start"]
    gaps = [(b["start"] - a["end"], a["end"]) for a, b in zip(words, words[1:])]
    gap, at = max(gaps, default=(0.0, None))
    return {
        "words": len(words),
        "first_word_s": round(words[0]["start"], 3),
        "last_word_s": round(words[-1]["end"], 3),
        "wpm": round(len(words) / span * 60.0, 1) if span > 0 else 0.0,
        "longest_pause_s": round(max(gap, 0.0), 3),
        "longest_pause_at": round(at, 3) if at is not None else None,
    }


def _stage_bytes(folder: Path, blob: bytes, suffix: str) -> dict:
    digest = hashlib.sha256(blob).hexdigest()
    stage_dir = folder / ".audio_stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    path = stage_dir / f"{digest[:24]}{suffix}"
    path.write_bytes(blob)
    return {"staged": str(path), "sha256": digest, "bytes": len(blob)}


def _pop_staged(handle: dict) -> bytes:
    staged = Path(handle["staged"])
    blob = staged.read_bytes()
    if hashlib.sha256(blob).hexdigest() != handle["sha256"]:
        raise RuntimeError("staged audio bytes do not match their recorded checksum")
    return blob


def _cleanup_staged(handle: dict) -> None:
    staged = Path(handle["staged"])
    try:
        staged.unlink(missing_ok=True)
        parent = staged.parent
        if parent.name == ".audio_stage" and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass


def prepare(record: dict, job: dict) -> dict:
    """Build the deterministic request payload for `voice`, `music`, or `speech`."""
    kind = _kind(record, job)
    api_id = record.get("api_id", record["name"])
    if kind == "voice":
        params = record.get("params") or {}
        req = {
            "kind": "voice",
            "model": api_id,
            "voice_id": _resolve_voice_id(record, job.get("voice_id")),
            "text": str(job.get("prompt") or ""),
            "language": str(job.get("language") or "en"),
            "speed": float(job.get("speed") if job.get("speed") is not None else params.get("speed", 1.0)),
        }
        if job.get("delivery"):
            req["delivery"] = str(job["delivery"])
        return req
    if kind == "music":
        seconds = float(job.get("seconds") or 15.0)
        chunks = _build_music_sections(
            str(job.get("prompt") or ""),
            seconds,
            energy=job.get("energy"),
            sections=job.get("sections"),
        )
        return {
            "kind": "music",
            "model": api_id,
            "prompt": str(job.get("prompt") or ""),
            "seconds": seconds,
            "sections": chunks,
        }
    if kind == "speech":
        audio_ref = job.get("audio")
        ref = {"file": audio_ref["file"], "sha256": audio_ref["sha256"]} if isinstance(audio_ref, dict) else None
        req = {
            "kind": "speech",
            "model": api_id,
            "audio": ref,
            "seconds": float(job.get("seconds") or 60.0),
        }
        if job.get("language"):
            req["language"] = str(job["language"])
        return req
    raise ValueError(f"unsupported ElevenLabs job kind: {kind}")


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """Return list estimate or metered cost in USD (never understated)."""
    read = str(record["price_read"])
    kind = request.get("kind") or _kind(record)
    if kind == "voice":
        chars = int(usage["chars"]) if usage and usage.get("chars") is not None else len(str(request.get("text") or ""))
        usd = math.ceil((chars / 1000.0) * float(record["usd_per_1k_chars"]) * 10_000) / 10_000
        return {"usd": usd, "basis": "metered" if usage else "list", "read": read}
    if kind == "music":
        if usage and usage.get("seconds") is not None:
            secs = float(usage["seconds"])
            basis = "metered"
        else:
            secs = sum(float(c["duration_ms"]) for c in (request.get("sections") or ())) / 1000.0
            basis = "list"
        usd = math.ceil((secs / 60.0) * float(record["usd_per_minute"]) * 10_000) / 10_000
        return {"usd": usd, "basis": basis, "read": read}
    if kind == "speech":
        secs = float(usage["seconds"]) if usage and usage.get("seconds") is not None else float(request.get("seconds") or 60.0)
        usd = math.ceil((secs / 3600.0) * float(record["usd_per_hour"]) * 10_000) / 10_000
        return {"usd": usd, "basis": "metered" if usage else "list", "read": read}
    raise ValueError(f"unsupported ElevenLabs job kind: {kind}")


def submit(record: dict, request: dict, folder: Path) -> dict:
    """Send one paid request to ElevenLabs and return a handle for `collect`."""
    kind = request.get("kind") or _kind(record)
    try:
        key = env.require(KEY)
    except (OSError, RuntimeError, ValueError) as e:
        raise Refused(str(e)) from None

    if kind == "voice":
        voice_id = request.get("voice_id")
        if not voice_id:
            raise Refused("voice_id is required for ElevenLabs text-to-speech")
        # A voice that ElevenLabs switched off is read by the one that replaced it. The id is changed here, on its way out: a
        # request that was approved before, and the take that it made, stay what they are.
        voice_id = (record.get("voice_replacements") or {}).get(voice_id, voice_id)
        out_fmt = str((record.get("params") or {}).get("output_format") or "mp3_44100_192")
        payload: dict = {
            "text": request["text"],
            "model_id": request["model"],
            "language_code": request["language"],
        }
        v_settings = _delivery_voice_settings(request.get("delivery"), request.get("speed"), model_id=request.get("model"))
        if v_settings:
            payload["voice_settings"] = v_settings
        body_bytes = json.dumps(payload).encode("utf-8")
        url = f"{API}/text-to-speech/{voice_id}?output_format={out_fmt}"
        status, _, body = network.request(
            "POST",
            url,
            data=body_bytes,
            headers={"xi-api-key": key, "Content-Type": "application/json"},
            timeout=300,
        )
        # Graceful tier fallback when an account's ElevenLabs subscription does not permit 192 kbps / PCM
        if status == 403 and out_fmt != "mp3_44100_128" and "output_format_not_allowed" in body.decode(errors="replace"):
            out_fmt = "mp3_44100_128"
            url = f"{API}/text-to-speech/{voice_id}?output_format={out_fmt}"
            status, _, body = network.request(
                "POST",
                url,
                data=body_bytes,
                headers={"xi-api-key": key, "Content-Type": "application/json"},
                timeout=300,
            )
        if not 200 <= status < 300:
            text_err = body.decode(errors="replace")
            if _eleven_said_no(status, text_err):
                raise Refused(f"HTTP {status} from {url}: {text_err[:400]}")
            raise network.HttpError(status, url, text_err)
        if body[:4] == b"RIFF" and body[8:12] == b"WAVE":
            fmt = "wav"
        elif out_fmt.startswith("pcm_"):
            fmt = out_fmt
        else:
            fmt = "mp3"
        staged = _stage_bytes(folder, body, f".{fmt}")
        return {"kind": "voice", "format": fmt, "chars": len(request["text"]), **staged}

    if kind == "music":
        payload = {
            "model_id": request["model"],
            "composition_plan": {"chunks": request["sections"]},
        }
        body: bytes = b""
        status = 0
        try:
            status, _, body = network.request(
                "POST",
                MUSIC_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"xi-api-key": key, "Content-Type": "application/json"},
                timeout=600,
            )
        except http.client.IncompleteRead as inc:
            # MP3 is frame-based; when >= 90% of a generated music response already arrived
            # before the final socket close (e.g. 835303/841004 bytes), recover the valid MP3 frames
            # instead of discarding them and forcing a duplicate paid generation.
            partial = bytes(getattr(inc, "partial", b"") or b"")
            expected = getattr(inc, "expected", None)
            total_expected = (len(partial) + int(expected)) if isinstance(expected, int) and expected > 0 else 0
            ratio = (len(partial) / total_expected) if total_expected > 0 else 1.0
            looks_mp3 = len(partial) >= 4096 and (
                partial[:3] == b"ID3" or (partial[0] == 0xFF and (partial[1] & 0xE0) == 0xE0)
            )
            if looks_mp3 and ratio >= 0.90:
                status, body = 200, partial
            else:
                raise
        except Exception as e:
            if is_pre_send_network_error(e):
                raise PreSendError(format_host_error(MUSIC_URL, e, stage="music submit")) from None
            raise
        if not 200 <= status < 300:
            text_err = body.decode(errors="replace")
            if _eleven_said_no(status, text_err):
                raise Refused(f"HTTP {status} from {MUSIC_URL}: {text_err[:400]}")
            raise network.HttpError(status, MUSIC_URL, text_err)
        staged = _stage_bytes(folder, body, ".mp3")
        secs = sum(float(c["duration_ms"]) for c in request["sections"]) / 1000.0
        return {"kind": "music", "seconds": round(secs, 3), **staged}

    if kind == "speech":
        audio_ref = request.get("audio")
        if not isinstance(audio_ref, dict) or not audio_ref.get("file"):
            raise Refused("speech transcription requires a resolved workspace audio file")
        try:
            src_path = folder / audio_ref["file"]
            raw_bytes = src_path.read_bytes()
            if hashlib.sha256(raw_bytes).hexdigest() != audio_ref["sha256"]:
                raise ValueError(f"{audio_ref['file']} changed after its estimate was approved")
            fields = {
                "model_id": request["model"],
                "tag_audio_events": "true",
                "timestamps_granularity": "word",
            }
            if request.get("language"):
                fields["language_code"] = request["language"]
            sound, ending = personal.clip(src_path, raw_bytes, sound_only=True)
            body, ctype = network.multipart(fields, {"file": (personal.plain_name(ending, sound=True), sound)})
        except (OSError, ValueError) as e:
            raise Refused(str(e)) from None

        try:
            got = network.call(
                "POST",
                SPEECH_URL,
                data=body,
                timeout=900,
                headers={"xi-api-key": key, "Content-Type": ctype},
            )
        except network.HttpError as e:
            if _eleven_said_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise

        tokens = got.get("words") or []
        said = [t for t in tokens if t.get("type") == "word"]
        words = [
            {"word": w, "start": round(float(t["start"]), 3), "end": round(float(t["end"]), 3)}
            for t in said
            if (w := _bare_word(str(t.get("text") or "")))
        ]
        full_text = re.sub(
            r"\s+",
            " ",
            "".join(str(t.get("text") or "") for t in tokens if t.get("type") in ("word", "spacing")),
        ).strip()
        transcript = {
            "text": full_text,
            "words": words,
            "language": got.get("language_code") or request.get("language"),
            "pace": _pace_stats(words),
        }
        measured_s = (
            audio_adapter.probe_duration(src_path)
            or (words[-1]["end"] if words else None)
            or float(request.get("seconds") or 0.0)
        )
        return {"kind": "speech", "transcript": transcript, "usage": {"seconds": round(float(measured_s), 3)}}

    raise Refused(f"unsupported ElevenLabs job kind: {kind}")


def collect(record: dict, handle: dict, dest: Path) -> dict:
    """Materialize the finished audio/transcript file at `dest`."""
    kind = handle.get("kind") or _kind(record)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if kind == "speech":
        dest.write_text(json.dumps(handle["transcript"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"state": "done", "usage": handle.get("usage")}

    if kind == "music":
        blob = _pop_staged(handle)
        dest.write_bytes(blob)
        _cleanup_staged(handle)
        return {"state": "done", "usage": {"seconds": handle.get("seconds")}}

    if kind == "voice":
        blob = _pop_staged(handle)
        fmt = str(handle.get("format") or "")
        if blob[:4] == b"RIFF" and blob[8:12] == b"WAVE":
            dest.write_bytes(blob)
        elif fmt.startswith("pcm_"):
            import wave as _wave
            raw_sr = int(fmt.split("_", 1)[1]) if fmt.split("_", 1)[1].isdigit() else audio_adapter.SR
            pcm_bytes = blob[:-1] if len(blob) % 2 else blob
            if raw_sr == audio_adapter.SR:
                with _wave.open(str(dest), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(audio_adapter.SR)
                    w.writeframes(pcm_bytes)
            else:
                tmp_src = dest.with_suffix(".src.wav")
                with _wave.open(str(tmp_src), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(raw_sr)
                    w.writeframes(pcm_bytes)
                try:
                    audio_adapter.transcode_wav(tmp_src, dest, channels=1)
                finally:
                    tmp_src.unlink(missing_ok=True)
        else:
            tmp_src = dest.with_suffix(".src.mp3")
            tmp_src.write_bytes(blob)
            try:
                audio_adapter.transcode_wav(tmp_src, dest, channels=1)
            finally:
                tmp_src.unlink(missing_ok=True)
        _cleanup_staged(handle)
        return {"state": "done", "usage": {"chars": handle.get("chars")}}

    return {"state": "failed", "error": f"unknown ElevenLabs handle kind: {kind}"}
