"""Where the work of a workspace stands, and the one step that comes next. Every answer takes
its `next` from here or from the board's own status, so a new process that knows only the
workspace continues where another one stopped.
"""
from __future__ import annotations

import math

from core import data, files, jobs, keep, page, plans, runs
from core import status as boards   # the tool of this file has the name `status`
from core.answer import Refused, agent, answer, nobody, person
from core.workspace import Workspace


def run_next(ws: Workspace, shown: dict) -> dict:
    """The one step that a run waits for, from its files alone."""
    run_id = shown["run"]["id"]
    for job in shown["jobs"]:
        if job["state"] == "uncertain":
            return person(jobs.unsure(ws, job["id"]), tool="job_settle", args={"job": job["id"]}, fill=["accepted", "said"])
    for job in shown["jobs"]:
        return agent("job_wait", f"The {job['kind']} of {job['item']} is being made.", args={"job": job["id"]})
    if shown["errors"]:
        first = shown["errors"][0]
        if "step" in first:   # no edit of the plan repairs it: the board does
            return agent(first["step"]["tool"], first["fix"], args=first["step"]["args"])
        return agent("plan_check", f"The plan of the run {run_id} does not pass its check as the board and the platform are "
                     f"now: {first['rule']} ({first['field']}). {first['fix']} Send the whole repaired plan.",
                     args={"run": run_id}, fill=["plan"])
    if shown["unrecorded"]:
        return agent("generate_start", f"{', '.join(shown['unrecorded'])} is made and has no row in the manifest yet. This call "
                     "writes the row and spends nothing.", args={"run": run_id})
    if shown.get("tests") and (step := _test_first(ws, run_id, shown)):
        return step   # what nobody has tried on the model is tried on a short clip before the long one is priced for a yes
    if shown.get("pending"):
        return _both(ws, run_id, shown)
    if shown["ready"] and (redone := _redone(ws, run_id, shown)):
        return redone
    if shown["ready"]:
        return _yes(ws, run_id, shown)
    by_id = {item["id"]: item for item in shown["items"]}
    for item in shown["items"]:
        waits = item["waits"]
        if waits and waits["for"] == "pick" and by_id[waits["item"]]["state"] == "made":
            takes = by_id[waits["item"]]["current"]
            shown_files = ", ".join(f"{row['id']} ({runs.scope(run_id)}/{row['file']})" for row in shown["rows"] if row["id"] in takes)
            return person(f"`{item['id']}` starts on one picture of `{waits['item']}`. Show the person the takes and let them pick "
                          f"one: {shown_files}. The pick spends nothing; the clip then has an estimate of its own.",
                          tool="generate_start", args={"run": run_id, "pick": {"item": waits["item"]}}, fill=["pick.row", "pick.said"])
    if shown["sends"] or shown["no"]:
        why = "; ".join(f"`{row['item']}` waits: {row['waits']}" for row in shown["estimate"]["rows"] if row.get("waits"))
        return person(f"{_refused(shown)}Nothing of the run {run_id} can start now. {why or ''}".strip(),
                      tool="plan_check", args={"run": run_id}, fill=["plan"])
    if (film := files.run(ws, run_id).get("film")) and "run" not in film:
        return _the_film(ws, run_id, film)
    if (heard := _made_voices(ws, run_id, shown)):
        return heard
    if shown["outputs"]:
        return _finish(ws, run_id, shown)
    current = {row for item in shown["items"] for row in ([item["row"]] if item["row"] else item["current"])}
    if shown["run"]["kind"] == "video":
        judged = {verdict["seen"] for verdict in files.verdicts(ws, run_id)["verdicts"]}
        for row in shown["rows"]:
            if row["id"] in current and row["job"] == "video" and row["sha256"] not in judged:
                return person(f"{_trial_said(run_id, shown)}Open {runs.scope(run_id)}/{row['file']} ({row.get('seconds')} s) beside what it was made from: "
                              f"{_beside(ws, run_id, shown, row)}. Say whether the figures and the places are held, and "
                              "what is good or bad about the clip, in your own words.", tool="verdict_record",
                              args={"run": run_id, "output": row["id"], "seen": row["sha256"]}, fill=["status", "said", "ratings"])
    made = [f"{runs.scope(run_id)}/{row['file']}" for row in shown["rows"] if row["id"] in current]
    return nobody(f"{_trial_said(run_id, shown)}The run {run_id} is made: {', '.join(made) if made else 'no model makes a part of it'}. "
                  "Nothing of it waits.")


