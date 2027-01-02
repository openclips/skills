"""Comprehensive tests for the native v2 Audio Pipeline:
1. Level-0 WAV/MP3 byte container validation and duration measurement (`core/media.py`).
2. ElevenLabs (`voice`, `music`, `speech`/Scribe v2) and Google Gemini TTS (`voice`) provider
   adapters over mocked `adapters.network` (zero live sockets).
3. Core plan validation, consent enforcement, job ordering, and Money Gate execution for
   `voice` + `music` + `speech (ref)` items (including `leaves` disclosure and manifest seconds).
4. Real DSP `adapters/audio.py:build_mixdown`: voice clean + beat-drop alignment + speech ducking
   + two-pass EBU R128 `-14 LUFS` mastering verified against real FFmpeg measurements.
5. Full v2 E2E pipelines:
   - 9:16 `short-edit` with `voice` + `music` + `speech` -> auto-hydrated ASR captions ->
     automatic `-14 LUFS` mixdown -> `video_verify` loudness + voice-over-bed balance check.
   - 16:9 3-chapter `long-episode` with continuous episode voice + music + ASR transcript ->
     per-chapter rebased ASR captions -> continuous episode-wide mixdown + `mux_audio`.
"""
from __future__ import annotations

import base64
import io
import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from adapters import audio as audio_adapter, face, network, video_engine
from adapters.providers import Refused, elevenlabs, google
from core import chapters, data, files, media, timeline, tools
from tests import corekit
from tests.corekit import mp4, png


# --- Helpers -------------------------------------------------------------------------------------


def make_wav_bytes(
    seconds: float = 2.0,
    *,
    sr: int = 48000,
    channels: int = 1,
    freq: float = 220.0,
    amp: float = 0.25,
) -> bytes:
    """Create a real valid 16-bit PCM WAV file in memory."""
    n = max(1, int(round(seconds * sr)))
    t = np.arange(n, dtype=np.float64) / sr
    tone = amp * np.sin(2.0 * math.pi * freq * t)
    pcm16 = (np.clip(tone, -1.0, 1.0) * 32767.0).astype("<i2")
    if channels == 2:
        pcm16 = np.column_stack([pcm16, pcm16]).ravel()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16.tobytes())
    return buf.getvalue()


def make_mp3_bytes(seconds: float = 4.0, *, bitrate_kbps: int = 128, with_id3: bool = True) -> bytes:
    """Create valid MPEG1 Layer III header + payload bytes sized for `seconds` at `bitrate_kbps`."""
    # Header: 0xFF 0xFB (MPEG1, Layer III, no CRC), bitrate idx 9 (128 kbps), sr idx 0 (44100 Hz)
    br_idx = {128: 9, 192: 11}.get(bitrate_kbps, 9)
    frame_hdr = bytes([0xFF, 0xFB, (br_idx << 4) | 0x00, 0x00])
    total_audio_bytes = max(64, int(round(seconds * bitrate_kbps * 1000 / 8)))
    body = frame_hdr + b"\x00" * (total_audio_bytes - len(frame_hdr))
    if not with_id3:
        return body
    # Minimal 10-byte ID3v2.3 header with size=0
    return b"ID3\x03\x00\x00\x00\x00\x00\x00" + body


def _make_speech_wave(path: Path, seconds: float = 6.0) -> Path:
    """Synthesize a speech-like WAV (alternating active bursts and quiet pauses)."""
    sr = audio_adapter.SR
    n = int(round(seconds * sr))
    t = np.arange(n, dtype=np.float64) / sr
    sig = np.zeros(n, dtype=np.float64)
    # Active speech windows: [0.4..2.0], [2.6..4.2], [4.6..5.6]
    for a, b in ((0.4, 2.0), (2.6, 4.2), (4.6, 5.6)):
        mask = (t >= a) & (t <= b)
        sig[mask] = (
            0.22 * np.sin(2.0 * math.pi * 190.0 * t[mask])
            + 0.14 * np.sin(2.0 * math.pi * 520.0 * t[mask])
            + 0.08 * np.sin(2.0 * math.pi * 1400.0 * t[mask])
        )
    audio_adapter.write_wav(path, sig)
    return path


def _make_drop_music(path: Path, seconds: float = 12.0, drop_at: float = 5.0) -> Path:
    """Synthesize a music bed with a quiet intro (< drop_at) and strong groove drop (>= drop_at)."""
    sr = audio_adapter.SR
    n = int(round(seconds * sr))
    t = np.arange(n, dtype=np.float64) / sr
    quiet = 0.015 * np.sin(2.0 * math.pi * 110.0 * t)
    loud = (
        0.28 * np.sin(2.0 * math.pi * 110.0 * t)
        + 0.18 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.12 * np.sin(2.0 * math.pi * 440.0 * t)
    )
    bed = np.where(t < drop_at, quiet, loud)
    audio_adapter.write_wav(path, np.vstack([bed, bed]))
    return path


# --- 1. Level-0 media audio container parsing ----------------------------------------------------


class TestCoreMediaAudio:
    def test_wav_detection_and_exact_duration(self):
        blob = make_wav_bytes(seconds=3.25, sr=48000, channels=2)
        assert media.audio(blob[:16]) == "WAV"
        info = media.measure_audio(blob)
        assert info is not None
        assert info["format"] == "wav"
        assert info["sample_rate"] == 48000
        assert info["channels"] == 2
        assert info["seconds"] == pytest.approx(3.25, abs=0.01)

    def test_mp3_detection_with_and_without_id3(self):
        for with_id3 in (True, False):
            blob = make_mp3_bytes(seconds=5.0, bitrate_kbps=192, with_id3=with_id3)
            assert media.audio(blob[:16]) == "MP3"
            info = media.measure_audio(blob)
            assert info is not None
            assert info["format"] == "mp3"
            assert info["bitrate_kbps"] == 192
            assert info["seconds"] == pytest.approx(5.0, abs=0.1)

    def test_corrupt_bytes_return_none(self):
        assert media.audio(b"not-audio-bytes-at-all") is None
        assert media.measure_audio(b"RIFF\x00\x00\x00\x00WAVEfmt ") is None
        assert media.measure_audio(b"ID3\x03\x00\x00\x00\x00\x00\x00junk") is None


# --- 2. Provider Adapters (ElevenLabs + Google Gemini TTS) ---------------------------------------


