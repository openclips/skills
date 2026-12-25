"""Offline tests for declarative `production_grammar: code_animation` guard and auto-routing."""
from __future__ import annotations

from pathlib import Path

from core import tools
from tests import corekit
from tests.test_plan_creative_director import _install_production_easel


def _setup_board(tmp_path: Path, monkeypatch, *, pack_slug: str = "faceless-story"):
    _install_production_easel(monkeypatch, tmp_path / "reg")
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Northwind Story", "language": "en"})["account"]
    forked = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": pack_slug, "name": "Story Board"})
    assert forked["ok"], forked
    board = forked["board"]["id"]
    return ws, acc, board


def _codes(warnings: list) -> set[str]:
    return {w["code"] for w in warnings if isinstance(w, dict) and "code" in w}


def test_code_animation_prevents_accidental_paid_video_even_for_one_clip(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    bad_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "v1", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Animated cutaway shot 1."}]},
            {"id": "v2", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Animated cutaway shot 2."}]},
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "duration_s": 5.0},
                {"id": "v2", "kind": "video", "duration_s": 5.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
    assert not out["ok"] and "estimate" not in out
    assert any(err["class"] == "routing" for err in out["errors"])
    bad_plan["items"].pop()
    bad_plan["edit"]["visuals"].pop()
    blocked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
    assert not blocked["ok"] and "run" not in blocked
    bad_plan["brief"] = {"live_action_reason": "A real hand presses the mechanical switch."}
    allowed = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
    assert allowed["ok"] and allowed["estimate"]["to_pay_usd"] > 0


def test_code_animation_stays_clean_with_threejs_scenes_and_lightweight_cutout_images(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    scene_file = ws.for_account(acc).path("inbox", "beat1.html")
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")

    good_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "char1", "job": "image", "shape": "1:1", "seen": "Cartoon 2D sprite on neutral ground."},
        ],
        "edit": {
            "beats": [
                {"id": "b1", "kind": "scene", "html": "inbox/beat1.html", "duration_s": 10.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": good_plan})
    assert out["ok"], out["errors"]
    assert "code_animation_video_mismatch" not in _codes(out["warnings"])


def test_code_animation_guide_injects_automatic_grammar_directive(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    out = tools.call(ws, "plan", {
        "action": "guide",
        "account": acc,
        "board": board,
        "topic": "format",
        "format": "short-edit",
        "part": 1,
    })
    assert out["ok"], out
    assert "production_grammar: code_animation" in out["text"]
    assert "Three.js" in out["text"]
    assert "it passes the check on this board as the board is now" in out["text"]
    assert '"items": []' in out["text"]


def test_cinematic_film_board_does_not_trigger_code_animation_mismatch(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="cinematic-showcase")
    film_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "v1", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Limestone pavilion glide."}]},
            {"id": "v2", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Cedar colonnade walkway."}]},
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "duration_s": 5.0},
                {"id": "v2", "kind": "video", "duration_s": 5.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": film_plan})
    assert out["ok"], out["errors"]
    assert "code_animation_video_mismatch" not in _codes(out["warnings"])


def test_zero_item_edit_routes_straight_to_render_without_keys_or_uploads(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Quiet Studio"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "faceless-story"})["board"]["id"]
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"], "items": [], "edit": {"beats": []}}
    def check():
        return tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})

    assert not check()["ok"]
    beat = {"widget": "kinetic-type-swap", "widget_vars": {"words": [{"text": "Start here"}]},
            "start": 0, "end": 3}
    plan["edit"]["beats"].append(beat)
    ready = check()
    assert ready["ok"], ready["errors"]
    assert ready["estimate"]["rows"] == ready["estimate"]["leaves"] == []
    assert ready["estimate"]["to_pay_usd"] == 0 and ready["next"]["tool"] == "render"
    beat["end"] = 0
    assert not check()["ok"]
    beat.update(end=3, widget="not-a-widget")
    assert not check()["ok"]


def test_reference_motion_graphics_prevents_charge_even_on_a_plain_board(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="plain")
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"], "brief": {"clone_mode": "motion_graphics_clone"},
            "items": [{"id": "paid", "job": "video", "shape": "9:16", "seconds": 5,
                       "resolution": "720p", "shots": [{"seconds": 5, "seen": "Animated chart"}]}],
            "edit": {"beats": []}}
    check = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan, "dry_run": True})
    assert not check["ok"] and any(e["class"] == "routing" for e in check["errors"])
    assert "estimate" not in check and "run" not in check


def test_spotlight_reveals_one_phrase_per_interval_and_escapes_markup():
    from adapters.video_engine import _render_video_widget
    markup, css = _render_video_widget(
        "kinetic-type-swap", {"mode": "spotlight", "words": [{"text": "One <photo>"}, "Five hooks"]},
        t0=1.0, t1=5.0,
    )
    assert "is-spotlight" in markup and ".is-spotlight" in css
    assert "One &lt;photo&gt;" in markup
    assert 'data-reveal-at="1.0000"' in markup and 'data-reveal-at="3.0000"' in markup
    assert markup.count("<i></i>") == 2
    stack, _ = _render_video_widget("kinetic-type-swap", {"words": ["First", "Second"]}, t0=1, t1=5)
    assert "is-spotlight" not in stack and "w-kts-progress" not in stack


def test_native_audio_boolean_shortcut_validates_like_the_object_and_preserves_input(tmp_path, only_keys):
    from core import timeline
    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Local"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "faceless-story"})["board"]["id"]
    for flag in (False, True):
        audio = {"native_audio": flag}
        plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["instagram/reel"], "items": [], "edit": {"audio": audio, "beats": [
                    {"widget": "kinetic-type-swap", "widget_vars": {"words": ["One", "Two"]}, "end": 4}]}}
        out = tools.call(ws, "plan", {"action": "check", "account": account, "dry_run": True, "plan": plan})
        assert out["ok"] and not out["estimate"]["rows"]
        assert audio["native_audio"] is flag
        assert timeline._compile_native_audio(audio, {"native_audio": "preserve"})["enabled"] is flag

    plan["edit"]["audio"]["native_audio"] = "false"
    assert not tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})["ok"]


