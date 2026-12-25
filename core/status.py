"""What the files of a board say, and what the board waits for next. `where.py` stands on this
for the workspace as a whole, and so does everything that is made from a board.
"""
from __future__ import annotations

from pathlib import Path

from adapters import pictures
from core import cast, catalog, data, files, jobs, page, prompt, style as looks
from core.answer import agent, nobody, person
from core.workspace import Workspace

_WHY = {"draft": "no person has approved it", "approved": "approved, and unchanged since",
        "stale": "it changed after it was approved"}


def scope(board_id: str) -> str:
    """A board as the scope of its paid jobs: its folder, from the workspace's root."""
    return f"boards/{board_id}"


def items(ws: Workspace, board: dict, found: list[dict]) -> list[dict]:
    """Each thing of the board that a person judges alone, with its state as it is now: the
    style, then each asset. `found` is the board's jobs."""
    by_id = {job["id"]: job for job in found}
    style = _style(ws, board, by_id)
    assets = [files.asset(ws, board["id"], name) for name in files.asset_ids(ws, board["id"])]
    return [style] + [_exact(ws, board, asset) if files.exact(asset) else _asset(ws, board, asset, style["seen"], by_id)
                      for asset in assets]


def _style(ws: Workspace, board: dict, by_id: dict) -> dict:
    """The style as an item: the style that the board takes now, and its rounds. A round whose
    three test pictures are made is a candidate. `waits` says what the newest round waits for
    when it came after the person's last word on the style: `decision`, `ready` (the same yes
    draws its pictures), `stopped` (it stopped before any picture) or `no` (it ended with nothing);
    or `redo` when the person's last word asks for another round and none has started since.

    A redo is a word on a round, never on the style in use: the style that the person approved
    last stays approved, and draws and plans go on in it, until another round is approved.
    `group` is the group of references that the person chose last, which every later round reads."""
    current = looks.of(ws, board)
    decisions = board["decisions"]
    approvals = [d for d in decisions if not (d["item"] == files.STYLE and d["decision"] == "redo" and "file" in d)]
    state = files.state(approvals, files.STYLE, current["seen"])
    last, approved = files.last_decision(decisions, files.STYLE), files.last_decision(approvals, files.STYLE)
    stored = files.rounds(ws, board["id"])
    rounds = [looks.view(ws, board, rnd, by_id) for rnd in stored]
    judged = {d["file"]: d["decision"] for d in decisions if d["item"] == files.STYLE and "file" in d}
    candidates = [{**r, "decision": judged.get(r["file"])} for r in rounds if r["state"] == "done"]
    why = _WHY[state]
    if state == "approved" and approved["how"] == "default":
        why = "the style that a new board starts in"
    elif state == "approved" and current["round"]:
        why = f"approved: the style that round {current['round']} wrote, unchanged since"
    newest = rounds[-1] if rounds else None
    waits = None
    # The person's last word asks for another round, and no round came after the one it names.
    redo = last if last and last["decision"] == "redo" and "file" in last else None
    if redo and newest and newest["round"] <= int(Path(redo["file"]).stem[1:]):
        waits = "redo"
        why += "; the person asked for another round, and this style stays in use until one is approved"
    elif newest and newest["at"] >= (last["at"] if last else ""):
        if newest["state"] in ("no", "stopped", "ready"):
            waits = newest["state"]
        elif newest["state"] == "done" and judged.get(newest["file"]) is None:
            waits = "decision"
    return {"id": files.STYLE, "state": state, "seen": current["seen"], "why": why, "title": current["title"],
            "learned": current["learned"], "words": current["words"], "pictures": current["pictures"],
            "meta": current.get("meta") or {},
            "candidates": candidates, "rounds": rounds, "job": newest["job"] if newest else None, "waits": waits,
            "group": looks.chosen(stored)}


