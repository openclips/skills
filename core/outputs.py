"""The finished files of a run, and where each stands: built, stale, measured, judged.

`edit build` writes one finished file for each frame of a static plan (a panel at a size) into
`out/`, and its record into the state of the run: the engine that drew it with its version, the
fonts that were set, and the digest of everything that it was built from. Nothing here is stored
as a state. A file is **built** when its record's digest is the digest of what the frame would
be built from now, and the file still has the bytes of its record; else it is to build, or stale
with the cause. A report of `verify` is current while every file has the checksum that it
measured, and a verdict belongs to the file whose checksum it names.
"""
from __future__ import annotations

import hashlib
import re

import cv2
import numpy as np

from adapters import face as face_adapter, renderer
from core import data, files, fonts, frames
from core.workspace import Workspace

_CYRILLIC_RE = re.compile(r"[\u0400-\u052f\u1c80-\u1c8f\u2de0-\u2dff\ua640-\ua69f]")
_CYRILLIC_SCRIPT_TAG_RE = re.compile(r"\b[a-z]{2,3}[-_]cyrl\b", re.I)
_LANG_TAG_RE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*")
_CYRILLIC_PRIMARY_LANGS = frozenset({"ru", "uk", "bg", "mk", "be", "kk", "ky", "mn", "tg"})
_CYRILLIC_MULTIWORD_PREFIX_LANGS = frozenset({"ru", "uk", "bg", "mk", "kk", "ky", "mn", "tg"})
_CYRILLIC_SAMPLE = "\u0416\u0430"
_SUBJECT_CACHE: dict[str, tuple[int, int, dict | None]] = {}


def _needs_cyrillic(text_or_lang: str) -> bool:
    raw = str(text_or_lang or "").strip()
    if not raw:
        return False
    if _CYRILLIC_RE.search(raw) or _CYRILLIC_SCRIPT_TAG_RE.search(raw):
        return True
    if _LANG_TAG_RE.fullmatch(raw):
        subtags = raw.lower().replace("_", "-").split("-")
        if "latn" in subtags[1:]:
            return False
        if "cyrl" in subtags[1:]:
            return True
        if len(subtags) == 1 and raw in ("BE", "UK"):
            return False
        return subtags[0] in _CYRILLIC_PRIMARY_LANGS
    head = raw.split()[0]
    if _LANG_TAG_RE.fullmatch(head):
        subtags = head.lower().replace("_", "-").split("-")
        if "latn" in subtags[1:]:
            return False
        if "cyrl" in subtags[1:]:
            return True
        if len(subtags) >= 2 and subtags[0] in _CYRILLIC_PRIMARY_LANGS:
            return True
        if head == head.lower() and subtags[0] in _CYRILLIC_MULTIWORD_PREFIX_LANGS:
            return True
    return False


def carry_font_for(text_or_lang: str = "", *, tokens: dict | None = None) -> str:
    """Return the declarative shelf font slug for `carry` based on script or language."""
    kit_page = data.page(data.STILL)
    kit_type = kit_page.get("type") or {}
    source_tokens = tokens if isinstance(tokens, dict) else kit_type
    scripts_cfg = (kit_page.get("scripts") or {}).get(frames.CARRY)
    scripts_map = scripts_cfg if isinstance(scripts_cfg, dict) else {}

    latin_slug = str(source_tokens.get(frames.CARRY) or scripts_map.get("latin") or kit_type.get(frames.CARRY) or "")
    if not _needs_cyrillic(text_or_lang):
        return latin_slug

    if isinstance(tokens, dict) and tokens.get(frames.CARRY):
        explicit_slug = str(tokens[frames.CARRY])
        explicit_rec = data.font(explicit_slug)
        if explicit_rec and not fonts.lacks(explicit_rec, _CYRILLIC_SAMPLE):
            return explicit_slug

    declared_cyr = scripts_map.get("cyrillic")
    if isinstance(declared_cyr, str) and declared_cyr:
        cyr_rec = data.font(declared_cyr)
        if cyr_rec and not fonts.lacks(cyr_rec, _CYRILLIC_SAMPLE):
            return declared_cyr

    seen_slugs: set[str] = set()
    cursor = latin_slug
    while cursor and cursor not in seen_slugs:
        seen_slugs.add(cursor)
        rec = data.font(cursor)
        if not rec:
            break
        if not fonts.lacks(rec, _CYRILLIC_SAMPLE):
            return cursor
        cursor = str(rec.get("nearest") or "")

    for candidate in data.fonts():
        rec = data.font(candidate)
        if rec and any(s.get("style") == "italic" for s in (rec.get("styles") or ())) and not fonts.lacks(rec, _CYRILLIC_SAMPLE):
            return candidate
    return latin_slug


