"""Files that are looked at together before anything after them is paid, a person's own files beside a main file, and a tool that
shows what it found before there is an idea (ADR-0017, sections 8 to 10). The tool here is made up."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from adapters import network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import corekit
from tests.test_agent_tools_steps import FILM, STILL, YES, Service, clip, go_on, picture  # noqa: F401
from tools import agent_tools as written

pytestmark = pytest.mark.live_prices
LOOK = {"most": 2, "word": "frame", "why": "because", "together": True}


class Work:
    """Draws one picture and one clip for each wish."""
    doubt: str | None = None

    @staticmethod
    def take(blob, options, takes):
        wishes = [one.strip() for one in (options["wishes"] or "").split("/") if one.strip()]
        photos = options.get("photos") or []
        assert all(isinstance(one, bytes) for one in photos)
        out = {"blob": blob, "ending": "txt", "kind": "note", "gives": ("mp4",), "facts": {"wishes": wishes}, "plan": {"found": len(blob)}, "looks": {"sheet.jpg": b"sheet"},
               "files": {f"photo{n}.png": one for n, one in enumerate(photos, 1)}}
        return out if wishes else {**out, "idea": {"why": "Open sheet.jpg and write the wishes.", "with": {"wishes": "<one> / <two>"}}}

    @staticmethod
    def request(step, taken, options):
        kind, n = step.split("-")
        wishes = taken["facts"]["wishes"]
        if int(n) > len(wishes):
            return None
        if kind == "still":
            again = f", not like before: {taken['again']}" if taken.get("again") else ""
            return {"prompt": wishes[int(n) - 1] + again, "shape": "9:16", "pictures": [{"input": name} for name in taken["files"]]}
        return {"prompt": wishes[int(n) - 1], "shape": "9:16", "seconds": 4, "resolution": "720p", "frame": {"from": f"still-{n}"}}

    @classmethod
    def compare(cls, step, taken, blob, options):
        return {"ask": f"Is {step} right?", "beside": list(taken["files"]), "doubt": cls.doubt if step == "still-2" else None}

    @staticmethod
    def finish(source, answer, options, ending):
        return {"files": [{"suffix": name, "ending": ending, "blob": blob} for name, blob in sorted(answer.items()) if name.startswith("clip")], "measured": {}, "said": ["Made."], "warnings": [], "also": []}


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, clip):  # noqa: F811
    text = {"type": "string", "required": False, "what": "x"}
    tool = {"slug": "made-up", "title": {"en": "Made up"}, "does": {"en": "x"}, "work": "several", "paid_options": ["wishes"], "limits": {},
            "input": [{"name": "input", "type": "file", "required": True, "what": "x"}],
            "options": [{"name": "wishes", **text}, {"name": "photos", **text, "type": "files"}, {"name": "frame", **text, "allowed": ["good", "again"]}, {"name": "because", **text},
                        {"name": "output", **text, "type": "folder"}],
            "models": {"first": FILM, "fallback": None},
            "steps": [*({"id": f"still-{n}", "does": "image", "model": STILL, "needs": [], "what": f"picture {n}", "look": LOOK} for n in (1, 2, 3)),
                      *({"id": f"clip-{n}", "does": "video", "model": FILM, "needs": [f"still-{n}"], "what": f"clip {n}"} for n in (1, 2, 3))]}
    monkeypatch.setattr(data, "agent_tool", lambda slug: tool)
    monkeypatch.setitem(agent_tools.WORK, "several", Work)
    monkeypatch.setattr(Work, "doubt", None)
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = Service(clip)
    monkeypatch.setattr(network, "request", service)
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home = tmp_path / "home"
    home.mkdir()
    (home / "ad.txt").write_bytes(b"an ad")
    (home / "one.png").write_bytes(picture(40))
    (home / "two.png").write_bytes(picture(90))

    def call(wait=20.0, wishes="a cup / a jug", **args):
        return agent_tools.call(ws, "made-up", {"input": str(home / "ad.txt"), **({"wishes": wishes} if wishes else {}), **args}, wait_s=wait)

    def yes(**args):
        asked = call(**args)
        return call(**args, approve=asked["estimate"]["digest"], said=YES)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "tool": tool, "call": staticmethod(call), "yes": staticmethod(yes)})
    openclips_api.clear_cache()


def test_without_an_idea_it_shows_what_it_found_and_names_no_price(desk):
    out = desk.call(wishes=None)
    assert out["ok"] and out["state"] == "look" and agent_tools.code(out) == 3 and "estimate" not in out and "Nothing was paid" in out["did"]
    assert out["next"]["who"] == "agent" and out["next"]["command"].endswith("--wishes '<one> / <two>'") and out["plan"] == {"found": 5}
    assert [Path(one).read_bytes() for one in out["files"]] == [b"sheet"] and not desk.service.paid and not desk.service.uploads


def test_all_pictures_are_made_and_shown_in_one_go_before_a_clip_is_paid(desk):
    asked = desk.call()
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [11, 11, 11, 11, 125, 125] and "I look at all of them" in asked["next"]["ask"] and "for 4 steps" in asked["next"]["ask"]
    out = desk.yes()
    assert out["state"] == "look" and desk.service.paid == ["image", "image"] and "Is still-1 right? Is still-2 right?" in out["next"]["why"] and "<number>:" in out["next"]["again"]
    assert desk.call()["state"] == "look" and len(desk.service.paid) == 2
    done = desk.call(frame="good")
    assert done["state"] == "done" and desk.service.paid == ["image", "image", "video", "video"] and [Path(one).name for one in done["files"]] == ["ad-clip-1.mp4", "ad-clip-2.mp4"], done


def test_the_wrong_one_is_named_by_its_number_and_the_others_count_as_right(desk):
    desk.yes()
    out = desk.call(frame="again", because="2: the jug has two handles")
    assert out["state"] == "look" and desk.service.paid == ["image"] * 3 and desk.service.bodies[2]["prompt"] == "a jug, not like before: the jug has two handles"
    assert "still-1" not in out["next"]["why"] and "covers no other try at picture 2" in out["next"]["why"] and "<number>" not in out["next"]["again"]
    again = desk.call(frame="again", because="2: the jug has two handles")   # the same line, such as after a time limit
    assert again["state"] == "look" and len(desk.service.paid) == 3
    assert desk.call(frame="good")["state"] == "done" and desk.service.paid == ["image"] * 3 + ["video"] * 2


@pytest.mark.parametrize("because, wrong", [("1: too dark / 2: no spout", {1: "too dark", 2: "no spout"}), ("1: too dark, 2: no spout", {1: "too dark", 2: "no spout"}), ("1: it says 9:30 on it", {1: "it says 9:30 on it"})])
def test_several_can_be_wrong_at_once(desk, because, wrong):
    desk.yes()
    assert desk.call(frame="again", because=because)["state"] == "look"
    assert [body["prompt"].split("before: ")[1] for body in desk.service.bodies[2:]] == list(wrong.values())


@pytest.mark.parametrize("because", ["the handle is missing", "3: not there", "7: what"])
def test_a_word_that_names_none_of_them_makes_nothing(desk, because):
    desk.yes()
    out = desk.call(frame="again", because=because)
    assert out["state"] == "stopped" and "not clear which" in out["errors"][0]["rule"] and len(desk.service.paid) == 2


def test_a_word_never_passes_a_picture_that_nobody_has_seen(desk):
    asked = desk.call()
    desk.call(wait=-1.0, approve=asked["estimate"]["digest"], said=YES)
    corekit.work(desk.ws)   # the first picture is made, and no answer has shown it
    assert desk.call(frame="good")["state"] == "look" and desk.service.paid == ["image", "image"]
    desk.call(frame="again", because="1: too dark", wait=-1.0)
    corekit.work(desk.ws)
    out = desk.call(frame="good")
    assert out["state"] == "look" and desk.service.paid == ["image"] * 3, "the new picture has not been shown before this answer"
    assert desk.call(frame="good")["state"] == "done"


def test_a_doubt_about_one_of_them_is_not_passed_by_naming_another(desk, monkeypatch):
    monkeypatch.setattr(Work, "doubt", "There are letters on it.")
    out = desk.yes()
    assert out["warnings"] == ["There are letters on it."]
    assert desk.call(frame="good")["state"] == "stopped" and len(desk.service.paid) == 2
    out = desk.call(frame="again", because="1: too dark")
    assert out["state"] == "look" and desk.service.paid == ["image"] * 3 and out["warnings"] == ["There are letters on it."]
    assert desk.call(frame="good", because="those are ribs")["state"] == "done"


def test_no_picture_is_made_again_once_a_clip_is_paid(desk):
    desk.yes()
    desk.call(frame="good", wait=-1.0)
    late = desk.call(frame="again", because="1: too late")
    assert late["state"] == "look" and "picture 1 cannot be made again once the next step is paid" in late["warnings"][0] and "Is still-2 right?" in late["next"]["why"], late
    paid = len(desk.service.paid)
    assert desk.call()["state"] == "look" and len(desk.service.paid) == paid   # the other clip waits for a word too
    assert desk.call(frame="good")["state"] == "done"


def test_a_persons_files_beside_the_main_file_count_by_their_bytes(desk):
    first = desk.yes(photos=f"{desk.home / 'one.png'},{desk.home / 'two.png'}")
    assert first["state"] == "look" and desk.service.uploads[:2] == [picture(40), picture(90)] and [Path(one).name for one in first["files"]][:2] == ["photo1.png", "photo2.png"]
    (desk.home / "renamed.png").write_bytes(picture(40))
    same = desk.call(photos=f"{desk.home / 'renamed.png'},{desk.home / 'two.png'}")
    assert same["state"] == "look" and len(desk.service.paid) == 2, "the same photos under another name are the same use"
    assert desk.call(photos=str(desk.home / "two.png"))["state"] == "estimate"
    gone = desk.call(photos=str(desk.home / "none.png"))
    assert gone["state"] == "stopped" and gone["errors"][0]["field"] == "photos" and "none.png" in json.dumps(gone["errors"])


def test_the_skill_says_it_once_for_all_of_them():
    tool = {"id": "still-1", "does": "image", "model": STILL, "needs": [], "what": "picture 1", "look": LOOK}
    assert written.wrong([tool], written.FIELDS["steps?"], "steps") == []


# --- what it costs ---------------------------------------------------------------------------------------------

def test_a_picture_that_needs_an_earlier_one_has_the_price_of_all_that_goes_in(desk, monkeypatch):
    desk.tool["steps"][1]["needs"] = ["still-1"]
    ask, seen = Work.request, []
    monkeypatch.setattr(Work, "request", staticmethod(lambda step, taken, options: ask(step, taken, options) | {"pictures": [{"from": "still-1"}]} if step == "still-2" else ask(step, taken, options)))
    quote = jobs.quote
    monkeypatch.setattr(jobs, "quote", lambda ws, scope, asks, live: seen.extend(asks) or quote(ws, scope, asks, live))
    desk.call()
    assert {one["take"]: one["job"].get("pending_pictures") for one in seen if one["take"].startswith("still")} == {"still-1-t1": None, "still-1-t2": None, "still-2-t1": 1, "still-2-t2": 1}


def test_the_answers_say_the_lower_sum_and_what_earlier_yeses_paid(desk):
    asked = desk.call()
    assert "When every first try is right, the whole costs ⚡272." in asked["next"]["ask"]
    desk.service.fails = {"video"}
    desk.yes()
    assert desk.call(frame="good")["state"] == "stopped"
    desk.service.fails = set()
    again = desk.call()
    assert "$0.28 of an earlier yes is paid for it already, and the new price comes on top" in again["next"]["ask"], again["next"]["ask"][:400]
    done = desk.call(approve=again["estimate"]["digest"], said=YES)
    assert done["state"] == "done" and "it cost $3.40 in all" in done["did"], done["did"]


@pytest.fixture
def held_up(desk, monkeypatch):
    """Both pictures were let pass, and the service was too busy for the first clip."""
    desk.left, serve = 0, desk.service
    monkeypatch.setattr(agent_tools, "SURE_S", 0.0)

    def request(method, url, **more):
        if method == "GET" and "/generated_creatives/?page=" in url:
            return Service._say({"items": []})
        if desk.left and "/generate/" in url and not url.endswith("/preview_cost/") and b"seedance" in more["data"]:
            desk.left -= 1
            return Service._say({"code": "ai_service_busy"}, 429)
        return serve(method, url, **more)
    monkeypatch.setattr(network, "request", request)
    desk.yes()
    desk.left = 1
    out = go_on(desk.call(frame="good", wait=2.0), lambda: desk.call(wait=0.5), lambda: not desk.left)
    assert out["state"] == "running" and len(desk.service.paid) == 2
    return desk


def test_again_with_its_number_is_heard_when_several_were_let_pass(held_up):
    out = held_up.call(frame="again", because="2: two handles")
    assert out["state"] == "look" and held_up.service.paid == ["image"] * 3 and "video" not in held_up.service.paid, out
    assert held_up.call(frame="good")["state"] == "done"


def test_again_that_names_no_file_pays_nothing(held_up):
    out = held_up.call(frame="again", because="two handles")
    for out in (out, held_up.call(), held_up.call()):   # nor does a plain call after it: it asks which one
        assert out["state"] == "look" and "“two handles”, and it is not clear which file that is about" in out["warnings"][0] and len(held_up.service.paid) == 2, out
        assert "Is still-1 right?" in out["next"]["why"] and "Is still-2 right?" in out["next"]["why"] and out["next"]["again"] and out["next"]["command"]
    assert held_up.call(frame="again", because="2: two handles")["state"] == "look" and len(held_up.service.paid) == 3
    assert held_up.call(frame="good")["state"] == "done"


def test_a_fault_that_is_named_while_another_file_is_made_again_is_not_forgotten(held_up):
    held_up.call(frame="again", because="2: two handles", wait=-1.0)
    early = held_up.call(frame="again", because="1: too dark", wait=-1.0)
    assert early["state"] == "stopped" and "is being made again" in early["errors"][0]["rule"]
    both = held_up.call()
    assert both["state"] == "look" and "Is still-1 right?" in both["next"]["why"] and "Is still-2 right?" in both["next"]["why"] and len(held_up.service.paid) == 3, both


def test_the_number_of_another_file_is_never_taken_for_the_one_that_is_shown(desk):
    desk.yes()
    assert desk.call(frame="again", because="2: two handles")["state"] == "look"   # only the second one is shown now
    out = desk.call(frame="again", because="1: too dark")
    assert out["state"] == "stopped" and "the number is the one of another" in out["errors"][0]["rule"] and len(desk.service.paid) == 3
    assert desk.call(frame="again", because="it is dark at 0:03")["state"] == "estimate"   # a time is no number, and the two tries are used up
