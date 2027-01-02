"""Batch Viral Variant Factory — 1 Accepted Clone Run -> N Low-Cost Variants via `$0` `reuse_from`.

Given one completed source Run inside the active Account (strict ADR-0001 tenant isolation),
synthesizes N variant plans that swap only the requested hook, awareness stage, language/dialect,
spoken lines, or specific item/beat overrides while automatically binding every unchanged paid
asset from `source_run` into `reuse_from` at `$0.00`.

Every variant passes through:
1. Dependency-aware diffing (`frame`, `end_frame`, `source_image`, `audio_ref`, `ref`,
   `reference_video`, `paste`) so downstream items whose upstream input changed regenerate cleanly.
2. Pre-spend `hooks.lint_video_hook` check per variant (catching banned openers, AI slop, and
   BHS ekavian/ijekavian dialect leaks before a single cent is spent).
3. Real `plans.check` + `runs.stand` Money Gate quoting (`delta_usd`, `saved_usd`, `savings_pct`).

A source Run that is a Starter Film (`core/films.py`) also takes `swap`: what a person gives for each
thing on the film's swap list. Those values go to every place that holds them, in the Plan and in the
scenes. A film that still speaks of our invented example is refused, with the place and the question.

Level 0 `core/` module: zero hardcoded providers, models, styles, formats, widgets, or fonts.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from typing import Any

from core import accounts, brand, catalog, files, film_shots, films, hooks, jobs, plans, prompt, runs, swaps, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

AWARENESS_STAGES: tuple[str, ...] = (
    "unaware",
    "problem_aware",
    "solution_aware",
    "product_aware",
    "most_aware",
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _replace_opening_sentence(full_text: str, hook_text: str) -> str:
    """Replace the opening sentence of narration with `hook_text` while preserving the body."""
    clean_hook = hook_text.strip()
    if not clean_hook:
        return full_text
    if clean_hook[-1] not in ".!?":
        clean_hook += "."
    body = full_text.strip()
    if not body:
        return clean_hook
    parts = _SENTENCE_SPLIT_RE.split(body, maxsplit=1)
    if len(parts) == 1:
        return clean_hook
    return f"{clean_hook} {parts[1].strip()}"


PACE = ("slow_shot_pace", "monotonous_screensaver")   # the warnings about the length of a shot as it is generated


def _item_dependencies(item: dict[str, Any]) -> set[str]:
    """Return all upstream plan item IDs that `item` depends on."""
    deps: set[str] = set()
    for field in ("frame", "end_frame", "source_image", "audio_ref", "ref", "reference_video"):
        val = item.get(field)
        if isinstance(val, str) and val.strip():
            deps.add(val.strip())
    for ref_id in item.get("refs") or ():
        if isinstance(ref_id, str) and ref_id.strip():
            deps.add(ref_id.strip())
    paste = item.get("paste")
    if isinstance(paste, dict):
        for k in ("wide", "close", "from_crop", "from", "onto"):
            val = paste.get(k)
            if isinstance(val, str) and val.strip():
                deps.add(val.strip())
    return deps


def _available_manifest_items(ws: Workspace, source_run: str, source_manifest: dict[str, Any]) -> set[str]:
    """Return paid item IDs from `source_run` whose recorded output file exists on disk."""
    available: set[str] = set()
    for row in source_manifest.get("rows") or ():
        if not isinstance(row, dict):
            continue
        item_id = row.get("item")
        rel = row.get("file")
        if not isinstance(item_id, str) or not isinstance(rel, str) or not rel.strip():
            continue
        try:
            fpath = ws.path("runs", source_run, rel.strip())
        except ValueError:
            continue
        if fpath.is_file():
            available.add(item_id)
    return available


def _strip_reuse(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "reuse_from"}


def _deep_merge_dict(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_dict(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _swapped(ws: Workspace, film: dict[str, Any] | None, source_run: str, plan: dict[str, Any], spec: dict[str, Any], idx: int) -> dict[str, Any]:
    """The person's things in the places of a Starter Film: its new Plan, scenes, colours and files, and every fault."""
    where = f"variants[{idx}].swap"
    out: dict[str, Any] = {"plan": plan, "pages": {}, "colours": {}, "own": {}, "given": {}, "errors": [], "notes": []}
    if film is None:
        if "swap" in spec or "make_from" in spec:
            raise Refused(fault("reference", where, "`swap` changes a Starter Film that was brought into this Account, and this Run is none", source_run,
                                "Bring a film in with `style` (`action: fork`, `pack`: its slug from `films`), or change this Run with `item_overrides` and `beat_overrides`."))
        return out
    asked = "swap" in spec or "make_from" in spec
    if film["itself"] or not asked:
        out["pages"] = films.pages(ws, film, source_run)
        out["given"] = dict(film["given"])
    if not asked:
        return out
    if film["itself"] and (changed := films.changed_by_hand(ws, film)):
        raise Refused(*changed)
    if not film["itself"]:
        longer = (plan.get("edit") or {}).get("longer")
        raise Refused(fault("reference", where, "`swap` starts from the film itself, not from a film that was made from it", source_run,
                            f"Make the same call with `run: {film['run']}`, with what was given before and what changes: {json.dumps(films.as_asked(film['given']), ensure_ascii=False)}."
                            + (f" Then write `edit.longer: {json.dumps(longer)}` into its Plan: these are the lengths that the person chose for the scenes." if longer else "")))
    bare = films.out_of_run(plan, source_run)
    out["given"], out["errors"], out["notes"] = films.given(ws, film, bare, spec.get("swap", {}), where, spec.get("make_from"))
    try:
        new, out["pages"], out["colours"] = swaps.swapped(film["record"], bare, out["pages"], out["given"])
    except swaps.NoPlace as no:
        raise Refused(fault("reference", where, f"a line that `swap` changes is not in this film: {no}", spec.get("swap"), "Bring the film in again under another `name`.")) from None
    out["own"] = {one["name"]: one["path"] for one in out["given"].values() if isinstance(one, dict) and "path" in one}
    out["notes"] += brand.on_film(ws, film, new, out["pages"], out["given"], out["own"])
    out["plan"] = films.in_run(new, source_run)
    return out


