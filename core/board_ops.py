"""The verb `board`: a mood board is made, takes references, draws its assets through the gate
of paid jobs, takes a person's decisions, and shows itself as one page."""
from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from adapters import network, personal, pictures
from core import cast, data, files, jobs, media, page, prompt, status, style as looks, where, workspace
from core.answer import Refused, agent, answer, fault, person
from core.workspace import Workspace

DRAW = "sheet.draw"   # the task of the registry that draws an asset's sheet


def _visual_meta_for(blob: bytes) -> dict | None:
    """Compute $0 local visual metadata (`describe_image_local`) when available, never failing intake."""
    fn = getattr(pictures, "describe_image_local", None)
    if not callable(fn):
        return None
    try:
        meta = fn(blob)
        return meta if isinstance(meta, dict) and meta else None
    except Exception:
        return None


def new(ws: Workspace, args: dict) -> dict:
    """Make a board. Its id holds no words, its name is a field, and it starts in the style that
    platform data marks as the start, recorded as approved by the platform's own rule."""
    name = args["name"].strip()
    twins = [b for b in files.board_ids(ws) if _name(ws, b) == name]
    style = data.start_style()
    at, by = workspace.now(), ws.who()["user"]
    board_id = ws.mint("boards", "b")
    files.save_board(ws, {
        "version": files.BOARD_VERSION, "id": board_id, "name": name, "style": style, "references": [],
        "decisions": [{"item": files.STYLE, "decision": "approve", "seen": looks.shipped_seen(style),
                       "how": "default", "by": by, "at": at}],
        "by": by, "at": at})
    shown = status.view(ws, board_id)
    warnings = [f"Another board has the same name: {', '.join(twins)}."] if twins else []
    return answer(f"board new: made the board {board_id}", where.board_step(ws, shown), warnings=warnings,
                  files=[ws.rel(files.board_file(ws, board_id))], board=shown["board"], items=shown["items"])


def add(ws: Workspace, args: dict) -> dict:
    """Keep picture files as references of a board, each under the hash of its content and with
    whose it is. Each file is judged alone: one that is no whole picture of a known kind is
    refused with an error of its own, and the others are still kept. A file that is already kept
    is not kept twice; when the call says whose it is, or gives a note, and that differs, the
    claim or the note changes and a warning says what changed. A note that the call does not
    give again is kept: it may be the only record of a licence."""
    board_id = args["board"]
    if "rights" in args and args["rights"] not in files.RIGHTS:
        allowed = list(files.RIGHTS)
        raise Refused(fault("shape", "rights", "`rights` is one of the allowed values for board references",
                            args["rights"], f"Set `rights` to one of: {', '.join(allowed)}.", allowed=allowed))
    kept, already, errors, warnings, written = [], [], [], [], []
    files.board(ws, board_id)   # a board that is not there is refused before anything is held or written
    with ws.lease(f"boards/{board_id}"):
        board = files.board(ws, board_id)
        rows = {r["sha256"]: r for r in board["references"]}
        at, by = workspace.now(), ws.who()["user"]
        shows = args.get("shows", files.LOOK_REFERENCE)
        if shows == files.STYLE:
            raise Refused(fault("shape", "shows", "a reference shows the look or one asset of the board", shows,
                                f"Leave `shows` out for the look, or give the id of an asset: `{files.STYLE}` is the style's own."))
        for i, given in enumerate(args["files"]):
            try:
                blob, kind = _picture(given, f"files[{i}]", ws=ws)
            except Refused as no:
                errors += no.errors
                continue
            sha = hashlib.sha256(blob).hexdigest()
            claim = {"rights": args.get("rights", files.RIGHTS[0])} | ({"note": args["note"]} if "note" in args else {})
            if sha in rows:
                row, said = rows[sha], []
                # The person says again whose it is: the last claim holds. The note is the one record of a
                # licence, so it is kept unless the call gives another one.
                if "rights" in args and args["rights"] != row["rights"]:
                    said.append(f"The claim on {row['id']} changed: it was `{row['rights']}` and is now `{args['rights']}`."
                                + (f" Its note is kept: `{row['note']}`." if "note" in row and "note" not in args else ""))
                if "note" in args and args["note"] != row.get("note"):
                    was = f"it was `{row['note']}`" if "note" in row else "it had none"
                    said.append(f"The note on {row['id']} changed: {was} and is now `{args['note']}`.")
                if said:
                    row = {**row, **{k: args[k] for k in ("rights", "note") if k in args}, "by": by, "at": at}
                    warnings += said
                if "shows" in args and shows != row["shows"]:   # the person says again what it shows
                    warnings.append(f"{row['id']} showed `{row['shows']}` and now shows `{shows}`.")
                    row = {**row, "shows": shows, "by": by, "at": at}
                rows[sha] = row
                already.append(row["id"])
                continue
            name = f"references/{sha}.{media.PICTURES[kind]}"
            written.append(ws.write(ws.path("boards", board_id, name), blob))
            vmeta = _visual_meta_for(blob)
            rows[sha] = {"id": f"r-{sha[:8]}", "kind": "picture", "shows": shows, "file": name, "sha256": sha,
                         "source": f"file: {Path(given).name}", **claim,
                         **({"visual_meta": vmeta} if vmeta else {}), "by": by, "at": at}
            kept.append(rows[sha])
        if kept or warnings:
            board["references"] = list(rows.values())
            written.append(files.save_board(ws, board))
    shown = status.view(ws, board_id)
    did = f"board add: kept {len(kept)} new reference(s)" + \
        (f", {len(already)} was already kept" if already else "") + (f", refused {len(errors)}" if errors else "")
    return answer(did, where.board_step(ws, shown), errors=errors, warnings=warnings,
                  files=[ws.rel(p) for p in written], board=shown["board"], kept=kept, already=already)


def show(ws: Workspace, args: dict) -> dict:
    """Return the board as JSON, and write its page for a person to open in a browser."""
    shown = status.view(ws, args["board"])
    path = page.file(ws, args["board"])
    wrote = not page.current(ws, shown)
    if wrote:
        ws.write(path, page.render(shown))
    did = "board show: wrote the page" if wrote else "board show: the page already shows the board as it is"
    return answer(did, where.board_step(ws, shown), files=[ws.rel(path)], **shown, page=ws.rel(path))


def draw(ws: Workspace, args: dict) -> dict:
    """Draw the sheet of one asset in the board's style, through the gate of paid jobs.

    The words of a new asset are saved with its first estimate, which is free. New words of a
    kept asset wait apart (`proposed.json`) until a yes pays for them: an estimate changes nothing
    that a person approved, and neither does a yes that is refused. With no `approve` the call
    returns the estimate, with the prompt that would be sent, and spends nothing. With the yes
    that names this estimate it starts one job, once: the same yes again returns that job, and a
    yes for another estimate pays nothing. A yes that comes with no words pays for the words that
    wait apart when it names their estimate.

    The asset's identity pictures (the board's references that show it) go first, in the way the
    model's record names a bound picture, and the style's own pictures fill the room that is left
    under the record's limit. A real person is drawn only with their record of consent, and a
    `study` picture is never their identity: it may guide the first take of a kind whose layout
    allows it, and only that one, also while it still runs. What the model cannot take is refused
    before any estimate, with the models that fit; what nobody has tried on it, such as a face, is
    warned of. An exact file is never drawn.

    The live price is read before the board is locked (`jobs.priced`), so several drawings of one
    board can be asked about at once, and each holds the board once and shortly.
    """
    files.board(ws, args["board"])   # a board that is not there is refused before anything is held or written
    return jobs.priced(lambda live: _draw(ws, args, live))


