"""What a calling agent needs to run the flow with no help: a guide in parts that it can hold, a
short tool list with flat schemas, a first run that stops for the person twice before the post and
pays nothing before a yes, errors that repair a plan, and no call that waits for a long render.

The client here knows only the start guide and follows `next`. Every model is made up, and the
renderer is the press of `tests/corekit.py`."""
from __future__ import annotations

import copy
import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from mcp import Client

from core import data, files, guide, render_ops as edit, tools
from core import mcp as core_mcp
from tests import corekit
from tests.corekit import png, put

ROOT = Path(__file__).resolve().parent
BROKEN = sorted((ROOT / "plans-broken").glob("*.json"))
REGISTRY = corekit.SHAPES.replace("pictures: {max: 2}", "pictures: {max: 3}")   # a picture model that takes the three references
YES = "Yes, go ahead."
BOTH = "Yes, the style is right, and make the post. (yes, do it)"
POST = "social-post"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """An empty workspace on the platform's own data, with a made-up reading model and picture
    model, and the press in place of the renderer."""
    easel = corekit.easel(monkeypatch, tmp_path / "registry", REGISTRY)
    press = corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    request = {"name": "Corner bakery", "files": [put(tmp_path / "in", f"ref-{i}.png", png((50 * i, 90, 160), 16)) for i in (1, 2, 3)],
               "format": POST}
    return SimpleNamespace(ws=ws, easel=easel, press=press, tmp=tmp_path, request=request)


# --- a client that knows only the start guide -----------------------------------------------------

def _set(args: dict, path: str, value) -> None:
    *head, last = path.split(".")
    for key in head:
        args = args.setdefault(key, {})
    args[last] = value


def plan_from(text: str) -> dict:
    """The example plan of the first part of a format guide: the line under `PLAN`."""
    return json.loads(re.search(r"^PLAN .*\n(\{.*\})$", text, re.M).group(1))


def first_run(s, request: dict, at_most: int = 60) -> SimpleNamespace:
    """From the first message to the first post: what the start guide says, and `next`. At a
    stop the person says yes. It ends where the person is asked to look at the output."""
    calls, stops = [], []

    def call(name: str, args: dict) -> dict:
        if name == "job" and args.get("action") == "wait":
            corekit.work(s.ws)   # the worker runs while the client waits
        out = tools.call(s.ws, name, args)
        calls.append((name, args.get("action")))
        assert out["ok"], (name, args, out["errors"])
        return out

    def write_plan(board: str) -> dict:
        text = call("plan", {"action": "guide", "topic": "format", "format": request["format"], "board": board})["text"]
        return plan_from(text)   # a weak client sends the example as it stands

    board = None
    out = call("plan", {"action": "guide", "topic": "start"})
    for _ in range(at_most):
        step = out["next"]
        board = out.get("board", {}).get("id", board) if isinstance(out.get("board"), dict) else board
        if step["who"] == "none":
            break
        args = copy.deepcopy(step.get("args", {}))
        action = args.get("action")
        if step["who"] == "agent":
            if step["tool"] == "cast" and action == "add_ref" and not request.get("files"):   # the person gave no pictures: the shipped style
                out = call("plan", {"action": "check", "plan": write_plan(args["board"])})
                continue
            for field in step["fill"]:
                _set(args, field, write_plan(board) if field == "plan" else request[field])
            out = call(step["tool"], args)
            continue
        if step["tool"] == "verdict":
            return SimpleNamespace(calls=calls, stops=stops, output=step, board=board)
        if step["tool"] == "style" and action == "decide" and not files.run_ids(s.ws):   # step 4 of the start guide: check the plan first
            out = call("plan", {"action": "check", "plan": write_plan(args["board"])})
            continue
        stops.append({"ask": step["ask"], "tool": step["tool"], "action": action, "sent": len(s.easel.sent)})
        for field in step["fill"]:
            _set(args, field, BOTH if (step["tool"] == "style" and action == "decide") else YES)
        out = call(step["tool"], args)
    raise AssertionError(f"the run did not reach its output: {calls}")