def _with_paths(value: Any, own: dict[str, str]) -> Any:
    """A Plan that names a person's files where they lie now, for a check before the new Run has its copies."""
    if isinstance(value, dict):
        return {k: _with_paths(v, own) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_paths(v, own) for v in value]
    return own.get(value, value) if isinstance(value, str) else value


def _of_the_run(ws: Workspace, source_run: str, plan: dict[str, Any]) -> dict[str, Any]:
    """Each file that lies in the source Run's own folder and that the Plan names from there: the new Run needs it too.

    Never a take, nor anything else that the platform writes: the new Run makes its own under the same names, and an old
    take that lies there first would be taken for the one that was just paid."""
    takes = {row["file"] for row in files.manifest(ws, source_run)["rows"]} if files.manifest_file(ws, source_run).is_file() else set()
    found: dict[str, Any] = {}
    for _, text in swaps.strings({k: v for k, v in plan.items() if k != "items"}):
        if len(text) > 200 or text in takes or text.startswith(("runs/", "boards/", "raw/", "edit/", "out/", "jobs/")) or not re.fullmatch(r"[\w][\w ./-]*\.\w+", text) or ".." in text:
            continue
        path = ws.path("runs", source_run, text)
        if path.is_file():
            found[text] = path
    return found


def synthesize_variant_plan(
    ws: Workspace,
    *,
    source_run: str,
    base_plan: dict[str, Any],
    source_manifest: dict[str, Any],
    spec: dict[str, Any],
    start_plan: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build one variant plan from `base_plan` and compute its dependency-safe `$0` `reuse_from` set.

    `start_plan` is the same Plan with a person's things already in their places (`swap`)."""
    if not isinstance(spec, dict):
        raise Refused(fault("shape", "variants", "each variant entry must be an object", spec, "Pass objects with at least `label`."))

    variant_plan = copy.deepcopy(start_plan or base_plan)
    variant_plan.pop("reuse_from", None)
    for it in variant_plan.get("items") or ():
        if isinstance(it, dict):
            it.pop("reuse_from", None)

    label = str(spec.get("label") or "variant").strip()
    lang = str(spec.get("language") or "").strip() or None
    dialect = str(spec.get("dialect") or "").strip() or None
    awareness = str(spec.get("awareness_stage") or "").strip() or None
    if awareness and awareness not in AWARENESS_STAGES:
        raise Refused(fault(
            "shape", "variants.awareness_stage",
            f"`awareness_stage` must be one of: {', '.join(AWARENESS_STAGES)}",
            awareness,
            f"Use one of: {', '.join(AWARENESS_STAGES)}.",
            allowed=list(AWARENESS_STAGES),
        ))

    if lang:
        variant_plan["language"] = lang

    if awareness or spec.get("hook_mechanism") or spec.get("goal"):
        brief = dict(variant_plan.get("brief") or {})
        if awareness:
            brief["awareness_stage"] = awareness
        if spec.get("hook_mechanism"):
            brief["hook_mechanism"] = str(spec["hook_mechanism"]).strip()
        if spec.get("goal"):
            brief["goal"] = str(spec["goal"]).strip()
        variant_plan["brief"] = brief

    items = [it for it in (variant_plan.get("items") or ()) if isinstance(it, dict)]
    by_id = {it["id"]: it for it in items if isinstance(it.get("id"), str)}
    base_by_id = {
        it["id"]: _strip_reuse(it)
        for it in (base_plan.get("items") or ())
        if isinstance(it, dict) and isinstance(it.get("id"), str)
    }

    # Apply language propagation to spoken/transcribed items unless explicitly overridden below
    base_lang = str(base_plan.get("language") or "").strip() or None
    if lang and lang != base_lang:
        for it in items:
            if it.get("job") in ("voice", "speech"):
                it["language"] = lang

    # Apply voice_text / hook_text convenience overrides
    voice_text = str(spec.get("voice_text") or "").strip() or None
    hook_text = str(spec.get("hook_text") or "").strip() or None
    if voice_text or hook_text:
        first_voice = next((it for it in items if it.get("job") == "voice"), None)
        if first_voice is not None:
            if voice_text:
                first_voice["text"] = voice_text
            elif hook_text:
                first_voice["text"] = _replace_opening_sentence(str(first_voice.get("text") or ""), hook_text)
        else:
            first_spoken_video = next((it for it in items if it.get("job") == "video" and it.get("says")), None)
            if first_spoken_video is not None:
                if voice_text:
                    first_spoken_video["says"] = voice_text
                elif hook_text:
                    first_spoken_video["says"] = _replace_opening_sentence(str(first_spoken_video.get("says") or ""), hook_text)

    # Apply explicit per-item overrides
    raw_item_overrides = spec.get("item_overrides")
    if isinstance(raw_item_overrides, dict):
        for target_id, patch in raw_item_overrides.items():
            if target_id not in by_id or not isinstance(patch, dict):
                continue
            merged = _deep_merge_dict(by_id[target_id], patch)
            merged["id"] = target_id
            merged["job"] = by_id[target_id]["job"]
            by_id[target_id].clear()
            by_id[target_id].update(merged)

    # Apply frame0_text and explicit beat_overrides on `plan.edit`
    frame0_text = str(spec.get("frame0_text") or "").strip() or None
    edit = variant_plan.get("edit")
    if isinstance(edit, dict):
        beats = edit.get("beats") if isinstance(edit.get("beats"), list) else []
        if frame0_text and beats:
            for b in beats:
                if not isinstance(b, dict):
                    continue
                if float(b.get("at") or b.get("start_s") or 0.0) <= 0.5:
                    if isinstance(b.get("vars"), dict) and "lines" in b["vars"]:
                        b["vars"]["lines"] = [ln.strip() for ln in frame0_text.splitlines() if ln.strip()]
                    elif "text" in b or "headline" in b:
                        b["text" if "text" in b else "headline"] = frame0_text
                    else:
                        b["text"] = frame0_text
                    break
        raw_beat_overrides = spec.get("beat_overrides")
        if isinstance(raw_beat_overrides, dict):
            for b in beats:
                if isinstance(b, dict) and b.get("id") in raw_beat_overrides and isinstance(raw_beat_overrides[b["id"]], dict):
                    b.update(_deep_merge_dict(b, raw_beat_overrides[b["id"]]))
        elif isinstance(raw_beat_overrides, list):
            by_bid = {b["id"]: b for b in beats if isinstance(b, dict) and isinstance(b.get("id"), str)}
            for entry in raw_beat_overrides:
                if isinstance(entry, dict) and entry.get("id") in by_bid:
                    by_bid[entry["id"]].update(_deep_merge_dict(by_bid[entry["id"]], entry))

    # Compute changed items + propagate invalidation through dependency edges
    force_regen = {str(x).strip() for x in (spec.get("regenerate_items") or ()) if isinstance(x, str) and x.strip()}
    available = _available_manifest_items(ws, source_run, source_manifest)

    changed: set[str] = set(force_regen)
    for it in items:
        iid = it.get("id")
        if not isinstance(iid, str):
            continue
        if iid not in base_by_id or _strip_reuse(it) != base_by_id[iid]:
            changed.add(iid)
        # On-camera speech video items change when plan language changes
        if lang and lang != base_lang and it.get("job") == "video" and it.get("says"):
            changed.add(iid)

    # Transitive closure: if upstream item changed, any item depending on it must regenerate too
    grew = True
    while grew:
        grew = False
        for it in items:
            iid = it.get("id")
            if not isinstance(iid, str) or iid in changed:
                continue
            if _item_dependencies(it) & changed:
                changed.add(iid)
                grew = True

    reusable_paid: list[str] = []
    fresh_paid: list[str] = []
    for it in items:
        iid = it.get("id")
        if not isinstance(iid, str) or it.get("job") not in plans.PAID:
            continue
        if iid not in changed and iid in available:
            reusable_paid.append(iid)
        else:
            fresh_paid.append(iid)

    if reusable_paid:
        variant_plan["reuse_from"] = {"run": source_run, "items": reusable_paid}

    # Extract spoken hook line + Frame-0 text for `$0` hook/dialect lint
    spoken_sample = hook_text or voice_text or ""
    if not spoken_sample:
        first_v = next((it for it in items if it.get("job") == "voice" and it.get("text")), None)
        if first_v:
            spoken_sample = _SENTENCE_SPLIT_RE.split(str(first_v["text"]).strip(), maxsplit=1)[0]
        else:
            first_sv = next((it for it in items if it.get("job") == "video" and it.get("says")), None)
            if first_sv:
                spoken_sample = _SENTENCE_SPLIT_RE.split(str(first_sv["says"]).strip(), maxsplit=1)[0]

    meta = {
        "label": label,
        "awareness_stage": awareness or (variant_plan.get("brief") or {}).get("awareness_stage"),
        "language": variant_plan.get("language") or base_lang,
        "dialect": dialect,
        "reused_items": reusable_paid,
        "fresh_items": fresh_paid,
        "spoken_hook": spoken_sample,
        "frame0_text": frame0_text or "",
    }
    return variant_plan, meta


def plan_variants(
    ws: Workspace,
    *,
    source_run: str,
    variants: list[dict[str, Any]],
    account_id: str | None = None,
    dry_run: bool = False,
    part: bool = False,
) -> dict[str, Any]:
    """Generate and validate N low-cost child Run plans from one completed `source_run`. With `part`, a film made from a Starter Film
    may still speak of our example: the person fills in the rest later, and its finished film waits for that (`films.held`)."""
    src_id = str(source_run or "").strip()
    if not re.fullmatch(files.RUN_ID, src_id):
        raise Refused(fault(
            "reference", "source_run",
            "`source_run` must be a valid run id (`r_xxxxxxxx`) inside the active Account",
            source_run,
            "Pass a completed run id from the active Account.",
        ))
    if not files.run_file(ws, src_id).is_file() or not files.plan_file(ws, src_id).is_file():
        raise Refused(fault(
            "reference", "source_run",
            "`source_run` must exist with a saved plan inside the active Account",
            src_id,
            "Choose a completed Run inside the active Account (cross-Account variant spawning is forbidden).",
        ))
    if not isinstance(variants, list) or not variants:
        raise Refused(fault(
            "shape", "variants",
            "`variants` must be a non-empty list of variant specifications",
            variants,
            "Pass at least one variant object with `label` and overrides (`hook_text`, `language`, `dialect`, `awareness_stage`, `item_overrides`, `beat_overrides`).",
        ))

    base_plan, film = files.plan(ws, src_id), films.of(ws, src_id)
    source_manifest = files.manifest(ws, src_id) if files.manifest_file(ws, src_id).is_file() else {"rows": []}

    acct_rec: dict[str, Any] = {}
    if account_id:
        try:
            acct_rec = accounts.get(ws.top, account_id) or {}
        except Exception:
            acct_rec = {}

    # Compute fresh full-run baseline cost (without reuse) for transparent savings math
    unreused_base = copy.deepcopy(base_plan)
    unreused_base.pop("reuse_from", None)
    for it in unreused_base.get("items") or ():
        if isinstance(it, dict):
            it.pop("reuse_from", None)
    base_checked = plans.check(ws, unreused_base)
    live = jobs.Asking()   # one stretch of time for the live prices of every variant, and one answer for what they share
    base_usd = 0.0
    if not base_checked["errors"]:
        probe_run = {"version": files.RUN_VERSION, "id": "r_00000000", "estimate": None, "takes": []}
        base_stand = runs.stand(ws, probe_run, unreused_base, base_checked, live, keep=False)
        base_usd = round(float((base_stand.get("estimate") or {}).get("total_usd") or 0.0), 4)

    results: list[dict[str, Any]] = []
    written: list[str] = []
    total_delta_usd = 0.0
    total_saved_usd = 0.0

    variants = [spec if isinstance(spec, dict) else {"label": f"variant-{idx + 1}"} for idx, spec in enumerate(variants)]
    changed = [_swapped(ws, film, src_id, base_plan, spec, idx) for idx, spec in enumerate(variants)]
    if len({tuple(sorted(mine["colours"].items())) for mine in changed if mine["colours"]}) > 1:   # said before anything is written
        raise Refused(fault("shape", "variants", "all films of one Board have one set of colours", [mine["colours"] for mine in changed],
                            "Make the film in the other colours from a Board of its own: `style` `action: fork` with the same film and another `name`."))
    for idx, (spec, mine) in enumerate(zip(variants, changed)):
        v_plan, meta = synthesize_variant_plan(
            ws,
            source_run=src_id,
            base_plan=base_plan,
            source_manifest=source_manifest,
            spec=spec,
            start_plan=mine["plan"],
        )
        if film:
            where = f"variants[{idx}].swap"
            faded, notes = films.colour_faults(ws, film, v_plan["board"], mine["colours"], where)
            takes = films.own_takes(ws, film, v_plan)
            asked = spec.get("swap")
            no = {error["field"].removeprefix(f"{where}.") for error in mine["errors"]}
            tried = ((set(asked) if isinstance(asked, dict) else set()) | no) - set(mine["given"])     # an answer that was refused is told once, as what it is
            if any(name.endswith("make_from") for name in no):
                tried |= {s["id"] for s in film["record"]["swap"] if "make" in s}
            seen = films.looked_at(ws, film, v_plan, src_id, pages_=mine["pages"], own=mine["own"])
            left = [] if part else [one for one in films.still(film, seen, mine["given"], takes, where) if not tried & set(one.get("allowed") or ())]
            told = tried | {name for one in left for name in one.get("allowed") or ()}
            mine["errors"] = [*mine["errors"], *faded, *left]
            mine["notes"] = [*mine["notes"], *notes, *films.ours_still(film, seen, mine["given"], told), *films.people(film, films.in_use(film, seen, takes))]
        eff_lang = meta["language"] or str(acct_rec.get("language") or "en")
        eff_dialect = meta["dialect"] or prompt.dialect_for(acct_rec, eff_lang) or ""
        hook_issues = hooks.lint_video_hook(
            meta["spoken_hook"],
            on_screen_text=meta["frame0_text"],
            language=eff_lang,
            dialect=eff_dialect,
        ) if (meta["spoken_hook"] or meta["frame0_text"]) else []

        checked = plans.check(ws, _with_paths(v_plan, mine["own"]))
        if mine["errors"]:   # what the person still has to give comes first: the rest of the Plan stands on it
            checked = {**checked, "errors": [*mine["errors"], *checked["errors"]]}
        checked["warnings"] = [*mine["notes"], *checked["warnings"]]
        if checked["errors"]:
            results.append({
                "label": meta["label"],
                "ok": False,
                "run": None,
                "awareness_stage": meta["awareness_stage"],
                "language": eff_lang,
                "dialect": eff_dialect or None,
                "reused_items": meta["reused_items"],
                "fresh_items": meta["fresh_items"],
                "delta_usd": None,
                "saved_usd": 0.0,
                "savings_pct": 0.0,
                "hook_issues": hook_issues,
                "errors": checked["errors"],
                "warnings": checked["warnings"],
            })
            continue

        new_run_id: str | None = None
        if dry_run:
            probe = {"version": files.RUN_VERSION, "id": "r_00000000", "estimate": None, "takes": []}
            est = runs.stand(ws, probe, v_plan, checked, live, keep=False)["estimate"]
        else:
            carried = _of_the_run(ws, src_id, v_plan)
            new_run_id = ws.mint("runs", "r")
            run_rec = {
                "version": files.RUN_VERSION,
                "id": new_run_id,
                "estimate": None,
                "takes": [],
                **({"film": {**{k: film["mark"][k] for k in ("slug", "version", "sha256")}, "run": film["run"], "given": films.kept(mine["given"])}} if film else {}),
                "by": ws.who()["user"],
                "at": workspace.now(),
            }
            try:
                with ws.lease(runs.scope(new_run_id)):
                    for name, path in carried.items():
                        page = mine["pages"].get(name) if name.startswith("scenes/") else None
                        written.append(ws.rel(ws.write(ws.path("runs", new_run_id, name), page if page is not None else path.read_bytes())))
                    for name, path in mine["own"].items():
                        written.append(ws.rel(ws.write(ws.path("runs", new_run_id, name), ws.path(path).read_bytes())))
                    if film:
                        checked = plans.check(ws, v_plan, run_id=new_run_id)
                        if not checked["errors"] and mine["colours"]:      # the Board changes once the film stands, and never for one that does not
                            catalog.patch_board(ws.top, str(ws.account_id), v_plan["board"], look_patch=mine["colours"], approve=True,
                                                reason=f"the person's own colours for a film made from {film['mark']['slug']}")
                            checked = plans.check(ws, v_plan, run_id=new_run_id)
                        if checked["errors"]:
                            raise Refused(*checked["errors"])
                        checked["warnings"] = [*mine["notes"], *checked["warnings"]]
                    written.append(ws.rel(files.save_plan(ws, new_run_id, v_plan)))
                    reused_rows = runs.materialize_reused(ws, new_run_id, checked)
                    if reused_rows:
                        written.append(ws.rel(files.manifest_file(ws, new_run_id)))
                    est = runs.stand(ws, run_rec, v_plan, checked, live)["estimate"]
                    run_rec["estimate"] = est
                    written.append(ws.rel(files.save_run(ws, run_rec)))
            except BaseException:      # a Run is there whole or not at all
                shutil.rmtree(ws.path("runs", new_run_id), ignore_errors=True)
                raise

        # What waits for an earlier take, such as the words of a new voice, is paid in the same Run: the person hears of it now
        waiting = sum(float(row.get("usd") or 0.0) for row in est.get("rows") or () if row.get("waits") and not row.get("pays"))
        delta_usd = round(float(est.get("to_pay_usd") or 0.0) + waiting, 4)
        shots = film_shots.told(mine["given"], est.get("rows") or [])
        if shots:     # the film shows a part of each: how long one lasts by itself says nothing about its pace
            mine_ = {item for one in shots for item in one["items"]}
            checked["warnings"] = [films.shots_said(shots, delta_usd), *(one for one in checked["warnings"] if not (isinstance(one, dict) and one["code"] in PACE and {one.get("item"), *(one.get("items") or ())} <= {None, *mine_}))]
        saved_usd = round(max(0.0, float(est.get("saved_usd") or (base_usd - delta_usd))), 4)
        denom = base_usd if base_usd > 0 else (delta_usd + saved_usd)
        savings_pct = round((saved_usd / denom) * 100.0, 1) if denom > 0 else 0.0
        total_delta_usd = round(total_delta_usd + delta_usd, 4)
        total_saved_usd = round(total_saved_usd + saved_usd, 4)

        results.append({
            "label": meta["label"],
            "ok": True,
            "run": new_run_id,
            "awareness_stage": meta["awareness_stage"],
            "language": eff_lang,
            "dialect": eff_dialect or None,
            "reused_items": meta["reused_items"],
            "fresh_items": meta["fresh_items"],
            "delta_usd": delta_usd,
            "delta_formatted": jobs.dollars(delta_usd),
            "saved_usd": saved_usd,
            "saved_formatted": f"${saved_usd:.2f}",
            "savings_pct": savings_pct,
            "estimate": est,
            **({"changed": sorted(mine["given"])} if film else {}),
            **({"shots": shots} if shots else {}),
            "hook_issues": hook_issues,
            "errors": [],
            "warnings": checked["warnings"],
        })

    created_count = sum(1 for r in results if r["ok"] and r["run"])
    valid_count = sum(1 for r in results if r["ok"])
    return {
        "source_run": src_id,
        "dry_run": bool(dry_run),
        "base_usd": base_usd,
        "base_formatted": f"${base_usd:.2f}",
        "total_variants": len(results),
        "valid_variants": valid_count,
        "created_runs": created_count,
        "total_delta_usd": total_delta_usd,
        "total_delta_formatted": jobs.dollars(total_delta_usd),
        "total_saved_usd": total_saved_usd,
        "total_saved_formatted": f"${total_saved_usd:.2f}",
        "variants": results,
        "files": list(dict.fromkeys(written)),
    }
