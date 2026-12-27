"""The drawing of a run's finished files (static stills or compiled videos/episodes): one piece
of work that outlives the call that asked for it, as a paid job does. `render` (`action: build`)
asks for it, the host starts it after the call (`host.spawn`: a child process on the laptop), and
the call waits for it `WAIT_S` seconds at most. A drawing that takes longer goes on, and the next
call finds it done or still drawing.

It holds the run's lease only for a moment: at its start, to read what is to be drawn, and at
its end, to keep what was drawn. Never while a font is downloaded or the engine draws/renders, so
no call holds a run for longer than its lease states (`workspace.LEASE_S`). Its own lease says
that it is alive, and its record (`edit/drawing.json`) where it stands: `drawing`, then `done`
with what it built, or `failed` with the errors that stopped it. A worker that died leaves a
record that says `drawing` while nobody holds its lease: the next call asks for a new drawing,
which draws from the files, so nothing is lost but time.

What it draws:
- For static runs: each frame of the plan (a panel at a size) whose finished file is not built as
  things are now, from the layout's page, with the fonts of the kit's shelf loaded from their
  files, the raw picture of its row and the board's exact file, each copied byte for byte. A raw
  picture whose bytes are not those of its row is refused, and so is a frame whose font report
  says that a face was not loaded from its file: a font of the machine would have set its words.
- For video runs: compiled single-timeline videos or multi-chapter episodes (`core/video_build.py`),
  staging each MP4 and committing `out/*.mp4` and `run.json` under the brief end lease.
"""
from __future__ import annotations

import hashlib
import re
import shutil

import cv2
import numpy as np

from adapters import pictures, renderer
from core import data, files, fonts, frames, media, outputs, plans, runs, social_copy, video_build, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

WORK = "draw-"   # the name of a drawing as the host starts it: this, then the run's id
GRACE_S = 20.0   # how long a worker that was asked for may take to start and take up its drawing
DRAW_S = 3600.0  # the longest a worker may hold its drawing, as its lease states: the run's own lease it holds for moments
START_S = 2.0    # how long a worker waits for the drawing's lease: a reader may hold it for a moment
COMP = "comp"    # the folder of one page while it is drawn; it is removed when the stills are taken


def work(run_id: str) -> str:
    """The name of a run's drawing, as `host.spawn` takes it."""
    return f"{WORK}{run_id}"


def of(name: str) -> str | None:
    """The run whose drawing a name of `work` is, or None for another name."""
    found = re.fullmatch(rf"{re.escape(WORK)}({files.RUN_ID})", name)
    return found.group(1) if found else None


def _lease(ws: Workspace, run_id: str) -> str:
    base = f"{runs.scope(run_id)}/draw"
    return f"accounts/{ws.account_id}/{base}" if ws.account_id else base


def on(ws: Workspace, run_id: str) -> dict | None:
    """The record of the run's last drawing as it reads now, or None when none was asked for. A
    record that says `drawing` while no worker holds the drawing, and none can still be on its
    way to take it up, reads as `gone`: its worker died."""
    record = files.drawing(ws, run_id)
    if record is None or record["state"] != "drawing":
        return record
    held = ws.host.lease(_lease(ws, run_id), DRAW_S, wait=0)
    if held is None:
        return record   # a worker draws it now
    held.release()
    record = files.drawing(ws, run_id)   # it may have ended between the two looks
    if record is None or record["state"] != "drawing" or (not record["taken"] and workspace.age(record["asked"]) < GRACE_S):
        return record
    return {**record, "state": "gone"}


def ask(
    ws: Workspace,
    run_id: str,
    *,
    kind: str | None = None,
    requested_engine: str | None = None,
    plan_digest: str | None = None,
) -> None:
    """Write that a drawing is asked for. The caller holds the run's lease, and starts the worker after it."""
    at = workspace.now()
    if plan_digest is None:
        try:
            plan_digest = files.digest(files.plan(ws, run_id))
        except Exception:
            plan_digest = ""
    record: dict = {
        "version": files.DRAWING_VERSION,
        "state": "drawing",
        "asked": at,
        "taken": "",
        "at": at,
        "plan_digest": plan_digest,
    }
    if kind is not None:
        record["kind"] = kind
    if requested_engine is not None:
        record["requested_engine"] = requested_engine
    files.save_drawing(ws, run_id, record)