def test_widget_effects_end_at_the_cut_and_keep_the_requested_fade(tmp_path, only_keys):
    from core import timeline

    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Cut test"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "faceless-story"})["board"]["id"]
    scoped = ws.for_account(account)
    cue = {"kind": "gears-1", "at": 2.38, "end_s": 3.56, "fade_out_s": 0.04}
    edit = {"audio": {"sfx": [cue]}, "beats": [
        {"widget": "kinetic-type-swap", "widget_vars": {"words": ["Fine", "Coarse"]}, "start": 0, "end": 7}]}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"], "items": [], "edit": edit}
    def checked():
        return tools.call(ws, "plan", {"action": "check", "account": account, "dry_run": True, "plan": plan})

    assert checked()["ok"]
    audio = timeline._compile_audio(scoped, "r_00000001", edit, {}, timeline.load_manner(scoped, board), [], [])
    assert audio["sfx"][0]["duration_s"] == 1.18
    assert audio["sfx"][0]["fade_out_s"] == 0.04
    edit["audio"]["sfx"] = [{"kind": "gears-1", "at": 3.57, "max_duration_s": 0.65}]
    assert checked()["ok"]
    audio = timeline._compile_audio(scoped, "r_00000001", edit, {}, timeline.load_manner(scoped, board), [], [])
    assert audio["sfx"][0]["duration_s"] == 0.65
    for invalid in [{"max_duration_s": 0.65}, {"end_s": 2.38}, {"end_s": 1}, {"fade_out_s": -0.01}, {"duration_s": 2}]:
        edit["audio"]["sfx"] = [{**cue, **invalid}]
        assert not checked()["ok"]


