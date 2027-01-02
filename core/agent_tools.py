"""The Agent Tools: one named thing that is done to a file which a person already has, from one command (ADR-0017).

Each is a data file of the platform (`packs/agent-tools/<slug>.yaml`). This is the runner that they share. The first
call reads the input and answers with an Estimate: nothing is paid and no file leaves. The same call with the person's
yes pays through the one gate (`core/jobs.py`), waits, finishes the file on this computer and puts it where the person
works.

A use is a scope of its own, `agent-tools/<use>`, at the top of the Workspace. Its id comes from the tool, the bytes of
the input and the options that change the paid request, so the same call finds what was paid for, whoever makes it and
whenever. What was paid for once is never paid for again.
"""
from __future__ import annotations

import hashlib
import itertools
import os
import re
import shlex
import shutil
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from adapters import audio, engines, env, given, network
from core import data, files, jobs, local_work, shape, workspace
from core.answer import Refused, answer, fault, nobody, person
from core.workspace import Workspace
from core.yes import UNKNOWN, why_not

PROGRAM = "openclips"
FOLDER = "agent-tools"
# A module with `SLOW` is run beside the call (`core/local_work.py`), and one with `settled` says in one spelling what is paid for, such as
# the words in a file and not the path of that file. It may put them into the options too: the work beside the call has another folder.
WORK: dict = {}                # the modules in adapters/ that were asked for, by the `work` of a data file: each has `take` and `finish`
WAIT_S = 100.0                # how long one call waits: an agent often stops a command after 120 seconds
LOOK_S = 0.5
BUSY_S = 12.0                 # how long a step waits when the service says that it is busy, before it is sent again
SURE_S = 12.0                 # how long after a busy answer the library shows for certain whether the service took the work all the same
EXTRA_S = 300.0               # how long a step that may fail holds the finished file back at most
YES_S = 86_400.0              # how long a yes to several steps stands. After a day the rest is asked again
OWN = ("file", "files")       # the types of an option that names files of the person beside the main input
OWN_MOST = 40_000_000         # the bytes of the largest of them
READ_S = 86_400.0             # how long what was read behind a link stands, before anything is paid
WAITS = 3                     # the exit code of a call that waits for a person, or whose work still runs
SETTINGS = "https://openclips.ai/settings/api"
HOSTED = "https://mcp.openclips.ai"
TELL = ". Tell the person the price and every warning below, in one message, before you ask for the yes"
WHERE = "where"               # the option of a tool that works on this computer for nothing and has a paid way too
COMPUTER, SERVICE = "computer", "service"
YES = {"approve": {"type": "string", "description": "The digest of the Estimate that the person said yes to."},
       "said": {"type": "string", "description": "The person's own words of that yes, with their meaning in brackets when they say more than yes, as in: da, ali bez muzike (yes, do it). Needed beside --approve."}}


# --- the command -------------------------------------------------------------------------------

def _argument(spec: dict) -> dict:
    out = {"type": "string", "description": spec["what"]}
    if allowed := spec.get("allowed"):
        colour = "RRGGBB" in allowed
        words = [word for word in allowed if word != "RRGGBB"]
        if colour:
            out |= {"pattern": f"(?:{'|'.join(words)}|#?[0-9A-Fa-f]{{6}})",
                    "form": f"{', '.join(words)}, or a colour in six hex digits such as E9C46A"}
        else:
            out["enum"] = words
    return out


def _spelled(value: object, spec: dict) -> object:
    """An option as it counts: the same colour has one spelling, however it was typed."""
    if "RRGGBB" in spec.get("allowed", ()) and value not in spec["allowed"]:
        return str(value).lstrip("#").upper()
    return value


def row(slug: str) -> dict | None:
    """A tool as the command line reads it: its name, its summary, its arguments and which of them it needs."""
    tool = data.agent_tool(slug)
    if tool is None:
        return None
    specs = [*tool["input"], *tool["options"]]
    return {"name": slug, "command": slug, "summary": tool["does"]["en"], "arguments": {s["name"]: _argument(s) for s in specs} | ({} if is_free(tool) and not paid_way(tool) else YES),
            "required": [s["name"] for s in specs if s["required"]]}


def is_free(tool: dict) -> bool:
    """Whether a tool does its work on this computer unless somebody asks for more: no model, no price, no yes."""
    return bool((tool.get("price") or {}).get("free"))


def free_ones() -> list[str]:
    """The commands that need no key, no price and no yes, unless somebody asks for their paid way."""
    return [tool["slug"] for tool in data.agent_tools() if is_free(tool)]


def paid_way(tool: dict) -> dict | None:
    """The paid way of a tool that works on this computer, as a tool of its own (`price.paid`). None when it has none."""
    paid = (tool.get("price") or {}).get("paid")
    if not paid:
        return None
    steps = {"steps": paid["steps"]} if paid.get("steps") else {}
    return {**tool, "price": {**paid, "free": False}, "models": {**tool["models"], "first": paid["model"]}, "paid_options": paid["options"], **steps}


def _way(tool: dict, args: dict) -> tuple[type, dict]:
    """How a call is done: which kind of use it is, and the tool as that kind sees it. Nothing here chooses to pay: the paid way
    is taken when the call names it or carries a yes, and it shows its price first like any other."""
    paid = paid_way(tool)
    if paid and (args.get(WHERE) == SERVICE or args.get("approve") is not None):
        return _paying(paid), paid
    if paid:
        return _Here, tool
    if is_free(tool):
        return (_Files if getattr(module_of(tool["work"]), "PATHS", False) else _Free), tool
    return _paying(tool), tool


def _paying(tool: dict) -> type:
    return _Several if tool.get("steps") else _Use


def rows() -> list[dict]:
    return [row(tool["slug"]) for tool in data.agent_tools()]


def program() -> str:
    """The command as this person's shell finds it: its name when it is on the PATH, else where it lies on this computer, and
    in a bare checkout the Python that runs this one."""
    link, mine = Path.home() / ".local" / "bin" / PROGRAM, Path(sys.executable).with_name(PROGRAM)
    if "archive-v0" in Path(sys.prefix).parts:   # `uvx` runs it from its cache, and puts it on the PATH of this process alone
        return f"uvx --from openclips-core {PROGRAM}"
    if shutil.which(PROGRAM):
        return PROGRAM
    if os.access(link, os.X_OK):
        return f"~/.local/bin/{PROGRAM}"
    if os.access(mine, os.X_OK):
        return shlex.quote(str(mine))
    here = Path(__file__).resolve().parents[1]   # nobody installed it: this is a checkout, and the Python that runs it can run it again
    return f"PYTHONPATH={shlex.quote(str(here))} {shlex.quote(sys.executable)} -m core.cli" if sys.executable else PROGRAM


def line(slug: str, args: dict, *more: str, at: str | None = None) -> str:
    """The exact command for these arguments, ready for a shell. `at` is the Workspace folder, when the call named one:
    what was paid for is found only there."""
    words = [program(), *(["--workspace", shlex.quote(at)] if at else []), slug]
    for name, value in args.items():
        words += [f"--{name.replace('_', '-')}", shlex.quote(str(value))]
    return " ".join([*words, *more])


def code(out: dict) -> int:
    """The exit code of an answer: 0 only when the finished file is on disk."""
    return 1 if not out["ok"] else 0 if out.get("state") == "done" else WAITS


def call(ws: Workspace, slug: str, args: dict, *, wait_s: float = WAIT_S, at: str | None = None) -> dict:
    """Make one call. It always returns an answer with the six keys, and its `state`. `at` is the Workspace folder as the
    command named it, so that every command in the answer names it too."""
    use, until, free = None, time.monotonic() + wait_s, False
    engines.near = ws.top.root
    try:
        if (wrong := shape.faults(args, {"type": "object", "additionalProperties": False, "required": row(slug)["required"],
                                         "properties": row(slug)["arguments"]}, what=f"`{slug}`")):
            raise Refused(*wrong)
        tool = data.agent_tool(slug)
        _media_tools(tool)
        kind, tool = _way(tool, args)
        free = issubclass(kind, _Free)
        try:
            use = kind(ws.top, tool, args, at, until)
            return use.run()
        except _Paid as why:   # what was paid for is used, and a computer that cannot do it gets the price and no more
            use, free, paid = None, False, paid_way(tool)
            try:
                use = _paying(paid)(ws.top, paid, args, at, until)
            except Refused as no:   # such as a name that only the paid way needs: say first why it is asked for
                no.errors = [{**one, "fix": f"{why}{one['fix']}"} for one in no.errors]
                raise
            use.because = str(why)
            return use.run()
    except local_work.Later as late:   # the file is not ready. A free tool has no price to speak of
        if free:
            return answer(f"{slug}: this computer is still at work. It costs nothing, and no file leaves it{'. ' + late.args[0] if late.args else ''}",
                          {**nobody("Make the same call again to go on waiting."), "command": line(slug, args, at=at)}, state="running")
        # There is no price yet. After an update that can also be so for one that was paid for
        return answer(f"{slug}: this computer is still making the file ready. {late.args[0] if late.args else 'Nothing was paid, and no file has left it'}",
                      {**nobody("Make the same call again to go on waiting."), "command": line(slug, args, at=at)}, state="running")
    except Refused as no:
        kept = getattr(no, "kept", [])   # a file of the person can be gone or changed after the payment, and what was paid for is still there
        price = getattr(no, "price", None)   # the list price of a call that has no key to ask for the live one
        return _stopped(slug, ("nothing was made" if free else use._paid_said() if use else "nothing was paid by this call") + (". What was made and paid for before is kept, as the service made it" if kept else "")
                        + (f". {price['said']}" if price else ""),
                        no.errors, getattr(no, "step", None), warnings=getattr(no, "told", []), **({"files": kept} if kept else {}), **({"list_price": price} if price else {}))
    except Exception as e:
        return _stopped(slug, f"it broke before it finished{', and ' + use._paid_said() if use and use.paid else ''}",
                        [fault("internal", "", "a call ends with an answer", f"{type(e).__name__}: {e}",
                               f"Make the same call again: {'it costs nothing' if free else 'what was paid for is not paid again'}. If it breaks again, report this fault.")])


class _Paid(Exception):
    """A call that named no way goes on as the paid one. The text says why, in a sentence for the person, or is empty when it was paid before."""


def _media_tools(tool: dict) -> None:
    """A tool for films needs ffmpeg. It is fetched once when this computer has none, as the installer does it."""
    if not {"mp4", "mov"} & set(tool["input"][0].get("accepts") or ()) or all(map(audio.resolve_media_binary, ("ffmpeg", "ffprobe"))):
        return
    try:
        got = audio.ensure_local_media_tools()
    except (OSError, RuntimeError) as no:   # no line, or another file than the one that was listed
        got = {"ok": False, "error": f"{type(no).__name__}: {no}", "fix": "Connect this computer to the internet and make the same call again, or install ffmpeg yourself."}
    if not got["ok"]:
        raise Refused(fault("file", "", "this command needs ffmpeg and ffprobe on this computer", got.get("error"), str(got.get("fix") or "Install ffmpeg.")))


def _stopped(slug: str, what: str, errors: list[dict], step: dict | None = None, **more) -> dict:
    return answer(f"{slug}: stopped, and {what}" if what.startswith("nothing") else f"{slug}: {what}",
                  step or nobody("Change what the error names, then make the call again."), errors=errors, state="stopped", **more)


def _no_key(name: str, tool: dict) -> Refused:
    """What a person does who has no key, wherever a tool finds that out."""
    return Refused(fault("key", name, "a paid model needs a key", None,
                         f"The person makes a key at {SETTINGS} and sets {name} themselves, in the shell or in {env.default_data_dir() / '.env'}. A key in the settings of a "
                         "plugin does not reach this command. Never ask for it in the chat. " +
                         (f"Without a key, leave --{WHERE} {SERVICE} out: this computer does it for nothing." if tool.get("here") and not engines.unfit(tool["here"]["set"]) else "There is no way without a key." if (tool.get("hosted") or {}).get("status") == "none" else f"Without a key, use the hosted server at {HOSTED}.")))


def _know(told: list[str]) -> str:
    """What a person has to know, beside the price, because what stands at the end gets lost."""
    return f"Before you say yes, know this: {' '.join(told)}" if told else ""


def _take(job: dict) -> int:
    """The number of a take. Two takes of one second have no other order."""
    return int(job["take"].rsplit("t", 1)[1])


def _step_of(job: dict) -> str:
    """The step that a job or a row of an Estimate belongs to, where a tool has steps."""
    return job["take"].rsplit("-t", 1)[0]


def _busy(job: dict) -> bool:
    """Whether the service turned a request away before it began, because it had too much to do. Nothing was charged."""
    return job["state"] == "refused" and not job["usd"] and str(job.get("error") or "").startswith("HTTP 429")


def module_of(name: str):
    """The module that does a tool's work on this computer. It is loaded when its tool is called, so a tool that is not
    released can be missing here together with its code."""
    if name not in WORK:
        WORK[name] = data.work_of(name)
    return WORK[name]


# --- one use -----------------------------------------------------------------------------------