def _asset(ws: Workspace, board: dict, asset: dict, style: str, by_id: dict) -> dict:
    """One asset as an item. A candidate is a take whose job is done; its fingerprint covers
    the file's bytes as they are now, the asset's words and the style, so a change to one of
    them after an approval shows as stale. `job` is the newest take's job while it is not done.

    `waits` says what the item waits for from a person: `decision` when its newest picture came
    after the person's last word on the item, `no` when its newest take ended with no picture
    after that word. A later decision on the item answers both, so neither stays for ever."""
    words = cast.judged(ws, asset)
    judged = {d["file"]: d["decision"] for d in board["decisions"] if d["item"] == asset["id"] and "file" in d}
    candidates, job = [], None
    for take in asset["takes"]:
        made = by_id.get(take["job"])
        job = None if made is None or made["state"] == "done" else jobs.brief(made)
        if made is None or made["state"] != "done":
            continue
        file = made["files"][0]["file"]
        file_path = ws.path(file)
        seen = files.fingerprint({"file": files.sha256(file_path), "words": words, "style": style})
        # The style that the take was drawn in (older takes may not record it).
        drawn_in = take.get("style")
        lb = pictures.detect_letterbox_bands(file_path)
        candidates.append({"take": take["id"], "file": file, "seen": seen, "decision": judged.get(file), "job": made["id"],
                           "model": made["model"], "usd": made["usd"], "basis": made["basis"], "prompt": made["prompt"],
                           "sent": [gone["file"] for gone in made["leaves"]], "style": drawn_in,
                           "in_style_now": None if drawn_in is None else drawn_in == style,
                           **({"flagged": True, "letterbox": lb} if lb.get("flagged") else {}),
                           "at": made["at"]["done"]})
    last = files.last_decision(board["decisions"], asset["id"])
    approved = next((c for c in candidates if last and c["file"] == last.get("file")), None)
    newest = candidates[-1] if candidates else None
    state = files.state(board["decisions"], asset["id"], approved["seen"] if approved else "")
    spoke = last["at"] if last else ""
    waits = None
    if job and job["state"] not in jobs.HELD and job["at"][job["state"]] >= spoke:
        waits = "no"
    elif not job and newest and newest["decision"] is None and newest["at"] >= spoke:
        waits = "decision"
    why = _WHY[state]
    if state == "stale":
        why = _stale(ws, board["decisions"], last, approved, words)
        if (no := cast.consent(ws, asset)):
            why = f"nothing more of this real person is sent: {no[0]['rule']}"
        elif asset.get("real") and why.startswith("its picture"):
            why = "its picture, its words or the record of consent changed after it was approved"
    if state == "draft":
        why = "nothing is drawn yet" if not candidates else \
            "the last decision asks for another round" if last and last["decision"] == "redo" else "it waits for a person's decision"
    if state == "draft" and (no := cast.consent(ws, asset)):
        why = f"nothing of this real person is sent: {no[0]['rule']}"
    return {"id": asset["id"], "state": state, "seen": approved["seen"] if approved and state != "draft" else (newest or {}).get("seen", ""),
            "why": why, "title": asset["name"], "kind": asset["kind"], "line": prompt.line(asset),
            "real": asset.get("real"), "person": asset.get("person"),
            "identity": [r["id"] for r in cast.identity(board, asset["id"])],
            "candidates": candidates, "job": job, "waits": waits}


def exact_seen(ws: Workspace, board_id: str, asset: dict) -> str:
    """The fingerprint of an exact file as it is now: its bytes, its name and what it is."""
    path = files.exact_file(ws, board_id, asset)
    return files.fingerprint({"file": files.sha256(path), "name": asset["name"], "what": asset["what"]})


def _exact(ws: Workspace, board: dict, asset: dict) -> dict:
    """An exact file as an item: kept as the person gave it, which is its approval, and stale
    when its bytes or its words changed since. No model draws it, so it has no take and no job."""
    seen = exact_seen(ws, board["id"], asset)
    state = files.state(board["decisions"], asset["id"], seen)
    file = ws.rel(files.exact_file(ws, board["id"], asset))
    why = "kept as the person gave it: no model draws it" if state == "approved" else \
        "its file or its words changed after it was kept" if state == "stale" else _WHY[state]
    return {"id": asset["id"], "state": state, "seen": seen, "why": why, "title": asset["name"], "kind": asset["kind"],
            "what": asset["what"], "file": file, "sha256": asset["sha256"], "rights": asset["rights"],
            **({"visual_meta": asset["visual_meta"]} if asset.get("visual_meta") else {}),
            "candidates": [], "job": None, "waits": None}


