"""The preview: the film of a run in the browser of the person who sits at this computer, before it is rendered,
with its sound, and the notes that they pin to a second of it.

`render` (`action: snapshot`, `inspect: {"preview": true}`) asks for it, and the host starts a process that outlives
the call, as it does for a drawing (`core/draw.py`). That process makes the page of the film and shows it
(`adapters/preview_server.py`) until nobody has looked for a while, or until a newer one takes over. The newer one
takes its port and its secret too, so an address that a person has open stays good.

- `edit/preview-notes.json` holds the notes. `at_s` is the second of the film, and `edit_s` the same moment for the
  plan, which counts the seconds before `tight_cut`. A note stays with its `edit_s` when the cuts change. An answer says
  of them that the person wrote them, so they never travel: an export leaves them out, and an import refuses them.
- `edit/.preview/` holds the record of the process, with the secret, and the page that it shows. Nobody else on the
  computer can read it, and an export leaves it out.

A person writes, changes and deletes notes on the page. Only a call marks one as done. They also change simple things
themselves (`core/changes.py`), and the film is made anew at the same address. When it is right they press *Make my film*,
and a process of its own makes the finished film (`make`): the same call that an agent makes, `render` with `action: both`,
so an agent finds it as if it had made it. The page starts that one work for this one run, only when nothing has to be paid
(`changes.finish`), and never twice at once. `edit/.preview/film.json` says how far it is, and for which film. After a change
it is another film, so the button is there again.

The film in the page is not trusted with any of that: its files have a secret of their own, and it runs without an origin
(`preview_server.FILM_RULES`)."""
from __future__ import annotations

import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

from adapters import preview_server, video_engine
from core import __version__, changes, draw, files, films as starters, outputs, plans, preview_page, runs, swaps, timeline, video_build, video_verify, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

WORK = "preview-"      # the name of this work as the host starts it: this, then the run's id
MAKE = "make-"         # and of the finished film that a person asked for on the page
VERSION = 1
QUIET_S = 1800.0       # a server that nobody asked for anything for so long stops. An open page asks every few seconds.
MOST_S = 43200.0       # and it stops after this long in any case
GRACE_S = 20.0         # how long a process that was asked for may take to start
OVER_S = 10.0          # how long a newer one waits for the one before it to stop
MAKE_S = 300.0         # and how long for the one before it to finish a film that nobody wants any more
POLL_S = 0.1
MOST_CHARS = 600       # of one note
MOST_NOTES = 200       # of one run
OPEN_S = 60.0          # how long a page waits for the film that a person made of ours
MOST_MADE = 20         # the makings of a film whose cuts are remembered, for a page that still shows one of them
INSTEAD = 'The storyboard shows the same film with stills, in one file that opens anywhere: call `render` with `action: snapshot` and `inspect: {"storyboard": true}`.'


def work(run_id: str) -> str:
    return f"{WORK}{run_id}"


def of(name: str, work: str = WORK) -> str | None:
    """The run whose preview a name of `work` shows, or None for another name."""
    found = re.fullmatch(rf"{re.escape(work)}({files.RUN_ID})", name)
    return found.group(1) if found else None


def wanted(name: str) -> str | None:
    """The run whose finished film a name asks for, or None for another name."""
    return of(name, MAKE)


# --- the notes -----------------------------------------------------------------------------------

def notes_file(ws: Workspace, run_id: str) -> Path:
    return files.edit_folder(ws, run_id) / "preview-notes.json"


def _book(ws: Workspace, run_id: str) -> dict:
    """The notes of a run as they are stored. The file is plain, so anything can stand in it: what is no note is left
    out, and `strange` counts it."""
    path = notes_file(ws, run_id)
    try:
        told = ws.read_json(path) if path.is_file() else {}
    except (OSError, ValueError, RecursionError):
        told = {"notes": [None]}
    rows = told.get("notes", []) if isinstance(told, dict) else [None]
    rows = rows if isinstance(rows, list) else [None]
    kept: dict[str, dict] = {}
    for row in rows:
        if len(kept) < MOST_NOTES and _is_note(row):
            kept.setdefault(row["id"], {key: row[key] for key in _SHAPE})
    after = max([int(one[1:]) + 1 for one in kept] + [told["next"] if isinstance(told, dict) and type(told.get("next")) is int else 1])
    return {"version": VERSION, "next": max(1, after), "notes": list(kept.values()), "strange": len(rows) - len(kept)}