class _Use:
    """One call for one input."""

    def __init__(self, ws: Workspace, tool: dict, args: dict, at: str | None = None, until: float = 0.0):
        self.ws, self.tool, self.slug, self.at, self.until = ws, tool, tool["slug"], at, until
        self.asked = {name: value for name, value in args.items() if name not in YES}   # as the person's command gave them
        self.approve, self.said = args.get("approve"), args.get("said")
        self.because = ""   # why a call that named no way is the paid one
        self.back, self.blind = {}, ""   # what the library says of the jobs that were turned away as busy, and why nobody knows it
        self.paid: list[str] = []   # the jobs that this call has started, where a tool has several steps
        self.options = {o["name"]: _spelled(args.get(o["name"], o.get("default")), o) for o in tool["options"]}
        if WHERE in self.options:
            self.options[WHERE] = COMPUTER if isinstance(self, _Free) else SERVICE
        self.work = module_of(tool["work"])
        self.slow = getattr(self.work, "SLOW", False)
        self.field, named = tool["input"][0], self.asked[tool["input"][0]["name"]]
        # An option left out counts as its default here: naming it changes nothing that is paid for.
        self.paid_for = {name: self.options[name] for name in tool["paid_options"]}
        self.link = self.field["type"] == "link"
        if self.link:
            self._heard_for(self._link(named))
        self.own = self._own()
        self.model = tool["models"]["first"]
        takes = (data.model(self.model).get("takes") or {}) if self.model else self._limits()
        if tool.get("steps"):   # a module can need what the model of another step takes, such as the voices of the one that speaks
            takes = {**takes, "steps": {step["id"]: data.model(step["model"]).get("takes") or {} for step in tool["steps"]}}
        if not self.link:
            self.source = self._source(named)
            blob = self._bytes(self.field["name"], takes)
            if hasattr(self.work, "settled"):   # beside a file, the module gets the person's other files in the place of their paths
                all_ = {**self.options, **self.own}
                self.paid_for = self._checked(named, self.work.settled, blob, all_, takes)
                self.options = {name: value for name, value in all_.items() if name not in self.own} | {name: self.options[name] for name in self.own}   # what it wrote back, such as the words of a script file
            elif self.own:
                self.paid_for = {**self.paid_for, "own": self._own_mark()}
            self.scope = self._scope(hashlib.sha256(blob).hexdigest())
            self._heard()
        if (self.approve is None) != (self.said is None):
            missing = "said" if self.said is None else "approve"
            raise Refused(fault("approval", missing, "a yes names its Estimate (`--approve`) and holds the person's own words (`--said`)",
                                None, "Give both, or neither to see the Estimate."))
        looks, blob = {**self._look(), **self.own}, None if self.link else self._as_taken(blob)   # where the file goes decides nothing of it
        self.taken = self._checked(named, self._found, named, takes) if self.link else self._checked(named, self._worked, "take", blob, looks, takes) if self.slow \
            else self._checked(named, self.work.take, blob, {**self.options, **self.own}, takes)
        if self.approve is not None and (open_ := self.taken.get("open")):   # something that only the person knows is still missing
            raise Refused(fault("shape", open_["field"], open_["rule"], None, open_["fix"]))
        if self.link:   # the result goes where the person works, under a name that the tool found
            self.source = Path.cwd() / (re.sub(r"[^\w\- ]+", "", self.taken["name"]).strip()[:60] or self.slug)
        self.target = self._target()
        self.input = f"{self.scope}/input.{self.taken['ending']}"
        # A tool may send its file in another dress than the one it keeps, such as a clip with a strip to spoil, or only a
        # part of it (`sends`), such as the sound of a clip.
        self.dress = getattr(self.work, "outgoing", None) if self.taken["kind"] == "clip" else None
        self.part = self.taken.get("sends")
        self.sent = f"{self.scope}/sent.{self.part['ending']}" if self.part else f"{self.scope}/sent.mp4" if self.dress else self.input

    def _limits(self) -> dict:
        """What the input may have at most, for a tool without a model."""
        return {}

    def _as_taken(self, blob: bytes) -> bytes | str:
        """The input as the module takes it."""
        return blob

    def _worked(self, what: str, *args) -> dict:
        try:
            return local_work.done(self.ws, self.scope, self.tool["work"], self.work, what, list(args), self.until)
        except local_work.Later:
            if (last := self._last()) and last["state"] in (*jobs.HELD, "done"):
                raise local_work.Later(f"It was paid for on {last['at']['reserved'][:10]}, and nothing is paid again") from None
            raise

    def _checked(self, named: str, do, *args):
        """What a module says of the input. An input that cannot be used becomes a refusal, with its question to the person."""
        try:
            return do(*args)
        except given.Unusable as no:
            if self.link and not no.field:   # a page that cannot be used is read again at the next call
                self._shared(named).unlink(missing_ok=True)
            refused = Refused(fault("shape" if no.field else "file", no.field or self.field["name"], no.rule,
                                    self.asked.get(no.field) if no.field else named if self.link else self.source.name, no.fix))
            refused.step = person(no.ask) if no.ask else None
            refused.kept = [str(self.ws.path(job["files"][0]["file"])) for job in self._all() if job["state"] == "done"] if hasattr(self, "scope") else []
            raise refused from None

    def _scope(self, what: str) -> str:
        return f"{FOLDER}/u_{files.digest({'tool': self.slug, 'input': what, 'options': self.paid_for})[:16]}"

    def _heard(self) -> None:
        """What the person said with this call, taken before anything else about it: where a yes to several steps stands, a
        refusal ends it, also when the rest of the call is wrong or another call holds the use."""
        if self.said is None or not hasattr(self, "scope"):
            return
        try:
            jobs.check_approval_said(self.said)
        except Refused:
            if why_not(self.said) != UNKNOWN:   # words that nobody here understood end nothing
                self.ws.path(self.scope, "yes.json").unlink(missing_ok=True)
            raise

    def _heard_for(self, link: str) -> None:
        """The same for a tool that takes a link. Which use is meant hangs on what stands behind the link, so a refusal ends
        every yes that was given for it."""
        try:
            if self.said is not None:
                jobs.check_approval_said(self.said)
        except Refused:
            for scope, mark in self._uses() if why_not(self.said) != UNKNOWN else ():
                if mark["link"] == link:
                    self.ws.path(scope, "yes.json").unlink(missing_ok=True)
            raise

    def _uses(self) -> list[tuple[str, dict]]:
        """Every use of this tool that was made from a link, with the link."""
        found = [(f"{FOLDER}/{path.parent.name}", self.ws.read_json(path)) for path in sorted(self.ws.path(FOLDER).glob("u_*/link.json"))]
        return [(scope, mark) for scope, mark in found if mark.get("tool") == self.slug]

    def _mark(self, link: str) -> dict:
        return {"link": link, **({"own": self._own_mark()} if self.own else {})}

    def _found(self, named: str, takes: dict) -> dict:
        """What the tool makes of a link, and with it the use that this call belongs to. What stands behind the link is read once
        and kept for a day. After that it is read anew, unless a yes names what was shown.

        A use that something was paid for comes before all of that, with the page that it was made from: a shop packs its
        photos anew, and changes its page, and none of it makes a paid film another one."""
        shared, link = self._shared(named), self._link(named)

        def use_of(blob: bytes) -> dict:
            taken = self.work.take(blob, self.options, takes)
            # Two calls that ask the service for the same are one use, however their options were written.
            self.paid_for = taken.get("paid", self.paid_for)
            self.scope = self._scope(link + (f" {self._own_mark()}" if self.own else ""))
            return taken

        for scope, mark in self._uses():
            kept = sorted(self.ws.path(scope).glob("input.*"))
            if mark == {"tool": self.slug, **self._mark(link)} and kept and self.ws.path(scope, "jobs").is_dir() \
                    and any(job["usd"] or job["state"] in (*jobs.HELD, "done") for job in jobs.records(self.ws, scope)):   # a try that failed for nothing holds no page
                try:
                    taken = use_of(kept[0].read_bytes())
                except given.Unusable:   # these options do not fit that page, so it is not this use
                    continue
                if self.scope == scope:
                    return taken
        if shared.is_file():
            fresh = time.time() - shared.stat().st_mtime < READ_S
            try:
                taken = use_of(shared.read_bytes())
            except given.Unusable:
                if fresh or self.approve is not None:
                    raise
                taken = None
            if taken and (fresh or self.approve is not None):
                return self._begun(taken, link)
        blob = self._opened(named)
        self.ws.write(shared, blob)
        return self._begun(use_of(blob), link)

    def _begun(self, taken: dict, link: str) -> dict:
        mark = self.ws.path(self.scope, "link.json")
        if not mark.is_file():
            self.ws.write_json(mark, {"tool": self.slug, **self._mark(link)})
        return taken

    def _bytes(self, field: str, takes: dict) -> bytes:
        with self.source.open("rb") as f:
            kind = "clip" if given.is_clip(f.read(32)) else "picture"
        most, has = ((takes.get("video") or {}).get("bytes") if kind == "clip" else None) or given.HEAVIEST, self.source.stat().st_size
        if has > most:   # looked at before the file is read, so that this computer keeps its memory
            raise Refused(fault("file", field, f"a {kind} has at most {jobs.size(most)}", jobs.size(has), "Give a shorter or smaller one."))
        return self.source.read_bytes()

    def _link(self, named: str) -> str:
        """The address as it counts: a mark for a place on the page changes nothing."""
        try:
            clean = network.wire_url(named)
            parts = urlsplit(clean)
            good = parts.scheme.lower() in ("http", "https") and parts.hostname and "." in parts.hostname and parts.username is None \
                and len(named) <= 2048 and not re.search(r"[\x00-\x1f\x7f]|\s\s", named.strip())
        except ValueError:
            good = False
        if not good:
            raise Refused(fault("shape", self.tool["input"][0]["name"], "this command takes the link of a page that anybody can open, starting with https://",
                                re.sub(r"//[^/@]*@", "//", named)[:200], "Give the address as the browser shows it, without a name or a password in it."))
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))

    def _opened(self, named: str) -> bytes:
        """What stands behind a link, now."""
        try:
            return self.work.look(self._link(named), self.own) if self.own else self.work.look(self._link(named))
        except given.Unusable as no:
            refused = Refused(fault("shape" if no.field else "file", no.field or self.tool["input"][0]["name"], no.rule,
                                    self.asked.get(no.field) if no.field else named, no.fix))
            if no.ask:   # there is another way, and it begins with the person. An option that it sets to None does not belong to it
                other = {o["name"]: None for o in self.tool["options"] if o["type"] in OWN} | (no.with_ or {})
                args = {name: value for name, value in {**self.asked, **other}.items() if value is not None}
                refused.step = {**person(no.ask), **({"command": self._line(args)} if no.with_ else {})}
            raise refused from None

    def _shared(self, named: str) -> Path:
        """Where what stands behind a link is kept for every use of this tool that names it."""
        what = {"tool": self.slug, **self._mark(self._link(named))}
        return self.ws.path(f"{FOLDER}/links/{files.digest(what)[:16]}.bin")

    def _own(self) -> dict[str, list[bytes]]:
        """What the person gives beside the main input, from this computer, by the name of its option: an option of the type `file`, or
        of `files` with a comma between two. The names of the files do not count, and their bytes do."""
        out = {}
        for option in self.tool["options"]:
            if option["type"] not in OWN or not (named := self.asked.get(option["name"])):
                continue
            whole = Path(named).expanduser()
            paths = [whole] if option["type"] == "file" or whole.is_file() else [Path(one.strip()).expanduser() for one in named.split(",") if one.strip()]
            for path in paths:
                if not path.is_file() or path.stat().st_size > OWN_MOST:
                    raise Refused(fault("file", option["name"], f"this is a file of at most {jobs.size(OWN_MOST)} on this computer", str(path),
                                        f"Give its path. The command looked for {path.absolute()}."))
            out[option["name"]] = [path.read_bytes() for path in paths]
            if hasattr(self.work, "beside") and option["type"] == "file":
                out |= {f"beside {name}": [blob] for name, blob in self._near(paths[0], self.work.beside(option["name"], out[option["name"]][0])).items()}
        return out

    @staticmethod
    def _near(path: Path, names: list[str]) -> dict[str, bytes]:
        """The files that belong to one of the person's, by the names that the module found in it, such as the pictures of a
        saved page. Only names count, and only its own folder and the one that a browser puts beside it."""
        out, left = {}, OWN_MOST
        for name in names:
            for folder in (*(path.with_name(f"{path.stem}{end}") for end in ("_files", "-Dateien", "_archivos", "_fichiers", "_file")), path.parent):
                there = folder / name
                if Path(name).name == name and name not in ("", ".", "..") and there.is_file() and not there.is_symlink() and there.stat().st_size <= left:
                    out[name] = there.read_bytes()
                    left -= len(out[name])
                    break
        return out

    def _own_mark(self) -> str:
        return files.digest({name: [hashlib.sha256(blob).hexdigest() for blob in blobs] for name, blobs in self.own.items()})

    def _source(self, named: str) -> Path:
        name = self.tool["input"][0]["name"]
        if named.startswith(("http://", "https://")):
            raise Refused(fault("file", name, "this command takes a file on this computer", named, "Save the file first, then give its path."))
        path = Path(named).expanduser().absolute()
        if not path.is_file():
            raise Refused(fault("file", name, "the input is a file that exists", named,
                                f"Give the path of the file. The command looked for {path}."))
        return path

    def _target(self) -> Path | None:
        """Where `--output` puts the file, checked before anything has a price. None when the command chooses."""
        named = self.asked.get("output")
        if named is None:
            return None
        path = Path(named).expanduser().absolute()
        if next(one for one in self.tool["options"] if one["name"] == "output")["type"] == "folder":   # a tool that gives several files
            if not path.is_dir() or not os.access(path, os.W_OK):
                raise Refused(fault("file", "output", "`--output` names a folder that exists and can be written to, because this command gives several files", named,
                                    "Make the folder first, or name another one."))
            return path
        gives = self.taken["gives"]
        if path.is_dir():
            raise Refused(fault("file", "output", "`--output` names the file, and not only its folder", named,
                                f"Add a name, such as {path / ('result.' + gives[0])}."))
        if path.suffix.lower().lstrip(".").replace("jpeg", "jpg") not in gives:
            raise Refused(fault("file", "output", f"the result is a {' or '.join(one.upper() for one in gives)} file", named,
                                f"Let the name end in {' or '.join('.' + one for one in gives)}."))
        if not path.parent.is_dir() or not os.access(path.parent, os.W_OK):
            raise Refused(fault("file", "output", "the folder of `--output` exists and can be written to", str(path.parent),
                                "Make the folder first, or name another one."))
        return path

    def _same_now(self, job: dict) -> bool:
        """Whether another use of this workspace is sending the same words at this moment: its answer is not there yet."""
        for path in self.ws.path(FOLDER).glob("u_*/jobs/j_*.json"):
            other = self.ws.read_json(path)
            if other["id"] != job["id"] and other["state"] == "sent" and other["model"] == job["model"] and other["prompt"] == job["prompt"] and workspace.age(other["at"]["sent"]) < 300:
                return True
        return False

    # --- the flow

    def run(self) -> dict:
        self._free()
        if first := self._first():
            return first
        if (missing := data.provider_missing_keys(data.model(self.model)["provider"])) and not self._last():
            raise self._keyless(missing[0])
        before = self._last()
        job, estimate, why = jobs.priced(self._step)
        new = bool(job) and self.approve is not None and ((before or {}).get("state") != "done" or before["id"] != job["id"])   # this call paid, or waited for it
        if job is None:
            return self._ask(estimate, why)
        job = self._wait(job, self.until)
        if job["state"] in jobs.OPEN:
            return answer(f"{self.slug}: it is paid and still being made. Nothing is paid again",
                          {**nobody("Make the same call again to go on waiting."), "command": self._line(self.asked)},
                          state="running", job=jobs.brief(job))
        if job["state"] == "uncertain":
            return self._unsure(job)
        if job["state"] != "done":
            return _stopped(self.slug, f"no file was made, and {self._charged(job)}", [self._ended(job)],
                            {**nobody("Make the same call without a yes to see a new Estimate."), "command": self._line(self.asked)},
                            job=jobs.brief(job))
        return self._deliver(job, new)

    def _line(self, args: dict, *more: str) -> str:
        return line(self.slug, args, *more, at=self.at)

    def _last(self) -> dict | None:
        return self._newest(self._all())

    @staticmethod
    def _pairs(tries: list[dict]) -> list[tuple[dict, dict]]:
        """Two files for one wish: a later try was ordered before anybody knew that a busy service had taken the earlier one all the
        same. Each pair is (the one that counts, the one too many), while both are made or in the making. The one that was known
        first counts, so what was let pass or handed over is never taken back. Tries of two wishes are no pair: between them a file
        was turned down, or the file that they start on was made again (`_wish`)."""
        made = {job["id"]: job for job in tries if job["state"] in (*jobs.HELD, "done")}
        out = []
        for job in made.values():
            for later in [made[id_] for id_ in (job.get("adopted") or {}).get("before", ()) if id_ in made and made[id_]["approval"].get("wish") == job["approval"].get("wish")]:
                first = (later.get("adopted") or {}).get("n", -1) < job["adopted"]["n"]   # one that was never lost sight of was known all along
                out.append((later, job) if first else (job, later))
        return out

    def _newest(self, tries: list[dict]) -> dict | None:
        """The try that counts: the last one, without those that are one too many. When the last ones came to nothing, the one right
        before them counts, if a busy service had taken it all the same. What lies before a file that was turned down never comes back."""
        spare = {extra["id"] for _, extra in self._pairs(tries)}
        order = sorted((job for job in tries if job["id"] not in spare), key=_take, reverse=True)
        made = next((job for job in order if job["state"] not in ("refused", "failed")), None)
        return made if made and made.get("adopted") and not self._wrong(made) else next(iter(order), None)

    def _part(self, job: dict) -> str:
        """What a job makes a part of. A tool with one step has one."""
        return ""

    def _wrong(self, job: dict) -> bool:
        return False

    def _all(self) -> list[dict]:
        return jobs.records(self.ws, self.scope) if self.ws.path(self.scope, "jobs").is_dir() else []

    def _call_back(self, live: jobs.Asking, pays: bool = True) -> None:
        """Before anything is heard or paid: look whether the service took a job all the same that it had turned away as busy. Such
        a job goes on where it was, so its work is fetched and never paid a second time. `blind` says why nothing may be
        paid now: nobody can see whether it did. The library is read while no lock is held. When nothing is left to pay
        (`pays` is false), a job that is found only now is one too many, and `_twice` says so."""
        self.blind = ""
        if live.looking:
            self.back = {}
        busy = [one for one in self._all() if _busy(one) and (pays or workspace.age(one["at"]["refused"]) < YES_S)]
        # What was begun a moment ago is not in the library yet. All are waited for before the first one is looked up.
        soon = max((SURE_S - workspace.age(one["at"]["refused"]) for one in busy if one["id"] not in self.back), default=0.0) if pays else 0.0
        if soon > 0:
            if time.monotonic() + soon >= self.until:
                self.blind = "The service was busy a moment ago, and it is not certain yet that it began nothing."
                return
            time.sleep(soon)
        for job in sorted(busy, key=lambda one: (one["at"]["sent"], _take(one)), reverse=True):   # the newest first: where only words tell them apart, what is found belongs to the last wish
            if job["id"] not in self.back:
                self.back[job["id"]] = self._taken_all_the_same(job)
            found, self.blind = self.back[job["id"]][0], self.back[job["id"]][1] or self.blind
            if not live.looking:
                tries = [one for one in self._all() if self._part(one) == self._part(job)]
                marks = {"n": sum(bool(one.get("adopted")) for one in tries), "before": [one["id"] for one in tries if _take(one) > _take(job)]}
                next((True for task in found if jobs.adopt(self.ws, job["id"], task, marks)), None)

    def _twice(self) -> list[str]:
        """What the person hears of work that the service had taken in spite of a busy answer, and that showed only after it was made again."""
        tries, found = self._all(), {}
        for part in dict.fromkeys(map(self._part, tries)):
            found |= {extra["id"]: extra for _, extra in self._pairs([job for job in tries if self._part(job) == part])}
        return [f"The service had said that it was busy, and it made {self._what(job)} all the same. That showed only after another one was ordered, so it was charged twice: "
                f"{jobs.dollars(_cost(job))} more. The one too many is creative {jobs.brief(job).get('creative_id')} in your library. Tell the service, because its answer was wrong."
                for job in found.values()] + [
                f"The service had said that it was busy, and it made {self._what(job)} all the same, for what you had asked before. That showed only after the new one was ordered. "
                f"It was charged too, {jobs.dollars(_cost(job))}, and it is creative {jobs.brief(job).get('creative_id')} in your library."
                for part in dict.fromkeys(map(self._part, tries)) for mine in [[job for job in tries if self._part(job) == part]] for job in mine
                if any(one["id"] in (job.get("adopted") or {}).get("before", ()) and one["approval"].get("wish") != job["approval"].get("wish") for one in mine) and job["state"] in (*jobs.HELD, "done") and job["id"] not in found and job["id"] != (self._newest(mine) or {}).get("id")]

    def _what(self, job: dict) -> str:
        return "the file"

    def _taken_all_the_same(self, job: dict) -> tuple[list[str], str]:
        """The tasks that came out of a job which was turned away as busy, or why nobody knows."""
        if (data.model(job["model"]) or {}).get("media_tool") or job["request"].get("media_tool"):
            return [], ""   # such as a transcript: it leaves nothing in the library, and it costs next to nothing
        if not (job.get("sent") or {}).get("files") and self._same_now(job):
            return [], "The very same request is being sent by another call right now, and the two cannot be told apart yet."
        look = getattr(data.adapter(data.model(job["model"])), "left_behind", None)
        if look is None:
            return [], "The service said that it was busy, and nobody can see whether it took the work all the same."
        try:
            return look(job["request"], job["at"]["sent"], job.get("quote"), job.get("sent")), ""
        except Exception as e:   # such as no line
            return [], f"The service said that it was busy, and it cannot be read now whether it took the work all the same ({str(e)[:200]})."

    def _step(self, live: jobs.Asking) -> tuple[dict | None, dict | None, str]:
        """The job that holds this use, or the Estimate that waits for a yes with why the last yes did not count."""
        with live.hold(self.ws, self.scope):
            last = self._last()
            if last and any(map(_busy, self._all())) and last["state"] not in jobs.HELD:
                self._call_back(live, pays=last["state"] != "done" or not self._there(last))
                last = self._last()
            if last and last["state"] == "done" and not self._there(last):
                last = {**last, "error": "Its file is gone or was changed since, so it has to be made again."}   # it goes on to a new price, and to a new yes
            if last and (last["state"] in jobs.HELD or last["state"] == "done" and self._there(last)):
                return last, None, ""
            estimate, sends = jobs.quote(self.ws, self.scope, self._wanted(last), live)
            before = "" if not last else f"{last['error']} " if last["state"] == "done" else f"The last try ended without a file: {last['error']} "
            if self.blind:   # not under any yes
                return None, estimate, f"{self.blind} So nothing is sent now. Make the same call again in a minute. "
            if self.approve is None:
                return None, estimate, before
            if self.approve != estimate["digest"]:
                return None, estimate, before + "The yes named another Estimate, so nothing was paid. "
            return jobs.pay(self.ws, self.scope, estimate, sends, {"estimate": self.approve, "said": self.said})[0], None, ""

    def _wanted(self, last: dict | None = None) -> list[dict]:
        """What this use asks the service for, with its files laid ready. The caller holds the use."""
        if not self.ws.path(self.input).is_file():
            self._lay(self.input, self.taken["blob"])
        there = self.ws.path(self.sent)
        if self.part and there.is_file() and files.sha256(there) != hashlib.sha256(self.part["blob"]).hexdigest():
            there.unlink()   # made by an older version, and not what the request now says
        if (self.part or self.dress) and not there.is_file():
            self._lay(self.sent, self.part["blob"] if self.part else self.dress(self.taken["blob"]))
        take = len(jobs.records(self.ws, self.scope)) + 1 if last else 1
        bound, facts = {"file": self.sent, "sha256": files.sha256(self.ws.path(self.sent)), "rights": "mine"}, self.taken.get("facts") or {}
        return [{"item": self.slug, "take": f"t{take}", "kind": self.tool["work"], "model": self.model,
                 "job": {"prompt": "", "take": take,
                         **({self.part["as"]: bound, **self.part["job"]} if self.part else {"video": bound} if self.taken["kind"] == "clip"
                            else {"pictures": [bound]}),
                         **({"mode": self.taken["mode"]} if self.taken.get("mode") else {}),
                         **({"target": facts["target"], "measured": {k: v for k, v in facts.items() if k != "target"}} if facts else {})},
                 "makes": f"{self.scope}/made/t{take}", **({"stopped": last} if last and last.get("price_now") else {})}]

    def _lay(self, rel: str, blob: bytes) -> None:
        """Write a file of this use. One that the work beside the call holds already takes no room a second time."""
        there = local_work.where(self.ws, self.scope, blob) if self.slow else None
        try:
            os.link(there, self.ws.path(rel))
        except (OSError, TypeError):   # it is not there, or the disk has no links
            self.ws.write(self.ws.path(rel), blob)

    def _wait(self, job: dict, until: float) -> dict:
        while job["state"] in jobs.OPEN:
            if time.monotonic() >= until:
                return job
            time.sleep(LOOK_S)
            job = jobs.find(self.ws, job["id"])
            if job["state"] in jobs.OPEN and workspace.age(job["at"]["reserved"]) > jobs.TAKE_UP_S and jobs.idle(self.ws, job["id"]):
                job = jobs.take_up(self.ws, job["id"])[0]   # its worker is gone, such as after the computer slept
        return job

    # --- the answers

    def _noted(self, note: str, rows: list[dict]) -> str:
        """What is said of the balance that pays. A tool of the command line alone sends nobody to the hosted server."""
        if (self.tool.get("hosted") or {}).get("status") == "none":
            for row in rows:
                note = note.replace(getattr(data.adapter(data.model(row["model"])), "HOSTED_SAID", ""), "")
        return note

    def _ask(self, estimate: dict, why: str) -> dict:
        (one,) = estimate["rows"]
        price = f"{jobs.price_said(one).replace(', ', ' (', 1)}, {jobs.dollars(one['usd'])})" if one.get("credits") is not None \
            else jobs.dollars(one["usd"])
        payer = data.adapter(data.model(one["model"])).payer_said(one["workspace"]) if one.get("workspace") else ""
        unsure = "" if one["basis"] == "live" else self._noted(estimate.get("note", ""), [one])   # it says why the price may still move, and who pays
        if one.get("snapshot") == "files":
            unsure = ("The price was worked out here, because no file leaves before a yes. If the service asks more once it has the file, "
                      f"nothing is paid and you are asked again. {payer}").strip()
        leaves = estimate["leaves"][0].get("sent") or {}
        sent = f"After a yes, {self.source.name} leaves this computer" + (
            f" as {leaves['as']}." if leaves.get("as", jobs.AS_IS) != jobs.AS_IS else f": {self.part['said']}." if self.part else ".")
        told = [*self._told(), *(self.taken.get("warnings") or [])]
        doubt = self.taken.get("doubt")   # a question that comes before the money: a yes to the price is no answer to it
        why = self.because + why
        step = person(" ".join(part for part in (doubt, f"{why}{self.tool['title']['en']}, {self.source.name}: {price}.", _know(told), *self._shown(), unsure or payer, sent,
                                                 "Shall this one be used all the same?" if doubt else "Go ahead?") if part))
        told = [*([doubt] if doubt else []), *told]
        yes = self._line(self.asked, "--approve", estimate["digest"], "--said", '"<the person\'s own words>"')
        return answer(f"{self.slug}: {why}the price is {price}. Nothing was paid and no file has left this computer"
                      + (TELL if told else ""),
                      {**step, "command": yes}, warnings=told, state="estimate", estimate=estimate, **self._planned())

    def _keyless(self, name: str) -> Refused:
        """No key, so nobody can be asked for the live price, and nothing here can be paid. The person hears the list price, what
        was measured on this computer before that, and what they need to go on."""
        no = _no_key(name, self.tool)
        no.told = [*self._told(), *(self.taken.get("warnings") or [])]
        no.price = self._list_price()
        said, know = no.price["said"], _know(no.told).replace("Before you say yes, know this:", "Know this first:")
        no.step = {**person(f"{self.because}{self.tool['title']['en']}, {self.source.name}: {said[0].lower()}{said[1:]}. {know} To go on, make a key at {SETTINGS} and put the line "
                            f"{name}=your_key into {env.default_data_dir() / '.env'}, and do not send it in the chat. Then I show you the live price, and nothing is paid before "
                            "you say yes to that.".replace("  ", " ")), "command": self._line(self.asked)}
        return no

    def _list_price(self) -> dict:
        """What the same request costs by the dated rates of this version, as a sentence and as data. Nobody is asked, and there is no
        digest, so no yes can pay it."""
        try:
            with self.ws.lease(self.scope):
                rows = jobs.quote(self.ws, self.scope, self._wanted(), keep=False)[0]["rows"]
            usd, credits, read = round(sum(row["usd"] for row in rows), 4), sum(row["credits"] for row in rows), sorted({str(row["price_read"]) for row in rows})
        except Exception:   # a price that hangs on something that only the service knows
            usd, credits, read = 0.0, 0, []
        if not usd:
            return {"said": "What it costs cannot be worked out here, because only the service can say it, and it answers with a key"}
        most = len(rows) > 1 or str(rows[0]["basis"]).endswith("upper_bound")
        return {"said": f"The list price of {' and '.join(read)} is {'at most ' if most else ''}⚡{credits:g} ({jobs.dollars(usd)})", "usd": usd, "credits": credits, "read": read, "at_most": most}

    def _shown(self) -> list[str]:
        """What the tool will make, in sentences for the person, where it says so before the price."""
        return self.taken.get("shown") or []

    def _planned(self) -> dict:
        """The same as data for the agent, with the files that the tool found, so that both can be looked at before the yes. Those in
        `looks` are only for that, and never leave this computer."""
        if "plan" not in self.taken:
            return {}
        found = [(f"{self.scope}/given/{name}", blob) for name, blob in {**(self.taken.get("looks") or {}), **(self.taken.get("files") or {})}.items()]
        for rel, blob in found:
            self._put_in(rel, blob)
        return {"plan": self.taken["plan"], "files": [str(self.ws.path(rel)) for rel, _ in found]}

    def _first(self) -> dict | None:
        """The answer of a tool that needs an idea before there is anything to pay for: the agent looks at what the tool found in the
        input, and writes the options that `idea` names. None when nothing is missing."""
        if not (idea := self.taken.get("idea")):
            return None
        left = " ".join(f"--{name.replace('_', '-')} {shlex.quote(value)}" for name, value in idea["with"].items() if name not in self.asked)
        return answer(f"{self.slug}: it looked at {self.source.name}. There is no price yet, because it does not know what to make. Nothing was paid and no file has left this computer",
                      {"who": "agent", "why": idea["why"], "command": f"{self._line(self.asked)} {left}".strip()}, state="look", **self._planned())

    def _put_in(self, rel: str, blob: bytes) -> None:
        """Keep a file of this use, as it is now."""
        path = self.ws.path(rel)
        if not path.is_file() or path.read_bytes() != blob:
            self.ws.write(path, blob)

    def _paid_said(self) -> str:
        return "nothing was paid by this call"

    def _told(self) -> list[str]:
        """What a person has to know of every result: with the price, and again with the file."""
        said = [(option.get("warns") or {}).get(self.options[option["name"]]) for option in self.tool["options"]]
        return [told for told in (self.tool["limits"].get("with_price"), *said) if told]

    def _charged(self, job: dict) -> str:
        if not job["usd"]:
            return "nothing was charged"
        quote = job.get("quote") or {}   # its credits belong to its own sum: the service may have charged less
        credits = quote.get("credits") if abs((quote.get("usd") or 0) - job["usd"]) < 0.005 else None
        return f"{f'⚡{credits:g}, ' if credits is not None else ''}{jobs.dollars(job['usd'])} was charged"

    def _ended(self, job: dict) -> dict:
        return fault("model", "", "the service made no file", job["error"],
                     "Make the call again without a yes. If it ends the same way, try another version of the file.")

    def _unsure(self, job: dict) -> dict:
        step = person(jobs.unsure(self.ws, job["id"]), tool="job", args={"action": "settle", "job": job["id"]}, fill=["accepted", "said"])
        return _stopped(self.slug, "nobody knows yet whether it was charged, so it is not sent again",
                        [fault("busy", "", "a request whose answer was lost waits for a person", job["error"],
                               "Ask the person to look, then settle the job.")], step, job=jobs.brief(job))

    def _answers(self, job: dict) -> bytes | dict[str, bytes]:
        """What the service made, as `finish` takes it."""
        return self.ws.path(job["files"][0]["file"]).read_bytes()

    def _there(self, job: dict) -> bool:
        """Whether the file of a finished job lies there as the service made it."""
        path = self.ws.path(job["files"][0]["file"])
        return path.is_file() and files.sha256(path) == job["files"][0]["sha256"]

    def _told_of(self) -> set[str]:
        """The jobs whose cost the person has heard together with the file."""
        path = self.ws.path(self.scope, "told.json")
        return set(self.ws.read_json(path)["jobs"]) if path.is_file() else set()

    def _deliver(self, job: dict, new: bool) -> dict:
        path = self.ws.path(self.scope, "told.json")
        if job["id"] not in self._told_of() and (path.is_file() or job.get("adopted") or not self._given()):   # no answer has named this sum yet, such as when the call that ordered it ran out of time
            new = True
            self.ws.write_json(self.ws.path(self.scope, "told.json"), {"version": 1, "jobs": sorted({job["id"], *self._told_of()})})
        made = self.ws.path(job["files"][0]["file"])
        paid = self._charged(job) if new else f"nothing was charged now, because it was paid for on {job['at']['reserved'][:10]}"
        try:
            ending = self.target.suffix.lower().lstrip(".").replace("jpeg", "jpg") if self.target and self.target.suffix and not self.target.is_dir() else self.taken["gives"][0]
            source, made_there = self.ws.path(self.input).read_bytes(), self._answers(job)
            # What `take` found out and `finish` needs, such as how many frames were sent, and the path of the person's file, for a command that names it.
            knows = {**(self.taken.get("knows") or {}), "source": str(self.source)}
            done = self._worked("finish", source, made_there, {**self._look(), **knows}, ending) if self.slow \
                else self.work.finish(source, made_there, {**self.options, **knows}, ending)
        except local_work.Later:
            return answer(f"{self.slug}: the service has made the file, and {paid}. This computer is still finishing it",
                          {**nobody("Make the same call again to go on waiting. It pays nothing."), "command": self._line(self.asked)}, state="running", job=jobs.brief(job))
        except given.Unusable as no:
            return _stopped(self.slug, f"the {getattr(self.work, 'MADE', 'file')} was made but cannot be used, and {paid}",
                            [fault("file", "", no.rule, str(made), no.fix)], files=[str(made)], job=jobs.brief(job))
        except Exception as e:
            return self._broke(job, made, paid, e)
        try:
            paths, warnings = self._put(done)
        except Refused as no:
            return _stopped(self.slug, f"the file is made and kept, but it was not handed over, and {paid}", no.errors, files=[str(made)], job=jobs.brief(job))
        except Exception as e:   # such as a full disk
            return self._broke(job, made, paid, e)
        also, warnings = self._more(done, paths, warnings)
        return answer(f"{self.slug}: done, {paid}. {' '.join(done['said'])}",
                      nobody(f"Open {paths[0]} and look at it before it is used."),
                      warnings=[*self._twice(), *self._told(), *done["warnings"], *warnings], files=[str(path) for path in paths], state="done", measured=done["measured"], also=also,
                      job=jobs.brief(job))

    def _more(self, done: dict, paths: list[Path], warnings: list[str]) -> tuple[list[dict], list[str]]:
        """What the same input gives for nothing, each with its command, and what is to be known of the files that lie there."""
        base = {name: value for name, value in self.asked.items() if name != "output"}
        # A command can name a file that this call has just made, such as @srt or @de.png.
        beside = {f"@{one.name[len(paths[0].stem) + 1:] if one.name.startswith(f'{paths[0].stem}.') else one.suffix[1:]}": str(one) for one in paths}
        # The last ones that lie beside the new file. Tests and other folders have older ones, and a list of them all helps nobody.
        if done.get("older") and (older := [one["path"] for one in self._given() if one["path"] not in beside.values() and Path(one["path"]).is_file()
                                            and Path(one["path"]).parent == paths[0].parent and Path(one["path"]).suffix == paths[0].suffix][-3:]):
            warnings = [f"This version is {paths[0]}. An earlier one still lies there, so do not publish that by mistake: {', '.join(older)}.", *warnings]
        return [{"what": more["what"], "costs": jobs.dollars(0), "command": self._line({**base, **{name: beside.get(value, value) for name, value in more["options"].items()}})}
                for more in done["also"]], warnings

    def _broke(self, job: dict, made: Path, paid: str, e: Exception) -> dict:
        """The paid file is there, and something on this computer stopped the rest. The person hears where it is and what it cost."""
        return _stopped(self.slug, f"the file was made and kept, but it could not be finished here, and {paid}",
                        [fault("internal", "", "a paid file is finished on this computer", f"{type(e).__name__}: {e}",
                               f"The file as the service made it is {made}. Make the same call again: it pays nothing.")],
                        files=[str(made)], job=jobs.brief(job))

    # --- the person's folder

    def _given(self) -> list[dict]:
        path = self.ws.path(self.scope, "use.json")
        return self.ws.read_json(path)["given"] if path.is_file() else []

    def _ours(self, path: Path) -> bool:
        """Whether this very call put the file there before, and nobody changed it since."""
        return any(one["path"] == str(path) and one["options"] == self._look() and path.is_file()
                   and files.sha256(path) == one["sha256"] for one in self._given())

    def _look(self) -> dict:
        """The options that decide how the finished file looks: all but where it goes, and where it was made."""
        return {name: value for name, value in self.options.items() if name not in ("output", WHERE)}

    def _beside(self, path: Path) -> list[Path]:
        """The file at this path and the ones that the tool gives with it, which take its name and have another ending."""
        return [path, *(path.with_suffix(f".{ending}") for ending in self.taken.get("beside") or ())]

    def _free(self) -> None:
        for path in self._beside(self.target) if self.target is not None else ():
            if not path.is_dir() and path.exists() and not self._ours(path):
                raise Refused(fault("file", "output", "a file that is there already is never replaced", str(path),
                                    "Name another file, or move the old one away."))

    def _claim(self, part: Path, path: Path) -> bool:
        """Give the finished file its name, unless another file has it: the system decides, so two calls at once or a
        file that was saved a moment ago cannot be written over."""
        if self._ours(path):
            os.replace(part, path)
            return True
        try:
            os.link(part, path)
        except FileExistsError:
            return files.sha256(path) == files.sha256(part)   # another call made the very same file a moment ago
        except OSError:   # a disk without links, such as a memory card
            try:
                with path.open("xb") as f, part.open("rb") as made:
                    shutil.copyfileobj(made, f, 1 << 20)
            except FileExistsError:
                return False
        return True

    def _put(self, done: dict) -> tuple[list[Path], list[str]]:
        """Write the finished file where the person works, with the ones that belong to it (`beside`), and remember them."""
        if "files" in done:
            return self._put_all(done)
        folder, warnings, path, names = self.source.parent, [], self.target, None
        if path is None:
            if not os.access(folder, os.W_OK):
                folder = self.ws.path(self.scope)
                warnings.append(f"The folder of {self.source.name} cannot be written to, so the result is in the Workspace.")
            stem = self.source.stem   # a name has at most 255 bytes, also with what is added to it here
            while len(stem.encode()) > 180:
                stem = stem[:-1]
            name = f"{stem.rstrip()}-{done['suffix']}"
            tried = (folder / f"{name}{f'-{n}' if n > 1 else ''}.{done['ending']}" for n in itertools.count(1))
            names = (one for one in tried if not any(more.exists() and not self._ours(more) for more in self._beside(one)[1:]))
            path = next(names)
        path = self._written(path, done["blob"], names)
        paths = [path, *(self._written(one, done["beside"][ending]) for ending, one in zip(self.taken.get("beside") or (), self._beside(path)[1:], strict=True)
                         if ending in done["beside"])]   # one that could not be made is left out
        with self.ws.lease(self.scope):
            kept = [one for one in self._given() if one["path"] not in map(str, paths)]
            self.ws.write_json(self.ws.path(self.scope, "use.json"), {"version": 1, "tool": self.slug, "input": self.source.name, "given": [
                *kept, *({"path": str(one), "sha256": files.sha256(one), "options": self._look(), "at": workspace.now()} for one in paths)]})
        return paths, warnings

    def _put_all(self, done: dict) -> tuple[list[Path], list[str]]:
        """Write the files of a tool that gives several (`files`, each with its own `suffix`, `ending` and `blob`), beside the
        original or into the folder of `--output`. They get one number together when any of their names is taken, so that
        nobody mixes two versions."""
        folder, warnings, several = self.target or self.source.parent, [], done["files"]
        if not os.access(folder, os.W_OK):
            folder = self.ws.path(self.scope)
            folder.mkdir(parents=True, exist_ok=True)
            warnings.append(f"The folder of {self.source.name} cannot be written to, so the result is in the Workspace.")
        stem = self.source.stem
        while len(stem.encode()) > 180:
            stem = stem[:-1]
        for n in itertools.count(1):
            paths = [folder / f"{stem.rstrip()}-{one['suffix']}{f'-{n}' if n > 1 else ''}.{one['ending']}" for one in several]
            if all(not path.exists() or self._ours(path) for path in paths):
                break
        paths = [self._written(path, one["blob"]) for path, one in zip(paths, several)]
        with self.ws.lease(self.scope):
            kept = [one for one in self._given() if one["path"] not in map(str, paths)]
            self.ws.write_json(self.ws.path(self.scope, "use.json"), {"version": 1, "tool": self.slug, "input": self.source.name, "given": [
                *kept, *({"path": str(one), "sha256": files.sha256(one), "options": self._look(), "at": workspace.now()} for one in paths)]})
        return paths, warnings

    def _written(self, path: Path, blob: bytes | Path, names: Iterator[Path] | None = None) -> Path:
        """Write one file under this name, or under the next of `names` when it is taken. One that lies in the use already is moved."""
        part = path.with_name(f".{path.name}.{workspace.token()}.part")
        try:
            shutil.move(blob, part) if isinstance(blob, Path) else part.write_bytes(blob)
            while not self._claim(part, path):
                if names is None:
                    raise Refused(fault("file", "output", "a file that is there already is never replaced", str(path),
                                        "Make the same call with another name in `--output`. It costs nothing more."))
                path = next(names)
        finally:
            part.unlink(missing_ok=True)
        return path


