"""Regression tests for shared HyperFrames caching, zero-copy media staging, and render scratch cleanup."""
from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from adapters import audio as audio_adapter
from adapters import critic as critic_adapter
from adapters import renderer, video_engine
from core import accounts, files, outputs, tools
from tests import corekit


def _sample_mp4(path: Path, payload: bytes = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x11" * 2048) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _setup_video_run(ws, acct: str, *, clip_rel: str | None = None, episode: bool = False) -> tuple[str, str]:
    board_id = tools.call(ws, "style", {"account": acct, "action": "new", "name": "Disk Board"})["board"]["id"]
    if episode:
        plan = {
            "version": 1,
            "board": board_id,
            "format": "short-edit",
            "kind": "video",
            "sizes": ["1080x1920"],
            "items": [{"id": "vo", "job": "voice", "text": "Chapter one and two."}],
            "edit": {
                "audio": {"voice_file": clip_rel} if clip_rel else {},
                "chapters": [
                    {
                        "id": "ch1",
                        "title": "Intro",
                        "duration_s": 2.0,
                        "beats": [{"id": "b1", "kind": "title", "start": 0.0, "end": 2.0, "title": "One"}],
                    },
                    {
                        "id": "ch2",
                        "title": "Body",
                        "duration_s": 2.0,
                        "beats": [{"id": "b2", "kind": "title", "start": 0.0, "end": 2.0, "title": "Two"}],
                    },
                ],
            },
        }
    else:
        plan = {
            "version": 1,
            "board": board_id,
            "format": "short-edit",
            "kind": "video",
            "sizes": ["1080x1920"],
            "items": [{"id": "vo", "job": "voice", "text": "Hello world."}],
            "edit": {
                "script": "@{hook} Hello world. @{/hook}",
                "words": [
                    {"word": "Hello", "start": 0.1, "end": 0.5},
                    {"word": "world.", "start": 0.6, "end": 1.2},
                ],
                "visuals": (
                    [{"id": "v1", "kind": "video", "source": clip_rel, "start": 0.0, "end": 2.0}]
                    if clip_rel
                    else []
                ),
                "beats": [{"id": "b1", "kind": "title", "during_selection": "hook", "title": "Hello"}],
            },
        }
    chk = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan})
    assert chk["ok"] is True, chk["errors"]
    return board_id, chk["run"]["id"]


def test_shared_hyperframes_cache_is_reused_across_runs_and_skips_group_writable_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("HYPERFRAMES_CACHE_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_RENDER_LOCK_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_EXTRACT_CACHE_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_EXTRACT_CACHE_MAX_MB", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)

    fake_home = tmp_path / "home"
    fake_home.mkdir(mode=0o700)
    monkeypatch.setenv("HOME", str(fake_home))

    run1_comp = tmp_path / "runs" / "r_11111111" / "edit" / "build-v" / "comp"
    run2_comp = tmp_path / "runs" / "r_22222222" / "edit" / "build-v" / "comp"
    run1_comp.mkdir(parents=True)
    run2_comp.mkdir(parents=True)

    env1 = renderer.environment(work_dir=run1_comp)
    env2 = renderer.environment(work_dir=run2_comp)
    assert env1["HYPERFRAMES_CACHE_DIR"] == env2["HYPERFRAMES_CACHE_DIR"]
    assert Path(env1["HYPERFRAMES_CACHE_DIR"]) == fake_home / ".cache" / "hyperframes"
    assert env1["HYPERFRAMES_RENDER_LOCK_DIR"] == str(fake_home / ".cache" / "hyperframes" / "locks")
    assert env1["HYPERFRAMES_EXTRACT_CACHE_DIR"] == str(fake_home / ".cache" / "hyperframes" / "extract")
    assert env1["HYPERFRAMES_EXTRACT_CACHE_MAX_MB"] == renderer.DEFAULT_EXTRACT_CACHE_MAX_MB
    assert not (run1_comp / ".hyperframes-cache").exists()
    assert not (run2_comp / ".hyperframes-cache").exists()
    if hasattr(os, "getuid"):
        assert (os.lstat(env1["HYPERFRAMES_CACHE_DIR"]).st_mode & 0o022) == 0

    # When ~/.cache is group-writable (refused by HyperFrames CacheFolderNotPrivate), skip it cleanly
    # without altering ~/.cache's permissions and fall back to private ~/.local/share/openclips/hyperframes-cache.
    if hasattr(os, "getuid"):
        home_gw = tmp_path / "home-gw"
        gw_cache = home_gw / ".cache"
        gw_cache.mkdir(parents=True)
        os.chmod(home_gw, 0o700)
        os.chmod(gw_cache, 0o775)
        monkeypatch.setenv("HOME", str(home_gw))
        env_gw = renderer.environment(work_dir=run1_comp)
        assert Path(env_gw["HYPERFRAMES_CACHE_DIR"]) == home_gw / ".local" / "share" / "openclips" / "hyperframes-cache"
        assert stat.S_IMODE(os.lstat(gw_cache).st_mode) == 0o775
        assert not (gw_cache / "hyperframes").exists()

    # Explicit HYPERFRAMES_EXTRACT_CACHE_DIR=off is preserved verbatim without creating a folder named "off".
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("HYPERFRAMES_EXTRACT_CACHE_DIR", "off")
    env_off = renderer.environment(work_dir=run1_comp)
    assert env_off["HYPERFRAMES_EXTRACT_CACHE_DIR"] == "off"
    assert not (Path.cwd() / "off").exists()