def _stale(ws: Workspace, decisions: list[dict], last: dict, approved: dict | None, words: dict) -> str:
    """Why an approved asset is stale: the style changed after it was approved, or its own
    picture or words did. The style that it was approved in is the style that the board had
    approved before that decision."""
    before = decisions[:next(i for i, d in enumerate(decisions) if d is last)]
    then = next((d["seen"] for d in reversed(before) if d["item"] == files.STYLE and d["decision"] == "approve"), None)
    if approved and then and files.fingerprint({"file": files.sha256(ws.path(approved["file"])), "words": words,
                                                "style": then}) == last["seen"]:
        return "the board's style changed after it was approved: it is not drawn again by itself"
    return "its picture or its words changed after it was approved"


def view(ws: Workspace, board_id: str) -> dict:
    """One board as every answer shows it: who it is, its references, its items, what is stale,
    the jobs that are not at their end, and its money."""
    board = files.board(ws, board_id)
    found = jobs.records(ws, scope(board_id))
    listed = items(ws, board, found)
    states = {i["id"]: i["state"] for i in listed}
    stale = [i for i, s in states.items() if s == "stale"]
    state = "stale" if stale else "approved" if states[files.STYLE] == "approved" else "draft"
    return {"board": {"id": board["id"], "name": board["name"], "state": state, "references": len(board["references"])},
            "references": board["references"], "items": listed, "stale": stale,
            "jobs": [jobs.brief(job) for job in found if job["state"] in jobs.HELD], "money": jobs.money(found)}