# --- a use that costs nothing ------------------------------------------------------------------------

class _Free(_Use):
    """One call for one input whose tool needs no model. Everything is done on this computer, so there is no key, no
    Estimate and no yes. Its `finish` gets no answer of a service."""

    def run(self) -> dict:
        try:
            source, look = self.taken["blob"], {**self._look(), **(self.taken.get("knows") or {})}
            ending = self.taken["gives"][0]
            done = self._worked("finish", source, b"", look, ending) if self.slow else self.work.finish(source, b"", look, ending)
        except given.Unusable as no:
            raise self._no(no) from None
        return self._hand(done)

    def _no(self, no: given.Unusable) -> Refused:
        return Refused(fault("shape" if no.field else "file", no.field or self.field["name"], no.rule, None if no.field else self.source.name, no.fix))

    def _hand(self, done: dict) -> dict:
        paths, warnings = self._put(done)
        if self.slow:   # it can be made again for nothing, so nothing of it is kept
            local_work.forget(self.ws, self.scope)
        also, warnings = self._more(done, paths, warnings)
        return answer(f"{self.slug}: done. It cost nothing, and no file left this computer. {' '.join(done['said'])}",
                      nobody(f"Open {'it' if len(paths) == 1 else 'each of them'} and look at it before it is used."),
                      warnings=[*self._told(), *(self.taken.get("warnings") or []), *done["warnings"], *warnings], files=[str(path) for path in paths], state="done",
                      measured=done["measured"], also=also)