def _frame_carry_font(plan: dict, frame: dict, sets: dict[str, str]) -> str:
    carried_text = sets.get(frames.CARRY, "")
    if _CYRILLIC_RE.search(carried_text):
        return carry_font_for(carried_text)
    return carry_font_for(str(plan.get("language") or frame.get("language") or ""))


def used_carry_fonts(plan: dict) -> list[str]:
    """Every distinct `carry` shelf font slug required across all static frames of `plan`."""
    found: list[str] = []
    for frame in frames.of(plan):
        sets = frames.set_in(frame)
        if frames.CARRY in sets:
            slug = _frame_carry_font(plan, frame, sets)
            if slug and slug not in found:
                found.append(slug)
    return found


def _detect_subject_cached(picture_blob: bytes) -> tuple[int | None, int | None, dict | None]:
    sha = hashlib.sha256(picture_blob).hexdigest()
    if sha in _SUBJECT_CACHE:
        return _SUBJECT_CACHE[sha]
    decoded = cv2.imdecode(np.frombuffer(picture_blob, np.uint8), cv2.IMREAD_COLOR)
    if decoded is None or decoded.ndim < 2:
        return None, None, None
    img_h, img_w = int(decoded.shape[0]), int(decoded.shape[1])
    box = face_adapter.detect_face_box(decoded)
    if len(_SUBJECT_CACHE) >= 64:
        _SUBJECT_CACHE.clear()
    _SUBJECT_CACHE[sha] = (img_w, img_h, box)
    return img_w, img_h, box


def shade_width_for(
    frame_or_panel: dict,
    *,
    picture_blob: bytes | None = None,
    face_box: dict | None = None,
    size_px: tuple[int, int] | list[int] | None = None,
) -> float | None:
    """Resolve `--shade-width` percentage for layouts declaring `shade`, or None otherwise.

    Honors an explicit panel `shade_width` override (`0..1` ratio, `0..100` percent, or `'42%'`);
    otherwise clamps the layout's `default_pct` a clean margin to the left of any right-side
    YuNet subject/face box detected in `picture_blob` (or supplied in `face_box`).
    """
    if "panel" in frame_or_panel and isinstance(frame_or_panel.get("panel"), dict):
        panel = frame_or_panel["panel"]
        layout = frame_or_panel.get("layout")
        target_px = size_px or (frame_or_panel.get("size") or {}).get("px")
    else:
        panel = frame_or_panel
        layout_name = panel.get("layout")
        layout = data.layout(layout_name) if isinstance(layout_name, str) else None
        target_px = size_px

    shade_cfg = (layout or {}).get("shade") if isinstance(layout, dict) else None
    if not isinstance(shade_cfg, dict):
        return None

    raw_override = panel.get("shade_width") if isinstance(panel, dict) else None
    if raw_override is not None and not isinstance(raw_override, bool):
        if isinstance(raw_override, str):
            clean = raw_override.strip()
            if clean.endswith("%"):
                pct = float(clean[:-1])
            else:
                num = float(clean)
                pct = num * 100.0 if 0.0 < num <= 1.0 else num
        else:
            num = float(raw_override)
            pct = num * 100.0 if 0.0 < num <= 1.0 else num
        return round(min(100.0, max(0.0, pct)), 2)

    default_pct = float(shade_cfg.get("default_pct", 46.0))
    min_pct = float(shade_cfg.get("min_pct", 22.0))
    margin_pct = float(shade_cfg.get("subject_margin_pct", 8.0))

    img_w = img_h = None
    detected = face_box
    if detected is None and picture_blob:
        img_w, img_h, detected = _detect_subject_cached(picture_blob)

    if isinstance(detected, dict) and "x" in detected and "w" in detected:
        frm_w = int(target_px[0]) if (isinstance(target_px, (list, tuple)) and len(target_px) == 2) else int(img_w or 1280)
        frm_h = int(target_px[1]) if (isinstance(target_px, (list, tuple)) and len(target_px) == 2) else int(img_h or 720)
        src_w = int(img_w or detected.get("image_w") or frm_w)
        src_h = int(img_h or detected.get("image_h") or frm_h)
        scale = max(frm_w / max(1, src_w), frm_h / max(1, src_h))
        crop_x = (src_w * scale - frm_w) / 2.0
        face_left_px = float(detected["x"]) * scale - crop_x
        face_w_px = float(detected["w"]) * scale
        face_left_pct = (face_left_px / max(1, frm_w)) * 100.0
        face_center_pct = ((face_left_px + face_w_px / 2.0) / max(1, frm_w)) * 100.0
        if face_center_pct >= 35.0:
            clamped = max(min_pct, min(default_pct, face_left_pct - margin_pct))
            return round(clamped, 2)

    return round(default_pct, 2)


