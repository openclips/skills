"""The finished film in the Library, and its earlier versions here (`core/keep.py`, ADR-0016)."""
from __future__ import annotations

import hashlib
import json
import re
import time

import corekit
import pytest

from adapters import network, providers
from adapters.providers import openclips_api
from core import accounts, draw, files, jobs, keep, render_ops, scope, tools, video_build, where, work
from core.answer import Refused
from core.steps import render

BASE = "https://api.example.com"
RUN = "r_00000001"
pytestmark = pytest.mark.library_films


class Shelf:
    """The service as far as a film needs it: a place to put the bytes, and the Library's list."""

    def __init__(self):
        self.put, self.made, self.broken = [], [], 0

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        if url.endswith("/auth/me/"):
            return self._say({"workspaces": [{"id": 976}]})
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://bucket.example.com/film?X-Signature=secret", "assetKey": "k/film.mp4"})
        if method == "PUT":
            if self.broken:
                return self.broken, {}, b"no"
            self.put.append(data)
            return 200, {}, b""
        if url.endswith("/generated_creatives/"):
            self.made.append({"url": url, **json.loads(data)})
            return self._say({"id": 500 + len(self.made)})
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body):
        return 200, {}, json.dumps(body).encode()


@pytest.fixture
def shelf(monkeypatch, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": BASE})
    openclips_api.clear_cache()
    fake = Shelf()
    monkeypatch.setattr(network, "request", fake)
    monkeypatch.setattr(keep, "WAIT_S", 0.0)
    yield fake
    openclips_api.clear_cache()


class Desk:
    """An Account with one finished film. `paid` says whether a clip of it was bought."""

    def __init__(self, folder, monkeypatch, paid=True):
        self.top = corekit.stage(folder)
        self.account = tools.call(self.top, "account", {"action": "create", "name": "Kafa", "language": "en"})["account"]
        self.board = tools.call(self.top, "style", {"action": "fork", "account": self.account, "pack": "plain"})["board"]["id"]
        self.ws = self.top.for_account(self.account)
        self.state = {"id": RUN, "video_outputs": []}
        self.plan = {"kind": "video", "board": self.board, "edit": {}}
        self.jobs = [{"model": "openclips-video", "state": "done", "handle": {"workspace_id": "976"}}] if paid else []
        monkeypatch.setattr(files, "run", lambda ws, run_id: self.state)
        monkeypatch.setattr(files, "save_run", lambda ws, state: self.state.update(state))
        monkeypatch.setattr(files, "plan", lambda ws, run_id: self.plan)
        monkeypatch.setattr(files, "verdicts", lambda ws, run_id: {"verdicts": [{"seen": seen} for seen in self.judged]})
        monkeypatch.setattr(jobs, "records", lambda ws, scope: self.jobs)
        monkeypatch.setattr(video_build.plans, "check", lambda ws, plan: {"errors": []})
        self.judged: list[str] = []

    def build(self, cut: bytes) -> dict:
        """What a render does at its end: the staged film takes its place in `out/`."""
        stage = self.ws.path("runs", RUN, "edit", "film.staged.mp4")
        stage.parent.mkdir(parents=True, exist_ok=True)
        stage.write_bytes(cut)
        record = {"id": "film", "file": "out/film.mp4", "sha256": files.sha256(stage), "width": 720, "height": 1280, "duration_s": 30.7,
                  "size": "720x1280", "bytes": len(cut), "fps": 30.0, "engine": "e", "version": "1", "reason": "", "fallback": False,
                  "timeline": "timeline.json", "from": "0" * 64, "at": "2026-12-23T00:00:00Z"}
        return video_build._commit_result(self.ws, RUN, files.digest(self.plan), {
            "files": [], "warnings": [], "video_outputs": [record], "built": ["film"], "engine": {}, "is_episode": False, "timeline": "",
            "staged": [(stage, files.out_folder(self.ws, RUN) / "film.mp4")]})

    def work(self):
        """The host's worker does what waits."""
        waiting, self.top.host.waiting = self.top.host.waiting, []
        for name in waiting:
            work.take(self.top, name)
        return waiting


def test_a_film_with_paid_clips_goes_to_the_library_that_paid(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    (row,) = keep.save(desk.ws, RUN)
    assert row["state"] == "saving" and "on its way" in keep.said([row])[0]
    assert desk.work() == [f"{desk.account}:save-{RUN}"]
    (row,) = keep.save(desk.ws, RUN)
    assert (row["state"], row["creative_id"], row["workspace"], row["version"]) == ("saved", "501", "976", 1)
    assert "in the Library of workspace 976, under Uploads (version 1, creative 501)" in keep.said([row])[0]
    assert shelf.put == [b"first cut"] and shelf.made[0]["url"].endswith("/workspaces/976/generated_creatives/")
    assert re.fullmatch(r"Kafa: .+, version 1", shelf.made[0]["headline"]) and shelf.made[0]["contentHash"] == row["sha256"]
    assert not desk.top.host.waiting, "a film that is there is not sent again"


def test_a_film_that_the_person_changed_since_does_not_go_there(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    desk.state["video_outputs"][0]["changed"] = "2026-12-30T00:00:00Z"
    assert keep.save(desk.ws, RUN) == keep.save(desk.ws, RUN, asked=True) == [] and not desk.top.host.waiting
    desk.build(b"second cut")
    keep.save(desk.ws, RUN), desk.work()
    assert shelf.put == [b"second cut"]


def test_a_new_cut_is_a_new_version_there_and_keeps_the_old_one_here(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    assert "previous" not in desk.build(b"first cut")
    keep.save(desk.ws, RUN), desk.work()
    assert desk.build(b"second cut")["previous"] == [f"runs/{RUN}/out/history/film.v1.mp4"]
    (row,) = keep.save(desk.ws, RUN)
    desk.work()
    assert row["version"] == 2 and [made["headline"][-9:] for made in shelf.made] == ["version 1", "version 2"]
    assert [one["state"] for one in keep.films(desk.ws, RUN)] == ["saved", "saved"]
    out = files.out_folder(desk.ws, RUN)
    assert (out / "history" / "film.v1.mp4").read_bytes() == b"first cut" and (out / "film.mp4").read_bytes() == b"second cut"
    assert "previous" not in desk.build(b"second cut"), "the same film makes no version"


def test_the_answer_of_a_second_build_names_the_film_that_made_room(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    monkeypatch.setattr(video_build, "draw_video", lambda ws, run_id, **_: desk.build(b"cut %d" % len(built)))
    monkeypatch.setattr(render_ops.runs, "view", lambda ws, run_id: {})
    monkeypatch.setattr(render_ops.where, "run_next", lambda ws, shown: {"who": "none", "why": ""})
    monkeypatch.setattr(render_ops.where, "shown_run", lambda shown: {})
    built = []
    for _ in range(2):
        draw.ask(desk.ws, RUN, kind="video", plan_digest="d")
        built.append(draw.run(desk.ws, RUN))                     # what the worker keeps, and the next call reads
        assert built[-1]["state"] == "done", built[-1]["errors"]
    assert render_ops._ended(desk.ws, RUN, files.drawing(desk.ws, RUN))["previous"] == [f"runs/{RUN}/out/history/film.v1.mp4"]
    assert "previous" not in render_ops._ended(desk.ws, RUN, {**files.drawing(desk.ws, RUN), "previous": []})


def test_old_versions_are_let_go_but_never_one_that_a_person_judged(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    monkeypatch.setattr(keep, "MOST_VERSIONS", 2)
    desk.build(b"cut 1")
    desk.judged = [desk.state["video_outputs"][0]["sha256"]]
    for n in range(2, 7):
        desk.build(b"cut %d" % n)
    assert [path.read_bytes() for path in keep.history(desk.ws, RUN, "film")] == [b"cut 1", b"cut 4", b"cut 5"]
    assert keep.version(desk.ws, RUN, "film") == 6, "a number is never used twice"


def test_a_film_that_nothing_was_paid_for_leaves_only_when_it_is_asked_for(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch, paid=False)
    desk.build(b"my own footage")
    assert keep.save(desk.ws, RUN) == [] and not desk.top.host.waiting
    keep.save(desk.ws, RUN, asked=True)
    assert desk.work() and shelf.put == [b"my own footage"]


def test_an_account_can_say_no_once(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"a client's film")
    rows = [{"pays": True, "model": "openclips-video"}]
    assert "saved to the Library of the same workspace" in keep.told(desk.ws, {"kind": "video", "edit": {}}, rows)
    out = tools.call(desk.top, "account", {"action": "update", "account": desk.account, "payload": {"save_to_library": False}})
    assert out["ok"] and accounts.get(desk.top, desk.account)["save_to_library"] is False
    assert keep.save(desk.ws, RUN) == [] and keep.told(desk.ws, {"kind": "video", "edit": {}}, rows) == ""
    wrong = tools.call(desk.top, "account", {"action": "update", "account": desk.account, "payload": {"save_to_library": "no"}})
    assert not wrong["ok"]


def test_the_question_says_so_only_where_a_film_and_a_library_are(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    film, paid = {"kind": "video", "edit": {}}, [{"pays": True, "model": "openclips-video"}]
    assert keep.told(desk.ws, {"kind": "static"}, paid) == ""
    assert keep.told(desk.ws, {"kind": "video"}, paid), "the clips can be cut later"
    assert keep.told(desk.ws, film, [{"pays": True, "model": "eleven-v4"}, {"pays": False, "waits": "x", "model": "openclips-video"}]), "a later wave"
    assert keep.told(desk.ws, film, [{"pays": False, "model": "openclips-video"}, {"pays": True, "model": "eleven-v4"}]) == ""
    assert "keep.told" in open(where.__file__, encoding="utf-8").read()


def test_a_film_that_could_not_be_saved_is_still_finished(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    shelf.broken = 403
    keep.save(desk.ws, RUN), desk.work()
    (row,) = keep.save(desk.ws, RUN)
    words, (warning,) = keep.said([row])
    assert row["state"] == "failed" and words == "" and "action: save" in warning and "Signature" not in json.dumps(row)
    assert not desk.top.host.waiting, "it is not tried again and again by itself"
    shelf.broken = 0
    keep.save(desk.ws, RUN, asked=True), desk.work()
    assert keep.films(desk.ws, RUN)[-1]["state"] == "saved"


def test_a_worker_that_died_is_followed_by_another_one(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    keep.save(desk.ws, RUN)
    desk.top.host.waiting.clear()                      # it never ran
    keep.save(desk.ws, RUN)
    assert not desk.top.host.waiting, "it may still start"
    monkeypatch.setattr(keep, "GRACE_S", 0.0)
    keep.save(desk.ws, RUN)
    assert desk.work() and len(shelf.made) == 1


def test_without_a_key_nothing_is_sent_and_save_says_why(only_keys, tmp_path, monkeypatch):
    only_keys({})
    monkeypatch.setattr(network, "request", lambda *_, **__: pytest.fail("the network was opened"))
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    assert keep.save(desk.ws, RUN) == []
    with pytest.raises(Refused) as no:
        render_ops.save(desk.ws, RUN)
    assert "needs an API key" in no.value.errors[0]["rule"]


def test_render_says_where_the_film_is_once_it_holds_its_rows(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    held = {"ok": True, "did": "render verify: ready", "status": "ready", "warnings": ["w"]}
    assert "library" not in render._saved(desk.ws, RUN, {**held, "status": "fail"}, time.monotonic()) and not desk.top.host.waiting
    out = render._saved(desk.ws, RUN, held, time.monotonic())
    assert out["library"][0]["state"] == "saving" and out["did"].startswith("render verify: ready; on its way") and out["warnings"] == ["w"]


# --- what a review found -------------------------------------------------------------------------

def test_no_signed_address_reaches_a_record_or_an_answer(shelf, tmp_path, monkeypatch):
    film = tmp_path / "film.mp4"
    film.write_bytes(b"cut")
    said = {"sha256": hashlib.sha256(b"cut").hexdigest(), "title": "t", "description": "d", "workspace_id": "976"}
    answer = shelf.__call__

    def unfinished(method, url, **more):
        return shelf._say({"uploadUrl": "https://bucket.example.com/film?X-Signature=secret"}) if "presigned" in url else answer(method, url, **more)

    def cut_off(method, url, **more):
        if method == "PUT":
            raise OSError(f"no route to {url}")
        return answer(method, url, **more)
    for broken in (unfinished, cut_off):
        monkeypatch.setattr(network, "request", broken)
        with pytest.raises(providers.Refused) as no:
            openclips_api.save_film(film, **said)
        assert "Signature" not in str(no.value) and "did not get through" in str(no.value)


def test_only_the_very_film_of_the_record_is_sent(shelf, tmp_path):
    film = tmp_path / "film.mp4"
    film.write_bytes(b"the next cut")
    with pytest.raises(providers.Refused, match="another build replaced it"):
        openclips_api.save_film(film, sha256=hashlib.sha256(b"cut").hexdigest(), title="t", description="d", workspace_id="976")
    assert not shelf.put and not shelf.made


def test_a_no_counts_also_for_a_film_that_waits(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    keep.save(desk.ws, RUN)
    tools.call(desk.top, "account", {"action": "update", "account": desk.account, "payload": {"save_to_library": False}})
    desk.work()
    assert not shelf.put and keep.films(desk.ws, RUN) == []
    keep.save(desk.ws, RUN, asked=True)
    desk.work()
    assert shelf.put == [b"first cut"], "a person who asks for it gets it"


def test_a_film_goes_by_itself_only_where_its_clips_were_paid(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.jobs = [{"model": "openclips-video", "state": "done", "handle": {}}]      # an older record names no workspace
    desk.build(b"first cut")
    assert keep.save(desk.ws, RUN) == [] and not desk.top.host.waiting


@pytest.mark.parametrize("breaks", ["replace", "record"])
def test_a_build_that_breaks_at_its_end_loses_no_film(shelf, tmp_path, monkeypatch, breaks):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    before = dict(desk.state)
    with monkeypatch.context() as broken:
        def full(*_, **__):
            raise OSError("no space left on device")
        broken.setattr(*((video_build.os, "replace", full) if breaks == "replace" else (files, "save_run", full)))
        if breaks == "record":
            broken.setattr(files, "digest", lambda *_: "same")
        with pytest.raises(OSError):
            stage = desk.ws.path("runs", RUN, "edit", "film.staged.mp4")
            stage.write_bytes(b"second cut")
            video_build._commit_result(desk.ws, RUN, files.digest(desk.plan), {
                "files": [], "warnings": [], "video_outputs": [{"id": "film", "sha256": "new"}], "built": ["film"], "engine": {}, "is_episode": False,
                "timeline": "", "staged": [(stage, files.out_folder(desk.ws, RUN) / "film.mp4")]})
    assert (files.out_folder(desk.ws, RUN) / "film.mp4").read_bytes() == b"first cut" and desk.state == before
    assert keep.history(desk.ws, RUN, "film") == []
    assert desk.build(b"second cut")["previous"] == [f"runs/{RUN}/out/history/film.v1.mp4"]


def test_saving_does_not_make_a_call_longer_than_a_client_waits(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(keep, "save", lambda ws, run_id, *, wait_s: asked.append(wait_s) or [])
    held = {"ok": True, "did": "d", "status": "ready"}
    for spent in (0.0, 24.0, 40.0):
        render._saved(None, RUN, held, time.monotonic() - spent)
    assert asked[0] == keep.WAIT_S and 2.0 < asked[1] <= 3.0 and asked[2] == 0.0


@pytest.mark.parametrize("breaks", [OSError("no space left"), Refused({"rule": "busy"})])
def test_a_save_that_breaks_leaves_the_answer_of_the_film_and_says_so(monkeypatch, breaks):
    def broken(*_, **__):
        raise breaks
    monkeypatch.setattr(keep, "save", broken)
    out = render._saved(None, RUN, {"ok": True, "did": "ready", "status": "ready", "warnings": ["w"]}, time.monotonic())
    assert out["ok"] and out["did"] == "ready" and out["warnings"][0] == "w" and "action: save" in out["warnings"][1]


def test_an_approval_by_threshold_says_where_the_film_goes(shelf, tmp_path):
    top = corekit.stage(tmp_path / "ws")
    account = tools.call(top, "account", {"action": "create", "name": "Kafa", "language": "en", "auto_approve_under": 5.0})["account"]
    estimate = {"digest": "d", "to_pay_usd": 1.0, "rows": [{"pays": True, "model": "openclips-video"}]}
    film = keep.told(top.for_account(account), {"kind": "video"}, estimate["rows"])
    _, (said,) = scope.auto_approve(top, account, estimate, None, film=film)
    assert "Auto-approved $1.00" in said and "Library" in said


def test_a_film_above_the_limit_is_not_sent(shelf, tmp_path, monkeypatch):
    monkeypatch.setattr(openclips_api, "MOST_FILM_BYTES", 3)
    (tmp_path / "film.mp4").write_bytes(b"long")
    with pytest.raises(providers.Refused, match="at most"):
        openclips_api.save_film(tmp_path / "film.mp4", sha256="0" * 64, title="t", description="d", workspace_id="976")
    assert not shelf.put


def test_saving_reads_board_from_plan_and_survives_deleted_board(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    assert "board" not in desk.state, "real run.json never stores board"
    desk.build(b"first cut")
    keep.save(desk.ws, RUN), desk.work()
    (row,) = keep.films(desk.ws, RUN)
    assert row["state"] == "saved"
    board_name = files.board(desk.ws, desk.board)["name"]
    assert shelf.made[0]["headline"] == f"Kafa: {board_name}, version 1"

    # If the board is later deleted or missing from the plan, saving still succeeds using run_id.
    desk.plan = {"kind": "video", "board": "b_deleted", "edit": {}}
    desk.build(b"second cut")
    keep.save(desk.ws, RUN), desk.work()
    rows = keep.films(desk.ws, RUN)
    assert rows[-1]["state"] == "saved"
    assert shelf.made[1]["headline"] == f"Kafa: {RUN}, version 2"


def test_unexpected_save_errors_include_exception_type(shelf, tmp_path, monkeypatch):
    desk = Desk(tmp_path / "ws", monkeypatch)
    desk.build(b"first cut")
    monkeypatch.setattr(keep, "_send", lambda *_, **__: (_ for _ in ()).throw(KeyError("board")))
    keep.save(desk.ws, RUN), desk.work()
    (row,) = keep.films(desk.ws, RUN)
    assert row["state"] == "failed" and row["why"] == "KeyError: 'board'"