def _draw(ws: Workspace, args: dict, live: jobs.Asking) -> dict:
    board_id, approve = args["board"], args.get("approve")
    with live.hold(ws, status.scope(board_id)):
        board = files.board(ws, board_id)
        kept = files.asset(ws, board_id, args["asset"])
        apart = files.proposed(ws, board_id, args["asset"]) if kept is not None and not files.exact(kept) else None
        if approve and apart and apart["estimate"] == approve["estimate"] and not any(word in args for word in _GIVEN):
            args = {**apart["given"], **args}   # the yes pays for the words that wait apart
        asset, changed = _asset(ws, board_id, args)
        if status.view(ws, board_id)["items"][0]["state"] != "approved":
            raise Refused(fault("time", "board", "a board draws in a style that a person approved", board["style"],
                                "Show the board, and let the person decide on its style first."))
        if (no := cast.consent(ws, asset)):   # nothing of a real person leaves without their consent
            raise Refused(*no)
        scope = status.scope(board_id)
        by_id = {job["id"]: job for job in jobs.records(ws, scope)}
        # A round is never used twice: each take has its own name, so its file is its own.
        next_round = max((take["round"] for take in asset["takes"]), default=0) + 1
        # The take that this yes already paid for, if any: its request is asked for again, not a new one.
        same = next((take for take in asset["takes"] if approve and take["job"] in by_id
                     and by_id[take["job"]]["approval"]["estimate"] == approve["estimate"]), None)
        # The newest take has no job: the call that wrote it was cut off before the job's record. Nothing was sent
        # under its name, so it keeps the name, and the estimate is the one that its yes named.
        left = asset["takes"][-1] if not same and asset["takes"] and asset["takes"][-1]["job"] not in by_id else None
        again = same or left
        model = args.get("model") or (by_id[same["job"]]["model"] if same else data.default_model(DRAW))
        if not same:
            rec_m = data.model(model) or {}
            prov_m = str(rec_m.get("provider") or "")
            miss_m = data.provider_missing_keys(prov_m) if prov_m else []
            if miss_m:
                ready_alts = [
                    alt for alt in data.models("image")
                    if alt != model and data.provider_ready(str((data.model(alt) or {}).get("provider") or ""))
                ]
                alt_txt = f" Or pass `model` set to one of: {', '.join(ready_alts)}." if ready_alts else ""
                raise Refused(fault(
                    "machine", "model",
                    f"provider `{prov_m}` for `{model}` has its required credentials set ({', '.join(miss_m)})",
                    ", ".join(miss_m),
                    (f"Remove this explicit model override to use `{data.default_model(DRAW)}`."
                     if data.default_model(DRAW) in ready_alts else
                     f"Set {', '.join(miss_m)} in the plugin configuration or keep an owned image locally.") + alt_txt,
                    allowed=ready_alts or None,
                ))
        # Someone else's picture goes with the first take only: a take that is asked for later goes
        # without it while an earlier draw is in-flight, refused by the provider, or done.
        # Failed or uncertain draws do not burn the one-time study reference.
        prior_takes = asset["takes"][:asset["takes"].index(again)] if again else asset["takes"]
        made = _study_spent(prior_takes, by_id)
        ask, warnings = _ask(ws, board, asset, again["round"] if again else next_round, model, made)
        if left:
            warnings.append(f"{left['id']} of {asset['id']} was left over: the call that asked for it was cut off before the job's "
                            "record was saved, so nothing was sent. The yes that named this estimate starts it once.")
        ask.update(paid=by_id[same["job"]] if same else None, stopped=_stopped(asset, by_id))
        estimate, sends = jobs.quote(ws, scope, [ask], live)
        held_apart = changed and kept is not None   # new words of a kept asset: apart until a yes pays for them
        written = [ws.rel(files.save_asset(ws, board_id, asset))] if changed and kept is None else []
        if not approve or estimate["digest"] != approve["estimate"]:
            fresh = estimate if not same else jobs.quote(
                ws, scope, [_ask(ws, board, asset, next_round, model, _study_spent(asset["takes"], by_id))[0]], live)[0]
            words = ask["job"]["prompt"]
            if held_apart:
                written.append(ws.rel(_apart(ws, board_id, asset["id"], args, fresh)))
                warnings.append(_APART.format(asset=asset["id"]))
            if approve:   # the request changed since the yes
                return answer("board draw: nothing spent; the yes names another estimate", _yes(board_id, asset, fresh, args),
                              errors=[jobs.wrong_yes(approve["estimate"], fresh["digest"])], warnings=warnings, files=written,
                              asset=_words(asset), prompt=words, estimate=fresh)
            open_ = [by_id[take["job"]] for take in asset["takes"] if take["job"] in by_id and by_id[take["job"]]["state"] in jobs.HELD]
            if open_:
                warnings.append(f"A take of {asset['id']} is not at its end yet (the job {open_[-1]['id']}): this estimate is for one more.")
            return answer("board draw: nothing spent; a yes is needed", _yes(board_id, asset, estimate, args), warnings=warnings,
                          files=written, asset=_words(asset), prompt=words, estimate=estimate)
        if not same:
            # The take is written before the job is started, so no job runs that the board does not know.
            ask["id"] = left["job"] if left else jobs.mint()   # a left-over take keeps the id that its job was to get
            before = asset["takes"]
            asset["takes"] = before[:-1 if left else None] + [{"id": ask["take"], "of": files.VARIANT, "round": left["round"] if left else next_round,
                                                               "job": ask["id"], "style": looks.of(ws, board)["seen"]}]
            written = [ws.rel(files.save_asset(ws, board_id, asset))]
        try:
            (job,) = jobs.pay(ws, scope, estimate, sends, approve)   # a request that a job already has is not started again
        except Refused:   # nothing was started, so the board keeps no take of it, and the asset its words as they were
            if not same:
                files.save_asset(ws, board_id, kept if kept is not None else {**asset, "takes": before})
                if held_apart:
                    _apart(ws, board_id, asset["id"], args, estimate)
            raise
        if apart is not None and (held_apart or apart["estimate"] == approve["estimate"]):
            files.proposed_file(ws, board_id, asset["id"]).unlink(missing_ok=True)   # the yes paid for them
        did = f"board draw: this yes already started the job {job['id']}; nothing new was sent" if same else \
            f"board draw: started the job {job['id']}"
    return answer(did, where.board_step(ws, status.view(ws, board_id)), warnings=warnings, files=written,
                  asset=_words(asset), job=jobs.brief(job), estimate=estimate)


def _stopped(asset: dict, by_id: dict) -> dict | None:
    """The job of an asset's newest take, when it was stopped because its price had changed."""
    last = by_id.get(asset["takes"][-1]["job"]) if asset["takes"] else None
    return last if last and last["state"] == "refused" and last.get("price_now") else None


_GIVEN = ("kind", *files.WORDS, "sheet_notes", "real", "person")   # what of a draw's call is the asset's words
_APART = ("The new words of {asset} are kept apart until a yes pays for them: {asset} keeps its words as they are, "
          "and so does what a person approved of it.")


def _apart(ws: Workspace, board_id: str, asset_id: str, args: dict, estimate: dict) -> Path:
    """Keep the words of a draw's call apart from a kept asset, with the estimate that a yes to them names."""
    return files.save_proposed(ws, board_id, asset_id, {
        "version": files.PROPOSED_VERSION, "given": {word: args[word] for word in _GIVEN if word in args},
        "estimate": estimate["digest"], "by": ws.who()["user"], "at": workspace.now()})


