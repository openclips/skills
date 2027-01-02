"""Motion review points describe the decoded picture and never decide creative intent."""
import numpy as np
import pytest

from adapters import video_engine
from core import files, tools
from tests import corekit
from tests.test_v2_phase2_e2e import _install_fake_video_engine


def grey(level):
    return np.full((128, 72), level, dtype=np.uint8)


@pytest.mark.parametrize("fps", [24, 30, 48, 50, 60])
def test_hold_ends_are_exclusive_and_track_real_time_including_last_frame(fps):
    film = [grey(100)] * fps + [grey(130 + n % 3) for n in range(2 * fps)]
    result = video_engine.scan_frames(iter(film), fps)
    assert result["cuts"] == [1.0]
    assert result["motion_review"] == [
        {"kind": "hold", "start_s": 1.0, "end_s": 3.0, "duration_s": 2.0},
    ]
    assert "motion_review" not in video_engine.scan_frames([grey(7)] * (fps * 2), fps,
                                                           black_spans=[{"start": 0, "duration_s": 2}])


def test_small_local_movement_slow_drifts_and_step_animation_are_protected():
    def detail(i):
        frame = grey(90)
        # Changes less than 1 percent of the whole image but about one quarter of one tile.
        frame[4:10, 2:8] = 90 if i % 2 else 167
        return frame

    for frames in ([detail(i) for i in range(100)], [grey(i // 2) for i in range(100)],
                   [grey((i // 3) * 6) for i in range(100)]):
        assert "motion_review" not in video_engine.scan_frames(iter(frames), 30)


def test_one_frame_change_must_return_to_almost_the_same_picture():
    a, b, c = grey(80), grey(220), grey(154)
    assert "motion_review" not in video_engine.scan_frames([a, b, c], 30)
    assert "motion_review" not in video_engine.scan_frames([a, b, b, a], 30)
    assert "motion_review" not in video_engine.scan_frames([a, b], 30)
    assert "motion_review" not in video_engine.scan_frames([], 30)
    for fps in (24, 60):
        frames = [a] * fps + [b] + [grey(81)] * fps
        found = video_engine.scan_frames(frames, fps)
        assert found["cuts"] == [1.0]
        assert found["motion_review"] == [
            {"kind": "single_frame_return", "frame": fps, "start_s": 1.0, "end_s": round(1 + 1 / fps, 3)},
        ]


def test_review_looks_at_longest_holds_and_early_flashes_without_failing_the_render(tmp_path, monkeypatch):
    holds = [{"kind": "hold", "start_s": start, "end_s": start + span, "duration_s": span}
             for start, span in [(0, 1.4), (2, 1.3), (4, 2), (7, 1.8)]]
    returns = [{"kind": "single_frame_return", "frame": n, "start_s": n / 30, "end_s": (n + 1) / 30}
               for n in [48, 102, 195, 275]]
    _install_fake_video_engine(monkeypatch, measured_overrides={"duration_s": 10, "motion_review": holds + returns})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Edit review"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "prompts-kit"})["board"]["id"]
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "items": [], "sizes": ["instagram/reel"],
        "edit": {"beats": [{"widget": "glass-title", "start": 0, "end": 10,
                            "widget_vars": {"headline": "Check the cut"}}]},
    }})
    assert checked["ok"], checked["errors"]
    run = checked["run"]["id"]
    result = tools.call(ws, "render", {"account": account, "run": run, "action": "both"})
    assert result["status"] == "ready", result
    notes = [item for item in result["look"] if item.get("kind") in ("hold", "single_frame_return")]
    assert [item["start_s"] for item in notes] == [0, 1.6, 3.4, 4, 6.5, 7]
    saved = files.report(ws.for_account(account), run)
    assert all(n["file"].endswith(".mp4") and n in saved["look"] for n in notes)
