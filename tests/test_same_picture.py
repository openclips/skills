"""A film whose sound alone has changed keeps its picture. Anything that the picture is made of draws it anew."""
from __future__ import annotations

import copy
import hashlib
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from adapters import renderer, video_engine as engine
from core import accounts, files, tools
from tests import corekit
from tests.test_motion_blur import Engine

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
SCENE = '<template><div data-composition-id="a"><img src="media/photo.png"><p>Fresh bread</p></div></template>'


def tone(path: Path, seconds: float, level: int) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 48000, 0, "NONE", ""))
        out.writeframes(level.to_bytes(2, "little") * round(48000 * seconds))
    return path


@pytest.fixture
def timeline(tmp_path):
    (tmp_path / "a.html").write_text(SCENE, encoding="utf-8")
    (tmp_path / "photo.png").write_bytes(corekit.png((200, 60, 20), 32))
    return {"canvas": {"width": 270, "height": 270, "fps": 30}, "duration_s": 1.0, "digest": "1" * 64, "_media_root": str(tmp_path),
            "colours": {"accent": "#ffc53d"},
            "tracks": {"beats": [{"id": "a", "device": "scene", "scene": "a.html", "media": ["photo.png"], "start": 0.0, "end": 1.0}],
                       "visuals": [{"id": "v", "kind": "image", "source": "photo.png", "start": 0.0, "end": .5, "audio_gain_db": -3.0}],
                       "audio": {"mix_file": "one.wav", "sfx": [{"kind": "tap-1", "at": .2, "gain_db": -6.0}]}}}


def drawing(timeline: dict, folder: Path) -> str:
    comp = engine._stage_hyperframes_comp(timeline, folder)
    return engine._drawing_digest(comp, [timeline["canvas"], engine._timeline_duration(timeline)])


def test_the_page_holds_nothing_of_the_sound(timeline, tmp_path):
    before = drawing(timeline, tmp_path / "one")
    page = (tmp_path / "one" / "comp" / "index.html").read_text(encoding="utf-8")
    assert "one.wav" not in page and "tap-1" not in page and "1" * 64 not in page and '"audio_gain_db"' not in page
    other = copy.deepcopy(timeline)
    other["digest"] = "2" * 64
    other["tracks"]["audio"] = {"mix_file": "two.wav", "sfx": []}
    other["tracks"]["visuals"][0]["audio_gain_db"] = -12.0
    assert drawing(other, tmp_path / "two") == before


@pytest.mark.parametrize("change", ["word", "scene", "photo", "colour", "size", "rate", "length", "place", "font", "runtime"])
def test_whatever_the_picture_is_made_of_draws_it_anew(timeline, tmp_path, monkeypatch, change):
    before = drawing(timeline, tmp_path / "one")
    if change in ("word", "scene"):
        (tmp_path / "a.html").write_text(SCENE.replace("Fresh", "Warm") if change == "word" else SCENE + "<!-- moved -->", encoding="utf-8")
    elif change == "photo":
        (tmp_path / "photo.png").write_bytes(corekit.png((200, 60, 21), 32))
    elif change == "colour":
        timeline["colours"]["accent"] = "#ffc53e"
    elif change in ("size", "rate"):
        timeline["canvas"]["width" if change == "size" else "fps"] += 2
    elif change == "length":
        timeline["duration_s"] = 1.1
    elif change == "place":
        timeline["tracks"]["visuals"][0]["end"] = .6
    elif change == "font":
        shelf = tmp_path / "shelf"
        shutil.copytree(engine.kit_fonts_dir(), shelf)
        for face in shelf.glob("*.ttf"):
            face.write_bytes(face.read_bytes() + b"\0")
        monkeypatch.setattr(engine, "KIT_FONTS_DIR", shelf)
    else:
        kit = tmp_path / "vendor"
        shutil.copytree(engine.kit_vendor_dir(), kit)
        (kit / "timeline.js").write_text("// another runtime", encoding="utf-8")
        monkeypatch.setattr(engine, "kit_vendor_dir", lambda: kit)
    assert drawing(timeline, tmp_path / "two") != before