def test_cleanup_project_history_and_legacy_cache_sweeper(tmp_path, monkeypatch):
    cache_dir = tmp_path / "hf-cache"
    cache_dir.mkdir(mode=0o700)
    monkeypatch.setenv("HYPERFRAMES_CACHE_DIR", str(cache_dir))

    # 1. Per-comp history cleanup removes ONLY the recorded UUID for that comp_dir.
    hist_uuid = "11111111-2222-3333-4444-555555555555"
    keep_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    hist_entry = cache_dir / "history" / hist_uuid
    (hist_entry / "blobs").mkdir(parents=True)
    (hist_entry / "blobs" / "big.bin").write_bytes(b"x" * 4096)

    keep_proj = tmp_path / "real-standalone-project"
    keep_proj.mkdir()
    keep_entry = cache_dir / "history" / keep_uuid
    (keep_entry / "blobs").mkdir(parents=True)
    (keep_entry / "blobs" / "keep.bin").write_bytes(b"y" * 2048)
    (keep_entry / "project.json").write_text(json.dumps({"dir": str(keep_proj)}), encoding="utf-8")

    comp_dir = tmp_path / "comp"
    (comp_dir / ".hyperframes").mkdir(parents=True)
    (comp_dir / ".hyperframes" / "history-id").write_text(f"{hist_uuid}\n", encoding="utf-8")

    freed = renderer.cleanup_project_history(comp_dir)
    assert freed == 4096
    assert not hist_entry.exists()
    assert keep_entry.is_dir()

    # 2. Legacy workspace cache sweeper removes old per-run edit/.hyperframes-cache + orphaned histories,
    #    skips recent caches (< min_age_s), and never touches raw/out or live standalone projects.
    ws_root = tmp_path / "workspace"
    old_cache = ws_root / "accounts" / "a_12345678" / "runs" / "r_11111111" / "edit" / "build-v" / "comp" / ".hyperframes-cache"
    (old_cache / "chrome").mkdir(parents=True)
    (old_cache / "chrome" / "chrome-headless-shell").write_bytes(b"c" * 8192)
    old_ts = time.time() - 3600
    os.utime(old_cache, (old_ts, old_ts))

    fresh_cache = ws_root / "accounts" / "a_12345678" / "runs" / "r_22222222" / "edit" / "build-v" / "comp" / ".hyperframes-cache"
    fresh_cache.mkdir(parents=True)
    (fresh_cache / "active.bin").write_bytes(b"a" * 1024)

    non_edit_cache = ws_root / "accounts" / "a_12345678" / "raw" / ".hyperframes-cache"
    non_edit_cache.mkdir(parents=True)
    (non_edit_cache / "user.bin").write_bytes(b"u" * 512)
    os.utime(non_edit_cache, (old_ts, old_ts))

    orphan_uuid = "99999999-8888-7777-6666-555555555555"
    orphan_entry = cache_dir / "history" / orphan_uuid
    (orphan_entry / "blobs").mkdir(parents=True)
    (orphan_entry / "blobs" / "stale.bin").write_bytes(b"s" * 3072)
    orphan_proj = orphan_entry / "project.json"
    orphan_proj.write_text(json.dumps({"dir": str(tmp_path / "gone-comp")}), encoding="utf-8")
    os.utime(orphan_proj, (old_ts, old_ts))

    dry = renderer.cleanup_legacy_caches(ws_root, dry_run=True, min_age_s=600.0)
    assert dry["dry_run"] is True
    assert len(dry["legacy_run_caches"]) == 1
    assert len(dry["orphaned_histories"]) == 1
    assert dry["bytes_freed"] >= 8192 + 3072
    assert old_cache.is_dir() and orphan_entry.is_dir()

    cleaned = renderer.cleanup_legacy_caches(ws_root, dry_run=False, min_age_s=600.0)
    assert cleaned["removed_dirs"] == 2
    assert not old_cache.exists()
    assert not orphan_entry.exists()
    assert fresh_cache.is_dir(), "fresh active cache (< min_age_s) must be spared"
    assert non_edit_cache.is_dir(), "non-edit paths must never be touched"
    assert keep_entry.is_dir(), "live standalone HyperFrames project history must be preserved"