def keep(ws: Workspace, args: dict) -> dict:
    """Keep an exact file, such as a logo, as an asset of the board: byte for byte, under the
    hash of its bytes, with whose it is. When an SVG drawing is given, keep the original `.svg`
    alongside a transparent high-resolution `.png` raster and record the `.png` as the asset's
    file so every downstream pipeline receives an exact PNG. No model draws it, now or later."""
    if args.get("rights") not in files.EXACT_RIGHTS:
        allowed = list(files.EXACT_RIGHTS)
        got = args.get("rights")
        extra = ""
        if got == "publisher":
            extra = (
                " `rights: publisher` applies only to `cast` (`action: consent`) for third-party public recordings; "
                "for an exact brand asset use `mine` (the brand's own asset), `licensed` (commercial licence), "
                "or `reference` (internal pilot/test only — blocks publishing until upgraded)."
            )
        elif got == "study":
            extra = " `rights: study` applies only to `cast` (`action: add_ref`) look references."
        raise Refused(fault("shape", "rights", f"`rights` for `cast keep` is one of: {', '.join(allowed)}", got,
                            f"Set `rights` to one of: {', '.join(allowed)}.{extra}", allowed=allowed))
    board_id, asset_id = args["board"], args["asset"]
    files.board(ws, board_id)
    blob, kind = _exact(args["file"], ws=ws)
    if asset_id in files.TAKEN:
        raise Refused(fault("shape", "asset", "an asset has an id of its own", asset_id, "Give the asset another id."))
    sha = hashlib.sha256(blob).hexdigest()
    is_svg = kind == media.SVG
    png_blob: bytes | None = None
    png_sha = ""
    if is_svg and files.asset(ws, board_id, asset_id) is None:
        png_blob = pictures.rasterize_svg(blob, size=media.svg_size(blob))
        png_sha = hashlib.sha256(png_blob).hexdigest()
    with ws.lease(status.scope(board_id)):
        board = files.board(ws, board_id)
        kept = files.asset(ws, board_id, asset_id)
        kept_was_new = kept is None
        same_kept = kept is not None and files.exact(kept) and (kept["sha256"] == sha or kept.get("svg_sha256") == sha)
        if kept is not None and not same_kept:
            raise Refused(fault("shape", "asset", "an asset id names one thing: a kept exact file is never replaced", asset_id,
                                "Give the new file another id."))
        written, warnings = [], []
        if kept is not None and (kept["name"], kept["what"]) != (args["name"].strip(), args["what"].strip()):
            warnings.append(f"{asset_id} is kept as `{kept['name']}`: `{kept['what']}`. The words of a kept exact file "
                            "are not changed: give the file another id to keep it under other words.")
        if same_kept:
            prev_rights = kept.get("rights")
            prev_note = kept.get("note")
            new_note = args["note"] if "note" in args else prev_note
            if prev_rights != args["rights"] or prev_note != new_note:
                kept = {**kept, "rights": args["rights"]}
                if "note" in args:
                    kept["note"] = args["note"]
                written.append(files.save_asset(ws, board_id, kept))
                if prev_rights != args["rights"]:
                    warnings.append(
                        f"Updated rights of kept exact asset `{asset_id}` from `{prev_rights}` to `{args['rights']}`."
                    )
        if kept is None:
            at, by = workspace.now(), ws.who()["user"]
            if is_svg:
                if png_blob is None:
                    png_blob = pictures.rasterize_svg(blob, size=media.svg_size(blob))
                    png_sha = hashlib.sha256(png_blob).hexdigest()
                svg_name = f"{sha}.{media.SVG}"
                name = f"{png_sha}.{media.PICTURES['PNG']}"
                written.append(ws.write(ws.path("boards", board_id, "assets", asset_id, svg_name), blob))
                written.append(ws.write(ws.path("boards", board_id, "assets", asset_id, name), png_blob))
                vmeta = _visual_meta_for(png_blob)
                kept = {"version": files.ASSET_VERSION, "id": asset_id, "kind": files.EXACT, "name": args["name"].strip(),
                        "what": args["what"].strip(), "file": name, "sha256": png_sha,
                        "svg_file": svg_name, "svg_sha256": sha, "rights": args["rights"],
                        **({"note": args["note"]} if "note" in args else {}),
                        **({"visual_meta": vmeta} if vmeta else {}),
                        "source": f"file: {Path(args['file']).name}",
                        "by": by, "at": at}
            else:
                name = f"{sha}.{kind}"
                written.append(ws.write(ws.path("boards", board_id, "assets", asset_id, name), blob))
                vmeta = _visual_meta_for(blob)
                kept = {"version": files.ASSET_VERSION, "id": asset_id, "kind": files.EXACT, "name": args["name"].strip(),
                        "what": args["what"].strip(), "file": name, "sha256": sha, "rights": args["rights"],
                        **({"note": args["note"]} if "note" in args else {}),
                        **({"visual_meta": vmeta} if vmeta else {}),
                        "source": f"file: {Path(args['file']).name}",
                        "by": by, "at": at}
            written.append(files.save_asset(ws, board_id, kept))
            seen = status.exact_seen(ws, board_id, kept)
            board["decisions"].append({"item": asset_id, "decision": "approve", "seen": seen,
                                       "file": ws.rel(files.exact_file(ws, board_id, kept)),
                                       "said": "kept as an exact file", "how": "kept", "by": by, "at": at})
            written.append(files.save_board(ws, board))
        shown = status.view(ws, board_id)
    if kept_was_new:
        did = f"board keep: kept {asset_id} as an exact file"
    elif written:
        did = f"board keep: updated rights/note on kept exact file {asset_id}"
    else:
        did = f"board keep: {asset_id} is kept already; nothing changed"
    return answer(did, where.board_step(ws, shown), warnings=warnings, files=[ws.rel(p) for p in written],
                  asset=next(i for i in shown["items"] if i["id"] == asset_id))


def learn(ws: Workspace, args: dict) -> dict:
    """Learn the board's style in one round, through the gate of paid jobs.

    A round is one reading and three test pictures, and one estimate covers all four. With no
    `approve` the call returns that estimate and spends nothing, and changes nothing. With the yes
    that names it, the round is written and its reading starts. The pictures need the words that
    the reading writes: once its job is done, the same yes again checks those words and draws the
    three pictures, which that yes already covered. A round whose words fail the check, or whose
    references show more than one look, stops there, before any picture is paid. The live prices
    are read while the board is free (`jobs.priced`).
    """
    files.board(ws, args["board"])   # a board that is not there is refused before anything is held or written
    written: list[str] = []
    return jobs.priced(lambda live: _learn(ws, args, live, written))