def test_another_way_to_draw_draws_it_anew(timeline, tmp_path, monkeypatch):
    comp = engine._stage_hyperframes_comp(timeline, tmp_path / "one")
    seen = {engine._drawing_digest(comp, how) for how in ([None, 30, None, 1.0], [{"shutter": 180.0}, 30, None, 1.0], [{"shutter": 90.0}, 30, None, 1.0], [None, 30, "delivery", 1.0])}
    monkeypatch.setattr(engine, "HYPERFRAMES_VERSION", "0.0.0")
    seen.add(engine._drawing_digest(comp, [None, 30, None, 1.0]))
    code = tmp_path / "renderer.py"
    code.write_text("# another version of this code", encoding="utf-8")
    monkeypatch.setattr(renderer, "__file__", str(code))
    seen.add(engine._drawing_digest(comp, [None, 30, None, 1.0]))
    assert len(seen) == 6
    (comp / ".hyperframes").mkdir()
    (comp / ".hyperframes" / "note").write_text("the engine's own", encoding="utf-8")
    assert engine._drawing_digest(comp, [None, 30, None, 1.0]) in seen


def stream(path: Path, kind: str) -> str:
    done = subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-v", "error", "-i", str(path), "-map", f"0:{kind}", "-c", "copy", "-f", "md5", "-"],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True)
    return done.stdout


@needs_ffmpeg
@pytest.mark.parametrize("seconds", [1.0, 4.19])
def test_a_new_sound_lies_under_the_same_picture(timeline, tmp_path, monkeypatch, seconds):
    timeline["canvas"]["motion_blur"], timeline["duration_s"] = 180.0, seconds
    timeline["tracks"]["beats"][0]["end"], timeline["tracks"]["visuals"] = seconds, []
    for name, lasts, level in (("one", seconds, 900), ("two", seconds + .4, 5000)):
        tone(tmp_path / f"{name}.wav", lasts, level)
    drawn, film = Engine(monkeypatch, lambda t: 20 + 60 * t), tmp_path / "film.mp4"
    first = engine.render_hyperframes(timeline, tmp_path / "work", film)
    picture, sound, calls = stream(film, "v"), stream(film, "a"), len(drawn.calls)
    assert calls and first["drawing"] and "same_picture" not in first

    timeline["tracks"]["audio"] = {"mix_file": "two.wav"}
    timeline["digest"] = "2" * 64
    second = engine.render_hyperframes(timeline, tmp_path / "work", film, before=(film, first["drawing"]))     # the film may replace itself
    assert second["same_picture"] and second["drawing"] == first["drawing"] and second["motion_blur"] and len(drawn.calls) == calls
    assert stream(film, "v") == picture and stream(film, "a") != sound
    assert engine.probe_video(film)["duration_s"] == pytest.approx(round(seconds * 30) / 30, abs=.03)
    assert not (tmp_path / "work" / "comp").exists() and not list(tmp_path.glob("*.sound.mp4"))

    timeline["tracks"]["audio"] = {}
    assert engine.render_hyperframes(timeline, tmp_path / "work", film, before=(film, first["drawing"]))["same_picture"]
    assert stream(film, "v") == picture and not engine.probe_video(film)["has_audio"]

    timeline["canvas"]["motion_blur"] = 90.0
    third = engine.render_hyperframes(timeline, tmp_path / "work", film, before=(film, first["drawing"]))
    assert "same_picture" not in third and third["drawing"] != first["drawing"] and len(drawn.calls) > calls


@needs_ffmpeg
def test_a_film_that_cannot_be_read_is_drawn(timeline, tmp_path, monkeypatch):
    drawn, film = Engine(monkeypatch, lambda t: 20), tmp_path / "film.mp4"
    timeline["canvas"]["motion_blur"], timeline["tracks"]["visuals"], timeline["tracks"]["audio"] = 180.0, [], {}
    first = engine.render_hyperframes(timeline, tmp_path / "work", film)
    film.write_bytes(b"not a film")
    again = engine.render_hyperframes(timeline, tmp_path / "work", film, before=(film, first["drawing"]))
    assert "same_picture" not in again and engine.probe_video(film)["duration_s"] == pytest.approx(1) and len(drawn.calls) == 2