def record_failure(ws: Workspace, run_id: str, errors: list[dict], *, plan_digest: str | None = None) -> None:
    """Persist a deterministic synchronous render failure so `where.run_next()` does not loop identically."""
    at = workspace.now()
    if plan_digest is None:
        try:
            plan_digest = files.digest(files.plan(ws, run_id))
        except Exception:
            plan_digest = ""
    files.save_drawing(ws, run_id, {
        "version": files.DRAWING_VERSION,
        "state": "failed",
        "asked": at,
        "taken": at,
        "at": at,
        "plan_digest": plan_digest,
        "errors": list(errors),
        "built": [],
        "warnings": [],
        "files": [],
        "answered": True,
    })


def answered(ws: Workspace, run_id: str, record: dict) -> None:
    """Write that a call gave the end of a drawing as its answer, so the next call does not give it again."""
    files.save_drawing(ws, run_id, {**record, "answered": True})


def run(ws: Workspace, run_id: str, wait: float = 0.0) -> dict | None:
    """Take up the drawing of a run and draw it to its end. None when another worker still holds
    it after `wait` seconds, or when no drawing is asked for. What stops it is written into its
    record, never only into a log."""
    held = ws.host.lease(_lease(ws, run_id), DRAW_S, wait=wait)
    if held is None:
        return None
    try:
        record = files.drawing(ws, run_id)
        if record is None or record["state"] != "drawing":
            return record
        record = {**record, "taken": workspace.now()}
        files.save_drawing(ws, run_id, record)
        try:
            kind = record.get("kind") or files.plan(ws, run_id).get("kind")
            if kind == "video":
                requested_engine = record.get("requested_engine") or "auto"
                done = {
                    "kind": "video",
                    **video_build.draw_video(ws, run_id, requested_engine=requested_engine),
                    "state": "done",
                    "errors": [],
                }
            else:
                done = {**_draw_all(ws, run_id), "state": "done", "errors": []}
        except Refused as no:
            done = {"state": "failed", "errors": no.errors, "built": [], "warnings": [], "files": []}
        except Exception as e:   # a fault of the platform still ends the drawing, with what broke
            done = {"state": "failed", "built": [], "warnings": [], "files": [],
                    "errors": [fault("internal", "", "a drawing ends with its files or with what stopped it", f"{type(e).__name__}: {e}",
                                     "Inspect the fault above and fix the plan or composition before calling `render` (`action: build`) again.")]}
        record = {**record, **done, "at": workspace.now()}
        files.save_drawing(ws, run_id, record)
        return record
    finally:
        held.release()


def _draw_all(ws: Workspace, run_id: str) -> dict:
    """Draw every frame that is not built as things are now, and keep what was drawn. The engine
    is asked for its version and the fonts are chosen (a missing file is downloaded once) before
    the run is held; the frames are drawn after it was let go."""
    plan = files.plan(ws, run_id)
    if plan.get("kind") != "static":
        raise Refused(fault("time", "run", "`edit_build` lays out a static output", plan.get("kind"),
                            "Call it on a run whose plan has `kind` set to static."))
    if (errors := plans.check(ws, plan)["errors"]):
        raise Refused(*errors)
    if (errors := plans.machine(ws, plan)["errors"]):   # the engine at its version, and a record for every font
        raise Refused(*errors)
    # The fonts are chosen once for the whole drawing: a missing file is downloaded once, or replaced once.
    chosen = outputs.picks(ws, download=True, tokens=outputs.used(plan))
    for carry_slug in outputs.used_carry_fonts(plan):
        if chosen.get(frames.CARRY, {}).get("asked") != carry_slug:
            fonts.choose(ws, carry_slug, download=True)
    with ws.lease(runs.scope(run_id)):
        todo, warnings = _todo(ws, run_id, chosen)
    drawn = [_draw(ws, run_id, frame, needs) for frame, needs in todo]
    with ws.lease(runs.scope(run_id)):
        return _keep(ws, run_id, chosen, drawn, warnings)


