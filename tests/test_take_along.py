"""A finished film as a folder that works without OpenClips (`render`, `action: export`)."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import renderer, video_engine
from core import files, take_along, tools, video_build
from core.answer import Refused
from tests import corekit

SCENE = """<template><div data-composition-id="a" data-width="1080" data-height="1920">
<img src="media/photo.jpg"><img src="media/logo.png"><b>Hello</b><!-- made in {home}/films -->
<script>(() => {{ (window.__timelines ||= {{}}).a = window.OpenClipsTimeline.timeline({{ paused: true }}); }})()</script></div></template>"""


def picture(ending: str, colour: int) -> bytes:
    return cv2.imencode(ending, np.full((64, 48, 3), colour, np.uint8))[1].tobytes()


@pytest.fixture
def film(tmp_path, monkeypatch):
    """A finished film of one drawn scene with a photo and a logo in it, and `film.export()`."""
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    call = lambda tool, **args: tools.call(ws, tool, args)     # noqa: E731
    acct = call("account", action="create", name="Quiet Brand", presenter_mode="footage_only")["account"]
    board = call("style", account=acct, action="new", name="A private name")["board"]["id"]
    home = ws.for_account(acct)
    home.write(home.path("scenes", "a.html"), SCENE.format(home=tmp_path / "home"))
    home.write(home.path("media", "photo.jpg"), picture(".jpg", 90))
    home.write(home.path("media", "logo.png"), picture(".png", 160))
    (player := tmp_path / "player.js").write_text("player")
    monkeypatch.setattr(renderer, "player_script", lambda: player)

    def render(tl, work_dir, out_mp4, **_):
        Path(out_mp4).write_bytes(corekit.mp4(2, 1080, 1920))
        return {"engine": "hyperframes", "version": "x", "reason": "", "fallback": False, "bytes": 9, "duration_s": 2.0, "width": 1080, "height": 1920, "fps": 30.0}
    monkeypatch.setattr(video_engine, "render_timeline", render)
    plan = {"version": 1, "board": board, "format": "short-edit", "kind": "video", "sizes": ["1080x1920"], "items": [], "brief": {"topic": "A note that nobody else reads"},
            "edit": {"duration_s": 2.0, "auto_hook": False, "motion_blur": True,
                     "beats": [{"id": "a", "device": "scene", "scene": "scenes/a.html", "media": ["media/photo.jpg", "media/logo.png"], "start": 0, "end": 2}]}}
    checked = call("plan", account=acct, action="check", plan=plan)
    assert checked["ok"], checked["errors"]

    class Film:
        run, account, call_, plan_, ws = checked["run"]["id"], acct, staticmethod(call), plan, home

        def build(self):
            assert (out := call("render", account=acct, run=self.run, action="build"))["ok"], out["errors"]

        def export(self):
            return call("render", account=acct, run=self.run, action="export")

        def folder(self, out) -> Path:
            return home.path(out["exported"][0]["folder"])
    one = Film()
    one.board = board
    one.build()
    return one


def test_the_folder_has_the_film_and_all_that_its_page_needs(film):
    out = film.export()
    assert out["ok"], out["errors"]
    folder = film.folder(out)
    held = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    assert {"film.mp4", "index.html", "play.html", "README.md", "scenes/a.html", "media/photo.jpg", "media/logo.png", "player/player.js", "vendor/timeline.js",
            "vendor/moves.js", "vendor/three.min.js", "licences/README.txt", "licences/three.js.txt"} <= held
    assert any(name.startswith("fonts/") for name in held) and any(name.endswith("-OFL.txt") for name in held)
    assert (folder / "film.mp4").read_bytes() == (files.out_folder(film.ws, film.run) / "film-1080x1920.mp4").read_bytes()
    said = (folder / "README.md").read_text()
    assert f"hyperframes@{renderer.VERSION} render" in said and "play.html" in said and "motion blur" in said and "Not in this folder" not in said
    assert out["exported"][0]["yours"] == ["media/logo.png", "media/photo.jpg"] and "nobody has said whose they are" in " ".join(out["warnings"])


def test_nothing_of_the_account_and_no_folder_of_this_computer_goes_along(film, tmp_path):
    folder = film.folder(film.export())
    text = "\n".join(p.read_text(errors="replace") for p in folder.rglob("*") if p.suffix in (".html", ".md", ".json", ".txt"))
    for private in (film.account, film.run, film.board, str(tmp_path), "Quiet Brand", "A private name", "A note that nobody else reads", "production_grammar"):
        assert private not in text, private
    assert json.loads((folder / "index.html").read_text().split('type="application/json">')[1].split("</script>")[0]).keys() == {"canvas"}


def test_the_folder_holds_copies(film):
    folder = film.folder(film.export())
    for name in ("media/photo.jpg", "scenes/a.html"):
        (folder / name).write_bytes(b"changed")
        assert film.ws.path(name).read_bytes() != b"changed"
    assert film.folder(film.export()).joinpath("scenes/a.html").read_bytes() != b"changed"


@pytest.mark.parametrize(("rights", "goes"), [("mine", True), ("licensed", False), ("reference", False)])
def test_a_file_that_is_not_theirs_to_pass_on_stays_here_and_is_named(film, rights, goes):
    kept = film.call_("cast", action="keep", account=film.account, board=film.board, file="media/logo.png", rights=rights, asset="logo", name="Logo", what="A mark")
    assert kept["ok"], kept["errors"]
    out = film.export()
    folder = film.folder(out)
    assert (folder / "media/logo.png").is_file() is goes and (folder / "media/photo.jpg").is_file()
    left = [one["file"] for one in out["exported"][0]["left_out"]]
    assert left == ([] if goes else ["media/logo.png"]) and ("`media/logo.png`" in (folder / "README.md").read_text()) is not goes
    assert ("Not in the folder: `media/logo.png`" in " ".join(out["warnings"])) is not goes and "media/logo.png" not in out["exported"][0]["yours"]


@pytest.mark.parametrize("used", [{"job": "presenter", "asset": "mila"}, {"job": "voice", "speaker": "mila"}])
def test_somebody_who_took_their_consent_back_does_not_go_along(film, monkeypatch, used):
    """Seen or heard. The records of consent are real ones. Only the Cast member is made up."""
    def record(name, withdrawn):
        files.save_person(film.ws.top, {"version": files.PERSON_VERSION, "id": name, "name": name.title(), "adult": True, "self": True, "covers": ["face", "voice"],
                                        "statement": "Yes, use my face and my voice.", "how": "said", "by": "me", "at": "2026-12-01T00:00:00Z", "withdrawn": withdrawn})
    monkeypatch.setattr(files, "asset_ids", lambda ws, board: ["mila", "somebody-else"])
    monkeypatch.setattr(files, "asset", lambda ws, board, name: {"id": name, "kind": "character", "real": True, "person": name})
    monkeypatch.setattr(files, "voice", lambda ws, board, name: {"person": name})
    record("somebody-else", "2026-12-30T00:00:00Z")      # who is in no shot of this film stops nothing
    record("mila", None)
    plan = {**film.plan_, "items": [{"id": "take", **used}]}
    assert take_along._consent(film.ws, plan) == []
    record("mila", "2026-12-31T00:00:00Z")
    monkeypatch.setattr(files, "plan", lambda ws, run: plan)
    with pytest.raises(Refused, match="withdrawn"):
        take_along.folder(film.ws, film.run)
    assert not film.ws.path("runs", film.run, "export").exists()


def test_only_the_film_as_it_is_now_is_taken_along(film):
    film.ws.write(film.ws.path("scenes", "a.html"), film.ws.path("scenes/a.html").read_text().replace("Hello", "Goodbye"))
    out = film.export()
    assert not out["ok"] and out["errors"][0]["class"] == "time" and "action: both" in out["errors"][0]["fix"]
    film.build()
    assert "Goodbye" in (film.folder(film.export()) / "scenes/a.html").read_text()
    shutil.rmtree(files.out_folder(film.ws, film.run))
    assert not film.export()["ok"]


def test_a_photo_is_known_with_and_without_what_a_phone_wrote_into_it(film):
    path = film.ws.path("media/photo.jpg")
    path.write_bytes(path.read_bytes()[:2] + b"\xff\xe1\x00\x10Exif\0\0where it is" [:18] + path.read_bytes()[2:])
    assert hashlib.sha256(path.read_bytes()).hexdigest() in take_along._sums(path) and len(take_along._sums(path)) == 2


def test_a_film_that_was_cut_tight_is_not_taken_for_an_old_one(film, monkeypatch):
    """The cuts give the timeline another digest, and the film says from which one before them it was made."""
    real = video_build._on_the_cuts
    monkeypatch.setattr(video_build, "_on_the_cuts", lambda ws, run, out, plan, tl, written, warnings: {**real(ws, run, out, plan, tl, written, warnings), "digest": "c" * 64})
    assert (out := film.export())["ok"], out["errors"]


def test_our_own_photo_and_a_clip_that_was_cut_to_length_are_not_called_the_persons(film, monkeypatch):
    photo, logo = (film.ws.path("media", name) for name in ("photo.jpg", "logo.png"))
    monkeypatch.setattr(take_along, "_known", lambda ws, run: take_along._sums(photo))
    assert film.export()["exported"][0]["yours"] == ["media/logo.png"]
    real = video_build.compile_preview_timelines
    def cut(*args):
        (one, size, tl, rel), = real(*args)[0]
        return [(one, size, {**tl, "tracks": {**tl["tracks"], "visuals": [{"source": film.ws.rel(logo), "cut_from": film.ws.rel(photo)}]}}, rel)], [], []
    monkeypatch.setattr(video_build, "compile_preview_timelines", cut)
    monkeypatch.setattr(video_engine, "_timeline_clips", lambda timeline: [])
    assert film.export()["exported"][0]["yours"] == []