class _Files(_Free):
    """The same for a module that works from the paths of the files (`PATHS`), so that a film of many gigabytes never lies in the
    memory of this computer. A file counts by its path, its size and the moment of its last change."""

    def _bytes(self, field: str, takes: dict) -> bytes:
        return self._mark_of(self.source)

    @staticmethod
    def _mark_of(path: Path) -> bytes:
        told = path.stat()
        return f"{path}\n{told.st_size}\n{told.st_mtime_ns}".encode()

    def _as_taken(self, blob: bytes) -> str:
        return str(self.source)

    def _own(self) -> dict[str, list[str]]:
        out = {}
        for option in self.tool["options"]:
            if option["type"] in OWN and (named := self.asked.get(option["name"])):
                whole = Path(named).expanduser()
                paths = [whole] if whole.is_file() else [Path(one.strip()).expanduser() for one in named.split(",") if one.strip()]
                for path in paths:
                    if not path.is_file():
                        raise Refused(fault("file", option["name"], "this is a file on this computer", str(path), f"Give its path. The command looked for {path.absolute()}."))
                out[option["name"]] = [str(path.absolute()) for path in paths]
        return out

    def _own_mark(self) -> str:
        return files.digest({name: [self._mark_of(Path(path)).decode() for path in paths] for name, paths in self.own.items()})

    def run(self) -> dict:
        self._free()
        ending = self.target.suffix.lower().lstrip(".").replace("jpeg", "jpg") if self.target else self.taken["gives"][0]
        # Two calls for one file with other options work side by side, so each has its own folder to clear
        made = self.ws.path(self.scope, "made-" + files.digest({"look": self._look(), "own": self._own_mark(), "ending": ending})[:16])
        # and the same call twice waits for its turn, since the first one moves the file away
        turn = self.ws.host.lease(f"{self.scope}/{made.name}", workspace.LEASE_S, wait=max(0.0, self.until - time.monotonic()))
        if turn is None:
            raise local_work.Later
        try:
            made.mkdir(parents=True, exist_ok=True)
            try:
                done = self._worked("finish", str(self.source), str(made), {**self._look(), **self.own}, ending)
                if not Path(done["path"]).is_file():   # it was handed over a moment ago, and the call that did it was stopped before it said so
                    local_work.forget(self.ws, self.scope)
                    made.mkdir(parents=True, exist_ok=True)
                    done = self._worked("finish", str(self.source), str(made), {**self._look(), **self.own}, ending)
            except given.Unusable as no:
                raise self._no(no) from None
            out = self._hand({**done, "blob": Path(done["path"])})
            shutil.rmtree(made, ignore_errors=True)
            return out
        finally:
            turn.release()


