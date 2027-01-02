"""Level-0 render & verify operations shared by the v2 `render` step.

Combines static HTML rendering (`core/draw.py` + `adapters/renderer.py`), native dual-engine video
assembly (`core/timeline.py` + `adapters/video_engine.py`), and measured verification
(`core/measure.py` + `core/video_verify.py`) behind one clean Level-0 module.
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from adapters import audio as audio_adapter, critic as critic_adapter, library, pictures as pictures_adapter, providers, renderer, video_engine
from core import (accounts, changes, chapters, data, draw, files, films, frames, keep, measure, outputs, plans, preview, prompt, runs, social_copy,
                  static_compose, storyboard, take_along, timeline, video_build, video_verify, where, workspace)
from core.answer import Refused, agent, answer, fault, person
from core.workspace import Workspace

WAIT_S = 25
POLL_S = 0.05
CALL_S = 28
STILLS_AT_ONCE = 24   # the most stills of one start of the engine

INSPECT_KEYS = frozenset({
    "at_s",
    "at_moments",
    "range_s",
    "step_s",
    "frames",
    "zoom",
    "zoom_scale",
    "against_ref",
    "quality",
    "motion_blur",
    "review",
    "storyboard",
    "preview",
    "done",
})
INSPECT_QUALITIES = ("draft", "looks", "delivery")
BLUR_RANGE_S = 10.0   # the longest part of a film that a call draws with its motion blur


def _validate_inspect(ws: Workspace, raw: object) -> dict:
    """Strictly validate the `render` `inspect` object (zero silent drops; workspace-confined paths)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise Refused(fault("shape", "inspect", "`inspect` must be an object", type(raw).__name__,
                            "Pass `inspect` as a JSON object with keys such as `at_s`, `at_moments`, `range_s`, `frames`, `zoom`, `against_ref`, `quality`, or `review`."))
    unknown = sorted(set(raw.keys()) - INSPECT_KEYS)
    if unknown:
        raise Refused(fault(
            "shape", f"inspect.{unknown[0]}",
            "`inspect` takes only supported inspection keys",
            unknown[0],
            f"Remove `{unknown[0]}`. Allowed keys: {', '.join(sorted(INSPECT_KEYS))}.",
            allowed=sorted(INSPECT_KEYS),
        ))
    out: dict = {}
    if "at_s" in raw and raw["at_s"] is not None:
        vals = raw["at_s"]
        if not isinstance(vals, list) or not vals or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or float(v) < 0.0 for v in vals
        ):
            raise Refused(fault("shape", "inspect.at_s", "`inspect.at_s` must be a non-empty list of non-negative seconds", vals,
                                "Pass timestamps such as `[0.5, 2.0, 4.5]`."))
        out["at_s"] = [round(float(v), 4) for v in vals]
    if "at_moments" in raw and raw["at_moments"] is not None:
        moms = raw["at_moments"]
        if not isinstance(moms, list) or not moms or any(not isinstance(m, str) or not m.strip() for m in moms):
            raise Refused(fault("shape", "inspect.at_moments", "`inspect.at_moments` must be a non-empty list of Semantic Anchor moment names", moms,
                                "Pass moment names defined with `@{name!}` in `edit.script`, e.g. `[\"reveal\", \"cta\"]`."))
        out["at_moments"] = [m.strip() for m in moms]
    if "range_s" in raw and raw["range_s"] is not None:
        rng = raw["range_s"]
        if (
            not isinstance(rng, list)
            or len(rng) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in rng)
            or float(rng[0]) < 0.0
            or float(rng[1]) <= float(rng[0])
        ):
            raise Refused(fault("shape", "inspect.range_s", "`inspect.range_s` must be `[start_s, end_s]` with `0 <= start_s < end_s`", rng,
                                "Pass a two-number range such as `[0.0, 3.0]`."))
        out["range_s"] = (round(float(rng[0]), 4), round(float(rng[1]), 4))
    if "step_s" in raw and raw["step_s"] is not None:
        st = raw["step_s"]
        if isinstance(st, bool) or not isinstance(st, (int, float)) or float(st) < 0.05 or float(st) > 10.0:
            raise Refused(fault("shape", "inspect.step_s", "`inspect.step_s` must be a number between 0.05 and 10.0 seconds", st,
                                "Pass a sampling interval such as `0.25` (4 fps) or `0.5`."))
        out["step_s"] = round(float(st), 4)
    if "frames" in raw and raw["frames"] is not None:
        fr = raw["frames"]
        if isinstance(fr, bool) or not isinstance(fr, int) or fr < 1 or fr > 24:
            raise Refused(fault("shape", "inspect.frames", "`inspect.frames` must be an integer between 1 and 24", fr,
                                'For exact seconds use `inspect: {"at_s":[0,1,3.2]}`. '
                                'For a count use `inspect: {"frames":6}`.'))
        out["frames"] = fr
    if "zoom" in raw and raw["zoom"] is not None:
        zm = raw["zoom"]
        if not isinstance(zm, str) or not zm.strip():
            raise Refused(fault("shape", "inspect.zoom", "`inspect.zoom` must be a non-empty CSS selector or `x,y,w,h` box", zm,
                                "Pass a selector like `#captions` or a crop box like `0,600,1080,600`."))
        out["zoom"] = zm.strip()
    if "zoom_scale" in raw and raw["zoom_scale"] is not None:
        zs = raw["zoom_scale"]
        if isinstance(zs, bool) or not isinstance(zs, (int, float)) or float(zs) < 0.5 or float(zs) > 8.0:
            raise Refused(fault("shape", "inspect.zoom_scale", "`inspect.zoom_scale` must be a number between 0.5 and 8.0", zs,
                                "Pass a zoom scale like `2`."))
        out["zoom_scale"] = float(zs)
    if "against_ref" in raw and raw["against_ref"] is not None:
        ref_raw = raw["against_ref"]
        if (
            not isinstance(ref_raw, str)
            or not ref_raw.strip()
            or ref_raw.strip().startswith(("/", "\\"))
            or "://" in ref_raw
            or ".." in ref_raw.replace("\\", "/").split("/")
        ):
            raise Refused(fault("reference", "inspect.against_ref", "`inspect.against_ref` must be a relative path confined inside the workspace", ref_raw,
                                "Pass a relative path to a reference video inside the active workspace."))
        try:
            ref_path = ws.path(ref_raw.strip())
        except ValueError:
            ref_path = None
        if ref_path is None or not ref_path.is_file():
            raise Refused(fault("missing", "inspect.against_ref", "`inspect.against_ref` must exist inside the workspace", ref_raw,
                                "Verify the reference video path exists inside the workspace."))
        out["against_ref"] = ref_path
    if "quality" in raw and raw["quality"] is not None:
        qual = raw["quality"]
        if not isinstance(qual, str) or qual not in INSPECT_QUALITIES:
            raise Refused(fault("shape", "inspect.quality", "`inspect.quality` must be one of draft, looks, delivery", qual,
                                f"Set `inspect.quality` to one of: {', '.join(INSPECT_QUALITIES)}.",
                                allowed=list(INSPECT_QUALITIES)))
        out["quality"] = qual
    if raw.get("motion_blur") is not None:
        if not isinstance(raw["motion_blur"], bool):
            raise Refused(fault("shape", "inspect.motion_blur", "`inspect.motion_blur` must be a boolean", raw["motion_blur"],
                                "Pass `true` or `false`."))
        span = out.get("range_s") or (0.0, 0.0)
        if raw["motion_blur"] and not 0 < span[1] - span[0] <= BLUR_RANGE_S:
            raise Refused(fault("shape", "inspect.motion_blur", f"motion blur is drawn for a part of the film of up to {BLUR_RANGE_S:g} seconds", raw.get("range_s"),
                                'Name the fast moment: `render` with `action: build` and `inspect: {"range_s": [7.0, 10.0], "motion_blur": true}`.'))
        out["motion_blur"] = raw["motion_blur"]
    if "review" in raw and raw["review"] is not None:
        if not isinstance(raw["review"], bool):
            raise Refused(fault("shape", "inspect.review", "`inspect.review` must be a boolean", raw["review"],
                                "Pass `true` or `false`."))
        out["review"] = raw["review"]
    if raw.get("storyboard") is not None:
        if raw["storyboard"] is not True or len(raw) > 1:
            raise Refused(fault("shape", "inspect.storyboard", "`inspect.storyboard` is `true` and stands alone", raw,
                                'For the page of the whole film pass `inspect: {"storyboard": true}`.'))
        out["storyboard"] = True
    if raw.get("preview") is not None or raw.get("done") is not None:
        done = raw.get("done", [])
        if raw.get("preview") is not True or set(raw) - {"preview", "done"}:
            raise Refused(fault("shape", "inspect.preview", "`inspect.preview` is `true` and stands alone, or with `done`", raw,
                                'To play the film in a browser pass `inspect: {"preview": true}`. When you have changed what a note asks '
                                'for, add its `id`: `inspect: {"preview": true, "done": ["n1"]}`.'))
        if not isinstance(done, list) or any(not isinstance(one, str) for one in done):
            raise Refused(fault("shape", "inspect.done", "`inspect.done` is a list of the `id` of notes", done,
                                'Pass for example `inspect: {"preview": true, "done": ["n1", "n3"]}`.'))
        out.update(preview=True, done=done)
    return out