# --- the guide ----------------------------------------------------------------------------------------

def test_the_start_guide_is_the_servers_instructions_and_fits_where_a_client_cuts_them(tmp_path):
    async def ask():
        async with Client(core_mcp.server(corekit.workspace(tmp_path / "ws"))) as client:
            return client.instructions, (await client.call_tool("plan", {"action": "guide", "topic": "start"})).content[0].text
    instructions, answered = anyio.run(ask)

    out = json.loads(answered)
    ws = corekit.workspace(tmp_path / "ws")
    assert out["ok"] and out["text"] == instructions == guide.start(ws)
    assert str(ws.root) in instructions, "a path of an answer starts at the workspace folder, and the start names it"
    assert len(instructions) < 4096, "Claude Code cuts the instructions at 4,096 characters"
    assert all(f"`{name}`" in instructions for name in data.formats()), "the start lists every format by its name"
    assert "{formats}" not in instructions and "{workspace}" not in instructions, "every slot of the text is filled"


@pytest.mark.parametrize("topic", ["start", "board", "format"])
def test_every_guide_answer_holds_at_most_20000_characters_and_its_parts_give_the_whole_text(studio, topic, monkeypatch):
    board = tools.call(studio.ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    args = {"action": "guide", "topic": topic, "board": board, **({"format": POST} if topic == "format" else {})}
    whole = tools.call(studio.ws, "plan", args)
    assert whole["ok"] and whole["parts"] >= 1 and len(whole["text"]) <= guide.LIMIT
    text = {"start": lambda: guide.start(studio.ws), "board": lambda: guide.board(studio.ws, board),
            "format": lambda: guide.form(studio.ws, POST, board)}[topic]()

    monkeypatch.setattr(guide, "LIMIT", 600)   # a small limit makes every guide long, so its parts can be followed
    out, read = tools.call(studio.ws, "plan", args), []
    while True:
        assert out["ok"] and len(out["text"]) <= 600
        read.append(out["text"])
        if out["next"]["tool"] != "plan" or out["next"]["args"].get("action") != "guide":
            break
        out = tools.call(studio.ws, "plan", out["next"]["args"])
    assert len(read) == out["parts"] > 1 and "".join(read) == text, "the parts reached through `next` give the whole text"


def test_a_part_ends_at_a_blank_line_a_line_or_a_space_and_the_parts_are_the_whole_text():
    words = " ".join(["word"] * 6_000)   # one paragraph of 29,999 characters
    text = "short\n\n" + words + "\n\n" + "x" * 45_000 + "\nend"
    parts = guide.split(text)
    assert "".join(parts) == text and all(len(p) <= guide.LIMIT for p in parts)
    assert parts[0] == "short\n\n" and parts[1].endswith("word ") and parts[2].endswith("\n\n")
    assert len(parts[3]) == guide.LIMIT, "a run of letters with no space is cut at the limit"


def test_the_first_part_of_the_format_guide_alone_writes_a_plan_that_passes_the_check(studio):
    board = tools.call(studio.ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    for name in data.formats():
        out = tools.call(studio.ws, "plan", {"action": "guide", "topic": "format", "format": name, "board": board})
        assert out["ok"] and out["part"] == 1
        plan = plan_from(out["text"])
        checked = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})
        left = [e for e in checked["errors"] if e["class"] != "machine"]
        assert checked["ok"] or not left, (name, checked["errors"])
        assert "PLAN      One plan of this format (it passes the check on this board" in out["text"] or not left
        assert out["next"] == {"who": "agent", "tool": "plan", "args": {"action": "check"}, "fill": ["plan"],
                               "why": "Write the plan of the output that the person asked for, as this guide says, and send the whole plan."}


