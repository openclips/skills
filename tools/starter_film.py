#!/usr/bin/env python3
"""Turn a finished Run into the folder of a Starter Film (`packs/films/<slug>/`, its contract is section 6 of `packs/README.md`).

    .venv/bin/python tools/starter_film.py --workspace <folder> --account <a_id> --run <r_id> --slug <slug>
    .venv/bin/python tools/starter_film.py --check <slug>

The first call copies the Plan, the scenes, the media and the take of each item, makes the small film to show, and writes a
`film.yaml` in which every open answer reads TODO. Its `swap` list is a draft from what the film says and shows. Fill in the
answers, take out what nobody needs to change, and make the same call again: your answers stay, and the rest is measured anew.
Each call ends with what is still wrong. It spends nothing and sends nothing.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
import tempfile
import unittest.mock
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters import audio, film_files, footage  # noqa: E402
from adapters.host import Local  # noqa: E402
from core import accounts, catalog, data, files, films, media, runs, swaps, variants  # noqa: E402
from core.answer import Refused  # noqa: E402
from core.workspace import Workspace  # noqa: E402

TODO = "TODO"
SEEN = "A hand puts it down on the table and lets it go."     # what is seen in a made shot, for the check of its Plan
RIGHTS = "OpenClips made this film and gives it away. You may use, change and publish every part of it in your own work, also in paid ads."
KINDS = {".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".webp": "photo", ".svg": "logo", ".mp4": "clip", ".mov": "clip", ".webm": "clip",
         ".wav": "sound", ".mp3": "sound", ".m4a": "sound"}
SHOW_PX = 540


def _clean(name: str) -> str:
    stem, dot, ending = name.rpartition(".")
    return re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:48] + dot + ending.lower()


def _own_files(ws: Workspace, run_id: str, plan: dict) -> dict[str, Path]:
    """Each text of the Plan that names a file of the Account, with that file, as the timeline would find it."""
    found: dict[str, Path] = {}
    for _, text in swaps.strings(plan):
        if not re.fullmatch(r"[^\n:*?\"<>|]{1,240}\.[A-Za-z0-9]{2,5}", text) or text.startswith("/") or ".." in text:
            continue
        for path in (ws.path("runs", run_id, text), ws.path(text.removeprefix(f"accounts/{ws.account_id}/"))):
            if path.is_file():
                found[text] = path
                break
    return found


def _by_item(edit: dict, takes: dict[str, str]) -> None:
    """Name each take by its item and not by its file: when the item is made anew, the film then plays the new take. A voice,
    a transcript and a music bed that are items need no name at all."""
    for row in [*(edit.get("visuals") or ()), *(edit.get("trims") or ())]:
        if row.get("source") in takes:
            row["source"] = takes[row["source"]]
    if isinstance(edit.get("presenter"), dict) and edit["presenter"].get("source") in takes:
        edit["presenter"]["item"] = takes[edit["presenter"].pop("source")]
    sound = edit.get("audio") or {}
    for key in ("voice_file", "speech_file", "music_file"):
        if sound.get(key) in takes:
            del sound[key]
    for cue in sound.get("music_cues") or ():
        if cue.get("file") in takes:
            cue["file"] = takes[cue["file"]]


def made(home: Path) -> list[str]:
    """What the check of a Plan says to a film whose every shot is made from one photo, with an invented photo and invented words. It
    works in a folder that goes away. Nothing is fetched, sent or paid: for a file that lies on the server, an empty one stands in."""
    record = films.read(home)["record"]
    if not any("make" in one for one in record["swap"]):
        return []
    with tempfile.TemporaryDirectory() as folder, unittest.mock.patch.object(film_files, "fetch", lambda *_: nothing):
        (nothing := Path(folder) / "nothing").write_bytes(b"")
        top = Workspace(Path(folder), Local(Path(folder)))
        account = accounts.create(top, name="One Photo", language=record["language"])[0]["id"]
        ws = top.for_account(account)
        picture = np.full((1440, 1080, 3), 128, np.uint8)
        alone = np.zeros((900, 1200, 4), np.uint8)
        alone[200:700, 200:1000] = 255
        ws.write(ws.path("inbox", "photo.jpg"), cv2.imencode(".jpg", picture)[1].tobytes())
        ws.write(ws.path("inbox", "alone.png"), cv2.imencode(".png", alone)[1].tobytes())
        came = films.start(top, account, home.name)
        given: dict[str, object] = {}
        for n, one in enumerate(record["swap"]):
            if "instead_of" in one or one["takes"] == "sound" or one.get("make", {}).get("is") in ("still", "photo") and "fit" not in one:
                continue
            marks = swaps.marks(str(one["at"][0].get("part") or swaps.now(films.read(home)["plan"], one) or "")) if "plan" in one["at"][0] else []
            given[one["id"]] = {"shows": SEEN} if one.get("make", {}).get("is") in ("shot", "speaker") else "inbox/alone.png" if one["takes"] in ("photo", "logo") else \
                {"accent": "#0b5c8a", "ink": "#14181c", "paper": "#f4f7f8"}.get(one["id"], "#0b5c8a") if one["takes"] == "colour" else \
                " ".join(f"{mark} Bread" for mark in marks) if len(marks) > 2 else swaps.invented(one, n)
        out = variants.plan_variants(ws, source_run=came["film"]["run"], account_id=account, dry_run=True, variants=[{"label": "one photo", "make_from": "inbox/photo.jpg", "swap": given}])["variants"][0]
    found = [f"with every shot made from one photo: {e.get('item') or e['field']}: {e['rule']}" for e in out["errors"]]
    shots = {item for one in out.get("shots") or () for item in one["items"]}
    return found + [f"with every shot made from one photo: {line}" for line in map(str, out["warnings"]) if "prompt_budget_exceeded" in line and any(f"`{item}`" in line or item in line for item in shots)]


def _measured(path: Path) -> dict:
    out: dict = {"sha256": files.sha256(path), "bytes": path.stat().st_size}
    size = media.size(path.read_bytes()) if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") else None
    if path.suffix.lower() in (".mp4", ".mov", ".webm"):
        seen = footage.shown(path) or media.movie(path)
        size = (seen["width"], seen["height"]) if seen else None
    if size:
        out |= {"width": size[0], "height": size[1]}
    if KINDS.get(path.suffix.lower()) in ("clip", "sound") and (lasts := audio.probe_duration(path)):
        out["seconds"] = round(lasts, 3)
    return out


def _board(ws: Workspace, board_id: str) -> tuple[str, dict]:
    """The Style Pack of a Board, and what the Board has beyond it."""
    line = ws.read_json(catalog.lineage_file(ws, board_id)) if catalog.lineage_file(ws, board_id).is_file() else {}
    slug = (line.get("derived_from") or {}).get("pack")
    if not slug:
        raise SystemExit("This Board was not forked from a Style Pack, so nobody else could stand the film on the same one. Make the film on a forked Board.")
    pack, own = catalog.load_pack(slug), {}
    look, style = ws.read_json(files.look_file(ws, board_id)), data.parse(files.style_file(ws, board_id))
    drawn = {k: v for k, v in {**(style.get("graphics") or {}), **{k: look[k] for k in swaps.COLOURS}}.items() if k in catalog.LOOK_PATCH_KEYS}
    if (differs := {k: v for k, v in drawn.items() if pack["look"].get(k) != v and not (k not in pack["look"] and v == catalog.DEFAULT_END_FRAME)}):
        own["look"] = differs
    manner = yaml.safe_load(catalog.manner_file(ws, board_id).read_text(encoding="utf-8")) or {}
    if (differs := {k: v for k, v in manner.items() if pack["manner"].get(k) != v}):
        own["manner"] = differs
    if style["body"].strip() != pack["style_md"]["body"].strip():
        from core import prompt
        was = prompt.parts(pack["style_md"]["body"])
        own["style_parts"] = {k: v for k, v in prompt.parts(style["body"]).items() if was.get(k) != v}
    return slug, own


def _small_film(source: Path, dest: Path) -> None:
    for quality in (27, 30, 33, 36):
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(source), "-vf", f"scale={SHOW_PX}:-2:flags=lanczos", "-c:v", "libx264", "-preset", "slow",
                           "-crf", str(quality), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-map_metadata", "-1", "-movflags", "+faststart", str(dest)])
        if dest.stat().st_size <= films.FILE_MOST * .8:
            return


def _draft(plan: dict, texts: dict[str, str], held: list[dict]) -> list[dict]:
    """A first swap list: everything that the film visibly says and shows, one entry each."""
    out: list[dict] = []

    def add(name: str, what: str, takes: str, place: dict, **more) -> None:
        name = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "swap"
        name = name if name[0].isalpha() else f"line-{name}"
        while any(one["id"] == name for one in out):
            name = f"{name[:29]}-{len(out)}"
        out.append({"id": name, "what": f"{TODO} {what}", "ask": TODO, "takes": takes, **more, "cost": "free", "at": [place]})

    for name, text in texts.items():
        if name.startswith("scenes/"):
            for line in dict.fromkeys(swaps.lines_shown(text)):
                add(line[:20], f"`{line}` in {name}", "words", {"scene": name, "text": line}, most=max(12, round(len(line) * 1.25)))
    edit = plan.get("edit") or {}
    for path, text in swaps.strings({"edit": {k: v for k, v in edit.items() if k in ("beats", "end_card", "captions")}}):
        if re.search(r"\.(?:headline|text|cta|url|label|kicker|prefix|suffix|subline|caption|value|unit|title|body|\w+_(?:value|label|note))$|(?:bullets|points|words|lines)\[\d+\]$", path):
            add(path.rsplit(".", 2)[-2 if path.endswith(".text") else -1], f"`{text}`", "words", {"plan": path}, most=max(12, round(len(text) * 1.25)))
    for item in plan["items"]:
        for key in ("text", "says", "prompt"):
            if item.get(key) and item["job"] != "speech":
                add(f"{item['id']}-words", f"what `{item['id']}` {'says' if key != 'prompt' else 'sounds like'}", "words", {"plan": f"items[{item['id']}].{key}"}, most=round(len(item[key]) * 1.25))
        for n, shot in enumerate(item.get("shots") or ()):
            add(f"{item['id']}-shot", f"what the generated shot `{item['id']}` shows", "words", {"plan": f"items[{item['id']}].shots[{n}].seen"}, most=round(len(shot["seen"]) * 1.25))
        if item.get("seen"):
            add(f"{item['id']}-seen", f"what the generated picture `{item['id']}` shows", "words", {"plan": f"items[{item['id']}].seen"}, most=round(len(item["seen"]) * 1.25))
    for one in held:
        kind = KINDS.get(Path(one["file"]).suffix)
        if kind and "item" not in one:
            add(Path(one["file"]).stem, one["file"], kind, {"media": one["file"]}, **({"seconds": one["seconds"]} if kind == "clip" else {}))
    for colour in swaps.COLOURS:
        add(colour, {"accent": "The strong colour of the brand.", "ink": "The dark colour, of the words.", "paper": "The light colour, of the ground."}[colour], "colour", {"board": colour})
    return out


def make(ws: Workspace, run_id: str, home: Path, *, base: str = "", upload: Path | None = None) -> list[str]:
    """Write the folder from a Run. Returns what a person still has to do outside of it, such as an upload."""
    state, plan = files.run(ws, run_id), copy.deepcopy(files.plan(ws, run_id))
    if plan.get("kind") != "video" or not state.get("video_outputs"):
        raise SystemExit("This Run has no finished film. Draw it first with `render` (`action: both`).")
    account = ws.read_json(ws.path("account.json")) if ws.path("account.json").is_file() else {}
    style, own = _board(ws, plan.pop("board"))
    shown, rows = runs.view(ws, run_id), {row["id"]: row for row in files.manifest(ws, run_id)["rows"]}
    plan.pop("reuse_from", None)
    for item in plan["items"]:
        item.pop("reuse_from", None)
    plan.setdefault("language", account.get("language") or "en")
    was = yaml.safe_load((home / films.RECORD).read_text(encoding="utf-8")) if (home / films.RECORD).is_file() else {}
    for old in ("scenes", "media"):
        shutil.rmtree(home / old, ignore_errors=True)
        (home / old).mkdir(parents=True)

    takes = {rows[item["row"]]["sha256"]: item["id"] for item in shown["items"] if item["row"] in rows}
    _by_item(plan.get("edit") or {}, {text: takes[sum_] for text, path in _own_files(ws, run_id, plan).items() if (sum_ := files.sha256(path)) in takes})
    renamed: dict[str, str] = {}
    beside: dict[str, dict] = {}
    for text, path in _own_files(ws, run_id, plan).items():
        name = f"{'scenes' if path.suffix.lower() == '.html' else 'media'}/{_clean(path.name)}"
        if name in renamed.values() and files.sha256(path) != files.sha256(home / name):
            name = f"{name.rpartition('.')[0]}-{files.sha256(path)[:6]}{path.suffix.lower()}"
        shutil.copyfile(path, home / name)
        renamed[text] = name
    plan = films._renamed(plan, lambda t: renamed.get(t, t))
    for page in (home / "scenes").glob("*.html"):
        text = page.read_text(encoding="utf-8")
        for path, name in renamed.items():
            text = text.replace(f"media/{Path(path).name}", name)
        page.write_text(text, encoding="utf-8")
    for item in shown["items"]:
        row = rows.get(item["row"] or "")
        if row:
            source = ws.path("runs", run_id, row["file"])
            name = f"media/take-{_clean(item['id'] + source.suffix)}"
            shutil.copyfile(source, home / name)
            beside[name] = {"what": TODO, "made_by": f"{row['model']}, {row['at'][:10]}", "ours": True, **({"shows_example": True} if source.suffix in films.SEEN else {}), "item": item["id"], "model": row["model"],
                            **{k: row[k] for k in ("width", "height", "seconds") if row.get(k)}}
    (home / films.PLAN).write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _small_film(ws.path("runs", run_id, state["video_outputs"][0]["file"]), home / films.SHOW)

    known = {one["file"]: one for one in was.get("media") or ()}
    held = []
    for path in sorted((home / "media").iterdir()):
        name = f"media/{path.name}"
        said = {k: v for k, v in known.get(name, {}).items() if k in ("what", "made_by", "ours", "shows_example", "url")}
        held.append({"file": name, **{"what": TODO, "made_by": TODO, "ours": True}, **({"shows_example": True} if path.suffix in films.SEEN else {}), **beside.get(name, {}), **said, **_measured(path)})
    texts = films.read_texts(home)
    record = {
        "version": was.get("version", "1.0.0"), "slug": home.name,
        **{key: was.get(key, TODO) for key in ("title", "summary", "works", "when")},
        "language": plan["language"], "style": style, "seconds": round(float(state["video_outputs"][0]["duration_s"]), 2), "rights": was.get("rights", RIGHTS),
        **({"board": own} if own else {}),
        "finished": {"file": films.SHOW, **{k: v for k, v in _measured(home / films.SHOW).items() if k != "seconds"}},
        "media": held, "people": was.get("people", [{"who": f"{TODO}, or [] when nobody is seen or heard", "invented": True, "in": ["media/x.mp4"]}]),
        "example": was.get("example", [{"says": f"{TODO}: every name, address, price and claim of the invented brand", "is": "name"}]),
        "swap": was.get("swap") or _draft(plan, texts, held),
    }
    for swap in record["swap"]:
        try:
            swap["cost"] = "estimate" if swaps.paid(plan, swap) else "free"
        except (LookupError, KeyError, TypeError):
            pass
    todo = _too_large(home, record, base, upload)
    (home / films.RECORD).write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True, width=170), encoding="utf-8")
    return todo


def _too_large(home: Path, record: dict, base: str, upload: Path | None) -> list[str]:
    """What is too large to ship goes out of the folder, to a public address."""
    whole = sum(p.stat().st_size for p in home.rglob("*") if p.is_file())
    todo = []
    for one in sorted(record["media"], key=lambda m: -m["bytes"]):
        if one["bytes"] <= films.FILE_MOST and whole <= films.FOLDER_MOST:
            one.pop("url", None)
            continue
        path = home / one["file"]
        name = f"{home.name}/{one['sha256'][:12]}-{path.name}"
        dest = (upload or home.parent.parent.parent / "drafts" / "film-media") / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, dest)
        whole -= one["bytes"]
        one["url"] = f"{base.rstrip('/')}/{name}" if base else one.get("url") or f"https://{TODO}/{name}"
        todo.append(f"upload {dest} to {one['url']}")
    return todo


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--account")
    parser.add_argument("--run")
    parser.add_argument("--slug")
    parser.add_argument("--check", metavar="SLUG", help="only say what is wrong with a film that is there")
    parser.add_argument("--to", type=Path, default=ROOT / "packs" / films.FOLDER, help="the folder of the films")
    parser.add_argument("--media-base", default="", help="the public https address under which the files that are too large will lie")
    parser.add_argument("--upload", type=Path, help="where to put those files (default: drafts/film-media/)")
    args = parser.parse_args()
    slug = args.check or args.slug
    if not slug or (not args.check and not (args.workspace and args.account and args.run)):
        parser.error("give --workspace, --account, --run and --slug, or --check <slug>")
    if not re.fullmatch(films.NAME, slug):
        parser.error("a slug has small letters, digits and dashes")
    home = args.to.resolve() / slug
    if not args.check:
        ws = Workspace(args.workspace, Local(args.workspace)).for_account(args.account)
        home.mkdir(parents=True, exist_ok=True)
        try:
            for one in make(ws, args.run, home, base=args.media_base, upload=args.upload):
                print("DO  ", one)
        except Refused as no:
            parser.exit(1, "\n".join(f"{e['field']}: {e['rule']}. {e['fix']}" for e in no.errors) + "\n")
    bad = films.faults(home, set(data.styles()))
    bad += made(home) if not bad and home.name in films.slugs() else []
    for one in bad:
        print("FIX ", one)
    for one in films.unchanged(films.read(home)) if not bad else []:
        print("SAYS", one)
    whole = sum(p.stat().st_size for p in home.rglob("*") if p.is_file())
    print(f"{home}: {whole / 1e6:.2f} MB in the package. " + (f"{len(bad)} thing(s) to fix." if bad else "The folder is right. Read each line after SAYS once: no swap changes it."))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