def snapshot(ws: Workspace, args: dict) -> dict:
    """Capture fast $0 inspection stills / review sheets / against-reference pairs into `runs/<id>/edit/snapshots/`."""
    run_id = args["run"]
    files.run(ws, run_id)
    inspect_cfg = _validate_inspect(ws, args.get("inspect"))
    if inspect_cfg.get("preview"):
        return _preview(ws, run_id, inspect_cfg["done"])
    if inspect_cfg.get("motion_blur"):
        raise Refused(fault("shape", "inspect.motion_blur", "a snapshot is a still without blur", True,
                            "Call `render` with `action: build` and the same `inspect`: it makes a short clip with blur, and `out/` stays as it is."))
    with ws.lease(runs.scope(run_id)):
        changes.mend(ws, run_id)
        run, plan = files.run(ws, run_id), files.plan(ws, run_id)
        runs.record(ws, run)
        checked = plans.check(ws, plan)
        if checked["errors"]:
            shown = runs.view(ws, run_id)
            return answer("render snapshot: nothing captured; the plan does not pass its check as things are now",
                          where.run_next(ws, shown), errors=checked["errors"], **where.shown_run(shown))
        if plan.get("kind") != "video":
            raise Refused(fault("time", "run", "`render` snapshot inspects a video run", plan.get("kind"),
                                "Call `render` (`action: snapshot`) on a run whose plan has `kind: video`."))
        films.take_in(ws, run_id)
        compiled, warnings, written = video_build.compile_preview_timelines(ws, run_id, run, plan, checked)
        if inspect_cfg.get("storyboard"):
            return _storyboard(ws, run_id, plan, compiled, warnings, written)
        snap_root = files.edit_folder(ws, run_id) / "snapshots"
        snap_files: list[str] = []
        look: list[dict] = []
        last_engine: dict = {}
        last_anchors: dict = {}
        multi_size = len(compiled) > 1

        for out_id, _size_rec, tl, _tl_rel in compiled:
            anchors_doc = tl.get("anchors") if isinstance(tl.get("anchors"), dict) else {}
            last_anchors = anchors_doc
            moments_map = anchors_doc.get("moments") if isinstance(anchors_doc.get("moments"), dict) else {}
            at_times: list[float] = list(inspect_cfg.get("at_s") or ())
            for m_name in inspect_cfg.get("at_moments") or ():
                if m_name not in moments_map:
                    raise Refused(fault(
                        "reference", "inspect.at_moments",
                        f"Semantic Anchor moment `{m_name}` exists in the compiled timeline",
                        m_name,
                        f"Define `@{{{m_name}!}}` in `edit.script` or pick one of: {', '.join(sorted(moments_map)) or '(none)'}.",
                        allowed=sorted(moments_map),
                    ))
                at_times.append(round(float(moments_map[m_name]), 4))
            at_times = sorted(dict.fromkeys(at_times)) if at_times else []
            range_s = inspect_cfg.get("range_s")
            step_s = inspect_cfg.get("step_s")
            frames_n = inspect_cfg.get("frames")
            if step_s is not None and not at_times:
                dur_tl = float(tl.get("duration_s") or 0.0)
                s0 = float(range_s[0]) if range_s else 0.0
                s1 = float(range_s[1]) if range_s else max(s0 + step_s, dur_tl)
                max_n = min(24, int(frames_n) if frames_n else 24)
                cur = s0
                while cur <= s1 + 1e-6 and len(at_times) < max_n:
                    at_times.append(round(cur, 4))
                    cur += float(step_s)
            if not at_times and range_s is None and frames_n is None:
                frames_n = 4

            out_dir = (snap_root / out_id) if multi_size else snap_root
            work_dir = files.edit_folder(ws, run_id) / f"snapshot-work-{out_id}"
            prep_dir = files.edit_folder(ws, run_id) / f"preview-prep-{out_id}"
            try:
                res = video_engine.snapshot_timeline(
                    {**tl, "_media_root": str(ws.root)},
                    work_dir,
                    out_dir,
                    at=at_times or None,
                    range_s=range_s if not at_times else None,
                    frames=frames_n,
                    zoom=inspect_cfg.get("zoom"),
                    zoom_scale=inspect_cfg.get("zoom_scale"),
                    against=inspect_cfg.get("against_ref"),
                    review=bool(inspect_cfg.get("review", False)),
                )
            except video_engine.EngineError as err:
                raise Refused(fault(
                    "machine", "engine", "the engine captures inspection snapshots",
                    str(err), err.fix or "Check the engine install and retry.",
                )) from None
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)
                shutil.rmtree(prep_dir, ignore_errors=True)

            written = [w for w in written if f"/preview-prep-{out_id}/" not in w]

            last_engine = {"engine": res["engine"], "version": res["version"]}
            for raw_p in res["files"]:
                rel_p = ws.rel(Path(raw_p))
                snap_files.append(rel_p)
                if rel_p not in written:
                    written.append(rel_p)
                look.append({"what": f"snapshot {out_id}: {Path(raw_p).name}", "file": rel_p})

    shown = runs.view(ws, run_id)
    did = f"render snapshot: captured {len(snap_files)} PNG(s) in {ws.rel(snap_root)}"
    return answer(
        did,
        where.run_next(ws, shown),
        warnings=warnings,
        files=list(dict.fromkeys(written)),
        **where.shown_run(shown),
        snapshots=snap_files,
        look=look,
        anchors=last_anchors,
        engine=last_engine,
    )


def _storyboard(
    ws: Workspace, run_id: str, plan: dict, compiled: list[tuple[str, dict, dict, str]], warnings: list[str], written: list[str],
) -> dict:
    """The page of the film before it is made (`core/storyboard.py`), one for each size of the Run."""
    if video_build.is_episode(plan):
        raise Refused(fault("shape", "inspect.storyboard", "a storyboard shows a film without chapters", plan.get("format"),
                            "For an episode, look at single moments with `inspect: {\"at_s\": [...]}` on the finished chapters."))
    folder = files.edit_folder(ws, run_id)
    title = films.title(ws, run_id, plan)
    pages, look, told, engine = [], [], [], {}
    for out_id, _size, tl, _rel in compiled:
        name = f"storyboard-{out_id}" if len(compiled) > 1 else "storyboard"
        cut_file = folder / f"recording-{out_id}.json"
        cut = ws.read_json(cut_file) if tl.get("recording") and cut_file.is_file() else {}
        words = cut.get("words") or [w for cue in tl["tracks"].get("captions") or () for w in cue.get("words") or () if w.get("start") is not None]
        texts = {beat["scene"]: path.read_text(encoding="utf-8") for beat in tl["tracks"].get("beats") or () if beat.get("scene") and (path := files.there(ws, beat["scene"]))}
        board = storyboard.rows(tl, words, cut.get("unread") or [], pages=texts)
        whole, board = len(board), board[:storyboard.MOST_ROWS]
        if len(board) < whole:
            warnings.append(f"The storyboard ends at {board[-1]['end_s']:.0f} s of the film, after {len(board)} of {whole} rows. "
                            "Look at the rest with `inspect: {\"range_s\": [...], \"step_s\": ...}`.")
        record = folder / f"{name}.json"
        before = {row["is"] for row in ws.read_json(record).get("rows") or ()} if record.is_file() else None
        changed = [row["row"] for row in board if before is not None and row["is"] not in before]
        stills: dict[int, str] = {}
        for i in range(0, len(board), STILLS_AT_ONCE):
            some = board[i:i + STILLS_AT_ONCE]
            shots = folder / f"{name}-stills"
            try:
                res = video_engine.snapshot_timeline({**tl, "_media_root": str(ws.root)}, folder / f"storyboard-work-{out_id}", shots,
                                                     at=[row["still_s"] for row in some])
            except video_engine.EngineError as err:
                raise Refused(fault("machine", "engine", "the engine draws the stills of the storyboard", str(err),
                                    err.fix or "Check the engine install and retry.")) from None
            finally:
                shutil.rmtree(folder / f"storyboard-work-{out_id}", ignore_errors=True)
            engine = {"engine": res["engine"], "version": res["version"]}
            for row, png in zip(some, res["files"]):
                stills[row["row"]] = pictures_adapter.still_address(Path(png))
            shutil.rmtree(shots, ignore_errors=True)
        page = folder / f"{name}.html"
        ws.write(page, storyboard.page(title, tl, board, stills, takes=cut.get("takes") or [], changed=changed,
                                       uncut_s=cut.get("original_s"), whole=whole))
        ws.write_json(record, {"rows": board, "takes": cut.get("takes") or []})
        written += [ws.rel(page), ws.rel(record)]
        pages.append(ws.rel(page))
        look.append({"what": f"storyboard {out_id}", "file": ws.rel(page)})
        told.append({"page": ws.rel(page), "rows": board, "changed": changed})
        shutil.rmtree(folder / f"preview-prep-{out_id}", ignore_errors=True)
    shown = runs.view(ws, run_id)
    step = person(
        "Here is the storyboard: every line of the film with its picture, words and sounds. Tell me what to change by the number "
        "of the row, or say go and I make the film.",
        tool="render", args={"run": run_id, "action": "both"})
    return answer(
        f"render snapshot: a storyboard of {sum(len(t['rows']) for t in told)} rows in {', '.join(pages)}", step,
        warnings=warnings, files=[w for w in dict.fromkeys(written) if "/preview-prep-" not in w], **where.shown_run(shown),
        storyboard=told, look=look, engine=engine,
        times="A row's `edit_s` are the seconds to write in the plan (`beats`, `visuals`, `sfx`). The page and `start_s` show the "
              "seconds of the film, which are others once `tight_cut` has taken something out.",
    )


_THEIRS = "The saved plan and its scenes hold what the person changed: read them again before you change anything, and leave those things as they are."