_SHAPE = {"id": str, "film": str, "at_s": (int, float), "edit_s": (int, float), "text": str, "done": bool}


def _is_note(row: object) -> bool:
    return (isinstance(row, dict) and all(isinstance(row.get(key), kind) for key, kind in _SHAPE.items())
            and bool(re.fullmatch(r"n[1-9]\d{0,8}", row["id"])) and len(row["film"]) <= 100 and row["text"] == _words(row["text"])
            and all(not isinstance(row[key], bool) and 0 <= row[key] < 1e6 for key in ("at_s", "edit_s")))


def _words(text: object) -> str:
    """What a person typed, without what no person types. Empty when it is nothing, or more than a note holds."""
    text = "".join(c for c in text.replace("\r\n", "\n") if c == "\n" or c.isprintable()).strip() if isinstance(text, str) else ""
    return text if len(text) <= MOST_CHARS else ""


def _keep(ws: Workspace, run_id: str, book: dict) -> None:
    ws.write_json(notes_file(ws, run_id), {key: book[key] for key in ("version", "next", "notes")})


def notes(ws: Workspace, run_id: str) -> list[dict]:
    """Every note of a run, in the order of the film."""
    return sorted(_book(ws, run_id)["notes"], key=lambda note: note["at_s"])


def strange(ws: Workspace, run_id: str) -> int:
    """How many entries of the file are no notes of this page."""
    return _book(ws, run_id)["strange"]


def settle(ws: Workspace, run_id: str, done: list[str]) -> list[str]:
    """Mark notes as done, and name those that are not there: the person wrote other words meanwhile, or took them back."""
    if not done:
        return []
    with ws.lease(f"{runs.scope(run_id)}/notes"):
        book = _book(ws, run_id)
        for note in book["notes"]:
            note["done"] = note["done"] or note["id"] in done
        _keep(ws, run_id, book)
    return [one for one in done if one not in {note["id"] for note in book["notes"]}]


def write(ws: Workspace, run_id: str, wish: dict, films: list[dict], made: str) -> tuple[int, dict]:
    """What a person did on the page: `do` is `add`, `change`, `remove`, or `find`, which asks where a second of the
    page lies in the film as it is now. The answer is a status of the web and what the page shows: every note, or
    `why` nothing was written, in their words. `made` names the film that is shown now. The page may still show an
    earlier one, and says which."""
    do = wish.get("do")
    if do in ("add", "change") and not (text := _words(wish.get("text"))):
        long = isinstance(wish.get("text"), str) and len(wish["text"]) > MOST_CHARS
        return 400, {"why": f"This note is too long. {MOST_CHARS} characters fit in one." if long else "Write what should change first."}
    if do in ("add", "find"):
        before = films if wish.get("made") == made else _made_before(ws, run_id, wish.get("made"))
        if before is None:
            return 409, {"why": "The film has changed too often since you opened this page to find this second in it. Show the new film, go to the "
                                "moment there and save your note. Your words stay in the field."}
        film, at = next((f for f in before if f["id"] == wish.get("film")), None), wish.get("at_s")
        if film is None or isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 <= at <= film["duration_s"]:
            return 400, {"why": "This second is not in the film."}
        edit_s = timeline.time_before_cuts(float(at), film["cuts"])
        name = str(wish.get("to") or film["id"]) if do == "find" else film["id"]
        now = next((f for f in films if f["id"] == name), films[0])
        at = float(at) if now["cuts"] == film["cuts"] else _second(edit_s, now)
    if do == "find":
        return 200, {"at_s": at}
    try:
        with ws.lease(f"{runs.scope(run_id)}/notes"):
            book = _book(ws, run_id)
            if do == "add":
                if len(book["notes"]) >= MOST_NOTES:
                    return 409, {"why": f"There are {MOST_NOTES} notes already. Delete some that are done."}
                book["notes"].append({"id": _new(book), "film": film["id"], "at_s": round(at, 2), "edit_s": edit_s, "text": text, "done": False})
            elif do in ("change", "remove"):
                note = next((n for n in book["notes"] if n["id"] == wish.get("id")), None)
                if note is None:
                    return 404, {"why": "This note is gone already. Open the page again."}
                if do == "remove":
                    book["notes"].remove(note)
                elif note["text"] != text:
                    note.update(id=_new(book), text=text, done=False)   # new words are a new wish: whoever read the old ones cannot call these done
            else:
                return 400, {"why": "The page asked for something that it cannot do. Open it again."}
            _keep(ws, run_id, book)
    except Refused:
        return 503, {"why": "The notes are being read right now. Try again in a moment."}
    return 200, {"made": made, "notes": notes(ws, run_id)}