def _todo(ws: Workspace, run_id: str, chosen: dict) -> tuple[list, list[str]]:
    """The frames that are to be drawn as things are now, each with what it is built from, and
    the warnings of the whole build. A font that no file stands for, a letter that the font which
    stands in lacks, and a raw picture whose bytes are not those of its row are refused here,
    before anything is drawn."""
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    checked = plans.check(ws, plan)
    if checked["errors"]:
        raise Refused(*checked["errors"])
    rows, kept = rows_of(ws, run, plan, checked), {record["id"]: record for record in run.get("outputs", ())}
    todo, warnings = [], []
    for frame in frames.of(plan):
        needs = outputs.needs(ws, plan, frame, rows, chosen)
        warnings += [w for w in (needs["look_warning"], *(pick["warning"] for pick in needs["fonts"].values())) if w]
        if (lost := [token for token, pick in needs["fonts"].items() if pick["set"] is None]):
            raise Refused(fault("machine", "fonts", "a font of the shelf has a file on this machine", lost,
                                " ".join(needs["fonts"][token]["warning"] for token in lost) +
                                " Put the font files of the kit back on this machine."))
        _letters(frame, needs["fonts"])
        if frame["picture"] and needs["row"] is None:
            warnings.append(f"{frame['id']} is built on a bare ground: `{frame['picture']}` is not made yet. "
                            "Call `generate_start`, and build again when the picture is made.")
        if outputs.current(ws, run_id, kept.get(frame["id"]), needs["digest"])[0] != "built":
            if needs["row"]:
                _raw(ws, run_id, needs["row"])
            todo.append((frame, needs))
    return todo, list(dict.fromkeys(warnings))


def rows_of(ws: Workspace, run: dict, plan: dict, checked: dict) -> dict:
    """The current manifest row of each item of a run whose plan passed its check."""
    return runs.current_rows(runs.stand(ws, run, plan, checked)["items"], files.manifest(ws, run["id"])["rows"])


def _size_supports_pdf(size_name: str) -> bool:
    """Return True when a declarative size name belongs to a channel with `post.supports_pdf_carousel`."""
    if not isinstance(size_name, str) or "/" not in size_name:
        return False
    ch = data.channel(size_name.partition("/")[0])
    post_cfg = ch.get("post") if isinstance(ch, dict) else None
    return bool(isinstance(post_cfg, dict) and post_cfg.get("supports_pdf_carousel"))


def _plan_needs_pdf(plan: dict) -> bool:
    """Return True when `plan` has >= 2 panels and targets at least one PDF-carousel-capable channel size."""
    if not isinstance(plan, dict):
        return False
    panels = [it for it in plan.get("items", ()) if isinstance(it, dict) and it.get("job") == "panel"]
    if len(panels) < 2:
        return False
    return any(_size_supports_pdf(size_name) for size_name in (plan.get("sizes") or ()))