def test_the_format_guide_reads_its_facts_from_their_homes(studio):
    text = tools.call(studio.ws, "plan", {"action": "guide", "topic": "format", "format": POST})["text"]
    facts = text.split("NEXT ")[0]
    assert all(f"`{size}`" in facts for size in data.sizes()) and all(f"`{layout}`" in facts for layout in data.layouts())
    layout = data.layout(data.layouts()[0])
    assert all(f"`{slot}`" in facts for slot in layout["slots"])
    assert f"`{data.task('picture.draw')['default']}`" in facts and "9:16" in facts
    assert data.format(POST)["body"].split("\n")[0] in text, "the craft of the format follows the facts"


def test_a_guide_for_a_format_that_is_not_named_or_does_not_exist_is_refused_with_the_names(studio):
    none = tools.call(studio.ws, "plan", {"action": "guide", "topic": "format"})
    wrong = tools.call(studio.ws, "plan", {"action": "guide", "topic": "format", "format": "poster-wall"})
    late = tools.call(studio.ws, "plan", {"action": "guide", "topic": "start", "part": 3})

    assert not none["ok"] and none["errors"][0]["field"] == "format" and none["errors"][0]["allowed"] == data.formats()
    assert not wrong["ok"] and wrong["errors"][0]["class"] == "reference"
    assert not late["ok"] and late["errors"][0]["field"] == "part" and late["errors"][0]["allowed"] == [1]


def _first_part(s, name: str) -> str:
    board = tools.call(s.ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    out = tools.call(s.ws, "plan", {"action": "guide", "topic": "format", "format": name, "board": board})
    assert out["ok"] and out["part"] == 1
    return out["text"].split("\nNEXT ")[0]   # the facts of the first part, and nothing after them


def _slots(text: str) -> dict:
    """Each text slot of the guide's one layout, as the guide states its limit."""
    return {m["slot"]: {"max": int(m["max"]), "required": bool(m["required"])} for m in re.finditer(
        r"`(?P<slot>[a-z-]+)` \(words(?P<required>, required)?: at most (?P<max>\d+) characters in all", text)}


def _grids(text: str) -> tuple[list[str], list[str]]:
    """The ways a frame can stand that the guide says the layout has a grid for, and those it has none for."""
    found = re.search(r"It has a grid for a frame that stands ([a-z]+(?: or [a-z]+)*)(?:, and none for one that stands "
                      r"([a-z]+(?: or [a-z]+)*))?\.", text)
    return found.group(1).split(" or "), (found.group(2) or "").split(" or ") if found.group(2) else []


def _with_headline(plan: dict, text: str) -> dict:
    plan = copy.deepcopy(plan)
    panel = next(item for item in plan["items"] if item["job"] == "panel")
    panel["words"] = [row for row in panel["words"] if row["as"] != "headline"] + [{"as": "headline", "text": text}]
    return plan


def _letters(count: int) -> str:
    """A line of exactly `count` characters, with spaces, as a person writes one."""
    line = ("Fresh bread from our oven " * 9)[:count]
    return line[:-1] + "n" if line.endswith(" ") else line


def _layout_line(text: str, name: str = "over-picture") -> str:
    """The single line of the guide's LAYOUTS block describing `name`."""
    return re.search(rf"^ +`{re.escape(name)}`: .*$", text, re.M).group(0)


def test_the_guide_and_the_check_agree_on_a_slots_limit_and_on_the_frames_a_layout_has_no_grid_for(studio):
    """The guide said a headline takes 28 letters a row in 3 rows, while the check refused more
    than 28 in all; and it did not say that the layout has no grid for a square size (audit, defect 12)."""
    text = _first_part(studio, POST)
    example = plan_from(text)
    line = _layout_line(text, "over-picture")
    most = _slots(line)["headline"]["max"]
    has, none = _grids(line)

    at, over = (tools.call(studio.ws, "plan", {"action": "check", "plan": _with_headline(example, _letters(n))}) for n in (most, most + 1))
    square = tools.call(studio.ws, "plan", {"action": "check", "plan": {**example, "sizes": ["1080x1080"]}})

    assert at["ok"], at["errors"]
    assert [(e["class"], e["field"]) for e in over["errors"]] == [("layout", "items[2].words[1].text")]
    assert "square" in none and "square" not in has, "the guide says that a square frame has no grid"
    assert [(e["class"], e["field"]) for e in square["errors"]] == [("layout", "sizes[0]")]
    assert set(has) | set(none) == {"tall", "wide", "square"}


def test_the_first_part_of_the_post_guide_alone_writes_a_plan_that_is_not_its_example_and_passes(studio):
    """A client that reads only the facts of part 1 picks its own sizes, its own shapes and its
    own words, at the very limits that the part states."""
    text = _first_part(studio, POST)
    layout = "over-picture"
    line = _layout_line(text, layout)
    has, _ = _grids(line)
    sizes = {m[1]: (int(m[2]), int(m[3]), m[4]) for m in re.finditer(r"`([a-z]+/[a-z-]+)` (\d+)x(\d+) \((\d+:\d+)\)", text)}
    shapes = re.search(r"MODEL .*?shapes ([0-9:, ]+);", text).group(1).split(", ")
    slots = _slots(line)
    stands = lambda w, h: "tall" if h > w else "wide" if w > h else "square"   # noqa: E731
    mine = [name for name, (w, h, shape) in sizes.items() if stands(w, h) in has and shape in shapes][-1:] + ["1080x1350"]
    pictures = [{"id": f"pic-{n}", "job": "image", "shape": shape, "seen": "A loaf of rye bread on a stone counter."}
                for n, shape in enumerate(dict.fromkeys(sizes[name][2] if name in sizes else "9:16" for name in mine))]
    words = [{"as": slot, "text": _letters(spec["max"])} for slot, spec in slots.items() if spec["required"]]
    plan = {"version": 1, "kind": "static", "format": POST, "board": re.search(r"^BOARD +`(b_[0-9a-f]+)`", text, re.M).group(1),
            "sizes": mine, "items": [*pictures, {"id": "post", "job": "panel", "layout": layout,
                                                 "refs": [p["id"] for p in pictures], "words": words}]}
    assert plan["sizes"] != plan_from(text)["sizes"] and plan["items"] != plan_from(text)["items"]

    out = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})

    assert out["ok"], out["errors"]