class _Here(_Free):
    """One call of a tool that has a paid way too, done on this computer by an open model: no key, no price and no file that
    leaves. What the model made is kept in the use, so another look costs no second wait. A call that names no way uses what was
    paid for before, because that is the person's already. On a computer that cannot run the model it goes on as the paid way,
    which shows a price and waits for a yes."""

    def __init__(self, ws: Workspace, tool: dict, args: dict, at: str | None = None, until: float = 0.0):
        self.paying, self.free_to_choose = paid_way(tool), args.get(WHERE) in (None, "auto")
        self.set = tool["here"]["set"]
        if args.get("said") is not None:
            raise Refused(fault("approval", "said", "the work on this computer has no price, so there is nothing to say yes to", None, f"Leave --said out, or name --{WHERE} {SERVICE} to see a price."))
        super().__init__(ws, {**tool, "paid_options": tool["here"]["options"]}, args, at, until)
        self.slow = True

    def _limits(self) -> dict:
        return data.model(self.paying["models"]["first"]).get("takes") or {}

    def _scope(self, what: str) -> str:
        if self.free_to_choose:
            if self._paid_before(what):
                raise _Paid
            if why := engines.unfit(self.set):
                raise _Paid(f"This computer cannot do it by itself, because {why}. So this is the paid way. ")
        elif why := engines.unfit(self.set):
            raise Refused(fault("shape", WHERE, f"this computer cannot do it, because {why}", COMPUTER, f"Use --{WHERE} {SERVICE}. It shows its price first and waits for a yes."))
        return f"{FOLDER}/u_{files.digest({'tool': self.slug, 'input': what, 'here': engines.mark(self.set), 'options': self.paid_for})[:16]}"

    def _paths(self) -> dict[str, str]:
        """The files that an option names, by their whole path, because the worker stands in another folder. What they hold counts too:
        a file that was changed since is not the one that an earlier call drew."""
        out = {}
        for option in self.tool["options"]:
            if option["type"] == "path" and option["name"] != "output" and (named := self.options.get(option["name"])):
                path = Path(named).expanduser().absolute()
                out |= {option["name"]: str(path), **({f"{option['name']} as it is": files.sha256(path)} if path.is_file() else {})}
        return out

    def _paid_before(self, what: str) -> bool:
        """Whether this very request was paid for, or is being made now."""
        options = {**self.options, WHERE: SERVICE}
        paid_for = {name: options[name] for name in self.paying["paid_options"]}
        try:
            if hasattr(self.work, "settled"):
                paid_for = self.work.settled(b"", options, {})
        except given.Unusable:   # such as no name for the subject: nothing was ever paid without one
            return False
        scope = f"{FOLDER}/u_{files.digest({'tool': self.slug, 'input': what, 'options': paid_for})[:16]}"
        return self.ws.path(scope, "jobs").is_dir() and any(job["state"] in (*jobs.HELD, "done") for job in jobs.records(self.ws, scope))

    def _worked(self, what: str, *args) -> dict:
        try:
            return super()._worked(what, *args)
        except local_work.Later:   # the first use fetches the model, and that is what takes long then
            raise local_work.Later(*filter(None, [engines.said(self.set)])) from None

    def run(self) -> dict:
        self._free()
        kept, taken = self.ws.path(self.scope, "here.bin"), self.taken
        look = {**self._look(), **self._paths(), WHERE: COMPUTER, **(taken.get("knows") or {}), "source": str(self.source)}
        ending = self.target.suffix.lower().lstrip(".").replace("jpeg", "jpg") if self.target else taken["gives"][0]
        try:
            if not kept.is_file():
                self.ws.write(kept, self._worked("here", self.part["blob"] if self.part else taken["blob"], self.paid_for)["blob"])
            done = self._worked("finish", taken["blob"], kept.read_bytes(), look, ending)
        except given.Unusable as no:
            raise self._no(no) from None
        out = self._hand(done)
        paid = self.paying["price"]
        line = self._line({**{name: value for name, value in self.asked.items() if name != "output"}, WHERE: SERVICE})
        return {**out, "warnings": [*([self.taken["doubt"]] if self.taken.get("doubt") else []), *out["warnings"]],
                "also": [*out["also"], {"what": paid["better"], "costs": "it shows the price first, and pays nothing before a yes", "command": line}]}


# --- a use that needs several paid requests -------------------------------------------------------