def _second(edit_s: float, film: dict) -> float:
    """Where a second of the plan lies in a film."""
    return min(timeline.map_time_by_cuts(edit_s, film["cuts"]), film["duration_s"])


def _new(book: dict) -> str:
    """An id that no note of the run had before."""
    book["next"] += 1
    return f"n{book['next'] - 1}"


def _follow(ws: Workspace, run_id: str, films: list[dict]) -> None:
    """Move each note to where its moment of the plan lies in the film as it is cut now."""
    cut = {film["id"]: film for film in films}
    with ws.lease(f"{runs.scope(run_id)}/notes"):
        book, moved = _book(ws, run_id), False
        for note in book["notes"]:
            if (film := cut.get(note["film"])) is None:
                continue
            at = _second(note["edit_s"], film)
            if abs(at - note["at_s"]) > 0.05:   # the two are kept to a hundredth
                note["at_s"], moved = round(at, 2), True
        if moved:
            _keep(ws, run_id, book)


def _made_before(ws: Workspace, run_id: str, made: object) -> list[dict] | None:
    """The films of an earlier making, with their cuts: a page that is still open may show one."""
    try:
        return next((films for name, films in ws.read_json(_home(ws, run_id) / "made.json") if name == made), None)
    except (OSError, ValueError, TypeError):
        return None


def _remember(ws: Workspace, run_id: str, made: str, films: list[dict]) -> None:
    with ws.lease(f"{runs.scope(run_id)}/preview-state"):
        path = _home(ws, run_id) / "made.json"
        try:
            before = ws.read_json(path)
        except (OSError, ValueError):
            before = []
        ws.write_json(path, [*before, [made, [{key: film[key] for key in ("id", "duration_s", "cuts")} for film in films]]][-MOST_MADE:])


# --- the record of the process, and the call that asks for it ----------------------------------------

def _home(ws: Workspace, run_id: str) -> Path:
    return files.edit_folder(ws, run_id) / ".preview"


def state(ws: Workspace, run_id: str) -> dict | None:
    """The record of the run's last preview, or None. `state` is `starting`, `making` (a process took it up), `taking`
    (the film is made, and the server before it goes away), `ready` with the `address`, or `failed` with the `errors`."""
    path = _home(ws, run_id) / "state.json"
    try:
        record = ws.read_json(path) if path.is_file() else None
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get("version") == VERSION else None


def _save(ws: Workspace, run_id: str, record: dict) -> None:
    home = _home(ws, run_id)
    home.mkdir(parents=True, exist_ok=True)
    home.chmod(0o700)   # the address in it opens the film
    ws.write_json(home / "state.json", record)


def _tell(ws: Workspace, run_id: str, mine: str, **news) -> bool:
    """Write into the record of this process. False when a newer preview was asked for: the record is its own then."""
    with ws.lease(f"{runs.scope(run_id)}/preview-state"):
        record = state(ws, run_id)
        if record is None or record["id"] != mine:
            return False
        _save(ws, run_id, {**record, **news})
        return True


def _claim(ws: Workspace, run_id: str) -> dict | None:
    """Take up the record that waits for a process, or None when there is none or another process has it. One that
    started late finds the record of the next, so whoever comes first takes it and the other one goes."""
    with ws.lease(f"{runs.scope(run_id)}/preview-state"):
        record = state(ws, run_id)
        if record is None or record["state"] != "starting":
            return None
        _save(ws, run_id, {**record, "state": "making"})
        return record


