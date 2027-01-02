"""Offline regression tests for Phase 1D (#103):
- Full-timeline `tight_cut` remapping across all tracks
- Declarative `edit.trims` validation, word remapping, and real-media crossfaded splice
- Numeric / currency / unit alignment in `spelled()`
- Clean place/keyframe prompts (`_without_people` band stripping, anti-collage cue, `sheet_notes`)
- Account `dialect` field, `plan guide` / prompt propagation, and declarative BHS voice config
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from adapters import audio as audio_adapter
from adapters.providers import elevenlabs as elevenlabs_provider
from adapters.providers import google as google_provider
from core import accounts, cast, data, files, plans, prompt, render_ops, timeline, tools
from tests import corekit


def _write_two_burst_voice_wav(path: Path, *, burst1_s: float = 1.5, pause_s: float = 2.0, burst2_s: float = 1.5) -> None:
    """Create a 48 kHz WAV with two audible bursts separated by a dead pause."""
    sr = audio_adapter.SR
    n1 = int(round(burst1_s * sr))
    npause = int(round(pause_s * sr))
    n2 = int(round(burst2_s * sr))
    t1 = np.arange(n1, dtype=np.float64) / sr
    t2 = np.arange(n2, dtype=np.float64) / sr
    s1 = 0.25 * np.sin(2.0 * np.pi * 220.0 * t1)
    gap = np.zeros(npause, dtype=np.float64)
    s2 = 0.25 * np.sin(2.0 * np.pi * 330.0 * t2)
    audio_adapter.write_wav(path, np.concatenate([s1, gap, s2]))


def _make_sample_video_with_audio(path: Path, *, duration_s: float = 4.0) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=size=320x180:rate=30:duration={duration_s}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path),
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )


# ---------------------------------------------------------------------------
# 1. Full-timeline tight_cut remapping
# ---------------------------------------------------------------------------


def test_remap_timeline_by_cuts_shifts_all_tracks_in_lockstep():
    # Two kept bursts: [0.0, 4.0] -> at 0.0; [6.0, 10.0] -> at 4.0 (2.0 s middle pause removed)
    cuts = [
        {"src_in": 0.0, "src_out": 4.0, "at": 0.0, "frames": 120},
        {"src_in": 6.0, "src_out": 10.0, "at": 4.0, "frames": 120},
    ]
    tl = {
        "version": 1,
        "run_id": "r_12345678",
        "board_id": "b_12345678",
        "format": "short-edit",
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "tracks": {
            "visuals": [
                {"id": "v1", "kind": "video", "start": 0.0, "end": 5.0, "duration_s": 5.0},
                {"id": "v2", "kind": "video", "start": 5.0, "end": 10.0, "duration_s": 5.0},
            ],
            "beats": [
                {"id": "b1", "start": 1.0, "end": 3.5},
                {"id": "b2", "start": 6.5, "end": 9.0},
            ],
            "captions": [
                {
                    "text": "First line",
                    "start": 0.2,
                    "end": 3.8,
                    "words": [
                        {"word": "First", "start": 0.2, "end": 1.0},
                        {"word": "line", "start": 1.1, "end": 3.8},
                    ],
                },
                {
                    "text": "Dropped retake",
                    "start": 4.5,
                    "end": 5.5,
                    "words": [{"word": "Dropped", "start": 4.5, "end": 5.5}],
                },
                {
                    "text": "Second line",
                    "start": 6.2,
                    "end": 9.6,
                    "words": [
                        {"word": "Second", "start": 6.2, "end": 7.5},
                        {"word": "line", "start": 7.6, "end": 9.6},
                    ],
                },
            ],
            "audio": {
                "voice_seconds": 10.0,
                "sfx": [{"kind": "pop", "at": 6.5}],
                "music_cues": [{"file": "bed.wav", "at_s": 6.0}],
                "mix_automation": [{"stem": "music", "start_s": 6.5, "end_s": 9.0, "gain_db": -6.0}],
            },
            "end_card": {
                "enabled": True,
                "mode": "sheet",
                "sheet": True,
                "start": 10.0,
                "duration_s": 2.5,
            },
        },
        "duration_s": 12.5,
        "diagnostics": {"cut_times": [5.0, 10.0]},
        "digest": "0" * 64,
    }

    remapped = timeline.remap_timeline_by_cuts(tl, cuts, trimmed_s=8.0, original_s=10.0)
    assert remapped["duration_s"] == 10.5
    assert remapped["tracks"]["end_card"]["start"] == 8.0
    assert remapped["tracks"]["audio"]["voice_seconds"] == 8.0
    assert remapped["tracks"]["audio"]["sfx"][0]["at"] == 4.5
    assert remapped["tracks"]["audio"]["music_cues"][0]["at_s"] == 4.0
    assert remapped["tracks"]["audio"]["mix_automation"][0]["start_s"] == 4.5
    assert remapped["tracks"]["audio"]["mix_automation"][0]["end_s"] == 7.0

    vis = remapped["tracks"]["visuals"]
    assert [(v["id"], v["start"], v["end"]) for v in vis] == [("v1", 0.0, 4.0), ("v2", 4.0, 8.0)]
    beats = remapped["tracks"]["beats"]
    assert [(b["id"], b["start"], b["end"]) for b in beats] == [("b1", 1.0, 3.5), ("b2", 4.5, 7.0)]

    caps = remapped["tracks"]["captions"]
    assert [c["text"] for c in caps] == ["First line", "Second line"]
    assert caps[1]["start"] == 4.2 and caps[1]["end"] == 7.6
    assert remapped["diagnostics"]["cut_times"] == [4.0, 8.0]


def test_render_build_tight_cut_remaps_timeline_on_disk_and_stays_idempotent(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {
        "action": "create", "name": "Tight Cut Co", "language": "en",
        "presenter_mode": "faceless_narrator", "voice": {"strategy": "narrator"},
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    tools.call(ws, "style", {"action": "patch", "account": acc, "board": board, "approve_style": True, "reason": "ok"})

    acc_ws = ws.for_account(acc)
    voice_rel = "voice.wav"
    _write_two_burst_voice_wav(acc_ws.path(voice_rel), burst1_s=1.5, pause_s=2.0, burst2_s=1.5)
    speech_rel = "speech.json"
    acc_ws.write_json(acc_ws.path(speech_rel), {
        "words": [
            {"word": "First", "start": 0.1, "end": 0.7},
            {"word": "half.", "start": 0.8, "end": 1.4},
            {"word": "Second", "start": 3.6, "end": 4.2},
            {"word": "half.", "start": 4.3, "end": 4.9},
        ],
    })
    clip_rel = "clip.mp4"
    acc_ws.write(acc_ws.path(clip_rel), corekit.mp4())

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "bg", "job": "image", "shape": "9:16", "seen": "Clean desk in soft light."},
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "source": clip_rel, "start": 0.0, "end": 2.5},
                {"id": "v2", "kind": "video", "source": clip_rel, "start": 2.5, "end": 5.0},
            ],
            "beats": [{"id": "b1", "start": 3.6, "end": 4.8, "headline": "Second half"}],
            "audio": {
                "voice_file": voice_rel,
                "speech_file": speech_rel,
                "tight_cut": True,
                "pause_max_s": 0.25,
                "clean_voice": False,
                "sfx": [{"kind": "pop", "at": 3.6}],
            },
            "end_card": {"mode": "sheet", "duration_s": 2.0, "headline": "Done"},
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked["errors"]
    run_id = checked["run"]["id"]

    seen_timelines: list[dict] = []

    def fake_render(tl: dict, work_dir: Path, out_path: Path, requested_engine: str = "auto") -> dict:
        seen_timelines.append(tl)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(corekit.mp4())
        return {
            "engine": "effectcraft", "version": "1.0", "reason": "test", "fallback": False,
            "bytes": out_path.stat().st_size, "width": 1080, "height": 1920, "duration_s": tl["duration_s"], "fps": 30,
        }

    def fake_mixdown(out_wav: Path, **kwargs) -> dict:
        audio_adapter.write_wav(out_wav, np.zeros((2, 4800), dtype=np.float64))
        return {
            "file": str(out_wav), "duration_s": kwargs["duration_s"], "target_lufs": -14.0,
            "integrated_lufs": -14.0, "true_peak_db": -2.5, "lra": 4.0,
            "bed_below_voice_db": None, "native_below_voice_db": None,
            "music_drop_s": None, "music_offset_s": None, "music_cues_mixed": 0,
            "automation_windows_applied": 0, "has_voice": True, "has_music": False,
            "has_native": False, "native_clips_mixed": 0, "sfx_count": 1,
        }

    monkeypatch.setattr(render_ops.video_engine, "render_timeline", fake_render)
    monkeypatch.setattr(render_ops.audio_adapter, "build_mixdown", fake_mixdown)

    res1 = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert res1["ok"], res1
    assert len(seen_timelines) == 1
    rendered_tl = seen_timelines[0]
    # Original was 5.0 s talk + 2.0 s end card = 7.0 s; ~1.8 s pause was removed so total < 5.8 s
    assert rendered_tl["duration_s"] < 5.8
    assert rendered_tl["tracks"]["end_card"]["start"] < 3.8
    assert rendered_tl["tracks"]["beats"][0]["start"] < 2.2
    assert rendered_tl["tracks"]["audio"]["sfx"][0]["at"] < 2.2
    assert rendered_tl["tracks"]["visuals"][-1]["end"] == pytest.approx(rendered_tl["tracks"]["end_card"]["start"], abs=0.05)

    # Saved timeline.json on disk matches the remapped timeline for `render verify`
    on_disk = timeline.read_timeline(acc_ws, run_id)
    assert on_disk is not None and on_disk["duration_s"] == rendered_tl["duration_s"]

    # Second render build reuses cached output (idempotent via pre-cut digest)
    res2 = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert res2["ok"] and len(seen_timelines) == 1


# ---------------------------------------------------------------------------
# 2. Declarative edit.trims validation, word remapping, and media splice
# ---------------------------------------------------------------------------


def test_edit_trims_plan_check_and_word_remapping(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {
        "action": "create", "name": "Trims Co", "language": "en",
        "presenter_mode": "real_person", "voice": {"strategy": "native"},
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    tools.call(ws, "style", {"action": "patch", "account": acc, "board": board, "approve_style": True, "reason": "ok"})

    acc_ws = ws.for_account(acc)
    acc_ws.write(acc_ws.path("raw.mp4"), corekit.mp4())
    acc_ws.write_json(acc_ws.path("raw_words.json"), {
        "words": [
            {"word": "False", "start": 0.2, "end": 0.5},
            {"word": "start", "start": 0.6, "end": 0.9},
            {"word": "Hello", "start": 2.2, "end": 2.6},
            {"word": "world", "start": 2.7, "end": 3.1},
            {"word": "um", "start": 4.2, "end": 4.5},
            {"word": "welcome", "start": 6.1, "end": 6.6},
            {"word": "home.", "start": 6.7, "end": 7.2},
            {"word": "cut", "start": 8.2, "end": 8.6},
        ],
    })

    # Invalid trim (out_s <= in_s and unsafe path) is refused by plan check
    bad_plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "bg", "job": "image", "shape": "9:16", "seen": "Plain card."}],
        "edit": {"trims": [{"source": "../outside.mp4", "in_s": 5.0, "out_s": 2.0}]},
    }
    bad = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
    assert not bad["ok"]
    err_fields = {e["field"] for e in bad["errors"]}
    assert "edit.trims[0].source" in err_fields
    assert "edit.trims[0].out_s" in err_fields

    # Valid edit.trims compiles remapped captions & duration
    good_plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "bg", "job": "image", "shape": "9:16", "seen": "Plain card."}],
        "edit": {
            "presenter": {"source": "raw.mp4"},
            "trims": [
                {"source": "raw.mp4", "in_s": 2.0, "out_s": 4.0},
                {"source": "raw.mp4", "in_s": 6.0, "out_s": 8.0},
            ],
            "audio": {"speech_file": "raw_words.json"},
            "captions": {"enabled": True},
        },
    }
    good = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": good_plan})
    assert good["ok"], good["errors"]

    tl = timeline.compile_timeline(
        acc_ws,
        good["run"]["id"],
        plan=good_plan,
        manifest_rows={},
        account=accounts.get(ws, acc),
        size_record={"name": "instagram/reel", "px": [1080, 1920], "shape": "9:16"},
    )
    assert tl["duration_s"] == 4.0
    assert len(tl["tracks"]["trims"]) == 2
    cap_words = [w for c in tl["tracks"]["captions"] for w in (c.get("words") or ())]
    assert [w["word"] for w in cap_words] == ["Hello", "world", "welcome", "home."]
    assert cap_words[0]["start"] == pytest.approx(0.2, abs=0.01)
    assert cap_words[2]["start"] == pytest.approx(2.1, abs=0.01)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_trim_media_segments_cuts_video_and_crossfades_audio(tmp_path):
    src = tmp_path / "src.mp4"
    _make_sample_video_with_audio(src, duration_s=4.0)
    dst_mp4 = tmp_path / "trimmed.mp4"
    dst_wav = tmp_path / "trimmed.wav"

    res = audio_adapter.trim_media_segments(
        [
            {"source": str(src), "in_s": 0.5, "out_s": 1.5},
            {"source": str(src), "in_s": 2.5, "out_s": 3.5},
        ],
        dst_mp4,
        dst_wav=dst_wav,
        crossfade_s=0.02,
        fps=30,
    )
    assert dst_mp4.is_file() and dst_wav.is_file()
    assert res["has_audio"] is True
    assert res["duration_s"] == pytest.approx(2.0, abs=0.05)
    probed = audio_adapter.probe_duration(dst_mp4)
    assert probed is not None and abs(probed - 2.0) < 0.15


# ---------------------------------------------------------------------------
# 3. Numeric, currency, and unit spelled() alignment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "heard_tokens, says, expected_words, span_idx, expected_span",
    [
        (
            [("It", 0.0, 0.2), ("costs", 0.2, 0.5), ("one", 0.5, 0.7), ("thousand", 0.7, 1.0),
             ("nine", 1.0, 1.2), ("hundred", 1.2, 1.5), ("sixty-five", 1.5, 1.9), ("dollars", 1.9, 2.3), ("today", 2.3, 2.7)],
            "It costs $1,965 today.",
            ["It", "costs", "$1,965", "today."],
            2, (0.5, 2.3),
        ),
        (
            [("Take", 0.0, 0.3), ("one", 0.3, 0.5), ("thousand", 0.5, 0.9), ("milligrams", 0.9, 1.4), ("daily", 1.4, 1.8)],
            "Take 1,000 mg daily.",
            ["Take", "1,000 mg", "daily."],
            1, (0.3, 1.4),
        ),
        (
            [("Up", 0.0, 0.2), ("fourteen", 0.2, 0.6), ("point", 0.6, 0.8), ("nine", 0.8, 1.1),
             ("percent", 1.1, 1.5), ("in", 1.5, 1.7), ("twenty", 1.7, 2.0), ("twenty-six", 2.0, 2.5)],
            "Up 14.9% in 2026.",
            ["Up", "14.9%", "in", "2026."],
            1, (0.2, 1.5),
        ),
        (
            [("Only", 0.0, 0.3), ("thirty", 0.3, 0.6), ("two", 0.6, 0.9), ("left", 0.9, 1.2)],
            "Only 32 left.",
            ["Only", "32", "left."],
            1, (0.3, 0.9),
        ),
        (
            [("It", 0.0, 0.2), ("costs", 0.2, 0.5), ("1965", 0.5, 1.0), ("dollars", 1.0, 1.4), ("now", 1.4, 1.7)],
            "It costs $1,965 now.",
            ["It", "costs", "$1,965", "now."],
            2, (0.5, 1.4),
        ),
        (
            [("Samo", 0.0, 0.3), ("trideset", 0.3, 0.7), ("dvije", 0.7, 1.0), ("godine", 1.0, 1.4)],
            "Samo 32 godine.",
            ["Samo", "32", "godine."],
            1, (0.3, 1.0),
        ),
        (
            [("Ušteda", 0.0, 0.4), ("pedeset", 0.4, 0.8), ("posto", 0.8, 1.2)],
            "Ušteda 50%.",
            ["Ušteda", "50%."],
            1, (0.4, 1.2),
        ),
    ],
)
def test_spelled_aligns_numeric_currency_and_unit_tokens(heard_tokens, says, expected_words, span_idx, expected_span):
    words = [{"word": w, "start": s, "end": e} for w, s, e in heard_tokens]
    aligned = timeline.spelled(words, says)
    assert [w["word"] for w in aligned] == expected_words
    assert (aligned[span_idx]["start"], aligned[span_idx]["end"]) == expected_span


# ---------------------------------------------------------------------------
# 4. Clean place/keyframe prompts & sheet_notes
# ---------------------------------------------------------------------------


def test_without_people_strips_dangling_negative_space_bands_on_nobody_sheets():
    style = (
        "## Drawn\n"
        "Sober editorial documentary photography from a level, steady camera at eye or desk height. "
        "One clear subject holds the middle of the frame; a calm, plain band of dark wall, sky or floor stays open above and below it. "
        "Compositions favour orderly geometry and repeating lines. People appear mid-task, at a distance, in profile or from behind.\n\n"
        "## Colours\nCool slate and warm amber.\n\n"
        "## Finish\nSharp 35mm prime.\n"
    )
    built = prompt.build(shows="Empty limestone terrace at dawn.", style=style, needs={}, nobody=True)
    assert "band of dark wall" not in built.lower()
    assert "above and below it" not in built.lower()
    assert "Sober editorial documentary photography" in built
    assert "Compositions favour orderly geometry" in built


def test_single_frame_anti_collage_cue_on_sheet_bound_keyframes_and_sheet_notes_isolation(tmp_path, monkeypatch):
    fake = corekit.Easel()
    monkeypatch.setattr(data, "adapter", lambda model: fake)

    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    tools.call(ws, "style", {"action": "patch", "account": acc, "board": board, "approve_style": True, "reason": "ok"})

    # Draw Cast asset with `sheet_notes`
    quoted = tools.call(ws, "cast", {
        "action": "draw", "account": acc, "board": board,
        "asset": "kitchen", "kind": "place",
        "name": "Marble Kitchen", "what": "bright limestone kitchen",
        "signature": "terrazzo counter, brass faucet, morning window",
        "sheet_notes": "Leave the countertop completely empty with no bottles or groceries.",
    })
    assert quoted["ok"], quoted
    assert "Leave the countertop completely empty" in quoted["prompt"]
    assert "Leave the countertop completely empty" not in quoted["asset"]["line"]
    assert prompt.SINGLE_FRAME_CUE not in quoted["prompt"]

    # Approve drawn sheet using stub worker
    est = quoted["estimate"]["digest"]
    started = tools.call(ws, "cast", {
        "action": "draw", "account": acc, "board": board,
        "asset": "kitchen", "kind": "place",
        "name": "Marble Kitchen", "what": "bright limestone kitchen",
        "signature": "terrazzo counter, brass faucet, morning window",
        "sheet_notes": "Leave the countertop completely empty with no bottles or groceries.",
        "approve": {"estimate": est, "said": "yes, do it"},
    })
    assert started["ok"], started
    corekit.work(ws)
    shown = tools.call(ws, "style", {"action": "show", "account": acc, "board": board})
    kitchen_item = next(it for it in shown["items"] if it["id"] == "kitchen")
    decided = tools.call(ws, "style", {
        "action": "decide", "account": acc, "board": board,
        "item": "kitchen", "decision": "approve",
        "seen": kitchen_item["seen"], "said": "looks good",
    })
    assert decided["ok"], decided

    # Downstream plan check: `sheet_notes` MUST NOT leak; `SINGLE_FRAME_CUE` MUST appear on image keyframe
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [
            {"id": "kf1", "job": "image", "shape": "9:16", "assets": ["kitchen"], "takes": 2, "pick": True,
             "seen": "Morning shot of Marble Kitchen with fresh coffee mugs on the counter."},
            {"id": "clip1", "job": "video", "seconds": 4, "shape": "9:16", "resolution": "1080p",
             "frame": "kf1", "shots": [{"seconds": 4, "seen": "Gentle steam rises from the mugs."}]},
        ],
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked["errors"]
    kf_prompt = checked["prompts"]["kf1"]
    clip_prompt = checked["prompts"]["clip1"]
    assert prompt.SINGLE_FRAME_CUE in kf_prompt
    assert "Leave the countertop completely empty" not in kf_prompt
    assert "Leave the countertop completely empty" not in clip_prompt
    assert prompt.SINGLE_FRAME_CUE not in clip_prompt

    # Verify `cast.judged()` includes `sheet_notes` so editing it invalidates prior approval
    acc_ws = ws.for_account(acc)
    stored = files.asset(acc_ws, board, "kitchen")
    assert stored is not None and stored["sheet_notes"].startswith("Leave the countertop")
    assert cast.judged(acc_ws, stored).get("sheet_notes") == stored["sheet_notes"]


# ---------------------------------------------------------------------------
# 5. BHS Account dialect & declarative voice aliases
# ---------------------------------------------------------------------------


def test_account_dialect_surfaces_in_plan_guide_and_prompts(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    created = tools.call(ws, "account", {
        "action": "create",
        "name": "Jadran Wellness",
        "language": "cnr",
        "dialect": "ijekavian",
        "presenter_mode": "faceless_narrator",
        "voice": {"strategy": "narrator", "voice_id": "bhs_male"},
    })
    assert created["ok"], created
    acc = created["account"]
    assert created["account_record"]["dialect"] == "ijekavian"

    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    tools.call(ws, "style", {"action": "patch", "account": acc, "board": board, "approve_style": True, "reason": "ok"})

    # `plan guide` surfaces explicit LANGUAGE & dialect rule
    guided = tools.call(ws, "plan", {
        "action": "guide", "account": acc, "board": board, "topic": "format", "format": "short-edit",
    })
    assert guided["ok"]
    assert "LANGUAGE  Account language: cnr (dialect: ijekavian)" in guided["text"]

    # Spoken video & voice items inherit language, dialect, and account voice_id
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Dobro jutro, vrijeme je za čisto zdravlje."},
            {"id": "clip1", "job": "video", "seconds": 4, "shape": "9:16", "resolution": "1080p",
             "model": "gemini-omni-1.2-flash",
             "says": "Vrijeme je za novu energiju.",
             "shots": [{"seconds": 4, "seen": "Presenter speaks warmly to camera."}]},
        ],
    }
    checked_raw = plans.check(ws.for_account(acc), plan)
    assert not checked_raw["errors"], checked_raw["errors"]
    vo_paid = next(p for p in checked_raw["paid"] if p["item"] == "vo")
    assert vo_paid["job"]["language"] == "cnr"
    assert vo_paid["job"]["voice_id"] == "bhs_male"
    # The dialect is its own field of the job. It is never written into `delivery`, which a voice
    # model reads as the tone of the read.
    assert vo_paid["job"]["dialect"] == "ijekavian" and "delivery" not in vo_paid["job"]

    clip_paid = next(p for p in checked_raw["paid"] if p["item"] == "clip1")
    assert "in Montenegrin (ijekavian dialect)" in clip_paid["job"]["prompt"]

    # Account update can change or clear dialect
    updated = tools.call(ws, "account", {"action": "update", "account": acc, "dialect": "ekavian"})
    assert updated["ok"] and updated["account_record"]["dialect"] == "ekavian"
    cleared = tools.call(ws, "account", {"action": "update", "account": acc, "dialect": ""})
    assert cleared["ok"] and "dialect" not in cleared["account_record"]


def test_models_yaml_exposes_bhs_voice_aliases_for_tts_providers():
    for model_name in ("eleven-v3", "eleven-v4"):
        rec = data.model(model_name)
        assert rec is not None
        voices = rec.get("voices") or {}
        assert {"bhs_male", "bhs_female", "bhs_narrator"} <= set(voices)
        assert elevenlabs_provider._resolve_voice_id(rec, "bhs_male") == voices["bhs_male"]
        assert elevenlabs_provider._resolve_voice_id(rec, "bhs_female") == voices["bhs_female"]

    gem = data.model("gemini-3.8-flash-tts")
    assert gem is not None
    gvoices = gem.get("voices") or {}
    assert {"bhs_male", "bhs_female"} <= set(gvoices)
    assert google_provider._resolve_voice(gem, "bhs_male") == gvoices["bhs_male"]
    assert google_provider._resolve_voice(gem, "bhs_female") == gvoices["bhs_female"]