def _learn(ws: Workspace, args: dict, live: jobs.Asking, worded: list[str]) -> dict:
    board_id, approve = args["board"], args.get("approve")
    with live.hold(ws, status.scope(board_id)):
        board = files.board(ws, board_id)
        scope = status.scope(board_id)
        by_id = {job["id"]: job for job in jobs.records(ws, scope)}
        rounds = files.rounds(ws, board_id)
        # The newest round has no job for its reading: the call that wrote it was cut off before the job's record.
        # Nothing was sent under its number, so the round that is asked for now takes that number again.
        left = rounds[-1] if rounds and rounds[-1]["jobs"].get(looks.READING) not in by_id else None
        rounds = rounds[:-1] if left else rounds
        given = next((r for r in rounds if approve and r["estimate"] == approve["estimate"]), None)
        if given:
            return _go_on(ws, board, given, by_id, live, worded)
        # A yes to what is left of a round whose cost changed after its reading: its pictures.
        rest = next((r for r in rounds if approve and looks.view(ws, board, r, by_id)["state"] == "ready"
                     and _rest(ws, board, r, by_id, live)[0]["digest"] == approve["estimate"]), None)
        if rest:
            return _go_on(ws, board, rest, by_id, live, worded, approve)
        rnd, warnings = _round(ws, board, args, rounds)
        round_asks = _round_asks(ws, board, rnd)
        for ask in round_asks:
            rec_a = data.model(ask["model"]) or {}
            prov_a = str(rec_a.get("provider") or "")
            miss_a = data.provider_missing_keys(prov_a) if prov_a else []
            if miss_a:
                raise Refused(fault(
                    "machine", "model",
                    f"provider `{prov_a}` for `{ask['model']}` has its required credentials set ({', '.join(miss_a)})",
                    ", ".join(miss_a),
                    "Use an Account Board and call `style` with `action: learn` and `style_parts` "
                    "containing drawn, colours and finish. Keep `approve_style: false` until approved. "
                    "This local path costs $0.00 and needs no provider key.",
                ))
        estimate, sends = jobs.quote(ws, scope, round_asks, live)
        if left:
            same = left["estimate"] == estimate["digest"]
            warnings.append(f"Round {left['round']} of the style was left over: the call that asked for it was cut off before the "
                            "job's record was saved, so nothing was sent. "
                            + ("The yes that named this estimate starts it once." if same else
                               "This call asks for another round than it was, and that round gets its number."))
        shown = {"round": _planned(rnd), "reading": {"model": sends[0]["record"]["name"], "message": sends[0]["ask"]["job"]["prompt"]},
                 "pictures": [{"subject": s, "shows": w} for s, w in looks.guide()["subjects"].items()], "estimate": estimate}
        if not approve or approve["estimate"] != estimate["digest"]:
            running = [r["round"] for r in rounds if looks.view(ws, board, r, by_id)["state"] in ("reading", "ready", "drawing")]
            if running:
                warnings.append(f"Round {running[-1]} of the style is not at its end yet: this estimate is for one more.")
            if approve:   # the round changed since the yes
                return answer("board learn: nothing spent; the yes names another estimate", _learn_yes(board, args, rnd, estimate),
                              errors=[jobs.wrong_yes(approve["estimate"], estimate["digest"])], warnings=warnings, **shown)
            return answer("board learn: nothing spent; a yes is needed", _learn_yes(board, args, rnd, estimate), warnings=warnings, **shown)
        # The round is written before its job is started, so no job runs that the board does not know.
        kept = left["jobs"] if left and left["estimate"] == estimate["digest"] else {}   # a left-over round keeps the ids that its jobs were to get
        rnd = {**rnd, "estimate": estimate["digest"],
               "jobs": {take: kept.get(take) or jobs.mint() for take in (looks.READING, *looks.guide()["subjects"])}}
        if left:   # no job ever had it: the round that is paid now takes its number
            files.round_file(ws, board_id, left["round"]).unlink()
        written = [ws.rel(files.save_round(ws, board_id, rnd))]
        sends[0]["ask"]["id"] = rnd["jobs"][looks.READING]
        try:
            (job,) = jobs.pay(ws, scope, estimate, sends[:1], approve)
        except Refused:   # nothing was started, so the board keeps no round of it
            files.round_file(ws, board_id, rnd["round"]).unlink()
            raise
    return answer(f"board learn: started round {rnd['round']} of the style with its reading, the job {job['id']}",
                  where.board_step(ws, status.view(ws, board_id)), warnings=warnings, files=written,
                  **{**shown, "round": _planned(rnd)}, job=jobs.brief(job))


def _go_on(ws: Workspace, board: dict, rnd: dict, by_id: dict, live: jobs.Asking, written: list[str], again: dict | None = None) -> dict:
    """The same yes again: it returns what it started, and draws the test pictures of its round
    when the reading is done and its words pass the check. It starts nothing twice. When the
    round costs other than its yes said (a price changed after the reading), its pictures wait
    for a new yes to what is left of it: `again`. `written` names the files of the call, also those
    of a start that stopped to read a price."""
    board_id, n, scope = board["id"], rnd["round"], status.scope(board["id"])
    shown = looks.view(ws, board, rnd, by_id)
    if shown["state"] != "ready":
        if shown["state"] == "stopped":
            jobs.keep_at_most(ws, scope, 0.0, rnd["estimate"])
            did, errors = f"board learn: round {n} stopped before any picture was drawn; nothing more is spent", shown["errors"]
        else:
            did, errors = f"board learn: this yes already started round {n} ({shown['state']}); nothing new was sent", []
        return answer(did, where.board_step(ws, status.view(ws, board_id)), errors=errors, warnings=shown["warnings"],
                      round=shown)
    path = files.round_words(ws, board_id, n)
    read = by_id[rnd["jobs"][looks.READING]]
    if not path.is_file():   # the style that the round wrote, once: it is never written again
        if live.looking:   # it is written under the lock, and only then is it known what to ask
            raise jobs.Unpriced({})
        style = looks.written(ws, board_id, rnd, read)
        head = {"version": files.STYLE_VERSION, "round": n, "title": style["title"], "feel": style["feel"], "groups": style["groups"],
                "written_by": {"model": read["model"], "api_id": _api_id(read), "job": read["id"]}}
        written.append(ws.rel(ws.write(path, _style_file(head, style["words"]))))
    parsed_round = data.parse(path)
    round_meta = {k: v for k, v in parsed_round.items() if k != "body"}
    estimate, sends = jobs.quote(ws, scope, _round_asks(ws, board, rnd, parsed_round["body"], meta=round_meta), live)
    yes = read["approval"]   # the person's yes, as it was given
    if estimate["digest"] != rnd["estimate"]:   # a price, a model or a reference changed since the yes
        estimate, sends = _rest(ws, board, rnd, by_id, live)
        sends = [None, *sends]
        if not again or again["estimate"] != estimate["digest"]:
            return answer(f"board learn: nothing spent; the pictures of round {n} cost other than the yes said",
                          _rest_yes(board, n, estimate), errors=[jobs.wrong_yes(rnd["estimate"], estimate["digest"])],
                          files=written, round=shown, estimate=estimate)
        yes = again
        jobs.keep_at_most(ws, scope, 0.0, rnd["estimate"])   # the new yes takes its place
    for send in sends[1:]:
        send["ask"]["id"] = rnd["jobs"][send["ask"]["take"].removeprefix(f"r{n}-")]
    made = jobs.pay(ws, scope, estimate, sends[1:], yes)
    shown = status.view(ws, board_id)
    now = next(r for r in shown["items"][0]["rounds"] if r["round"] == n)
    return answer(f"board learn: the words of round {n} pass the check; started its {len(made)} test pictures",
                  where.board_step(ws, shown), warnings=now["warnings"], files=written, round=now,
                  jobs=[jobs.brief(job) for job in made], estimate=estimate)


def _rest(ws: Workspace, board: dict, rnd: dict, by_id: dict, live: jobs.Asking) -> tuple[dict, list[dict]]:
    """The estimate of what is left of a round whose reading is done: its test pictures, in the
    words that the reading wrote."""
    path = files.round_words(ws, board["id"], rnd["round"])
    if path.is_file():
        parsed = data.parse(path)
        words, meta = parsed["body"], {k: v for k, v in parsed.items() if k != "body"}
    else:
        words, meta = looks.written(ws, board["id"], rnd, by_id[rnd["jobs"][looks.READING]])["words"], None
    return jobs.quote(ws, status.scope(board["id"]), _round_asks(ws, board, rnd, words, meta=meta)[1:], live)