class _Several(_Use):
    """One call for one input whose tool has `steps`: each is a paid request, and a later one may need the file of an
    earlier one. One yes covers all of them up to its sum, and `core/jobs.py` still pays each on its own.

    The module of the tool says what a step asks for: `request(step, taken, options)` gives the job, where a file is
    `{"from": <an earlier step>}` or `{"input": <a name in taken["files"]>}`. With `"ready": <a name>` beside `from`, the module first
    makes the file ready on this computer (`ready(step, blob, options)`), the same bytes each time. Its `finish` gets the files by the id of their
    step. One that only led to a later step can be missing there, when it was deleted since. A step for which `request`
    gives None is not needed with these options. One that `may_fail` only looks at the work of the others, so the person gets
    the finished file without it. A module whose number of requests hangs on the options, such as one picture for each
    language, makes its steps itself from those of the data file: `steps(known, taken, options, done)`, where `done` are the ids of
    those that were made already.

    A step with a `look` stops the work once its file is made: the agent looks at it before anything after it is paid. The
    module says what to compare (`compare(step, taken, blob, options)`), and the agent's next call says one of two words:
    `good` goes on, and `again` has it made once more with what was wrong (`taken["again"]` for `request`). The Estimate holds
    the most tries that the yes covers. A word counts only for a file that an answer has shown and that is waiting now, so a word
    for one look never passes the next one. A `look` can wait for a step that only checks its file (`after`), such as the transcript
    of a voice, and `compare` finds what is made already in `taken["made"]`, by the id of its step. Steps whose `look` is `together` are all made first and looked at in one go: `good`
    is said of all that were shown, and `again` names the ones that are wrong by their number ("2: the lamp has two switches")."""

    given_up: frozenset[str] = frozenset()   # the steps that may fail and are not made now

    def __init__(self, ws: Workspace, tool: dict, args: dict, at: str | None = None, until: float = 0.0):
        look = next((step["look"] for step in tool["steps"] if step.get("look")), None)
        words = (look["word"], look["why"]) if look else ()
        self.word, self.why = (args.get(name) for name in words) if look else (None, None)
        self.looks, self.last_word, self.seen, self.ended, self.same = None, {}, {}, "", False
        super().__init__(ws, tool, {name: value for name, value in args.items() if name not in words}, at, until)   # what was said once is kept, so no command repeats it
        done = [_step_of(job) for job in self._all() if job["state"] == "done"]
        steps = self.work.steps(self.tool["steps"], self.taken, self.options, done) if hasattr(self.work, "steps") else self.tool["steps"]
        self.tool = {**self.tool, "steps": [step for step in steps if self.work.request(step["id"], self.taken, self.options) is not None]}
        if self.why is not None and (re.fullmatch(r"\s*<.*>\s*", self.why, re.S) or not re.search(r"\w{2}", self.why)):   # the open place of a printed command
            raise Refused(fault("shape", look["why"], f"--{look['why']} holds what you see on the file, in your own words", self.why,
                                f"Open the file and write a sentence instead of {self.why.strip() or 'the empty text'}."))
        if self.why and not self.word or self.word == "again" and not self.why or len(self.why or "") > 300:
            raise Refused(fault("shape", look["why"], f"--{look['why']} goes with --{look['word']}, `again` needs it, and it has at most 300 characters", None,
                                f"Say what is wrong: --{look['word']} again --{look['why']} \"...\""))

    def run(self) -> dict:
        self._free()
        if first := self._first():
            return first
        for step in self.tool["steps"]:
            if (missing := data.provider_missing_keys(data.model(step["model"])["provider"])) and not self._last():
                raise self._keyless(missing[0])
        while True:
            job, estimate, why = jobs.priced(self._step)
            if job is None:
                return self._ask(estimate, why)
            extra = self._may_fail(job) and not (_busy(job) and self.blind)   # that one is waited for: nobody can see what is in the making
            patience = EXTRA_S - workspace.age(job["at"]["reserved"]) if extra else 0.0
            job = self._wait(job, min(self.until, time.monotonic() + max(0.0, patience)) if extra else self.until)
            if extra and job["state"] != "done":
                if job["state"] in jobs.OPEN:
                    if patience > 0 and EXTRA_S > workspace.age(job["at"]["reserved"]):
                        kept = self._kept()
                        return answer(f"{self.slug}: {self._done_said()}{self._what(job)} is paid and still being made. Nothing is paid twice"
                                      + (f". Until then {kept[-1]} is the file as the service made it, not finished yet" if kept else ""),
                                      {**nobody(f"Make the same call again to go on. {self._what(job)} is waited for {EXTRA_S / 60:g} minutes at most, and then "
                                                f"{'it goes on' if any(not step.get('may_fail') for step in self._left()) else 'you get the finished file'} without it."), "command": self._line(self.asked)}, files=kept, state="running", job=jobs.brief(job))
                    self.given_up |= {_step_of(job)}
                continue   # the next look at the steps leaves it out
            if job["state"] in jobs.OPEN:
                return answer(f"{self.slug}: {self._done_said()}{self._what(job)} is paid and still being made. Nothing is paid twice",
                              {**nobody("Make the same call again to go on. It goes on with the steps that the yes covers."), "command": self._line(self.asked)},
                              state="running", job=jobs.brief(job))
            if _busy(job) and self._yes():   # it took nothing and began nothing, so the yes still stands
                if time.monotonic() + BUSY_S < self.until:
                    time.sleep(BUSY_S)
                    continue
                return answer(f"{self.slug}: {self._done_said()}" + (f"{self.blind} So {self._what(job)} is not sent again before that is known, and nothing was charged for it" if self.blind else
                              f"The service is busy now, so {self._what(job)} was not started and nothing was charged for it"),
                              {**nobody("Wait a minute, then make the same call again. It goes on under the same yes."), "command": self._line(self.asked)}, state="running", job=jobs.brief(job))
            if job["state"] == "uncertain":
                out = self._unsure(job)
                return {**out, "did": f"{out['did']}. {self._done_said()}{self._charged(job)} so far", "files": self._kept()}
            if job["state"] != "done":
                return _stopped(self.slug, f"{self._what(job)} was not made, and nothing after it was started. {self._charged(job)}", [self._ended(job)],
                                {**nobody("Make the same call without a yes to see an Estimate for the rest. What is made already is not paid again."),
                                 "command": self._line(self.asked)}, files=self._kept(), job=jobs.brief(job))
            if waits := self._waiting():
                return self._show(waits)
            if not self._left():
                return self._deliver(job, bool({one["id"] for one in self._all() if one["usd"]} - self._told_of()))

    # --- where it stands

    def _lasts(self) -> dict[str, dict]:
        """The last job of each step that has one."""
        tries: dict[str, list[dict]] = {}
        for job in self._all():
            tries.setdefault(_step_of(job), []).append(job)
        return {step: self._newest(mine) for step, mine in tries.items()}

    def _finished(self) -> dict[str, dict]:
        """The steps whose file is there as the service made it."""
        lasts = self._lasts()
        old = {step["id"] for step in self.tool["steps"] if step.get("may_fail") and self._stale(step, lasts.get(step["id"]), lasts) or self._outdated(step, lasts)}
        return {step: job for step, job in lasts.items() if job["state"] == "done" and step not in old and self._whole(job) and not self._wrong(job)}

    def _left(self) -> list[dict]:
        """The steps that are still to be made. The file of an earlier step may be gone once every step that needs it is made."""
        finished, lasts = self._finished(), self._lasts()
        steps = [step for step in self.tool["steps"] if not step.get("may_fail")]
        wanted = {step["id"] for step in steps} - {need for step in steps for need in step["needs"]}   # what nothing comes after
        for step in reversed(steps):
            if (lasts.get(step["id"]) or {}).get("state") != "done" or self._wrong(lasts[step["id"]]) or self._outdated(step, lasts):
                wanted.add(step["id"])
            if step["id"] in wanted and step["id"] not in finished:
                wanted |= set(step["needs"])
        left = {step["id"] for step in steps if step["id"] in wanted and step["id"] not in finished}
        for step in self.tool["steps"]:   # one that may fail looks at the files of others, so it looks again at each new one
            if step.get("may_fail") and step["id"] not in self.given_up:
                last = lasts.get(step["id"])
                if left & set(step["needs"]) or self._stale(step, last, lasts) or step["id"] not in finished and not self._over(last):
                    left.add(step["id"])
        return [step for step in self.tool["steps"] if step["id"] in left]

    @staticmethod
    def _stale(step: dict, job: dict | None, lasts: dict[str, dict]) -> bool:
        """Whether a job looked at another file than the one that its earlier step has made since."""
        made = [lasts[need]["files"][0]["sha256"] for need in step["needs"] if (lasts.get(need) or {}).get("state") == "done"]
        return bool(job) and any(sha not in [one["sha256"] for one in job["leaves"]] for sha in made)

    def _part(self, job: dict) -> str:
        return _step_of(job)

    def _wish(self, step: dict) -> str:
        """What a try is made for, as it stands when it is ordered: the files that it starts on, and how often the person has turned one
        of this step down. Two tries with the same words can be two wishes, such as a voice that is read again."""
        lasts = self._lasts()
        return files.digest({"from": {need: (lasts.get(need) or {}).get("id") for need in step["needs"]},
                             "turned_down": sorted(job["id"] for job in self._all() if _step_of(job) == step["id"] and self._wrong(job))})[:16]

    def _outdated(self, step: dict, lasts: dict[str, dict]) -> bool:
        """Whether a job that was found out late, because the service had taken it in spite of a busy answer, was made from a file
        that has been made again since. It is paid, and it is not what the person wants any more."""
        job = lasts.get(step["id"])
        if not job or not job.get("adopted") or not step["needs"]:
            return False
        before = {need: lasts.get(need) for need in step["needs"]}
        if any(one and (one["state"] != "done" or self._wrong(one)) for one in before.values()):
            return True
        made = {need: one for need, one in before.items() if one and self._whole(one)}
        if len(made) < len(step["needs"]):
            return False   # a file that is lost since says nothing
        asked, sent = self.work.request(step["id"], self._made(made), self.options), {one["sha256"] for one in job["leaves"]}
        for value in [one for value in asked.values() for one in (value if isinstance(value, list) else [value])]:
            if isinstance(value, dict) and value.get("from") in made:
                there = self.ws.path(made[value["from"]]["files"][0]["file"])
                if (hashlib.sha256(self.work.ready(value["from"], there.read_bytes(), self.options)).hexdigest() if "ready" in value else files.sha256(there)) not in sent:
                    return True
        return False

    def _may_fail(self, job: dict) -> bool:
        return any(step.get("may_fail") for step in self.tool["steps"] if step["id"] == _step_of(job))

    @staticmethod
    def _over(job: dict | None) -> bool:
        """Whether a job ended, and not with its file."""
        return bool(job) and job["state"] not in (*jobs.OPEN, "done")

    def _whole(self, job: dict) -> bool:
        return self._there(job)

    def _kept(self) -> list[str]:
        return [str(self.ws.path(job["files"][0]["file"])) for job in self._finished().values()]

    def _what(self, job: dict) -> str:
        return next((step["what"] for step in self.tool["steps"] if _step_of(job) == step["id"]), "a step that this tool no longer has")

    def _done_said(self) -> str:
        done = [step["what"] for step in self.tool["steps"] if step["id"] in self._finished()]
        return f"{' and '.join(done)} {'is' if len(done) == 1 else 'are'} made. " if done else ""

    def _under(self, whole: str) -> list[dict]:
        """The jobs that this yes has started."""
        return [job for job in self._all() if job["approval"].get("whole") == whole]

    def _yes(self) -> dict | None:
        """The person's yes to several steps, as long as it stands: it has started a step, none of them ended without a file,
        and it is younger than a day."""
        path = self.ws.path(self.scope, "yes.json")
        yes = self.ws.read_json(path) if path.is_file() else None
        if not yes or not 0 <= workspace.age(yes["at"]) <= YES_S or self.approve not in (None, yes["estimate"]):
            return None
        started = self._under(yes["estimate"])
        return yes if started and all(job["state"] not in ("failed", "refused") or _busy(job) or self._may_fail(job) for job in started) else None

    # --- the look at a file before the next step is paid

    def _said_of(self, job: dict) -> dict:
        """What was said of the file of a job: whether an answer has `shown` it, `said` good or again, and `because` of what."""
        if self.looks is None:
            path = self.ws.path(self.scope, "looks.json")
            kept = self.ws.read_json(path) if path.is_file() else {}
            self.looks, self.last_word = kept.get("jobs") or {}, kept.get("last") or {}
        return self.looks.get(job["id"]) or {}

    def _keep_looks(self) -> None:
        self.ws.write_json(self.ws.path(self.scope, "looks.json"), {"version": 1, "jobs": self.looks, **({"last": self.last_word} if self.last_word else {})})

    def _wrong(self, job: dict) -> bool:
        return any(step.get("look") for step in self.tool["steps"]) and self._said_of(job).get("said") == "again"

    def _hear(self, live: jobs.Asking) -> None:
        """Take the word of this call for the files that an answer has shown and that wait for it. The same call made again says
        nothing new: its word belonged to the file before."""
        self.looks = None
        if not self.word:
            return
        self.same, waiting = False, self._waiting()
        if self.word == "again" and (unknown := self._unknown()):   # what was made from it meanwhile would be paid for nothing
            self._reopen(unknown, live, f"You said “{self.why}”, and it cannot be seen yet whether the next step is being made from it already. Say it once more in a minute.")
            waiting = []
        elif not waiting and self.word == "again":
            self._too_late(live)
            waiting = []
        shown = [(step, job) for step, job in waiting if self._said_of(job).get("shown")]
        wrong = self._numbered(shown) if self.word == "again" and shown else {}
        for step, job in shown:
            because = wrong.get(step["id"]) if self.word == "again" else self.why
            before = [self._said_of(one).get("because") for one in self._all() if _step_of(one) == step["id"] and one["id"] != job["id"] and self._wrong(one)]
            if self.word == "again" and because in before:
                self.same = True   # nobody can tell a call that is made again from a fault that came again
                continue
            word = "again" if self.word == "again" and because else "good"
            doubt = self._compared(step, job).get("doubt")
            if word == "good" and doubt and not self.why:
                raise Refused(fault("shape", step["look"]["why"], doubt, None, f"Look there. If it is right all the same, say what it is: --{step['look']['word']} good "
                                    f"--{step['look']['why']} \"...\". If not, have it made again."))
            if word == "good" and doubt and self.word == "again":
                continue   # it stays open: nobody has said yet why it is right all the same
            self.looks[job["id"]] = {"shown": True, "said": word, **({"because": because} if because else {}), **({"doubt": doubt} if doubt else {})}
            self.last_word = {"word": self.word, "why": self.why, "steps": [one["id"] for one, _ in shown]}
        if not live.looking:
            if self.looks:
                self._keep_looks()
            self.word = None   # it is said once. A file that another call shows a moment later is not meant by it

    def _after(self, step: dict, lasts: dict[str, dict], finished: dict[str, dict]) -> dict | None:
        """The job that is paid and was made from the file of this step, or is being made from it."""
        for one in self.tool["steps"]:
            if step["id"] in one["needs"] and not one.get("look") and not one.get("may_fail") and not self._outdated(one, lasts) \
                    and ((lasts.get(one["id"]) or {}).get("state") in jobs.HELD or one["id"] in finished):
                return lasts[one["id"]]
        return None

    def _unknown(self) -> list[tuple[dict, dict]]:
        """The looked-at files with nothing paid after them, when something may be in the making from one of them that nobody can see
        now: the service said that it was busy with the next step, and its library cannot be read."""
        if not self.blind:
            return []
        lasts, finished = self._lasts(), self._finished()
        busy = {_step_of(job) for job in self._all() if _busy(job) and self.back.get(job["id"], ([], ""))[1]}
        open_ = [(step, lasts[step["id"]]) for step in self.tool["steps"] if self._looked(step) and step["id"] in finished and self._after(step, lasts, finished) is None]
        return open_ if any(step["id"] in one["needs"] and one["id"] in busy for step, _ in open_ for one in self.tool["steps"]) else []   # all of them, because the word can be about another one

    def _too_late(self, live: jobs.Asking) -> None:
        """Take an `again` for a file that was let pass before, as long as nothing after it is paid. Whoever says that something is
        wrong never gets the next step paid by it, not by this call and not by a plain one after it: when it is not clear what is
        meant, or when it is too late for that file, the others that were let pass wait for a word once more (`_reopen`).
        Only the same `again` as the last word is no new wish, because then the same call was made again."""
        self._said_of({"id": ""})   # reads what was said before
        if not self.looks or (self.last_word.get("word"), self.last_word.get("why")) == ("again", self.why):
            return
        lasts, finished = self._lasts(), self._finished()
        looked = [step for step in self.tool["steps"] if self._looked(step)]
        if not looked:
            return
        look = looked[0]["look"]
        paid = {step["id"]: job for step in looked if (job := self._after(step, lasts, finished))}
        passed = [(step, lasts[step["id"]]) for step in looked if step["id"] in finished and self._said_of(lasts[step["id"]]).get("said") == "good"]
        still, named = [(step, job) for step, job in passed if step["id"] not in paid], {number for number, _ in self._numbers()}
        number = lambda step: step["id"].rsplit("-", 1)[-1]   # noqa: E731

        def no(rule: str, fix: str) -> Refused:
            return Refused(fault("shape", look["word"], rule, "again", f"{fix} Nothing was paid by this call."))
        if self.last_word.get("word") == "again":   # nothing was let pass since. What is not made yet is made after the newer words
            wrong = [(step, lasts[step["id"]]) for step in looked if step["id"] in lasts and self._wrong(lasts[step["id"]])]
            meant = [(step, job) for step, job in still if number(step) in named or not named and len(looked) > 1]
            if meant or not wrong or any((lasts.get(step["id"]) or {}).get("state") in jobs.OPEN for step in looked):
                self._reopen(meant, live, keep=True)   # so it is shown together with the one that is being made
                raise no("the file that was wrong is being made again and was not shown yet", f"Make the call without --{look['word']} until it is shown, and say then what is wrong with it.")
            for id_, because in self._numbered(wrong).items():
                self.looks[lasts[id_]["id"]]["because"] = because
            self.last_word = {"word": "again", "why": self.why, "steps": [step["id"] for step, _ in wrong]}
            return
        if not still or named & {number(step) for step in looked if step["id"] in paid}:
            gone = [step["what"] for step in looked if step["id"] in paid and (not named or number(step) in named)]
            took = " The service had said that it was busy, and it took the work all the same." if any(one.get("adopted") for one in paid.values()) else ""
            rule = f"{' and '.join(gone) or 'this file'} cannot be made again once the next step is paid"
            self._reopen(still, live, f"You said “{self.why}”, and {rule}.{took}")
            if not still:
                self.last_word = {"word": "late", "why": self.why, "steps": []}   # it is heard after all when the next step comes to nothing
                if not live.looking:
                    self._keep_looks()
                raise no(rule + took, "Change an option that says what is made, such as the words or the picture. That is a new take with a new price.")
            return
        last = [(step, job) for step, job in still if step["id"] in (self.last_word.get("steps") or [])]
        several = any(step["look"].get("together") for step in looked)
        try:
            wrong = self._numbered(still if several or not last else last)
        except Refused:
            self._reopen(still, live, f"You said “{self.why}”, and it is not clear which file that is about.")
            return
        for id_, because in wrong.items():
            self.looks[lasts[id_]["id"]] = {"shown": True, "said": "again", "because": because}
        self.last_word = {"word": "again", "why": self.why, "steps": [step["id"] for step, _ in still]}

    def _not_too_late(self, live: jobs.Asking) -> None:
        """An `again` that came too late is heard after all when the next step was not made: the service had turned it away, or it failed."""
        self._said_of({"id": ""})
        if self.last_word.get("word") != "late":
            return
        lasts, finished = self._lasts(), self._finished()
        if open_ := [(step, lasts[step["id"]]) for step in self.tool["steps"] if self._looked(step) and step["id"] in finished and self._after(step, lasts, finished) is None
                     and self._said_of(lasts[step["id"]]).get("said") == "good"]:
            self._reopen(open_, live, f"You said “{self.last_word['why']}”, when the next step was ordered already. It was not made, so this can be made again now.")

    def _reopen(self, passed: list[tuple[dict, dict]], live: jobs.Asking, why: str = "", keep: bool = False) -> None:
        """Files that were let pass wait for a word again, because the person says that something is wrong, and `why` it was not
        done. That is kept, so no later call pays before there is one. With `keep` the last word stays what it was."""
        for _, job in passed:
            self.looks[job["id"]] = {"shown": True}
        if not keep:
            self.last_word = {"word": "asked", "why": why, "said": self.why or self.last_word.get("said") or self.last_word.get("why"), "steps": [step["id"] for step, _ in passed]}
        if passed and not live.looking:
            self._keep_looks()

    def _numbers(self) -> list[tuple[str, str]]:
        """The numbers of files in the words of this call, each with what is wrong there. A time such as 0:03 is none."""
        return re.findall(r"(?:^|\s/\s|[;,.]\s+)(\d{1,2})\s*:(?!\d\d\b)\s*(.+?)(?=(?:\s/\s|[;,.]\s+)\d{1,2}\s*:(?!\d\d\b)|$)", self.why.strip(), re.S)

    def _numbered(self, shown: list[tuple[dict, dict]]) -> dict[str, str]:
        """What is wrong with which file. One that was looked at alone needs no number, and the number of another file is never
        taken for it."""
        def number_of(step: dict) -> str:
            return step["id"].rsplit("-", 1)[-1]
        look, numbers = shown[0][0]["look"], {number_of(step): step["id"] for step, _ in shown}
        others = {number_of(step) for step in self.tool["steps"] if step.get("look")} - set(numbers)
        found = self._numbers()
        if len(shown) == 1 and not any(number in others for number, _ in found):
            alone = shown[0][0]["id"]
            return {alone: found[0][1].strip(" /;,") if len(found) == 1 and numbers.get(found[0][0]) == alone else self.why}
        if not found or any(number not in numbers for number, _ in found):
            raise Refused(fault("shape", look["why"], f"{len(shown)} files can be made again now, and it is not clear which of them is wrong" if len(shown) > 1 else
                                "only one file can be made again now, and the number is the one of another", self.why,
                                f"Begin with its number, which is one of {', '.join(sorted(numbers))}: --{look['why']} \"{sorted(numbers)[0]}: ...\". Give several with a slash and a space on both sides between them. Nothing was paid by this call."))
        return {numbers[number]: what.strip(" /;,") for number, what in found}

    def _waiting(self) -> list[tuple[dict, dict]]:
        """The steps whose files are made and have to be looked at now, with their jobs: one, or all of those that are looked at
        `together` once the last of them is made."""
        lasts, left, finished = self._lasts(), self._left(), self._finished()
        left_ids = {step["id"] for step in left}
        waits = [(step, lasts[step["id"]]) for step in self.tool["steps"] if self._looked(step) and step["id"] not in left_ids and any(step["id"] in one["needs"] for one in left)
                 and self._said_of(lasts[step["id"]]).get("said") != "good" and self._after(step, lasts, finished) is None]
        if waits and waits[0][0]["look"].get("after") in left_ids:   # what checks this file comes first, so that both are looked at in one go
            return []
        if waits and waits[0][0]["look"].get("together"):
            return [] if any(step.get("look") for step in left) else waits
        return waits[:1]

    def _above(self, yes: dict) -> bool:
        """Whether what is left costs more than the yes still covers, by the rates of this computer: a file that is made can be
        longer than anybody could know when the yes was given."""
        try:
            finished = self._finished()
            rest = jobs.quote(self.ws, self.scope, [self._ask_of(step, finished) for step in self._left()], keep=False)[0]["total_usd"]
        except Refused:
            return False
        return sum(map(_cost, self._under(yes["estimate"]))) + rest > yes["ceiling_usd"] + 1e-6

    def _made(self, finished: dict[str, dict]) -> dict:
        """What `take` found, with the files that are made already, by the id of their step."""
        return {**self.taken, "made": {step: self.ws.path(job["files"][0]["file"]).read_bytes() for step, job in finished.items()}}

    def _compared(self, step: dict, job: dict) -> dict:
        if job["id"] not in self.seen:
            self.seen[job["id"]] = self.work.compare(step["id"], self._made(self._finished()), self.ws.path(job["files"][0]["file"]).read_bytes(), self.options)
        return self.seen[job["id"]]

    def _show(self, waits: list[tuple[dict, dict]]) -> dict:
        """Stop, and give the agent the files with what they have to be compared with. This is no question about money."""
        with self.ws.lease(self.scope):
            self.looks = None
            for _, job in waits:
                self._said_of(job)
                self.looks[job["id"]] = {**self.looks.get(job["id"], {}), "shown": True}
            self._keep_looks()
        look, last, sees = waits[0][0]["look"], waits[-1][1], [self._compared(step, job) for step, job in waits]
        whole, stands, more, none = last["approval"].get("whole"), self._yes(), [], []
        for step, _ in waits:
            tries = sum(_step_of(one) == step["id"] and not _busy(one) for one in self._under(whole)) if stands else look["most"]
            (more if tries < look["most"] else none).append(step["what"])
        rest = " and ".join(names := [one["what"] for one in self._left()]) + (" is" if len(names) == 1 else " are")
        left = " ".join([*([f"The yes covers one more try at {' and at '.join(more)}."] if more else []),
                         *([f"The yes covers no other try at {' or at '.join(none)}. If it is wrong again, do not go on: tell the person what is wrong. `again` then shows them a new price."] if none else [])])
        doubts, several = [see["doubt"] for see in sees if see.get("doubt")], len(waits) > 1
        why = f"--{look['why']} \"<what is there>\"" if doubts else ""
        goes = "shows the price of what is left, because no yes stands any more" if not stands else "shows a new price first, because what is left costs more than the yes" \
            if self._above(stands) else "goes on under the same yes"
        asked = [f"{self.last_word['why']} Nothing was paid. Say which one it is and what is wrong there, or that all of them are right after all."] \
            if self.last_word.get("word") == "asked" and self.last_word.get("why") else []
        same = [f"--{look['why']} says the same as for the one before, so nothing was made again. When the same fault is on this one too, say what you see on it in other words."] if self.same else []
        wrong = '"<number>: <what is wrong on it> / <number>: <...>"' if several else '"<what is wrong on this one>"'
        files_ = [*dict.fromkeys(str(self.ws.path(self.scope, "given", name)) for see in sees for name in see["beside"]), *(str(self.ws.path(job["files"][0]["file"])) for _, job in waits)]
        made = " and ".join(step["what"] for step, _ in waits)
        looks = "the person has seen or heard" if look.get("person") else "you have looked at"
        return answer(f"{self.slug}: {made} {'are' if several else 'is'} made, and the work stops here until {looks} {'them' if several else 'it'}. {self._charged(last)} so far, and {rest} not paid yet",
                      {"who": "agent", "why": " ".join(part for part in (*asked, *doubts, *(see["ask"] for see in sees),
                                                                         f"All of it right: run `command`, and it {goes}. Something wrong: run `again` with what is wrong"
                                                                         f"{', and the ones that you do not name count as right' if several else ''}. {left}") if part),
                       "command": " ".join(part for part in (self._line(self.asked, f"--{look['word']}", "good"), why) if part),
                       "again": self._line(self.asked, f"--{look['word']}", "again", f"--{look['why']}", wrong)},
                      warnings=[*asked, *doubts, *same], files=files_, state="look", job=jobs.brief(last))

    # --- the flow

    def _plan(self, step: dict) -> str:
        """The mark of what a step asks for: its model, its words and the files of the person that it takes."""
        job = self.work.request(step["id"], self.taken, self.options)
        given_ = {name: hashlib.sha256(blob).hexdigest() for name, blob in (self.taken.get("files") or {}).items()}
        return files.digest({"step": step, "job": job, "files": given_})

    def _tries(self, step: dict) -> int:
        """How often one yes makes this step at most: once, or as often as its `look` says. One that checks the file of such a step
        checks each of them."""
        checked = next((one for one in self.tool["steps"] if (one.get("look") or {}).get("after") == step["id"] and self._looked(one)), step)
        return checked["look"]["most"] if self._looked(checked) else 1

    def _looked(self, step: dict) -> bool:
        """Whether the work stops at the file of this step. When nothing is paid after it, there is nothing to stop for."""
        return bool(step.get("look")) and any(step["id"] in one["needs"] for one in self.tool["steps"] if not one.get("may_fail"))

    def _ask_of(self, step: dict, finished: dict[str, dict], more: int = 0) -> dict:
        """What a step asks for. While a file of an earlier step is missing, it holds its `plan` and no prompt: it has a price, and
        cannot be paid. The same holds for one `more` try, because nobody knows yet what would be wrong with the one before."""
        mine = [one for one in self._all() if _step_of(one) == step["id"]]
        last, take = max(mine, key=_take, default=None), 1 + len(mine) + more
        wrong = max((one for one in mine if self._wrong(one)), key=_take, default=None)
        taken = {**self._made(finished), **({"again": self._said_of(wrong)["because"]} if wrong and not more else {})}
        job = self.work.request(step["id"], taken, self.options)
        waits = more > 0 and self.work.request(step["id"], {**taken, "again": "-"}, self.options) != job   # another reading of the same words has its price now

        def bound(value):
            nonlocal waits
            if isinstance(value, list):
                return [bound(one) for one in value]
            if not isinstance(value, dict) or not {"from", "input"} & set(value):
                return value
            if "input" in value:
                rel, blob = f"{self.scope}/given/{value['input']}", self.taken["files"][value["input"]]
                self._put_in(rel, blob)
                return {"file": rel, "sha256": hashlib.sha256(blob).hexdigest(), "rights": "mine"}
            if value["from"] not in step["needs"]:
                raise ValueError(f"step {step['id']} takes a file of {value['from']}, which it does not name in `needs`")
            if value["from"] not in finished:
                waits = True
                return None
            if "ready" in value:
                rel, blob = f"{self.scope}/given/{value['ready']}", self.work.ready(value["from"], self.ws.path(finished[value["from"]]["files"][0]["file"]).read_bytes(), self.options)
                self._put_in(rel, blob)
                return {"file": rel, "sha256": hashlib.sha256(blob).hexdigest(), "rights": "mine"}
            return {**{key: finished[value["from"]]["files"][0][key] for key in ("file", "sha256")}, "rights": "mine"}

        ready = {name: bound(value) for name, value in job.items()}
        marks = {"take": take, "step": step["id"]}
        ask = {"item": self.slug, "take": f"{step['id']}-t{take}", "kind": step["does"], "model": step["model"],
               "makes": f"{self.scope}/made/{step['id']}-t{take}", **({"stopped": last} if last and last.get("price_now") else {})}
        if waits:
            kept = {name: [one for one in value if one is not None] if isinstance(value, list) else value for name, value in ready.items()}
            to_come = sum(one is None for value in ready.values() if isinstance(value, list) for one in value)   # each picture that goes in is paid for too
            return {**ask, "job": {**{name: value for name, value in kept.items() if value not in (None, [])}, "prompt": None, **marks, **({"pending_pictures": to_come} if to_come else {})}, "plan": job}
        return {**ask, "job": {**ready, **marks}}

    def _step(self, live: jobs.Asking) -> tuple[dict | None, dict | None, str]:
        """The job to wait for next, or the Estimate for all that is left, with why the last yes does not cover it."""
        with live.hold(self.ws, self.scope):
            lasts = self._lasts()   # one that may fail and runs for too long holds nothing up any more, also not a word
            self.given_up |= {step["id"] for step in self.tool["steps"] if step.get("may_fail") and (job := lasts.get(step["id"])) and job["state"] in jobs.OPEN
                              and workspace.age(job["at"]["reserved"]) > EXTRA_S}
            self._call_back(live, pays=any(not step.get("may_fail") for step in self._left()))
            self._hear(live)
            self._not_too_late(live)
            lasts, finished = self._lasts(), self._finished()
            for step in self.tool["steps"]:
                if (last := lasts.get(step["id"])) and last["state"] in jobs.HELD and not self._outdated(step, lasts) and not (step.get("may_fail") and (
                        step["id"] in self.given_up or self._over(last) or self._stale(step, last, lasts))):
                    return last, None, ""
            todo = self._left()
            if not todo:
                return self._main(finished), None, ""
            if waits := self._waiting():
                return waits[-1][1], None, ""
            self._put_in(self.input, self.taken["blob"])
            why, last = "", lasts.get(todo[0]["id"])
            if yes := self._yes():
                if self.blind:   # the yes stands, and waits with it
                    return max((job for job in self._all() if _busy(job)), key=lambda job: job["at"]["reserved"]), None, ""
                job, why = self._pay(todo[0], finished, yes, live)
                if job:
                    return job, None, ""
            if all(step.get("may_fail") for step in todo):   # what is left only looks at the file, and no yes reaches it: the file is there
                self.given_up |= {step["id"] for step in todo}
                return self._main(finished), None, ""
            if not yes and self.ended:   # this very call ended the yes, and is run again because a price was still to be read
                why = self.ended
            elif not yes and last:
                why = f"The service had said that it was busy, and it made {self._what(last)} all the same, from the file before. " if self._outdated(todo[0], lasts) else \
                    f"The last try of {self._what(last)} ended without a file: {last['error']} " if last["state"] != "done" else \
                    f"You said what is wrong with {self._what(last)}, and no yes covers another try. " if self._wrong(last) else \
                    f"The file of {self._what(last)} is gone or was changed, so it has to be made again. "
            estimate, _ = jobs.quote(self.ws, self.scope, self._wanted(), live)
            self.ws.path(self.scope, "yes.json").unlink(missing_ok=True)   # what the person is asked now is all that counts
            if self.blind:
                why = f"{self.blind} Nothing is sent before that is known, also not after a yes. "
            if self.approve is None:
                return None, estimate, why
            if self.approve != estimate["digest"]:
                return None, estimate, why + ("" if self.paid else "The yes named another Estimate. ")
            if self.blind:   # not under a new yes either
                return None, estimate, why
            jobs.check_approval_said(self.said, estimate)   # its steps are paid one by one below, and the words are about their sum
            yes = {"estimate": estimate["digest"], "ceiling_usd": estimate["total_usd"], "said": self.said, "how": "told", "by": self.ws.who()["user"],
                   "at": workspace.now(), "plans": {step["id"]: self._plan(step) for step in todo}, "payers": _payers(estimate)}
            job, why = self._pay(todo[0], finished, yes, live, new=True)
            return (job, None, "") if job else (None, estimate, why)

    def _wanted(self, last: dict | None = None) -> list[dict]:
        finished = self._finished()
        return [self._ask_of(step, finished, more) for step in self._left() for more in range(self._tries(step))]

    def _main(self, finished: dict[str, dict]) -> dict:
        """The job of the last step that makes what the person gets. Steps that do not need each other can be paid under several
        yeses, so there it is the one that was paid last: the answer says what the last yes has cost. A file of an earlier step
        that was lost since is not needed any more."""
        made = [finished[step["id"]] for step in self.tool["steps"] if not step.get("may_fail") and step["id"] in finished]
        return max(made, key=lambda job: job["at"]["reserved"]) if hasattr(self.work, "steps") else made[-1]

    def _pay(self, step: dict, finished: dict[str, dict], yes: dict, live: jobs.Asking, new: bool = False) -> tuple[dict | None, str]:
        """Pay one step under a yes to several, or end that yes and say why it does not reach. Only the person's own yes to
        an Estimate that says so pays at a price that could not be read, so a step that comes later never does."""
        estimate, sends = jobs.quote(self.ws, self.scope, [self._ask_of(step, finished)], live)
        started = self._under(yes["estimate"])
        spent = sum(_cost(job) for job in started)   # what may have been charged counts, so that the sum of the yes holds
        no = ""
        mine = sorted((job for job in started if _step_of(job) == step["id"] and not _busy(job)), key=_take)
        late = next((job for job in self._all() if _step_of(job) == step["id"] and self._outdated(step, {**self._lasts(), step["id"]: job})), None)
        if late and late in started:
            no = f"The service had said that it was busy, and it made {step['what']} all the same, from the file before. That one is paid, and another one is not in the yes."
        elif mine and self._wrong(mine[-1]) and len(mine) >= (most := self._tries(step)):
            no = f"The yes covers {'one try' if most == 1 else f'{most} tries'} at {step['what']}, and {'it is' if most == 1 else 'they are'} made."
        elif mine and not self._wrong(mine[-1]) and not (len(mine) < self._tries(step) and self._stale(step, mine[-1], self._lasts())):
            no = f"Its file is gone or was changed, and a yes pays each step once. {step['what']} has to be made again."
        elif yes["plans"].get(step["id"]) != self._plan(step):
            no = f"What {step['what']} asks for is no longer what the yes was given to."
        elif spent + estimate["total_usd"] > yes["ceiling_usd"] + 1e-6:
            no = (f"{jobs.dollars(spent)} of the {jobs.dollars(yes['ceiling_usd'])} from the last yes are paid or held, and {step['what']} now costs "
                  f"{jobs.dollars(estimate['total_usd'])}. That is above the yes.")
        elif not new and jobs.unread(estimate):
            no = f"The live price of {step['what']} cannot be read now, and the yes does not cover a price that nobody knows."
        elif not new and any(yes["payers"].get(provider) != who for provider, who in _payers(estimate).items()):
            no = "Another workspace would pay now than the one that the yes named."
        path = self.ws.path(self.scope, "yes.json")
        if no:
            path.unlink(missing_ok=True)
            self.ended = f"{no} So it was not started. "
            return None, self.ended
        if new:   # a yes that stands is not written again: a refusal may have ended it a moment ago
            self.ws.write_json(path, yes)
        elif not path.is_file():
            return None, "The person ended the yes. "
        job = jobs.pay(self.ws, self.scope, estimate, sends, {**{name: yes[name] for name in ("ceiling_usd", "said", "how", "by")}, "at": workspace.now(), "wish": self._wish(step),
                                                              "estimate": estimate["digest"], "whole": yes["estimate"], "yes_at": yes["at"]})[0]
        self.paid.append(job["id"])
        return job, ""

    # --- the answers

    def _ask(self, estimate: dict, why: str) -> dict:
        def sum_of(rows: list[dict]) -> str:
            credits = sum(row.get("credits") or 0 for row in rows)
            return f"⚡{credits:g}" if all(row.get("credits") is not None for row in rows) else jobs.dollars(sum(row["usd"] for row in rows))
        names, rows, all_ = {step["id"]: step["what"] for step in self.tool["steps"]}, estimate["rows"], sum_of(estimate["rows"])
        price = f"at most {all_}" + (f" ({jobs.dollars(estimate['total_usd'])})" if all_.startswith("⚡") else "")
        many = len({row["provider"] for row in rows}) > 1
        count, spare = len({_step_of(row) for row in rows}), [n for n, row in enumerate(rows) if n and _step_of(row) == _step_of(rows[n - 1])]
        parts = ", ".join(f"{'once more if it comes out wrong' if n in spare else names[_step_of(row)]} {sum_of([row])}{' at ' + row['provider'] + ' (' + jobs.dollars(row['usd']) + ')' if many else ''}"
                          for n, row in enumerate(rows))
        seen = list(dict.fromkeys(_step_of(rows[n]) for n in spare))
        looked = "After the first pictures the work stops, and I look at all of them before anything else is paid. For each one that is right, the other try is neither made nor paid. " \
            if len(seen) > 1 and any((step.get("look") or {}).get("together") for step in self.tool["steps"]) else \
            "".join(f"After {names[one]} the work stops, and I look at it before anything else is paid. When it is right, the other try is neither made nor paid. " for one in seen)
        if spare and not many:
            looked += f"When every first try is right, the whole costs {sum_of([row for n, row in enumerate(rows) if n not in spare])}. "
        told, made = [*self._told(), *(self.taken.get("warnings") or [])], self._done_said()
        before = [job["usd"] for job in self._all() if job["usd"] and job["id"] not in self.paid]
        if before:
            made += f"{jobs.dollars(sum(before))} of an earlier yes is paid for it already, and the new price comes on top. "
        leaves = list(dict.fromkeys(f"{one['file'].rsplit('/', 1)[1]} goes to {one['to']}" for one in estimate["leaves"] if "/given/" in one["file"]))
        sent = f"After a yes, {' and '.join(leaves)}. " if leaves else ""
        paid = self._paid_said()
        extra = [names[_step_of(row)] for row in rows if self._may_fail(row)]
        fails = f"When {extra[0]} cannot be made, you get the rest all the same." if extra else "A step that fails ends the work, and you hear what was paid."
        why = self.because + why
        doubt, stepped = self.taken.get("doubt"), [{**row, "item": names[_step_of(row)]} for row in rows]   # which price is live is said of each step
        estimate = {**estimate, "note": jobs.note(stepped)}   # there every step has the name of the tool
        begins = f"{why}{made}{paid + '. ' if self.paid else ''}{self.tool['title']['en']}, {self.source.name}: {price}"
        if short := self.work.short(self._made(self._finished())) if hasattr(self.work, "short") else self.taken.get("short"):   # the tool says in few words what it makes (`makes`) and what leaves (`leaves`), and so does the runner
            parts_ = [f"{begins} {short['makes']}", _know(told), self._payer_in_doubt(rows, stepped), short["leaves"]]
        else:
            parts_ = [f"{begins} for {'one step' if count == 1 else f'{count} steps'}: {parts}.", _know(told), *self._shown(), self._noted(jobs.note(stepped), rows), jobs.told_already(stepped).strip(),
                      f"{sent}{looked}{'What one step makes goes on to the next. ' if any(step['needs'] for step in self.tool['steps']) else ''}One yes covers them all, and no step is started that would go above this sum. {fails}"]
        step = person(" ".join(part for part in (doubt, *parts_, "Go ahead?") if part))
        told = [*([doubt] if doubt else []), *told]
        more = (self.taken.get("open") or {}).get("with", {})
        yes = self._line({**self.asked, **more}, "--approve", estimate["digest"], "--said", '"<the person\'s own words>"')
        return answer(f"{self.slug}: {why}{made}the price is {price}. {paid[0].upper()}{paid[1:]}{TELL if told else ''}",
                      {**step, "command": yes}, warnings=told, state="estimate", estimate=estimate, **self._planned())

    def _payer_in_doubt(self, rows: list[dict], stepped: list[dict]) -> str:
        """What a short question still has to say of the money: a price that nobody could read, and a key that could pay from
        more than one workspace. That the sum is the most stands beside it already."""
        if any(row.get("snapshot") not in (None, "files") for row in rows):
            return jobs.note(stepped)
        payers = [(row["model"], row["workspace"]) for row in rows if row.get("workspace")]
        return next((data.adapter(data.model(model)).payer_said(who) for model, who in payers if who.get("or") or who.get("unsure") or not who.get("id")), "")

    def _paid_said(self) -> str:
        mine = [job for job in self._all() if job["id"] in self.paid]
        if not mine:
            return "nothing was paid by this call"
        return f"{jobs.dollars(sum(map(_cost, mine)))} was paid by this call, for {' and '.join(map(self._what, mine))}"

    def _charged(self, job: dict) -> str:
        """What the yes of this job has cost so far, with all its steps, and whether the service took more than was approved."""
        mine = [one for one in self._under(job["approval"].get("whole")) if one["usd"]]
        if len(mine) < 2:
            return super()._charged(mine[0] if mine else {**job, "usd": 0})
        quotes = [one.get("quote") or {} for one in mine]   # what was charged in the credits of its own quote, also when it was less
        credits = sum(one["usd"] * quote["credits"] / quote["usd"] for one, quote in zip(mine, quotes)) if all(quote.get("credits") and quote.get("usd") for quote in quotes) else None
        return f"{f'⚡{round(credits, 1):g}, ' if credits is not None else ''}{jobs.dollars(sum(one['usd'] for one in mine))} was charged for {len(mine)} {'steps' if len({_step_of(one) for one in mine}) == len(mine) else 'requests'}"

    def _deliver(self, job: dict, new: bool) -> dict:
        job = self._main(self._finished())
        out, mine = super()._deliver(job, new), self._under(job["approval"].get("whole"))
        if out["state"] == "done":
            self.ws.write_json(self.ws.path(self.scope, "told.json"), {"version": 1, "jobs": sorted(one["id"] for one in self._all())})
        for one in self._finished().values():   # what the command doubted, and the agent let pass
            if out["state"] == "done" and (kept := self._said_of(one)).get("doubt"):
                out["warnings"] = [f"{kept['doubt']} It was let pass with these words: “{kept.get('because', '')}” Look at it in the finished file.", *out["warnings"]]
        self._said_of(job)
        if out["state"] == "done" and self.last_word.get("word") in ("asked", "late") and (said := self.last_word.get("said") or self.last_word.get("why")):
            out["warnings"] = [f"You said “{said}”. The next step had been ordered from that file already, so look for it in the finished file.", *out["warnings"]]
        open_ = [one for one in mine if one["usd"] is None]
        ever = [one["usd"] for one in self._all() if one["usd"]]
        if out["state"] == "done" and new and sum(ever) > sum(one["usd"] or 0 for one in mine) + 1e-6:
            out["did"] += f" With what earlier yeses paid, it cost {jobs.dollars(sum(ever))} in all."
        if out["state"] == "done" and open_:
            out["warnings"] = [*out["warnings"], f"It is not known yet whether {' and '.join(dict.fromkeys(map(self._what, open_)))} was charged, at most "
                               f"{jobs.dollars(sum(map(_cost, open_)))}. The finished file does not need it."]
        spent, most = sum(one["usd"] or 0 for one in mine), job["approval"].get("ceiling_usd")
        if new and most is not None and spent > most + 1e-6:
            out["warnings"] = [*out["warnings"], f"The service charged {jobs.dollars(spent)}, and the yes was to {jobs.dollars(most)}. Report this."]
        return out

    def _answers(self, job: dict) -> dict[str, bytes]:
        return {step: self.ws.path(one["files"][0]["file"]).read_bytes() for step, one in self._finished().items()}