def test_the_first_part_of_the_clip_guide_alone_writes_a_clip_that_is_not_its_example_and_passes(studio):
    name = "silent-clip"
    text = _first_part(studio, name)
    model = re.search(r"^MODEL .*$", text, re.M).group(0)
    shapes = re.search(r"shapes ([0-9:, ]+);", model).group(1).split(", ")
    said = re.search(r"lengths (\d+) to (\d+) s|lengths ((?:\d+ s(?:, )?)+)", model)
    lengths = list(range(int(said[1]), int(said[2]) + 1)) if said[1] else [int(n) for n in re.findall(r"\d+", said[3])]
    qualities = re.search(r"qualities ([0-9a-z, ]+);", model).group(1).split(", ")
    assert re.search(r"short side of its `resolution`", text), "the guide says what the size of a clip is"
    shape, quality, seconds = shapes[-1], qualities[0], lengths[len(lengths) // 2]
    w, h = (int(n) for n in shape.split(":"))
    short = int(quality.rstrip("p"))
    size = f"{round(short * w / h)}x{short}" if w >= h else f"{short}x{round(short * h / w)}"
    half = seconds / 2
    plan = {"version": 1, "kind": "video", "format": name, "board": re.search(r"^BOARD +`(b_[0-9a-f]+)`", text, re.M).group(1),
            "sizes": [size], "items": [{"id": "loaf", "job": "video", "seconds": seconds, "shape": shape, "resolution": quality,
                                        "shots": [{"seconds": half, "seen": "A baker lifts a loaf from the oven."},
                                                  {"seconds": half, "seen": "The loaf cools on a rack by the window."}]}]}
    assert plan["items"] != plan_from(text)["items"]

    out = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})

    assert out["ok"], out["errors"]


