#!/usr/bin/env python3
"""Permanent Pleasant Storytelling & Motion SFX Library Builder.

Generates, studio-normalizes, and catalogs reusable pleasant SFX in `kit/sounds/`
using BytePlus Seed Audio 1.5 (`dola-seed-audio-1-5-261128`) so `faceless-story`,
motion graphics, and editorial films have rich per-element sound design at `$0`
marginal cost — plus an `add` subcommand to mint new sounds whenever a scene needs
an effect not yet in the library.

All sounds are normalized to the `kit/sounds/SOURCES.md` broadcast spec:
- 48 kHz mono 16-bit PCM WAV
- 45 Hz high-pass filter, trimmed leading/trailing dead air, crisp anti-click fades
- Active loud-part RMS (10 ms blocks within 30 dB of peak) normalized to `-20 dBFS`
- Peak safely capped under `0.88` (zero clipping)

Usage:
    .venv/bin/python tools/sfx_library.py build-core
    .venv/bin/python tools/sfx_library.py add --name bell-ding-1 --category accent \
        --use "Warm brass desk bell ding" --prompt "Single pleasant warm brass desk bell ding..."
    .venv/bin/python tools/sfx_library.py catalog
    .venv/bin/python tools/sfx_library.py audition --out /tmp/sfx_audition.wav
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.audio import HIT_LANDS, hit_point  # noqa: E402
from adapters.providers import byteplus  # noqa: E402

SR = 48000
TARGET_LOUD_RMS_DBFS = -20.0
MAX_PEAK = 0.88
SOUNDS_DIR = ROOT / "kit" / "sounds"
CATALOG_PATH = SOUNDS_DIR / "CATALOG.json"

CORE_STORY_SFX: list[dict[str, Any]] = [
    {
        "name": "whip-1",
        "category": "transition",
        "max_s": 0.48,
        "use": "Fast smooth airy camera whip-pan swoosh between room views or subjects",
        "prompt": "Single fast, smooth, pleasant airy camera whip-pan swoosh transition sound effect, warm organic breeze sweep, crisp modern documentary editing transition, clean dry studio sound, no music, no voice, no harsh hiss, 0.35 seconds",
    },
    {
        "name": "whip-2",
        "category": "transition",
        "max_s": 0.48,
        "use": "Alternate crisp directional camera swish transition so consecutive whip cuts never sound identical",
        "prompt": "Single crisp pleasant directional fabric and air swish transition sound effect for snappy camera cut, soft warm low-mid body, clean studio motion graphics sound, no music, no voice, 0.35 seconds",
    },
    {
        "name": "plunge-1",
        "category": "transition",
        "max_s": 1.05,
        "use": "Dramatic downward vertical camera plunge through floorboards or down a cutaway shaft",
        "prompt": "Single dramatic smooth downward camera plunge whoosh descending deep underground, warm resonant air rush pitching gently downward, pleasant cinematic cartoon documentary transition, clean dry sound, no music, no voice, 0.9 seconds",
    },
    {
        "name": "crane-up-1",
        "category": "transition",
        "max_s": 0.95,
        "use": "Sweeping upward camera crane-up or pullback transition rising back to the surface",
        "prompt": "Single sweeping pleasant upward rising air whoosh transition sound effect pitching softly upward like a smooth camera crane rising up, warm airy sheen, clean studio sound, no music, no voice, 0.8 seconds",
    },
    {
        "name": "zoom-in-1",
        "category": "camera",
        "max_s": 0.42,
        "use": "Snappy kinetic camera zoom punch-in onto character eyes or key prop",
        "prompt": "Single crisp snappy short camera zoom-in air pop swoosh, tight pleasant warm kinetic focus snap for animation punch-in, clean dry studio sound, no music, no voice, 0.3 seconds",
    },
    {
        "name": "zoom-out-1",
        "category": "camera",
        "max_s": 0.65,
        "use": "Expanding camera pull-out reveal swoosh uncovering a wider scene or cutaway",
        "prompt": "Single smooth expanding airy camera pull-out reveal whoosh, warm gentle breathing sweep opening outward, pleasant animation documentary sound, clean dry studio, no music, no voice, 0.55 seconds",
    },
    {
        "name": "pop-1",
        "category": "cartoon",
        "max_s": 0.38,
        "use": "Warm organic wooden bubble pop for comic speech bubbles, badges, or character pops",
        "prompt": "Single crisp, pleasant, warm wooden pop sound effect like a cartoon comic speech bubble appearing on screen, clean dry studio recording, no music, no voice, short 0.25 second sound",
    },
    {
        "name": "pop-2",
        "category": "cartoon",
        "max_s": 0.38,
        "use": "Brighter pleasant cartoon bloop pop alternate take for consecutive UI or character pop-ins",
        "prompt": "Single light pleasant rounded hollow cartoon bubble bloop pop sound effect, playful warm studio foley, clean dry recording, no music, no voice, 0.25 seconds",
    },
    {
        "name": "scroll-1",
        "category": "paper",
        "max_s": 0.65,
        "use": "Antique rolled parchment scroll unfurling smoothly at top of frame",
        "prompt": "Single crisp pleasant heavy parchment paper scroll unrolling smoothly on a wooden desk, warm organic paper flutter and soft crisp settle, clean close-mic studio foley, no music, no voice, 0.55 seconds",
    },
    {
        "name": "page-flip-1",
        "category": "paper",
        "max_s": 1.05,
        "use": "Rapid tactile calendar or book pages fluttering across years/time-lapse",
        "prompt": "Pleasant crisp rapid sequence of paper calendar pages flipping briskly in succession, clean close-mic organic paper flutter foley, warm dry studio, no music, no voice, 0.9 seconds",
    },
    {
        "name": "clock-tick-1",
        "category": "object",
        "max_s": 0.85,
        "use": "Warm vintage wooden and brass wall clock double tick-tock",
        "prompt": "Two crisp warm tactile tick-tock clicks of a classic vintage wooden and brass wall clock, pleasant gentle wooden resonance, clean dry close-mic studio recording, no music, no voice, 0.75 seconds",
    },
    {
        "name": "wipe-flash-1",
        "category": "magic",
        "max_s": 0.85,
        "use": "Ethereal pleasant memory wipe, time reset flash, or glowing vanish poof",
        "prompt": "Single pleasant ethereal airy shimmer chime with a soft silky air wipe whoosh, clean gentle magical memory reset flash sound effect, warm crystalline harmonic sparkle, no music, no voice, 0.75 seconds",
    },
    {
        "name": "lamp-off-1",
        "category": "object",
        "max_s": 0.48,
        "use": "Soft warm tactile switch click and dimming glass glow when lights or indicators dim out",
        "prompt": "Single soft pleasant vintage mechanical light switch click followed by a gentle muted warm glass hum fading quickly out, clean dry foley, no music, no voice, 0.4 seconds",
    },
    {
        "name": "trapdoor-1",
        "category": "impact",
        "max_s": 0.85,
        "use": "Deep warm heavy wood-and-iron trapdoor closing shut with subtle stone chamber resonance",
        "prompt": "Single deep warm heavy wooden and iron trapdoor shutting solidly with a crisp latch clack and short muffled subterranean thump, pleasant cinematic foley without harsh metallic ringing, no music, no voice, 0.75 seconds",
    },
    {
        "name": "scribble-1",
        "category": "drawing",
        "max_s": 0.95,
        "use": "Messy fast graphite pencil scribbling on paper for quick sketching or rough notes",
        "prompt": "Crisp pleasant tactile wooden graphite pencil scribbling briskly and erratically across heavy matte drawing paper, warm close-mic studio ASMR foley, no music, no voice, 0.85 seconds",
    },
    {
        "name": "pencil-glide-1",
        "category": "drawing",
        "max_s": 0.95,
        "use": "Smooth steady confident graphite pencil gliding cleanly on paper for clean sketching or line drawing",
        "prompt": "Smooth steady continuous soft graphite pencil gliding gracefully in a clean unbroken line across warm cotton drawing paper, pleasant soothing studio foley, no music, no voice, 0.85 seconds",
    },
    {
        "name": "sparkle-1",
        "category": "accent",
        "max_s": 1.05,
        "use": "Warm musical celesta/bell shimmer chime for breakthroughs, key highlights, or discovery",
        "prompt": "Single pleasant warm crystalline musical celesta chime and delicate golden sparkle shimmer chord in D minor / F major harmony, gentle storybook discovery accent, clean studio recording, no drums, no voice, 0.95 seconds",
    },
    {
        "name": "gears-1",
        "category": "mechanism",
        "max_s": 1.90,
        "use": "Pleasant warm smooth brass clockwork gears whirring and interlocking gently",
        "prompt": "Smooth pleasant warm vintage brass clockwork gears turning gently and interlocking with soft rhythmic precision ticks and warm wooden resonance, soothing steampunk mechanism foley, zero harsh screech, no music, no voice, 1.8 seconds",
    },
    {
        "name": "sub-reveal-1",
        "category": "impact",
        "max_s": 1.15,
        "use": "Warm cinematic low sub-thump bloom + airy lift for plot twist or split-vault reveal",
        "prompt": "Single warm cinematic low-end soft bass thump bloom paired with a delicate airy shimmer reveal swell, pleasant documentary plot-twist impact without harsh distortion, clean studio sound, no music melody, no voice, 1.0 seconds",
    },
    {
        "name": "card-slide-1",
        "category": "ui",
        "max_s": 0.42,
        "use": "Soft crisp matte card or diagram panel sliding cleanly into view",
        "prompt": "Single soft crisp tactile heavy card sliding cleanly across a smooth surface with a tiny warm air swoosh, pleasant modern motion-graphics UI card entrance sound, dry studio, no music, no voice, 0.32 seconds",
    },
]


def _run_ffmpeg(args: list[str]) -> None:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )


def normalize_kit_sfx(raw_wav: Path, out_wav: Path, *, max_s: float = 2.0) -> dict[str, Any]:
    """Trim silence, high-pass 45 Hz, normalize active 10 ms loud-part RMS to -20 dBFS, peak < 0.88."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        hp_wav = Path(td) / "hp.wav"
        _run_ffmpeg([
            "-i", str(raw_wav),
            "-vn",
            "-af", "highpass=f=45:poles=2",
            "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le",
            str(hp_wav),
        ])
        with wave.open(str(hp_wav), "rb") as wf:
            frames = wf.readframes(wf.getnframes())
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float64) / 32768.0
        if samples.size == 0:
            raise RuntimeError(f"Empty audio in {raw_wav}")

        # Trim leading/trailing dead air below -48 dBFS relative to peak, keeping gentle margin
        peak_raw = float(np.max(np.abs(samples)))
        if peak_raw > 1e-6:
            thr = peak_raw * (10.0 ** (-44.0 / 20.0))
            active = np.flatnonzero(np.abs(samples) >= thr)
            if active.size > 0:
                start = max(0, int(active[0]) - int(0.010 * SR))
                end = min(samples.size, int(active[-1]) + int(0.045 * SR))
                samples = samples[start:end]

        max_samples = int(round(max_s * SR))
        if max_s > 0 and samples.size > max_samples:
            samples = samples[:max_samples]

        # Short anti-click fades
        fade_in = min(int(0.004 * SR), max(1, samples.size // 12))
        fade_out = min(int(0.035 * SR), max(1, samples.size // 4))
        if fade_in > 1:
            samples[:fade_in] *= np.linspace(0.0, 1.0, fade_in)
        if fade_out > 1:
            samples[-fade_out:] *= np.linspace(1.0, 0.0, fade_out)

        # Compute loud-part RMS (10 ms blocks within 30 dB of loudest block) per SOURCES.md
        hop = int(0.010 * SR)
        n_blocks = max(1, samples.size // hop)
        if samples.size >= hop:
            blocks = samples[: n_blocks * hop].reshape(n_blocks, hop)
            b_rms = np.sqrt(np.mean(blocks * blocks, axis=1))
            max_b = float(np.max(b_rms))
            loud_mask = b_rms >= max_b * (10.0 ** (-30.0 / 20.0))
            loud_rms = float(np.sqrt(np.mean(b_rms[loud_mask] ** 2))) if np.any(loud_mask) else float(np.sqrt(np.mean(samples * samples)))
        else:
            loud_rms = float(np.sqrt(np.mean(samples * samples)))

        target_lin = 10.0 ** (TARGET_LOUD_RMS_DBFS / 20.0)
        gain = target_lin / max(loud_rms, 1e-6)
        samples = samples * gain
        cur_peak = float(np.max(np.abs(samples)))
        if cur_peak > MAX_PEAK:
            samples = samples * (MAX_PEAK / cur_peak)

        pcm16 = np.clip(np.round(samples * 32767.0), -32768, 32767).astype(np.int16)
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes(pcm16.tobytes())

    final_rms = float(np.sqrt(np.mean(samples * samples)))
    final_peak = float(np.max(np.abs(samples)))
    return {
        "file": str(out_wav.relative_to(ROOT)) if out_wav.is_relative_to(ROOT) else str(out_wav),
        "duration_s": round(samples.size / SR, 3),
        "rms_dbfs": round(20.0 * math.log10(max(final_rms, 1e-6)), 2),
        "peak_lin": round(final_peak, 3),
    }


def generate_one(entry: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    name = str(entry["name"]).strip().lower()
    out_wav = SOUNDS_DIR / f"{name}.wav"
    if out_wav.is_file() and not force:
        with wave.open(str(out_wav), "rb") as wf:
            dur = round(wf.getnframes() / wf.getframerate(), 3)
        return {
            **entry,
            "file": f"kit/sounds/{name}.wav",
            "duration_s": dur,
            "source": "seed-audio-1.5",
            "cached": True,
            "estimated_usd": 0.0,
        }
    with tempfile.TemporaryDirectory() as td:
        raw_wav = Path(td) / f"{name}_raw.wav"
        meta = byteplus.seed_audio_text(str(entry["prompt"]), raw_wav)
        stats = normalize_kit_sfx(raw_wav, out_wav, max_s=float(entry.get("max_s") or 2.0))
    return {
        "name": name,
        "category": entry.get("category", "custom"),
        "use": entry.get("use", ""),
        "prompt": entry["prompt"],
        "source": f"seed-audio-1.5 ({meta.get('model', byteplus.SEED_AUDIO_DEFAULT_MODEL)})",
        "lands": entry.get("lands"),
        "cached": False,
        "estimated_usd": float(meta.get("estimated_usd") or 0.0),
        **stats,
    }


def write_catalog(generated: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    existing: dict[str, dict[str, Any]] = {}
    if CATALOG_PATH.is_file():
        try:
            old = json.loads(CATALOG_PATH.read_text())
            for item in old.get("sounds") or []:
                if isinstance(item, dict) and item.get("name"):
                    existing[item["name"]] = item
        except Exception:
            pass

    for item in generated or []:
        existing[item["name"]] = {
            "name": item["name"],
            "category": item.get("category", "custom"),
            "file": item.get("file", f"kit/sounds/{item['name']}.wav"),
            "duration_s": item.get("duration_s"),
            "use": item.get("use", ""),
            "source": item.get("source", "seed-audio-1.5"),
            "lands": item.get("lands") or (existing.get(item["name"]) or {}).get("lands") or "full",
        }

    # Ensure every .wav currently in kit/sounds/ is represented in CATALOG.json
    all_entries: list[dict[str, Any]] = []
    for wav_path in sorted(SOUNDS_DIR.glob("*.wav")):
        stem = wav_path.stem
        with wave.open(str(wav_path), "rb") as wf:
            dur = round(wf.getnframes() / wf.getframerate(), 3)
        if stem in existing:
            rec = {**existing[stem], "duration_s": dur, "file": f"kit/sounds/{stem}.wav"}
        else:
            kind = stem.rsplit("-", 1)[0] if "-" in stem and stem.rsplit("-", 1)[1].isdigit() else stem
            rec = {
                "name": stem,
                "category": "studio-kit",
                "file": f"kit/sounds/{stem}.wav",
                "duration_s": dur,
                "use": f"Original studio kit `{kind}` sound effect (F major / D minor tuned kit)",
                "source": "elevenlabs-sfx-v2 (studio kit)",
            }
        rec["lands"] = rec.get("lands") or "full"
        rec["hit_s"] = hit_point(wav_path, rec["lands"]) or 0.0
        all_entries.append(rec)

    payload = {
        "version": 1,
        "count": len(all_entries),
        "spec": "48 kHz mono 16-bit PCM WAV, active loud-part RMS -20 dBFS, peak < 0.88",
        "sounds": all_entries,
    }
    CATALOG_PATH.write_text(json.dumps(payload, indent=2) + "\n")
    return payload


def build_audition_reel(stems: list[str], out_wav: Path, *, gap_s: float = 0.45) -> dict[str, Any]:
    """Concatenate listed kit/sounds stems separated by clean silence gaps for fast ear audit."""
    gap = np.zeros(int(round(gap_s * SR)), dtype=np.float64)
    chunks: list[np.ndarray] = []
    timeline: list[dict[str, Any]] = []
    cursor = 0.0
    for stem in stems:
        p = SOUNDS_DIR / f"{stem}.wav"
        if not p.is_file():
            continue
        with wave.open(str(p), "rb") as wf:
            arr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float64) / 32768.0
        dur = arr.size / SR
        timeline.append({"name": stem, "at_s": round(cursor, 2), "duration_s": round(dur, 3)})
        chunks.append(arr)
        chunks.append(gap)
        cursor += dur + gap_s
    full = np.concatenate(chunks) if chunks else np.zeros(SR, dtype=np.float64)
    pcm16 = np.clip(np.round(full * 32767.0), -32768, 32767).astype(np.int16)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm16.tobytes())
    return {"out_wav": str(out_wav), "total_s": round(full.size / SR, 2), "items": timeline}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Seed Audio 1.5 Permanent SFX Library Manager")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_core = sub.add_parser("build-core", help="Generate any missing core pleasant storytelling SFX in kit/sounds/")
    p_core.add_argument("--force", action="store_true", help="Regenerate even if WAV already exists")
    p_core.add_argument("--workers", type=int, default=4, help="Parallel Seed Audio 1.5 workers")

    p_add = sub.add_parser("add", help="Generate and permanently install a new pleasant SFX into kit/sounds/")
    p_add.add_argument("--name", required=True, help="Stem name without .wav (e.g. gavel-hit-1)")
    p_add.add_argument("--prompt", required=True, help="Clean dry studio sound description for Seed Audio 1.5")
    p_add.add_argument("--category", default="custom")
    p_add.add_argument("--use", default="")
    p_add.add_argument("--max-s", type=float, default=1.5)
    p_add.add_argument("--lands", choices=HIT_LANDS, default="full",
                       help="Where it hits: at full strength, on the first stroke of a run, or as a rise ends")
    p_add.add_argument("--force", action="store_true")

    sub.add_parser("catalog", help="Rebuild and print kit/sounds/CATALOG.json")

    p_aud = sub.add_parser("audition", help="Render an audition reel of core Seed Audio 1.5 SFX for ear verification")
    p_aud.add_argument("--out", required=True)
    p_aud.add_argument("--stems", default="", help="Comma-separated stems (defaults to all CORE_STORY_SFX)")

    args = ap.parse_args(argv)

    if args.cmd == "build-core":
        results: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(args.workers))) as pool:
            futs = [pool.submit(generate_one, entry, force=args.force) for entry in CORE_STORY_SFX]
            for fut in futs:
                results.append(fut.result())
        cat = write_catalog(results)
        total_usd = round(sum(float(r.get("estimated_usd") or 0.0) for r in results), 5)
        print(json.dumps({"generated": len(results), "catalog_count": cat["count"], "total_usd": total_usd, "items": results}, indent=2))
        return 0

    if args.cmd == "add":
        res = generate_one(
            {
                "name": args.name,
                "category": args.category,
                "use": args.use,
                "prompt": args.prompt,
                "max_s": args.max_s,
                "lands": args.lands,
            },
            force=args.force,
        )
        cat = write_catalog([res])
        print(json.dumps({"added": res, "catalog_count": cat["count"]}, indent=2))
        return 0

    if args.cmd == "catalog":
        cat = write_catalog()
        print(json.dumps({"catalog": str(CATALOG_PATH), "count": cat["count"]}, indent=2))
        return 0

    if args.cmd == "audition":
        stems = [s.strip() for s in args.stems.split(",") if s.strip()] if args.stems else [e["name"] for e in CORE_STORY_SFX]
        info = build_audition_reel(stems, Path(args.out).resolve())
        print(json.dumps(info, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
