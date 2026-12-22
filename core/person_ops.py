"""The helper `person`: a real person's consent, one record at the workspace's root.

A record holds for every board, so one withdrawal would stop them all (withdrawal is not built
yet). The platform proves no statement: it keeps who said what, and refuses to send anything of
a real person without a record. Self-consent records belong to the user and an adult; published third-party recordings require `rights: publisher` and a `source_url`.
"""
from __future__ import annotations

from core import files, status, where, workspace
from core.answer import Refused, answer, fault, nobody
from core.workspace import Workspace


def add(ws: Workspace, args: dict) -> dict:
    """Save a record of consent. The same record again changes nothing; other words replace it,
    and a warning says what it was. A record given again over a withdrawn one is saved, and the
    answer says that it was withdrawn and when."""
    errors = []
    rights = args.get("rights")
    if rights is not None and rights not in files.CONSENT_RIGHTS:
        errors.append(fault("rights", "rights", "consent `rights` is one of the supported kinds", rights,
                            f"Set `rights` to one of: {', '.join(files.CONSENT_RIGHTS)}.",
                            allowed=list(files.CONSENT_RIGHTS)))
    is_publisher = rights == "publisher"
    if not is_publisher and args.get("self") is not True:
        errors.append(fault("rights", "self", "a personal consent record must be the user's own: only the user's own face is drawn",
                            args.get("self"), "Record the user's own consent, pass `rights: publisher` for a published third-party recording, or draw an invented figure."))
    if is_publisher and not str(args.get("source_url") or "").strip():
        errors.append(fault("rights", "source_url", "a `publisher` consent record names the published episode or source URL",
                            args.get("source_url"), "Provide the published recording's URL in `source_url`."))
    if args["adult"] is not True:
        errors.append(fault("rights", "adult", "a real person who is drawn is an adult", args["adult"],
                            "A real minor is never drawn. Draw an invented figure instead."))
    if errors:
        raise Refused(*errors)
    given = {
        "name": args["name"].strip(),
        "adult": True,
        "self": bool(args.get("self", False)) if is_publisher else True,
        "covers": list(dict.fromkeys(args.get("covers") or (["face", "voice"] if is_publisher else ["face"]))),
        "statement": args["statement"].strip(),
        **({"rights": rights} if rights else {}),
        **({"source_url": str(args["source_url"]).strip()} if args.get("source_url") else {}),
        **({"scope": str(args["scope"]).strip()} if args.get("scope") else {}),
    }
    top = ws.top
    with top.lease(f"people/{args['person']}"):
        kept = files.person(top, args["person"])
        if kept and all(kept.get(key) == val for key, val in given.items()) and set(kept) - {"version", "id", "how", "by", "at", "withdrawn"} == set(given) and kept["withdrawn"] is None:
            return answer(f"person add: the record of {args['person']} is kept already; nothing changed", _next(ws),
                          person=kept, files=[top.rel(files.person_file(top, args["person"]))])
        record = {"version": files.PERSON_VERSION, "id": args["person"], **given, "how": "told",
                  "by": top.who()["user"], "at": workspace.now(), "withdrawn": None}
        path = files.save_person(top, record)
    warnings = [f"The record of {args['person']} was replaced; it said: {kept['statement']}"] if kept else []
    did = f"person add: recorded the consent of {args['person']}"
    if kept and kept["withdrawn"] is not None:   # a withdrawal is never undone in silence
        did += f" again, over a record that was withdrawn on {kept['withdrawn']}"
        warnings.insert(0, f"The consent of {args['person']} was withdrawn on {kept['withdrawn']}. This call records it again "
                           "from now on: be sure that the person gave it again, in the words of `statement`.")
    return answer(did, _next(ws), warnings=warnings,
                  files=[top.rel(path)], person=record)


def _next(ws: Workspace) -> dict:
    """A record of consent changes no board by itself: the next step is the workspace's."""
    ids = files.board_ids(ws)
    if len(ids) == 1:
        return where.board_step(ws, status.view(ws, ids[0]))
    return nobody("The consent is recorded. Draw the figure with `board_draw`, naming the record in `person`.")