# --- the tool list ------------------------------------------------------------------------------------

def test_the_tool_list_has_a_fixed_order_is_under_10000_characters_and_no_schema_has_a_choice_at_its_root(tmp_path):
    async def ask():
        async with Client(core_mcp.server(corekit.workspace(tmp_path / "ws"))) as client:
            return [(await client.list_tools()).tools for _ in range(2)]
    first, second = anyio.run(ask)

    names = [t.name for t in first]
    assert names == [t.name for t in second] == [row["name"] for row in tools.rows()] and names[0] == "context"
    sent = json.dumps([t.model_dump(by_alias=True, exclude_none=True, mode="json") for t in first], separators=(",", ":"))
    assert len(sent) < 10_000, f"the tool list is {len(sent)} characters"
    for tool in first:
        schema = tool.input_schema
        assert schema["type"] == "object" and not {"oneOf", "anyOf", "allOf", "not", "enum", "if"} & set(schema)


# --- the first run: two stops before the post, and nothing paid before a yes ---------------------------

def test_a_first_run_from_three_references_stops_twice_before_the_post_and_pays_nothing_before_a_yes(studio):
    run = first_run(studio, studio.request)

    assert [(stop["tool"], stop["action"]) for stop in run.stops] == [("style", "learn"), ("style", "decide")], \
        "the round's price, then the style with the post's price"
    assert run.stops[0]["sent"] == 0, "nothing is sent before the first yes"
    assert run.stops[1]["sent"] == 4, "the first yes paid the reading and the three test pictures, and nothing more"
    assert len(studio.easel.sent) == 6, "the second yes paid the two pictures of the post"
    second = run.stops[1]["ask"]
    assert "round 1 of the style" in second and "Spend $0.04" in second and "page/index.html" in second
    said = {json.loads(p.read_text())["approval"]["said"] for p in studio.ws.root.glob("*/*/jobs/*.json")}
    assert said == {YES, BOTH}, "every paid job carries the person's own words"
    assert run.output["tool"] == "verdict" and run.output["args"]["output"].startswith("p1-")
    assert run.calls.count(("plan", "check")) == 1 and run.calls[0] == ("plan", "guide")


def test_a_first_run_in_the_shipped_style_stops_once_before_the_post(studio):
    """With no pictures, the client reads the format guide instead of adding references."""
    run = first_run(studio, {**studio.request, "files": []})

    assert [stop["tool"] for stop in run.stops] == ["generate"] and run.stops[0]["sent"] == 0
    assert len(studio.easel.sent) == 2 and run.output["tool"] == "verdict"


def test_status_alone_gives_the_stop_that_asks_both_things(studio):
    """A new client, which knows only the workspace, at the second stop of a first run."""
    board, run, estimate = _second_stop(studio)

    asked = [tools.call(studio.ws, "context", args)["next"] for args in ({}, {"board": board}, {"run": run})]

    for step in asked:
        assert (step["who"], step["tool"], step["args"].get("action"), step["fill"]) == ("person", "style", "decide", ["said"]), step
        assert step["args"]["estimate"] == estimate and step["args"]["decision"] == "approve"


def test_a_yes_to_the_plan_pays_nothing_while_the_style_waits_for_the_person(studio):
    board, run, estimate = _second_stop(studio)

    out = tools.call(studio.ws, "generate", {"run": run, "approve": {"estimate": estimate, "said": YES}})

    assert not out["ok"] and out["errors"][0]["class"] == "missing" and len(studio.easel.sent) == 4
    assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "decide"), "the refusal says what is next: the person, for both"