def _lease(ws: Workspace, run_id: str, what: str) -> str:
    base = f"{runs.scope(run_id)}/preview-{what}"
    return f"accounts/{ws.account_id}/{base}" if ws.account_id else base


def _held(ws: Workspace, run_id: str, what: str) -> bool:
    if (free := ws.host.lease(_lease(ws, run_id, what), MOST_S, wait=0)) is None:
        return True
    free.release()
    return False


def stamp(ws: Workspace, run_id: str, plan: dict) -> str:
    """What the film is made of (`outputs.made_of`), and by which version of OpenClips. Another code is another film."""
    return files.digest([__version__, outputs.made_of(ws, run_id, plan)])[:16]


def ask(ws: Workspace, run_id: str, plan: dict) -> bool:
    """See that somebody shows this film: whether a process is to be started for it. The caller holds the run's
    lease, and starts the process after it."""
    now, record = stamp(ws, run_id, plan), state(ws, run_id)
    if record and record["of"] == now:
        if record["state"] == "ready" and _held(ws, run_id, "server"):
            return False
        if record["state"] in ("starting", "making", "taking") and (_held(ws, run_id, "work") or workspace.age(record["asked"]) < GRACE_S):
            return False
    with ws.lease(f"{runs.scope(run_id)}/preview-state"):
        _save(ws, run_id, {"version": VERSION, "id": workspace.token(), "state": "starting", "of": now, "asked": workspace.now(),
                           "secret": (record or {}).get("secret") or secrets.token_urlsafe(24), "port": (record or {}).get("port") or 0})
    return True


def wait(ws: Workspace, run_id: str, seconds: float) -> dict | None:
    """The record once the film is shown or cannot be, or None when it is still being made after so many seconds."""
    until = time.monotonic() + seconds
    while True:
        record = state(ws, run_id)
        if record and record["state"] in ("ready", "failed"):
            return record
        if time.monotonic() >= until:
            return None
        time.sleep(POLL_S)


# --- the finished film that a person asks for on the page ----------------------------------------------

def make(ws: Workspace, run_id: str, render: Callable[[], dict]) -> None:
    """The process of one press: `render` is the call that an agent makes, again and again until the film is there. What came
    of it stands in `film.json`. A second process finds the lease taken, and goes."""
    held = ws.host.lease(_lease(ws, run_id, "film"), draw.DRAW_S, wait=draw.START_S)
    if held is None:
        return
    try:
        path = _home(ws, run_id) / "film.json"
        record = _film_record(ws, run_id)
        if record.get("state") != "making":
            return
        until = time.monotonic() + draw.DRAW_S
        while ((out := render()).get("drawing") or any(one.get("class") == "busy" for one in out.get("errors") or ())) and time.monotonic() < until:
            time.sleep(POLL_S)     # a call that draws waits by itself, and one that finds the run held comes back at once
        errors = out.get("errors") or ([] if out.get("status") else [fault("time", "run", "the film is made within an hour", run_id, "Make the same call again.")])
        ws.write_json(path, {**record, "state": "failed" if errors else "done", "errors": errors})
    finally:
        held.release()


def _film_record(ws: Workspace, run_id: str) -> dict:
    try:
        record = ws.read_json(_home(ws, run_id) / "film.json")
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) and isinstance(record.get("asked"), str) else {}


def film(ws: Workspace, run_id: str) -> dict:
    """How far the finished film is, whoever asked for it: `state` is `making` with its seconds so far, `ready` with its
    `outputs` when they show the film as it is now and are measured, `failed` with the `errors` when the last press on the
    page came to nothing, or empty."""
    record = _film_record(ws, run_id)
    if record.get("state") == "making" and (_held(ws, run_id, "film") or workspace.age(record["asked"]) < GRACE_S):
        return {"state": "making", "s": round(max(0.0, workspace.age(record["asked"])))}
    if (drawing := draw.on(ws, run_id)) and drawing["state"] == "drawing":     # an agent makes it
        return {"state": "making", "s": round(max(0.0, workspace.age(drawing["asked"])))}
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    if run.get("video_outputs") and (report := (shown := outputs.video_view(ws, run, plan))["report"]) and report["holds"]:
        return {"state": "ready", "outputs": shown["outputs"], "flaw": report["status"] == "fail"}
    if record.get("state") == "failed" and record.get("errors") and record.get("of") == stamp(ws, run_id, plan):
        return {"state": "failed", "errors": record["errors"]}
    return {"state": ""}