def _rest_yes(board: dict, n: int, estimate: dict) -> dict:
    """The stop before the money of what is left of round `n`, when its cost changed after the yes."""
    row = estimate["rows"][0]
    return person(f"The pictures of round {n} of the style cost other than the person's yes said: a price or a model "
                  f"changed after its reading. Spend {jobs.dollars(estimate['total_usd'])} ({jobs.price_said(row)} for each) on its "
                  f"{len(estimate['rows'])} test pictures by {row['model']} at {row['provider']}? {_noted(estimate)}"
                  f"{_count(estimate)} file(s) of the workspace go with them.",
                  tool="board_learn", args={"board": board["id"], "approve": {"estimate": estimate["digest"]}},
                  fill=["approve.said"])


def _round(ws: Workspace, board: dict, args: dict, rounds: list[dict]) -> tuple[dict, list[str]]:
    """The next round of the style, as the call asks for it, and what is weak about its input.
    Nothing is written here."""
    guide, warnings = looks.guide(), []
    looked = [r for r in board["references"] if r["kind"] == "picture" and r["shows"] == "look"]
    known = {r["id"]: r for r in looked}
    group = looks.chosen(rounds)   # the group that the person chose last holds until they choose again
    if "references" in args:
        if (wrong := [i for i in args["references"] if i not in known]):
            raise Refused(fault("reference", "references", "each id names a look reference of this board", wrong,
                                "Use the ids of references that `board_show` lists.", allowed=list(known)))
        looked = [known[i] for i in dict.fromkeys(args["references"])]
    elif group is not None:
        left = [r["id"] for r in looked if r["id"] not in group]
        looked = [known[i] for i in group if i in known]
        if left:
            warnings.append(f"This round reads the {len(looked)} reference(s) that the person chose: {', '.join(left)} "
                            "stay unread. Name the ones to read with `references` to choose again.")
    if len(looked) > guide["read"]:
        warnings.append(f"A round reads {guide['read']} references at most: it reads the first {guide['read']} of "
                        f"{len(looked)}. Name the ones to read with `references`.")
        looked = looked[:guide["read"]]
    last = files.last_decision(board["decisions"], files.STYLE)
    redo = {"round": int(Path(last["file"]).stem[1:]), "said": last["said"]} \
        if last and last["decision"] == "redo" and "file" in last else None
    words = (args.get("words") or "").strip()
    if not looked and not words and not redo:
        raise Refused(fault("shape", "references", "a round reads the board's look references, the person's words, or both",
                            None, "Add reference pictures with `board_add`, or give the person's own words about the look "
                            "in `words`."))
    if not looked:
        warnings.append("No reference picture: the style is written from words alone, and its test pictures are drawn "
                        "with no reference.")
    elif len(looked) == 1:
        warnings.append("One reference picture: the style may hold things of that one picture, and not only its look.")
    at, by = workspace.now(), ws.who()["user"]
    return {"version": files.ROUND_VERSION, "round": max((r["round"] for r in rounds), default=0) + 1, "estimate": "",
            "references": [{"id": r["id"], "file": f"{status.scope(board['id'])}/{r['file']}", "sha256": r["sha256"],
                            "rights": r["rights"]} for r in looked],
            "words": words, "redo": redo, "jobs": {}, **({"chosen": True} if "references" in args or group is not None else {}),
            "by": by, "at": at}, warnings


def _round_asks(ws: Workspace, board: dict, rnd: dict, words: str | None = None, *, meta: dict | None = None) -> list[dict]:
    """What one round asks of the gate: the reading, then a test picture of each subject. Until
    the reading has written `words`, a picture's prompt waits, and its plan stands for it."""
    guide, n, scope = looks.guide(), rnd["round"], status.scope(board["id"])
    reading, drawing = data.task(looks.READ), data.task(looks.DRAW)
    read_model = data.default_model(looks.READ)
    draw_model = data.default_model(looks.DRAW)
    pictures = [{"file": r["file"], "sha256": r["sha256"], "rights": r["rights"], "shows": guide["bound"]}
                for r in rnd["references"]]
    say = [guide["say"]["pictures"].format(n=len(pictures)) if pictures else guide["say"]["none"]]
    if rnd["words"]:
        say.append(guide["say"]["words"].format(words=rnd["words"]))
    if rnd["redo"]:
        last = data.parse(files.round_words(ws, board["id"], rnd["redo"]["round"]))["body"]
        say.append(guide["say"]["redo"].format(style=last, said=rnd["redo"]["said"]))
    asks = [{"item": files.STYLE, "take": f"r{n}-{looks.READING}", "kind": reading["kind"], "model": read_model,
             "study": True, "makes": f"{scope}/style/r{n}-{looks.READING}",
             "job": {"system": guide["body"].format_map(guide["limits"]), "prompt": "\n\n".join(say),
                     "pictures": pictures, "schema": looks.ANSWER, "tokens": guide["answer_tokens"]}}]
    record = data.model(draw_model) or {}
    needs, most = record.get("prompt") or {}, files.most_pictures(record)
    bound = pictures[:min(guide["bind"], most)]
    for subject, shows in guide["subjects"].items():
        asks.append({"item": files.STYLE, "take": f"r{n}-{subject}", "kind": drawing["kind"], "model": draw_model,
                     "study": True, "makes": f"{scope}/style/r{n}-{subject}",
                     "job": {"prompt": None if words is None else prompt.build(shows=shows, style=words, needs=needs, pictures=bound, meta=meta),
                             "shape": guide["shape"], "pictures": bound},
                     "plan": {"shows": shows, "needs": needs, "shape": guide["shape"],
                              "pictures": [[p["file"], p["sha256"]] for p in bound],
                              "style": f"the words that round {n} writes"}})
    return asks


def _planned(rnd: dict) -> dict:
    """A round as the estimate shows it: what it reads, and the person's words that it takes in."""
    return {"round": rnd["round"], "references": [r["id"] for r in rnd["references"]], "words": rnd["words"],
            "redo": rnd["redo"]}


def _learn_yes(board: dict, args: dict, rnd: dict, estimate: dict) -> dict:
    """The stop before the money of a round: what the person is asked, and the call that carries
    their yes, with the group of references that the round reads when the person chose one."""
    rows = estimate["rows"]
    read, drawn = rows[0], rows[1:]
    to = sorted({gone["to"] for gone in estimate["leaves"]})
    leaves = f"{_count(estimate)} file(s) of the workspace go with them, to {' and '.join(to)}" if to else \
        "no file leaves the workspace"
    again = {key: args[key] for key in ("words",) if key in args}
    if rnd.get("chosen"):
        again["references"] = [ref["id"] for ref in rnd["references"]]
    return person(f"Spend {jobs.dollars(estimate['total_usd'])} at most ({read['basis']} price) on one round of the style "
                  f"of {board['name']}: one reading by {read['model']} at {read['provider']}, and {len(drawn)} test "
                  f"pictures by {drawn[0]['model']} at {drawn[0]['provider']}? {_noted(estimate)}The words go to them, and {leaves}.",
                  tool="board_learn", args={"board": board["id"], **again, "approve": {"estimate": estimate["digest"]}},
                  fill=["approve.said"])


def _noted(estimate: dict) -> str:
    """How the prices of an estimate are known and which balance pays, before the rest of the question."""
    return f"{estimate['note']} " if estimate.get("note") else ""


def _count(estimate: dict) -> int:
    """How many files of the workspace leave with an estimate: each once, however many of its
    requests carry it."""
    return len({gone["file"] for gone in estimate["leaves"]})


def _style_file(head: dict, words: str) -> str:
    return "---\n" + yaml.safe_dump(head, sort_keys=False, allow_unicode=True) + "---\n" + words + "\n"


def _api_id(job: dict) -> str:
    """The provider's own, dated name of the model that did a job: as the request that was sent
    names it, or else as the model's record says it now."""
    sent = job["request"].get("model")
    return str(sent if isinstance(sent, str) else (data.model(job["model"]) or {}).get("api_id", job["model"]))