def _made_voices(ws: Workspace, run_id: str, shown: dict) -> dict | None:
    """The step of a run that made a voice up from words: the person listens and says which one is kept. None for any other run."""
    plan = files.plan(ws, run_id)
    made = [item for item in plan["items"] if item.get("describe") and (item.get("speaker") or item.get("speakers"))]
    if not made or len(made) < len(plan["items"]):
        return None   # a film in which such a line is one item among others goes on as a film
    who = made[0].get("speaker") or made[0]["speakers"][0]
    member = (files.asset(ws, plan["board"], who) or {"name": who})["name"]
    sample = files.voice(ws, plan["board"], who) or {}
    if str(sample.get("source") or "").startswith(f"run: {run_id}/"):
        return nobody(f"The run {run_id} made a voice for {member}, and it is kept: name `{who}` in `speakers` of a clip.")
    takes = {item["id"]: item["current"] for item in shown["items"]}
    rows = [row for item in made for row in shown["rows"] if row["id"] in takes.get(item["id"], ())]
    if not rows:
        return None
    voice = {"run": run_id, **({"item": made[0]["id"]} if len(made) == 1 else {})}
    fill = ["payload.voice.item"] if len(made) > 1 else ["payload.voice.take"] if len(rows) > 1 else []
    heard = ", ".join(f"{row['id']} ({runs.scope(run_id)}/{row['file']})" for row in rows)
    return person(f"Let the person listen to the voice{'s' if len(rows) > 1 else ''} that {'were' if len(rows) > 1 else 'was'} made for {member}: {heard}. "
                  + ("Which one is it? Only that one is kept." if len(rows) > 1 else "Is it the one? With a yes this call keeps it.")
                  + " When none fits, change `describe` and check the plan again: another voice has a price of its own.",
                  tool="cast", args={"action": "keep", "board": plan["board"], "asset": who, "payload": {"voice": voice}}, fill=fill)


def _the_film(ws: Workspace, run_id: str, film: dict) -> dict:
    """The step of a Starter Film that was brought in: it is finished, and waits to become the person's own film."""
    made = [other for other in files.run_ids(ws) if other != run_id and (files.run(ws, other).get("film") or {}).get("run") == run_id]
    if made:
        return nobody(f"The run {run_id} is our film `{film['slug']}`. {', '.join(made)} {'was' if len(made) == 1 else 'were'} made from it.")
    return agent("plan", f"The run {run_id} is our film `{film['slug']}`, finished. Its swap list says what the person can change (`style` `action: fork` "
                 "with the same `pack` lists it again). This call is a free preview of their own film.",
                 args={"action": "variants", "run": run_id, "plan": {"dry_run": True, "variants": [{"label": "mine", "swap": {}}]}},
                 fill=["plan.variants[0].swap"])


def _test_first(ws: Workspace, run_id: str, shown: dict) -> dict | None:
    """The step of a run whose clip needs what nobody has tried on its model (the record says
    `untested`): the short test first, as a run of its own, with its own estimate. No yes is asked
    for the long clip until the test's result is in the model's record. When the test's run
    exists, its own step stands here. None when no clip of the run still waits for such a test."""
    by_id = {item["id"]: item for item in shown["items"]}
    test = next((t for t in shown["tests"] if by_id[t["item"]]["state"] in ("to pay", "waits", "stale")), None)
    if test is None:
        return None
    record = data.model(test["model"])
    least, plan = plans.shortest(record), plans.short(files.plan(ws, run_id), test["item"], record)
    what = " and ".join(jobs.UNTRIED[field] for field in test["untried"])
    said = (f"Nobody has tried {what} on {test['model']}: its record says `{jobs.UNTESTED}`, and `{test['item']}` needs it. The "
            f"short test comes first, as a run of its own: the shortest clip that {test['model']} makes ({least['seconds']} s) at "
            f"its lowest quality ({least['resolution']}), with what `{test['item']}` binds")
    after = f"The yes to `{test['item']}` is asked once the test's result is in the model's record."
    digest = files.digest(plan)
    twin = next((other for other in files.run_ids(ws) if other != run_id and _holds(ws, other, digest)), None)
    if twin:   # the test's run is there: its step is this run's step
        step = next_for(ws, run_id=twin)
        key = "ask" if step["who"] == "person" else "why"
        return {**step, key: f"{said}. It is the run {twin}. {after} {step[key]}"}
    checked = plans.check(ws, plan)
    row = next(row for row in shown["estimate"]["rows"] if row["item"] == test["item"])
    cost = "" if checked["errors"] else " Its estimate is about " + jobs.dollars(
        runs.stand(ws, {"id": run_id, "takes": [], "picks": {}}, plan, checked)["estimate"]["total_usd"]) \
        + f", against {jobs.dollars(row['usd'])} for `{test['item']}`."
    return agent("plan_check", f"{said}.{cost} This call checks the test's plan as a new run and spends nothing. {after}",
                 args={"plan": plan})