def test_a_redo_at_the_second_stop_pays_nothing_and_asks_for_another_round(studio):
    board, run, estimate = _second_stop(studio)
    asked = tools.call(studio.ws, "context", {"run": run})["next"]

    out = tools.call(studio.ws, "style", {**{k: v for k, v in asked["args"].items() if k != "estimate"},
                                          "decision": "redo", "said": "Warmer, and less grey."})

    assert out["ok"] and len(studio.easel.sent) == 4
    after = tools.call(studio.ws, "context", {"run": run})
    # The style in use stays approved (fix ticket 05), and the run waits for the round that the person asked for.
    assert (after["next"]["who"], after["next"]["tool"], after["next"]["args"].get("action")) == ("agent", "style", "learn"), \
        "no yes in a style the person did not see"
    assert "Warmer, and less grey." in after["next"]["why"] and "`plan` (`action: check`)" in after["next"]["why"]
    board_next = tools.call(studio.ws, "context", {"board": board})["next"]
    assert (board_next["tool"], board_next["args"].get("action")) == ("style", "learn")


def test_an_estimate_on_a_decision_names_a_run_of_the_board_and_goes_with_an_approval_of_the_style(studio):
    board, run, estimate = _second_stop(studio)
    seen = tools.call(studio.ws, "context", {"run": run})["next"]["args"]["seen"]
    base = {"action": "decide", "board": board, "item": "style", "seen": seen, "said": BOTH}

    wrong = tools.call(studio.ws, "style", {**base, "decision": "approve", "estimate": "0000000000000000"})
    redo = tools.call(studio.ws, "style", {**base, "decision": "redo", "estimate": estimate})

    assert not wrong["ok"] and wrong["errors"][0]["field"] == "estimate" and wrong["errors"][0]["class"] == "reference"
    assert not redo["ok"] and redo["errors"][0]["field"] == "estimate"
    assert all(d.get("said") != BOTH for d in corekit.board_json(studio.ws, board)["decisions"]), "a refused decision is not saved"