# --- the process ---------------------------------------------------------------------------------

def _make(ws: Workspace, run_id: str, folder: Path) -> dict:
    """The film of the plan as it is now: `films`, one for each size, their `files` by the name in the address, the
    `warnings`, the code (`of`) of what it was made from, and what the form of the page has to know of it (`seen`). The
    caller holds the run meanwhile, as a snapshot does."""
    if (drawing := draw.on(ws, run_id)) and drawing["state"] == "drawing":
        raise Refused(fault("busy", "run", "the finished film is not being rendered", run_id,
                            "Wait until `render` has finished the film, then open the preview again."))
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    runs.record(ws, run)
    checked = plans.check(ws, plan)
    if checked["errors"]:
        raise Refused(*checked["errors"])
    starters.take_in(ws, run_id)
    of_now, films, served, sounds = stamp(ws, run_id, plan), [], {}, {}
    seen: dict = {"said": set(), "scenes": [], "mix": {}, "dark": 0}
    compiled, warnings, _ = video_build.compile_preview_timelines(ws, run_id, run, plan, checked)
    for out_id, _size, tl, _rel in compiled:
        tracks, where_to, length = tl["tracks"], folder / out_id, float(tl["duration_s"])
        dark = (tl.get("diagnostics") or {}).get("missing_visual_sources") or []
        if dark:
            seen["dark"] = len(dark)
            warnings.append(f"{len(dark)} shot(s) have no clip yet and stay dark in the preview: {', '.join(map(str, dark))}")
        mix, about, more = video_build._prepare_audio_mix(ws, run_id, f"live-{out_id}", tracks.get("audio") or {}, duration_s=length,
                                                          work_dir=where_to, visuals=tracks.get("visuals") or [])
        warnings += more
        try:
            staged, sound = video_engine.stage_preview({**tl, "_media_root": str(ws.root)}, where_to, sound=ws.path(mix) if mix else None)
        except video_engine.EngineError as err:
            raise Refused(fault("machine", "engine", "the engine is here to show the film", str(err), err.fix or INSTEAD)) from None
        finally:
            if mix and not (about or {}).get("reused"):
                ws.path(mix).unlink(missing_ok=True)
            shutil.rmtree(files.edit_folder(ws, run_id) / f"preview-prep-{out_id}", ignore_errors=True)
        root = f"{folder.name}/{out_id}"
        served.update({f"{root}/{name}": path for name, path in staged.items()})
        heard = f"sound/{root}{sound.suffix}" if sound else ""
        sounds.update({heard: sound} if sound else {})
        canvas, card = tl["canvas"], tracks.get("end_card") or {}
        films.append({"id": out_id, "width": int(canvas["width"]), "height": int(canvas["height"]), "fps": int(canvas.get("fps") or 30),
                      "duration_s": round(length, 3), "cuts": tl.get("tight_cuts") or [], "sound": heard, "dark": len(dark),
                      "page": f"{root}/index.html"})
        seen["said"] |= {text for part in (tracks.get("beats"), card) for _, text in swaps.strings(part)}
        seen["scenes"] = seen["scenes"] or tl.get("scenes") or []
        if about and about.get("has_music"):
            near = about.get("bed_below_voice_db")
            seen["mix"] = {"beside": bool(about.get("has_voice") or about.get("has_native")),
                           "near": isinstance(near, (int, float)) and near < video_verify.BED_NEAR_VOICE_DB}
    title = starters.title(ws, run_id, plan)
    _follow(ws, run_id, films)
    _remember(ws, run_id, folder.name, films)
    return {"of": of_now, "title": title, "films": films, "files": served, "sounds": sounds, "warnings": list(dict.fromkeys(warnings)), "folder": folder, "seen": seen}