def scope(run_id: str) -> str:
    return f"runs/{run_id}"


def video_id(size_name: str) -> str:
    """Deterministic output id for one rendered video size."""
    return f"film-{size_name.replace('/', '-')}"


POST_BUNDLE_ID = "post-bundle"


def post_bundle_checksum(ws: Workspace, run_id: str, run: dict, plan: dict) -> str:
    """Live combined SHA-256 of `out/post.json`, every built static output PNG, and optional PDF."""
    bundle = run.get("post_bundle")
    if not isinstance(bundle, dict) or not bundle.get("file"):
        return ""
    post_path = ws.path(scope(run_id), bundle["file"])
    post_sha = files.sha256(post_path) if post_path.is_file() else ""
    if not post_sha:
        return ""
    frame_shas = {
        rec["id"]: files.sha256(ws.path(scope(run_id), rec["file"]))
        for rec in records(run, plan)
    }
    pdf_sha = ""
    if bundle.get("pdf"):
        pdf_path = ws.path(scope(run_id), bundle["pdf"])
        pdf_sha = files.sha256(pdf_path) if pdf_path.is_file() else ""
    return files.digest({"post_sha256": post_sha, "frames": frame_shas, "pdf_sha256": pdf_sha})


def post_bundle_view(ws: Workspace, run: dict, plan: dict) -> dict | None:
    """Status view of a static run's Publish Bundle (`out/post.json` + preview + optional PDF)."""
    bundle = run.get("post_bundle")
    if not isinstance(bundle, dict) and not plan.get("post"):
        return None
    run_id = run["id"]
    if not isinstance(bundle, dict):
        return {
            "id": POST_BUNDLE_ID,
            "state": "to build",
            "why": "post bundle has not been built yet",
            "approval_status": "draft",
        }
    post_path = ws.path(scope(run_id), bundle["file"])
    live_post_sha = files.sha256(post_path) if post_path.is_file() else ""
    live_combined = post_bundle_checksum(ws, run_id, run, plan)
    expected_from = files.digest({"post": plan.get("post"), "sizes": plan.get("sizes")})
    if not post_path.is_file():
        state, why = "stale", "out/post.json is missing from the workspace"
    elif live_post_sha != bundle["sha256"] or live_combined != bundle["combined_sha256"]:
        state, why = "stale", "post text or rendered media changed after the bundle was built"
    elif bundle["from"] != expected_from:
        state, why = "stale", "plan.post or sizes changed after the bundle was built"
    else:
        state, why = "built", "built from current plan.post and rendered outputs"
    said = files.verdicts(ws, run_id)["verdicts"]
    pb_verdicts = [v for v in said if v.get("output") == POST_BUNDLE_ID]
    current_v = next((v for v in reversed(pb_verdicts) if v.get("seen") == live_combined), None)
    prior_accepted = any(v.get("status") == "accepted" for v in pb_verdicts)
    if current_v and current_v.get("status") == "accepted" and state == "built":
        approval_status = "accepted"
    elif prior_accepted:
        approval_status = "needs_review"
    else:
        approval_status = "draft"
    return {
        "id": POST_BUNDLE_ID,
        "state": state,
        "why": why,
        "file": f"{scope(run_id)}/{bundle['file']}",
        "preview": f"{scope(run_id)}/{bundle['preview']}" if bundle.get("preview") else None,
        "pdf": f"{scope(run_id)}/{bundle['pdf']}" if bundle.get("pdf") else None,
        "sha256": bundle["sha256"],
        "combined_sha256": live_combined or bundle["combined_sha256"],
        "approval_status": approval_status,
        **({"verdict": current_v} if current_v else {}),
    }