def _holds(ws: Workspace, run_id: str, digest: str) -> bool:
    """Whether a run holds the plan with this digest."""
    try:
        return files.digest(files.plan(ws, run_id)) == digest
    except Exception:   # a run that cannot be read holds no plan to compare
        return False


def _record_command(run_id: str, more: str = "") -> str:
    return f".venv/bin/python {plans.TEST_COMMAND} --workspace <this workspace's folder> --run {run_id}{more}"


def _trial_said(run_id: str, shown: dict) -> str:
    """What every step of a run that is a short test says first: that it is one, and how its
    result gets into the model's record. Once its clip is made, the provider took what was
    tried; after a no of the provider, the no is the result only when its words refuse that very
    thing. The operator's one command writes either, and no yes is asked for a longer clip
    before it. Empty for a run that is no such test."""
    if not shown.get("trial"):
        return ""
    trial = shown["trial"][0]
    what = " and ".join(jobs.UNTRIED[field] for field in trial["untried"])
    said = f"This run is the short test of whether {trial['model']} takes {what}. "
    item = next(item for item in shown["items"] if item["id"] == trial["item"])
    if item["state"] == "made":
        said += (f"Its clip is made, so {trial['model']} took it. That goes into the model's record, as a measured fact with its "
                 f"date, by the operator's one command, from the platform's checkout: `{_record_command(run_id)}`. Until the "
                 "record has it, no yes is asked for a longer clip that needs it. ")
    elif any(no["item"] == trial["item"] for no in shown["no"]):
        said += (f"When the provider's words above refuse {what}, that is the test's result: the operator writes it into the "
                 f"model's record with `{_record_command(run_id, ' --result refused')}`, and nothing is asked again. When they "
                 "name another fault (a key, an id, a limit), repair that and ask again. ")
    return said


def _beside(ws: Workspace, run_id: str, shown: dict, row: dict) -> str:
    """Every file that a clip was made from, for the person who judges it: the still that it
    starts on, the approved sheet or plate of each asset in the clip and in that still, and any
    other file that went with its request. A sheet is named also when the model took no
    picture beside the still: the person compares the clip with it all the same."""
    rows = {made["id"]: made for made in shown["rows"]}
    stills = [rows[name] for name in row["from"]["rows"] if name in rows]
    parts = [f"the still {runs.scope(run_id)}/{still['file']}" for still in stills]
    named = [f"{runs.scope(run_id)}/{still['file']}" for still in stills]
    items = {item["id"]: item for item in boards.view(ws, shown["run"]["board"])["items"]}
    assets = {name: seen for made in (row, *stills) for name, seen in made["from"]["assets"].items()}
    for name, seen in assets.items():
        item = items.get(name) or {"candidates": [], "kind": "asset"}
        sheet = next((c["file"] for c in item["candidates"] if c["seen"] == seen), None)
        if sheet is None and item.get("kind") == files.EXACT and item.get("seen") == seen and item.get("file"):
            sheet = item["file"]
        parts.append(f"`{name}` ({item['kind']}): {sheet}" if sheet else
                     f"`{name}` ({item['kind']}): its picture on the board is no longer the one that the clip was made from")
        named += [sheet] if sheet else []
    rec = str(row.get("record") or "")
    sent = [gone["file"] for gone in jobs.find(ws, rec.removeprefix("jobs/").removesuffix(".json"))["leaves"]] if rec.startswith("jobs/") else []
    if rec.startswith("reused:"):
        parts.append(f"reused from `{rec.removeprefix('reused:')}`")
    parts += [f"and, sent with it, {file}" for file in sent if file not in named]
    return "; ".join(parts) or "its words alone"