class _Desk:
    """What the server shows (`preview_server.Desk`): the film, made again when the page is opened after a change."""

    def __init__(self, ws: Workspace, run_id: str, mine: str, secret: str):
        self.ws, self.run_id, self.mine, self.secret = ws, run_id, mine, secret
        self.film_secret = secrets.token_urlsafe(24)
        self._one, self._times, self.trouble = threading.Lock(), 0, ""
        self._finished: dict[str, Path] = {}
        for last in (False, False, False, False, False, True):   # another call may hold the run for a while
            try:
                with ws.lease(runs.scope(run_id)):
                    changes.mend(ws, run_id)
                    self.made = self._again()
                break
            except Refused as no:
                if last or no.errors[0]["class"] != "busy":
                    raise

    @property
    def files(self) -> dict[str, Path]:
        return self.made["files"]

    @property
    def sounds(self) -> dict[str, Path]:
        return {**self.made["sounds"], **self._finished}     # and the finished film, which only the page may offer

    def _again(self) -> dict:
        self._times += 1
        folder = _home(self.ws, self.run_id) / f"{self.mine}-{self._times}"
        try:
            return _make(self.ws, self.run_id, folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def _changed(self) -> bool:
        try:
            return stamp(self.ws, self.run_id, files.plan(self.ws, self.run_id)) != self.made["of"]
        except (Refused, OSError, ValueError):
            return False   # it is being written: the next look sees it

    def onward(self) -> str | None:
        """Where the film of the person is shown that they made from this one: whoever opens this address again wants theirs. When
        nothing shows it any more, this page offers to open it."""
        new = changes.became(self.ws, self.run_id)
        record = state(self.ws, new) if new else None
        return record["address"] if record and record["state"] == "ready" and _held(self.ws, new, "server") else None

    def page(self, film: str | None) -> str:
        with self._one:
            if self._changed():
                try:
                    with self.ws.lease(runs.scope(self.run_id)):
                        made = self._again()
                    self._show(made)
                except Exception as no:   # whatever stops it, the film that stands here goes on
                    busy = isinstance(no, Refused) and no.errors[0]["class"] == "busy"
                    why = "the finished film is being made right now" if busy else "your agent has to repair the plan first"
                    self.trouble = f"This is the film from before the last change: {why}."
            else:
                self.trouble = ""
            films = [{**f, "src": f"/{self.film_secret}/{f['page']}"} for f in self.made["films"]]
            try:
                form = changes.form(self.ws, self.run_id, self.made["seen"])
            except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError):   # the player and the notes stay, whatever is odd in the plan
                form = None
            return preview_page.page(self.made["title"], next((f for f in films if f["id"] == film), films[0]), films, notes(self.ws, self.run_id),
                                     made=self.made["folder"].name, trouble=self.trouble, most=MOST_CHARS, form=form, finished=self._film())

    def _show(self, made: dict) -> None:
        """Take a film that was made anew as the one that is shown."""
        before, self.made, self.trouble = self.made, made, ""
        _tell(self.ws, self.run_id, self.mine, of=made["of"], films=self.told(), warnings=made["warnings"])
        shutil.rmtree(before["folder"], ignore_errors=True)

    def _film(self) -> dict:
        """The finished film as the page shows it: how far it is, and where the page finds its files."""
        try:
            now = film(self.ws, self.run_id)
        except (Refused, OSError, ValueError, KeyError):     # it is being written: the next look sees it
            return {"state": ""}
        if now["state"] == "failed":
            return {"state": "failed", "why": f"The film could not be made: {changes._clean(now['errors'][0]['rule'])} Your agent sees more of it."}
        if now["state"] != "ready":
            self._finished = {}
            return now
        shown, title = [], re.sub(r"[^\w &'-]+", " ", self.made["title"]).strip() or "My film"
        for one in now["outputs"]:
            size = next((f"{f['width']} x {f['height']}" for f in self.made["films"] if f["id"] == one["id"]), "")
            shown.append({"src": f"film/{one['sha256'][:16]}/{one['id']}.mp4", "size": size, "name": f"{title}{f' {size}' if len(now['outputs']) > 1 else ''}.mp4"})
        self._finished = {row["src"]: self.ws.path(one["file"]) for row, one in zip(shown, now["outputs"])}
        return {"state": "ready", "files": shown, "flaw": now["flaw"]}

    def now(self) -> dict:
        return {"made": self.made["folder"].name, "changed": self._changed(), "notes": notes(self.ws, self.run_id), "film": self._film()}

    def write(self, wish: dict) -> tuple[int, dict]:
        made = self.made
        return write(self.ws, self.run_id, wish, made["films"], made["folder"].name)

    def change(self, wish: dict) -> tuple[int, dict]:
        """What the person filled in (`do`: `fill`, with their `values` by field), a step `back`, `open`, which leads
        to the film that they made of ours, or `make`, for the finished film as it is now. The film is made with a change at once, and a change with which it cannot be made
        is taken back. The answer holds what to say (`says`), where the page goes on (`go`), or `why` nothing changed."""
        do = wish.get("do")
        with self._one:
            ours = changes.of_ours(self.ws, self.run_id)     # our own film stays as it came, so no page of it is out of date
            if not ours and (wish.get("made") != self.made["folder"].name or self._changed()):
                return 409, {"changed": True, "why": "The film has changed since you opened this page, so nothing was changed now. Show the new film first. "
                                                     "What you filled in stays here."}
            step: dict = {}
            try:
                if do == "make":
                    return self._make_it()
                if do in ("fill", "back") and self._film()["state"] == "making":
                    return 503, {"why": "Your film is being made right now. You can change it when it is there. What you filled in stays here."}
                if ours:
                    new = changes.became(self.ws, self.run_id) if do == "open" else changes.become(self.ws, self.run_id, wish.get("values"), self.made["seen"])
                    return 200, {"go": address} if new and (address := _opened(self.ws, new)) else {
                        "why": "Your film is made, and it does not open by itself. Ask your agent to show it to you."}
                with self.ws.lease(runs.scope(self.run_id)):
                    if do not in ("fill", "back"):
                        raise changes.NotSo({}, "The page asked for something that it cannot do. Open it again.")
                    step = changes.undo(self.ws, self.run_id) if do == "back" else changes.fill(self.ws, self.run_id, wish.get("values"), self.made["seen"])
                    made, slow = None, ""
                    try:
                        with changes.trying(self.ws, self.run_id, step, back=do == "back"):
                            made = self._again()
                            slow = changes.long_enough(step, made["seen"]) if do == "fill" else ""
                    except BaseException:   # it is as it was, though its files were written twice
                        if made:
                            shutil.rmtree(made["folder"], ignore_errors=True)
                        self.made["of"] = stamp(self.ws, self.run_id, files.plan(self.ws, self.run_id))
                        _tell(self.ws, self.run_id, self.mine, of=self.made["of"])
                        raise
                self._show(made)
            except changes.NotSo as no:
                return 422, {"why": no.why, "faults": no.faults}
            except Refused as no:
                if no.errors[0]["class"] == "busy":
                    return 503, {"why": "Your agent is working on this film right now. Try again in a moment. What you filled in stays here."}
                apart = changes.told_apart(no.errors, step or {"fields": [], "places": []})
                return 422, {"why": apart.why, "faults": apart.faults}
            loud = made["seen"]["mix"].get("near") and any(one["id"] == "loudness" for one in step["fields"])
            return 200, {"made": made["folder"].name, "says": "The music is now almost as loud as the voice. Listen whether you understand every word." if loud else slow or step.get("says", "")}

    def _make_it(self) -> tuple[int, dict]:
        """The press on *Make my film*. While one is being made there is no second one."""
        if self._film()["state"] not in ("making", "ready"):
            changes.finish(self.ws, self.run_id, self.made["seen"])
            with self.ws.lease(runs.scope(self.run_id)):
                self.ws.write_json(_home(self.ws, self.run_id) / "film.json", {"version": VERSION, "state": "making", "asked": workspace.now(), "of": self.made["of"]})
            self.ws.spawn(f"{MAKE}{self.run_id}")
        return 200, {"film": self._film()}

    def take(self, blob: bytes, field: str) -> tuple[int, dict]:
        return changes.take(self.ws, self.run_id, blob, field)

    def told(self) -> list[dict]:
        return [{**{k: film[k] for k in ("id", "width", "height", "duration_s")}, "sound": bool(film["sound"])} for film in self.made["films"]]