def _build_post_bundle(
    ws: Workspace,
    run_id: str,
    plan: dict,
    records: list[dict],
) -> tuple[dict | None, list[str]]:
    """Build `out/post.json`, `out/preview.html`, and optional multi-page `out/carousel.pdf`."""
    needs_pdf = _plan_needs_pdf(plan)
    if not plan.get("post") and not needs_pdf:
        return None, []
    written: list[str] = []
    pdf_rel: str | None = None
    pdf_sha = ""
    pdf_record: dict | None = None
    if needs_pdf:
        pdf_sizes = [s for s in (plan.get("sizes") or ()) if _size_supports_pdf(s)]
        chosen_size = next(
            (s for s in pdf_sizes if any(r.get("size") == s for r in records)),
            None,
        )
        pdf_records = [r for r in records if r.get("size") == chosen_size] if chosen_size else list(records)
        blobs: list[bytes] = []
        for rec in pdf_records:
            img_path = ws.path(runs.scope(run_id), rec["file"])
            if img_path.is_file():
                blobs.append(img_path.read_bytes())
        if blobs:
            pdf_bytes = pictures.images_to_pdf(blobs)
            pdf_rel = "out/carousel.pdf"
            pdf_path = ws.path(runs.scope(run_id), pdf_rel)
            ws.write(pdf_path, pdf_bytes)
            pdf_sha = files.sha256(pdf_path)
            pdf_record = {"file": pdf_rel, "sha256": pdf_sha, "pages": len(blobs)}
            written.append(pdf_rel)

    bundle = social_copy.build_publish_bundle(run_id, plan, records, pdf_record=pdf_record)
    post_rel = "out/post.json"
    post_path = ws.path(runs.scope(run_id), post_rel)
    ws.write_json(post_path, bundle)
    written.append(post_rel)

    preview_rel = "out/preview.html"
    preview_path = ws.path(runs.scope(run_id), preview_rel)
    preview_html = social_copy.render_post_preview_html(
        run_id,
        plan,
        bundle,
        verify_report=files.report(ws, run_id),
    )
    ws.write(preview_path, preview_html)
    written.append(preview_rel)

    post_sha = files.sha256(post_path)
    frame_shas = {
        rec["id"]: files.sha256(ws.path(runs.scope(run_id), rec["file"]))
        for rec in records
    }
    combined_sha = files.digest({
        "post_sha256": post_sha,
        "frames": frame_shas,
        "pdf_sha256": pdf_sha,
    })
    post_bundle_record = {
        "id": outputs.POST_BUNDLE_ID,
        "file": post_rel,
        "sha256": post_sha,
        "combined_sha256": combined_sha,
        "preview": preview_rel,
        "pdf": pdf_rel,
        "pdf_sha256": pdf_sha or None,
        "from": files.digest({"post": plan.get("post"), "sizes": plan.get("sizes")}),
        "at": workspace.now(),
    }
    return post_bundle_record, written


def _keep(ws: Workspace, run_id: str, chosen: dict, drawn: list[dict], warnings: list[str]) -> dict:
    """Keep each frame that was drawn from what its frame is built from now: its finished file,
    its measured still and its record. A frame whose plan, picture or look changed while it was
    drawn is not kept; the next build draws it again."""
    run, plan = files.run(ws, run_id), files.plan(ws, run_id)
    checked = plans.check(ws, plan)
    if checked["errors"]:   # the plan or the board changed while it was drawn, and the plan does not pass now: nothing changes
        raise Refused(*checked["errors"])
    listed, rows = frames.of(plan), rows_of(ws, run, plan, checked)
    digests = {frame["id"]: outputs.needs(ws, plan, frame, rows, chosen)["digest"] for frame in listed}
    fresh = {made["record"]["id"]: made for made in drawn if digests.get(made["record"]["id"]) == made["record"]["from"]}
    warnings = warnings + [f"{made['record']['id']} was drawn from a plan or a picture that changed while it was drawn, so it is "
                           "not kept. Call `render` (`action: build`) again." for made in drawn if made["record"]["id"] not in fresh]
    kept = {record["id"]: record for record in run.get("outputs", ())}
    written, records = [], []
    for frame in listed:
        made = fresh.get(frame["id"])
        if made:
            ws.write(ws.path(runs.scope(run_id), made["record"]["file"]), made["out"])
            ws.write(ws.path(runs.scope(run_id), made["record"]["measure"]["file"]), made["still"])
            written += [made["record"]["file"], made["record"]["measure"]["file"]]
        if (record := made["record"] if made else kept.get(frame["id"])):
            records.append(record)
    needs_pdf = _plan_needs_pdf(plan)
    needs_bundle = bool(plan.get("post") or needs_pdf)
    pb_view = outputs.post_bundle_view(ws, run, plan) if needs_bundle else None
    pdf_missing = needs_pdf and not bool((run.get("post_bundle") or {}).get("pdf"))
    rebuild_bundle = needs_bundle and (
        bool(fresh)
        or records != run.get("outputs", [])
        or pb_view is None
        or pb_view.get("state") != "built"
        or pdf_missing
    )
    save_needed = records != run.get("outputs", [])
    updated_run = {**run, "outputs": records} if save_needed else dict(run)
    built_ids = list(fresh)
    if rebuild_bundle:
        pb_record, pb_written = _build_post_bundle(ws, run_id, plan, records)
        if pb_record is not None:
            updated_run["post_bundle"] = pb_record
            written += pb_written
            built_ids.append(outputs.POST_BUNDLE_ID)
            save_needed = True
    elif not needs_bundle and "post_bundle" in updated_run:
        updated_run.pop("post_bundle", None)
        save_needed = True
    if save_needed:
        files.save_run(ws, updated_run)
        written.append("run.json")
    return {"built": built_ids, "warnings": list(dict.fromkeys(warnings)),
            "files": [f"{runs.scope(run_id)}/{name}" for name in written]}