def test_stage_media_file_hardlinks_when_possible_and_falls_back_on_exdev(tmp_path, monkeypatch):
    src = _sample_mp4(tmp_path / "raw" / "clip.mp4")
    dst_link = tmp_path / "comp" / "media" / "m00-clip.mp4"
    video_engine._stage_media_file(src, dst_link)
    assert dst_link.is_file()
    if hasattr(os, "link") and os.name != "nt":
        assert os.stat(src).st_ino == os.stat(dst_link).st_ino

    # Cross-device fallback copies bytes cleanly
    def _fail_exdev(_src, _dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(video_engine.os, "link", _fail_exdev)
    dst_copy = tmp_path / "comp" / "media" / "m01-clip.mp4"
    video_engine._stage_media_file(src, dst_copy)
    assert dst_copy.is_file()
    assert dst_copy.read_bytes() == src.read_bytes()
    assert os.stat(src).st_ino != os.stat(dst_copy).st_ino


def test_render_hyperframes_cleans_comp_picture_and_history_on_success_but_keeps_logs_on_failure(tmp_path, monkeypatch):
    cache_dir = tmp_path / "hf-cache"
    cache_dir.mkdir(mode=0o700)
    monkeypatch.setenv("HYPERFRAMES_CACHE_DIR", str(cache_dir))

    hist_uuid = "12345678-1234-1234-1234-123456789abc"
    hist_dir = cache_dir / "history" / hist_uuid

    def fake_run(args, cwd, timeout=None):
        if args[0] == "lint":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        (Path(cwd) / ".hyperframes").mkdir(parents=True, exist_ok=True)
        (Path(cwd) / ".hyperframes" / "history-id").write_text(hist_uuid, encoding="utf-8")
        (hist_dir / "blobs").mkdir(parents=True, exist_ok=True)
        (hist_dir / "blobs" / "vid.bin").write_bytes(b"v" * 4096)
        out_path = Path(args[args.index("-o") + 1])
        out_path.write_bytes(b"silent-picture-bytes" * 64)
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def fake_ffmpeg(args, timeout=600):
        Path(args[-1]).write_bytes(b"final-mp4-bytes" * 32)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(renderer, "run", fake_run)
    monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ffmpeg)

    work = tmp_path / "work"
    out_mp4 = tmp_path / "out.mp4"
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2.0}
    res = video_engine.render_hyperframes(tl, work, out_mp4)
    assert out_mp4.is_file() and res["bytes"] > 0
    assert not (work / "picture.mp4").exists(), "intermediate silent picture.mp4 must be removed after final encode"
    assert not (work / "comp").exists(), "comp/ staging folder must be removed on successful render"
    assert not hist_dir.exists(), "ephemeral HyperFrames history blobs must be pruned"

    # Failure path still preserves comp/render.log for debugging
    def fake_fail(args, cwd, timeout=None):
        if args[0] == "lint":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="✗ Render failed", stderr="oom")

    monkeypatch.setattr(renderer, "run", fake_fail)
    fail_work = tmp_path / "fail-work"
    with pytest.raises(video_engine.EngineError):
        video_engine.render_hyperframes(tl, fail_work, tmp_path / "fail.mp4")
    assert (fail_work / "comp" / "render.log").is_file()