def _preview(ws: Workspace, run_id: str, done: list[str]) -> dict:
    """The film in the person's browser before it is rendered (`core/preview.py`), and the notes that they pinned to it."""
    started = time.monotonic()
    if not getattr(ws.host, "near", False):
        raise Refused(fault("machine", "inspect.preview", "a preview opens on the computer that the person sits at", "a server for others",
                            f"This server is on another machine, so its page would not open for them. {preview.INSTEAD}"))
    with ws.lease(runs.scope(run_id)):
        changes.mend(ws, run_id)
        run, plan = files.run(ws, run_id), files.plan(ws, run_id)
        runs.record(ws, run)
        checked = plans.check(ws, plan)
        if checked["errors"]:
            shown = runs.view(ws, run_id)
            return answer("render snapshot: no preview; the plan does not pass its check as things are now",
                          where.run_next(ws, shown), errors=checked["errors"], **where.shown_run(shown), notes=preview.notes(ws, run_id))
        if plan.get("kind") != "video" or video_build.is_episode(plan):
            raise Refused(fault("shape", "inspect.preview", "a preview plays a film without chapters", plan.get("format"),
                                "Call it on a run whose plan has `kind: video` and no `edit.chapters`."))
        gone = preview.settle(ws, run_id, done)
        start = preview.ask(ws, run_id, plan)
    if start:
        ws.spawn(preview.work(run_id))
    record = preview.wait(ws, run_id, WAIT_S - (time.monotonic() - started))
    shown, told = runs.view(ws, run_id), preview.notes(ws, run_id)
    todo = [{k: v for k, v in note.items() if k != "done"} for note in told if not note["done"]]
    theirs, made = changes.told(ws, run_id), preview.film(ws, run_id)
    if record is None:
        return answer("render snapshot: the film is being put together for the browser",
                      agent("render", f"The preview is not open yet. Call `render` again to wait up to {WAIT_S} seconds. Nothing is started twice.",
                            args={"action": "snapshot", "run": run_id, "inspect": {"preview": True}}), **where.shown_run(shown), notes=todo, changed=theirs["changed"])
    if record["state"] == "failed":
        raise Refused(*record["errors"])
    sizes, warnings = record["films"], list(record["warnings"])
    if gone:
        warnings.append(f"Not marked as done: {', '.join(gone)}. The person wrote other words for it or took it back. Read the open `notes` again.")
    if (odd := preview.strange(ws, run_id)):
        warnings.append(f"{odd} entr{'ies' if odd > 1 else 'y'} of the notes file did not come from the page and were left out.")
    warnings += changes.lost(ws, run_id)
    film = films.of(ws, run_id)
    ours = films.held(ws, run_id, files.plan(ws, run_id))[0] if film and not film["itself"] else []
    if ours:     # they changed a part of our example, and the page waits for nobody
        warnings.append(f"The film still speaks of our invented example {len(ours)} time{'' if len(ours) == 1 else 's'}, so the finished film is refused until that is the person's own: "
                        + " ".join(f"({n}) {one['rule']}." for n, one in enumerate(ours, 1)))
    if (new := theirs.get("became")):
        step = agent("render", f"The person filled in their own things on the page and got a film of their own from this one: the Run {new}. Go on with it, and never with this one.",
                     args={"action": "snapshot", "run": new, "inspect": {"preview": True}})
    elif todo:
        step = agent(
            "plan", "The person wrote notes on the film. Change only what the open `notes` name, at their `edit_s`, and leave the rest of "
            "the plan as it is. Then call `render` with `action: snapshot` and `inspect: {\"preview\": true, \"done\": [the id of each note "
            "that you did]}`, and tell the person that the new film is there: their page offers it. Ask them when a note can mean two things."
            + (f" {_THEIRS}" if theirs["changed"] else ""),
            args={"action": "check", "run": run_id}, fill=["plan"])
    elif made["state"] == "making":
        step = agent("render", "The person pressed *Make my film* on the page, so the finished film is on its way. This call waits for it and starts no second one.",
                     args={"action": "both", "run": run_id})
    elif made["state"] == "ready":
        step = where.run_next(ws, shown)
    else:
        step = person(
            f"Your film is ready to watch: {record['address']} opens it in the browser of this computer. Change words, photos, colours and how long a scene "
            "lasts there yourself, or stop where something should change and write it down. Tell me when you are done."
            + (" What is still our example there has to become yours before the film can be made." if ours or (film and film["itself"]) else " When it is right, press Make my film there, or say go and I make it."),
            tool="render", args={"run": run_id, "action": "both"})
    return answer(
        f"render snapshot: a preview of {sizes[0]['duration_s']:.1f} s at {record['address']}, with {len(todo)} open note{'' if len(todo) == 1 else 's'}"
        + (f". The person changed {len(theirs['changed'])} thing{'' if len(theirs['changed']) == 1 else 's'} themselves (`changed`). {_THEIRS}" if theirs["changed"] else "")
        + (f". The finished film shows it as it is now: {', '.join(one['file'] for one in made['outputs'])}" if made["state"] == "ready" else ""),
        step, warnings=warnings, **where.shown_run(shown), address=record["address"], films=sizes, notes=todo,
        **theirs, notes_done=len(told) - len(todo), notes_file=ws.rel(preview.notes_file(ws, run_id)),
        times="A note's `edit_s` is the second to use in the plan (`beats`, `visuals`, `sfx`). `at_s` is the second of the film, which is "
              "another one once `tight_cut` has taken something out.",
    )


def build(ws: Workspace, args: dict) -> dict:
    """Build finished output files for a static or video run."""
    started = time.monotonic()
    run_id = args["run"]
    requested_engine = args.get("engine", "auto")
    poll_action = args.get("action") if args.get("action") in ("build", "both") else "build"
    inspect_cfg = _validate_inspect(ws, args.get("inspect"))
    files.run(ws, run_id)
    start = False
    kind = "static"
    with ws.lease(runs.scope(run_id)):
        changes.mend(ws, run_id)
        run, plan = files.run(ws, run_id), files.plan(ws, run_id)
        # record any finished generation jobs into manifest.json before building
        runs.record(ws, run)
        checked = plans.check(ws, plan)
        if checked["errors"]:
            shown = runs.view(ws, run_id)
            return answer("render build: nothing built; the plan does not pass its check as things are now",
                          where.run_next(ws, shown), errors=checked["errors"], **where.shown_run(shown))
        films.take_in(ws, run_id)
        if (left := films.held(ws, run_id, plan)[0]):   # a scene may have been changed by hand since the Plan was checked
            raise Refused(*left)
        if (theirs := changes.moved_on(ws, run_id)):
            raise Refused(theirs)
        kind = plan["kind"]
        if kind not in ("static", "video"):
            raise Refused(fault("time", "run", "`render` build lays out a static or video output", kind,
                                "Call build on a run whose plan has `kind` set to static or video."))
        if inspect_cfg and kind != "video":
            raise Refused(fault("shape", "inspect", "`inspect` options apply to video runs", kind,
                                "Remove `inspect` on static runs, or use a video run."))
        if kind == "video" and (inspect_cfg.get("range_s") is not None or inspect_cfg.get("quality") is not None):
            preview = video_build.build_video_preview(
                ws, run_id, run, plan, checked,
                requested_engine=requested_engine,
                range_s=inspect_cfg.get("range_s"),
                quality=inspect_cfg.get("quality"),
                motion_blur=inspect_cfg.get("motion_blur", False),
            )
            shown = runs.view(ws, run_id)
            span_txt = (
                f"{preview['range_s'][0]:g}-{preview['range_s'][1]:g}s"
                if preview.get("range_s")
                else f"quality={preview.get('quality')}"
            )
            span_txt += " with motion blur" if preview.get("motion_blur") else ""
            did = f"render build: rendered partial preview ({span_txt}) into {preview['preview_files'][0]} (`out/` untouched)"
            return answer(
                did,
                where.run_next(ws, shown),
                warnings=preview["warnings"],
                files=preview["files"],
                **where.shown_run(shown),
                preview=True,
                preview_files=preview["preview_files"],
                look=preview["look"],
                engine=preview["engine"],
                timeline=preview["timeline"],
                **({"range_s": preview["range_s"]} if "range_s" in preview else {}),
                **({"quality": preview["quality"]} if "quality" in preview else {}),
            )
        record = draw.on(ws, run_id)
        if kind == "video":
            has_active_drawing = bool(
                record and (
                    record["state"] == "drawing"
                    or (record["state"] in ("done", "failed") and not record.get("answered"))
                )
            )
            sync_video = bool(getattr(ws.host, "sync_video", False)) or (
                hasattr(ws.host, "waiting") and not getattr(ws.host, "async_video", False)
            )
            if sync_video and not has_active_drawing:
                return _build_video(ws, run_id, run, plan, checked, requested_engine=requested_engine)
            if record and record["state"] in ("done", "failed") and not record.get("answered"):
                return _ended(ws, run_id, record)
            if not record or record["state"] != "drawing":
                cached = video_build.cached_result(ws, run_id, run, plan, checked, requested_engine=requested_engine)
                if cached is not None:
                    now = outputs.made_of(ws, run_id, plan)
                    if any(record.get("changed") or record.get("made_of") != now for record in run.get("video_outputs") or ()):   # what changed went back, or the film does not show it
                        cached["video_outputs"] = [outputs.as_made(record, now) for record in cached["video_outputs"]]
                        same = {record["id"]: record for record in cached["video_outputs"]}
                        files.save_run(ws, {**run, "video_outputs": [same.get(record["id"], record) for record in run["video_outputs"]]})
                    return _said_video(ws, run_id, cached)
                draw.ask(ws, run_id, kind="video", requested_engine=requested_engine)
                start = True
        else:
            if record and record["state"] in ("done", "failed") and not record.get("answered"):
                return _ended(ws, run_id, record)
            if not record or record["state"] != "drawing":
                left, warnings = _left(ws, run, plan, checked)
                if not left:
                    return _said(ws, run_id, [], warnings, [])
                draw.ask(ws, run_id)
                start = True
    if start:
        ws.spawn(draw.work(run_id))
    while True:
        record = draw.on(ws, run_id)
        if record is None or record["state"] != "drawing" or time.monotonic() - started >= WAIT_S:
            break
        time.sleep(min(POLL_S, max(0.0, WAIT_S - (time.monotonic() - started))))
    if record and record["state"] in ("done", "failed"):
        with ws.lease(runs.scope(run_id), wait=max(0.5, CALL_S - (time.monotonic() - started))):
            return _ended(ws, run_id, files.drawing(ws, run_id))
    shown = runs.view(ws, run_id)
    poll_args = {"action": poll_action, "run": run_id, **({"engine": args["engine"]} if args.get("engine") else {})}
    if kind == "video":
        return answer(
            "render build: the video render is on its way; nothing is finished yet",
            agent(
                "render",
                f"The video is being rendered in a background worker. Call `render` again to wait up to "
                f"{WAIT_S} seconds without starting a second render.",
                args=poll_args,
            ),
            **where.shown_run(shown),
            built=[],
            drawing=True,
            engine={"engine": requested_engine, "version": ""},
        )
    return answer("render build: the drawing is on its way; nothing is finished yet",
                  agent("render", "The finished files are being drawn. Call `render` again to wait up to "
                        f"{WAIT_S} seconds without starting a second drawing.", args=poll_args),
                  **where.shown_run(shown), built=[], drawing=True, engine=_engine())


