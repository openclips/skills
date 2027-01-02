"""Write what is made from the data files of the Agent Tools (`packs/agent-tools/*.yaml`, ADR-0017):

    python tools/agent_tools.py            # write tools.generated.json and each SKILL.md
    python tools/agent_tools.py --check    # say what is out of date, and exit with 1
    python tools/agent_tools.py --export <file>   # a copy that names its commit and holds the drafts too, for the site
    python tools/agent_tools.py --skill <slug>    # print the SKILL.md of any tool, also of a draft, for its tests

`tools.generated.json` is the only file that the site reads. Nobody edits what is written here.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core  # noqa: E402

SOURCE = "packs/agent-tools"      # the tools that passed their live test. All that ships is made from these
DRAFTS = "drafts/agent-tools"     # the ones that did not yet, or were held back. No release and no package holds them
TOGETHER = "tools.generated.json"
SKILLS = "plugins/openclips/skills"
MARKED = "If the account has never bought anything, the file carries an OpenClips watermark over the whole picture. The first " \
         "purchase of any kind ends that. You cannot see whether it applies, so say it with that \"if\" before you ask for the yes. " \
         "Files from the command never carry one, so do not mention it there."
NOWHERE = "there is no hosted call for this tool. Tell the person so, and give them the command to run themselves."
NUMBERS = "The numbers in these calls are examples. 1234 stands for the workspace, 5678 for the person's file, and 5679 and the numbers after it " \
          "for ids that an earlier step gave. `list_my_workspaces` gives the id of the workspace. For expected credits send the price that the " \
          "person said yes to. Send your own numbers in their place, without quotation marks."
WAITS = ("await_media_upload", "await_product", "wait_for_creative", "wait_for_job")
SHAPE = 1   # goes up when a field changes its meaning or leaves


_TWO = {"en": str, "es": str}
_QUOTE = {"action": str, "credits": int, "per": int, "unit": str, "on": str}
_STEP = {"id": str, "does": str, "model": str, "needs": list, "what": str, "may_fail?": bool, "look?": {"most": int, "word": str, "why": str, "together?": bool, "after?": str, "person?": bool}}
_SPEC = {"name": str, "type": str, "required": bool, "what": str, "default?": str, "allowed?": [str], "accepts?": [str], "warns?": dict}
FIELDS = {   # every field of a data file. A name with `?` may be missing. Any other field is a mistake
    "slug": str, "mcp_name": str, "order": int, "status": str, "held_because?": str, "accepted?": str, "title": _TWO, "does": _TWO, "user_says": _TWO,
    "use_when": [str], "not_for": [{"want": str, "use": str}], "input": [_SPEC], "options": [_SPEC],
    "output": {"type": str, "format": str, "names": str, "what": str}, "limits": {"source": str, "with_price?": str, "longest?": {"seconds": int, "of": str}, "said": [str], "for_agents?": [str]},
    "how?": [str], "command": {"run": str, "approve?": str, "example": str},
    "hosted": {"status": str, "server": str, "marked": bool, "steps": [{"tool": str, "when": str, "send": dict, "gives": str}], "quote?": {"action": str, "credits": int, "per": int, "unit": str, "least?": int, "on": str},
        "extras?": [{"tool": str, "family": str, "action": str, "credits": int, "per": int, "unit": str, "least?": int, "on": str}],   # the further paid calls of the chat route
        "also?": {"action": str, "credits": int, "per": int, "unit": str, "least?": int, "on": str}, "differs": str},
    "models": {"first": (str, type(None)), "fallback": (str, type(None)), "reasons": dict}, "price": {"free?": bool, "source?": str, "body?": dict,
        "quote?": _QUOTE, "also?": _QUOTE, "basis": str,
        # the way that a tool which works on this computer for nothing can take when somebody asks for more
        "paid?": {"option": str, "better": str, "run": str, "approve": str, "model": str, "options": [str], "source": str, "body": dict, "basis": str, "quote?": _QUOTE, "steps?": [_STEP]},
        "lengths?": {"shortest": float, "longest": int, "first_to": float, "first_seconds": int, "each_seconds": int, "most_seconds": int, "pictures": int, "what": str}},
    # what the free way fetches once and which computers can run it. `set` is its name in kit/models/engines.yaml, and `options` are the ones that make another result
    "here?": {"set": str, "options": list, "downloads_mb": int, "downloads": str, "needs": str, "made_by": str},
    "consent": str, "work": str, "steps?": [_STEP], "paid_options": list, "checks": [{"id": str, "what": str}],
    "errors": [{"when": str, "do": str}], "related": list, "example_answer?": dict,
}
_PRICE = re.compile(r"⚡\s*\d|\$\s*\d|\b\d+(?:\.\d+)?\s*credits?\b", re.I)


def wrong(value: object, shape: object, at: str) -> list[str]:
    """Where a value does not have its shape: a missing field, an unknown one, or another type."""
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return [f"{at} is a mapping"]
        known = {name.rstrip("?"): (inner, name.endswith("?")) for name, inner in shape.items()}
        found = [f"{at}.{name} is not a known field" for name in value if name not in known]
        for name, (inner, maybe) in known.items():
            if name in value:
                found += wrong(value[name], inner, f"{at}.{name}")
            elif not maybe:
                found.append(f"{at}.{name} is missing")
        return found
    if isinstance(shape, list):
        if not isinstance(value, list) or not value:
            return [f"{at} is a list that holds something"]
        return [fault for n, one in enumerate(value) for fault in wrong(one, shape[0], f"{at}[{n}]")]
    if not isinstance(value, shape) or (shape is str and not value.strip()):
        return [f"{at} is {getattr(shape, '__name__', 'text or null')}"]
    return []


def _texts(value: object, name: str = "") -> list[str]:
    """The ids and credits in the hosted calls that stand there as text. The server takes them as numbers only."""
    if isinstance(value, dict):
        return [odd for key, inner in value.items() for odd in _texts(inner, key)]
    if isinstance(value, list):
        return [odd for inner in value for odd in _texts(inner, name)]
    return [name] if isinstance(value, str) and (re.search(r"(workspace_id|creative_ids?|parentId|[cC]reativeId|[cC]redits|inS|outS)$", name) or value.startswith("<id of")) else []


def _torn(value: object) -> list[str]:
    """The names in the hosted calls that have no value: YAML makes them out of `{side: <1080, 1440 or 2160>}`."""
    if isinstance(value, dict):
        return [str(name) for name, inner in value.items() if inner is None] + [name for inner in value.values() for name in _torn(inner)]
    return [name for inner in value for name in _torn(inner)] if isinstance(value, list) else []


def fields_of(tool: object) -> dict:
    """The fields of this data file. A tool that no hosted call can do says `hosted.status: none`, and has no steps there."""
    hosted = tool.get("hosted") if isinstance(tool, dict) else None
    return {**FIELDS, "hosted": {**FIELDS["hosted"], "steps": list}} if isinstance(hosted, dict) and hosted.get("status") == "none" else FIELDS


def faults(root: Path) -> list[str]:
    """What is wrong with the data files, before anything is made from them."""
    registry = yaml.safe_load((root / "config" / "models.yaml").read_text(encoding="utf-8"))["models"]
    out, orders = [], {}
    out += [f"{path.relative_to(root).as_posix()}: only .yaml files lie here" for folder in (SOURCE, DRAFTS)
            for path in sorted((root / folder).glob("*")) if path.suffix != ".yaml" and not path.name.startswith(".")]
    for path in [*sorted((root / SOURCE).glob("*.yaml")), *sorted((root / DRAFTS).glob("*.yaml"))]:
        text = path.read_text(encoding="utf-8")
        ships = path.parent == root / SOURCE
        tool, at = yaml.safe_load(text), f"{SOURCE if ships else DRAFTS}/{path.name}"
        if found := wrong(tool, fields_of(tool), "file"):
            out += [f"{at}: {fault}" for fault in found]
            continue
        if tool["slug"] != path.stem or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", tool["slug"]):
            out.append(f"{at}: `slug` is the name of the file, in kebab-case")
        if tool["order"] in orders:
            out.append(f"{at}: `order` {tool['order']} is taken by {orders[tool['order']]}")
        orders[tool["order"]] = path.name
        if tool["hosted"]["status"] not in ("today", "named", "none"):
            out.append(f"{at}: `hosted.status` is today, named or none")
        if tool["hosted"]["status"] == "none" and (tool["hosted"]["steps"] or tool["hosted"]["marked"] or "quote" in tool["hosted"]):
            out.append(f"{at}: a tool without a hosted route has no hosted steps, no watermark and no price there. `differs` says why there is none")
        if tool["status"] not in (("tested",) if ships else ("draft", "held")):
            out.append(f"{at}: `status` is {tool['status']}. Only a tested tool lies in {SOURCE}, and only a draft or a held one in {DRAFTS}")
        if not ships and (root / SKILLS / tool["slug"]).exists():
            out.append(f"{at}: a skill of a tool that is not tested lies in {SKILLS}/{tool['slug']}")
        if "accepted" in tool and not ships:
            out.append(f"{at}: `accepted` says with which known fault a tested tool was released, so a draft has none")
        if (tool["status"] == "held") != ("held_because" in tool):
            out.append(f"{at}: a held tool says why in `held_because`, and no other tool has it")
        paid = tool["price"].get("paid")
        steps = tool.get("steps") or (paid or {}).get("steps") or []
        for name, does in ([(step["model"], step["does"]) for step in steps] or
                           [(name, tool["work"]) for name in (tool["models"]["first"], tool["models"]["fallback"], (paid or {}).get("model")) if name]):
            if does not in (registry.get(name) or {}).get("does", ()):
                out.append(f"{at}: the model `{name}` has no record in config/models.yaml that does `{does}`")
        for n, step in enumerate(steps):
            if not re.fullmatch(r"[a-z]+(-[1-9])?", step["id"]) or step["id"] in [one["id"] for one in steps[:n]]:
                out.append(f"{at}: the `id` of a step is one word in small letters, with a number behind it when there are several of a kind, and no two are the same: {step['id']}")
            if odd := set(step["needs"]) - {one["id"] for one in steps[:n]}:
                out.append(f"{at}: the step `{step['id']}` needs a step that does not come before it: {', '.join(sorted(map(str, odd)))}")
            if look := step.get("look"):
                named = {option["name"]: option for option in tool["options"]}
                if not 1 <= look["most"] <= 3 or not any(step["id"] in later["needs"] for later in steps[n + 1:]):
                    out.append(f"{at}: the step `{step['id']}` is looked at before a later step that needs it, and is made one to three times")
                if sorted((named.get(look["word"]) or {}).get("allowed") or []) != ["again", "good"] or look["why"] not in named:
                    out.append(f"{at}: the `look` of `{step['id']}` names an option that takes `good` or `again`, and one that says why")
                if "after" in look and not any(look["after"] == one["id"] and one.get("may_fail") and one["needs"] == [step["id"]] for one in steps[n + 1:]):
                    out.append(f"{at}: the `look` of `{step['id']}` comes `after` a step that may fail and only checks its file")
        if steps and (tool["models"]["first"] or (paid or {}).get("model")) not in [step["model"] for step in steps]:
            out.append(f"{at}: `models.first` is the model of one of the steps")
        if not (root / "adapters" / f"{tool['work']}.py").is_file():
            out.append(f"{at}: `work` names a module in adapters/")
        options = {option["name"] for option in tool["options"]}
        free = bool(tool["price"].get("free"))
        if free != (tool["models"]["first"] is None) or (free and (tool["paid_options"] or "approve" in tool["command"])):
            out.append(f"{at}: a free tool has no model, no paid option and no `command.approve`, and every other tool has a model")
        if bool(paid) != ("here" in tool) or paid and not free:
            out.append(f"{at}: `price.paid` and `here` go together, in a tool whose default way is free")
        if paid:
            where = next((option for option in tool["options"] if option["name"] == "where"), {})
            if where.get("allowed") != ["auto", "computer", "service"] or where.get("default") != "auto" or paid["option"] != "--where service":
                out.append(f"{at}: a tool with a paid way beside its free one has the option `where`: auto, computer or service")
            if any(paid["option"] not in paid[name] for name in ("run", "approve")) or paid["option"] in tool["command"]["run"] or "--approve" not in paid["approve"]:
                out.append(f"{at}: the lines of `price.paid` name `{paid['option']}`, and the free line does not")
            if odd := (set(paid["options"]) | set((tool.get("here") or {}).get("options", ()))) - options:
                out.append(f"{at}: `price.paid.options` or `here.options` names no option: {', '.join(sorted(map(str, odd)))}")
            sets = yaml.safe_load((root / "kit" / "models" / "engines.yaml").read_text(encoding="utf-8"))["sets"]
            if "here" in tool and tool["here"]["set"] not in sets:
                out.append(f"{at}: `here.set` is one of {', '.join(sets)}, as kit/models/engines.yaml has them")
        if not free and not ({"source", "body"} <= set(tool["price"]) and "approve" in tool["command"]):
            out.append(f"{at}: a tool with a price says where it is read (`source`, `body`) and how it is approved (`command.approve`)")
        if odd := [name for name in _torn([step["send"] for step in tool["hosted"]["steps"]] + [tool["price"].get("body") or {}]) if f"{name}: null" not in text]:   # a null that is written out is meant
            out.append(f"{at}: a comma without quotes tore a value of the hosted calls apart: {', '.join(odd)}")
        if odd := _texts([step["send"] for step in tool["hosted"]["steps"]] + [tool["price"].get("body") or {}]) if ships else []:
            out.append(f"{at}: the hosted server takes these as numbers, so an example number stands there: {', '.join(sorted(set(odd)))}")
        if odd := [f"{option['name']} {value}" for option in tool["options"] for value in option.get("warns") or {} if value not in (option.get("allowed") or ())]:
            out.append(f"{at}: `warns` names a value that the option does not have: {', '.join(odd)}")
        if odd := set(tool["paid_options"]) - options:
            out.append(f"{at}: `paid_options` names no option: {', '.join(sorted(map(str, odd)))}")
        for n, one in enumerate(text.splitlines(), 1):
            if _PRICE.search(one):
                out.append(f"{at}:{n}: a price stands here. It is read live, and `price` says where")
    known = {path.stem for folder in (SOURCE, DRAFTS) for path in (root / folder).glob("*.yaml")}
    out += [f"{SKILLS}/{path.name}: this skill is made from no data file. Give it back its file in {SOURCE}, or take the skill away"
            for path in sorted((root / SKILLS).glob("*")) if path.is_dir() and not path.name.startswith("openclips") and path.name not in known]
    return out


def read(root: Path, *, drafts: bool = False) -> list[dict]:
    """The data file of every tested tool, in the order in which the tools were built. With `drafts` the others too."""
    folders = (SOURCE, DRAFTS) if drafts else (SOURCE,)
    found = [yaml.safe_load(path.read_text(encoding="utf-8")) for folder in folders for path in sorted((root / folder).glob("*.yaml"))]
    return sorted(found, key=lambda tool: (tool["order"], tool["slug"]))


def shown(tool: dict) -> dict:
    """A data file as the site reads it, with the lines that several tools share filled in."""
    hosted = {name: value for name, value in tool["hosted"].items() if name != "marked"}
    return {**tool, "hosted": {**hosted, "numbers": NUMBERS, "before_yes": [MARKED] if tool["hosted"]["marked"] else []}}


def together(root: Path, commit: str | None = None) -> str:
    """All tools in one file. `digest` changes with the data files. A file cannot name the commit that it is part of,
    so `commit` stands only in a copy that is handed over (`--export`), and only that copy holds drafts."""
    tools = [shown(tool) for tool in read(root, drafts=bool(commit))]
    digest = hashlib.sha256(json.dumps(tools, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
    doc = {"shape": SHAPE, "version": core.__version__, "digest": digest, **({"commit": commit} if commit else {}),
           "source": SOURCE, "tools": tools}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _alike(tool: dict, step: dict) -> list[dict]:
    """The steps at which the work stops in the same way, so that the skill says it once."""
    how = {name: value for name, value in step["look"].items() if name != "after"}
    return [one for one in tool["steps"] if {name: value for name, value in (one.get("look") or {}).items() if name != "after"} == how]


def skill(tool: dict) -> str:
    """The SKILL.md of one tool. It installs alone, so it holds all that an agent needs."""
    hosted, command = tool["hosted"], tool["command"]
    triggers = " ".join(tool["use_when"])
    asks = ", ".join(f'"{said}"' for said in tool["user_says"].values())
    others = "; ".join(other["want"][0].lower() + other["want"][1:] for other in tool["not_for"])
    head = yaml.safe_dump({"name": tool["slug"], "description": f"{tool['does']['en']} Use when: {triggers} Asked for as {asks}. Not for: {others}."},
                          sort_keys=False, allow_unicode=True, width=110)
    out = [f"---\n{head}---", "", f"# {tool['title']['en']}", "", tool["does"]["en"], ""]
    out += ["Not for:", *(f"- {other['want']}: use {other['use']}." for other in tool["not_for"]), ""]
    if tool["consent"] != "none":
        out += [f"**Ask first:** {tool['consent']}", ""]
    free, nowhere = bool(tool["price"].get("free")), hosted["status"] == "none"   # no hosted call does this work
    paid = tool["price"].get("paid")   # beside the free way
    said = "**Tell the person this with the file:**" if free else "**Say this in the same message as the price, before the yes, and leave none of it out:**"
    first = f" The first use fetches {tool['here']['downloads']}, about {round(tool['here']['downloads_mb'], -1)} MB, once. Tell the person so before the first run, and make the same call again while it answers that it is at work. After that it works without a network." if paid else ""
    out += ["## Which way", "",
            *([f"- **A shell:** use the command. It works on this computer, costs nothing, needs no key, no account and no yes, and sends no file away.{first}",
               *([f"- **The paid way, `{paid['option']}`:** only when the person wants it. {paid['better']} It needs a key in `OPENCLIPS_API_KEY`, shows its price first and waits for a yes."] if paid else []),
               f"- **No shell:** {NOWHERE} {hosted['differs']}" if nowhere else
               f"- **No shell:** use the hosted server at `{hosted['server']}`. There it costs credits, so show the price that comes back and wait for the person's yes.", "",
               *([f"{said} {told}", ""] if (told := tool["limits"].get("with_price")) else []),
               "## The command", "", "```bash", command["run"], "```", "",
               *(["## The paid way", "", *(["To make it good:", "", *(f"{n}. {one}" for n, one in enumerate(how, 1)), ""] if (how := tool.get("how")) else []),
                  "```bash", paid["run"], "```", "", "This shows the price and pays nothing. No file leaves the computer. After the person's yes, run the line in `next.command`, with the person's own words at its end, and their meaning in brackets when they say more than yes, as in `da, ali bez muzike (yes, do it)`:", "",
                  "```bash", paid["approve"], "```", "",
                  *(["One yes covers every step, up to the sum that was shown: " + ", ".join(step["what"] for step in paid["steps"]) + ".", ""] if paid.get("steps") else []),
                  f"When this computer cannot run the free way, the first command shows this price by itself and waits. It never pays without a yes. It needs {tool['here']['needs']}.", ""] if paid else [])] if free else [
            "- **A shell, and a key in `OPENCLIPS_API_KEY`:** use the command. A key spends top-up credits only.",
            f"- **No shell, or no key:** {NOWHERE} {hosted['differs']}" if nowhere else
            f"- **No shell, or no key:** use the hosted server at `{hosted['server']}`. It also spends plan and sign-up credits.", "",
            f"{'Show' if nowhere else 'Either way, show'} the price that comes back and wait for the person's yes. A wish for the result is not that yes.", "",
            *(["One yes covers every step, up to the sum that was shown: " + ", ".join(step["what"] for step in steps) + ".", ""] if (steps := tool.get("steps")) else []),
            *([f"{said} {told}", ""] if (told := tool["limits"].get("with_price")) else []),
            *(["## How to make it good", "", *(f"{n}. {said}" for n, said in enumerate(how, 1)), ""] if (how := tool.get("how")) else []),
            "## The command", "", "```bash", command["run"], "```", "",
            "This shows the price and pays nothing. No file leaves the computer. After the person's yes, run the line in `next.command`, with the person's own words in the open place at its end, and their meaning in brackets when they say more than yes, as in `da, ali bez muzike (yes, do it)`:", "",
            "```bash", command["approve"], "```", ""]),
            f"When `openclips` is not found, or does not know `{tool['slug']}` because it is older, put `uvx --from 'openclips-core>={core.__version__}'` "
            "before the line.", "", "| Option | Values | What it does |", "|---|---|---|"]
    for option in [*tool["input"], *tool["options"]]:
        values = ", ".join(f"`{v}`" for v in option.get("allowed") or option.get("accepts") or []) or {"string": "text", "link": "a link", "files": "one or two paths, a comma between them"}.get(option["type"], "a path")
        first = f" (`{option['default']}` when left out)" if option.get("default") else " (needed)" if option["required"] else ""
        out.append(f"| `--{option['name']}` | {values}{first} | {option['what']} |")
    out += ["", f"You get: {tool['output']['what']} It is called {tool['output']['names']}, unless `--output` names it.", "",
            *(["While a yes stands, the same line goes on with the next step and pays it. It never goes above the sum of that yes.", ""] if tool.get("steps") else []),
            *(f"After {'the first pictures' if step['look'].get('together') else ' and after '.join(one['what'] for one in _alike(tool, step))} it stops, with `state: look`. " + (
              "Give the person the file that `next.why` names and wait for their word. When they told you to go straight on, look at it yourself. Then run `next.command` "
              if step["look"].get("person") else "That question is for you and not for the person: open the files, compare what `next.why` names, then run `next.command` ") +
              f"(`--{step['look']['word']} good`) or `next.again` with what is wrong. The same line without that word never goes on. One yes covers at most {step['look']['most']} tries.\n"
              for step in [one for one in tool.get("steps") or [] if one.get("look") and _alike(tool, one)[0] is one][:1 if any((one.get("look") or {}).get("together") for one in tool.get("steps") or []) else None]),
            f"Exit code 0: the finished file{'s are' if 'one mp4 for each' in tool['output']['what'].lower() else ' is'} there. 1: it stopped, and `errors` says what to change. 3: it is still at work, so make the same call again{', or it shows the price of the paid way and waits for a yes' if paid else ''}." if free else
            "Exit code 0: the finished file is there. 1: it stopped, and `errors` says what to change. 3: it waits for the yes"
            f"{' or for your look' if any(step.get('look') for step in tool.get('steps') or []) else ''}, or the work still runs, so make the same call again. Nothing is paid twice.", ""]
    if example := tool.get("example_answer"):
        out += ["A real answer, shortened:", "", "```json", json.dumps(example, ensure_ascii=False, indent=2), "```", ""]
    if not nowhere:
        out += ["## The hosted calls", NUMBERS]
    n = 0
    for step in hosted["steps"]:
        said = f"`{step['tool']}`: {step['when']} Send `{json.dumps(step['send'], ensure_ascii=False)}`. Gives: {step['gives']}"
        if n and step["tool"] in WAITS:   # to wait belongs to the call before it
            out[-1] += f" Then {said}"
            continue
        n += 1
        out += [f"{n}. {said}"]
    if hosted["marked"]:
        out += ["", f"**On the hosted route only, before the yes:** {MARKED}"]
    out += [*([] if nowhere else ["", hosted["differs"], ""]), "## Look before you hand it over", "", *(f"- {said}" for said in [*tool["limits"].get("for_agents", []), *tool["limits"]["said"]]), "",
            "## When something stops", "", *(f"- **{error['when']}:** {error['do']}" for error in tool["errors"]), ""]
    text = "\n".join(out)
    return re.sub(r"(?m)^(## .+)\n\n", r"\1\n", text)   # a heading needs no empty line after it, and an agent reads the whole file


def made(root: Path) -> dict[str, str]:
    """Each generated file, by its path from the root."""
    return {TOGETHER: together(root), **{f"{SKILLS}/{tool['slug']}/SKILL.md": skill(tool) for tool in read(root)}}


def stale(root: Path) -> list[str]:
    """The generated files that do not say what the data files say."""
    return [rel for rel, text in made(root).items()
            if not (root / rel).is_file() or (root / rel).read_text(encoding="utf-8") != text]


def main(argv: list[str]) -> int:
    if bad := faults(ROOT):
        print("\n".join(bad))
        return 1
    late = stale(ROOT)
    if "--check" in argv:
        for rel in late:
            print(f"out of date: {rel}. Run `python tools/agent_tools.py`.")
        return 1 if late else 0
    if "--skill" in argv:
        print(next(skill(tool) for tool in read(ROOT, drafts=True) if tool["slug"] == argv[argv.index("--skill") + 1]))
        return 0
    if "--export" in argv:
        def git(*words: str) -> str:
            return subprocess.run(["git", "-C", str(ROOT), *words], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True).stdout.strip()
        if late or git("status", "--porcelain", "--", SOURCE, DRAFTS, TOGETHER):
            print("Commit the data files and what is made from them first.")
            return 1
        Path(argv[argv.index("--export") + 1]).write_text(together(ROOT, git("rev-parse", "HEAD")), encoding="utf-8")
        return 0
    for rel in late:
        (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / rel).write_text(made(ROOT)[rel], encoding="utf-8")
        print(f"wrote {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