def _keep(ws: Workspace, board_id: str, chosen: dict) -> list[Path]:
    """Make an approved round the board's style: `style.md` is that round's words, with its
    three pictures as the style's own and the colours measured from them, and `style/look.json`
    holds the three colours that every page reads."""
    kept = data.parse(ws.path(chosen["file"]))
    pictures = [p["file"] for p in chosen["pictures"]]
    measured = looks.measure([ws.path(p) for p in pictures])
    graphics = {key: measured[key] for key in ("accent", "ink", "paper")}
    head = {"version": files.STYLE_VERSION, "title": kept.get("title", ""), "round": chosen["round"],
            **({"medium": kept["medium"]} if kept.get("medium") else {}),
            **({"realism_tier": kept["realism_tier"]} if kept.get("realism_tier") else {}),
            "pictures": [Path(p).relative_to(status.scope(board_id)).as_posix() for p in pictures],
            "colours": measured["colours"], "graphics": {**graphics, "feel": kept.get("feel", "")},
            "written_by": kept.get("written_by"),
            "drawn_by": {p["subject"]: {"model": p["model"], "api_id": _api_id(jobs.find(ws, p["job"])), "job": p["job"]}
                         for p in chosen["pictures"]}}
    look = {"version": files.LOOK_VERSION, **graphics, "colours": measured["colours"],
            "from": [{"file": p, "sha256": files.sha256(ws.path(p))} for p in pictures], "round": chosen["round"]}
    return [ws.write(files.style_file(ws, board_id), _style_file(head, kept["body"])), files.save_look(ws, board_id, look)]


def decide(ws: Workspace, args: dict) -> dict:
    """Record a person's decision on one item, in their words: an approval of what they saw, or
    a redo. It names the fingerprint that the board's page shows for what they judged, so
    nobody approves what was never shown, or what changed after it was shown."""
    board_id = args["board"]
    files.board(ws, board_id)
    with ws.lease(status.scope(board_id)):
        board = files.board(ws, board_id)
        shown = status.view(ws, board_id)
        item = next((i for i in shown["items"] if i["id"] == args["item"]), None)
        if item is None:
            known = [i["id"] for i in shown["items"]]
            raise Refused(fault("reference", "item", "`item` is an item of this board", args["item"],
                                f"Use one of: {', '.join(known)}.", allowed=known))
        # The style is judged as it stands, or as one of its rounds; an asset as one of its pictures.
        judged = ({item["seen"]: {}} if item["id"] == files.STYLE or item["kind"] == files.EXACT else {}) | \
            {c["seen"]: c for c in item["candidates"]}
        if not page.current(ws, shown) or args["seen"] not in judged:
            raise Refused(fault("reference", "seen", "a decision names the fingerprint that the board's page shows for "
                                "what the person judged, as the board is now", args["seen"],
                                "Call `board_show`, let the person look at the page, and give the fingerprint of what they judged.",
                                allowed=list(judged)))
        chosen = judged[args["seen"]]
        if args["decision"] == "redo" and not chosen.get("file"):
            fix = "Approve the style as it is shown, or learn a style with `board_learn`." if item["id"] == files.STYLE else \
                "Approve the item as it is shown, or leave it."
            raise Refused(fault("time", "decision", "a redo asks for another round of an item that is drawn", args["decision"], fix))
        if item["id"] == files.STYLE and args["decision"] == "approve" and not chosen.get("file") and item["learned"]:
            # The style as it stands may have been changed by hand: it is approved only with its words whole.
            where_ = ws.rel(files.style_file(ws, board_id))
            if (errors := looks.check(item["words"])):
                raise Refused(*({**e, "fix": f"{e['fix']} Mend it in {where_}, or learn the style again with `board_learn`."}
                                for e in errors))
        if item["id"] != files.STYLE and args["decision"] == "approve" and chosen.get("in_style_now") is False:
            # A take of another style is not approved as it is: its fingerprint would bind it to the style of now.
            then, now = _style_name(ws, board, chosen["style"]), _style_name(ws, board, shown["items"][0]["seen"])
            return answer(f"board decide: refused, and nothing changed; {item['id']} was drawn in another style",
                          agent("board_draw", f"Draw a new take of {item['id']} in the style that the board takes now. The "
                                "call returns its estimate first and spends nothing.", args={"board": board_id, "asset": item["id"]}),
                          errors=[fault("time", "seen", "a take is approved in the style that the board takes now",
                                        f"{chosen['take']} was drawn in {then}; the board takes {now}",
                                        f"Draw a new take of {item['id']} with `board_draw`, and let the person judge it; or ask "
                                        "for another round of it with `redo`.")],
                          board=shown["board"], items=shown["items"], stale=shown["stale"])
        file = {"file": chosen["file"]} if chosen.get("file") else {}
        run_id = _priced(ws, board_id, item, args) if "estimate" in args else None
        also = {"estimate": args["estimate"], "run": run_id} if run_id else {}
        board["decisions"].append({"item": item["id"], "decision": args["decision"], "seen": args["seen"], **file,
                                   "said": args["said"], **also, "how": "told", "by": ws.who()["user"], "at": workspace.now()})
        # An approved round becomes the board's style before the decision that names it is saved.
        written = _keep(ws, board_id, chosen) if item["id"] == files.STYLE and args["decision"] == "approve" and file else []
        written.append(files.save_board(ws, board))
        shown = status.view(ws, board_id)
        written.append(ws.write(page.file(ws, board_id), page.render(shown)))   # the page shows the decision at once
    done = "approved" if args["decision"] == "approve" else "asked for another round of"
    step = where.next_for(ws, run_id=run_id) if run_id else where.board_step(ws, shown)
    priced = f", and said yes to the estimate {args['estimate']} of the run {run_id} in the same words" if run_id else ""
    return answer(f"board decide: the person {done} {item['id']}{priced}", step,
                  files=[ws.rel(p) for p in written], board=shown["board"], items=shown["items"], stale=shown["stale"])


def _priced(ws: Workspace, board_id: str, item: dict, args: dict) -> str:
    """The run whose estimate a person said yes to in the words of their approval of the style:
    one stop asked both, because the run's plan was checked in the round that they approved. The
    yes pays nothing here; the run's `next` carries it to `generate_start`, which pays only that
    estimate as it is then."""
    if item["id"] != files.STYLE or args["decision"] != "approve":
        raise Refused(fault("shape", "estimate", "`estimate` goes with an approval of the style", args["decision"],
                            "Leave `estimate` out: a run's yes is given to `generate_start`."))
    runs_ = [run_id for run_id in files.run_ids(ws) if files.plan(ws, run_id).get("board") == board_id
             and (files.run(ws, run_id).get("estimate") or {}).get("digest") == args["estimate"]]
    if len(runs_) != 1:   # none, or two runs of the same plan: a yes names one run
        raise Refused(fault("reference", "estimate", "`estimate` is the digest of the estimate of one run of this board, "
                            "as `plan_check` returned it", args["estimate"],
                            "Give the digest that the run's `next` names, or leave `estimate` out." if not runs_ else
                            f"Runs {', '.join(runs_)} hold the same plan: approve the style without `estimate`, and give the "
                            "yes of one run to `generate_start`.", allowed=runs_ or None))
    return runs_[0]