def _letters(frame: dict, chosen: dict) -> None:
    """A font that stands in for another must hold every letter that it sets: the plan was
    checked against the font that was asked for. A letter that it lacks is refused, because a
    browser would set that letter in a font of the machine and say nothing."""
    errors = []
    for token, text in frames.set_in(frame).items():
        pick = chosen[token]
        if pick["warning"] and (lacking := fonts.lacks(pick["set"], text)):
            errors.append(fault("font", f"fonts.{pick['asked']}", f"every letter of a line is in the font that sets it: "
                                f"{pick['set']['family']}, which stands in for {pick['asked']}", "".join(lacking),
                                f"{pick['warning']} It does not hold {' '.join(lacking)}. Put the file of {pick['asked']} back on "
                                "this machine, or write the words without those letters."))
    if errors:
        raise Refused(*errors)


def _raw(ws: Workspace, run_id: str, row: dict) -> bytes:
    """The bytes of a raw picture, when they are those of its row. Else it is refused: the frame
    would show a picture that no row, no job and no yes stands behind."""
    path = ws.path(runs.scope(run_id), row["file"])
    blob = path.read_bytes() if path.is_file() else b""
    if hashlib.sha256(blob).hexdigest() != row["sha256"]:
        got = "the file is gone" if not path.is_file() else f"its checksum is {hashlib.sha256(blob).hexdigest()[:12]}"
        raise Refused(fault("file", row["item"], "a frame shows a raw picture only with the bytes of its row in the manifest",
                            got, f"{runs.scope(run_id)}/{row['file']} is not the picture that its row {row['id']} records "
                            f"(checksum {row['sha256'][:12]}). Put that file back as it was made; or change the item "
                            f"`{row['item']}` in the plan with `plan_check`, so that a new picture is made."))
    return blob


def _draw(ws: Workspace, run_id: str, frame: dict, needs: dict) -> dict:
    """Draw one frame: its record, and the bytes of its finished file and of its measured still.
    A layout-less native panel renders directly in code (fitting exact target pixels and optionally
    compositing the exact raster logo with contrast protection). Otherwise the layout page is drawn
    in its own folder, which is removed again afterwards."""
    if needs.get("native"):
        return _still_native(ws, run_id, frame, needs)
    comp = files.edit_folder(ws, run_id) / f"{COMP}-{frame['id']}"
    shutil.rmtree(comp, ignore_errors=True)
    try:
        return _still(ws, run_id, frame, needs, comp)
    finally:
        shutil.rmtree(comp, ignore_errors=True)


