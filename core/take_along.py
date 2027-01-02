"""A finished film to take along: one folder with the film and the page that it was drawn from, which works without OpenClips.

`folder` lays it into `runs/<run>/export/<film>/` (`adapters/film_folder.py` writes the files). What is decided here is what
may go along. The film is the person's, and a folder of its parts is more than the film: whoever gets it can take each part
out and use it. So a file goes along only when it was made for the person, came with a Starter Film, or is theirs. One that
they hold under a licence, or that is somebody else's, stays here and the answer names it. Nobody whose consent is missing
or was withdrawn goes along at all.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from adapters import film_folder, personal, renderer, video_engine
from core import cast, files, films, plans, swaps, video_build
from core.answer import Refused, fault
from core.workspace import Workspace

FOLDER, READ_ME = "export", "README.md"
WHY = {"licensed": "it is under a licence, which seldom lets you pass the file itself on", "study": "it is somebody else's and was only here to learn from",
       "reference": "it is somebody else's and was only here for a trial"}


def folder(ws: Workspace, run_id: str) -> list[dict]:
    """Lay one folder for each finished film of a run. Each row names it (`folder`), what stayed here (`left_out`, with `why`) and
    the files of the person that nobody has said anything about (`yours`)."""
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    made = {one["id"]: one for one in run.get("video_outputs") or ()}
    if plan.get("kind") != "video" or not made or (plan.get("edit") or {}).get("chapters"):
        raise Refused(fault("time", "run", "`render` export takes a finished film without chapters along", plan.get("format"), "Build the film first with `render` (`action: both`)."))
    if (other := next((one for one in made.values() if one.get("engine") != renderer.ENGINE), None)):
        raise Refused(fault("time", "run", "only a film that was drawn from a page has one to take along", other.get("engine"),
                            f"Build it again with `render` (`action: both`, `engine: {renderer.ENGINE}`)."))
    if (no := _consent(ws, plan)):
        raise Refused(*no)
    checked = plans.check(ws, plan)
    if checked["errors"]:
        raise Refused(*checked["errors"])
    owners, known = _owners(ws), _known(ws, run_id)
    rows = []
    for size in plan["sizes"]:
        left, yours = [], []
        (out_id, _, tl, _), = video_build.compile_preview_timelines(ws, run_id, run, {**plan, "sizes": [size]}, checked)[0]
        film = files.out_folder(ws, run_id) / f"{out_id}.mp4"
        if (made.get(out_id) or {}).get("from") != tl["made_from"] or files.sha256(film) != made[out_id]["sha256"]:
            raise Refused(fault("time", "run", "the film was made from its plan and scenes as they are now", out_id, "Call `render` (`action: both`) with this run first, at no cost."))

        cut = {files.sha256(ws.path(one["source"])): files.sha256(ws.path(one["cut_from"])) for one in tl["tracks"].get("visuals") or () if one.get("cut_from")}

        def keep(path: Path) -> bool:
            sum_, name = files.sha256(path), f"media/{path.name}"
            sum_ = cut.get(sum_, sum_)      # a clip that was cut or slowed down for the film is whose it was before
            whose = owners.get(sum_)
            if whose in WHY:
                left.append({"file": name, "why": WHY[whose]})
            elif whose is None and sum_ not in known:
                yours.append(name)
            return whose not in WHY
        dest = ws.path("runs", run_id, FOLDER, out_id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            laid = film_folder.lay({**tl, "_media_root": str(ws.root)}, dest, film=film, keep=keep)
        except video_engine.EngineError as err:
            raise Refused(fault("machine", "engine", "the engine is here to lay the page of the film", str(err), err.fix or "Try again.")) from None
        finally:
            shutil.rmtree(files.edit_folder(ws, run_id) / f"preview-prep-{out_id}", ignore_errors=True)
        ws.write(dest / READ_ME, _read_me(tl, left, laid["sound"]))
        rows.append({"id": out_id, "folder": ws.rel(dest), "files": sum(1 for p in dest.rglob("*") if p.is_file()), "left_out": left, "yours": yours})
    return rows


def _consent(ws: Workspace, plan: dict) -> list[dict]:
    """Why somebody who is seen or heard in the film may not go along."""
    board, out = plan["board"], []
    members = files.asset_ids(ws, board)
    for path, name in swaps.strings({"items": plan["items"], "edit": plan.get("edit") or {}}):
        if name in members and re.search(r"\.speakers?(\[\d+\])?$", path):
            if (who := (files.voice(ws, board, name) or {}).get("person")):
                out += cast.voice_consent(ws, who)
        elif name in members:
            out += cast.consent(ws, files.asset(ws, board, name))
    return out


def _sums(path: Path) -> set[str]:
    """A file by its bytes, and a photo also as the page shows it: without what a phone wrote into it."""
    out = {files.sha256(path)}
    if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            out.add(hashlib.sha256(personal.picture(path.read_bytes())).hexdigest())
        except personal.Unreadable:
            pass
    return out


def _owners(ws: Workspace) -> dict[str, str]:
    """Whose each file is that somebody said something about: a reference or an exact file of any Board. `mine` counts before the rest."""
    out: dict[str, str] = {}
    for board in files.board_ids(ws):
        records = [(files.board_file(ws, board).parent / one["file"], one["rights"]) for one in files.board(ws, board)["references"]]
        for name in files.asset_ids(ws, board):
            if files.exact(asset := files.asset(ws, board, name)):
                records += [(path, asset["rights"]) for path in (files.exact_file(ws, board, asset), files.exact_svg_file(ws, board, asset)) if path]
        for path, rights in records:
            for sum_ in _sums(path) if path.is_file() else ():
                out[sum_] = "mine" if "mine" in (rights, out.get(sum_)) else rights
    return out


def _known(ws: Workspace, run_id: str) -> set[str]:
    """The files that were made for the person here, and those that came with a Starter Film of ours."""
    paths = [ws.path("runs", run_id, row["file"]) for row in files.manifest(ws, run_id)["rows"]] if files.manifest_file(ws, run_id).is_file() else []
    if (film := films.of(ws, run_id)):
        ours = {one["file"]: one["sha256"] for one in film["record"]["media"] if one["ours"]}
        paths += [path for name, sum_ in ours.items() if files.sha256(path := ws.path("runs", film["run"], name)) == sum_]
    return {sum_ for path in paths if path.is_file() for sum_ in _sums(path)}


def _read_me(tl: dict, left: list[dict], sound: bool) -> str:
    canvas = tl["canvas"]
    lines = ["# A film and its page", "",
             f"`film.mp4` is the finished film: {canvas['width']} x {canvas['height']}, {float(tl['duration_s']):g} seconds. Everything else is the page that it was drawn from. It needs no OpenClips.", "",
             "- **Watch the page in a browser.** Open a terminal in this folder and run `python3 -m http.server 8000`. Then open http://localhost:8000/play.html.",
             "- **Change it.** The words, the colours and the movement stand in `index.html` and `scenes/`, and the pictures lie in `media/`.",
             f"- **Draw the film again.** With Node.js and FFmpeg on the computer, run `npx --yes {renderer.ENGINE}@{renderer.VERSION} render . --output new.mp4 --fps {canvas.get('fps') or 30}`. That engine is open source and works on your own computer."]
    if canvas.get("motion_blur"):
        lines.append("- `film.mp4` has motion blur, which OpenClips adds while it draws. A new film from this page is sharp where something moves fast, and is the same everywhere else.")
    if sound:
        lines.append("- `sound.m4a` is the whole sound of the film. Another file with this name gives the page another sound.")
    if left:
        lines += ["", "Not in this folder:", *(f"- `{one['file']}`: {one['why']}. Put your own copy there under the same name, and the page shows it again." for one in left)]
    return "\n".join([*lines, "", "The licences of the fonts and scripts lie in `licences/`.", ""])
