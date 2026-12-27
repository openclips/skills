"""What the shared runner does for a tool that sends only a part of its file and gives two files back (ADR-0017). The tool
here is made up, and the service is a fake that writes transcripts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from adapters import given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs, local_work
from tests import corekit

pytestmark = pytest.mark.live_prices
YES = "yes, go on"
CLIP = b"\x00\x00\x00\x18ftypmp42" + b"\x07" * 64


class Transcripts:
    """The hosted service for transcripts. It keeps every upload, every paid body and every key."""

    def __init__(self, words=()):
        self.words, self.language, self.price, self.fails = list(words), "en", 1, False
        self.asked, self.paid, self.keys, self.uploads, self.library = [], [], [], [], []

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/in", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if url.endswith("/generated_creatives/"):
            self.library.append(body)
            return self._say({"id": 501})
        if url.endswith("/transcripts/preview_cost/"):
            self.asked.append(body)
            return self._say({"tokenCost": self.price, "currentBalance": 900, "sufficient": True, "upTo": False})
        if url.endswith("/transcripts/"):
            self.paid.append(body)
            self.keys.append(headers["Idempotency-Key"])
            return self._say({"jobId": f"t{len(self.paid)}", "job": f"transcript:t{len(self.paid)}"}, 202)
        if "/transcripts/t" in url:
            return self._say({"jobId": "t1", "status": "failed", "error": "the sound was empty"} if self.fails else {
                "jobId": "t1", "status": "done", "words": self.words, "text": " ".join(w["word"] for w in self.words), "language": self.language})
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()


def at_work(monkeypatch, tmp_path, only_keys, service):
    """A Workspace whose paid work goes to this service, with its worker run while a call waits."""
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    monkeypatch.setattr(network, "request", service)
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    return ws


class Notes:
    """A made-up tool: it sends the sound of a clip, and gives the clip back with a text file."""
    MADE = "note"
    bad = False

    @staticmethod
    def take(blob, options, takes):
        return {"blob": blob, "ending": "mp4", "kind": "clip", "gives": ("mp4",), "beside": ("txt",),
                "sends": {"blob": b"RIFFonly the sound", "ending": "wav", "as": "audio", "said": "only its sound", "job": {"seconds": 12.5, "language": "de"}}}

    @classmethod
    def finish(cls, source, answer, options, ending):
        if cls.bad:
            raise given.Unusable("nobody spoke", "Give another one.")
        words = json.loads(answer)["words"]
        return {"blob": source + options["mark"].encode(), "ending": ending, "suffix": "noted", "beside": {"txt": str(len(words)).encode()},
                "measured": {}, "said": ["Noted."], "warnings": [], "also": []}


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    tool = {"slug": "made-up", "title": {"en": "Made up"}, "does": {"en": "x"}, "work": "speech", "paid_options": [], "limits": {},
            "input": [{"name": "input", "type": "file", "required": True, "what": "x"}],
            "options": [{"name": "mark", "type": "string", "required": False, "default": "a", "what": "x"},
                        {"name": "output", "type": "path", "required": False, "what": "x"}],
            "models": {"first": data.default_model("speech.read"), "fallback": None}}
    monkeypatch.setattr(data, "agent_tool", lambda slug: tool)
    monkeypatch.setitem(agent_tools.WORK, "speech", Notes)
    monkeypatch.setattr(Notes, "bad", False)
    service = Transcripts([{"word": "hallo", "start": 0.1, "end": 0.4}])
    ws = at_work(monkeypatch, tmp_path, only_keys, service)
    service.price = 2   # 12.5 seconds, a price for each ten that started
    path = tmp_path / "clip.mp4"
    path.write_bytes(CLIP)

    def call(**args):
        return agent_tools.call(ws, "made-up", {"input": str(path), **args}, wait_s=20.0)

    def buy(**args):
        return call(approve=call(**args)["estimate"]["digest"], said=YES, **args)
    yield type("Desk", (), {"service": service, "ws": ws, "home": tmp_path, "call": staticmethod(call), "buy": staticmethod(buy)})
    openclips_api.clear_cache()


def test_only_the_part_leaves_and_the_question_says_so(desk):
    asked = desk.call()
    assert asked["state"] == "estimate" and "leaves this computer: only its sound." in asked["next"]["ask"]
    assert desk.service.asked == desk.service.uploads == desk.service.paid == []
    assert [Path(leaves["file"]).name for leaves in asked["estimate"]["leaves"]] == ["sent.wav"]
    desk.buy()
    assert desk.service.uploads == [b"RIFFonly the sound"] and desk.service.library == [{"audioKey": "k/1"}]
    assert desk.service.paid == [{"creativeId": 501, "language": "de"}]


def test_two_files_come_back_with_one_name_and_again_for_nothing(desk):
    first = desk.buy()
    assert [Path(f).name for f in first["files"]] == ["clip-noted.mp4", "clip-noted.txt"] and Path(first["files"][1]).read_bytes() == b"1"
    assert desk.call()["files"] == first["files"]
    other = desk.call(mark="b")
    assert [Path(f).name for f in other["files"]] == ["clip-noted-2.mp4", "clip-noted-2.txt"]
    assert len(desk.service.paid) == 1 and agent_tools.code(other) == 0


def test_neither_file_replaces_one_of_the_person(desk):
    (desk.home / "clip-noted.txt").write_text("mine")
    out = desk.buy()
    assert [Path(f).name for f in out["files"]] == ["clip-noted-2.mp4", "clip-noted-2.txt"] and (desk.home / "clip-noted.txt").read_text() == "mine"
    (desk.home / "named.txt").write_text("mine too")
    no = desk.call(output=str(desk.home / "named.mp4"))
    assert agent_tools.code(no) == 1 and "never replaced" in no["errors"][0]["rule"] and not (desk.home / "named.mp4").exists()


def test_a_paid_answer_that_cannot_be_used_is_called_what_it_is(desk, monkeypatch):
    monkeypatch.setattr(Notes, "bad", True)
    out = desk.buy()
    assert agent_tools.code(out) == 1 and "the note was made but cannot be used" in out["did"] and out["errors"][0]["rule"] == "nobody spoke"


def test_a_question_that_only_the_person_can_answer_goes_to_the_person(desk, monkeypatch):
    def take(blob, options, takes):
        raise given.Unusable("it needs a yes", "Ask them.", field="mark", ask="Is this yours?")
    monkeypatch.setattr(Notes, "take", staticmethod(take))
    out = desk.call()
    assert agent_tools.code(out) == 1 and out["errors"][0]["field"] == "mark" and out["errors"][0]["got"] is None
    assert (out["next"]["who"], out["next"]["ask"]) == ("person", "Is this yours?")
    monkeypatch.setattr(Notes, "take", staticmethod(lambda *_: (_ for _ in ()).throw(given.Unusable("it is broken", "Give another one."))))
    out = desk.call()
    assert (out["next"]["who"], out["errors"][0]["field"], out["errors"][0]["got"]) == ("none", "input", "clip.mp4")


def test_a_second_take_of_a_transcript_has_its_own_key(desk):
    desk.service.fails = True
    assert "no file was made" in desk.buy()["did"]
    desk.service.fails = False
    assert desk.buy()["state"] == "done" and len(set(desk.service.keys)) == 2


def test_a_file_that_is_too_heavy_is_never_read(desk, monkeypatch):
    monkeypatch.setattr(given, "HEAVIEST", 50)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("it was read"))
    out = desk.call()
    assert agent_tools.code(out) == 1 and "at most" in out["errors"][0]["rule"]


def test_a_skill_calls_an_option_of_free_words_text_and_not_a_path():
    from tools import agent_tools as made
    tool = next(iter(made.read(corekit.ROOT, drafts=True)))
    option = {"name": "names", "type": "string", "required": False, "what": "Names."}
    text = made.skill({**tool, "options": [option, {**option, "name": "output", "type": "path"}]})
    assert "| `--names` | text | Names. |" in text and "| `--output` | a path | Names. |" in text


def test_a_tool_without_a_hosted_route_says_so_and_names_no_empty_one(tmp_path):
    from tools import agent_tools as made
    tool = next(one for one in made.read(corekit.ROOT, drafts=True) if not one["price"].get("free") and one["hosted"]["steps"])
    nowhere = {**tool, "hosted": {"status": "none", "server": agent_tools.HOSTED, "marked": False, "steps": [], "differs": "The last step runs on the computer."}}
    text = made.skill(nowhere)
    assert "there is no hosted call for this tool" in text and text.count("The last step runs on the computer.") == 1
    assert "## The hosted calls" not in text and agent_tools.HOSTED not in text and "## The hosted calls" in made.skill(tool)
    assert made.shown(nowhere)["hosted"]["steps"] == [] == made.shown(nowhere)["hosted"]["before_yes"]

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "models.yaml").write_text((corekit.ROOT / "config" / "models.yaml").read_text())
    (tmp_path / "adapters").mkdir()
    (tmp_path / "adapters" / f"{tool['work']}.py").write_text("")
    path = tmp_path / (made.SOURCE if tool["status"] == "tested" else made.DRAFTS) / f"{tool['slug']}.yaml"
    path.parent.mkdir(parents=True)

    def found(**hosted) -> str:
        path.write_text(yaml.safe_dump({**nowhere, "hosted": {**nowhere["hosted"], **hosted}}, allow_unicode=True))
        return " ".join(made.faults(tmp_path))
    assert found() == ""
    assert "without a hosted route has no hosted steps" in found(steps=tool["hosted"]["steps"])
    assert "without a hosted route" in found(marked=True) and "holds something" in found(status="today")


# --- work that takes long is done beside the call -------------------------------------------------------------------

@pytest.fixture
def slow(desk, monkeypatch):
    """The same tool, with work that is done by a worker. `did` lists what was worked on, and `asleep` keeps the worker away."""
    did, real = [], (Notes.take, Notes.finish)
    monkeypatch.setattr(Notes, "SLOW", True, raising=False)
    monkeypatch.setattr(Notes, "take", staticmethod(lambda blob, options, takes: did.append("take") or real[0](blob, options, takes)))
    monkeypatch.setattr(Notes, "finish", staticmethod(lambda *args: did.append("finish") or real[1](*args)))
    awake = agent_tools.time.sleep
    desk.did, desk.now, desk.sleep = did, lambda **args: agent_tools.call(desk.ws, "made-up", {"input": str(desk.home / "clip.mp4"), **args}, wait_s=0.0), \
        lambda on: monkeypatch.setattr(agent_tools.time, "sleep", (lambda _s: None) if on else awake)
    return desk


def test_a_call_that_may_not_wait_says_so_and_the_next_one_goes_on_with_the_same_work(slow):
    out = slow.now()
    assert (out["state"], agent_tools.code(out), out["next"]["who"]) == ("running", agent_tools.WAITS, "none") and "estimate" not in out
    assert "Nothing was paid" in out["did"] and slow.service.uploads == [] and slow.did == []
    corekit.work(slow.ws)
    asked = slow.now()   # it is ready, so there is nothing to wait for
    assert asked["state"] == "estimate" and slow.did == ["take"]
    yes = {"approve": asked["estimate"]["digest"], "said": YES}
    slow.now(**yes)
    corekit.work(slow.ws)
    out = slow.now()
    assert (out["state"], agent_tools.code(out)) == ("running", agent_tools.WAITS) and "still finishing it" in out["did"] and len(slow.service.paid) == 1
    corekit.work(slow.ws)
    done = slow.now()
    assert done["state"] == "done" and Path(done["files"][0]).is_file() and slow.did == ["take", "finish"] and len(slow.service.paid) == 1
    assert slow.now()["files"] == done["files"] and slow.did == ["take", "finish"]   # done once, whoever asks again


def test_the_same_yes_goes_on_when_the_file_is_not_ready_yet(slow):
    out = slow.now(approve="0" * 16, said=YES)
    assert out["state"] == "running" and "--approve 0000000000000000" in out["next"]["command"] and YES in out["next"]["command"]


def test_another_look_is_other_work_and_another_name_is_not(slow):
    slow.buy()
    slow.call(output=str(slow.home / "named.mp4"))
    assert slow.did == ["take", "finish"]
    slow.call(mark="b")
    assert slow.did == ["take", "finish", "take", "finish"] and len(slow.service.paid) == 1


def test_what_stops_the_work_beside_the_call_is_said_in_the_same_words(slow, monkeypatch):
    def take(blob, options, takes):
        raise given.Unusable("it needs a yes", "Ask them.", field="mark", ask="Is this yours?")
    monkeypatch.setattr(Notes, "take", staticmethod(take))
    out = slow.call()
    assert (out["errors"][0]["field"], out["errors"][0]["rule"], out["next"]["ask"]) == ("mark", "it needs a yes", "Is this yours?")


def test_work_that_broke_is_said_and_tried_again_by_the_next_call(slow, monkeypatch):
    real, times = Notes.finish, []
    monkeypatch.setattr(Notes, "finish", staticmethod(lambda *args: times.append(1) or (_ for _ in ()).throw(OSError("No space left")) if not times else real(*args)))
    out = slow.buy()
    assert agent_tools.code(out) == 1 and "No space left" in out["errors"][0]["got"] and "could not be finished here" in out["did"]
    assert slow.call()["state"] == "done" and len(slow.service.paid) == 1


def test_a_refusal_after_the_yes_can_be_a_passing_fault_so_the_next_call_looks_again(slow, monkeypatch):
    asked = slow.call()
    monkeypatch.setattr(Notes, "bad", True)
    assert "cannot be used" in slow.call(approve=asked["estimate"]["digest"], said=YES)["did"]
    monkeypatch.setattr(Notes, "bad", False)
    assert slow.call()["state"] == "done" and len(slow.service.paid) == 1


def test_repaired_code_does_the_work_anew(slow, monkeypatch):
    slow.buy()
    monkeypatch.setattr(local_work, "_code", lambda module: "repaired")
    assert slow.call()["state"] == "done" and slow.did == ["take", "finish"] * 2 and len(slow.service.paid) == 1


def test_the_mark_of_the_code_holds_the_module_and_what_it_uses(tmp_path):
    from types import SimpleNamespace
    own, used, other = (tmp_path / f"{name}.py" for name in ("own", "used", "other"))
    for path in (own, used, other):
        path.write_text("1")
    module = SimpleNamespace(__file__=str(own), used=SimpleNamespace(__name__="adapters.used", __file__=str(used)), other=SimpleNamespace(__name__="json", __file__=str(other)))
    marks = [local_work._code(module)]
    for path in (own, used, other):
        path.write_text("2")
        marks.append(local_work._code(module))
    assert len(set(marks[:3])) == 3 and marks[3] == marks[2]


def test_a_use_that_was_paid_for_never_says_that_nothing_was(slow, monkeypatch):
    slow.buy()
    monkeypatch.setattr(local_work, "_code", lambda module: "of the next version")
    out = slow.now()
    assert out["state"] == "running" and "It was paid for on" in out["did"] and "Nothing was paid" not in out["did"]


def test_the_passing_files_of_a_worker_that_was_killed_are_cleared(slow, monkeypatch):
    import tempfile
    slow.now()
    (name,) = slow.ws.host.waiting
    use, mark = local_work.of(name)
    here, seen, take = slow.ws.path("agent-tools", use, "here"), [], Notes.take
    for left in (f"tmp-{mark}", "tmp-0123456789abcdef"):
        (here / left).mkdir()
        (here / left / "half.mp4").write_bytes(b"x")
    monkeypatch.setattr(Notes, "take", staticmethod(lambda *args: seen.append(tempfile.gettempdir()) or take(*args)))
    before = tempfile.gettempdir()
    corekit.work(slow.ws)
    assert seen == [str(here / f"tmp-{mark}")] and not list(here.glob("tmp-*")) and tempfile.gettempdir() == before


def test_what_an_older_version_made_ready_does_not_leave_with_a_new_request(slow, monkeypatch):
    slow.call()
    take = Notes.take
    monkeypatch.setattr(Notes, "take", staticmethod(lambda *args: {**(got := take(*args)), "sends": {**got["sends"], "blob": b"RIFFbetter sound"}}))
    monkeypatch.setattr(local_work, "_code", lambda module: "repaired")
    slow.buy()
    assert slow.service.uploads == [b"RIFFbetter sound"]


def test_a_worker_that_is_gone_is_replaced_and_not_for_ever(slow, monkeypatch):
    slow.sleep(True)
    monkeypatch.setattr(local_work.workspace, "age", lambda at: 60.0)   # each look comes a minute after the start, and nobody works
    out = slow.call()
    assert agent_tools.code(out) == 1 and "stopped the work 3 times" in out["errors"][0]["got"]
    assert len(slow.ws.host.waiting) == 3
    slow.sleep(False)
    assert slow.call()["state"] == "estimate" and slow.did == ["take"]   # three workers came late, and one of them did it


def test_a_worker_that_is_at_work_is_left_alone(slow, monkeypatch):
    slow.sleep(True)
    monkeypatch.setattr(local_work.workspace, "age", lambda at: 60.0)
    monkeypatch.setattr(local_work, "_idle", lambda *_: False)
    assert slow.now()["state"] == "running" and slow.now()["state"] == "running" and len(slow.ws.host.waiting) == 1


def test_the_worker_of_a_laptop_takes_the_name_that_the_call_gives(slow):
    from core import work
    slow.now()
    (name,) = slow.ws.host.waiting
    assert local_work.of(name) and local_work.of("draw-r_1a2b3c4d") is None
    work.take(slow.ws, name)
    assert slow.did == ["take"] and slow.now()["state"] == "estimate"


def test_a_doubt_comes_before_the_price_and_an_earlier_version_is_named(desk, monkeypatch):
    take, finish = Notes.take, Notes.finish.__func__
    monkeypatch.setattr(Notes, "take", staticmethod(lambda *args: {**take(*args), "doubt": "Is this the right one?"}))
    monkeypatch.setattr(Notes, "finish", classmethod(lambda cls, *args: {**finish(cls, *args), "older": True, "also": [{"what": "b", "options": {"mark": "@txt"}}]}))
    ask = desk.call()
    assert ask["next"]["ask"].startswith("Is this the right one? Made up") and ask["next"]["ask"].endswith("used all the same?")
    assert ask["warnings"][0] == "Is this the right one?" and ask["next"]["ask"].count("right one") == 1
    first, second = desk.buy(), desk.call(mark="b")
    assert not any("earlier one" in w for w in first["warnings"])
    assert f"This version is {second['files'][0]}." in second["warnings"][0] and first["files"][0] in second["warnings"][0]
    assert second["also"][0]["command"].endswith(f"--mark {second['files'][1]}")   # a command can name the file that was just made