def recomposite_native_logo(
    ws: Workspace,
    run_id: str,
    plan: dict,
    record: dict,
    *,
    exclude_corners: list[str] | tuple[str, ...] = (),
    corner: str = "auto",
) -> dict | None:
    """Zero-cost secondary-corner logo re-composite for a native static panel from its existing raw picture.

    Reuses the already-generated image in `record["picture"]` (spending $0 on image generation),
    re-fits the exact canvas, and runs `adapters.pictures.composite_logo` excluding failed corners.
    Writes the updated PNG + `.measure.png` in place and returns the updated output `record`, or
    `None` if the output is not a native panel with a raw picture and code-composited logo.
    """
    if record.get("engine") != "native" or not record.get("logo") or not record.get("picture"):
        return None
    size = frames.size(record["size"])
    if size is None:
        return None
    width, height = [int(v) for v in size["px"]]
    scope = runs.scope(run_id)
    pic_rel = record["picture"].get("file")
    if not pic_rel:
        return None
    raw_path = ws.path(scope, pic_rel)
    if not raw_path.is_file():
        return None
    logo_rel = record["logo"].get("file")
    if not logo_rel:
        return None
    logo_path = ws.path(logo_rel)
    if not logo_path.is_file():
        return None

    panel_cfg = next(
        (it for it in (plan.get("items") or ()) if isinstance(it, dict) and it.get("id") == record.get("panel")),
        {},
    )
    out = pictures.fit_canvas(raw_path.read_bytes(), (width, height))
    logo_bytes = logo_path.read_bytes()
    if logo_path.suffix.lower() == ".svg":
        logo_bytes = pictures.rasterize_svg(logo_bytes)
    avoid_boxes = [
        c["box"]
        for c in (size.get("covered") or ())
        if isinstance(c, dict) and isinstance(c.get("box"), list) and len(c["box"]) == 4
    ]
    out, comp_info = pictures.composite_logo(
        out,
        logo_bytes,
        corner=corner,
        safe_box=size.get("safe"),
        avoid_boxes=avoid_boxes,
        exclude_corners=list(exclude_corners),
        max_width_pct=float(panel_cfg.get("logo_max_width_pct") or 0.22),
        pill_bg=panel_cfg.get("logo_pill_bg"),
    )

    still_canvas = np.zeros((height, width, 3), dtype=np.uint8)
    px0, py0, px1, py1 = comp_info["paste_box"]
    colour = frames.FLAT[0]
    bgr = (int(colour[5:7], 16), int(colour[3:5], 16), int(colour[1:3], 16))
    cv2.rectangle(still_canvas, (px0, py0), (max(px0, px1 - 1), max(py0, py1 - 1)), bgr, thickness=-1)
    ok, still_buf = cv2.imencode(".png", still_canvas)
    if not ok:
        raise RuntimeError("failed to encode native measured still")
    still = still_buf.tobytes()

    out_path = ws.path(scope, record["file"])
    still_path = ws.path(scope, record["measure"]["file"])
    ws.write(out_path, out)
    ws.write(still_path, still)

    out_w, out_h = media.size(out) or (width, height)
    placed = {
        **record["logo"],
        "width": comp_info["logo_width"],
        "height": comp_info["logo_height"],
        "placement": comp_info,
    }
    return {
        **record,
        "sha256": hashlib.sha256(out).hexdigest(),
        "bytes": len(out),
        "width": out_w,
        "height": out_h,
        "logo": placed,
        "measure": {
            **record["measure"],
            "sha256": hashlib.sha256(still).hexdigest(),
            "slots": {"logo": {"type": "logo", "colour": colour}},
        },
        "at": workspace.now(),
    }


