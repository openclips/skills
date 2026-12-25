"""A 9:16 reel with HTML scene beats defaults to HyperFrames (#109), and when EffectCraft is
explicitly opted into (`requested_engine="effectcraft"`), HyperFrames draws each scene to a clip
first and EffectCraft composes those clips with the footage, the captions and the mix (#47).
No engine runs: each is faked at its seam."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from adapters import renderer, video_engine

SCENE = '<template><div id="root" data-composition-id="{id}" data-width="1080" data-height="1920"></div></template>'


def reel(folder: Path, *, more_beats=()) -> dict:
    """A 9-second reel: one shot, two scene beats, two captions and a mastered mix."""
    (folder / "scenes").mkdir(exist_ok=True)
    for sid in ("chat", "list"):
        (folder / "scenes" / f"{sid}.html").write_text(SCENE.format(id=sid))
    (folder / "shot.mp4").write_bytes(b"footage")
    (folder / "mix.wav").write_bytes(b"RIFFmix")
    scene = {"device": "scene", "placement": "room", "media": [], "needs_html": True}
    return {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 9.0, "needs_html": True, "_media_root": str(folder),
            "tracks": {"visuals": [{"id": "shot", "source": "shot.mp4", "kind": "video", "start": 0.0, "end": 9.0}],
                       "beats": [{**scene, "id": "chat", "scene": "scenes/chat.html", "start": 1.0, "end": 3.5},
                                 {**scene, "id": "list", "scene": "scenes/list.html", "start": 5.0, "end": 7.0}, *more_beats],
                       "captions": [{"text": "One link in", "start": 0.2, "end": 1.4}, {"text": "A film out", "start": 5.2, "end": 6.4}],
                       "audio": {"mix_file": "mix.wav"}, "end_card": {"enabled": False}}}


def test_scene_beats_alone_keep_a_vertical_reel_on_effectcraft(tmp_path):
    film = reel(tmp_path)

    # Under #109 HyperFrames-first, `auto` selects HyperFrames directly for vertical reels too
    auto_choice = video_engine.choose_engine(film, effectcraft_ok=True, hyperframes_ok=True)
    assert auto_choice["engine"] == "hyperframes" and auto_choice["fallback"] is False

    # Explicit opt-in `requested="effectcraft"` still composes with HyperFrames-rendered scene clips
    assert video_engine.choose_engine(film, requested="effectcraft", effectcraft_ok=True, hyperframes_ok=True) == {
        "engine": "effectcraft", "fallback": False,
        "reason": "explicitly requested effectcraft (optional/deprecated fallback); HyperFrames renders its 2 scene beat(s) to clips first"}
    screen = {"id": "ui", "device": "screen", "start": 7.5, "end": 8.5, "needs_html": True}
    assert video_engine.choose_engine(reel(tmp_path, more_beats=[screen]), effectcraft_ok=True, hyperframes_ok=True)["engine"] == \
        "hyperframes", "a built-in HTML device keeps its path"
    assert video_engine.choose_engine(film, effectcraft_ok=False, hyperframes_ok=True)["engine"] == "hyperframes", \
        "without EffectCraft, HyperFrames draws the whole reel"
    with pytest.raises(video_engine.EngineError, match="draws the scene beats"):
        video_engine.choose_engine(film, effectcraft_ok=True, hyperframes_ok=False)


@pytest.fixture
def engines(monkeypatch) -> dict:
    """Both engines and ffmpeg, faked: each call is kept, and each file it would make is made."""
    calls = {"hyperframes": [], "effectcraft": [], "ffmpeg": [], "pages": {}}

    def made(args, flag):
        if flag in args:
            Path(args[args.index(flag) + 1]).write_bytes(b"a picture")

    def hyperframes(args, cwd, timeout=0):
        cwd_path = Path(cwd)
        calls["hyperframes"].append((args[0], cwd_path))
        idx_html = cwd_path / "index.html"
        if idx_html.is_file():
            calls["pages"][cwd_path.parent.name] = idx_html.read_text(encoding="utf-8")
        made(args, "-o")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def effectcraft(args, cwd, timeout=0, fonts_dir=None):
        calls["effectcraft"].append(args[0])
        made(args, "--out")
        made(args, "--save-as")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def ffmpeg(args, timeout=0):
        calls["ffmpeg"].append(args)
        Path(args[-1]).write_bytes(b"0" * 2048)

    probe = {"streams": [{"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "30/1"}], "format": {"duration": "9.0"}}
    monkeypatch.setattr(video_engine, "_run_ffprobe", lambda args, timeout=0: subprocess.CompletedProcess(args, 0, json.dumps(probe), ""))
    monkeypatch.setattr(video_engine, "_run_ffmpeg", ffmpeg)
    monkeypatch.setattr(renderer, "run", hyperframes)
    monkeypatch.setattr(renderer, "ready", lambda: {"ok": True})
    monkeypatch.setattr(video_engine, "_run_effectcraft", effectcraft)
    monkeypatch.setattr(video_engine, "effectcraft_ready", lambda: {"ok": True, "version": video_engine.EFFECTCRAFT_VERSION})
    return calls


def captions(commands: list[dict]) -> list[dict]:
    """The commands that draw the captions."""
    def names(params: dict) -> set:
        return {params.get("name"), params.get("layer"), *(params.get("layers") or ())}
    return [c for c in commands if any(str(n).startswith("cap") for n in names(c["params"]) if n)]


def test_each_scene_is_drawn_once_and_enters_the_effectcraft_reel_at_its_beat(tmp_path, engines):
    film = reel(tmp_path)

    done = video_engine.render_timeline(film, tmp_path / "work", tmp_path / "reel.mp4", requested_engine="effectcraft")

    assert done["engine"] == "effectcraft" and engines["effectcraft"] == ["run", "render"]
    assert [(step, cwd.parent.name) for step, cwd in engines["hyperframes"]] == [
        ("lint", "chat"), ("render", "chat"), ("lint", "list"), ("render", "list")], "HyperFrames once for each scene"
    page = engines["pages"]["chat"]
    assert 'data-composition-src="scenes/chat.html" data-start="0.0000" data-duration="2.5000"' in page

    commands = json.loads((tmp_path / "work" / "commands.json").read_text())
    clips = {name: str(tmp_path / "work" / "scenes" / name) for name in ("scene-chat.mp4", "scene-list.mp4")}
    imported = next(c["params"]["paths"] for c in commands if c["command"] == "file.import")
    assert set(clips.values()) <= set(imported)
    added = [c["params"] for c in commands if c["command"] == "layer.addItem"]
    assert added == [{"item": "shot.mp4", "time": 0.0}, {"item": "scene-chat.mp4", "time": 1.0}, {"item": "scene-list.mp4", "time": 5.0}]
    timed = {c["params"]["layers"][0]: (c["params"]["in"], c["params"]["out"]) for c in commands if c["command"] == "layer.timing"}
    assert (timed["scene-chat.mp4"], timed["scene-list.mp4"]) == ((1.0, 3.5), (5.0, 7.0))
    first_caption = commands.index(captions(commands)[0])
    assert all(commands.index(c) < first_caption for c in commands if c["params"].get("layers") == ["scene-chat.mp4"]), \
        "the captions stay over the scenes"

    plain = video_engine.build_effectcraft_commands(video_engine._without_scenes(film))
    assert captions(commands) == captions(plain), "the same captions as the reel without its scenes"
    scenes_drawn, final = engines["ffmpeg"][:2], engines["ffmpeg"][-1]
    assert all(args.count("-i") == 1 for args in scenes_drawn), "a scene clip is silent"
    assert str(tmp_path / "mix.wav") in final and final.count("-i") == 2, "the reel carries the same mix"


def test_a_scene_that_ends_as_the_end_sheet_rises_stays_on_until_the_sheet_covers_it(tmp_path, engines):
    film = reel(tmp_path)
    film["tracks"]["visuals"] = []
    film["tracks"]["end_card"] = {"enabled": True, "start": 7.0, "duration_s": 2.0, "push_s": 0.65, "headline": "Send your first link."}

    video_engine.render_timeline(film, tmp_path / "work", tmp_path / "reel.mp4", requested_engine="effectcraft")

    page = engines["pages"]["list"]
    assert 'data-composition-src="scenes/list.html" data-start="0.0000" data-duration="2.6500"' in page
    commands = json.loads((tmp_path / "work" / "commands.json").read_text())
    timed = {c["params"]["layers"][0]: (c["params"]["in"], c["params"]["out"]) for c in commands if c["command"] == "layer.timing"}
    assert timed["scene-list.mp4"] == (5.0, 7.65), "under the rising sheet, not an empty frame"
    assert timed["scene-chat.mp4"] == (1.0, 3.5), "a scene that ends earlier keeps its end"
    whole = video_engine._build_hyperframes_html(film, comp_dir=tmp_path / "whole")
    assert 'data-composition-src="scenes/list.html" data-start="5.0000" data-duration="2.6500"' in whole, \
        "HyperFrames, drawing the whole reel without EffectCraft, keeps it on as well"
    assert 'data-composition-src="scenes/chat.html" data-start="1.0000" data-duration="2.5000"' in whole