def _cost(job: dict) -> float:
    """What a job cost, or what is held for it while nobody knows."""
    return job["usd"] if job["usd"] is not None else job["held_usd"]


def _payers(estimate: dict) -> dict[str, str]:
    """Which workspace pays at each provider, by an Estimate."""
    return {row["provider"]: str(row["workspace"].get("id")) for row in estimate["rows"] if row.get("workspace")}


# --- what `context` and `job` say of them ----------------------------------------------------------

def records(ws: Workspace) -> list[dict]:
    """Every paid job of every use, at the top of the Workspace."""
    top = ws.top
    return [job for folder in sorted(top.path(FOLDER).glob("*/jobs")) for job in jobs.records(top, f"{FOLDER}/{folder.parent.name}")]


def owns(ws: Workspace, job_id: object) -> bool:
    """Whether a job belongs to a use of an Agent Tool. It is then found at the top, whatever Account a call names."""
    return isinstance(job_id, str) and jobs.shape_ok(job_id) and any(ws.top.path(FOLDER).glob(f"*/jobs/{job_id}.json"))


def job_next(job: dict) -> dict:
    """What follows a look at such a job: the tool's own command, because only it makes the finished file."""
    if job["state"] == "uncertain":
        return person("Look at the provider's own list and say whether this job is there.", tool="job",
                      args={"action": "settle", "job": job["id"]}, fill=["accepted", "said"])
    if job["state"] in ("failed", "refused"):
        return nobody(f"It ended without a file. Make the `{PROGRAM} {job['item']}` command again with the same input: it says why, and "
                      "shows a new Estimate.")
    if "whole" in (job.get("approval") or {}):
        return nobody(f"This is one step of `{PROGRAM} {job['item']}`. Make that command again with the same input. It goes on with the steps that "
                      "the person's yes covers, up to its sum, and pays none of them twice.")
    return nobody(f"This is the paid part of `{PROGRAM} {job['item']}`. Make that command again with the same input: it waits for the "
                  "work, finishes the file and pays nothing again.")
