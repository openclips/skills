"""Random orders of calls on the two made-up tools, with a service that says it is busy and at times begins the work all the same.
Whatever comes after what: a film from one picture is never charged twice, nothing after a picture is paid between an `again` and the next
`good`, no yes is passed over, no call breaks, and what the answers print leads to the finished file."""
from __future__ import annotations

import collections
import hashlib
import json
import random

import pytest

from adapters import network
from core import agent_tools, jobs, workspace
from tests.test_agent_tools_steps import YES, Service, clip, desk, looked, picture  # noqa: F401
from tests.test_agent_tools_together import desk as several  # noqa: F401

pytestmark = pytest.mark.live_prices
WALKS, STEPS = 28, 22


class Odd:
    """The service with its moods: busy, busy and at work all the same, that work hidden for a while, unreadable, and a film that fails."""
    slow = False

    def __init__(self, serve, dice, often: bool):
        self.busy, self.takes = (0.1, 0.65) if often else (0.2, 0.45)   # below the first it turns the work away, below the second it takes it all the same
        self.serve, self.dice, self.library, self.films, self.calm = serve, dice, [], [], False
        self.all: list[tuple] = []
        self.late, self.failed = {}, set()   # how many more looks a creative stays hidden for, and the ones that were paid back

    def __call__(self, method, url, **more):
        if method == "GET" and "/generated_creatives/?page=" in url:
            if not self.calm and self.dice.random() < 0.15:
                return Service._say({"detail": "later"}, 503)
            there = [{**one, **({"actionStatus": "failed"} if one["id"] in self.failed else {})} for one in self.library if self.late.get(one["id"], 0) <= 0 or self.calm]
            self.late = {id_: left - 1 for id_, left in self.late.items()}
            return Service._say({"items": there})
        if method == "GET" and "/generated_creatives/" in url and int(url.rstrip("/").rsplit("/", 1)[1]) in self.failed:
            return Service._say({"actionStatus": "failed", "error": "the model refused", "aiGenerationTokenCost": 0})
        if url == "https://cdn.example.com/image":   # each picture is another one
            return 200, {}, picture(40 + len(self.serve.paid))
        if "/generate/" in url and not url.endswith("/preview_cost/"):
            body, mood = json.loads(more["data"]), 1.0 if self.calm else self.dice.random()
            if mood < self.busy:
                return Service._say({"code": "ai_service_busy"}, 429)
            got = self.serve(method, url, **more)
            made, sent = json.loads(got[2])["id"], [self.serve.uploads[int(one.rsplit("in", 1)[1])] for one in body.get("images") or []]
            taken = self.busy <= mood < self.takes
            if "seedance" in body["model"] and not self.calm and self.dice.random() < 0.12:
                self.failed.add(made)
            elif "seedance" in body["model"]:
                self.films.append((body["prompt"], hashlib.sha256(b"".join(sent)).hexdigest()))
            if made not in self.failed:
                self.all.append((body["prompt"], hashlib.sha256(b"".join(sent)).hexdigest()))
            if taken and made not in self.failed and self.dice.random() < 0.3:
                self.late[made], self.slow = self.dice.randint(1, 6), True
            self.library.insert(0, {"id": made, "createdAt": workspace.now(), "actionStatus": "processing",
                                    "requestJson": {"modelId": body["model"], **{key: value for key, value in body.items() if key != "model"}}})
            return Service._say({"code": "ai_service_busy"}, 429) if taken else got
        return self.serve(method, url, **more)