def _style_name(ws: Workspace, board: dict, seen: str) -> str:
    """A style as a person knows it, by its fingerprint: the round that wrote it and its title,
    or the shipped style that the board started in."""
    current = looks.of(ws, board)
    shipped = f"the shipped style `{board['style']}`"
    if seen == current["seen"]:
        what = f"round {current['round']} of the style" if current["round"] else \
            shipped if not current["learned"] else "the style as it stands"
        return f"{what}, \"{current['title']}\" (style@{seen})"
    said = next((d for d in reversed(board["decisions"]) if d["item"] == files.STYLE and d["decision"] == "approve"
                 and d["seen"] == seen), None)
    if said is None:
        return f"a style that the board no longer records (style@{seen})"
    if "file" in said and ws.path(said["file"]).is_file():
        return f"round {Path(said['file']).stem[1:]} of the style, \"{data.parse(ws.path(said['file'])).get('title', '')}\" " \
               f"(style@{seen})"
    if said["how"] == "default":
        return f"{shipped}, \"{(data.style(board['style']) or {}).get('title', '')}\" (style@{seen})"
    return f"the style as it stood on {said['at']} (style@{seen})"


def _asset(ws: Workspace, board_id: str, args: dict) -> tuple[dict, bool]:
    """The asset that a draw names, with the words of this call, and whether it differs from
    what is stored. A new asset needs its kind and all its words, and a new one of a kind that
    shows people says whether it is a real person; a kept one takes the words that the call
    gives. Nothing is written here."""
    asset_id, kinds = args["asset"], data.sheets()
    kept = files.asset(ws, board_id, asset_id)
    if files.exact(kept):
        raise Refused(fault("shape", "asset", "an exact file is never drawn by a model", asset_id,
                            "Use the file as it is kept: a plan places it by code. To draw a thing like it, give it another id."))
    given = {word: args[word].strip() for word in ("kind", *files.WORDS) if word in args}
    given |= {word: args[word] for word in ("real", "person") if word in args}
    clear_sheet_notes = False
    if "sheet_notes" in args:
        clean_notes = str(args["sheet_notes"] or "").strip()
        if clean_notes:
            given["sheet_notes"] = clean_notes
        else:
            clear_sheet_notes = True
    errors = []
    if asset_id in files.TAKEN:
        errors.append(fault("shape", "asset", "an asset has an id of its own", asset_id, "Give the asset another id."))
    if "kind" in given and given["kind"] != (kept or given)["kind"]:
        errors.append(fault("shape", "kind", "an asset keeps the kind that it was made with", given["kind"],
                            f"Leave `kind` out, or make a new asset: {asset_id} is of the kind {kept['kind']}."))
    elif "kind" in given and given["kind"] not in kinds:
        errors.append(fault("shape", "kind", "the platform has a sheet layout for the kind of the asset", given["kind"],
                            f"Set `kind` to one of: {', '.join(kinds)}.", allowed=kinds))
    if kept is None:
        errors += [fault("shape", word, f"a new asset needs `{word}`", None, f"Add `{word}` to the call.")
                   for word in ("kind", *files.WORDS) if word not in given]
    if errors:
        raise Refused(*errors)
    asset = {**kept, **given} if kept else {"version": files.ASSET_VERSION, "id": asset_id, **given, "takes": [],
                                            "by": ws.who()["user"], "at": workspace.now()}
    if clear_sheet_notes:
        asset.pop("sheet_notes", None)
    if asset.get("real") is False:
        asset.pop("person", None)   # an invented figure names nobody's consent
    shows = cast.people(asset["kind"])
    if shows and kept is None and "real" not in given:
        errors.append(fault("shape", "real", "a new asset of a kind that shows people says whether it is a real person", None,
                            "Add `real`: true for a real person (with `person`, their record of consent), false for an invented one. "
                            "Ask the person; do not guess."))
    if asset.get("real") and not shows:
        errors.append(fault("shape", "real", "only an asset of a kind that shows people is a real person", asset["real"],
                            f"Leave `real` out for a {asset['kind']}.",
                            allowed=[kind for kind in kinds if cast.people(kind)]))
    if asset.get("real") and not asset.get("person"):
        errors.append(fault("shape", "person", "a real person names their record of consent", None,
                            "Add `person`: the id of their record, as `person_add` saved it."))
    if "person" in given and not asset.get("real"):
        errors.append(fault("shape", "person", "only a real person names a record of consent", given["person"],
                            "Leave `person` out, or set `real` to true."))
    if errors:
        raise Refused(*errors)
    return asset, asset != kept


def _style_meta(ws: Workspace, board: dict, look: dict) -> dict:
    """Return style frontmatter metadata enriched with optional `defaults.realism_tier` from `style.yaml`."""
    meta = dict(look.get("meta") or {})
    if meta.get("realism_tier") or (isinstance(meta.get("defaults"), dict) and meta["defaults"].get("realism_tier")):
        return meta
    candidates = [ws.path("boards", board["id"], "style.yaml")]
    slug = str((meta.get("derived_from") or {}).get("pack") or board.get("style") or "").strip()
    if slug and not files.style_file(ws, board["id"]).is_file():
        candidates.append(data.packs_dir() / "styles" / slug / "style.yaml")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        defaults = raw.get("defaults") if isinstance(raw, dict) else None
        tier = defaults.get("realism_tier") if isinstance(defaults, dict) else None
        if tier:
            meta["realism_tier"] = tier
            break
    return meta


def _ask(ws: Workspace, board: dict, asset: dict, round_: int, model: str, made: bool) -> tuple[dict, list[str]]:
    """What one take of an asset's sheet asks of the gate (the model, the prompt from its three
    parts, its bound pictures and where the picture goes), and what the person should know of
    it. Identity pictures go first and none is dropped: when they are more than the model takes,
    the gate refuses. The style's own pictures fill the room that is left. `made` says that a take
    of the asset has made a picture already: a `study` picture then goes no more."""
    task, sheet = data.task(DRAW), data.sheet(asset["kind"])
    record = data.model(model) or {}
    needs, most = record.get("prompt") or {}, files.most_pictures(record)
    take, warnings = f"{files.VARIANT}-r{round_}-a", []
    look = looks.of(ws, board)
    style_meta = _style_meta(ws, board, look)
    tier = prompt.resolve_realism_tier(look["words"], meta=style_meta)
    scope = status.scope(board["id"])
    identity = cast.identity(board, asset["id"])
    study = [r["id"] for r in identity if r["rights"] == files.RIGHTS[0]]
    if study and asset.get("real"):
        raise Refused(fault("rights", "references", "a `study` picture, someone else's, is never the identity of a real person",
                            study, "Add the person's own pictures with `rights` mine, or draw them from words alone."))
    if study and sheet.get("study") != cast.STUDY_ONCE:
        able = [kind for kind in data.sheets() if (data.sheet(kind) or {}).get("study") == cast.STUDY_ONCE]
        raise Refused(fault("rights", "references", f"a `study` picture never shows who a {asset['kind']} is", study,
                            "Add pictures that are the person's own, with `rights` mine, or draw it from words alone.",
                            allowed=able))
    if study and made:   # it guided the first draw, once
        warnings.append(f"The `study` picture(s) {', '.join(study)} guided the first draw of {asset['id']} once: "
                        "this take is drawn without them.")
        identity = [r for r in identity if r["id"] not in study]
    people = cast.people(asset["kind"])
    pictures = [{"file": f"{scope}/{r['file']}", "sha256": r["sha256"], "rights": r["rights"],
                 "role": "identity", "name": asset["name"], "people": people,
                 "shows": sheet["identity"].format(name=asset["name"])} for r in identity]
    neutral_ground = bool(sheet.get("neutral_ground")) and prompt.is_photographic(look["words"], meta=style_meta)
    if not neutral_ground:
        room = max(0, most - len(pictures))
        if len(look["pictures"]) > room:
            warnings.append(f"{record.get('name', model)} takes {most} picture(s): {room} of the style's "
                            f"{len(look['pictures'])} picture(s) go with the {len(pictures)} identity picture(s).")
        # The style's own pictures show the look: from its approval on, no reference is sent for it.
        pictures += [{**picture, "shows": looks.guide()["bound"]} for picture in look["pictures"][:room]]
    ask = {"item": asset["id"], "take": take, "kind": task["kind"], "model": model,
           "faces": bool(identity) and people, "study": bool(study) and not made,
           "job": {"prompt": "", "shape": sheet["shape"], "pictures": pictures},
           "makes": f"{scope}/assets/{asset['id']}/{take}"}
    jobs.fit(ask)   # what the model cannot take is refused before a prompt is written for it
    warnings += [f"Nobody has tried {what} on {record.get('name', model)}: its record says `{jobs.UNTESTED}`, so the provider "
                 f"may refuse the picture of {asset['name']}. A model whose record says `any` takes it as it is."
                 for what in jobs.unproven(record, ask)]
    ask["job"]["prompt"] = prompt.build(
        shows=prompt.sheet(sheet["body"], asset),
        style=look["words"],
        needs=needs,
        pictures=pictures,
        neutral_ground=neutral_ground,
        neutral_hour=bool(sheet.get("neutral_hour")),
        nobody=bool(sheet.get("nobody")),
        meta=style_meta,
        people=people,
        realism_tier=tier,
    )
    return ask, warnings