def _second_stop(s) -> tuple[str, str, str]:
    """A board whose first round of the style waits for the person, and a run checked in it."""
    board = tools.call(s.ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    tools.call(s.ws, "cast", {"action": "add_ref", "board": board, "files": s.request["files"]})
    estimate = tools.call(s.ws, "style", {"action": "learn", "board": board})["estimate"]["digest"]
    tools.call(s.ws, "style", {"action": "learn", "board": board, "approve": {"estimate": estimate, "said": YES}})
    corekit.work(s.ws)
    tools.call(s.ws, "style", {"action": "learn", "board": board, "approve": {"estimate": estimate, "said": YES}})
    corekit.work(s.ws)
    tools.call(s.ws, "style", {"action": "show", "board": board})
    plan = plan_from(tools.call(s.ws, "plan", {"action": "guide", "topic": "format", "format": POST, "board": board})["text"])
    checked = tools.call(s.ws, "plan", {"action": "check", "plan": plan})
    assert checked["ok"], checked["errors"]
    return board, checked["run"]["id"], checked["estimate"]["digest"]


def test_the_estimate_shown_at_the_second_stop_is_the_one_that_the_approved_style_pays(studio):
    board, run, estimate = _second_stop(studio)
    asked = tools.call(studio.ws, "context", {"run": run})["next"]

    decided = tools.call(studio.ws, "style", {**asked["args"], "said": BOTH})

    assert decided["ok"] and decided["next"]["tool"] == "generate" and decided["next"]["who"] == "agent"
    assert decided["next"]["args"] == {"run": run, "approve": {"estimate": estimate, "said": BOTH}}
    assert tools.call(studio.ws, "context", {"run": run})["estimate"]["digest"] == estimate, "approving the round changes no price"
    assert tools.call(studio.ws, "generate", decided["next"]["args"])["ok"] and len(studio.easel.sent) == 4
    corekit.work(studio.ws)
    assert len(studio.easel.sent) == 6


# --- errors that repair a plan --------------------------------------------------------------------------

@pytest.mark.parametrize("path", BROKEN, ids=[p.stem for p in BROKEN])
def test_each_broken_plan_answers_with_an_error_of_its_class_on_its_field_with_the_fix(path, tmp_path):
    fixture = json.loads(path.read_text())
    ws = corekit.workspace(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    plan = json.loads(json.dumps(fixture["plan"]).replace("<board>", board))

    out = tools.call(ws, "plan", {"action": "check", "plan": plan})

    assert not out["ok"] and not (ws.root / "runs").exists(), "a plan with a fault changes nothing"
    error = next(e for e in out["errors"] if e["field"] == fixture["field"])
    assert error["class"] == fixture["class"] and error["rule"] and error["fix"] and "got" in error
    assert out["next"] == {"who": "agent", "tool": "plan", "args": {"action": "check"}, "fill": ["plan"],
                           "why": "Repair the plan by its errors and send the whole plan again: each error names the field, "
                                  "the rule and the fix."}


def test_there_are_five_broken_plans_of_five_classes():
    classes = [json.loads(p.read_text())["class"] for p in BROKEN]
    assert len(BROKEN) == 5 and len(set(classes)) == 5


# --- no call waits for a long render --------------------------------------------------------------------

def test_with_a_render_of_five_minutes_no_call_takes_more_than_30_seconds(studio, monkeypatch):
    run = first_run(studio, {**studio.request, "files": []})   # the post's pictures are made; its files are built
    run_id = run.output["args"]["run"]
    for path in (studio.ws.root / "runs" / run_id / "out").glob("*"):
        path.unlink()
    state = json.loads((studio.ws.root / "runs" / run_id / "run.json").read_text())
    (studio.ws.root / "runs" / run_id / "run.json").write_text(json.dumps({**state, "outputs": []}))
    monkeypatch.setattr(edit, "WAIT_S", 1.0)   # the call's wait, made short; it is 25 seconds
    studio.ws.host.apart = True   # the drawing runs beside the calls, as the laptop's child process does
    gate, drawn, slow = threading.Event(), [], studio.press.run

    def five_minutes(args, cwd, timeout=None):
        if args[0] == "snapshot":
            gate.wait(300)
            drawn.append(args)
        return slow(args, cwd, timeout)
    monkeypatch.setattr("adapters.renderer.run", five_minutes)

    took = {}
    for label, name, args in (("build", "render", {"action": "build", "run": run_id}),
                              ("build", "render", {"action": "build", "run": run_id}),
                              ("context", "context", {"run": run_id}),
                              ("verify", "render", {"action": "verify", "run": run_id})):
        began = time.monotonic()
        out = tools.call(studio.ws, name, args)
        took.setdefault(label, []).append(time.monotonic() - began)
        if label == "build":
            assert out["ok"] and out["did"] == "render build: the drawing is on its way; nothing is finished yet"
            assert (out["next"]["who"], out["next"]["tool"], out["next"]["args"]) == ("agent", "render", {"action": "build", "run": run_id})
    gate.set()
    for thread in studio.ws.host.drawers:
        thread.join(30)
    done = tools.call(studio.ws, "render", {"action": "build", "run": run_id})

    assert all(t < 30 for times in took.values() for t in times), took
    assert all(t < edit.WAIT_S + 2 for t in took["build"]), "the call answers after its wait"
    assert done["ok"] and len(done["built"]) == 2 and len({tuple(a) for a in drawn}) == len(drawn), "no frame is drawn twice"


def test_a_call_waits_at_most_25_seconds_for_its_drawing():
    assert edit.WAIT_S == 25, "with the engine's 15 seconds to say its version inside the wait, a call answers within 30"


def test_a_second_line_in_one_slot_names_how_long_the_one_line_may_be(tmp_path):
    """A client joined the two lines, and the next check refused the joined line as too long:
    the fix now gives the slot's limit with the first error (the Claude Code repair run of ticket 10)."""
    fixture = json.loads((ROOT / "plans-broken" / "5-format.json").read_text())
    ws = corekit.workspace(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Corner bakery"})["board"]["id"]
    plan = json.loads(json.dumps(fixture["plan"]).replace("<board>", board))
    layout = data.layout(plan["items"][2]["layout"])

    out = tools.call(ws, "plan", {"action": "check", "plan": plan})

    error = next(e for e in out["errors"] if e["rule"].endswith("holds one line in each slot"))
    assert f"at most {layout['slots']['ask']['max']} characters" in error["fix"]


# --- five broken plans that no client has seen (fix 09) ------------------------------------------------
# The first five carry their fault in the same file, and the agent that ran Grok Bot had written
# them. These hold the plan alone: what is wrong with each is in `key.json` beside them, which a
# client is never given. A repair here is the one that the error's fix states, and nothing else.

UNSEEN = ROOT / "plans-unseen"
KEY = {row["plan"]: row for row in json.loads((UNSEEN / "key.json").read_text())}
STILL = {"id": "cup-wide", "job": "image", "shape": "16:9",
         "seen": "A cup of coffee on a wooden table by a harbour window, morning light."}
REPAIR = {   # each by the words of its error's fix
    "1.json": lambda plan: plan["items"].__setitem__(1, dict(STILL)),               # set job to image, keep shape, write seen
    "2.json": lambda plan: plan["items"][2]["refs"].__setitem__(1, "cup-wide"),      # name one of the allowed
    "3.json": lambda plan: plan["items"][2]["words"][0].__setitem__("text", "Fresh coffee by the *sea*"),   # 28 or fewer
    "4.json": lambda plan: plan["sizes"].pop(2),                                     # remove the second
    "5.json": lambda plan: plan["items"][0].pop("model"),                            # one of the registry, or leave it out
}


def _unseen(tmp_path, name: str):
    ws = corekit.workspace(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Harbour cafe"})["board"]["id"]
    return ws, json.loads((UNSEEN / name).read_text().replace("<board>", board))


def test_the_unseen_plans_hold_no_word_of_their_fault_and_each_has_its_key():
    for name in KEY:
        plan = json.loads((UNSEEN / name).read_text())
        assert set(plan) <= set(files.PLAN["properties"]) and "fault" not in json.dumps(plan), name
    assert sorted(KEY) == sorted(p.name for p in UNSEEN.glob("*.json") if p.name != "key.json") == sorted(REPAIR)


@pytest.mark.parametrize("name", sorted(REPAIR))
def test_each_unseen_plan_is_repaired_by_its_errors_fix_in_two_calls(name, tmp_path):
    ws, plan = _unseen(tmp_path, name)

    first = tools.call(ws, "plan", {"action": "check", "plan": plan})

    (error,) = first["errors"]   # one fault, one error: no second error leads the repair away
    assert not first["ok"] and (error["class"], error["field"]) == (KEY[name]["class"], KEY[name]["field"])
    assert error["fix"] and not (ws.root / "runs").exists()
    REPAIR[name](plan)
    assert tools.call(ws, "plan", {"action": "check", "plan": plan})["ok"], "the second call passes"


def test_a_video_item_in_a_static_plan_is_told_to_become_a_still_in_the_first_round(tmp_path):
    """A picture of a post written as `video`: the fields that a clip lacks were the first round's
    errors, so a client added `seconds`, `resolution` and `shots`, and the second round refused
    the clip. Now the first round says what the second would."""
    ws, plan = _unseen(tmp_path, "1.json")

    (error,) = tools.call(ws, "plan", {"action": "check", "plan": plan})["errors"]

    assert error["rule"].startswith("a static output is made of pictures") and error["allowed"] == ["image"]
    assert "set `items[1].job` to `image`" in error["fix"] and "`post`" in error["fix"]
    assert all(word not in error["fix"].split("leave out")[0] for word in ("Add `seconds`", "Add `resolution`"))


def test_a_clip_in_a_format_of_clips_is_not_told_to_become_a_still_when_kind_is_the_fault(tmp_path):
    ws, plan = _unseen(tmp_path, "1.json")
    plan["format"] = next(name for name in data.formats() if data.format(name)["kind"] == "video")

    errors = tools.call(ws, "plan", {"action": "check", "plan": plan})["errors"]

    assert errors and not any(e["rule"].startswith("a static output is made of pictures") for e in errors)
