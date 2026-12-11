"""Offline tests for v2 tool-name parity, playbook patch files, chapter digest invalidation, shared bed SFX, and light-mode captions."""
from __future__ import annotations

from pathlib import Path

from adapters import host, video_engine
from core import chapters, data, tools, v2_next
from core.workspace import Workspace


def _make_ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))


def test_v2_next_rewrites_legacy_v1_tool_names_in_prose():
    raw = {
        "ok": False,
        "did": "plan check: failed",
        "errors": [{
            "field": "assets[0]",
            "fix": "Draw it with `board_draw` or show with `board_show`, then run `plan_check` and `edit_build`.",
            "step": {"who": "agent", "tool": "board_draw", "args": {"board": "b_12345678"}, "why": "Use `board_draw`."},
        }],
        "warnings": ["Call `verify_run` after `generate_start`."],
        "rows": [{"check": "built", "status": "fail", "fix": "Rebuild with `edit_build`."}],
        "files": [],
        "next": {"who": "agent", "tool": "board_show", "args": {"board": "b_12345678"}, "why": "Run `board_show` then `verdict_record`."},
    }
    adapted = v2_next.adapt_answer(raw, account_id="a_11111111")
    fix = adapted["errors"][0]["fix"]
    assert "`cast` (`action: draw`)" in fix and "`style` (`action: show`)" in fix
    assert "`plan` (`action: check`)" in fix and "`render` (`action: build`)" in fix
    for legacy in ("board_draw", "board_show", "plan_check", "edit_build", "verify_run", "generate_start", "verdict_record"):
        assert legacy not in fix
        assert legacy not in adapted["warnings"][0]
        assert legacy not in adapted["rows"][0]["fix"]
        assert legacy not in adapted["next"]["why"]


def test_social_post_format_uses_v2_tool_names_only():
    text = (Path(__file__).resolve().parent.parent / "packs" / "formats" / "social-post.md").read_text(encoding="utf-8")
    for legacy in ("board_keep", "plan_check", "generate_start", "edit_build", "verify_run", "verdict_record"):
        assert legacy not in text


def test_imp_035_style_patch_playbook_lists_instructions_in_files(tmp_path):
    ws = _make_ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Test Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]
    patched = tools.call(ws, "style", {
        "action": "patch",
        "account": acct,
        "board": board,
        "playbook_mode": "append_section",
        "section": "Brand Rules",
        "new_text": "Keep headlines under four words.",
        "reason": "test playbook patch file reporting",
    })
    assert patched["ok"]
    assert any(f.endswith("INSTRUCTIONS.md") for f in patched["files"]), f"Missing INSTRUCTIONS.md in {patched['files']}"


def test_imp_163_and_imp_096_chapter_presenter_sha_and_shared_bed_sfx(tmp_path):
    ws = _make_ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Longform Brand", "language": "en", "presenter_mode": "virtual_figure"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]
    acct_ws = ws.for_account(acct)
    run_id = acct_ws.mint("runs", "r")

    pres = acct_ws.path("inbox", "presenter.mp4")
    pres.parent.mkdir(parents=True, exist_ok=True)
    pres.write_bytes(b"presenter-take-v1-bytes")
    voice = acct_ws.path("inbox", "voice.wav")
    voice.write_bytes(b"RIFF0000WAVEfmt ")
    music = acct_ws.path("inbox", "music.mp3")
    music.write_bytes(b"ID3music")

    size_rec = data.size("youtube/video-1080p")
    plan = {
        "version": 1,
        "kind": "video",
        "format": "long-episode",
        "board": board,
        "sizes": ["youtube/video-1080p"],
        "items": [],
        "edit": {
            "presenter": {"source": "inbox/presenter.mp4"},
            "audio": {
                "voice_file": "inbox/voice.wav",
                "music_file": "inbox/music.mp3",
                "music_in_s": 3.5,
            },
            "chapters": [
                {
                    "id": "ch-1",
                    "title": "Chapter One",
                    "duration_s": 12.0,
                    "audio": {"sfx": [{"kind": "click-1", "at": 1.25}]},
                    "beats": [{"id": "b1", "device": "title", "start": 0.0, "end": 12.0, "headline": "Intro"}],
                },
                {
                    "id": "ch-2",
                    "title": "Chapter Two",
                    "duration_s": 12.0,
                    "audio": {"sfx": [{"kind": "chime-1", "at": 2.0, "duration_s": 1.5}]},
                    "beats": [{"id": "b2", "device": "title", "start": 0.0, "end": 12.0, "headline": "Middle"}],
                },
                {
                    "id": "ch-3",
                    "title": "Chapter Three",
                    "duration_s": 12.0,
                    "beats": [{"id": "b3", "device": "title", "start": 0.0, "end": 12.0, "headline": "Close"}],
                },
            ],
        },
    }

    ep1 = chapters.compile_episode(acct_ws, run_id, plan=plan, manifest_rows={}, account={"presenter_mode": "virtual_figure"}, size_record=size_rec)
    # shared_bed preserves music_in_s and chapter SFX cues offset by each chapter's start_s
    assert ep1["audio"]["shared_bed"] is True
    assert ep1["audio"]["music_in_s"] == 3.5
    sfx = ep1["audio"]["sfx"]
    assert len(sfx) == 2
    assert sfx[0]["kit_sound"] == "click-1" and sfx[0]["at"] == 1.25
    assert sfx[1]["kit_sound"] == "chime-1" and sfx[1]["at"] == 14.0 and sfx[1]["duration_s"] == 1.5

    # re-encoding presenter under the same filename changes chapter & episode digests
    ch1_digest_v1 = ep1["chapters"][0]["digest"]
    pres.write_bytes(b"presenter-take-v2-reencoded-bytes")
    ep2 = chapters.compile_episode(acct_ws, run_id, plan=plan, manifest_rows={}, account={"presenter_mode": "virtual_figure"}, size_record=size_rec)
    assert ep2["chapters"][0]["digest"] != ch1_digest_v1
    assert ep2["digest"] != ep1["digest"]


def test_imp_164_surface_light_caption_css_scoped_to_engine_container(tmp_path):
    tl = {
        "version": 1,
        "run_id": "r_11111111",
        "board_id": "b_11111111",
        "format": "short-edit",
        "surface": "light",
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
        "colours": {"paper": "#f9f5f0", "ink": "#1a1714", "accent": "#0055aa", "hi_dark": "#55aaff", "on_accent": "#ffffff"},
        "fonts": {"head": "inter-variable", "body": "inter-variable", "caption": "inter-variable"},
        "manner": {},
        "presenter": {"mode": "faceless_narrator", "layout": "none"},
        "tracks": {
            "visuals": [],
            "beats": [],
            "captions": [{"id": "c1", "start": 0.5, "end": 2.0, "text": "Clean daylight"}],
            "audio": {},
            "end_card": {"enabled": False},
        },
        "duration_s": 3.0,
    }
    html = video_engine._build_hyperframes_html(tl)
    assert '<div id="oc-captions" class="oc-captions">' in html
    assert ".surface-light #oc-captions .cap > span {" in html
    assert "\n      .surface-light .cap > span {" not in html
    assert 'document.querySelectorAll("#oc-captions .cap")' in html