def _refused(shown: dict) -> str:
    """A no of the provider, in its own words, and the choices that the person has. The platform
    changes no model, no words and no input by itself."""
    said = ""
    for no in shown["no"]:
        if no.get("price_now"):
            said += (f"The {no['kind']} of {no['item']} was not made. {no['error']} The price below is the new one, and only a "
                     "new yes pays it. ")
            continue
        others = [name for name in data.models(no["kind"]) if name != no["model"]]
        still = " For a clip, it can start on a still instead: an `image` item that names its assets, with `takes` and " \
                "`pick: true`, and the clip's `frame` set to that item." if no["kind"] == "video" else ""
        why = f"{no['provider']} said: {no['error']}" if "sent" in no["at"] else f"It was never sent: {no['error']}"
        said += (f"The {no['kind']} of {no['item']} was not made ({no['state']}). {why} "
                 "Nothing is asked again by itself, and nothing was changed. The choices: ask for the same again with a new yes, "
                 "and it may be refused again; change the words of the item with `plan_check`; or set another model in the plan, "
                 f"{'one of: ' + ', '.join(others) if others else 'when the registry holds one that does it'}.{still} Or stop here. ")
    return said


def _finish(ws: Workspace, run_id: str, shown: dict) -> dict:
    """The step of a run whose pictures are made: its finished files are built, then measured,
    then a person looks at each and says what they think. A measured row that failed is shown
    with its fix, and nothing is repaired by itself."""
    left = [out for out in shown["outputs"] if out["state"] != "built"]
    if left:
        drawing = files.drawing(ws, run_id)
        plan_digest = shown["run"].get("plan")
        if (
            isinstance(drawing, dict)
            and drawing.get("state") == "failed"
            and drawing.get("errors")
            and (not drawing.get("plan_digest") or drawing.get("plan_digest") == plan_digest)
        ):
            first_err = drawing["errors"][0]
            got_txt = str(first_err.get("got") or first_err.get("rule") or "render error")
            fix_txt = str(first_err.get("fix") or "Fix the plan or composition before retrying render.")
            return nobody(
                f"The last `render` (`action: build`) failed deterministically on this unchanged plan ({got_txt}). "
                f"{fix_txt} Do not retry an identical build without fixing the underlying error."
            )
        names = ", ".join(out["id"] for out in left)
        does = "makes the film as it is now" if shown["run"]["kind"] == "video" else "lays each panel out at each size of the plan"
        return agent("edit_build", f"{names}: {left[0]['why']}. This call {does}. It is free and sends nothing out.", args={"run": run_id})
    report = shown["report"]
    if report is None or not report["holds"]:
        return agent("verify_run", "The finished files are built and not measured as they are now. This call measures each "
                     "file; it is free.", args={"run": run_id})
    if report["status"] == "fail":
        first = report["failed"][0]
        said = f"The row `{first['check']}` of {first['output']} failed: got {first['got']}, and the limit is {first['limit']}. {first['fix']}"
        if first["check"] in ("type", "safe"):   # the words do not fit: the plan is what a person or an agent can change
            return agent("plan_check", f"{said} Send the whole repaired plan.", args={"run": run_id}, fill=["plan"])
        return nobody(f"{said} No call repairs this by itself.")
    if shown["waits"]:
        out = next(o for o in shown["outputs"] if o["id"] == shown["waits"][0])
        return person(f"Open {out['file']} and look at it at its full size. Say whether you accept it, in your own words, and "
                      "what is good or bad about it.", tool="verdict_record",
                      args={"run": run_id, "output": out["id"], "seen": out["sha256"]}, fill=["status", "said", "ratings"])
    made = ", ".join(out["file"] for out in shown["outputs"])
    return nobody(f"The run {run_id} is at its end: {made}. Each file is measured and has a person's verdict.")


def _redone(ws: Workspace, run_id: str, shown: dict) -> dict | None:
    """The step of a run that was checked in a round of the style that the person then asked to
    redo: the board's next round, not a yes in the style that stays in use meanwhile. Checking
    the plan again makes it in the style in use. None for any other run."""
    board_id = shown["run"]["board"]
    was = ((files.run(ws, run_id).get("estimate") or {}).get("board") or {}).get(files.STYLE)
    if not board_id or not was:
        return None
    style = boards.view(ws, board_id)["items"][0]
    redo = files.last_decision(files.board(ws, board_id)["decisions"], files.STYLE)
    if style["waits"] != "redo" or redo["seen"] != was or style["seen"] == was:
        return None
    group = {"references": style["group"]} if style["group"] else {}
    return agent("board_learn", f"The plan of the run {run_id} was checked in a round of the style that the person asked to "
                 f"redo: {redo['said']} This call returns the estimate of the next round first and spends nothing. To make "
                 "the run in the style that stays in use meanwhile, send its plan to `plan_check` again instead.",
                 args={"board": board_id, **group})