def records(run: dict, plan: dict) -> list[dict]:
    """The record of each finished file that is a frame of the plan as it is now, in the plan's
    order. A record whose panel or size left the plan is no output of the run any more: nothing
    measures it and nobody judges it. A native video edit run returns its `video_outputs`."""
    if plan.get("kind") == "video" and run.get("video_outputs"):
        by_id = {record["id"]: record for record in run.get("video_outputs", ())}
        return [by_id[video_id(name)] for name in plan.get("sizes", ()) if video_id(name) in by_id]
    by_id = {record["id"]: record for record in run.get("outputs", ())}
    return [by_id[frame["id"]] for frame in frames.of(plan) if frame["id"] in by_id]


def picks(ws: Workspace, download: bool = False, tokens=None) -> dict:
    """The font that is set for each of the kit's type tokens, as things are now, or for the
    tokens of `tokens` alone. With `download`, a font that has a record and no file is
    downloaded once; else nothing is fetched."""
    return {token: fonts.choose(ws, name, download) for token, name in data.page(data.STILL)["type"].items()
            if tokens is None or token in tokens}


def used(plan: dict) -> set[str]:
    """The kit's type tokens that set a word in some frame of a static plan."""
    return {token for frame in frames.of(plan) for token in frames.set_in(frame)}


def is_native_panel(plan: dict, panel: dict) -> bool:
    """Whether a static panel renders through the native v2 compositor rather than the HTML layout shell."""
    if isinstance(panel.get("layout"), str) and panel["layout"]:
        return False
    if panel.get("assets") or panel.get("logo_placement"):
        return True
    by_id = {it["id"]: it for it in plan.get("items", ()) if isinstance(it, dict) and "id" in it}
    for ref in panel.get("refs") or ():
        src = by_id.get(ref)
        if src and src.get("job") == "image" and str(src.get("mode") or "").strip().lower() in ("compose", "rerender"):
            return True
    return False