def _opened(ws: Workspace, run_id: str) -> str | None:
    """The address of another run's preview, started when there is none."""
    with ws.lease(runs.scope(run_id)):
        start = ask(ws, run_id, files.plan(ws, run_id))
    if start:
        ws.spawn(work(run_id))
    record = wait(ws, run_id, OPEN_S)
    return record["address"] if record and record["state"] == "ready" else None


def no_port(got: str) -> dict:
    return fault("machine", "inspect.preview", "this computer lets the preview listen on a port of its own, for this computer alone", got,
                 "Something here forbids it, most often the sandbox that the agent runs in. Run this one call outside of it if the "
                 f"person agrees. {INSTEAD}")


def run(ws: Workspace, run_id: str, *, quiet_s: float = QUIET_S, most_s: float = MOST_S) -> None:
    """The process: make the film that was asked for, and show it until nobody looks at it any more or a newer
    preview takes over. What stops it is written in its record."""
    record = _claim(ws, run_id)
    if record is None:
        return
    mine = record["id"]
    making = ws.host.lease(_lease(ws, run_id, "work"), MAKE_S, wait=MAKE_S)
    try:
        try:
            desk = _Desk(ws, run_id, mine, record["secret"])
        except Refused as no:
            _tell(ws, run_id, mine, state="failed", errors=no.errors)
            return
        except Exception as no:
            _tell(ws, run_id, mine, state="failed", errors=[fault("internal", "inspect.preview", "the page of the film is made",
                                                                  f"{type(no).__name__}: {no}"[:300], INSTEAD)])
            return
        shown = _tell(ws, run_id, mine, state="taking")
    finally:
        if making:
            making.release()
    held = ws.host.lease(_lease(ws, run_id, "server"), most_s, wait=OVER_S) if shown else None
    try:
        if held:
            preview_server.serve(
                desk, port=int(record["port"]), quiet_s=quiet_s, most_s=most_s, stop=lambda: _over(ws, run_id, mine),
                ready=lambda port: _ready(ws, run_id, desk, port, int(record["port"])))
        elif shown:
            _tell(ws, run_id, mine, state="failed", errors=[fault("busy", "inspect.preview", "the preview before this one has stopped", run_id,
                                                                  "Make the same call again in a few seconds.")])
    except preview_server.NoPort as no:
        _tell(ws, run_id, mine, state="failed", errors=[no_port(str(no))])
    finally:
        if held:
            held.release()
        shutil.rmtree(desk.made["folder"], ignore_errors=True)