def walk(at, monkeypatch, seed: int, call) -> None:
    dice = random.Random(seed)
    monkeypatch.setattr(agent_tools, "SURE_S", 0.0)
    odd = Odd(at.service, dice, often=bool(seed % 2))
    monkeypatch.setattr(network, "request", odd)
    asked, told, heard, shown, wrong, finished = None, [], [], False, False, False

    def records() -> list[dict]:
        return [job for use in at.ws.root.glob("agent-tools/u_*") for job in jobs.records(at.ws, f"agent-tools/{use.name}")]

    def films() -> int:   # as they are ordered: one that was ordered before a word may leave after it
        return sum(job["take"].startswith("clip") for job in records())

    def do(word: str) -> dict:
        nonlocal asked, shown, wrong, finished
        args, before = {}, films()
        if word == "yes" and asked:
            args = {"approve": asked, "said": YES}
        elif word == "no" and asked:
            args = {"approve": asked, "said": "no"}
        elif word == "good":
            args = {"frame": "good", **({"because": dice.choice(["it is right", "too dark"])} if dice.random() < 0.3 else {})}
        elif word.startswith("again"):
            args = {"frame": "again", "because": {"again": dice.choice(["too dark", "two handles"]), "again 1": "1: too dark", "again 2": "2: two handles"}[word]}
        out = call(wait=30.0 if odd.calm else dice.choice([-1.0, 0.3]), **args)   # at the end a call may take the time that it needs, however slow this computer is
        told.append(f"{word}{' ' + args.get('because', '') if args.get('because') else ''} -> {out['state']}, {len(at.service.paid)} paid, {films()} films" + (f": {out['warnings'][0][:60]}" if out["warnings"] and out["state"] == "look" else "") + (f": {out['errors'][0]['rule'][:60]}" if out["errors"] else "") )
        assert "broke" not in out["did"] and all(one["class"] != "internal" for one in out["errors"]), (seed, "\n".join(told), out)
        if word.startswith("again") and shown:
            wrong = True
        elif word == "good":
            wrong = False
        assert not wrong or films() == before, (seed, "a film was paid after an `again`", "\n".join(told))
        assert not finished or out["state"] in ("done", "stopped"), (seed, "a finished film was taken back", "\n".join(told))
        finished = finished or out["state"] == "done"
        if any("charged twice" in one for one in out["warnings"]):
            assert [one for one, count in collections.Counter(odd.all).items() if count > 1], (seed, "nothing was charged twice", "\n".join(told))
        twice = [one for one, count in collections.Counter(odd.films).items() if count > 1]
        assert not twice or odd.slow, (seed, "one film was charged twice", "\n".join(told))
        heard.extend(one for one in [*out["warnings"], out["did"]] if "all the same" in one)
        shown = shown or out["state"] == "look"
        asked = out["estimate"]["digest"] if out["state"] == "estimate" else asked
        return out

    for _ in range(STEPS):
        do(dice.choice(["call", "call", "yes", "yes", "good", "good", "again", "again 1", "again 2", "no"] if dice.random() < 0.9 else ["yes"]))
    odd.calm = True
    for _ in range(14):   # and from wherever that led, the printed way ends at the file
        out = do("call")
        if out["state"] == "done":
            break
        do({"estimate": "yes", "look": "good"}.get(out["state"], "call"))
    assert out["state"] == "done", (seed, "\n".join(told), out)
    for _ in range(2):   # what showed too late is never passed over in silence, and nothing is made up
        out = do("call")
    made = [job for job in records() if job["state"] == "done"]   # each film that was handed over starts on a picture that was not turned down
    looks = json.loads(next(at.ws.root.glob("agent-tools/u_*/looks.json")).read_text())["jobs"]
    for n in {job["take"].rsplit("-t", 1)[0].split("-")[-1] for job in made if job["take"].startswith("clip")}:
        passed = [job["files"][0]["sha256"] for job in made if job["take"].startswith("still") and job["take"].rsplit("-t", 1)[0].split("-")[-1] in (n, "still") and looks.get(job["id"], {}).get("said") != "again"]
        clips = [job for job in made if job["take"].startswith("clip") and job["take"].rsplit("-t", 1)[0].split("-")[-1] == n]
        fits = [job for job in clips if {one["sha256"] for one in job["leaves"]} & set(passed)]
        assert fits, (seed, "the film does not come from the picture that was let pass", "\n".join(told))
        assert len(fits) - 1 <= sum(count - 1 for count in collections.Counter(odd.films).values()) + len(odd.failed), (seed, "a film that was there was ordered anew", "\n".join(told))
    extra = sum(count - 1 for count in collections.Counter(odd.films).values())
    said = [one for one in out["warnings"] if "charged twice" in one and "made the clip" in one or "charged twice" in one and "made clip" in one]
    assert len(said) == extra, (seed, f"{extra} films were charged twice, and the answer names {len(said)}", "\n".join(told), out["warnings"])
    assert not extra or heard
    if odd.slow:
        return   # what the service took in secret can go above a yes, and no command can stop that
    spent = collections.defaultdict(float)
    for job in records():
        spent[job["approval"]["whole"]] += job["usd"] or 0
        assert spent[job["approval"]["whole"]] <= job["approval"]["ceiling_usd"] + 1e-6, (seed, "more than the yes", "\n".join(told))


@pytest.mark.parametrize("seed", range(WALKS))
def test_no_order_of_calls_pays_a_film_twice_or_after_an_again_with_one_picture(looked, monkeypatch, seed):  # noqa: F811
    walk(looked, monkeypatch, seed, looked.call)


@pytest.mark.parametrize("seed", [*range(WALKS), 8123])   # and one that once said that a film was charged twice when it was not
def test_no_order_of_calls_pays_a_film_twice_or_after_an_again_with_several_pictures(several, monkeypatch, seed):  # noqa: F811
    walk(several, monkeypatch, seed, several.call)