def test_kit_sound_seconds_compile_at_the_requested_times_without_retry(tmp_path, only_keys):
    from core import files, frames, timeline

    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Dial"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "faceless-story"})["board"]["id"]
    scoped = ws.for_account(account)
    clicks = [("tap-1", 0), ("tap-2", 1.79), ("click-1", 3.57), ("click-2", 3.94),
              ("click-1", 4.24), ("tap-3", 5.6)]
    cues = [{"kind": name, "at_s": when, "max_duration_s": .26, "fade_out_s": .04} for name, when in clicks]
    draft = {"edit": {"beats": [{"widget": "kinetic-type-swap", "start": 0, "end": 8,
                                  "widget_vars": {"words": ["Set the dial", "Start the grind"]}}],
                      "audio": {"sfx": cues}}}
    route = tools.call(ws, "plan", {"action": "route", "account": account, "board": board, "plan": draft})
    checked = tools.call(ws, "plan", route["next"]["args"])
    assert checked["ok"], checked["errors"]
    assert not checked["estimate"]["rows"] and not checked["estimate"]["leaves"]
    result = timeline.compile_timeline(scoped, "r_00000001", plan=route["plan"], manifest_rows={},
                                       size_record=frames.size("instagram/reel"))
    compiled = result["tracks"]["audio"]["sfx"]
    assert [(v["kind"], v["at"]) for v in compiled] == clicks
    assert all("at_s" not in v and v["duration_s"] == .26 and v["fade_out_s"] == .04 for v in compiled)
    assert all("at" not in v for v in cues)
    plan = route["plan"]
    for invalid in ({"at_s": 2, "at": 3}, {"at_s": 3, "end_s": 2}, {"at_s": -1}, {"at_s": True}):
        plan["edit"]["audio"]["sfx"] = [{"kind": "tap-1", **invalid}]
        error = tools.call(ws, "plan", {"account": account, "action": "check", "plan": plan})
        assert not error["ok"] and "estimate" not in error
    assert not files.run_ids(scoped)


def test_local_scene_handoff_resolves_older_html_path_and_verifies_assets_before_creating_run(tmp_path, monkeypatch):
    from core import files, timeline

    ws, account, board = _setup_board(tmp_path, monkeypatch)
    scoped = ws.for_account(account)
    path = scoped.path("scenes", "dial.html")
    path.parent.mkdir(parents=True, exist_ok=True)
    beat = {"id": "dial", "html": "scenes/dial.html", "duration_s": 4}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"], "items": [], "edit": {"beats": [beat]}}

    def check():
        return tools.call(ws, "plan", {"action": "check", "plan": plan, "account": account})

    missing = check()
    assert not missing["ok"] and missing["errors"][0]["class"] == "file"
    path.write_text('<template><div data-composition-id="other"></div></template>')
    mismatch = check()
    assert not mismatch["ok"] and 'data-composition-id="dial"' in mismatch["errors"][0]["fix"]
    path.write_text("<template><div data-composition-id='dial' data-width='1080' data-height='1920'></div></template>")
    for field, value in [("scene", "other.html"), ("media", ["scenes/unknown.png"]),
                         ("media", [None]), ("media", "photo.mp4"), ("widget", "kinetic-type-swap")]:
        beat[field] = value
        bad = check()
        assert not bad["ok"] and "estimate" not in bad
        del beat[field]
    assert not files.run_ids(scoped)
    ready = check()
    assert ready["ok"] and ready["next"]["tool"] == "render", ready
    assert not ready["estimate"]["rows"] and not ready["estimate"]["leaves"]
    active = files.plan(scoped, ready["run"]["id"])
    actual = timeline._compile_beats(active["edit"])[0]
    assert actual["device"] == "scene" and actual["scene"] == "scenes/dial.html"
    assert timeline._with_scene(scoped, ready["run"]["id"], actual)["scene_sha256"] == files.sha256(path)
    beat["scene"] = beat.pop("html")
    assert timeline._compile_beats(plan["edit"])[0] == actual


def test_unbound_scene_library_fails_during_local_plan_check(tmp_path, monkeypatch):
    from core import files

    ws, account, board = _setup_board(tmp_path, monkeypatch)
    scoped = ws.for_account(account)
    path = scoped.path("scenes", "mist.html")
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"], "items": [], "edit": {"beats": [
                {"id": "mist", "scene": "scenes/mist.html", "start": 0, "end": 9}]}}
    def check(body):
        path.write_text('<template><div data-composition-id="mist">Camera</div><script>'
                        + body + '</script></template>')
        return tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})

    for code in ("const tl=gsap.timeline({paused:true});",
                 'window.__timelines["mist"] = window.gsap.timeline({paused:true});'):
        error = check(code)
        assert not error["ok"] and "estimate" not in error
        assert error["errors"][0]["field"] == "beats[mist].scene"
        assert "window.OpenClipsTimeline.timeline" in error["errors"][0]["fix"]
    assert check('// const tl=gsap.timeline({paused:true});\n'
                 'window.__timelines.mist = window.OpenClipsTimeline.timeline({paused:true});')["ok"]
    assert check('const gsap = window.OpenClipsTimeline; const tl=gsap.timeline({paused:true});')["ok"]
    assert check('const example = "const tl=gsap.timeline({paused:true});";')["ok"]
    assert not files.run_ids(scoped)