def needs(ws: Workspace, plan: dict, frame: dict, rows: dict, chosen: dict | None = None) -> dict:
    """Everything that one frame is built from, as things are now: the manifest row of its
    picture (None while no picture is made), the exact file that it places, the board's three
    colours, the font that is set for each of the kit's type tokens, and the digest of all of it.
    `rows` gives the current manifest row of each item. `chosen` is the fonts as a build chose
    them, after its one download; without it they are read as they lie, and nothing is fetched."""
    board_id = plan["board"]
    row = rows.get(frame["picture"]) if frame["picture"] else None
    logo = None
    if frame["logo"]:
        asset = files.asset(ws, board_id, frame["logo"])
        path = files.exact_file(ws, board_id, asset)
        logo = {"asset": asset["id"], "file": ws.rel(path), "sha256": files.sha256(path)}
    colours, warning = frames.look(ws, board_id)
    own = data.font(colours.pop("font", ""))
    sets = frames.set_in(frame)   # only a font that sets a word of this frame is part of it
    base_chosen = picks(ws, tokens=sets) if chosen is None else chosen
    chosen = {token: pick for token, pick in base_chosen.items() if token in sets}
    if frames.CARRY in sets:
        want_carry = _frame_carry_font(plan, frame, sets)
        if chosen.get(frames.CARRY, {}).get("asked") != want_carry:
            chosen[frames.CARRY] = fonts.choose(ws, want_carry, download=False)
    if own and frames.DISPLAY in sets and not fonts.lacks(own, sets[frames.DISPLAY]):     # the Board has a font of its own for what is read large
        chosen[frames.DISPLAY] = fonts.choose(ws, own["font"], download=False)
    kit = data.page(data.STILL)
    native = is_native_panel(plan, frame["panel"])
    digest = files.digest({
        "panel": frame["panel"], "size": frame["size"], "layout": frame["layout"],
        "page": hashlib.sha256(kit["html"].encode()).hexdigest(), "look": colours, "language": plan.get("language"),
        "picture": row["sha256"] if row else None, "logo": logo["sha256"] if logo else None,
        "fonts": {token: (pick["set"] or {}).get("sha256") for token, pick in chosen.items()},
        "engine": ["native", "2.0"] if native else [renderer.ENGINE, renderer.VERSION]})
    return {"row": row, "logo": logo, "colours": colours, "look_warning": warning, "fonts": chosen, "digest": digest, "native": native}


def current(ws: Workspace, run_id: str, record: dict | None, digest: str) -> tuple[str, str]:
    """Where one frame's finished file stands, and why: `built`, `to build` or `stale`."""
    if record is None:
        return "to build", "it is not built yet"
    path = ws.path(scope(run_id), record["file"])
    if not path.is_file():
        return "stale", "its file is gone from the workspace"
    if files.sha256(path) != record["sha256"]:
        return "stale", "its file changed after it was built"
    if files.sha256(ws.path(scope(run_id), record["measure"]["file"])) != record["measure"]["sha256"]:
        return "stale", "its measured still is gone or changed, so nothing can measure it"
    if record["from"] != digest:
        return "stale", "the plan, the picture, the board's look, the layout or a font changed after it was built"
    return "built", "built from the plan and the board as they are now"


def view(ws: Workspace, run: dict, plan: dict, rows: dict) -> dict:
    """The finished files of a run as every answer shows them: each frame with its state, the
    last report of `verify` and whether it still holds, and the verdict on each file as it is now."""
    by_id = {record["id"]: record for record in run.get("outputs", ())}
    shown = []
    for frame in frames.of(plan):
        record = by_id.get(frame["id"])
        state, why = current(ws, run["id"], record, needs(ws, plan, frame, rows)["digest"])
        shown.append({"id": frame["id"], "panel": frame["panel"]["id"], "size": frame["size"]["name"], "state": state, "why": why,
                      "file": f"{scope(run['id'])}/{record['file']}" if record else None,
                      "sha256": record["sha256"] if record else None,
                      **({key: record[key] for key in ("engine", "version", "fonts")} if record else {})})
    pb_view = post_bundle_view(ws, run, plan)
    return {"outputs": shown, **({"post_bundle": pb_view} if pb_view is not None else {}), **judged(ws, run["id"], shown)}


CHANGED = "the person changed the film on the preview page after this file was made"


SMALL = 8_000_000     # bytes: a larger file is not read each time that somebody looks at a run
OLDER = "the plan, a scene, a take or the look changed after this film was made"