def test_video_build_snapshot_preview_episode_and_critic_leave_zero_scratch_bloat(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acct = accounts.create(ws, name="Clean Disk Brand")[0]["id"]
    scoped = ws.for_account(acct)
    clip = _sample_mp4(scoped.path("inbox", "shot.mp4"))
    _, run_id = _setup_video_run(ws, acct, clip_rel="inbox/shot.mp4")

    # 1. Snapshot cleans snapshot-work-* and preview-prep-* while keeping PNGs in edit/snapshots/
    def fake_snap_run(args, cwd, timeout=150):
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, stdout=f"{renderer.VERSION}\n", stderr="")
        out_dir = Path(args[args.index("-o") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "frame-000.png").write_bytes(corekit.png((10, 20, 30), size=16))
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"_meta": {"version": renderer.VERSION}}), stderr="")

    monkeypatch.setattr(renderer, "run", fake_snap_run)
    snap_res = tools.call(ws, "render", {"account": acct, "run": run_id, "action": "snapshot", "inspect": {"at_s": [0.2]}})
    assert snap_res["ok"] is True, snap_res["errors"]
    edit_dir = files.edit_folder(scoped, run_id)
    assert list((edit_dir / "snapshots").glob("*.png"))
    assert not list(edit_dir.glob("snapshot-work-*"))
    assert not list(edit_dir.glob("preview-prep-*"))

    # 2. Partial preview cleans preview-work-*, preview-prep-*, and mix-preview-*.wav
    def fake_render_timeline(tl, work_dir, out_mp4, *, requested_engine="auto", range_s=None, quality=None):
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        (Path(work_dir) / "picture.mp4").write_bytes(b"leftover-pic")
        (Path(work_dir) / "comp").mkdir(exist_ok=True)
        (Path(work_dir) / "comp" / "index.html").write_text("<html></html>", encoding="utf-8")
        out_mp4 = Path(out_mp4)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(clip.read_bytes())
        return {
            "engine": "hyperframes",
            "version": renderer.VERSION,
            "reason": "test",
            "fallback": False,
            "file": str(out_mp4),
            "bytes": out_mp4.stat().st_size,
            "duration_s": 2.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        }

    monkeypatch.setattr(video_engine, "render_timeline", fake_render_timeline)
    prev_res = tools.call(
        ws, "render", {"account": acct, "run": run_id, "action": "build", "inspect": {"range_s": [0.0, 1.0], "quality": "draft"}}
    )
    assert prev_res["ok"] is True, prev_res["errors"]
    assert scoped.path(prev_res["preview_files"][0]).is_file()
    assert not list(edit_dir.glob("preview-work-*"))
    assert not list(edit_dir.glob("preview-prep-*"))
    assert not list(edit_dir.glob("mix-preview-*.wav"))

    # 3. Full video build commits out/*.mp4 and removes build-<out_id>/ completely
    out_id = outputs.video_id("1080x1920")
    built = tools.call(ws, "render", {"account": acct, "run": run_id, "action": "build"})
    assert built["ok"] is True, built["errors"]
    assert (files.out_folder(scoped, run_id) / f"{out_id}.mp4").is_file()
    assert not list(edit_dir.glob("build-*"))

    # 4. Critic verify removes critic-<out_id>/ proxy folder after critique finishes
    def fake_measure(path, **_kw):
        return {
            "width": 1080, "height": 1920, "fps": 30.0, "duration_s": 2.0,
            "has_audio": False, "integrated_lufs": None, "true_peak_db": None,
            "black_spans": [], "bytes": Path(path).stat().st_size,
        }

    def fake_critique(vid_path, *, work_dir=None, **_kw):
        assert work_dir is not None
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        (Path(work_dir) / "critic_output_proxy.mp4").write_bytes(b"proxy" * 1024)
        return {"verdict": "pass", "overall_score": 9.0, "blocking_defects": [], "cost_usd": 0.01}

    monkeypatch.setattr(video_engine, "measure_video", fake_measure)
    monkeypatch.setattr(critic_adapter, "critique_render", fake_critique)
    ver = tools.call(ws, "render", {"account": acct, "run": run_id, "action": "verify", "critic": True})
    assert ver["ok"] is True, ver["errors"]
    assert not list(edit_dir.glob("critic-*"))

    # 5. Episode build keeps cached chapter part-*.mp4 files while removing per-chapter part-<cid>/ work dirs
    _, ep_run_id = _setup_video_run(ws, acct, episode=True)
    monkeypatch.setattr(
        video_engine,
        "concat_videos",
        lambda parts, out_mp4, **_kw: (
            Path(out_mp4).parent.mkdir(parents=True, exist_ok=True),
            Path(out_mp4).write_bytes(clip.read_bytes()),
            {"file": str(out_mp4), "parts": len(parts), "bytes": clip.stat().st_size, "width": 1080, "height": 1920, "fps": 30.0, "duration_s": 4.0},
        )[2],
    )
    ep_built = tools.call(ws, "render", {"account": acct, "run": ep_run_id, "action": "build"})
    assert ep_built["ok"] is True, ep_built["errors"]
    ep_build_dir = files.edit_folder(scoped, ep_run_id) / f"build-{out_id}"
    assert (ep_build_dir / "chapters" / "01-ch1.mp4").is_file()
    assert (ep_build_dir / "chapters" / "02-ch2.mp4").is_file()
    assert not (ep_build_dir / "part-ch1").exists()
    assert not (ep_build_dir / "part-ch2").exists()