class TestAudioProviderAdapters:
    def test_elevenlabs_voice_prepare_cost_submit_collect_and_refusal(self, tmp_path, monkeypatch):
        rec = data.model("eleven-v4")
        assert rec is not None and "voice" in rec["does"]

        req = elevenlabs.prepare(rec, {"prompt": "Dobro došli u novu epizodu.", "language": "sr", "voice_id": "female"})
        assert req["voice_id"] == rec["voices"]["female"]
        assert req["language"] == "sr"

        est = elevenlabs.cost(rec, req)
        assert est["basis"] == "list" and est["usd"] > 0

        wav_blob = make_wav_bytes(1.5)
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el-key")
        calls = []

        def fake_req(method, url, **kw):
            calls.append((method, url, kw))
            return 200, {}, wav_blob

        monkeypatch.setattr(network, "request", fake_req)
        handle = elevenlabs.submit(rec, req, tmp_path)
        assert handle["kind"] == "voice" and len(calls) == 1
        assert rec["voice_replacements"][rec["voices"]["female"]] in calls[0][1]

        dest = tmp_path / "out.part"
        got = elevenlabs.collect(rec, handle, dest)
        assert got["state"] == "done" and dest.read_bytes() == wav_blob
        assert not (tmp_path / ".audio_stage").exists(), "staging folder cleaned up after collect"

        # Clear 401 ElevenLabs JSON refusal raises Refused (nothing charged)
        monkeypatch.setattr(network, "request", lambda *a, **kw: (401, {}, b'{"detail":{"status":"invalid_api_key","message":"Bad key"}}'))
        with pytest.raises(Refused):
            elevenlabs.submit(rec, req, tmp_path)

        # 500 server error is NOT a clear refusal -> raises HttpError (stays uncertain)
        monkeypatch.setattr(network, "request", lambda *a, **kw: (500, {}, b'{"detail":"upstream error"}'))
        with pytest.raises(network.HttpError):
            elevenlabs.submit(rec, req, tmp_path)

    def test_an_elevenlabs_mp3_voice_becomes_a_wav_in_the_jobs_part_file(self, tmp_path, monkeypatch):
        """ElevenLabs answers MP3, and `collect` transcodes it into the job's `.part` file. ffmpeg knows no format
        by the `.part` suffix (it stopped with exit 234), so the WAV container is named."""
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")
        mp3 = tmp_path / "said.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=1.2:sample_rate=44100",
                        "-c:a", "libmp3lame", "-b:a", "128k", str(mp3)], check=True, capture_output=True, stdin=subprocess.DEVNULL)
        rec = data.model("eleven-v4")
        req = elevenlabs.prepare(rec, {"prompt": "Dobro došli.", "language": "sr", "voice_id": "female"})
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el-key")
        monkeypatch.setattr(network, "request", lambda *a, **kw: (200, {}, mp3.read_bytes()))
        handle = elevenlabs.submit(rec, req, tmp_path / "stage")
        ran: list = []
        real = audio_adapter._run_ffmpeg
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", lambda args, **kw: ran.append(args) or real(args, **kw))

        part = tmp_path / "j_voice.part"
        got = elevenlabs.collect(rec, handle, part)

        assert handle["format"] == "mp3" and got["state"] == "done"
        assert ran[0][-3:] == ["-f", "wav", str(part)]
        with wave.open(str(part)) as w:
            assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, audio_adapter.SR, 2)
            assert w.getnframes() / audio_adapter.SR == pytest.approx(1.2, abs=0.1)
        assert not list(tmp_path.glob("j_voice.src*")), "the MP3 beside it is gone"

    def test_elevenlabs_music_composition_plan_and_lifecycle(self, tmp_path, monkeypatch):
        rec = data.model("music-v2.5")
        assert rec is not None and "music" in rec["does"]

        req = elevenlabs.prepare(rec, {
            "prompt": "warm editorial lo-fi electronics, subtle Rhodes",
            "seconds": 20.0,
            "energy": "medium",
            "sections": [{"part": "hook", "seconds": 4.0}, {"part": "body", "seconds": 12.0}, {"part": "cta", "seconds": 4.0}],
        })
        assert len(req["sections"]) == 3
        total_ms = sum(c["duration_ms"] for c in req["sections"])
        # Includes SPARE_S = 5.0 s safety tail
        assert total_ms == 25000
        assert req["sections"][0]["text"] == "[Intro]"
        assert req["sections"][-1]["text"] == "[Outro]"
        assert "vocals" in req["sections"][0]["negative_styles"]

        est = elevenlabs.cost(rec, req)
        assert est["usd"] == pytest.approx(math.ceil(25 / 60 * 0.15 * 10000) / 10000)

        mp3_blob = make_mp3_bytes(25.0, bitrate_kbps=192)
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el-key")
        monkeypatch.setattr(network, "request", lambda *a, **kw: (200, {}, mp3_blob))

        handle = elevenlabs.submit(rec, req, tmp_path)
        dest = tmp_path / "bed.part"
        got = elevenlabs.collect(rec, handle, dest)
        assert got["state"] == "done" and dest.read_bytes() == mp3_blob
        assert media.measure_audio(dest.read_bytes())["format"] == "mp3"

    def test_elevenlabs_speech_scribe_v2_language_and_punctuation_cleanup(self, tmp_path, monkeypatch):
        rec = data.model("scribe-v2")
        assert rec is not None and "speech" in rec["does"]

        wav_path = tmp_path / "runs" / "r_01" / "raw" / "vo.wav"
        wav_path.parent.mkdir(parents=True)
        wav_path.write_bytes(make_wav_bytes(4.0))
        sha = files.sha256(wav_path)

        req = elevenlabs.prepare(rec, {
            "audio": {"file": "runs/r_01/raw/vo.wav", "sha256": sha},
            "language": "sr",
            "seconds": 4.0,
        })
        assert req["language"] == "sr"
        assert elevenlabs.cost(rec, req)["usd"] >= 0.0002

        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el-key")
        captured = {}

        def fake_call(method, url, **kw):
            captured["url"] = url
            captured["data"] = kw.get("data", b"")
            return {
                "language_code": "srp",
                "words": [
                    {"type": "word", "text": "Zdravo,", "start": 0.1, "end": 0.5},
                    {"type": "spacing", "text": " "},
                    {"type": "audio_event", "text": "(music)", "start": 0.5, "end": 0.7},
                    {"type": "word", "text": "svijete!", "start": 0.8, "end": 1.4},
                ],
            }

        monkeypatch.setattr(network, "call", fake_call)
        handle = elevenlabs.submit(rec, req, tmp_path)
        assert b'name="language_code"\r\n\r\nsr' in captured["data"]

        dest = tmp_path / "asr.part"
        got = elevenlabs.collect(rec, handle, dest)
        assert got["state"] == "done"
        doc = json.loads(dest.read_text(encoding="utf-8"))
        assert doc["language"] == "srp"
        assert doc["text"] == "Zdravo, svijete!"
        assert [w["word"] for w in doc["words"]] == ["Zdravo", "svijete"]
        assert doc["pace"]["words"] == 2 and doc["pace"]["first_word_s"] == 0.1

    def test_google_gemini_tts_voice_upsamples_raw_pcm24_to_wav48(self, tmp_path, monkeypatch):
        rec = data.model("gemini-3.8-flash-tts")
        assert rec is not None and "voice" in rec["does"]

        req = google.prepare(rec, {"prompt": "Welcome to OpenClips.", "language": "en", "delivery": "enthusiastic"})
        assert req["kind"] == "voice" and req["voice_id"] == "Charon" and req["style"] == "enthusiastic"
        assert google.cost(rec, req)["usd"] > 0

        # Synthesize 0.5s of raw headerless 24 kHz mono 16-bit PCM
        n24 = 12000
        t = np.arange(n24, dtype=np.float64) / 24000.0
        pcm24 = (np.sin(2.0 * math.pi * 440.0 * t) * 16000.0).astype("<i2").tobytes()
        payload = {
            "outputs": [{"type": "audio", "mime_type": "audio/pcm", "data": base64.b64encode(pcm24).decode()}],
            "usage": {"total_input_tokens": 12, "total_output_tokens": 25},
        }
        monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
        monkeypatch.setattr(network, "call", lambda *a, **kw: payload)

        handle = google.submit(rec, req, tmp_path)
        dest = tmp_path / "tts.part"
        got = google.collect(rec, handle, dest)
        assert got["state"] == "done"
        info = media.measure_audio(dest.read_bytes())
        assert info is not None and info["format"] == "wav"
        assert info["sample_rate"] == 48000 and info["channels"] == 1
        assert info["seconds"] == pytest.approx(0.5, abs=0.02)
        assert not (tmp_path / ".audio_stage").exists()

    def test_voice_speak_default_is_eleven_v4_with_verified_bhs_voices(self):
        assert data.task("voice.speak")["default"] == "openclips-voice"
        assert data.model("openclips-voice")["api_id"] == "eleven-v4"
        rec = data.model("eleven-v4")
        assert rec is not None
        voices = rec.get("voices") or {}
        reads = {name: rec["voice_replacements"].get(voice, voice) for name, voice in voices.items()}
        assert reads["male"] == "ktkP7Nsj67dw2zcplQYt" and reads["bhs_female"] == reads["female"] == "OZ0L6eISlOejga3XjDFt"
        assert reads["bhs_male"] == "ktkP7Nsj67dw2zcplQYt", "Eddie could not be understood in ijekavian"
        lite = data.model("gemini-3.8-flash-lite-tts")
        assert lite is not None
        lvoices = lite.get("voices") or {}
        assert lvoices["bhs_male"] == "Charon"
        assert lvoices["bhs_female"] == "Leda"

    def test_a_voice_that_elevenlabs_switched_off_is_read_by_the_one_that_replaced_it(self, tmp_path, monkeypatch):
        """ElevenLabs switched off its Default voices on 31 December 2026. An id that somebody saved, or that an approved
        request holds, is changed on its way out, so the stored request and the take that it made stay as they are."""
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-eleven-key")
        dialed = []
        monkeypatch.setattr(network, "request", lambda method, url, **_: dialed.append(url.split("/text-to-speech/")[1].split("?")[0]) or (200, {}, b"RIFF0000WAVE"))
        off = data.model("eleven-v4")["voice_replacements"]
        assert len(off) == 21 and not set(off) & set(off.values()), "one step from an old voice to one that speaks"
        for name in ("eleven-v4", "eleven-v3"):
            rec = data.model(name)
            assert rec["voice_replacements"] == off
            for asked, spoken in (("cjVigY5qzO86Huf0OWal", "ktkP7Nsj67dw2zcplQYt"), ("OZ0L6eISlOejga3XjDFt", "OZ0L6eISlOejga3XjDFt"),
                                  ("AbCdEfGhIjKlMnOpQrSt", "AbCdEfGhIjKlMnOpQrSt"), ("narrator", "6WwXjDDEMyNmFG95zycZ")):
                req = elevenlabs.prepare(rec, {"prompt": "Hi.", "voice_id": asked})
                assert asked == "narrator" or req["voice_id"] == asked, "the request keeps what the plan says"
                elevenlabs.submit(rec, req, tmp_path)
                assert dialed.pop() == spoken

    def test_no_retired_voice_id_stands_where_it_would_be_used(self):
        off = data.model("eleven-v4")["voice_replacements"]
        root = Path(__file__).resolve().parent.parent
        for folder in ("adapters", "core", "docs", "packs", "plugins", "tools", "config"):
            for path in (root / folder).rglob("*"):
                if path.suffix not in (".py", ".yaml", ".md", ".json") or not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8")
                for old in off:
                    if path.name == "models.yaml":   # its line in the table, and the names that stood for it before: a take keeps what was paid for
                        assert text.count(f"      {old}: ") == 1, f"{old} in {path}"
                    else:
                        assert old not in text, f"{old} in {path}"

    def test_google_gemini_tts_endpoints_language_cue_and_24k_wav_upsample(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")

        # 1. gemini-3.8-flash-lite-tts: /v1beta/interactions + 24 kHz RIFF WAV upsampled cleanly to 48 kHz
        lite = data.model("gemini-3.8-flash-lite-tts")
        assert lite is not None and "voice" in lite["does"]
        req_sr = google.prepare(lite, {"prompt": "Jedno rešenje za vaše vreme.", "language": "sr", "voice_id": "bhs_male"})
        n24 = 12000
        t = np.arange(n24, dtype=np.float64) / 24000.0
        pcm24 = (np.sin(2.0 * math.pi * 440.0 * t) * 16000.0).astype("<i2").tobytes()
        buf24 = io.BytesIO()
        with wave.open(buf24, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(pcm24)
        wav24 = buf24.getvalue()
        captured_lite = {}

        def fake_lite(method, url, **kw):
            captured_lite["url"] = url
            captured_lite["payload"] = kw.get("payload")
            return {
                "outputs": [{"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(wav24).decode()}],
                "usage": {"total_input_tokens": 14, "total_output_tokens": 30},
            }

        monkeypatch.setattr(network, "call", fake_lite)
        h_lite = google.submit(lite, req_sr, tmp_path)
        assert captured_lite["url"].endswith("/interactions")
        style_lite = captured_lite["payload"]["input"][0]["content"][0]["annotations"][0]["style"]
        assert "Serbian" in style_lite
        dest_lite = tmp_path / "lite.part"
        got_lite = google.collect(lite, h_lite, dest_lite)
        assert got_lite["state"] == "done"
        info_lite = media.measure_audio(dest_lite.read_bytes())
        assert info_lite is not None and info_lite["sample_rate"] == 48000 and info_lite["channels"] == 1
        assert info_lite["seconds"] == pytest.approx(0.5, abs=0.02)

        # 2. gemini-3.1-flash-tts-preview: :generateContent + raw 24 kHz PCM -> 48 kHz mono WAV
        g31 = data.model("gemini-3.1-flash-tts-preview")
        assert g31 is not None and "voice" in g31["does"]
        req_hr = google.prepare(g31, {"prompt": "Tisuću tvrtki koristi naš sustav.", "language": "hr", "voice_id": "bhs_female", "delivery": "warm"})
        captured_31 = {}

        def fake_31(method, url, **kw):
            captured_31["url"] = url
            captured_31["payload"] = kw.get("payload")
            return {
                "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/l16; rate=24000; channels=1", "data": base64.b64encode(pcm24).decode()}}]}}],
                "usageMetadata": {"promptTokenCount": 22, "candidatesTokenCount": 40},
            }

        monkeypatch.setattr(network, "call", fake_31)
        h_31 = google.submit(g31, req_hr, tmp_path)
        assert ":generateContent" in captured_31["url"]
        assert captured_31["payload"]["generationConfig"]["responseModalities"] == ["AUDIO"]
        assert captured_31["payload"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Leda"
        prompt_31 = captured_31["payload"]["contents"][0]["parts"][0]["text"]
        assert "Croatian" in prompt_31 and "Tisuću tvrtki" in prompt_31
        dest_31 = tmp_path / "g31.part"
        got_31 = google.collect(g31, h_31, dest_31)
        assert got_31["state"] == "done"
        assert got_31["usage"] == {"in": 22, "out": 40}
        info_31 = media.measure_audio(dest_31.read_bytes())
        assert info_31 is not None and info_31["sample_rate"] == 48000 and info_31["channels"] == 1
        assert info_31["seconds"] == pytest.approx(0.5, abs=0.02)


# --- 3. Core Plan Validation, Consent & Money Gate for voice/music/speech ------------------------


class TestCoreAudioPlanAndMoneyGate:
    def _stage_board(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Audio Test Channel", "language": "sr",
            "presenter_mode": "faceless_narrator", "voice": {"strategy": "narrator"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
        return ws, acc, board

    def test_validation_guards_static_refusal_speech_xor_traversal_and_voice_consent(self, tmp_path):
        ws, acc, board = self._stage_board(tmp_path)

        # 1. Static plan refuses voice/music/speech
        static_bad = {
            "version": 1, "kind": "static", "format": "social-post", "board": board,
            "sizes": ["instagram/post-portrait"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Hello world."},
                {"id": "bg", "job": "image", "shape": "4:5", "seen": "A studio desk."},
                {"id": "p1", "job": "panel", "refs": ["bg"]},
            ],
        }
        out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": static_bad})
        assert not out["ok"] and any(e["class"] == "format" and e["field"] == "items[0].job" for e in out["errors"])

        # 2. Speech with neither ref nor source -> shape error
        speech_empty = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "asr", "job": "speech"}],
        }
        out2 = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": speech_empty})
        assert not out2["ok"] and any(e["class"] == "shape" for e in out2["errors"])

        # 3. Speech with traversal source -> reference error
        speech_trav = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "asr", "job": "speech", "source": "../secret.wav"}],
        }
        out3 = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": speech_trav})
        assert not out3["ok"] and any(e["class"] == "reference" and e["field"] == "items[0].source" for e in out3["errors"])

        # 4. Voice referencing a real person without voice consent -> missing error; passes after consent
        cloned_plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "vo", "job": "voice", "text": "Pozdrav svima.", "person": "alex"}],
        }
        no_consent = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": cloned_plan})
        assert not no_consent["ok"] and any(e["class"] == "missing" and e["field"] == "items[0].person" for e in no_consent["errors"])

        cons = tools.call(ws, "cast", {
            "action": "consent", "account": acc, "person": "alex", "name": "Alex",
            "self": True, "adult": True, "covers": ["voice"],
            "statement": "I consent to using my voice for this channel.",
        })
        assert cons["ok"], cons
        with_consent = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": cloned_plan})
        assert with_consent["ok"], with_consent

    def test_money_gate_two_stage_voice_music_then_speech_ref_manifest(self, tmp_path, monkeypatch):
        ws, acc, board = self._stage_board(tmp_path)
        monkeypatch.setenv("GOOGLE_API_KEY", "test-g")
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el")

        wav_blob = make_wav_bytes(3.5)
        mp3_blob = make_mp3_bytes(10.0, bitrate_kbps=192)

        def fake_call(method, url, **kw):
            if "interactions" in url:
                return {
                    "outputs": [{"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(wav_blob).decode()}],
                    "usage": {"total_input_tokens": 20, "total_output_tokens": 88},
                }
            if "speech-to-text" in url:
                return {
                    "language_code": "srp",
                    "words": [
                        {"type": "word", "text": "Jedan", "start": 0.2, "end": 0.7},
                        {"type": "spacing", "text": " "},
                        {"type": "word", "text": "alat", "start": 0.8, "end": 1.3},
                        {"type": "spacing", "text": " "},
                        {"type": "word", "text": "za", "start": 1.4, "end": 1.7},
                        {"type": "spacing", "text": " "},
                        {"type": "word", "text": "sve.", "start": 1.8, "end": 2.4},
                    ],
                }
            raise AssertionError(f"Unexpected net.call: {url}")

        def fake_request(method, url, **kw):
            if "/v1/text-to-speech/" in url:
                return 200, {}, wav_blob
            if "/v1/music" in url:
                return 200, {}, mp3_blob
            raise AssertionError(f"Unexpected net.request: {url}")

        monkeypatch.setattr(network, "call", fake_call)
        monkeypatch.setattr(network, "request", fake_request)

        plan = {
            # This fixture exercises the direct adapter's wire contract. Select it explicitly.
            "models": {"voice": "eleven-v4", "music": "music-v2.5", "speech": "scribe-v2"},
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "language": "sr", "sizes": ["instagram/reel"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Jedan alat za sve.", "delivery": "enthusiastic"},
                {"id": "bed", "job": "music", "prompt": "minimal warm electronic groove", "seconds": 10},
                {"id": "asr", "job": "speech", "ref": "vo", "language": "sr"},
            ],
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        assert not any("No panel shows" in w for w in checked["warnings"])
        run_id = checked["run"]["id"]

        # Stage 1: voice starts first (earliest job order: voice < music < speech)
        g1 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g1["ok"], g1
        assert [j["item"] for j in g1["started"]] == ["vo"]
        corekit.work(ws)
        rec1 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert rec1["ok"] and any("vo-" in r for r in rec1["recorded"])
        # once `vo` finishes, `bed` AND `asr` (whose explicit `ref: "vo"` is ready) start together
        assert [j["item"] for j in rec1["started"]] == ["bed", "asr"]
        corekit.work(ws)

        # Stage 2: both bed and asr are recorded into the manifest
        rec2 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert rec2["ok"] and any("bed-" in r for r in rec2["recorded"]) and any("asr-" in r for r in rec2["recorded"])

        # Verify manifest rows have exact measured durations and transcript file
        scoped = ws.for_account(acc)
        mrows = {r["item"]: r for r in files.manifest(scoped, run_id)["rows"]}
        assert set(mrows) == {"vo", "bed", "asr"}
        assert mrows["vo"]["seconds"] == pytest.approx(3.5, abs=0.02)
        assert mrows["bed"]["seconds"] == pytest.approx(10.0, abs=0.2)
        assert mrows["asr"]["file"].endswith(".json")
        # Verify the speech job record transparently logged vo WAV in `leaves`
        asr_job = json.loads((scoped.path("runs", run_id, mrows["asr"]["record"])).read_text())
        assert len(asr_job["leaves"]) == 1 and asr_job["leaves"][0]["to"] == "elevenlabs"
        assert asr_job["leaves"][0]["file"].endswith(".wav")


# --- 4. Real DSP + FFmpeg EBU R128 Mixdown Verification ------------------------------------------


class TestRealBuildMixdown:
    def test_build_mixdown_aligns_drop_ducks_bed_and_hits_minus_14_lufs(self, tmp_path):
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")

        voice_wav = _make_speech_wave(tmp_path / "voice.wav", seconds=6.0)
        music_wav = _make_drop_music(tmp_path / "music.wav", seconds=12.0, drop_at=5.0)
        out_wav = tmp_path / "master.wav"

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=voice_wav,
            music_path=music_wav,
            duration_s=6.0,
            target_lufs=-14.0,
            duck_db=-16.0,
            hook_end_s=2.5,
            align_drop=True,
            clean_voice=True,
            work_dir=tmp_path / "work",
        )
        assert out_wav.is_file()
        assert res["has_voice"] is True and res["has_music"] is True
        assert res["music_drop_s"] is not None and abs(res["music_drop_s"] - 5.0) <= 0.3
        assert res["music_offset_s"] is not None and abs(res["music_offset_s"] - (2.5 - res["music_drop_s"])) <= 0.05
        assert res["integrated_lufs"] is not None and abs(res["integrated_lufs"] - (-14.0)) <= 1.8
        assert res["true_peak_db"] is not None and res["true_peak_db"] <= -0.5
        assert res["bed_below_voice_db"] is not None and res["bed_below_voice_db"] >= 10.0

    def test_build_mixdown_starts_the_song_at_its_in_point_instead_of_its_drop(self, tmp_path):
        """A given `music_in_s` wins over drop alignment: the film starts that many seconds into the song."""
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")
        music_wav = _make_drop_music(tmp_path / "music.wav", seconds=12.0, drop_at=5.0)
        out_wav = tmp_path / "master.wav"

        res = audio_adapter.build_mixdown(out_wav, music_path=music_wav, duration_s=6.0, hook_end_s=2.5,
                                          music_in_s=4.0, work_dir=tmp_path / "work")

        assert res["music_drop_s"] is None and res["music_offset_s"] == -4.0
        pcm = audio_adapter.read_pcm(out_wav, channels=2)
        rms = [float(np.sqrt(np.mean(pcm[:, int(a * audio_adapter.SR):int(b * audio_adapter.SR)] ** 2))) for a, b in ((0.3, 0.8), (1.2, 1.8))]
        assert rms[1] > 8.0 * rms[0]   # the drop, 5 s into the song, sounds 1 s into the film


# --- 5. Full E2E: Auto-Captions + Auto-Mixdown + Verify (Short-Edit & Multi-Chapter Episode) -----


class TestAudioPipelineE2E:
    def _mock_video_and_mixdown(self, monkeypatch, *, bed_below_voice_db: float = 16.5):
        seen: dict = {"mixes": [], "renders": [], "concats": [], "muxes": []}

        def fake_build_mixdown(out_wav: Path, **kw) -> dict:
            out_wav = Path(out_wav)
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            out_wav.write_bytes(make_wav_bytes(float(kw.get("duration_s") or 6.0), channels=2))
            info = {
                "file": str(out_wav),
                "duration_s": round(float(kw.get("duration_s") or 6.0), 3),
                "target_lufs": float(kw.get("target_lufs", -14.0)),
                "integrated_lufs": -14.1,
                "true_peak_db": -1.5,
                "lra": 5.2,
                "bed_below_voice_db": bed_below_voice_db,
                "music_drop_s": 4.2,
                "music_offset_s": -1.7,
                "has_voice": kw.get("voice_path") is not None,
                "has_music": kw.get("music_path") is not None,
                "sfx_count": len(kw.get("sfx_paths") or ()),
            }
            seen["mixes"].append({"out_wav": out_wav, "kw": kw, "info": info})
            return info

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            choice = video_engine.choose_engine(tl, requested=requested_engine, effectcraft_ok=True, hyperframes_ok=True)
            w, h = int(tl["canvas"]["width"]), int(tl["canvas"]["height"])
            dur = float(tl.get("duration_s") or 6.0)
            blob = mp4(dur, w, h)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            seen["renders"].append({"tl": tl, "out_mp4": out_mp4})
            return {
                "engine": choice["engine"],
                "version": video_engine.EFFECTCRAFT_VERSION if choice["engine"] == "effectcraft" else video_engine.HYPERFRAMES_VERSION,
                "reason": choice["reason"],
                "fallback": choice["fallback"],
                "file": str(out_mp4),
                "bytes": len(blob),
                "duration_s": dur,
                "width": w,
                "height": h,
                "fps": float(tl["canvas"]["fps"]),
            }

        def fake_concat(part_paths: list[Path], out_mp4: Path, *, work_dir: Path | None = None, target_lufs: float | None = None) -> dict:
            dur = 10.0 * len(part_paths)
            blob = mp4(dur, 1920, 1080)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            seen["concats"].append({"parts": [p.name for p in part_paths], "out_mp4": out_mp4, "target_lufs": target_lufs})
            return {"file": str(out_mp4), "parts": len(part_paths), "bytes": len(blob), "width": 1920, "height": 1080, "fps": 30.0, "duration_s": dur}

        def fake_mux(video_mp4: Path, audio_path: Path, out_mp4: Path) -> dict:
            assert video_mp4.is_file() and audio_path.is_file()
            blob = video_mp4.read_bytes()
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            seen["muxes"].append({"video": video_mp4, "audio": audio_path, "out": out_mp4})
            return {"file": str(out_mp4), "bytes": len(blob), "width": 1920, "height": 1080, "fps": 30.0, "duration_s": 30.0}

        def fake_measure(path: Path, *, black_threshold: float = 0.98) -> dict:
            info = media.measure(path.read_bytes()) or {"width": 1080, "height": 1920, "seconds": 6.0}
            return {
                "width": info["width"],
                "height": info["height"],
                "fps": 30.0,
                "duration_s": info["seconds"],
                "has_audio": True,
                "integrated_lufs": -14.1,
                "true_peak_db": -1.5,
                "black_spans": [],
                "bytes": path.stat().st_size,
            }

        def fake_strips(video_path: Path, cut_times: list[float], out_dir: Path, **_kw) -> list[Path]:
            out_dir.mkdir(parents=True, exist_ok=True)
            out = []
            for idx, t in enumerate(cut_times):
                p = out_dir / f"strip-{idx:02d}-{t:.2f}s.png"
                p.write_bytes(png((18, 22, 30), 16))
                out.append(p)
            return out

        monkeypatch.setattr(audio_adapter, "build_mixdown", fake_build_mixdown)
        monkeypatch.setattr(video_engine, "render_timeline", fake_render)
        monkeypatch.setattr(video_engine, "concat_videos", fake_concat)
        monkeypatch.setattr(video_engine, "mux_audio", fake_mux)
        monkeypatch.setattr(video_engine, "measure_video", fake_measure)
        monkeypatch.setattr(video_engine, "cut_review_strips", fake_strips)
        monkeypatch.setattr(face, "available", lambda: False)
        return seen

    def test_short_edit_auto_captions_from_asr_and_auto_mixdown_e2e(self, tmp_path, monkeypatch):
        seen = self._mock_video_and_mixdown(monkeypatch, bed_below_voice_db=5.5)
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Short Edit Brand", "language": "sr",
            "presenter_mode": "faceless_narrator", "voice": {"strategy": "narrator"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]

        monkeypatch.setenv("GOOGLE_API_KEY", "test-g")
        monkeypatch.setenv("ELEVENLABS_API_KEY", "test-el")
        wav_blob = make_wav_bytes(6.0)
        mp3_blob = make_mp3_bytes(11.0, bitrate_kbps=192)
        monkeypatch.setattr(
            network,
            "request",
            lambda m, u, **kw: (200, {}, wav_blob if "/text-to-speech/" in u else mp3_blob),
        )
        monkeypatch.setattr(network, "call", lambda m, u, **kw: (
            {"outputs": [{"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(wav_blob).decode()}]}
            if "interactions" in u else {
                "language_code": "srp",
                "words": [
                    {"type": "word", "text": "Jedan", "start": 0.2, "end": 0.7},
                    {"type": "spacing", "text": " "},
                    {"type": "word", "text": "sistem", "start": 0.8, "end": 1.4},
                    {"type": "spacing", "text": " "},
                    {"type": "word", "text": "za", "start": 1.5, "end": 1.8},
                    {"type": "spacing", "text": " "},
                    {"type": "word", "text": "sve", "start": 1.9, "end": 2.4},
                    {"type": "spacing", "text": " "},
                    {"type": "word", "text": "kanale.", "start": 2.5, "end": 3.2},
                ],
            }
        ))

        plan = {
            # This fixture exercises the direct adapter's wire contract. Select it explicitly.
            "models": {"voice": "eleven-v4", "music": "music-v2.5", "speech": "scribe-v2"},
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "language": "sr", "sizes": ["instagram/reel"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Jedan sistem za sve kanale."},
                {"id": "bed", "job": "music", "prompt": "warm modern groove", "seconds": 10},
                {"id": "asr", "job": "speech", "ref": "vo", "language": "sr"},
            ],
            "edit": {
                "fps": 30,
                "beats": [
                    {"id": "hook", "device": "hook", "placement": "room", "start": 0.0, "end": 2.5, "headline": "JEDAN SISTEM"},
                ],
                # Intentionally NO manual `words` or `captions`: must auto-hydrate from `asr`!
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        run_id = checked["run"]["id"]

        # Drive all 3 paid audio stages through Money Gate
        for _ in range(4):
            tools.call(ws, "generate", {"account": acc, "run": run_id})
            corekit.work(ws)
        tools.call(ws, "generate", {"account": acc, "run": run_id})

        # Render + verify in one call
        res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert res["ok"], res
        assert res["status"] == "ready"
        assert len(seen["mixes"]) == 1
        assert seen["mixes"][0]["kw"]["voice_path"] is not None
        assert seen["mixes"][0]["kw"]["music_path"] is not None
        assert seen["mixes"][0]["kw"]["hook_end_s"] == 2.5

        # Auto-captions hydrated from ASR JSON and passed to renderer
        rendered_tl = seen["renders"][0]["tl"]
        assert len(rendered_tl["tracks"]["captions"]) >= 2
        caption_text = " ".join(c["text"] for c in rendered_tl["tracks"]["captions"])
        assert "Jedan" in caption_text and "kanale" in caption_text
        assert rendered_tl["tracks"]["audio"]["mix_file"].endswith(".wav")

        # Verify audio LUFS row passed AND low voice-over-bed separation (5.5 dB < 8 dB) emitted balance warning
        audio_rows = [r for r in res["rows"] if r["check"] == "audio"]
        assert len(audio_rows) == 1 and audio_rows[0]["status"] == "ok"
        assert any("below voice" in w for w in res["warnings"])

    def test_long_episode_continuous_audio_mixdown_and_per_chapter_asr_captions(self, tmp_path, monkeypatch):
        seen = self._mock_video_and_mixdown(monkeypatch, bed_below_voice_db=16.5)
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "YT Audio Channel", "language": "en",
            "presenter_mode": "real_person", "voice": {"strategy": "narrator"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]

        scoped = ws.for_account(acc)
        # Put pre-existing voice, music, and episode-wide ASR transcript inside the account workspace
        media_dir = scoped.path("inbox")
        media_dir.mkdir(parents=True, exist_ok=True)
        (media_dir / "ep-voice.wav").write_bytes(make_wav_bytes(30.0))
        (media_dir / "ep-bed.mp3").write_bytes(make_mp3_bytes(35.0, bitrate_kbps=192))
        (media_dir / "ep-asr.json").write_text(json.dumps({
            "text": "Chapter one starts here. Chapter two explains screens. Chapter three wraps up.",
            "language": "eng",
            "words": [
                {"word": "Chapter", "start": 1.0, "end": 1.5},
                {"word": "one", "start": 1.6, "end": 2.0},
                {"word": "starts", "start": 2.1, "end": 2.6},
                {"word": "Chapter", "start": 11.0, "end": 11.5},
                {"word": "two", "start": 11.6, "end": 12.0},
                {"word": "screens", "start": 12.1, "end": 12.7},
                {"word": "Chapter", "start": 21.0, "end": 21.5},
                {"word": "three", "start": 21.6, "end": 22.0},
                {"word": "wraps", "start": 22.1, "end": 22.6},
            ],
        }), encoding="utf-8")

        plan = {
            "version": 1, "kind": "video", "format": "long-episode", "board": board,
            "sizes": ["youtube/video-1080p"],
            "items": [
                {"id": "still-1", "job": "image", "shape": "16:9", "seen": "Clean dark studio backdrop."},
            ],
            "edit": {
                "fps": 30,
                "captions_enabled": True,
                "audio": {
                    "voice_file": "inbox/ep-voice.wav",
                    "music_file": "inbox/ep-bed.mp3",
                    "speech_file": "inbox/ep-asr.json",
                },
                "chapters": [
                    {
                        "id": "ch-one", "title": "Opening",
                        "visuals": [{"id": "v1", "duration_s": 10.0, "framing": "split"}],
                        "beats": [{"id": "b1", "device": "cards", "placement": "room", "start": 2.5, "end": 10.0, "headline": "PART ONE"}],
                    },
                    {
                        "id": "ch-two", "title": "Screens",
                        "visuals": [{"id": "v2", "duration_s": 10.0, "framing": "split"}],
                        "beats": [{"id": "b2", "device": "screen", "placement": "room", "start": 2.5, "end": 10.0, "headline": "PART TWO"}],
                    },
                    {
                        "id": "ch-three", "title": "Wrap Up",
                        "visuals": [{"id": "v3", "duration_s": 10.0, "framing": "split"}],
                        "beats": [{"id": "b3", "device": "list", "placement": "room", "start": 2.5, "end": 10.0, "headline": "PART THREE", "items": ["SHIP"]}],
                    },
                ],
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        run_id = checked["run"]["id"]

        res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert res["ok"], res
        assert res["status"] == "ready"

        # 3 chapters rendered silently, joined once, mastered ONCE continuously across episode, and muxed once!
        assert len(seen["renders"]) == 3
        assert all(r["tl"]["tracks"]["audio"]["voice_file"] is None for r in seen["renders"])
        assert len(seen["concats"]) == 1
        assert len(seen["mixes"]) == 1
        assert len(seen["muxes"]) == 1

        # Verify each chapter received its own rebased ASR captions!
        ep_doc = chapters.read_episode(scoped, run_id)
        assert ep_doc is not None and ep_doc["audio"]["shared_bed"] is True
        ch_texts = [" ".join(c["text"] for c in ch["timeline"]["tracks"]["captions"]) for ch in ep_doc["chapters"]]
        assert "one" in ch_texts[0] and "two" not in ch_texts[0]
        assert "two" in ch_texts[1] and "screens" in ch_texts[1]
        assert "three" in ch_texts[2] and "wraps" in ch_texts[2]
        # Chapter 2 captions were rebased from 11.0s -> 1.0s!
        assert ep_doc["chapters"][1]["timeline"]["tracks"]["captions"][0]["start"] == pytest.approx(1.0, abs=0.05)


# --- 6. Native Video Clip Audio Extraction, J/L Cuts & Three-Tier Mix Priority (#90) ------------


def _stereo_const_f32(seconds: float, value: float, *, sr: int = audio_adapter.SR) -> bytes:
    n = max(1, int(round(seconds * sr)))
    arr = np.full((n, 2), value, dtype=np.float32)
    return arr.tobytes()


def _stereo_sine(freq_hz: float, seconds: float, *, amp: float = 0.25, sr: int = audio_adapter.SR) -> np.ndarray:
    n = max(1, int(round(seconds * sr)))
    t = np.arange(n, dtype=np.float64) / sr
    wave_1d = amp * np.sin(2.0 * math.pi * freq_hz * t)
    return np.vstack([wave_1d, wave_1d])


class TestNativeVisualAudioExtraction:
    def test_extract_visual_audio_stem_probes_skips_silent_muted_and_decodes_jl_cuts_with_raised_cosine(
        self, tmp_path, monkeypatch
    ):
        c1 = tmp_path / "clip1.mp4"
        c2 = tmp_path / "clip2.mp4"
        c_muted = tmp_path / "muted.mp4"
        c_silent = tmp_path / "silent.mp4"
        c_img = tmp_path / "still.png"
        for p in (c1, c2, c_muted, c_silent, c_img):
            p.write_bytes(b"fake-media")

        probed_paths: list[str] = []
        ffmpeg_calls: list[list[str]] = []

        def fake_ffprobe(args, *, timeout=60):
            target = str(args[-1])
            probed_paths.append(Path(target).name)
            if Path(target).name == "silent.mp4":
                payload = {"streams": [], "format": {"duration": "4.0"}}
            else:
                payload = {
                    "streams": [
                        {"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "8.0"}
                    ],
                    "format": {"duration": "8.0"},
                }
            return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            ffmpeg_calls.append(list(args))
            src_name = Path(args[args.index("-i") + 1]).name
            dur_s = float(args[args.index("-t") + 1])
            val = 0.2 if src_name == "clip1.mp4" else 0.4
            return subprocess.CompletedProcess(args, 0, stdout=_stereo_const_f32(dur_s, val), stderr=b"")

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", fake_ffprobe)
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        visuals = [
            {"id": "v1", "source": "clip1.mp4", "kind": "video", "start": 0.0, "end": 4.0, "in_s": 0.0, "audio_post_s": 0.5},
            {
                "id": "v2",
                "source": "clip2.mp4",
                "kind": "video",
                "start": 4.0,
                "end": 8.0,
                "in_s": 1.0,
                "audio_pre_s": 0.5,
                "audio_post_s": 0.25,
                "audio_gain_db": -6.0,
            },
            {"id": "v3", "source": "muted.mp4", "kind": "video", "start": 8.0, "end": 9.0, "audio_mute": True},
            {"id": "v4", "source": "silent.mp4", "kind": "video", "start": 9.0, "end": 10.0},
            {"id": "v5", "source": "still.png", "kind": "image", "start": 0.0, "end": 2.0},
        ]

        stem, stats = audio_adapter.extract_visual_audio_stem(
            visuals,
            duration_s=10.0,
            media_root=tmp_path,
            gain_db=0.0,
            crossfade_s=0.04,
            highpass_hz=80.0,
        )

        assert stem is not None
        assert stem.shape == (2, int(10.0 * audio_adapter.SR))
        assert stem.dtype == np.float64

        # Muted video and image were never probed; silent video was probed once and never decoded
        assert probed_paths == ["clip1.mp4", "clip2.mp4", "silent.mp4"]
        assert len(ffmpeg_calls) == 2
        assert stats["extracted_count"] == 2
        assert stats["skipped_muted"] == 1
        assert stats["skipped_silent"] == 1

        # Verify exact trimmed + J/L-cut decode windows and high-pass filter flags
        call1, call2 = ffmpeg_calls
        assert float(call1[call1.index("-ss") + 1]) == pytest.approx(0.0, abs=1e-4)
        assert float(call1[call1.index("-t") + 1]) == pytest.approx(4.5, abs=1e-4)
        assert "highpass=f=80:poles=2" in call1[call1.index("-af") + 1]
        assert call1[call1.index("-f") + 1] == "f32le"
        assert call1[call1.index("-ac") + 1] == "2"
        assert call1[call1.index("-ar") + 1] == str(audio_adapter.SR)

        # Clip 2: [in_s - pre_s, in_s + span + post_s] = [0.5, 5.25] -> duration 4.75s, placed at 3.5s
        assert float(call2[call2.index("-ss") + 1]) == pytest.approx(0.5, abs=1e-4)
        assert float(call2[call2.index("-t") + 1]) == pytest.approx(4.75, abs=1e-4)

        sr = audio_adapter.SR
        # Raised-cosine fade-in at t=0.0: exact 0.0 at sample 0, ~0.5x at fade midpoint (0.02s), full 0.2 inside
        assert stem[0, 0] == pytest.approx(0.0, abs=1e-6)
        assert stem[0, int(0.02 * sr)] == pytest.approx(0.1, abs=0.005)
        assert stem[0, int(1.0 * sr)] == pytest.approx(0.2, abs=1e-4)

        # J-cut overlap region [3.5s, 4.5s]: clip1 (0.2) + clip2 (0.4 * db2lin(-6) ~= 0.20047)
        expected_c2 = 0.4 * audio_adapter.db2lin(-6.0)
        assert stem[0, int(3.8 * sr)] == pytest.approx(0.2 + expected_c2, abs=1e-3)
        # After clip1 L-cut ends at 4.5s, only clip2 remains
        assert stem[0, int(5.0 * sr)] == pytest.approx(expected_c2, abs=1e-3)
        # Clip2 L-cut extends to 8.25s, fading smoothly to 0.0 at 8.25s and silent thereafter
        assert stem[0, int(8.1 * sr)] == pytest.approx(expected_c2, abs=1e-3)
        assert stem[0, int(8.25 * sr) - 1] < 0.01
        assert np.max(np.abs(stem[:, int(8.3 * sr):])) < 1e-6

    def test_extract_visual_audio_stem_clamps_j_cut_at_source_zero_and_preserves_sync(self, tmp_path, monkeypatch):
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(b"fake")
        captured: list[list[str]] = []

        monkeypatch.setattr(
            audio_adapter,
            "_run_ffprobe",
            lambda args, **kw: subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps({"streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "6.0"}]}),
                stderr="",
            ),
        )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            captured.append(list(args))
            dur_s = float(args[args.index("-t") + 1])
            return subprocess.CompletedProcess(args, 0, stdout=_stereo_const_f32(dur_s, 0.3), stderr=b"")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        # Requested audio_pre_s=0.8 exceeds in_s=0.2 -> src_start clamps to 0.0, actual pre-roll is 0.2s -> placed at 3.8s!
        stem, stats = audio_adapter.extract_visual_audio_stem(
            [{"id": "v1", "source": str(clip), "kind": "video", "start": 4.0, "end": 6.0, "in_s": 0.2, "audio_pre_s": 0.8}],
            duration_s=8.0,
            crossfade_s=0.04,
            highpass_hz=0.0,
        )
        assert stem is not None
        assert len(captured) == 1
        assert "-af" not in captured[0]  # highpass_hz=0 omits highpass filter
        assert float(captured[0][captured[0].index("-ss") + 1]) == pytest.approx(0.0, abs=1e-4)
        assert float(captured[0][captured[0].index("-t") + 1]) == pytest.approx(2.2, abs=1e-4)
        assert stats["segments"][0]["place_at"] == pytest.approx(3.8, abs=1e-4)
        # Silent before 3.8s, active by 3.9s
        assert np.max(np.abs(stem[:, :int(3.79 * audio_adapter.SR)])) < 1e-6
        assert stem[0, int(3.9 * audio_adapter.SR)] == pytest.approx(0.3, abs=1e-3)

    def test_extract_visual_audio_stem_returns_none_when_all_silent_or_muted(self, tmp_path, monkeypatch):
        silent = tmp_path / "silent.mp4"
        muted = tmp_path / "muted.mp4"
        silent.write_bytes(b"fake")
        muted.write_bytes(b"fake")
        monkeypatch.setattr(
            audio_adapter,
            "_run_ffprobe",
            lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=json.dumps({"streams": []}), stderr=""),
        )
        stem, stats = audio_adapter.extract_visual_audio_stem(
            [
                {"id": "v1", "source": str(silent), "kind": "video", "start": 0.0, "end": 3.0},
                {"id": "v2", "source": str(muted), "kind": "video", "start": 3.0, "end": 6.0, "audio_mute": True},
            ],
            duration_s=6.0,
        )
        assert stem is None
        assert stats["extracted_count"] == 0
        assert stats["skipped_silent"] == 1
        assert stats["skipped_muted"] == 1


class TestThreeTierMixPriority:
    def test_mix_tracks_enforces_voice_over_native_over_music_priority(self):
        sr = audio_adapter.SR
        duration_s = 6.0
        n = int(duration_s * sr)

        # Voice active on [0.5s, 2.5s], silent on [3.5s, 5.0s]
        voice = np.zeros((2, n), dtype=np.float64)
        audio_adapter.put(voice, _stereo_sine(260.0, 2.0, amp=0.4), at=0.5)

        native = _stereo_sine(620.0, duration_s, amp=0.25)
        music = _stereo_sine(120.0, duration_s, amp=0.25)

        mixed, stats = audio_adapter.mix_tracks(
            voice,
            music=music,
            native_pcm=native,
            duration_s=duration_s,
            duck_db=-16.0,
            native_duck_db=-10.0,
            native_gain_db=0.0,
            music_gain_db=0.0,
        )
        assert mixed.shape == (2, n)
        assert stats["has_native"] is True
        assert stats["native_below_voice_db"] is not None
        assert stats["bed_below_voice_db"] is not None
        # Strict three-tier priority: Voice (tier 1) > Native (tier 2) > Music (tier 3)
        assert stats["bed_below_voice_db"] > stats["native_below_voice_db"] + 4.0
        assert stats["native_below_voice_db"] > 8.0

        # Verify native-only isolation: native ducks ~10 dB under voice and recovers in silence
        mixed_vn, _ = audio_adapter.mix_tracks(
            voice,
            native_pcm=native,
            duration_s=duration_s,
            native_duck_db=-10.0,
            native_gain_db=0.0,
        )
        native_during_voice = mixed_vn[:, int(1.0 * sr):int(2.0 * sr)] - voice[:, int(1.0 * sr):int(2.0 * sr)]
        native_during_silence = mixed_vn[:, int(3.8 * sr):int(4.8 * sr)]
        native_duck_actual = 20.0 * math.log10(
            float(np.sqrt(np.mean(native_during_voice ** 2))) / float(np.sqrt(np.mean(native_during_silence ** 2)))
        )
        assert -11.0 <= native_duck_actual <= -8.5

    def test_mix_tracks_without_voice_blends_native_and_music_balanced(self):
        sr = audio_adapter.SR
        duration_s = 4.0
        native = _stereo_sine(550.0, duration_s, amp=0.22)
        music = _stereo_sine(130.0, duration_s, amp=0.22)

        mixed, stats = audio_adapter.mix_tracks(
            None,
            music=music,
            native_pcm=native,
            duration_s=duration_s,
            native_gain_db=0.0,
            music_gain_db=0.0,
        )
        assert stats["has_native"] is True
        assert stats["bed_below_voice_db"] is None
        assert stats["native_below_voice_db"] is None
        # Residual music = mixed - native (since native is unducked without voice)
        mid = slice(int(1.0 * sr), int(2.5 * sr))
        music_res = mixed[:, mid] - native[:, mid]
        native_rms = float(np.sqrt(np.mean(native[:, mid] ** 2)))
        music_rms = float(np.sqrt(np.mean(music_res ** 2)))
        sep_db = 20.0 * math.log10(native_rms / max(music_rms, 1e-12))
        # Balanced blend: native sits gently (~2-4 dB) above active music bed
        assert 1.5 <= sep_db <= 5.0

    def test_build_mixdown_mocked_ffmpeg_two_pass_loudnorm_with_native_visuals(self, tmp_path, monkeypatch):
        voice_wav = _make_speech_wave(tmp_path / "voice.wav", seconds=5.0)
        music_wav = _make_drop_music(tmp_path / "music.wav", seconds=8.0, drop_at=4.0)
        clip_mp4 = tmp_path / "harbour.mp4"
        clip_mp4.write_bytes(b"fake-mp4")
        out_wav = tmp_path / "master.wav"

        ffmpeg_calls: list[list[str]] = []

        def fake_ffprobe(args, *, timeout=60):
            return subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps({
                    "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "6.0"}],
                    "format": {"duration": "6.0"},
                }),
                stderr="",
            )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            ffmpeg_calls.append(list(args))
            if binary:
                src = Path(args[args.index("-i") + 1])
                if src.name == "harbour.mp4":
                    dur_s = float(args[args.index("-t") + 1])
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(500.0, dur_s, amp=0.2).T.astype(np.float32).tobytes(), stderr=b"")
                if src.name == "voice.wav":
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(240.0, 5.0, amp=0.35).T.astype(np.float32).tobytes(), stderr=b"")
                return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(110.0, 8.0, amp=0.25).T.astype(np.float32).tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-18.2", "input_tp": "-2.4", "input_lra": "6.0", "input_thresh": "-28.5", "target_offset": "0.2"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"[Parsed_loudnorm]\n{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(
                    args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.8 LU\n  Peak: -1.5 dBFS\n"
                )
            Path(args[-1]).write_bytes(make_wav_bytes(5.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", fake_ffprobe)
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=voice_wav,
            music_path=music_wav,
            native_visuals=[{"id": "v1", "source": str(clip_mp4), "kind": "video", "start": 0.0, "end": 5.0}],
            native_audio={"enabled": True, "gain_db": 0.0, "crossfade_s": 0.04, "duck_under_voice_db": -10.0, "highpass_hz": 80.0},
            duration_s=5.0,
            target_lufs=-14.0,
            duck_db=-16.0,
            clean_voice=False,
            work_dir=tmp_path / "work",
        )
        assert out_wav.is_file()
        assert res["has_voice"] is True and res["has_music"] is True and res["has_native"] is True
        assert res["native_clips_mixed"] == 1
        assert res["integrated_lufs"] == pytest.approx(-14.0, abs=0.1)
        assert res["true_peak_db"] == pytest.approx(-1.5, abs=0.1)
        assert res["bed_below_voice_db"] > res["native_below_voice_db"]

        # Confirm two-pass EBU R128 loudnorm (-14.0 LUFS / -2.0 dBTP) ran
        af_args = [c[c.index("-af") + 1] for c in ffmpeg_calls if "-af" in c]
        assert any("loudnorm=I=-14.0:TP=-2.0:" in af and "print_format=json" in af for af in af_args)
        assert any("loudnorm=I=-14.0:TP=-2.0:" in af and "linear=true" in af for af in af_args)

    def test_real_build_mixdown_native_video_and_music_hits_minus_14_lufs(self, tmp_path):
        """Real FFmpeg/FFprobe E2E: synthetic MP4 with diegetic audio + music bed -> -14.0 LUFS / -2.0 dBTP."""
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            pytest.skip("ffmpeg/ffprobe not installed")

        # Synthesize a real 5s MP4 with an AAC stereo audio track (500 Hz foley tone + 30 Hz rumble)
        sr = audio_adapter.SR
        t = np.arange(5 * sr, dtype=np.float64) / sr
        foley = 0.18 * np.sin(2.0 * math.pi * 500.0 * t) + 0.20 * np.sin(2.0 * math.pi * 30.0 * t)
        foley_wav = audio_adapter.write_wav(tmp_path / "foley.wav", np.vstack([foley, foley]))
        clip_mp4 = tmp_path / "harbour.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=0x112233:s=160x240:d=5:r=30",
                "-i", str(foley_wav),
                "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-shortest",
                str(clip_mp4),
            ],
            check=True,
            capture_output=True,
        )
        music_wav = _make_drop_music(tmp_path / "music.wav", seconds=8.0, drop_at=2.0)
        out_wav = tmp_path / "master-native.wav"

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=None,
            music_path=music_wav,
            native_visuals=[{"id": "v1", "source": str(clip_mp4), "kind": "video", "start": 0.0, "end": 5.0}],
            native_audio={"enabled": True, "gain_db": 0.0, "crossfade_s": 0.04, "duck_under_voice_db": -10.0, "highpass_hz": 80.0},
            duration_s=5.0,
            target_lufs=-14.0,
            work_dir=tmp_path / "work",
        )
        assert out_wav.is_file()
        assert res["has_voice"] is False and res["has_music"] is True and res["has_native"] is True
        assert res["native_clips_mixed"] == 1
        assert res["integrated_lufs"] is not None and abs(res["integrated_lufs"] - (-14.0)) <= 1.8
        assert res["true_peak_db"] is not None and res["true_peak_db"] <= -0.5

        # Also verify high-pass filter measurably attenuates 30 Hz rumble while preserving 500 Hz foley
        stem_hp, _ = audio_adapter.extract_visual_audio_stem(
            [{"id": "v1", "source": str(clip_mp4), "kind": "video", "start": 0.0, "end": 5.0}],
            duration_s=5.0,
            highpass_hz=80.0,
        )
        assert stem_hp is not None
        mid = stem_hp[0, sr:4 * sr]
        freqs = np.fft.rfftfreq(len(mid), 1.0 / sr)
        mag = np.abs(np.fft.rfft(mid))
        p30 = float(mag[int(np.argmin(np.abs(freqs - 30.0)))])
        p500 = float(mag[int(np.argmin(np.abs(freqs - 500.0)))])
        assert p500 > p30 * 5.0  # >14 dB attenuation of 30 Hz rumble relative to 500 Hz foley

    def test_build_mixdown_native_enabled_false_disables_native_pcm_and_visuals(self, tmp_path, monkeypatch):
        music_wav = _make_drop_music(tmp_path / "music.wav", seconds=4.0, drop_at=2.0)
        clip_mp4 = tmp_path / "clip.mp4"
        clip_mp4.write_bytes(b"fake")
        out_wav = tmp_path / "master.wav"
        probed = []

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", lambda args, **kw: probed.append(args))

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(140.0, 4.0, amp=0.2).T.astype(np.float32).tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-16.0", "input_tp": "-2.0", "input_lra": "4.0", "input_thresh": "-26.0", "target_offset": "0.0"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 4.0 LU\n  Peak: -1.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(4.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        res = audio_adapter.build_mixdown(
            out_wav,
            music_path=music_wav,
            native_pcm=_stereo_sine(500.0, 4.0, amp=0.3),
            native_visuals=[{"id": "v1", "source": str(clip_mp4), "kind": "video", "start": 0.0, "end": 4.0}],
            native_audio={"enabled": False},
            duration_s=4.0,
            clean_voice=False,
            work_dir=tmp_path / "work",
        )
        assert res["has_native"] is False
        assert res["native_clips_mixed"] == 0
        assert probed == []


class TestNativeAudioNineToolE2E:
    def _stage_video_account(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Cinema Brand", "language": "en",
            "presenter_mode": "footage_only", "voice": {"strategy": "none"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "cinematic-showcase"})["board"]["id"]
        return ws, acc, board

    def test_plan_check_accepts_and_validates_native_audio_and_visual_audio_fields(self, tmp_path):
        ws, acc, board = self._stage_video_account(tmp_path)
        # The plan names footage of the Account's own: the check refuses a visual whose file is missing.
        inbox = ws.for_account(acc).path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        for name in ("a.mp4", "b.mp4"):
            (inbox / name).write_bytes(corekit.mp4(8.0, 720, 1280))
        good_plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "bed", "job": "music", "prompt": "warm acoustic strings", "seconds": 10}],
            "edit": {
                "visuals": [
                    {"id": "v1", "source": "inbox/a.mp4", "kind": "video", "start": 0.0, "end": 4.0, "audio_post_s": 0.5, "audio_gain_db": 2.0},
                    {"id": "v2", "source": "inbox/b.mp4", "kind": "video", "start": 4.0, "end": 8.0, "in_s": 1.0, "audio_pre_s": 0.4, "audio_mute": False},
                ],
                "audio": {
                    "native_audio": {
                        "enabled": True,
                        "gain_db": -1.5,
                        "crossfade_s": 0.04,
                        "duck_under_voice_db": -10.0,
                        "highpass_hz": 80.0,
                    },
                },
            },
        }
        ok = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": good_plan})
        assert ok["ok"], ok
        assert not [w for w in ok["warnings"] if "is not a setting" in str(w)]

        # A name that nothing reads passed in silence: now the check names it, with every setting that there is
        odd = json.loads(json.dumps(good_plan))
        odd["edit"]["audio"].update({"music_ofset": 0.5, "musicc_file": "inbox/a.mp3"})
        said = [str(w) for w in tools.call(ws, "plan", {"action": "check", "account": acc, "plan": odd})["warnings"] if "is not a setting" in str(w)]
        assert len(said) == 2 and "`edit.audio.music_ofset`" in said[0] and "`music_cues` (music from a second on: {file, from_s, at_s" in said[0]
        assert "`music_file` is one" in said[1] and "These are read" not in said[1]

        # Unknown key in edit.audio.native_audio rejected with shape error
        bad_native = json.loads(json.dumps(good_plan))
        bad_native["edit"]["audio"]["native_audio"]["unknown_opt"] = 42
        res_bad_native = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_native})
        assert not res_bad_native["ok"]
        assert any(e["class"] == "shape" and "native_audio" in e["field"] for e in res_bad_native["errors"])

        # Negative audio_pre_s rejected with shape error
        bad_vis = json.loads(json.dumps(good_plan))
        bad_vis["edit"]["visuals"][1]["audio_pre_s"] = -0.2
        res_bad_vis = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_vis})
        assert not res_bad_vis["ok"]
        assert any(e["class"] == "shape" and "audio_pre_s" in e["field"] for e in res_bad_vis["errors"])

    def test_render_build_wires_native_audio_through_nine_tool_dispatch_with_mocked_ffmpeg(self, tmp_path, monkeypatch):
        ws, acc, board = self._stage_video_account(tmp_path)
        scoped = ws.for_account(acc)
        inbox = scoped.path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "shot1.mp4").write_bytes(mp4(6.0, 1080, 1920))
        (inbox / "shot2.mp4").write_bytes(mp4(6.0, 1080, 1920))
        (inbox / "muted.mp4").write_bytes(mp4(4.0, 1080, 1920))
        (inbox / "bed.wav").write_bytes(make_wav_bytes(10.0, channels=2, freq=140.0, amp=0.18))

        probed: list[str] = []
        decoded_windows: list[tuple[str, float, float]] = []
        renders: list[dict] = []

        def fake_ffprobe(args, *, timeout=60):
            if "a:0" in args:   # asked for its sound; the picture of every clip is looked at
                probed.append(Path(args[-1]).name)
            return subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps({
                    "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "6.0"}],
                    "format": {"duration": "6.0"},
                }),
                stderr="",
            )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                src = Path(args[args.index("-i") + 1])
                if "-ss" in args and "-t" in args:
                    ss = float(args[args.index("-ss") + 1])
                    dur = float(args[args.index("-t") + 1])
                    decoded_windows.append((src.name, ss, dur))
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(480.0, dur, amp=0.2).T.astype(np.float32).tobytes(), stderr=b"")
                return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(140.0, 10.0, amp=0.15).T.astype(np.float32).tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-19.0", "input_tp": "-3.0", "input_lra": "5.5", "input_thresh": "-29.0", "target_offset": "0.1"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"[Parsed_loudnorm]\n{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.5 LU\n  Peak: -1.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(9.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            renders.append(tl)
            blob = mp4(float(tl.get("duration_s") or 9.0), 1080, 1920)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft", "version": video_engine.EFFECTCRAFT_VERSION,
                "reason": "test", "fallback": False, "file": str(out_mp4),
                "bytes": len(blob), "duration_s": float(tl.get("duration_s") or 9.0),
                "width": 1080, "height": 1920, "fps": 30.0,
            }

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", fake_ffprobe)
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)
        monkeypatch.setattr(video_engine, "render_timeline", fake_render)

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Harbour dusk."}],
            "edit": {
                "fps": 30,
                "visuals": [
                    {"id": "v1", "source": "inbox/shot1.mp4", "kind": "video", "start": 0.0, "end": 4.0, "audio_post_s": 0.5},
                    {"id": "v2", "source": "inbox/shot2.mp4", "kind": "video", "start": 4.0, "end": 7.0, "in_s": 1.0, "audio_pre_s": 0.5, "audio_gain_db": 2.0},
                    {"id": "v3", "source": "inbox/muted.mp4", "kind": "video", "start": 7.0, "end": 9.0, "audio_mute": True},
                ],
                "audio": {
                    "music_file": "inbox/bed.wav",
                    "clean_voice": False,
                    "native_audio": {
                        "enabled": True,
                        "gain_db": -1.0,
                        "crossfade_s": 0.04,
                        "duck_under_voice_db": -10.0,
                        "highpass_hz": 80.0,
                    },
                },
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        run_id = checked["run"]["id"]

        built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert built["ok"], built
        assert len(renders) == 1

        # Muted clip was never probed; shot1 and shot2 were probed and decoded with exact J/L windows
        assert probed == ["shot1.mp4", "shot2.mp4"]
        assert decoded_windows == [("shot1.mp4", 0.0, 4.5), ("shot2.mp4", 0.5, 3.5)]

        # Rendered timeline carries mix_file + compiled native_audio + visual audio fields
        rendered_tl = renders[0]
        assert rendered_tl["tracks"]["audio"]["mix_file"].endswith(".wav")
        assert rendered_tl["tracks"]["audio"]["native_audio"]["enabled"] is True
        assert rendered_tl["tracks"]["visuals"][1]["audio_pre_s"] == 0.5
        assert rendered_tl["tracks"]["visuals"][2]["audio_mute"] is True

        # run.json records native mix telemetry
        run_state = files.run(scoped, run_id)
        audio_mix = run_state["video_outputs"][0]["audio_mix"]
        assert audio_mix["has_native"] is True
        assert audio_mix["native_clips_mixed"] == 2
        assert audio_mix["integrated_lufs"] == pytest.approx(-14.0, abs=0.1)

    def test_render_build_native_only_all_silent_clips_skips_mixdown_cleanly(self, tmp_path, monkeypatch):
        """When native_audio is enabled without voice/music and every video clip has no audio stream,
        `render build` finishes cleanly without raising or crashing."""
        ws, acc, board = self._stage_video_account(tmp_path)
        scoped = ws.for_account(acc)
        inbox = scoped.path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "silent.mp4").write_bytes(mp4(4.0, 1080, 1920))

        monkeypatch.setattr(
            audio_adapter,
            "_run_ffprobe",
            lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=json.dumps({"streams": []}), stderr=""),
        )
        renders: list[dict] = []

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            renders.append(tl)
            blob = mp4(4.0, 1080, 1920)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft", "version": video_engine.EFFECTCRAFT_VERSION,
                "reason": "test", "fallback": False, "file": str(out_mp4),
                "bytes": len(blob), "duration_s": 4.0, "width": 1080, "height": 1920, "fps": 30.0,
            }

        monkeypatch.setattr(video_engine, "render_timeline", fake_render)

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Silent clip."}],
            "edit": {
                "visuals": [{"id": "v1", "source": "inbox/silent.mp4", "kind": "video", "start": 0.0, "end": 4.0}],
                "audio": {"native_audio": {"enabled": True}},
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        built = tools.call(ws, "render", {"account": acc, "run": checked["run"]["id"], "action": "build"})
        assert built["ok"], built
        assert len(renders) == 1
        assert "mix_file" not in renders[0]["tracks"]["audio"]

    def test_render_build_three_tier_voice_native_music_telemetry_via_nine_tool_dispatch(self, tmp_path, monkeypatch):
        """End-to-end 9-tool dispatch with voice + native clip audio + music records strict three-tier
        separation (`bed_below_voice_db > native_below_voice_db > 0`) on `run.json`."""
        ws, acc, board = self._stage_video_account(tmp_path)
        scoped = ws.for_account(acc)
        inbox = scoped.path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "vo.wav").write_bytes(make_wav_bytes(5.0, channels=2, freq=260.0, amp=0.35))
        (inbox / "bed.wav").write_bytes(make_wav_bytes(6.0, channels=2, freq=120.0, amp=0.22))
        (inbox / "clip.mp4").write_bytes(mp4(5.0, 1080, 1920))

        monkeypatch.setattr(
            audio_adapter,
            "_run_ffprobe",
            lambda args, **kw: subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps({
                    "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "5.0"}],
                    "format": {"duration": "5.0"},
                }),
                stderr="",
            ),
        )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                src = Path(args[args.index("-i") + 1])
                if src.name == "clip.mp4":
                    dur = float(args[args.index("-t") + 1])
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(520.0, dur, amp=0.22).T.astype(np.float32).tobytes(), stderr=b"")
                if src.name == "vo.wav":
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(260.0, 5.0, amp=0.4).T.astype(np.float32).tobytes(), stderr=b"")
                return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(120.0, 6.0, amp=0.22).T.astype(np.float32).tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-18.0", "input_tp": "-2.5", "input_lra": "5.0", "input_thresh": "-28.0", "target_offset": "0.0"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.0 LU\n  Peak: -1.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(5.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            blob = mp4(5.0, 1080, 1920)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft", "version": video_engine.EFFECTCRAFT_VERSION,
                "reason": "test", "fallback": False, "file": str(out_mp4),
                "bytes": len(blob), "duration_s": 5.0, "width": 1080, "height": 1920, "fps": 30.0,
            }

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)
        monkeypatch.setattr(video_engine, "render_timeline", fake_render)

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Studio frame."}],
            "edit": {
                "visuals": [{"id": "v1", "source": "inbox/clip.mp4", "kind": "video", "start": 0.0, "end": 5.0}],
                "audio": {
                    "voice_file": "inbox/vo.wav",
                    "music_file": "inbox/bed.wav",
                    "music_duck_db": -16.0,
                    "clean_voice": False,
                    "native_audio": {"enabled": True, "duck_under_voice_db": -10.0},
                },
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        run_id = checked["run"]["id"]
        built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert built["ok"], built
        mix = files.run(scoped, run_id)["video_outputs"][0]["audio_mix"]
        assert mix["has_voice"] is True and mix["has_native"] is True and mix["has_music"] is True
        assert mix["bed_below_voice_db"] > mix["native_below_voice_db"] > 0.0


# --- 7. Multi-Cue Music Beds, Mix Automation & Manner Sound Policy / (#93) --------------


class TestMusicCuesAndMixAutomationDSP:
    def test_render_music_cues_applies_from_s_at_s_duration_s_gain_db_and_smooth_fades(self):
        sr = audio_adapter.SR
        # Track A: quiet [0..2s] (amp 0.05), loud [2..6s] (amp 0.40)
        n_a = 6 * sr
        track_a = np.full((2, n_a), 0.05, dtype=np.float64)
        track_a[:, 2 * sr:] = 0.40
        # Track B: constant 0.20 for 6s
        track_b = np.full((2, 6 * sr), 0.20, dtype=np.float64)

        cues = [
            {
                "pcm": track_a,
                "from_s": 2.0,      # skips quiet intro -> enters directly into 0.40 section
                "at_s": 0.5,
                "duration_s": 3.0,  # active on [0.5s, 3.5s]
                "gain_db": -6.0,    # 0.40 * db2lin(-6) ~= 0.2005
                "fade_in_s": 0.4,
                "fade_out_s": 0.4,
            },
            {
                "pcm": track_b,
                "from_s": 0.0,
                "at_s": 3.5,
                "duration_s": 2.5,  # active on [3.5s, 6.0s]
                "gain_db": 0.0,     # amp 0.20
                "fade_in_s": 0.2,
                "fade_out_s": 0.5,
            },
        ]
        stem, stats = audio_adapter.render_music_cues(cues, duration_s=6.5)
        assert stem is not None
        assert stem.shape == (2, int(6.5 * sr))
        assert stats["rendered_count"] == 2

        expected_a = 0.40 * audio_adapter.db2lin(-6.0)
        # Silent before cue 1 starts at 0.5s
        assert np.max(np.abs(stem[:, :int(0.49 * sr)])) < 1e-6
        # Raised-cosine fade-in on cue 1: 0 at 0.5s, ~0.5x at midpoint (0.7s), full at 1.5s
        assert stem[0, int(0.5 * sr)] == pytest.approx(0.0, abs=1e-6)
        assert stem[0, int(0.7 * sr)] == pytest.approx(0.5 * expected_a, abs=0.005)
        assert stem[0, int(1.5 * sr)] == pytest.approx(expected_a, abs=1e-3)
        # Raised-cosine fade-out on cue 1: ~0.5x at 3.3s
        assert stem[0, int(3.3 * sr)] == pytest.approx(0.5 * expected_a, abs=0.005)
        # Cue 2 active at full 0.20 in its middle (4.5s), fading smoothly at 5.75s, silent after 6.0s
        assert stem[0, int(4.5 * sr)] == pytest.approx(0.20, abs=1e-3)
        assert stem[0, int(5.75 * sr)] == pytest.approx(0.10, abs=0.005)
        assert np.max(np.abs(stem[:, int(6.05 * sr):])) < 1e-6

    def test_overlapping_music_cues_crossfade_and_automation_covers_voice_legacy_bed_and_clamped_ramps(self):
        sr = audio_adapter.SR
        # 1. Overlapping cues crossfade smoothly across [2.0s, 3.0s]
        c1 = np.full((2, 4 * sr), 0.20, dtype=np.float64)
        c2 = np.full((2, 4 * sr), 0.40, dtype=np.float64)
        bed, stats = audio_adapter.render_music_cues(
            [
                {"pcm": c1, "from_s": 0.0, "at_s": 0.0, "duration_s": 3.0, "fade_in_s": 0.0, "fade_out_s": 1.0},
                {"pcm": c2, "from_s": 0.0, "at_s": 2.0, "duration_s": 3.0, "fade_in_s": 1.0, "fade_out_s": 0.0},
            ],
            duration_s=5.0,
        )
        assert bed is not None and stats["rendered_count"] == 2
        # At midpoint t=2.5s: 0.5 * 0.20 + 0.5 * 0.40 = 0.30
        assert bed[0, int(2.5 * sr)] == pytest.approx(0.30, abs=0.005)

        # 2. Automation targeting "voice" + clamped attack+release > span + zero-ramp step on legacy single music bed
        voice = np.full((2, 4 * sr), 0.30, dtype=np.float64)
        legacy_music = np.full((2, 4 * sr), 0.20, dtype=np.float64)
        mixed_v, stats_v = audio_adapter.mix_tracks(
            voice,
            mix_automation=[
                # attack_s (1.0) + release_s (1.0) > span (1.0) -> scales smoothly to 0.5s up / 0.5s down, apex at 1.5s
                {"stem": "voice", "start_s": 1.0, "end_s": 2.0, "attack_s": 1.0, "release_s": 1.0, "gain_db": -6.0},
            ],
            duration_s=4.0,
        )
        assert stats_v["automation_windows_applied"] == 1
        assert mixed_v[0, int(0.5 * sr)] == pytest.approx(0.30, abs=1e-3)
        assert mixed_v[0, int(1.5 * sr)] == pytest.approx(0.30 * audio_adapter.db2lin(-6.0), abs=0.005)
        assert mixed_v[0, int(2.5 * sr)] == pytest.approx(0.30, abs=1e-3)

        # Zero attack/release step on legacy single-track music bed (100% backward compat + automation)
        mixed_legacy, stats_legacy = audio_adapter.mix_tracks(
            None,
            music=legacy_music,
            mix_automation=[
                {"stem": "music", "start_s": 1.5, "end_s": 2.5, "attack_s": 0.0, "release_s": 0.0, "gain_db": -12.0},
            ],
            duration_s=4.0,
            music_gain_db=0.0,
            music_in_s=0.0,
        )
        assert stats_legacy["automation_windows_applied"] == 1
        assert mixed_legacy[0, int(1.0 * sr)] == pytest.approx(0.20, abs=1e-3)
        assert mixed_legacy[0, int(2.0 * sr)] == pytest.approx(0.20 * audio_adapter.db2lin(-12.0), abs=1e-3)
        assert mixed_legacy[0, int(3.0 * sr)] == pytest.approx(0.20, abs=1e-3)

    def test_build_mixdown_reuses_cleaned_bed_when_multiple_cues_slice_same_track(self, tmp_path, monkeypatch):
        sr = audio_adapter.SR
        shared_track = tmp_path / "shared.wav"
        shared_track.write_bytes(b"fake-shared")
        out_wav = tmp_path / "master.wav"
        loudnorm_inputs: list[str] = []

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                return subprocess.CompletedProcess(
                    args, 0, stdout=_stereo_sine(150.0, 10.0, amp=0.22).T.astype(np.float32).tobytes(), stderr=b""
                )
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                loudnorm_inputs.append(Path(args[args.index("-i") + 1]).name)
                payload = json.dumps({"input_i": "-20.0", "input_tp": "-2.5", "input_lra": "5.0", "input_thresh": "-30.0", "target_offset": "0.0"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.0 LU\n  Peak: -2.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(6.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        res = audio_adapter.build_mixdown(
            out_wav,
            music_cues=[
                {"file": shared_track, "from_s": 0.0, "at_s": 0.0, "duration_s": 3.0, "fade_in_s": 0.1, "fade_out_s": 0.2},
                {"file": shared_track, "from_s": 5.0, "at_s": 3.0, "duration_s": 3.0, "fade_in_s": 0.2, "fade_out_s": 0.2},
            ],
            duration_s=6.0,
            clean_voice=True,
            work_dir=tmp_path / "work",
        )
        assert res["music_cues_mixed"] == 2
        # shared.wav cleaned ONCE (not twice), plus final mix-raw.wav loudnorm
        assert loudnorm_inputs.count("shared.wav") == 1
        assert loudnorm_inputs.count("mix-raw.wav") == 1

    def test_real_build_mixdown_multi_cue_automation_and_kit_sfx_hits_minus_14_lufs(self, tmp_path):
        """Real FFmpeg E2E: 2 music cues + mix_automation + real Kit riser WAV -> -14.0 LUFS / -2.0 dBTP."""
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")
        kit_riser = data.sound("riser")
        assert kit_riser is not None and kit_riser.is_file()

        act1 = _make_drop_music(tmp_path / "act1.wav", seconds=8.0, drop_at=4.0)
        act2 = _make_drop_music(tmp_path / "act2.wav", seconds=8.0, drop_at=2.0)
        out_wav = tmp_path / "master-cued.wav"

        res = audio_adapter.build_mixdown(
            out_wav,
            music_cues=[
                {"file": act1, "from_s": 4.0, "at_s": 0.0, "duration_s": 3.5, "gain_db": 0.0, "fade_in_s": 0.2, "fade_out_s": 0.5},
                {"file": act2, "from_s": 2.0, "at_s": 3.0, "duration_s": 3.0, "gain_db": 1.0, "fade_in_s": 0.5, "fade_out_s": 0.4},
            ],
            mix_automation=[
                {"stem": "music", "start_s": 1.0, "end_s": 2.5, "attack_s": 0.2, "release_s": 0.2, "gain_db": -10.0, "reason": "pause"},
            ],
            sfx_paths=[(kit_riser, 2.5)],
            duration_s=6.0,
            target_lufs=-14.0,
            work_dir=tmp_path / "work",
        )
        assert out_wav.is_file()
        assert res["has_music"] is True
        assert res["music_cues_mixed"] == 2
        assert res["automation_windows_applied"] == 1
        assert res["sfx_count"] == 1
        assert res["integrated_lufs"] is not None and abs(res["integrated_lufs"] - (-14.0)) <= 1.8
        assert res["true_peak_db"] is not None and res["true_peak_db"] <= -0.5

    def test_mix_tracks_applies_mix_automation_smooth_attack_hold_release_to_music_and_native(self):
        sr = audio_adapter.SR
        duration_s = 8.0
        music = np.full((2, int(duration_s * sr)), 0.30, dtype=np.float64)
        native = np.full((2, int(duration_s * sr)), 0.15, dtype=np.float64)

        # Dip music by -12 dB during [2.0, 5.0] (attack 0.5s, release 0.5s)
        # while boosting native by +6 dB during [2.5, 4.5] (attack 0.25s, release 0.25s)
        automation = [
            {"stem": "music", "start_s": 2.0, "end_s": 5.0, "attack_s": 0.5, "release_s": 0.5, "gain_db": -12.0, "reason": "foley reveal"},
            {"stem": "native", "start_s": 2.5, "end_s": 4.5, "attack_s": 0.25, "release_s": 0.25, "gain_db": 6.0, "reason": "lift footsteps"},
        ]

        # 1. Isolate music automation (no native/voice)
        mixed_m, stats_m = audio_adapter.mix_tracks(
            None,
            music_cues=[{"pcm": music, "at_s": 0.0, "duration_s": duration_s}],
            mix_automation=automation,
            duration_s=duration_s,
            music_gain_db=0.0,
        )
        assert stats_m["automation_windows_applied"] == 1
        assert stats_m["music_cues_mixed"] == 1
        # Untouched before 2.0s and after 5.0s
        assert mixed_m[0, int(1.0 * sr)] == pytest.approx(0.30, abs=1e-3)
        assert mixed_m[0, int(6.0 * sr)] == pytest.approx(0.30, abs=1e-3)
        # Attack midpoint at 2.25s: -6 dB
        assert mixed_m[0, int(2.25 * sr)] == pytest.approx(0.30 * audio_adapter.db2lin(-6.0), abs=0.005)
        # Hold plateau [2.5s, 4.5s]: exact -12 dB
        assert mixed_m[0, int(3.5 * sr)] == pytest.approx(0.30 * audio_adapter.db2lin(-12.0), abs=1e-3)
        # Release midpoint at 4.75s: -6 dB
        assert mixed_m[0, int(4.75 * sr)] == pytest.approx(0.30 * audio_adapter.db2lin(-6.0), abs=0.005)

        # 2. Isolate native automation (no music/voice)
        mixed_n, stats_n = audio_adapter.mix_tracks(
            None,
            native_pcm=native,
            mix_automation=automation,
            duration_s=duration_s,
            native_gain_db=0.0,
        )
        assert stats_n["automation_windows_applied"] == 1
        assert mixed_n[0, int(1.0 * sr)] == pytest.approx(0.15, abs=1e-3)
        assert mixed_n[0, int(3.5 * sr)] == pytest.approx(0.15 * audio_adapter.db2lin(6.0), abs=1e-3)
        assert mixed_n[0, int(6.0 * sr)] == pytest.approx(0.15, abs=1e-3)

    def test_build_mixdown_mocked_ffmpeg_renders_music_cues_and_mix_automation_before_loudnorm(self, tmp_path, monkeypatch):
        sr = audio_adapter.SR
        cue1_wav = tmp_path / "act1.wav"
        cue2_wav = tmp_path / "act2.wav"
        cue1_wav.write_bytes(b"fake-act1")
        cue2_wav.write_bytes(b"fake-act2")
        out_wav = tmp_path / "master.wav"

        # Act 1 PCM: quiet [0..2s] (0.04), loud [2..6s] (0.30)
        act1_pcm = np.full((6 * sr, 2), 0.04, dtype=np.float32)
        act1_pcm[2 * sr:, :] = 0.30
        act2_pcm = np.full((6 * sr, 2), 0.25, dtype=np.float32)

        ffmpeg_calls: list[list[str]] = []

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            ffmpeg_calls.append(list(args))
            if binary:
                src = Path(args[args.index("-i") + 1])
                if src.name == "act1.wav":
                    return subprocess.CompletedProcess(args, 0, stdout=act1_pcm.tobytes(), stderr=b"")
                return subprocess.CompletedProcess(args, 0, stdout=act2_pcm.tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-17.5", "input_tp": "-2.1", "input_lra": "5.0", "input_thresh": "-27.5", "target_offset": "0.1"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.0 LU\n  Peak: -2.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(8.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        work = tmp_path / "work"
        res = audio_adapter.build_mixdown(
            out_wav,
            music_cues=[
                {"file": cue1_wav, "from_s": 2.0, "at_s": 0.0, "duration_s": 4.0, "gain_db": 0.0, "fade_in_s": 0.2, "fade_out_s": 0.2},
                {"file": cue2_wav, "from_s": 0.0, "at_s": 4.0, "duration_s": 4.0, "gain_db": 0.0, "fade_in_s": 0.2, "fade_out_s": 0.2},
            ],
            mix_automation=[
                {"stem": "music", "start_s": 1.0, "end_s": 3.0, "attack_s": 0.2, "release_s": 0.2, "gain_db": -12.0, "reason": "pause"},
            ],
            duration_s=8.0,
            clean_voice=False,
            work_dir=work,
        )
        assert res["has_music"] is True
        assert res["music_cues_mixed"] == 2
        assert res["automation_windows_applied"] == 1
        assert res["integrated_lufs"] == pytest.approx(-14.0, abs=0.1)
        assert res["true_peak_db"] == pytest.approx(-2.5, abs=0.1)

        # Inspect pre-loudnorm mix-raw.wav directly to confirm automation curve ran BEFORE loudnorm
        raw_wav = work / "mix-raw.wav"
        assert raw_wav.is_file()
        with wave.open(str(raw_wav), "rb") as w:
            raw_frames = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).astype(np.float64) / 32767.0
        # t=0.5s: cue 1 full level (~0.30, proving from_s=2.0 skipped quiet 0.04 intro)
        assert raw_frames[int(0.5 * sr), 0] == pytest.approx(0.30, abs=0.01)
        # t=2.0s: inside -12 dB automation hold plateau (~0.075)
        assert raw_frames[int(2.0 * sr), 0] == pytest.approx(0.30 * audio_adapter.db2lin(-12.0), abs=0.01)
        # t=5.5s: cue 2 full level (~0.25)
        assert raw_frames[int(5.5 * sr), 0] == pytest.approx(0.25, abs=0.01)

        # Confirm two-pass EBU R128 loudnorm (-14.0 LUFS / -2.0 dBTP) ran after writing mix-raw.wav
        af_args = [c[c.index("-af") + 1] for c in ffmpeg_calls if "-af" in c]
        assert any("loudnorm=I=-14.0:TP=-2.0:" in af and "print_format=json" in af for af in af_args)
        assert any("loudnorm=I=-14.0:TP=-2.0:" in af and "linear=true" in af for af in af_args)


class TestMannerSoundPolicyAndMultiCueNineToolE2E:
    def _stage(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Harbour Cinema", "language": "en",
            "presenter_mode": "footage_only", "voice": {"strategy": "none"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
        return ws, acc, board

    def test_plan_check_enforces_sfx_policy_and_validates_music_cues_and_mix_automation(self, tmp_path):
        ws, acc, board = self._stage(tmp_path)
        # The plan names footage of the Account's own: the check refuses a visual whose file is missing.
        inbox = ws.for_account(acc).path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        for name in ("shot1.mp4",):
            (inbox / name).write_bytes(corekit.mp4(8.0, 720, 1280))

        base_plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Harbour at dusk."}],
            "edit": {
                "visuals": [{"id": "v1", "source": "inbox/shot1.mp4", "kind": "video", "start": 0.0, "end": 8.0}],
                "audio": {
                    "music_cues": [
                        {"file": "inbox/act1.wav", "from_s": 2.0, "at_s": 0.0, "duration_s": 4.0, "gain_db": -1.0, "fade_in_s": 0.3, "fade_out_s": 0.5},
                        {"file": "inbox/act2.wav", "from_s": 0.0, "at_s": 4.0, "duration_s": 4.0, "gain_db": 0.0, "fade_in_s": 0.5, "fade_out_s": 0.8},
                    ],
                    "mix_automation": [
                        {"stem": "music", "start_s": 2.0, "end_s": 4.0, "attack_s": 0.3, "release_s": 0.4, "gain_db": -10.0, "reason": "foley dip"},
                    ],
                    "sfx": [{"kind": "riser", "at": 3.5}],
                },
            },
        }

        # 1. Under default kit_allowed -> passes!
        ok = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": base_plan})
        assert ok["ok"], ok

        # 2. Unknown Kit kind rejected with reference error + allowed kinds
        bad_kind = json.loads(json.dumps(base_plan))
        bad_kind["edit"]["audio"]["sfx"] = [{"kind": "dragon_roar", "at": 2.0}]
        res_unknown = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_kind})
        assert not res_unknown["ok"]
        assert any(e["class"] == "reference" and "sfx" in e["field"] and "whoosh" in (e.get("allowed") or []) for e in res_unknown["errors"])

        # 3. Invalid mix_automation (end_s <= start_s) rejected with shape error
        bad_auto = json.loads(json.dumps(base_plan))
        bad_auto["edit"]["audio"]["mix_automation"][0]["end_s"] = 1.0
        res_auto = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_auto})
        assert not res_auto["ok"]
        assert any(e["class"] == "shape" and "mix_automation" in e["field"] for e in res_auto["errors"])

        # 4. Patch Manner to diegetic_only and none -> kind-only SFX cleanly rejected with policy error!
        for strict_policy in ("diegetic_only", "none"):
            patched = tools.call(ws, "style", {
                "action": "patch", "account": acc, "board": board,
                "manner_patch": {"sound": {"sfx_policy": strict_policy}},
                "reason": f"Enforce {strict_policy} sound policy",
            })
            assert patched["ok"], patched
            refused = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": base_plan})
            assert not refused["ok"]
            assert any(e["class"] == "policy" and "sfx" in e["field"] for e in refused["errors"])

            # Removing kind-only SFX passes cleanly
            no_sfx = json.loads(json.dumps(base_plan))
            no_sfx["edit"]["audio"]["sfx"] = []
            ok_clean = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": no_sfx})
            assert ok_clean["ok"], ok_clean

            # Explicit workspace diegetic file SFX is still accepted under diegetic_only/none
            exp_sfx = json.loads(json.dumps(base_plan))
            exp_sfx["edit"]["audio"]["sfx"] = [{"kind": "foley", "file": "inbox/door.wav", "at": 2.0}]
            ok_exp = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": exp_sfx})
            assert ok_exp["ok"], ok_exp

        # 5. Traversal in music_cues.file and empty SFX entry rejected cleanly
        bad_trav = json.loads(json.dumps(base_plan))
        bad_trav["edit"]["audio"]["sfx"] = []
        bad_trav["edit"]["audio"]["music_cues"][0]["file"] = "../escape.wav"
        res_trav = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_trav})
        assert not res_trav["ok"]
        assert any(e["class"] == "file" and "music_cues" in e["field"] for e in res_trav["errors"])

        empty_sfx = json.loads(json.dumps(base_plan))
        empty_sfx["edit"]["audio"]["sfx"] = [{"at": 1.0}]
        res_empty = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": empty_sfx})
        assert not res_empty["ok"]
        assert any(e["class"] == "shape" and "sfx" in e["field"] for e in res_empty["errors"])

    def test_render_build_wires_music_cues_mix_automation_kit_sfx_and_manner_native_audio_e2e(self, tmp_path, monkeypatch):
        ws, acc, board = self._stage(tmp_path)
        # Patch Manner: preserve native clip audio + minimal Kit SFX allowed
        patched = tools.call(ws, "style", {
            "action": "patch", "account": acc, "board": board,
            "manner_patch": {"sound": {"native_audio": "preserve", "sfx_policy": "minimal"}},
            "reason": "Preserve native foley and allow minimal Kit SFX",
        })
        assert patched["ok"], patched

        scoped = ws.for_account(acc)
        inbox = scoped.path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "harbour.mp4").write_bytes(mp4(8.0, 1080, 1920))
        (inbox / "act1.wav").write_bytes(make_wav_bytes(6.0, channels=2, freq=120.0, amp=0.22))
        (inbox / "act2.wav").write_bytes(make_wav_bytes(6.0, channels=2, freq=180.0, amp=0.22))

        decoded_files: list[str] = []
        probed_files: list[str] = []
        renders: list[dict] = []

        def fake_ffprobe(args, *, timeout=60):
            if "a:0" in args:
                probed_files.append(Path(args[-1]).name)
            return subprocess.CompletedProcess(
                args, 0,
                stdout=json.dumps({
                    "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "8.0"}],
                    "format": {"duration": "8.0"},
                }),
                stderr="",
            )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                src = Path(args[args.index("-i") + 1])
                decoded_files.append(src.name)
                if "-t" in args:
                    dur = float(args[args.index("-t") + 1])
                    return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(480.0, dur, amp=0.2).T.astype(np.float32).tobytes(), stderr=b"")
                return subprocess.CompletedProcess(args, 0, stdout=_stereo_sine(140.0, 6.0, amp=0.2).T.astype(np.float32).tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-18.0", "input_tp": "-2.5", "input_lra": "5.0", "input_thresh": "-28.0", "target_offset": "0.0"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.0 LU\n  Peak: -1.5 dBFS\n")
            Path(args[-1]).write_bytes(make_wav_bytes(8.0, channels=2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            renders.append(tl)
            blob = mp4(8.0, 1080, 1920)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft", "version": video_engine.EFFECTCRAFT_VERSION,
                "reason": "test", "fallback": False, "file": str(out_mp4),
                "bytes": len(blob), "duration_s": 8.0, "width": 1080, "height": 1920, "fps": 30.0,
            }

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", fake_ffprobe)
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)
        monkeypatch.setattr(video_engine, "render_timeline", fake_render)

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Harbour scene."}],
            "edit": {
                "visuals": [{"id": "v1", "source": "inbox/harbour.mp4", "kind": "video", "start": 0.0, "end": 8.0}],
                "audio": {
                    # Intentionally NO native_audio block -> must inherit Manner sound.native_audio: "preserve"!
                    "clean_voice": False,
                    "music_cues": [
                        {"file": "inbox/act1.wav", "from_s": 1.0, "at_s": 0.0, "duration_s": 4.0, "gain_db": -1.0, "fade_in_s": 0.2, "fade_out_s": 0.4},
                        {"file": "inbox/act2.wav", "from_s": 0.5, "at_s": 4.0, "duration_s": 4.0, "gain_db": 0.0, "fade_in_s": 0.4, "fade_out_s": 0.6},
                    ],
                    "mix_automation": [
                        {"stem": "music", "start_s": 2.0, "end_s": 4.0, "attack_s": 0.2, "release_s": 0.3, "gain_db": -10.0, "reason": "harbour water"},
                    ],
                    "sfx": [{"kind": "riser", "at": 3.5}],
                },
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        run_id = checked["run"]["id"]

        built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert built["ok"], built
        assert len(renders) == 1

        # Inherited native_audio probed harbour.mp4; resolved Kit riser.wav + act1/act2 decoded
        assert probed_files == ["harbour.mp4"]
        assert "riser.wav" in decoded_files
        assert "act1.wav" in decoded_files
        assert "act2.wav" in decoded_files

        tl = renders[0]
        assert tl["tracks"]["audio"]["native_audio"]["enabled"] is True
        assert tl["tracks"]["audio"]["sfx"][0]["kit_sound"] == "riser"
        assert tl["tracks"]["audio"]["mix_file"].endswith(".wav")

        mix = files.run(scoped, run_id)["video_outputs"][0]["audio_mix"]
        assert mix["has_native"] is True
        assert mix["native_clips_mixed"] == 1
        assert mix["has_music"] is True
        assert mix["music_cues_mixed"] == 2
        assert mix["automation_windows_applied"] == 1
        assert mix["sfx_count"] == 1