def _yes(ws: Workspace, run_id: str, shown: dict) -> dict:
    """The stop before money: what the person is asked, and the call that carries their yes. A
    no of the provider is shown first, in its own words, with the choices: nothing was asked
    again by itself. A request that waited for an earlier kind of job is started by the same yes
    that the person gave, when the estimate is still the one that it named or the saved run
    approval still covers it (`runs.standing_yes`)."""
    estimate = shown["estimate"]
    given = next((job["approval"] for job in jobs.records(ws, runs.scope(run_id)) if job["approval"]["estimate"] == estimate["digest"]), None)
    if given:
        again = {key: given[key] for key in ("estimate", "said", "ceiling_usd") if given.get(key) is not None}
        return agent("generate_start", "The earlier kinds of job are made. The person's yes to this estimate also covers what waited "
                     "for them: make the same call with that yes.", args={"run": run_id, "approve": again})
    asks_again = ""
    if not shown.get("no") and not shown.get("left"):
        standing, why = runs.standing_yes(ws, files.run(ws, run_id), estimate)
        if standing:
            saved, ceiling = standing["approval"], float(standing["approval"]["ceiling_usd"])
            again = {"estimate": estimate["digest"], "said": str(saved["said"])}
            if saved.get("explicit_ceiling"):
                again["ceiling_usd"] = ceiling
            covers = f"({jobs.dollars(ceiling)}) already covers this next wave ({jobs.dollars(standing['projected_usd'])} projected total)"
            if standing["edited"]:
                return agent("generate_start", f"The plan changed, and the person's prior approval {covers}: it pays the same providers "
                             "and sends no file that they were not told about. Tell them what changed and what starts now, and start it "
                             "without asking again.", args={"run": run_id, "approve": again})
            return agent("generate_start", f"The earlier kinds of job are made. The person's prior approval {covers} for the unchanged "
                         "plan: start it without asking again.", args={"run": run_id, "approve": again})
        asks_again = f"{why} " if why else ""
    told = next((d for d in reversed(files.board(ws, shown["run"]["board"])["decisions"])
                 if d.get("estimate") == estimate["digest"] and d.get("run") == run_id and d["item"] == files.STYLE
                 and d["decision"] == "approve"), None)
    if told:
        return agent("generate_start", "The person approved the style and said yes to this estimate in the same words. Make "
                     "this call with that yes: it starts the paid jobs.",
                     args={"run": run_id, "approve": {"estimate": estimate["digest"], "said": told["said"]}})
    left = f"{runs.left_over(shown['left'])} When you hold that yes, give it again; else ask the person. " if shown["left"] else ""
    return person(f"{_refused(shown)}{_trial_said(run_id, shown)}{left}{asks_again}{_price(ws, run_id, estimate)}",
                  tool="generate_start", args={"run": run_id, "approve": {"estimate": estimate["digest"]}}, fill=["approve.said"])