def board_next(ws: Workspace, shown: dict) -> dict:
    """The one step that a board waits for, from its files alone."""
    board_id = shown["board"]["id"]
    assets = [item for item in shown["items"] if item["id"] != files.STYLE]
    for job in shown["jobs"]:
        if job["state"] == "uncertain":
            return person(jobs.unsure(ws, job["id"]), tool="job_settle", args={"job": job["id"]}, fill=["accepted", "said"])
    for job in shown["jobs"]:
        return agent("job_wait", f"The {job['kind']} of {job['item']} is being made.", args={"job": job["id"]})
    style = shown["items"][0]
    newest = style["rounds"][-1] if style["rounds"] else None
    if style["waits"] == "ready":   # the person's yes covered the pictures too: the same yes draws them
        return agent("board_learn", f"The words of round {newest['round']} of the style pass the check. This call draws "
                     "its three test pictures under the yes that the person gave, and asks for no new one.",
                     args={"board": board_id, "approve": {"estimate": newest["estimate"], "said": newest["yes"]["said"]}})
    if (not shown["references"] and not assets and not newest and not shown["stale"]
            and ws.account_id and catalog.measured_reference(ws, board_id)):
        # A video study intentionally stores no reference pictures. The saved
        # measurements and Playbook must survive without asking for an upload.
        fmt = (data.registry().get("short_video_routes") or {}).get("format")
        return agent("guide", "Use the measured video Board with original material. Read the Format guide, "
                     "then check a new plan. No picture reference or repeat upload is needed.",
                     args={"board": board_id, "topic": "format", **({"format": fmt} if fmt else {})},
                     fill=[] if fmt else ["format"])
    if not shown["references"] and not assets and not newest and not shown["stale"]:
        return agent("board_add", "The board holds no reference yet. Add the pictures that the person gave, to learn the "
                     "board's style from them. When they gave none, the board's shipped style is approved: read `guide` with "
                     "topic `format` and send the plan to `plan_check` instead.", args={"board": board_id}, fill=["files"])
    if not page.current(ws, shown):
        return agent("board_show", "The board changed after its page was written.", args={"board": board_id})
    where = ws.rel(page.file(ws, board_id))
    if style["waits"] == "stopped":
        missing = "references" if newest["errors"][0]["field"] == "references" else "words"
        return person(f"Round {newest['round']} of the style stopped before any picture was drawn: "
                      f"{newest['errors'][0]['rule']} ({newest['errors'][0]['got']}). Its reading is paid, and nothing more "
                      f"was spent. Ask the person {'which look the board takes' if missing == 'references' else 'how to say the look'}: "
                      "another round is a new estimate, and it needs a new yes.",
                      tool="board_learn", args={"board": board_id}, fill=[missing])
    if style["waits"] == "no" and newest["reading"] is None:   # left over by a call that was cut off: the same yes starts it
        return person(f"Round {newest['round']} of the style was left over: {newest['why']}. The yes that named its estimate "
                      "starts it once: when you hold that yes, give it again with the same call; else ask the person.",
                      tool="board_learn", args={"board": board_id, "approve": {"estimate": newest["estimate"]},
                                                **({"references": newest["references"]} if style["group"] else {}),
                                                **({"words": newest["words_given"]} if newest["words_given"] else {})},
                      fill=["approve.said"])
    if style["waits"] == "no":   # a no is shown, and the person chooses
        return person(f"Round {newest['round']} of the style was not made: {newest['why']}. Nothing is asked again by "
                      "itself. Say whether to learn the style again: that is a new estimate, and it needs a new yes.",
                      tool="board_learn", args={"board": board_id})
    if style["waits"] == "decision":
        return person(f"Open {where} and look at round {newest['round']} of the style: its words and its three test "
                      "pictures. Approve it, or say in your own words what should change. If the person asked for an "
                      "output of this board, first write its plan and send it to `plan_check` (`guide` with topic "
                      "`format`): the run's `next` then asks for the style and the output's price in one question.",
                      tool="board_decide", args={"board": board_id, "item": files.STYLE}, fill=["decision", "seen", "said"])
    if style["waits"] == "redo" and not style["job"]:
        said = files.last_decision(files.board(ws, board_id)["decisions"], files.STYLE)["said"]
        group = style["group"]
        read = f" It reads the {len(group)} reference(s) that the person chose." if group else ""
        return agent("board_learn", f"The person asked for another round of the style: {said} The call returns its "
                     f"estimate first and spends nothing.{read}",
                     args={"board": board_id, **({"references": group} if group else {})})
    for item in assets:
        if item["waits"] == "no":   # a no is shown, and the person chooses: no word and no model changes by itself
            return person(f"The {item['job']['kind']} of {item['id']} was not made ({item['job']['state']}): "
                          f"{item['job']['error']} Nothing is asked again by itself. Say whether to ask again, with the "
                          "same words or with other ones: that is a new estimate, and it needs a new yes.",
                          tool="board_draw", args={"board": board_id, "asset": item["id"]})
        if item["waits"] == "decision":
            return person(f"Open {where} and look at {item['id']}. Approve the picture, or say in your own words what "
                          "should change.", tool="board_decide", args={"board": board_id, "item": item["id"]},
                          fill=["decision", "seen", "said"])
        if item["state"] == "draft" and not item["job"]:
            said = (files.last_decision(files.board(ws, board_id)["decisions"], item["id"]) or {}).get("said")
            why = f"The person asked for another round of {item['id']}: {said}" if said else f"{item['id']} has no picture yet."
            return agent("board_draw", f"{why} The call returns its estimate first and spends nothing.",
                         args={"board": board_id, "asset": item["id"]})
    if shown["stale"]:
        return person(f"On this board, {', '.join(shown['stale'])} changed after it was approved. "
                      f"Open {where} and say whether the board keeps it.",
                      tool="board_decide", args={"board": board_id, "item": shown["stale"][0]}, fill=["decision", "seen", "said"])
    looks_ = [ref for ref in shown["references"] if ref.get("shows", files.LOOK_REFERENCE) == files.LOOK_REFERENCE]
    if looks_ and not style["learned"] and not newest:   # references of the look are there to learn the style from
        return agent("board_learn", f"The board holds {len(looks_)} reference picture(s) of the look and has learned no style "
                     "from them. This call returns the estimate of one round of the style first, and spends nothing.",
                     args={"board": board_id})
    return nobody(f"The board is shown at {where}. Nothing on it waits for a decision. To make an output from it, read "
                  "`guide` with topic `format`, then send its plan to `plan_check`.")