_resolve_ws_file = video_build._resolve_ws_file
_resolve_native_visuals = video_build._resolve_native_visuals
_prepare_audio_mix = video_build._prepare_audio_mix
_with_mix = video_build._with_mix
_strip_audio = video_build._strip_audio
_chapter_cache_path = video_build._chapter_cache_path
_read_chapter_cache = video_build._read_chapter_cache


def _build_video(ws: Workspace, run_id: str, run: dict, plan: dict, checked: dict, *, requested_engine: str = "auto") -> dict:
    """Compile `timeline.json` (or multi-chapter `episode.json`) and render one MP4 per target size synchronously."""
    try:
        if video_build.is_episode(plan):
            return _build_episode(ws, run_id, run, plan, checked, requested_engine=requested_engine)
        result = video_build.build_video_sync(ws, run_id, run, plan, checked, requested_engine=requested_engine)
        return _said_video(ws, run_id, result)
    except Refused as no:
        draw.record_failure(ws, run_id, no.errors, plan_digest=checked.get("digest"))
        raise


def _build_episode(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    checked: dict,
    *,
    requested_engine: str = "auto",
) -> dict:
    """Compile a multi-chapter episode, incrementally render only changed chapters, and join them synchronously."""
    result = video_build.build_video_sync(ws, run_id, run, plan, checked, requested_engine=requested_engine)
    return _said_video(ws, run_id, result)


def _episode_verify_context(ep_doc: dict) -> tuple[dict, list[str]]:
    """Synthesize a unified verification timeline view from a compiled `episode.json`."""
    ch_list = ep_doc.get("chapters") or []
    first_tl = ch_list[0]["timeline"] if ch_list and isinstance(ch_list[0].get("timeline"), dict) else {}
    cut_times: set[float] = set()
    empty_gaps: list[dict] = []
    shape_warns: list = []
    aspect_warns: list[str] = []

    for ch in ch_list:
        offset = float(ch.get("start_s") or 0.0)
        if offset > 0.0:
            cut_times.add(round(offset, 3))
        diag = (ch.get("timeline") or {}).get("diagnostics") or {}
        for t in diag.get("cut_times") or []:
            cut_times.add(round(offset + float(t), 3))
        for gap in diag.get("empty_stage_gaps") or []:
            empty_gaps.append({**gap, "chapter": ch.get("id")})
        shape_warns.extend(diag.get("shape_hold_warnings") or [])
        aspect_warns.extend(diag.get("aspect_warnings") or [])

    extra_warnings = [
        *list((ep_doc.get("pacing_audit") or {}).get("warnings") or ()),
        *list((ep_doc.get("timestamps") or {}).get("warnings") or ()),
    ]
    ctx = {
        "duration_s": float(ep_doc.get("total_duration_s") or 0.0),
        "tracks": {"audio": {"target_lufs": float(ep_doc.get("master_lufs") or -14.0)}},
        "presenter": first_tl.get("presenter") or {},
        "diagnostics": {
            "cut_times": sorted(cut_times),
            "empty_stage_gaps": empty_gaps,
            "shape_hold_warnings": shape_warns,
            "aspect_warnings": list(dict.fromkeys(aspect_warns)),
        },
    }
    return ctx, extra_warnings


def _active_mtok_rates(record: dict) -> tuple[float, float]:
    """Return active `(usd_in_per_mtok, usd_out_per_mtok)` from a declarative model record."""
    base = record.get("usd_per_mtok") if isinstance(record.get("usd_per_mtok"), dict) else {}
    rate_in = float(base.get("in") or 0.0)
    rate_out = float(base.get("out") or 0.0)
    today = datetime.now(timezone.utc).date().isoformat()
    changes = record.get("price_changes")
    if isinstance(changes, list):
        effective = [
            c for c in changes
            if isinstance(c, dict) and str(c.get("from") or "") <= today
        ]
        if effective:
            effective.sort(key=lambda c: str(c.get("from") or ""))
            latest = effective[-1]
            if "in" in latest:
                rate_in = float(latest["in"])
            if "out" in latest:
                rate_out = float(latest["out"])
    return rate_in, rate_out


def _static_review_brief(ws: Workspace, plan: dict, plan_by_id: dict, record: dict, *, brand_name: str,
                         language: str, dialect: str, post_copy: str) -> dict:
    """What a reader of one finished static needs to check it (`static.verify`): the checklist
    as words, the answer's shape, and the exact files to compare it with. The same brief serves
    the optional paid critic and the calling agent that looks at the output itself."""
    panel_item = plan_by_id.get(record.get("panel") or "") or {}
    img_id = next((r for r in panel_item.get("refs", ()) if r in plan_by_id and plan_by_id[r].get("job") == "image"), None)
    img_item = plan_by_id.get(img_id) if img_id else None
    preset_doc = data.static_preset(img_item["preset"]) if (img_item and img_item.get("preset")) else None
    comp = (img_item.get("composition") if isinstance(img_item, dict) else None) or {}
    is_graphic = static_compose.is_graphic_preset(preset_doc, comp)
    panel_words = {w["as"]: w["text"] for w in panel_item.get("words", ()) if isinstance(w, dict) and w.get("as") and w.get("text")}

    ref_paths: list[Path] = []
    logo_composited = bool(record.get("logo"))
    logo_paste_trustworthy = False
    if record.get("logo") and record["logo"].get("asset"):
        l_asset = files.asset(ws, plan["board"], record["logo"]["asset"])
        if l_asset:
            l_file = files.exact_file(ws, plan["board"], l_asset)
            if l_file.is_file():
                ref_paths.append(l_file)
                logo_paste_trustworthy = bool(pictures_adapter.inspect_logo(l_file.read_bytes()).get("paste_trustworthy"))
    has_product_ref = False
    if isinstance(img_item, dict):
        for a_id in img_item.get("assets", ()):
            a_doc = files.asset(ws, plan["board"], a_id)
            if a_doc and files.exact(a_doc):
                a_file = files.exact_file(ws, plan["board"], a_doc)
                if a_file.is_file():
                    is_logo_a = "logo" in a_id.lower() or "logo" in str(a_doc.get("what") or "").lower()
                    if not is_logo_a:
                        has_product_ref = True
                    if a_file not in ref_paths and len(ref_paths) < 3:
                        ref_paths.append(a_file)
    expected_logo = logo_composited or bool(
        isinstance(img_item, dict) and any("logo" in str(a).lower() for a in img_item.get("assets", ()))
    )
    sys_p, usr_p, v_schema = static_compose.build_verify_prompt(
        img_item,
        brand_name=brand_name,
        expected_logo=expected_logo,
        logo_composited=logo_composited,
        has_product_ref=has_product_ref,
        is_graphic=is_graphic,
        language=language,
        dialect=dialect,
        panel_words=panel_words,
        post_copy=post_copy,
    )
    return {"panel_item": panel_item, "img_item": img_item, "preset_doc": preset_doc,
            "comp": comp, "is_graphic": is_graphic, "panel_words": panel_words, "ref_paths": ref_paths,
            "logo_composited": logo_composited, "logo_paste_trustworthy": logo_paste_trustworthy,
            "has_product_ref": has_product_ref, "expected_logo": expected_logo,
            "system": sys_p, "prompt": usr_p, "schema": v_schema}