def _words(asset: dict) -> dict:
    """An asset as an answer shows it: its words, optional sheet-only notes, and the one line that stands in every prompt."""
    return {"id": asset["id"], "kind": asset["kind"], **{word: asset[word] for word in files.WORDS},
            **({"sheet_notes": asset["sheet_notes"]} if asset.get("sheet_notes") else {}),
            **{word: asset[word] for word in ("real", "person") if word in asset}, "line": prompt.line(asset)}


def _yes(board_id: str, asset: dict, estimate: dict, args: dict) -> dict:
    """The stop before money: what the person is asked, and the call that carries their yes."""
    row = estimate["rows"][0]
    leaves = f"{_count(estimate)} file(s) of the workspace go with them" if estimate["leaves"] else \
        "no file leaves the workspace"
    return person(f"Spend {jobs.dollars(estimate['total_usd'])} ({jobs.price_said(row)}) on one {row['kind']} of "
                  f"{asset['name']}, made by {row['model']} at {row['provider']}? {_noted(estimate)}{jobs.told_already([row])}With a yes, the words of the prompt go to "
                  f"{row['provider']}, and {leaves}.",
                  tool="board_draw", args={"board": board_id, "asset": asset["id"],
                                           **({"model": args["model"]} if "model" in args else {}),
                                           "approve": {"estimate": estimate["digest"]}},
                  fill=["approve.said"])


def _name(ws: Workspace, board_id: str) -> str | None:
    try:
        return files.board(ws, board_id)["name"]
    except Refused:
        return None


_STUDY_CONSUMING_STATES = frozenset({"done", "refused", "reserved", "sent", "accepted"})


def _study_spent(takes: list[dict], by_id: dict) -> bool:
    """True once an earlier take is in-flight (`HELD`), refused by the provider, or done.

    Failed or uncertain jobs never burn the one-time `study` reference.
    """
    for take in takes:
        job = by_id.get(take["job"])
        if job is not None and job.get("state") in _STUDY_CONSUMING_STATES:
            return True
    return False


def _resolve_input_path(given: str, ws: Workspace | None = None) -> Path:
    """Resolve an absolute path or a workspace-relative path safely."""
    raw = str(given or "").strip()
    path = Path(raw).expanduser()
    if path.is_absolute() or path.is_file() or ws is None:
        return path
    parts = path.parts
    if parts and ".." not in parts:
        for base in (ws.root, ws.top.root):
            try:
                candidate = (base / path).resolve()
                candidate.relative_to(base.resolve())
            except (OSError, ValueError):
                continue
            if candidate.is_file():
                return candidate
    return path


def _picture(given: str, field: str, ws: Workspace | None = None) -> tuple[bytes, str]:
    """The bytes of a file that a person gave, and the kind of picture they are."""
    path = _resolve_input_path(given, ws=ws)
    try:
        blob = path.read_bytes()
    except OSError:
        raise Refused(fault("file", field, "a reference is a file that exists and can be read", given,
                            "Give the full or workspace-relative path of a picture file on this machine.")) from None
    kind = media.picture(blob[:16])
    if kind is None:
        allowed = list(media.PICTURES)
        raise Refused(fault("file", field, f"a reference is a picture by its bytes: {', '.join(allowed)}", given,
                            f"Save the picture as one of {', '.join(allowed)} and add that file. "
                            "The name of a file does not make it a picture.", allowed=allowed))
    if media.whole(blob) is None:   # it only starts like a picture: it is cut off, or something else is inside
        raise Refused(fault("file", field, f"a reference is a whole picture: its parts run to the end that a {kind} file marks",
                            given, f"Save the picture again from where it came from, as a whole {kind} file, and add that "
                            "file. This one is cut off, or holds something else after its first bytes."))
    return _opened(blob, kind, field, given)


def _opened(blob: bytes, kind: str, field: str, given: str) -> tuple[bytes, str]:
    """A photo as it is kept: a HEIC, which nothing after this opens, becomes a JPEG."""
    if kind != "HEIC":
        return blob, kind
    try:
        return personal.from_heic(blob), "JPEG"
    except personal.Unreadable as err:
        raise Refused(fault("file", field, "a photo is a JPEG, PNG, WebP or HEIC that can be opened", given,
                            f"{err}. Save it as a JPEG and give that file.")) from None


def _exact(given: str, ws: Workspace | None = None, *, letters: bool = False) -> tuple[bytes, str]:
    """The bytes of an exact file that a person gave, and the ending it is kept under: a picture
    by its bytes, or a drawing in SVG. Accepts a local/workspace file path OR a safe public HTTPS URL.
    `letters` lets a drawing through whose letters are text, for a caller that shows the person how they came out."""
    raw = str(given or "").strip()
    if raw.lower().startswith(("http://", "https://")):
        try:
            blob = network.fetch(raw, resolve_dns=True)
        except network.UnsafeURL as exc:
            raise Refused(fault("network", "file", "a remote exact file must be a safe public https URL", given,
                                f"{exc}. Provide a public https:// URL or a local file path.")) from None
        except (network.Failed, network.HttpError) as exc:
            raise Refused(fault("network", "file", "a remote exact file could not be downloaded", given,
                                f"Download failed ({exc}). Provide a reachable public https:// URL or a local file path.")) from None
    else:
        path = _resolve_input_path(given, ws=ws)
        try:
            blob = path.read_bytes()
        except OSError:
            raise Refused(fault("file", "file", "an exact file is a file that exists and can be read", given,
                                "Give the full or workspace-relative path of the file on this machine, or a public https:// URL.")) from None
    kind = media.picture(blob[:16])
    if kind:
        blob, kind = _opened(blob, kind, "file", given)
        return blob, media.PICTURES[kind]
    if media.svg(blob):
        if media.svg_text(blob) and not letters:
            raise Refused(fault("file", "file", "an exact file holds no live text: a drawing that is shown as a picture sets its "
                                "letters in a font of the machine, which differs from one machine to the next", given,
                                "Turn the text of the drawing into outlines in the program that made it (Inkscape: Path > Object "
                                "to Path; Illustrator: Type > Create Outlines; Figma: Outline stroke or Flatten), and keep that "
                                "file. Or keep a PNG of the logo."))
        return blob, media.SVG
    allowed = [*media.PICTURES, media.SVG.upper()]
    raise Refused(fault("file", "file", f"an exact file is a picture by its bytes: {', '.join(allowed)}", given,
                        "Give the file in one of those kinds. The name of a file does not make it a picture.", allowed=allowed))