def _price(ws: Workspace, run_id: str, estimate: dict) -> str:
    """The question before money: what each paid job costs, where its words go and which files go with them."""
    pays = [row for row in estimate["rows"] if row["pays"]]
    what = "; ".join(f"one {row['kind']} for `{row['item']}` by {row['model']} at {row['provider']}, {jobs.dollars(row['usd'])} "
                     f"({jobs.price_said(row)})"
                     f"{', in a request of ' + jobs.size(row['request_bytes']) if row.get('request_bytes') else ''}"
                     f"{' (it starts once the earlier kinds are made)' if row.get('waits') else ''}" for row in pays)
    to = ", ".join(dict.fromkeys(row["provider"] for row in pays))
    files_ = list(dict.fromkeys(file for row in pays for file in row["leaves"]))
    small = [gone["file"] for gone in estimate["leaves"] if gone["file"] in files_ and (gone.get("sent") or {}).get("px")
             and gone["sent"]["as"] == jobs.COPY]
    copies = f" ({len(small)} of them as a smaller copy, because the model's record says how large a picture may be sent: " \
             f"{', '.join(small)})" if small else ""
    leaves = f"these files of the workspace go with them: {', '.join(files_)}{copies}" if files_ else "no file leaves the workspace"
    note = f"{estimate['note']} " if estimate.get("note") else ""
    to_pay = float(estimate.get("to_pay_usd") or 0.0)
    total_all = float(estimate.get("total_usd") or to_pay)
    plan_scope = later = ""
    if total_all > to_pay + 1e-4:
        waits = [row for row in estimate["rows"] if row.get("waits")]
        # What the whole Run comes to, with the takes that were replaced: a lower ceiling would ask again at once.
        to_come = sum(float(row["usd"]) for row in estimate["rows"] if row["pays"] or row.get("waits"))
        whole = max(total_all, runs.spent(jobs.records(ws, runs.scope(run_id))) + to_come)
        ceiling = math.ceil(round(whole * 100, 4)) / 100
        plan_scope = (
            f" (full plan total across all waves: {jobs.dollars(math.ceil(round(total_all * 100, 4)) / 100)}; "
            f"pass `approve.ceiling_usd: {ceiling:.2f}` to approve all waves once — creative picks still pause for your visual choice, "
            "and a later change of the plan is covered too while it stays under that ceiling, pays the same providers and sends no new file)"
        )
        if waits:
            more = [file for file in dict.fromkeys(file for row in waits for file in row["leaves"]) if file not in files_]
            later = (f" Under that ceiling, what waits goes out later: the words of {', '.join(dict.fromkeys(row['item'] for row in waits))} "
                     f"to {', '.join(dict.fromkeys(row['provider'] for row in waits if row.get('provider')))}"
                     f"{', with ' + ', '.join(more) if more else ''}, and the pictures and sounds that this run makes for them.")
    return (f"Spend {jobs.dollars(to_pay)} on the run {run_id}{plan_scope}: {what}? {note}{jobs.told_already(pays)}"
            f"With a yes, the words of each prompt go to {to}, and {leaves}.{later}{keep.told(ws, files.plan(ws, run_id), pays)}")


def _both(ws: Workspace, run_id: str, shown: dict) -> dict:
    """One stop that asks the person two things at once: the round of the style that waits for
    their decision, and the price of this run, whose plan was checked in that round. The first-run
    budget allows two stops before a first post, and these are the second. The person's one answer
    goes to `board_decide`: an approval carries the yes to the estimate, and the run then starts
    under the same words; a redo asks for another round and pays nothing."""
    pending, estimate = shown["pending"], shown["estimate"]
    if not page.current(ws, boards.view(ws, pending["board"])):   # the person decides on the page as the board is now
        return agent("board_show", "The board changed after its page was written.", args={"board": pending["board"]})
    shown_at = ws.rel(page.file(ws, pending["board"]))
    price = f" {_price(ws, run_id, estimate)}" if shown["ready"] else " Nothing of the run is paid."
    return person(f"Ask the person two things in one question. Open {shown_at} and look at round {pending['round']} of the style: "
                  f"its words and its three test pictures. The plan of the run {run_id} is checked in that look.{price} "
                  "When they approve the style and say yes, make this call with their words in `said`: the run then starts "
                  "under the same words. When they want the style changed, make it with `decision` set to `redo`, their words "
                  "in `said`, and no `estimate`: nothing is paid.",
                  tool="board_decide", args={"board": pending["board"], "item": files.STYLE, "decision": "approve",
                                             "seen": pending["seen"], **({"estimate": estimate["digest"]} if shown["ready"] else {})},
                  fill=["said"])


def workspace_next(ws: Workspace) -> dict:
    """The one step for the workspace as a whole: the first step that a board waits for, then
    the first that a run waits for, because a run stands on its board."""
    ids, made = files.board_ids(ws), files.run_ids(ws)
    if not ids:
        return agent("board_new", "The workspace holds no board yet.", fill=["name"])
    if not made:
        return next_for(ws, ids[0]) if len(ids) == 1 else \
            agent("status", "The workspace holds several boards: name one to get its next step.", fill=["board"])
    steps = [next_for(ws, board_id) for board_id in ids] + [next_for(ws, run_id=run_id) for run_id in made]
    # A run whose plan waits for the board's style asks both things at once: its step stands for the board's.
    steps = [next((later for later in steps[len(ids):] if _asks_style(later, step)), step) for step in steps]
    # Starting another output from a measured Board is optional. Never let
    # a Format suggestion hide work or a decision on an existing Run.
    waits = [step for step in steps if step["who"] != "none" and step.get("tool") != "guide"]
    if waits:
        return waits[0]
    return steps[-1] if len(made) == 1 else nobody("Nothing in the workspace waits: every board and every run is at its end.")


