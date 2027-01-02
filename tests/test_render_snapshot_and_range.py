"""Offline tests for ADR-0014 Phase 3: render snapshot, partial range_s previews, and word-labeled frame grids."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import renderer, video_engine
from core import accounts, files, tools, workspace
from tests import corekit
from tools import scene_analyze


def _make_sample_mp4(path: Path, *, seconds: float = 2.0, fps: int = 10, w: int = 160, h: int = 120) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, float(fps), (w, h))
    assert writer.isOpened()
    total = int(round(seconds * fps))
    for i in range(total):
        # Distinct bright colour per frame so we can assert frame pixels stay untouched by footer strip
        frame = np.full((h, w, 3), (40, 180, min(255, 60 + i * 8)), dtype=np.uint8)
        writer.write(frame)
    writer.release()
    assert path.is_file() and path.stat().st_size > 0
    return path


def _setup_video_run(ws, acct: str) -> tuple[str, str, Path]:
    scoped = ws.for_account(acct)
    board_id = tools.call(ws, "style", {"account": acct, "action": "new", "name": "Inspect Board"})["board"]["id"]
    ref_mp4 = _make_sample_mp4(scoped.path("refs", "reference.mp4"), seconds=2.0)

    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["1080x1920"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Hello world reveal now."},
        ],
        "edit": {
            "script": "@{hook} Hello world @{pop!} reveal now. @{/hook}",
            "words": [
                {"word": "Hello", "start": 0.10, "end": 0.45},
                {"word": "world", "start": 0.50, "end": 0.90},
                {"word": "reveal", "start": 1.15, "end": 1.55},
                {"word": "now.", "start": 1.60, "end": 1.95},
            ],
            "beats": [
                {"id": "b1", "kind": "title", "during_selection": "hook", "title": "Hello"},
            ],
        },
    }
    chk = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan})
    assert chk["ok"] is True
    return board_id, chk["run"]["id"], ref_mp4


def test_render_snapshot_resolves_anchors_forwards_flags_and_rejects_bad_inspect(tmp_path, monkeypatch):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Snap Brand")[0]["id"]
    _, run_id, _ = _setup_video_run(ws, acct)

    captured_calls: list[list[str]] = []

    def fake_run(args: list[str], cwd: Path, timeout: float = 150) -> subprocess.CompletedProcess:
        captured_calls.append(list(args))
        out_idx = args.index("-o") + 1
        out_dir = Path(args[out_idx])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "frame-000.png").write_bytes(corekit.png((20, 40, 60), size=16))
        (out_dir / "review-sheet.png").write_bytes(corekit.png((80, 90, 100), size=16))
        stdout = json.dumps({"_meta": {"version": renderer.VERSION}, "ok": True})
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(renderer, "run", fake_run)

    # 1. Valid snapshot using Semantic Anchor moment + explicit at_s + zoom + against_ref + review
    res = tools.call(
        ws,
        "render",
        {
            "account": acct,
            "run": run_id,
            "action": "snapshot",
            "inspect": {
                "at_s": [0.25],
                "at_moments": ["pop"],
                "zoom": "#captions",
                "zoom_scale": 2,
                "against_ref": "refs/reference.mp4",
                "review": True,
            },
        },
    )
    assert res["ok"] is True
    assert len(res["snapshots"]) == 2
    assert res["anchors"]["moments"]["pop"] == 1.15
    assert captured_calls, "renderer.run should have been called"
    cli_args = captured_calls[0]
    assert cli_args[:2] == ["snapshot", "."]
    assert "--at" in cli_args and cli_args[cli_args.index("--at") + 1] == "0.25,1.15"
    assert "--zoom" in cli_args and cli_args[cli_args.index("--zoom") + 1] == "#captions"
    assert "--zoom-scale" in cli_args and cli_args[cli_args.index("--zoom-scale") + 1] == "2"
    assert "--against" in cli_args and cli_args[cli_args.index("--against") + 1].endswith("refs/reference.mp4")
    assert "--review" in cli_args
    assert "--no-browser-gpu" in cli_args

    # 2. Unknown inspect key refused strictly (zero silent drop)
    bad_key = tools.call(
        ws, "render", {"account": acct, "run": run_id, "action": "snapshot", "inspect": {"bogus_flag": 1}},
    )
    assert bad_key["ok"] is False
    assert bad_key["errors"][0]["class"] == "shape"
    assert bad_key["errors"][0]["field"] == "inspect.bogus_flag"

    # 3. Path traversal in against_ref refused strictly
    bad_ref = tools.call(
        ws, "render", {"account": acct, "run": run_id, "action": "snapshot", "inspect": {"against_ref": "../escape.mp4"}},
    )
    assert bad_ref["ok"] is False
    assert bad_ref["errors"][0]["class"] == "reference"

    # 4. Unknown semantic anchor moment refused strictly
    bad_mom = tools.call(
        ws, "render", {"account": acct, "run": run_id, "action": "snapshot", "inspect": {"at_moments": ["missing_anchor"]}},
    )
    assert bad_mom["ok"] is False
    assert bad_mom["errors"][0]["class"] == "reference"
    assert bad_mom["errors"][0]["allowed"] == ["pop"]


def test_snapshot_examples_distinguish_seconds_from_a_frame_count(tmp_path):
    import re

    from core import guide, mcp, render_ops

    ws = corekit.workspace(tmp_path / "ws")
    tool = next(row for row in mcp.tool_definitions() if row["name"] == "render")
    assert "inspect.at_s" in tool["description"]
    description = next(line for line in guide.start(ws).splitlines() if "For snapshots set" in line)
    examples = [json.loads(s) for s in re.findall(r"\{[^{}]+\}", description)]
    times, count, strip = [render_ops._validate_inspect(ws, example) for example in examples]
    assert times == {"at_s": [0, 1, 3.2]}
    assert count == {"frames": 6}
    assert strip == {"range_s": (0, 3), "step_s": 0.25}

    # The client supplied seconds as a count. Keep the unit explicit on recovery.
    acct = accounts.create(ws, name="Snapshot test")[0]["id"]
    _, run_id, _ = _setup_video_run(ws, acct)
    wrong = tools.call(ws, "render", {
        "action": "snapshot", "account": acct, "run": run_id,
        "inspect": {"frames": [0, 1, 3.2, 3.7, 5.45, 5.9, 7.75, 8.35, 10.5]},
    })
    assert not wrong["ok"] and wrong["errors"][0]["field"] == "inspect.frames"
    assert '"at_s"' in wrong["errors"][0]["fix"]


def test_render_build_with_range_s_writes_preview_only_and_leaves_out_untouched(tmp_path, monkeypatch):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Range Brand")[0]["id"]
    scoped = ws.for_account(acct)
    _, run_id, _ = _setup_video_run(ws, acct)

    recorded_kwargs: list[dict] = []

    def fake_render_timeline(tl, work_dir, out_mp4, *, requested_engine="auto", range_s=None, quality=None):
        recorded_kwargs.append({"out_mp4": Path(out_mp4), "range_s": range_s, "quality": quality})
        Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)
        Path(out_mp4).write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 32)
        return {
            "engine": "hyperframes",
            "version": renderer.VERSION,
            "reason": "partial range preview",
            "fallback": False,
            "file": str(out_mp4),
            "bytes": Path(out_mp4).stat().st_size,
            "duration_s": round(range_s[1] - range_s[0], 3) if range_s else 2.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        }

    monkeypatch.setattr(video_engine, "render_timeline", fake_render_timeline)

    res = tools.call(
        ws,
        "render",
        {
            "account": acct,
            "run": run_id,
            "action": "both",
            "inspect": {"range_s": [0.5, 1.75], "quality": "draft"},
        },
    )
    assert res["ok"] is True
    assert res["preview"] is True
    assert res["range_s"] == [0.5, 1.75]
    assert res["quality"] == "draft"
    assert len(res["preview_files"]) == 1
    assert "/edit/preview-" in res["preview_files"][0]
    assert scoped.path(res["preview_files"][0]).is_file()

    # Verify native flags reached render_timeline
    assert len(recorded_kwargs) == 1
    assert recorded_kwargs[0]["range_s"] == (0.5, 1.75)
    assert recorded_kwargs[0]["quality"] == "draft"

    # Crucial contract: `out/` and `run["video_outputs"]` stay 100% untouched!
    out_dir = files.out_folder(scoped, run_id)
    assert not out_dir.exists() or not list(out_dir.glob("*.mp4"))
    assert not files.run(scoped, run_id).get("video_outputs")


def test_a_part_of_the_film_is_drawn_with_its_blur_when_it_is_asked_for(tmp_path, monkeypatch):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Blur Brand")[0]["id"]
    scoped = ws.for_account(acct)
    _, run_id, _ = _setup_video_run(ws, acct)
    seen: list[dict] = []

    def fake_render_timeline(tl, work_dir, out_mp4, *, requested_engine="auto", **kwargs):
        seen.append(kwargs)
        Path(out_mp4).write_bytes(b"film")
        return {"engine": "hyperframes", "version": "x", "reason": "", "fallback": False, "bytes": 4,
                **({"motion_blur": {"shutter": 180.0}} if len(seen) == 1 else {})}

    monkeypatch.setattr(video_engine, "render_timeline", fake_render_timeline)

    def ask(action="build", **inspect):
        return tools.call(ws, "render", {"account": acct, "run": run_id, "action": action, "inspect": inspect})

    without = ask(range_s=[0, 1], motion_blur=True)
    assert not without["ok"] and "`edit.motion_blur: true`" in without["errors"][0]["fix"] and not seen

    plan = files.plan(scoped, run_id)
    checked = tools.call(ws, "plan", {"account": acct, "action": "check", "run": run_id, "plan": {**plan, "edit": {**plan["edit"], "motion_blur": True}}})
    assert checked["ok"], checked["errors"]
    done = ask(range_s=[0, 1], motion_blur=True)
    assert done["ok"] and "with motion blur" in done["did"] and done["preview_files"][0].endswith("0-1s-blur.mp4")
    assert seen[-1]["blurred"] is True and seen[-1]["range_s"] == (0, 1) and not files.run(scoped, run_id).get("video_outputs")
    assert any("keeps the blur of its own camera" in one for one in ask(range_s=[0, 1], motion_blur=True)["warnings"])
    assert ask(range_s=[0, 1])["ok"] and "blurred" not in seen[-1]

    for wrong in ({"motion_blur": True}, {"motion_blur": True, "range_s": [0, 12]}, {"motion_blur": True, "quality": "draft"}, {"motion_blur": "yes", "range_s": [0, 1]}):
        refused = ask(**wrong)
        assert not refused["ok"] and refused["errors"][0]["field"] == "inspect.motion_blur"
    still = ask("snapshot", range_s=[0, 1], motion_blur=True)
    assert not still["ok"] and "`action: build`" in still["errors"][0]["fix"] and len(seen) == 3


def test_build_transcript_grid_and_cli_places_text_strictly_below_frame(tmp_path):
    vid = _make_sample_mp4(tmp_path / "demo.mp4", seconds=2.0, fps=10, w=160, h=120)
    words = [
        {"word": "Samo", "start": 0.1, "end": 0.4},
        {"word": "hiljadu", "start": 0.5, "end": 0.9},
        {"word": "šesto", "start": 1.0, "end": 1.4},
        {"word": "eura", "start": 1.5, "end": 1.9},
    ]
    out_dir = tmp_path / "grids"
    res = video_engine.build_transcript_grid(
        vid,
        out_dir,
        words=words,
        around_phrase="hiljadu sesto",
        padding_s=0.3,
        cols=2,
        rows=2,
        cell_w=240,
    )
    assert len(res["files"]) == 1
    assert res["start_s"] == 0.2
    assert res["end_s"] == 1.7
    sheet = cv2.imread(res["files"][0])
    assert sheet is not None
    tile_w, tile_h = res["frame_size"]
    footer_h = res["footer_h"]
    assert sheet.shape[1] == 2 * tile_w + 4
    assert sheet.shape[0] == 2 * (tile_h + footer_h) + 4

    # Top-left cell's frame pixels (y < tile_h) stay bright green/blue (no text overlay!),
    # while the footer strip strictly below (tile_h <= y < tile_h + footer_h) is dark.
    frame_mean = sheet[10 : tile_h - 10, 10 : tile_w - 10].mean()
    footer_mean = sheet[tile_h + 2 : tile_h + footer_h - 2, 10 : tile_w - 10].mean()
    assert frame_mean > 80.0
    assert footer_mean < 60.0

    # CLI wrapper `tools/scene_analyze.py --grid`
    words_json = tmp_path / "words.json"
    words_json.write_text(json.dumps({"words": words}), encoding="utf-8")
    cli_out = tmp_path / "cli_grids"
    rc = scene_analyze.main([
        str(vid),
        "--grid",
        "--transcript",
        str(words_json),
        "--every",
        "0.5",
        "--cols",
        "2",
        "--rows",
        "2",
        "--cell",
        "200",
        "--out",
        str(cli_out),
    ])
    assert rc == 0
    assert list(cli_out.glob("grid-*.png"))