def _still_native(ws: Workspace, run_id: str, frame: dict, needs: dict) -> dict:
    """Finalize one AI-native layout-less static panel: exact pixel fit + optional pixel-true logo composite."""
    width, height = [int(v) for v in frame["size"]["px"]]
    if needs["row"] is not None:
        raw_picture = _raw(ws, run_id, needs["row"])
        out = pictures.fit_canvas(raw_picture, (width, height))
    else:
        ink = str((needs.get("colours") or {}).get("ink") or "#10141c").lstrip("#")
        bgr = (int(ink[4:6], 16), int(ink[2:4], 16), int(ink[0:2], 16)) if len(ink) == 6 else (28, 20, 16)
        ok_bg, bg_buf = cv2.imencode(".png", np.full((height, width, 3), bgr, dtype=np.uint8))
        if not ok_bg:
            raise RuntimeError("failed to encode bare native ground")
        out = bg_buf.tobytes()
    still_canvas = np.zeros((height, width, 3), dtype=np.uint8)
    placed = None
    flat: dict = {}
    if needs["logo"]:
        source = ws.path(needs["logo"]["file"])
        logo_bytes = source.read_bytes()
        if source.suffix.lower() == ".svg":
            logo_bytes = pictures.rasterize_svg(logo_bytes)
        avoid_boxes = [
            c["box"]
            for c in (frame["size"].get("covered") or ())
            if isinstance(c, dict) and isinstance(c.get("box"), list) and len(c["box"]) == 4
        ]
        panel_cfg = frame["panel"]
        out, comp_info = pictures.composite_logo(
            out,
            logo_bytes,
            corner=str(panel_cfg.get("logo_placement") or "auto"),
            safe_box=frame["size"].get("safe"),
            avoid_boxes=avoid_boxes,
            max_width_pct=float(panel_cfg.get("logo_max_width_pct") or 0.22),
            pill_bg=panel_cfg.get("logo_pill_bg"),
        )
        px0, py0, px1, py1 = comp_info["paste_box"]
        colour = frames.FLAT[0]
        bgr = (int(colour[5:7], 16), int(colour[3:5], 16), int(colour[1:3], 16))
        cv2.rectangle(still_canvas, (px0, py0), (max(px0, px1 - 1), max(py0, py1 - 1)), bgr, thickness=-1)
        flat["logo"] = {"type": "logo", "colour": colour}
        placed = {
            **needs["logo"],
            "sha256": files.sha256(source),
            "width": comp_info["logo_width"],
            "height": comp_info["logo_height"],
            "placement": comp_info,
        }
    ok, still_buf = cv2.imencode(".png", still_canvas)
    if not ok:
        raise RuntimeError("failed to encode native measured still")
    still = still_buf.tobytes()
    out_w, out_h = media.size(out) or (width, height)
    scope = ws.path(runs.scope(run_id))
    out_path = files.out_folder(ws, run_id) / f"{frame['id']}.png"
    still_path = files.edit_folder(ws, run_id) / f"{frame['id']}.measure.png"
    record = {
        "id": frame["id"],
        "panel": frame["panel"]["id"],
        "size": frame["size"]["name"],
        "file": out_path.relative_to(scope).as_posix(),
        "sha256": hashlib.sha256(out).hexdigest(),
        "bytes": len(out),
        "width": out_w,
        "height": out_h,
        "engine": "native",
        "version": "2.0",
        "fonts": [],
        "layout": None,
        "picture": {key: needs["row"][key] for key in ("id", "file", "sha256")} if needs["row"] else None,
        "logo": placed,
        "measure": {
            "file": still_path.relative_to(scope).as_posix(),
            "sha256": hashlib.sha256(still).hexdigest(),
            "slots": flat,
        },
        "from": needs["digest"],
        "at": workspace.now(),
    }
    return {"record": record, "out": out, "still": still}