def next_for(ws: Workspace, board_id: str | None = None, run_id: str | None = None) -> dict:
    """The right `next` after any call, also one that was refused: the run's when the call named
    a run that can be read, else the board's, else the workspace's."""
    if run_id is not None and run_id in files.run_ids(ws):
        try:
            return run_next(ws, runs.view(ws, run_id))
        except Refused:
            return nobody(f"The run {run_id} cannot be read: repair its files first.")
    if board_id is not None:
        try:
            return board_step(ws, boards.view(ws, board_id))
        except Refused:
            pass
        if board_id in files.board_ids(ws):
            return nobody(f"The board {board_id} cannot be read: repair its file first.")
        return agent("status", "Look at the boards of the workspace.") if files.board_ids(ws) else workspace_next(ws)
    return workspace_next(ws)


def board_step(ws: Workspace, shown: dict) -> dict:
    """The one step of a board, as every answer about a board gives it. When the board asks the
    person about a round of its style and a run of the board was checked in that round, the run's
    step stands for it: it asks the style and the run's price at once, so the person stops once."""
    step = boards.board_next(ws, shown)
    if step.get("tool") == "board_decide" and step["args"].get("item") == files.STYLE:
        for other in files.run_ids(ws):
            later = next_for(ws, run_id=other)
            if _asks_style(later, step):
                return later
    return step


def _asks_style(later: dict, step: dict) -> bool:
    """Whether a run's step asks the person about the same round of the style as a board's step."""
    return later.get("tool") == "board_decide" and step.get("tool") == "board_decide" and \
        later["args"].get("board") == step["args"].get("board") and later["args"].get("item") == step["args"].get("item") == files.STYLE


def shown_run(shown: dict) -> dict:
    """The keys of a run's view that an answer shows. What a yes would send stays inside."""
    return {"run": shown["run"], "steps": runs.steps(shown), "items": shown["items"], "outputs": shown["outputs"],
            **({"post_bundle": shown["post_bundle"]} if shown.get("post_bundle") else {}),
            "report": shown["report"], "verdicts": shown["verdicts"], "stale": shown["stale"],
            "estimate": shown["estimate"], "problems": shown["errors"], "pending": shown.get("pending"), "jobs": shown["jobs"],
            "money": shown["money"]}


def status(ws: Workspace, args: dict) -> dict:
    """With a run: its steps, its items, what is stale and what comes next. With a board: its
    items, what is stale and what comes next. With nothing: every board and every run."""
    if "run" in args:
        shown = runs.view(ws, args["run"])
        steps = runs.steps(shown)
        return answer(f"status: the run {args['run']} has its plan {steps['plan']['state']} and its generation "
                      f"{steps['generate']['state']}", run_next(ws, shown), warnings=shown["warnings"], **shown_run(shown))
    if "board" in args:
        shown = boards.view(ws, args["board"])
        return answer(f"status: board {args['board']} is {shown['board']['state']}", board_step(ws, shown),
                      board=shown["board"], items=shown["items"], stale=shown["stale"], jobs=shown["jobs"],
                      money=shown["money"])
    rows, made, errors = [], [], []
    for board_id in files.board_ids(ws):
        try:
            shown = boards.view(ws, board_id)
        except Refused as no:
            errors += no.errors
            continue
        rows.append({**shown["board"], "stale": shown["stale"], "jobs": shown["jobs"], "money": shown["money"],
                     "next": board_step(ws, shown)})
    for run_id in files.run_ids(ws):
        try:
            shown = runs.view(ws, run_id)
        except Refused as no:
            errors += no.errors
            continue
        made.append({**shown["run"], "steps": runs.steps(shown), "stale": shown["stale"], "jobs": shown["jobs"],
                     "money": shown["money"], "next": run_next(ws, shown)})
    count = f"{len(rows)} board" + ("" if len(rows) == 1 else "s") + (f" and {len(made)} run" + ("" if len(made) == 1 else "s") if made else "")
    total = {key: round(sum(row["money"][key] for row in rows + made), 4) for key in ("spent_usd", "held_usd", "uncertain_usd")}
    return answer(f"status: {count}", workspace_next(ws), errors=errors, boards=rows, runs=made, money=total)