def made_of(ws: Workspace, run_id: str, plan: dict) -> str:
    """What the film of a Run is made of, as a short code: its plan, what each file that the plan names holds, the takes, which of
    them the person picked, and the look of its Board. Another code is another film. A large clip counts by its size, because its
    checksum stands in its row. The words of the post stand beside the film and not in it."""
    board = ("boards", str(plan.get("board") or "none"))
    named = {files.manifest_file(ws, run_id), *(ws.path(*board, *rest) for rest in (("style.md",), ("manner.yaml",), ("style", "look.json")))}

    def texts(x):
        if isinstance(x, str):
            yield x
        elif isinstance(x, (dict, list)):
            for value in x.values() if isinstance(x, dict) else x:
                yield from texts(value)

    for text in set(texts(plan)):
        if len(text) < 300 and "." in text and "\n" not in text:   # a scene is named from the folder of the run
            named |= {path for name in (text, f"runs/{run_id}/{text}") if (path := files.there(ws, name))}
    holds = [[ws.rel(path), size if (size := path.stat().st_size) > SMALL else files.sha256(path)] for path in sorted(named) if path.is_file()]
    return files.digest([{key: value for key, value in plan.items() if key != "post"}, files.run(ws, run_id).get("picks") or {}, holds])[:16]


def as_made(record: dict, now: str = "") -> dict:
    """The record of a video that is what the film is now: it was made of the same, whatever changed and went back meanwhile."""
    return {**{key: value for key, value in record.items() if key != "changed"}, **({"made_of": now} if now else {})}


def video_view(ws: Workspace, run: dict, plan: dict) -> dict:
    """View of rendered video outputs for an edited `kind: video` run."""
    by_id = {record["id"]: record for record in run.get("video_outputs", ())}
    now = made_of(ws, run["id"], plan) if any(record.get("made_of") for record in by_id.values()) else None     # a film of an earlier version does not know it
    shown = []
    for size_name in plan.get("sizes", ()):
        out_id = video_id(size_name)
        record = by_id.get(out_id)
        if record is None:
            state, why = "to build", "it is not rendered yet"
        else:
            path = ws.path(scope(run["id"]), record["file"])
            if not path.is_file():
                state, why = "stale", "its video file is gone from the workspace"
            elif files.sha256(path) != record["sha256"]:
                state, why = "stale", "its video file changed after it was built"
            elif record.get("changed"):
                state, why = "stale", CHANGED
            elif record.get("made_of", now) != now:
                state, why = "stale", OLDER
            else:
                state, why = "built", "rendered from the compiled timeline"
        shown.append({
            "id": out_id, "size": size_name, "state": state, "why": why,
            "file": f"{scope(run['id'])}/{record['file']}" if record else None,
            "sha256": record["sha256"] if record else None,
            **({key: record[key] for key in ("engine", "version", "duration_s", "fallback")} if record else {}),
        })
    pb_view = post_bundle_view(ws, run, plan)
    return {"outputs": shown, **({"post_bundle": pb_view} if pb_view is not None else {}), **judged(ws, run["id"], shown)}


def judged(ws: Workspace, run_id: str, shown: list[dict]) -> dict:
    """For the finished outputs of a run as an answer shows them: the last report of `verify`
    and whether it still holds, the verdict on each file as it is now, and the files that wait
    for a person."""
    built = {out["id"]: out["sha256"] for out in shown if out["state"] == "built"}
    report = files.report(ws, run_id)
    measured = None
    if report:
        holds = bool(shown) and all(out["state"] == "built" for out in shown) and report["outputs"] == built
        measured = {"status": report["status"], "holds": holds, "at": report["at"],
                    "failed": [row for row in report["rows"] if row["status"] == "fail"]}
    said = files.verdicts(ws, run_id)["verdicts"]
    found = {out["id"]: next((v for v in reversed(said) if v["output"] == out["id"] and v["seen"] == out["sha256"]), None)
             for out in shown}
    return {"report": measured, "verdicts": {name: v for name, v in found.items() if v},
            "waits": [out["id"] for out in shown if out["state"] == "built" and not found[out["id"]]]}