def _ready(ws: Workspace, run_id: str, desk: _Desk, port: int, before: int) -> None:
    """Tell the call where the film is, unless a newer preview was asked for. An open page still asks at the port of
    before, with its secret in the address. When that port is not ours any more somebody else hears it: so it changes."""
    if before and port != before:
        desk.secret = secrets.token_urlsafe(24)
    with ws.lease(f"{runs.scope(run_id)}/preview-state"):
        record = state(ws, run_id)
        if record is None or record["id"] != desk.mine:
            return
        _save(ws, run_id, {**record, "state": "ready", "port": port, "secret": desk.secret, "of": desk.made["of"], "films": desk.told(),
                           "address": f"http://{preview_server.HERE}:{port}/{desk.secret}/", "warnings": desk.made["warnings"]})
        for old in _home(ws, run_id).iterdir():   # what a server left behind that was killed. A newer one has no folder yet
            if old.is_dir() and old != desk.made["folder"]:
                shutil.rmtree(old, ignore_errors=True)


def _over(ws: Workspace, run_id: str, mine: str) -> bool:
    """Whether a newer preview has its film ready and waits for this one to go, or the run itself is gone."""
    record = state(ws, run_id)
    return record is None or (record["id"] != mine and record["state"] in ("taking", "ready"))