# --- What a Run keeps ----------------------------------------------------------------------------


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A run of one drawn film, and the calls that its renders made. Its picture hangs on the headline, as the engine would find."""
    ws = corekit.stage(tmp_path / "ws")
    acct = accounts.create(ws, name="Sound Brand")[0]["id"]
    board = tools.call(ws, "style", {"account": acct, "action": "new", "name": "Board"})["board"]["id"]
    ws.for_account(acct).write(ws.for_account(acct).path("scenes", "a.html"), SCENE.replace('<img src="media/photo.png">', "").encode())
    asked: list = []

    def render(tl, work_dir, out_mp4, *, requested_engine="auto", before=None, **_):
        headline = str([beat.get("headline") for beat in tl["tracks"]["beats"]])
        drawing = hashlib.sha256(headline.encode()).hexdigest()
        same = bool(before and before[1] == drawing)
        asked.append((before, same))
        Path(out_mp4).write_bytes(f"{headline} {tl['tracks']['audio'].get('sfx')}".encode())
        return {"engine": "hyperframes", "version": "x", "reason": "", "fallback": False, "bytes": 9, "duration_s": 2.0, "width": 1080, "height": 1920,
                "fps": 30.0, "drawing": drawing, **({"same_picture": True} if same else {"words": {"faults": [], "read": headline}})}

    monkeypatch.setattr(engine, "render_timeline", render)
    plan = {"version": 1, "board": board, "format": "short-edit", "kind": "video", "sizes": ["1080x1920"], "items": [],
            "edit": {"duration_s": 2.0, "auto_hook": False, "beats": [{"id": "b1", "kind": "title", "start": 0, "end": 1, "headline": "Hello"},
                                                                       {"id": "a", "device": "scene", "scene": "scenes/a.html", "start": 1, "end": 2}],
                     "audio": {"sfx": [{"kind": "tap-1", "at": .5}]}}}

    def build(change=lambda plan: None):
        change(plan)
        name = {"run": build.id} if build.id else {}
        checked = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan, **name})
        assert checked["ok"], checked["errors"]
        build.id = checked["run"]["id"]
        return tools.call(ws, "render", {"account": acct, "action": "build", "run": build.id})

    build.id, build.asked, build.ws = "", asked, ws.for_account(acct)
    return build


def louder(plan: dict) -> None:
    plan["edit"]["audio"]["sfx"][0]["gain_db"] = plan["edit"]["audio"]["sfx"][0].get("gain_db", -6) + 1


def test_a_run_keeps_the_picture_when_a_sound_changes(run):
    first = run()
    assert first["ok"], first["errors"]
    assert run.asked == [(None, False)]
    record, = files.run(run.ws, run.id)["video_outputs"]
    film = files.out_folder(run.ws, run.id) / f"{record['id']}.mp4"

    second = run(louder)
    after, = files.run(run.ws, run.id)["video_outputs"]
    assert run.asked[-1] == ((film, record["drawing"]), True)
    assert "kept its picture" in second["did"] and "rendered" not in second["did"]
    assert after["sha256"] != record["sha256"] and after["from"] != record["from"] and after["drawing"] == record["drawing"]
    assert after["words"] == record["words"], "the page is the same, and so is what was read on it"
    assert len(list((film.parent / "history").glob("*.mp4"))) == 1

    third = run(lambda plan: plan["edit"]["beats"][0].update(headline="Goodbye"))
    assert run.asked[-1][1] is False and "rendered 1 video(s)" in third["did"]


def test_a_film_that_was_changed_by_hand_or_made_before_this_is_drawn(run):
    run()
    record, = files.run(run.ws, run.id)["video_outputs"]
    film = files.out_folder(run.ws, run.id) / f"{record['id']}.mp4"
    film.write_bytes(b"cut by somebody else")
    run(louder)
    assert run.asked[-1] == (None, False)
    state = files.run(run.ws, run.id)
    files.save_run(run.ws, {**state, "video_outputs": [{k: v for k, v in one.items() if k != "drawing"} for one in state["video_outputs"]]})
    run(louder)
    assert run.asked[-1] == (None, False)