def _still(ws: Workspace, run_id: str, frame: dict, needs: dict, comp) -> dict:
    (comp / "assets").mkdir(parents=True)
    (comp / "fonts").mkdir()
    (comp / "vendor").mkdir()
    for path in data.vendor_dir().glob("*.js"):
        shutil.copyfile(path, comp / "vendor" / path.name)
    set_ = {token: pick["set"] for token, pick in needs["fonts"].items()}
    for pick in needs["fonts"].values():
        shutil.copyfile(pick["file"], comp / "fonts" / pick["set"]["file"])
    picture = logo = None
    raw_picture: bytes | None = None
    if needs["row"]:
        picture = f"assets/picture{ws.path(runs.scope(run_id), needs['row']['file']).suffix}"
        raw_picture = _raw(ws, run_id, needs["row"])
        ws.write(comp / picture, raw_picture)   # the bytes of its row, checked as they are copied
    placed = None
    if needs["logo"]:
        source = ws.path(needs["logo"]["file"])
        logo = f"assets/logo{source.suffix}"
        shutil.copyfile(source, comp / logo)
        natural = media.size(source.read_bytes()) or media.svg_size(source.read_bytes()) or (None, None)
        placed = {**needs["logo"], "sha256": files.sha256(comp / logo), "width": natural[0], "height": natural[1]}
    html = frames.page(frame, needs["colours"], set_, picture, logo)
    shade_pct = outputs.shade_width_for(frame, picture_blob=raw_picture)
    if shade_pct is not None:
        shade_token = ((frame.get("layout") or {}).get("shade") or {}).get("token", "shade-width")
        html = html.replace("      :root {\n", f"      :root {{\n        --{shade_token}: {shade_pct:g}%;\n", 1)
    ws.write(comp / "index.html", html)
    try:
        drawn = renderer.stills(comp, list(frames.AT), comp / "stills")
    except renderer.Failed as no:
        raise Refused(fault("machine", "engine", "the engine draws each frame as one still of its page", str(no), no.fix)) from None
    if drawn["version"] != renderer.VERSION:
        raise Refused(fault("machine", "engine", f"the engine draws at its fixed version, {renderer.VERSION}", drawn["version"],
                            f"Run `{renderer.INSTALL}` once with the network open."))
    out, still, said = (path.read_bytes() for path in drawn["files"])
    _loaded(frame, needs, said)
    width, height = media.size(out) or (None, None)
    flat = {
        name: {
            "type": slot["type"],
            "colour": slot["colour"],
            **({"min_cap_scale": slot["min_cap_scale"]} if "min_cap_scale" in slot else {}),
        }
        for name, slot in frames.slots(frame, picture, logo).items()
        if slot.get("colour") and (slot.get("text") or slot.get("file"))
    }
    scope = ws.path(runs.scope(run_id))
    out_path = files.out_folder(ws, run_id) / f"{frame['id']}.png"
    still_path = files.edit_folder(ws, run_id) / f"{frame['id']}.measure.png"
    record = {"id": frame["id"], "panel": frame["panel"]["id"], "size": frame["size"]["name"],
              "file": out_path.relative_to(scope).as_posix(), "sha256": hashlib.sha256(out).hexdigest(), "bytes": len(out),
              "width": width, "height": height, "engine": drawn["engine"], "version": drawn["version"],
              "fonts": [{"font": pick["set"]["font"], "family": pick["set"]["family"], "file": pick["set"]["file"],
                         "sha256": pick["set"]["sha256"], "as": token, **({"stands_for": pick["asked"]} if pick["warning"] else {})}
                        for token, pick in needs["fonts"].items()],
              "layout": frame["layout"]["layout"] if frame["layout"] else None,
              "picture": {key: needs["row"][key] for key in ("id", "file", "sha256")} if needs["row"] else None,
              "logo": placed,
              "measure": {"file": still_path.relative_to(scope).as_posix(), "sha256": hashlib.sha256(still).hexdigest(), "slots": flat},
              "from": needs["digest"], "at": workspace.now()}
    return {"record": record, "out": out, "still": still}


def _loaded(frame: dict, needs: dict, said: bytes) -> None:
    """The engine's own word on each face that the page names, read from the page's font report:
    one band for each face, in the colour of what the browser says of it. A face that was not
    loaded from its file was set in a font of the machine: the frame is refused, with its name."""
    named = frames.faces({token: pick["set"] for token, pick in needs["fonts"].items()})
    report = cv2.imdecode(np.frombuffer(said, np.uint8), cv2.IMREAD_COLOR)
    if report is None:
        raise Refused(fault("machine", "engine", "the engine draws the page's font report as its third still", "a still that cannot be read",
                            "Fix the engine or font setup and call `render` (`action: build`) again. When it fails again, report this fault."))
    colours = {name: tuple(int(colour[i:i + 2], 16) for i in (5, 3, 1)) for name, colour in frames.REPORT.items()}
    errors = []
    for i, face in enumerate(named):
        high = report.shape[0] / len(named)
        pixel = report[int(high * i + high / 2), report.shape[1] // 2].astype(int)
        status = min(colours, key=lambda name: int(np.abs(pixel - colours[name]).sum()))
        if status != "loaded":
            how = "its file failed to load" if status == "error" else "it was not loaded when the still was taken"
            errors.append(fault("font", f"fonts.{face['font']}", "each face that the page names is loaded from its file",
                                f"{face['family']} ({face['font']}): {how}",
                                f"The words of {frame['id']} that {face['family']} sets would stand in a font of the machine, so "
                                f"nothing of the frame is kept. Check the file of {face['font']} with `tools/fonts.py`, or put it "
                                "back from the source in its record, and call `render` (`action: build`) again. When it fails again, report "
                                "this fault."))
    if errors:
        raise Refused(*errors)