def _answer_fields(schema: object) -> dict[str, str]:
    """The fields of a reading's answer and the kind of each, in words that any agent reads."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    return {str(name): str((spec or {}).get("type") or "string").lower()
            for name, spec in (props or {}).items() if isinstance(spec, dict)}


def host_static_review(ws: Workspace, args: dict) -> dict | None:
    """The check of a Run's finished statics for the calling agent to do itself, at $0.00.

    Words that the renderer typeset are right by construction and the measured checks run in
    `verify`; what is left needs eyes: verbatim copy inside a generated picture, native
    diacritics, the logo, anatomy and framing. A host agent sees the files, so no extra key and
    no second model is needed. For each output this gives the files to open and the checklist to
    answer, in the same words that a reading model would get. None for a video Run.
    """
    run_id = args["run"]
    state, plan = files.run(ws, run_id), files.plan(ws, run_id)
    if plan.get("kind") == "video":
        return None
    scope = runs.scope(run_id)
    acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
    language = str(plan.get("language") or (acct or {}).get("language") or "en")
    plan_by_id = {it["id"]: it for it in (plan.get("items") or ()) if isinstance(it, dict) and isinstance(it.get("id"), str)}
    post_copy = _extract_plan_post_copy(plan)
    outputs_out: list[dict] = []
    for record in outputs.records(state, plan):
        out_path = ws.path(scope, record["file"])
        if not out_path.is_file():
            continue
        brief = _static_review_brief(
            ws, plan, plan_by_id, record, brand_name=str((acct or {}).get("name") or ""), language=language,
            dialect=prompt.dialect_for(acct, language) or "", post_copy=post_copy,
        )
        seen = sorted(files.edit_folder(ws, run_id).glob(f"{record['id']}.seen-*.png"))
        outputs_out.append({
            "output": record["id"],
            "file": ws.rel(out_path),
            "phone_previews": [ws.rel(path) for path in seen],
            "compare_with": [ws.rel(path) for path in brief["ref_paths"]],
            "checklist": brief["prompt"],
            "answer_fields": _answer_fields(brief["schema"]),
        })
    if not outputs_out:
        return None
    return {
        "task": static_compose.STATIC_VERIFY_TASK,
        "usd": 0.0,
        "how": "Open each output at its full size and at phone width, beside the files in `compare_with`, and answer "
               "its checklist yourself. Name the evidence for each defect. Say `unreviewed` for anything that you "
               "cannot see; never guess. Show the person your reading before you ask for a Verdict.",
        "outputs": outputs_out,
    }


def estimate_critic(ws: Workspace, args: dict) -> dict:
    """Compute a free, deterministic Money Gate `Estimate` for `render` (`critic: true`).

    Reads model id, provider, token multipliers, and per-MTok rates declaratively from
    `config/models.yaml` and discloses every output/reference file that will leave the machine.
    """
    run_id = args["run"]
    state = files.run(ws, run_id)
    plan = files.plan(ws, run_id)
    scope = runs.scope(run_id)
    is_video = plan.get("kind") == "video"
    records = list(state.get("video_outputs") or ()) if is_video else list(state.get("outputs") or ())

    reg_tasks = data.registry().get("tasks") or {}
    verify_task = reg_tasks.get(static_compose.STATIC_VERIFY_TASK) or reg_tasks.get("style.learn") or {}
    model_name = str(verify_task.get("default") or critic_adapter.DEFAULT_CRITIC_MODEL)
    model_rec = data.model(model_name) or {}
    provider = str(model_rec.get("provider") or "")
    rate_in, rate_out = _active_mtok_rates(model_rec)
    takes = model_rec.get("takes") if isinstance(model_rec.get("takes"), dict) else {}
    pic_tokens = int((takes.get("pictures") or {}).get("tokens") or 1600)
    vid_tps = float((takes.get("videos") or {}).get("tokens_per_second") or 300.0)

    rows: list[dict] = []
    leaves: list[dict] = []
    seen_leaves: set[tuple[str, str]] = set()

    def _add_leave(path: Path) -> None:
        if not path.is_file():
            return
        rel = ws.rel(path) if str(path.resolve()).startswith(str(ws.root.resolve())) else path.name
        digest = files.sha256(path)
        key = (rel, digest)
        if key in seen_leaves:
            return
        seen_leaves.add(key)
        leaves.append({"file": rel, "sha256": digest, "to": provider})

    if not is_video:
        modes = ["static"]
        plan_by_id = {
            it["id"]: it
            for it in (plan.get("items") or ())
            if isinstance(it, dict) and isinstance(it.get("id"), str)
        }
        for rec in records:
            out_path = ws.path(scope, rec["file"])
            if not out_path.is_file():
                continue
            _add_leave(out_path)
            ref_count = 0
            if rec.get("logo") and rec["logo"].get("asset"):
                l_asset = files.asset(ws, plan["board"], rec["logo"]["asset"])
                if l_asset:
                    l_file = files.exact_file(ws, plan["board"], l_asset)
                    if l_file.is_file():
                        _add_leave(l_file)
                        ref_count += 1
            panel_item = plan_by_id.get(rec.get("panel") or "") or {}
            img_id = next((r for r in panel_item.get("refs", ()) if r in plan_by_id and plan_by_id[r].get("job") == "image"), None)
            img_item = plan_by_id.get(img_id) if img_id else None
            if isinstance(img_item, dict):
                for a_id in img_item.get("assets", ()):
                    if ref_count >= 3:
                        break
                    a_doc = files.asset(ws, plan["board"], a_id)
                    if a_doc and files.exact(a_doc):
                        a_file = files.exact_file(ws, plan["board"], a_doc)
                        if a_file.is_file():
                            _add_leave(a_file)
                            ref_count += 1
            in_toks = pic_tokens * (1 + ref_count) + 1600
            out_toks = 800
            usd = round((in_toks * rate_in + out_toks * rate_out) / 1_000_000.0, 4)
            again = ("static_again",) if rec.get("engine") == "native" and rec.get("logo") and rec.get("picture") else ()   # `verify` may move the logo, and then looks once more
            for mode in ("static", *again):
                rows.append({
                    "output": rec["id"],
                    "mode": mode,
                    "model": model_name,
                    "provider": provider,
                    "usd": usd,
                    "basis": f"~{in_toks} in / ~{out_toks} out tokens ({1 + ref_count} picture(s))" + (", only when the logo has to be moved" if mode == "static_again" else ""),
                })
    else:
        raw_modes = args.get("critic_modes") or ["visual"]
        modes = list(dict.fromkeys(m for m in raw_modes if m in ("visual", "speech", "sound"))) or ["visual"]
        style_slug = ""
        try:
            board_doc = files.board(ws, plan["board"])
            style_slug = str(board_doc.get("style") or "").strip()
        except Exception:
            style_slug = ""
        ref_mp4, _ = _resolve_reference_assets(ws, plan["board"], style_slug)
        for rec in records:
            vid_path = ws.path(scope, rec["file"])
            if not vid_path.is_file():
                continue
            _add_leave(vid_path)
            dur_s = min(float(rec.get("duration_s") or 30.0), float(critic_adapter.MAX_PROXY_SECONDS))
            for mode in modes:
                if mode == "visual":
                    has_ref = bool(ref_mp4 and ref_mp4.is_file())
                    if has_ref:
                        _add_leave(ref_mp4)
                    in_toks = int(dur_s * vid_tps * (2 if has_ref else 1)) + 2000
                    out_toks = 1200
                else:
                    in_toks = int(dur_s * (vid_tps * 0.5)) + 1600
                    out_toks = 900
                usd = round((in_toks * rate_in + out_toks * rate_out) / 1_000_000.0, 4)
                rows.append({
                    "output": rec["id"],
                    "mode": mode,
                    "model": model_name,
                    "provider": provider,
                    "usd": usd,
                    "basis": f"~{in_toks} in / ~{out_toks} out tokens ({dur_s:.1f}s {mode})",
                })

    total_usd = round(sum(float(r["usd"]) for r in rows), 4)
    body = {
        "scope": scope,
        "run": run_id,
        "kind": "video" if is_video else "static",
        "model": model_name,
        "provider": provider,
        "modes": modes,
        "total_usd": total_usd,
        "to_pay_usd": total_usd,
        "rows": rows,
        "leaves": leaves,
    }
    return {"digest": files.digest(body)[:16], **body}


def verify(ws: Workspace, args: dict) -> dict:
    """Measure every finished file of a run and write `verify.json`."""
    run_id = args["run"]
    files.run(ws, run_id)
    with ws.lease(runs.scope(run_id)):
        state, plan = files.run(ws, run_id), files.plan(ws, run_id)
        records = outputs.records(state, plan)
        if not records:
            raise Refused(fault("time", "run", "`render` verify measures the finished files of a run", None,
                                "Build them first with `render` (`action: build`)."))
        _as_it_is_now(records)
        scope, rows, look, sums, written, extra_warnings = runs.scope(run_id), [], [], {}, [], []
        tl_doc = timeline.read_timeline(ws, run_id) if plan.get("kind") == "video" else None
        ep_doc = chapters.read_episode(ws, run_id) if plan.get("kind") == "video" else None
        if ep_doc is not None and tl_doc is None:
            tl_doc, ep_warns = video_verify.episode_verify_context(ep_doc, ws)
            extra_warnings += ep_warns
            txt_path = chapters.chapters_txt_file(ws, run_id)
            if txt_path.is_file():
                look.append({"what": "episode chapter timestamps list", "file": ws.rel(txt_path)})
        run_critic = bool(args.get("critic", False))
        critic_report: dict | None = None
        critic_usd, critic_lost = 0.0, []   # what the Critic cost, and the looks that may have been billed without an answer
        critic_paths: list[tuple[str, Path]] = []
        parity_by_out: dict[str, dict] = {}
        ref_mp4_for_verify: Path | None = None
        ref_bp_for_verify: dict | None = None
        if plan.get("kind") == "video":
            try:
                ref_mp4_for_verify, ref_bp_for_verify = _resolve_reference_assets(ws, plan["board"], "")
            except Exception:
                ref_mp4_for_verify, ref_bp_for_verify = None, None
        drawn_film = plan.get("kind") == "video" and plans.drawn_on_purpose(ws, plan)
        for record in records:
            if plan.get("kind") == "video":
                v_rows, v_look, v_warn, v_written = video_verify.measure_output(
                    ws, run_id, record, timeline_doc=tl_doc, drawn_on_purpose=drawn_film,
                )
                rows += v_rows
                look += v_look
                extra_warnings += v_warn
                written += v_written
                if ref_mp4_for_verify is not None:
                    p_doc, p_look, p_warn, p_written = video_verify.measure_reference_parity(
                        ws, run_id, record, ref_mp4=ref_mp4_for_verify, blueprint=ref_bp_for_verify,
                    )
                    if isinstance(p_doc, dict):
                        parity_by_out[record["id"]] = p_doc
                        look += p_look
                        extra_warnings += p_warn
                        written += p_written
                path = ws.path(scope, record["file"])
                if path.is_file():
                    sums[record["id"]] = files.sha256(path)
                    if run_critic:
                        critic_paths.append((record["id"], path))
                continue
            size = frames.size(record["size"])
            if size is None:
                raise Refused(fault("reference", "run", "a finished file names a size that has a record", record["size"],
                                    "Check the plan again with `plan` (`action: check`), then rebuild with `render`."))
            asset = files.asset(ws, plan["board"], record["logo"]["asset"]) if record["logo"] else None
            asset_file = files.exact_file(ws, plan["board"], asset) if asset else None
            rows += measure.rows(ws, scope, record, size, asset_file)
            path = ws.path(scope, record["file"])
            sums[record["id"]] = files.sha256(path)
            if path.is_file():
                look.append({"what": f"{record['panel']} at {record['size']}, at its full size", "file": ws.rel(path)})
                for width in size.get("seen_at", ()):
                    dest = files.edit_folder(ws, run_id) / f"{record['id']}.seen-{width}.png"
                    if measure.small(ws, path, dest, width):
                        written.append(ws.rel(dest))
                        look.append({"what": f"{record['panel']} at {record['size']}, as wide as people see it: {width} px",
                                     "file": ws.rel(dest)})
        if run_critic:
            if plan.get("kind") != "video":
                acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
                brand_name = str((acct or {}).get("name") or "")
                language = str(plan.get("language") or (acct or {}).get("language") or "en")
                dialect = prompt.dialect_for(acct, language) or ""
                reg_tasks = data.registry().get("tasks") or {}
                verify_task = reg_tasks.get(static_compose.STATIC_VERIFY_TASK) or reg_tasks.get("style.learn") or {}
                verify_model = str(verify_task.get("default") or critic_adapter.DEFAULT_CRITIC_MODEL)
                verify_rec = data.model(verify_model)
                plan_by_id = {it["id"]: it for it in (plan.get("items") or ()) if isinstance(it, dict) and isinstance(it.get("id"), str)}
                colours, _ = frames.look(ws, plan["board"])
                post_copy = _extract_plan_post_copy(plan)
                static_by_out: dict[str, dict] = {}
                for record in records:
                    out_path = ws.path(scope, record["file"])
                    if not out_path.is_file():
                        continue
                    out_blob = out_path.read_bytes()
                    dead_band = pictures_adapter.measure_dead_band(out_blob)
                    brief = _static_review_brief(
                        ws, plan, plan_by_id, record, brand_name=brand_name, language=language, dialect=dialect,
                        post_copy=post_copy,
                    )
                    panel_item, img_item, preset_doc = brief["panel_item"], brief["img_item"], brief["preset_doc"]
                    comp, is_graphic, panel_words = brief["comp"], brief["is_graphic"], brief["panel_words"]
                    ref_paths, logo_composited = brief["ref_paths"], brief["logo_composited"]
                    logo_paste_trustworthy, has_product_ref = brief["logo_paste_trustworthy"], brief["has_product_ref"]
                    expected_logo = brief["expected_logo"]
                    sys_p, usr_p, v_schema = brief["system"], brief["prompt"], brief["schema"]
                    try:
                        c_res = critic_adapter.critique_static(
                            out_path,
                            system=sys_p,
                            prompt=usr_p,
                            schema=v_schema,
                            reference_paths=ref_paths,
                            model=verify_model,
                            record=verify_rec,
                        )
                    except Exception as exc:
                        critic_lost += [(record["id"], "static")] if providers.may_be_billed(exc) else []
                        static_by_out[record["id"]] = {"error": str(exc), "dead_band": dead_band}
                        extra_warnings.append(f"Static critic skipped on {record['id']}: {exc}")
                    else:
                        critic_usd += float(c_res.get("cost_usd") or 0.0)
                        expected_copy = dict(comp) if isinstance(comp, dict) else {}
                        if panel_words and not expected_copy.get("headline") and panel_words.get("headline"):
                            expected_copy["headline"] = panel_words["headline"].replace("*", "")
                        verdict_info = static_compose.interpret_static_verify(
                            c_res.get("raw") or {},
                            expected=expected_copy,
                            logo_expected=expected_logo,
                            logo_composited=logo_composited,
                            logo_paste_trustworthy=logo_paste_trustworthy,
                            dead_band=dead_band,
                            is_graphic=is_graphic,
                            has_product_ref=has_product_ref,
                            dialect=dialect,
                            has_post_copy=bool(post_copy),
                        )
                        entry = {
                            "model": verify_model,
                            "cost_usd": round(float(c_res.get("cost_usd") or 0.0), 6),
                            **verdict_info,
                            "raw": c_res.get("raw") or {},
                        }
                        # $0 Logo Rescue: when the Pass-1 image itself is clean and ONLY the code-composited
                        # logo corner collided, try the next calmest unobstructed corner before recommending
                        # a paid quiet re-render (~50% static generation cost savings).
                        if (
                            verdict_info["needs_retry"]
                            and static_compose.is_logo_only_failure(verdict_info)
                            and record.get("engine") == "native"
                            and record.get("logo")
                            and record.get("picture")
                        ):
                            prev_corner = str(((record.get("logo") or {}).get("placement") or {}).get("corner") or "")
                            prev_out_bytes = out_blob
                            still_path_prev = ws.path(scope, record["measure"]["file"]) if (record.get("measure") or {}).get("file") else None
                            prev_still_bytes = still_path_prev.read_bytes() if (still_path_prev and still_path_prev.is_file()) else None
                            misaligned_only = "logo_misaligned_with_layout" in (verdict_info.get("never_ship_reasons") or ())
                            rescue_target = (
                                ("top-center" if prev_corner.startswith("top") else "bottom-center")
                                if (misaligned_only and prev_corner and not prev_corner.endswith("center"))
                                else "auto"
                            )
                            rescued_rec = draw.recomposite_native_logo(
                                ws,
                                run_id,
                                plan,
                                record,
                                exclude_corners=[prev_corner] if prev_corner else [],
                                corner=rescue_target,
                            )
                            if rescued_rec is not None:
                                new_corner = str(((rescued_rec.get("logo") or {}).get("placement") or {}).get("corner") or "")
                                if new_corner and new_corner != prev_corner:
                                    try:
                                        r_res = critic_adapter.critique_static(
                                            out_path,
                                            system=sys_p,
                                            prompt=usr_p,
                                            schema=v_schema,
                                            reference_paths=ref_paths,
                                            model=verify_model,
                                            record=verify_rec,
                                        )
                                    except Exception as r_exc:
                                        critic_lost += [(record["id"], "static_again")] if providers.may_be_billed(r_exc) else []
                                        # Restore original PNG on critic error so state stays consistent
                                        ws.write(out_path, prev_out_bytes)
                                        if still_path_prev and prev_still_bytes is not None:
                                            ws.write(still_path_prev, prev_still_bytes)
                                        extra_warnings.append(f"Static logo rescue check skipped on {record['id']}: {r_exc}")
                                    else:
                                        critic_usd += float(r_res.get("cost_usd") or 0.0)
                                        rescued_dead_band = pictures_adapter.measure_dead_band(out_path.read_bytes())
                                        rescued_verdict = static_compose.interpret_static_verify(
                                            r_res.get("raw") or {},
                                            expected=expected_copy,
                                            logo_expected=expected_logo,
                                            logo_composited=logo_composited,
                                            logo_paste_trustworthy=logo_paste_trustworthy,
                                            dead_band=rescued_dead_band,
                                            is_graphic=is_graphic,
                                            has_product_ref=has_product_ref,
                                            dialect=dialect,
                                            has_post_copy=bool(post_copy),
                                        )
                                        improved = (
                                            rescued_verdict["ship_ok"]
                                            or rescued_verdict["score"] > verdict_info["score"]
                                        )
                                        if improved:
                                            rescue_meta = {
                                                "applied": True,
                                                "from_corner": prev_corner,
                                                "to_corner": new_corner,
                                                "pass1_reasons": list(verdict_info["never_ship_reasons"]),
                                                "pass1_score": verdict_info["score"],
                                                "saved_paid_rerender": bool(rescued_verdict["ship_ok"]),
                                            }
                                            verdict_info = rescued_verdict
                                            entry = {
                                                "model": verify_model,
                                                "cost_usd": round(entry["cost_usd"] + float(r_res.get("cost_usd") or 0.0), 6),
                                                **rescued_verdict,
                                                "logo_rescue": rescue_meta,
                                                "raw": r_res.get("raw") or {},
                                            }
                                            # Persist rescued output record & refresh measured rows + checksums
                                            state_outs = list(state.get("outputs") or ())
                                            state["outputs"] = [
                                                rescued_rec if (isinstance(o, dict) and o.get("id") == record["id"]) else o
                                                for o in state_outs
                                            ]
                                            files.save_run(ws, state)
                                            record = rescued_rec
                                            sums[record["id"]] = files.sha256(out_path)
                                            r_size = frames.size(record["size"])
                                            if r_size is not None:
                                                r_asset = files.asset(ws, plan["board"], record["logo"]["asset"]) if record["logo"] else None
                                                r_asset_file = files.exact_file(ws, plan["board"], r_asset) if r_asset else None
                                                rows = [row for row in rows if row.get("output") != record["id"]]
                                                rows += measure.rows(ws, scope, record, r_size, r_asset_file)
                                                for width in r_size.get("seen_at", ()):
                                                    dest = files.edit_folder(ws, run_id) / f"{record['id']}.seen-{width}.png"
                                                    measure.small(ws, out_path, dest, width)
                                        else:
                                            ws.write(out_path, prev_out_bytes)
                                            if still_path_prev and prev_still_bytes is not None:
                                                ws.write(still_path_prev, prev_still_bytes)
                                            entry["logo_rescue"] = {
                                                "applied": False,
                                                "tried_corner": new_corner,
                                                "kept_corner": prev_corner,
                                                "reason": "secondary_corner_did_not_improve",
                                            }
                                else:
                                    ws.write(out_path, prev_out_bytes)
                                    if still_path_prev and prev_still_bytes is not None:
                                        ws.write(still_path_prev, prev_still_bytes)
                        if verdict_info["needs_retry"] and isinstance(img_item, dict):
                            rec_sz = frames.size(record.get("size") or "")
                            sz_top_pct = 0.0
                            sz_bot_pct = 0.0
                            if isinstance(rec_sz, dict) and isinstance(rec_sz.get("px"), list) and len(rec_sz["px"]) == 2:
                                sh = float(rec_sz["px"][1] or 0)
                                sbox = rec_sz.get("safe")
                                if sh > 0 and isinstance(sbox, list) and len(sbox) == 4:
                                    sz_top_pct = (float(sbox[1]) / sh) * 100.0
                                    sz_bot_pct = ((sh - float(sbox[3])) / sh) * 100.0
                            entry["quiet_rerender_brief"] = static_compose.build_quiet_rerender_brief(
                                img_item,
                                brand=brand_name,
                                colours=colours,
                                preset_doc=preset_doc,
                                fix=verdict_info.get("suggested_fix") or "",
                                language=language,
                                dialect=dialect,
                                panel_logo_placement=panel_item.get("logo_placement"),
                                safe_top_pct=sz_top_pct,
                                safe_bottom_pct=sz_bot_pct,
                            )
                        static_by_out[record["id"]] = entry
                        if verdict_info["never_ship_reasons"] or verdict_info.get("ship_ok") is False:
                            reasons = list(verdict_info["never_ship_reasons"])
                            if reasons:
                                extra_warnings.append(
                                    f"Static verify on {record['id']} flagged: {', '.join(reasons)}"
                                )
                            rows.append({
                                "check": "critic_static",
                                "output": record["id"],
                                "status": "fail",
                                "got": ", ".join(reasons) or f"score {verdict_info.get('score')}",
                                "limit": "ship_ok (zero never_ship_reasons)",
                                "fix": str(
                                    verdict_info.get("suggested_fix")
                                    or "Fix flagged static critic defects and re-verify."
                                ),
                            })
                critic_report = {
                    "modes": ["static"],
                    "cost_usd": round(critic_usd, 6),
                    "outputs": static_by_out,
                }
            else:
                raw_modes = args.get("critic_modes") or ["visual"]
                modes = list(dict.fromkeys(m for m in raw_modes if m in ("visual", "speech", "sound"))) or ["visual"]
                acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
                brand_name = str((acct or {}).get("name") or "")
                language = str(plan.get("language") or (acct or {}).get("language") or "en")
                dialect = prompt.dialect_for(acct, language) or ""
                style_slug = ""
                try:
                    board_id = plan["board"]
                    board_doc = files.board(ws, board_id)
                    style_path = files.style_file(ws, board_id)
                    lineage_path = style_path.parent / "lineage.json"
                    if lineage_path.is_file():
                        lin = ws.read_json(lineage_path)
                        derived = lin.get("derived_from") if isinstance(lin, dict) else None
                        if isinstance(derived, dict) and isinstance(derived.get("pack"), str) and derived["pack"].strip():
                            style_slug = derived["pack"].strip()
                        elif isinstance(derived, str) and derived.strip():
                            style_slug = derived.split("@", 1)[0].strip()
                    if not style_slug and style_path.is_file():
                        s_head = data.parse(style_path)
                        derived = s_head.get("derived_from") if isinstance(s_head, dict) else None
                        if isinstance(derived, dict) and isinstance(derived.get("pack"), str) and derived["pack"].strip():
                            style_slug = derived["pack"].strip()
                        elif isinstance(derived, str) and derived.strip():
                            style_slug = derived.split("@", 1)[0].strip()
                    if not style_slug:
                        raw_derived = board_doc.get("derived_from")
                        if isinstance(raw_derived, dict) and isinstance(raw_derived.get("pack"), str):
                            style_slug = raw_derived["pack"].strip()
                        elif isinstance(raw_derived, str) and raw_derived.strip():
                            style_slug = raw_derived.split("@", 1)[0].strip()
                    if not style_slug:
                        style_slug = str(board_doc.get("style") or "").strip()
                except Exception:
                    style_slug = ""
                script_parts = [
                    str(it.get("text") or it.get("says") or "").strip()
                    for it in (plan.get("items") or ())
                    if isinstance(it, dict) and (it.get("text") or it.get("says"))
                ]
                expected_script = " ".join(p for p in script_parts if p)
                heard: dict[str, str] = {}      # the newest transcript of each item: several people may speak
                try:
                    for mrow in reversed(files.manifest(ws, run_id).get("rows") or ()):
                        if isinstance(mrow, dict) and mrow.get("job") == "speech" and mrow.get("file") and mrow.get("item") not in heard:
                            sp_path = ws.path(scope, mrow["file"])
                            if sp_path.is_file():
                                sp_doc = ws.read_json(sp_path)
                                heard[mrow.get("item")] = str(sp_doc.get("text") or " ".join(
                                    str(w.get("word") or "") for w in (sp_doc.get("words") or ()) if isinstance(w, dict)
                                )).strip() if isinstance(sp_doc, dict) else ""
                except Exception:
                    heard = {}
                order = [it.get("id") for it in plan.get("items") or () if isinstance(it, dict)]
                transcript = " ".join(heard[item] for item in sorted(heard, key=lambda item: order.index(item) if item in order else len(order)) if heard[item])
                ref_mp4, ref_blueprint = _resolve_reference_assets(ws, plan["board"], style_slug)
                critic_by_out: dict[str, dict] = {}
                for out_id, vid_path in critic_paths:
                    work_dir = files.edit_folder(ws, run_id) / f"critic-{out_id}"
                    per_mode: dict[str, dict] = {}
                    try:
                        for mode in modes:
                            try:
                                if mode == "speech":
                                    c_res = critic_adapter.critique_speech(
                                        vid_path,
                                        language=language,
                                        dialect=dialect,
                                        expected_script=expected_script,
                                        transcript=transcript,
                                        work_dir=work_dir,
                                    )
                                elif mode == "sound":
                                    c_res = critic_adapter.critique_sound(
                                        vid_path,
                                        style_slug=style_slug,
                                        language=language,
                                        dialect=dialect,
                                        work_dir=work_dir,
                                    )
                                else:
                                    c_res = critic_adapter.critique_render(
                                        vid_path,
                                        reference_mp4=ref_mp4,
                                        style_slug=style_slug,
                                        brand_name=brand_name,
                                        blueprint=ref_blueprint,
                                        language=language,
                                        dialect=dialect,
                                        work_dir=work_dir,
                                    )
                            except Exception as exc:
                                critic_lost += [(out_id, mode)] if providers.may_be_billed(exc) else []
                                per_mode[mode] = {"error": str(exc)}
                                extra_warnings.append(f"Critic ({mode}) skipped on {out_id}: {exc}")
                            else:
                                per_mode[mode] = c_res
                                critic_usd += float(c_res.get("cost_usd") or 0.0)
                                verdict_val = str(c_res.get("verdict") or "").strip().lower()
                                defects = [str(d) for d in (c_res.get("blocking_defects") or []) if str(d).strip()]
                                if c_res.get("ai_slop_detected") is True and not any(
                                    "ai_slop" in d.lower() or "slop" in d.lower() for d in defects
                                ):
                                    defects.append("ai_slop_detected")
                                if c_res.get("fabricated_motion_graphics_detected") is True and not any(
                                    "fabricated" in d.lower() or "motion graphic" in d.lower() for d in defects
                                ):
                                    defects.append("fabricated_motion_graphics_detected")
                                if verdict_val in ("local_fix", "regenerate") or defects:
                                    extra_warnings.append(
                                        f"Critic ({mode}) on {out_id} reported `{verdict_val or 'defect'}`"
                                        + (f": {'; '.join(defects[:3])}" if defects else ".")
                                    )
                                    rows.append({
                                        "check": f"critic_{mode}",
                                        "output": out_id,
                                        "status": "fail",
                                        "got": verdict_val or "defect",
                                        "limit": "pass (zero blocking_defects)",
                                        "fix": (
                                            "; ".join(defects[:3])
                                            if defects
                                            else f"Resolve Critic ({mode}) `{verdict_val}` findings before shipping."
                                        ),
                                    })
                    finally:
                        shutil.rmtree(work_dir, ignore_errors=True)
                    critic_by_out[out_id] = per_mode
                critic_report = {
                    "modes": modes,
                    "cost_usd": round(critic_usd, 6),
                    "outputs": critic_by_out,
                }
        failed = [row for row in rows if row["status"] == "fail"]
        report = {"version": files.VERIFY_VERSION, "status": "fail" if failed else "ready", "rows": rows, "look": look,
                  "outputs": sums, "usd": round(critic_usd, 6), "at": workspace.now(),
                  **({"critic": critic_report} if critic_report is not None else {}),
                  **({"reference_parity": parity_by_out} if parity_by_out else {})}
        written.append(ws.rel(files.save_report(ws, run_id, report)))
        if plan.get("kind") != "video":
            post_json_path = files.out_folder(ws, run_id) / "post.json"
            if post_json_path.is_file():
                try:
                    bundle_doc = ws.read_json(post_json_path)
                except (OSError, ValueError):
                    bundle_doc = None
                if isinstance(bundle_doc, dict):
                    preview_html = social_copy.render_post_preview_html(
                        run_id,
                        plan,
                        bundle_doc,
                        verify_report=report,
                    )
                    preview_path = files.out_folder(ws, run_id) / "preview.html"
                    ws.write(preview_path, preview_html)
                    written.append(ws.rel(preview_path))
    shown = runs.view(ws, run_id)
    did = f"render verify: fail; {len(failed)} measured row(s) failed" if failed else \
        f"render verify: ready; {len(rows)} measured row(s) hold, and a person can look"
    stale = [out["id"] for out in shown["outputs"] if out["state"] != "built"]
    warnings = list(dict.fromkeys([
        *([f"This is not finished: {len(failed)} check(s) failed, {', '.join(dict.fromkeys(f'`{row['check']}`' for row in failed))}. `ok` says that the checks ran, and `status` what they found. "
           "Repair what `rows` names before a person gets it."] if failed else []),
        *extra_warnings,
        *([f"{', '.join(stale)} is not built as the plan and the board are now: this report measures the file as it lies. "
           "Rebuild with `render` (`action: build`) and verify again."] if stale else []),
    ]))
    extra_answer: dict = {}
    if critic_report is not None:
        extra_answer["critic"] = critic_report
    if critic_lost:
        extra_answer["critic_lost"] = critic_lost
    if parity_by_out:
        extra_answer["reference_parity"] = parity_by_out
    return answer(did, where.run_next(ws, shown), warnings=warnings, files=list(dict.fromkeys(written)),
                  status=report["status"], rows=rows, look=look, usd=round(critic_usd, 6), run=shown["run"],
                  steps=runs.steps(shown), **extra_answer)


def _as_it_is_now(records: list[dict]) -> None:
    """Refuse a finished film that is not what the person sees on the page any more."""
    if (old := [record["id"] for record in records if record.get("changed")]):
        raise Refused(fault("time", "run", outputs.CHANGED, old, "Call `render` (`action: both`) with this run: it makes the film as it is now, at no cost, and measures it."))


def save(ws: Workspace, run_id: str) -> dict:
    """Save the finished films of a run to the Library because a person asked for it, or say where they stand."""
    if files.plan(ws, run_id).get("kind") != "video" or not files.run(ws, run_id).get("video_outputs"):
        raise Refused(fault("time", "run", "`render` save sends the finished films of a run to the Library", None,
                            "Build the film first with `render` (`action: both`)."))
    if not library.configured():
        raise Refused(fault("auth", "run", "the Library belongs to a workspace, so saving to it needs an API key", None,
                            "Add the key, or keep the film on this computer: it is finished."))
    _as_it_is_now(outputs.records(files.run(ws, run_id), files.plan(ws, run_id)))
    rows = keep.save(ws, run_id, asked=True)
    words, warnings = keep.said(rows)
    return answer(f"render save: {words or 'nothing was saved'}", where.run_next(ws, runs.view(ws, run_id)), warnings=warnings, library=rows)


def export(ws: Workspace, run_id: str) -> dict:
    """The finished films of a run as folders that work without OpenClips, with a word about each file that stayed here."""
    _as_it_is_now(outputs.records(files.run(ws, run_id), files.plan(ws, run_id)))
    rows = take_along.folder(ws, run_id)
    warnings = [f"Not in the folder: `{one['file']}`, because {one['why']}." for row in rows for one in row["left_out"]]
    if (yours := list(dict.fromkeys(name for row in rows for name in row["yours"]))):
        warnings.append(f"These came from the person, and nobody has said whose they are: {', '.join(yours)}. Ask before the folder goes to anybody else.")
    lie = " and ".join(str(ws.path(row["folder"])) if getattr(ws.host, "near", False) else row["folder"] for row in rows)
    return answer(f"render export: {len(rows)} folder{'s' if len(rows) > 1 else ''} with the film and its page. Nothing was sent, and it cost $0.00",
                  person(f"Your film and the page it was drawn from lie in {lie}. The folder works without OpenClips: README.md in it says how to open it and how to draw the film again. "
                         "It holds copies, so nothing here changes when somebody works on it."),
                  warnings=warnings, **where.shown_run(runs.view(ws, run_id)), exported=rows)


def _resolve_reference_assets(ws: Workspace, board_id: str, style_slug: str) -> tuple[Path | None, dict | None]:
    """Resolve optional local `reference_mp4` and `reference_blueprint` for a board/style."""
    board_dir = ws.path("boards", board_id)
    board_root = board_dir.resolve()
    lib_root = data.data_root().resolve()

    candidates: list[tuple[str, Path, Path]] = [
        ("board", board_dir / "reference_blueprint.json", board_root),
    ]
    slug = str(style_slug or "").strip()
    if slug and "/" not in slug and "\\" not in slug and ".." not in slug and not slug.startswith("."):
        candidates.append((
            "library",
            data.data_root() / "_library" / "style_research" / slug / "reference_blueprint.json",
            lib_root,
        ))

    source_kind = ""
    bp_path: Path | None = None
    blueprint: dict | None = None
    for kind, cand, confine_root in candidates:
        if not cand.is_file():
            continue
        try:
            cand.resolve().relative_to(confine_root)
            loaded = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(loaded, dict):
            source_kind = kind
            bp_path = cand
            blueprint = loaded
            break
    if blueprint is None or bp_path is None:
        return None, None

    raw_refs: list[str] = []
    primary = blueprint.get("primary_reference")
    if isinstance(primary, str) and primary.strip():
        raw_refs.append(primary.strip())
    elif isinstance(primary, dict):
        for key in ("local_video", "video_path", "path", "file"):
            val = primary.get(key)
            if isinstance(val, str) and val.strip():
                raw_refs.append(val.strip())

    for list_key in ("accepted", "accepted_references"):
        entries = blueprint.get(list_key)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, str) and entry.strip():
                raw_refs.append(entry.strip())
            elif isinstance(entry, dict):
                for key in ("local_video", "video_path", "path", "file"):
                    val = entry.get(key)
                    if isinstance(val, str) and val.strip():
                        raw_refs.append(val.strip())

    bases: tuple[Path, ...] = (board_dir,) if source_kind == "board" else (bp_path.parent, data.data_root())
    ref_mp4: Path | None = None
    for raw in raw_refs:
        if "\x00" in raw:
            continue
        p = Path(raw)
        if p.is_absolute():
            # Workspace-scoped blueprints must NEVER resolve absolute paths; library blueprints
            # may only resolve paths confined strictly inside `data.data_root()`.
            if source_kind != "library":
                continue
            try:
                resolved_abs = p.resolve()
                resolved_abs.relative_to(lib_root)
            except (OSError, ValueError):
                continue
            if resolved_abs.is_file():
                ref_mp4 = p
                break
            continue
        for base in bases:
            probe = base / p
            try:
                resolved = probe.resolve()
                resolved.relative_to(base.resolve())
            except (OSError, ValueError):
                continue
            if resolved.is_file():
                ref_mp4 = probe
                break
        if ref_mp4 is not None:
            break

    if ref_mp4 is None:
        confinement = board_root if source_kind == "board" else bp_path.parent.resolve()
        for folder in (bp_path.parent, bp_path.parent / "videos"):
            if folder.is_dir():
                for cand_mp4 in sorted(folder.glob("*.mp4")):
                    try:
                        resolved_mp4 = cand_mp4.resolve()
                        resolved_mp4.relative_to(confinement)
                    except (OSError, ValueError):
                        continue
                    if resolved_mp4.is_file():
                        ref_mp4 = cand_mp4
                        break
            if ref_mp4 is not None:
                break

    return ref_mp4, blueprint


def _extract_plan_post_copy(plan: dict) -> str:
    """Join accompanying post variant text, thread items, and first_comment from `plan.post`."""
    post = plan.get("post")
    if not isinstance(post, dict):
        return ""
    parts: list[str] = []
    for variant in post.get("variants") or ():
        if not isinstance(variant, dict):
            continue
        ch = str(variant.get("channel") or "").strip()
        segs: list[str] = []
        if isinstance(variant.get("text"), str) and variant["text"].strip():
            segs.append(variant["text"].strip())
        if isinstance(variant.get("thread"), list):
            segs.extend(str(item).strip() for item in variant["thread"] if isinstance(item, str) and item.strip())
        if isinstance(variant.get("first_comment"), str) and variant["first_comment"].strip():
            segs.append(variant["first_comment"].strip())
        if segs:
            block = "\n".join(segs)
            parts.append(f"[{ch}]\n{block}" if ch else block)
    return "\n\n".join(parts)


def _left(ws: Workspace, run: dict, plan: dict, checked: dict) -> tuple[list[str], list[str]]:
    rows, kept = draw.rows_of(ws, run, plan, checked), {record["id"]: record for record in run.get("outputs", ())}
    left, warnings = [], []
    chosen = outputs.picks(ws, tokens=outputs.used(plan))
    for frame in frames.of(plan):
        needs = outputs.needs(ws, plan, frame, rows, chosen)
        warnings += [w for w in (needs["look_warning"], *(pick["warning"] for pick in needs["fonts"].values())) if w]
        if outputs.current(ws, run["id"], kept.get(frame["id"]), needs["digest"])[0] != "built":
            left.append(frame["id"])
    pb = outputs.post_bundle_view(ws, run, plan)
    needs_pdf = draw._plan_needs_pdf(plan)
    if (pb and pb["state"] != "built") or (needs_pdf and (pb is None or pb["state"] != "built" or not pb.get("pdf"))):
        left.append(outputs.POST_BUNDLE_ID)
    return left, list(dict.fromkeys(warnings))


def _ended(ws: Workspace, run_id: str, record: dict) -> dict:
    draw.answered(ws, run_id, record)
    if record["state"] == "failed":
        raise Refused(*record["errors"])
    if record.get("kind") == "video":
        return _said_video(ws, run_id, record)
    return _said(ws, run_id, record["built"], record["warnings"], record["files"])


def _engine() -> dict:
    return {"engine": renderer.ENGINE, "version": renderer.VERSION}


def _said(ws: Workspace, run_id: str, built: list[str], warnings: list[str], written: list[str]) -> dict:
    shown = runs.view(ws, run_id)
    built_outs = [o for o in shown["outputs"] if o["id"] in built]
    if built_outs and all(o.get("engine") == "native" for o in built_outs):
        eng_info = {"engine": "native", "version": "2.0"}
    else:
        eng_info = _engine()
    engine = f"{eng_info['engine']} {eng_info['version']}"
    did = f"render build: {engine} drew {len(built)} file(s): {', '.join(built)}" if built else \
        "render build: every file is built already; nothing was drawn"
    return answer(did, where.run_next(ws, shown), warnings=warnings, files=written, **where.shown_run(shown), built=built,
                  engine=eng_info)


def _said_video(ws: Workspace, run_id: str, result: dict) -> dict:
    shown = runs.view(ws, run_id)
    built_ids = list(result.get("built") or ())
    warnings = [*dict.fromkeys(result.get("warnings") or ()), *changes.lost(ws, run_id)]
    written = list(dict.fromkeys(result.get("files") or ()))
    last_engine = dict(result.get("engine") or {})
    video_outputs = list(result.get("video_outputs") or ())
    before = {"previous": list(result["previous"])} if result.get("previous") else {}
    eng_label = f"{last_engine.get('engine', 'video')} {last_engine.get('version', '')}".strip()
    if "episode" in result:
        chapters_rendered = list(result.get("chapters_rendered") or ())
        chapters_cached = list(result.get("chapters_cached") or ())
        did = (
            f"render build: {eng_label} assembled {len(built_ids)} multi-chapter episode(s): {', '.join(built_ids)} "
            f"({len(chapters_rendered)} chapter(s) rendered, {len(chapters_cached)} cached)"
            if built_ids
            else "render build: every episode is built already; nothing was rendered"
        )
        return answer(
            did,
            where.run_next(ws, shown),
            warnings=warnings,
            files=written,
            **where.shown_run(shown),
            built=built_ids,
            video_outputs=video_outputs,
            engine=last_engine,
            episode=result.get("episode", ""),
            chapters_txt=result.get("chapters_txt", ""),
            chapters_rendered=chapters_rendered,
            chapters_cached=chapters_cached,
            **before,
        )
    same = list(result.get("same_picture") or ())
    drawn = [one for one in built_ids if one not in same]
    did = "render build: " + "; ".join([
        *([f"{eng_label} rendered {len(drawn)} video(s): {', '.join(drawn)}"] if drawn else []),
        *([f"{', '.join(same)} kept its picture, since only the sound had changed, and got the new sound"] if same else []),
        *([] if built_ids else ["every video is built already; nothing was rendered"]),
    ])
    return answer(
        did,
        where.run_next(ws, shown),
        warnings=warnings,
        files=written,
        **where.shown_run(shown),
        built=built_ids,
        video_outputs=video_outputs,
        engine=last_engine,
        timeline=result.get("timeline", ""),
        **before,
    )