def test_audio_build_mixdown_owned_scratch_and_concat_cleanup(tmp_path, monkeypatch):
    # Owned scratch (work_dir=None) is removed after build_mixdown finishes
    voice = tmp_path / "voice.wav"
    audio_adapter.write_wav(voice, np.zeros((2, audio_adapter.SR // 4), dtype=np.float64))
    out_wav = tmp_path / "mix.wav"
    monkeypatch.setattr(
        audio_adapter,
        "loudnorm",
        lambda src, dst, **_kw: (
            audio_adapter.write_wav(Path(dst), np.zeros((2, audio_adapter.SR // 4), dtype=np.float64)),
            {"measured_i": -14.0, "measured_tp": -2.0, "measured_lra": 6.0},
        )[1],
    )
    monkeypatch.setattr(
        audio_adapter,
        "_converge_loudness",
        lambda path, **_kw: ({"integrated_lufs": -14.0, "true_peak_db": -2.0, "lra": 6.0}, False),
    )
    audio_adapter.build_mixdown(out_wav, voice_path=voice, clean_voice=True, work_dir=None)
    assert out_wav.is_file()
    assert not (tmp_path / ".mix-mix").exists()

    # concat_videos cleans up concat_parts.txt and temp WAVs
    p1 = _sample_mp4(tmp_path / "p1.mp4")
    p2 = _sample_mp4(tmp_path / "p2.mp4")
    scratch = tmp_path / "concat-work"

    def fake_ff(args, timeout=600):
        out_p = Path(args[-1])
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(b"x" * 128)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ff)
    monkeypatch.setattr(
        video_engine,
        "probe_video",
        lambda p: {"width": 1080, "height": 1920, "fps": 30.0, "duration_s": 4.0, "bytes": Path(p).stat().st_size},
    )
    video_engine.concat_videos([p1, p2], tmp_path / "joined.mp4", work_dir=scratch, target_lufs=-14.0)
    assert not (scratch / "concat_parts.txt").exists()
    assert not (scratch / "concat-audio-raw.wav").exists()
    assert not (scratch / "concat-audio-norm.wav").exists()


def test_renderer_cli_clean_cache_removes_legacy_run_caches(tmp_path, monkeypatch, capsys):
    cache_dir = tmp_path / "shared-hf"
    cache_dir.mkdir(mode=0o700)
    monkeypatch.setenv("HYPERFRAMES_CACHE_DIR", str(cache_dir))

    ws_root = tmp_path / "ws"
    stale = ws_root / "accounts" / "a_11111111" / "runs" / "r_aaaaaaaa" / "edit" / "build-v" / "comp" / ".hyperframes-cache"
    stale.mkdir(parents=True)
    (stale / "chrome-headless-shell").write_bytes(b"0" * 1024 * 64)

    rc = renderer._cli(["--clean-cache", "--workspace", str(ws_root), "--min-age-s", "0"])
    assert rc == 0
    assert not stale.exists()
    out = capsys.readouterr().out
    assert "Reclaimed" in out and "1 per-run cache(s)" in out
