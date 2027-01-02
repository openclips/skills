"""Who or what an asset is, and what of it may be sent: its identity pictures, the consent of a
real person, the rule for someone else's picture, and the words that a person's approval covers.

An asset's sheet layout says, as data, whether the kind shows people (`people: true`: its
figure may be a real person, so its consent and its faces are checked) and whether someone
else's picture may guide its first draw (`study: first`). No code here names a kind.
"""
from __future__ import annotations

from core import data, files
from core.answer import fault
from core.workspace import Workspace

STUDY_ONCE = "first"   # a sheet whose `study` says this lets a `study` picture guide the first draw, once


def people(kind: str) -> bool:
    """Whether a kind of asset shows people, by its sheet layout."""
    return (data.sheet(kind) or {}).get("people") is True


def identity(board: dict, asset_id: str) -> list[dict]:
    """The identity pictures of an asset: the board's references that show it, in the order in
    which they were added."""
    return [r for r in board["references"] if r["shows"] == asset_id]


def consent(ws: Workspace, asset: dict) -> list[dict]:
    """Why nothing of this asset may be sent: the faults of its consent. An asset that is no real
    person needs none. A real person needs their record in the workspace, which covers the face,
    states an adult, is not withdrawn, and is the user's own."""
    if not asset.get("real"):
        return []
    who = asset.get("person")
    record = files.person(ws, who) if who else None
    fix = "Ask the person for their consent in their own words, and record it with `person_add`; then draw again."
    if record is None:
        return [fault("rights", "person", "a real person is drawn only with their record of consent in the workspace",
                      who, fix)]
    rules = [(record["withdrawn"] is None, "the consent is not withdrawn", record["withdrawn"],
              "The person withdrew their consent: nothing of them is sent. Draw an invented figure instead."),
             (record["self"] is True, "only the user's own face is drawn with self-consent", record["self"],
              "Draw the user, with their own record of consent, or an invented figure."),
             (record["adult"] is True, "a real person who is drawn is an adult", record["adult"],
              "A real minor is never drawn. Draw an invented figure instead."),
             ("face" in record["covers"], "the consent covers the face", record["covers"], fix)]
    return [fault("rights", "person", rule, got, how) for ok, rule, got, how in rules if not ok]


def voice_consent(ws: Workspace, who: str | None) -> list[dict]:
    """Why the voice of a real person may not be used: the faults of their record of consent, which has to cover the voice."""
    record = files.person(ws, who) if who else None
    fix = "Ask the person for their consent in their own words, and record it with `cast` (`action: consent`, `covers: [face, voice]`)."
    if record is None:
        return [fault("rights", "person", "the voice of a real person is used only with their record of consent in the workspace", who, fix)]
    rules = [(record["withdrawn"] is None, "the consent is not withdrawn", record["withdrawn"],
              "The person withdrew their consent: their voice is not used. Take the voice of an invented figure instead."),
             (record["adult"] is True, "a real person whose voice is used is an adult", record["adult"], "Take the voice of an invented figure instead."),
             ("voice" in record["covers"], "the consent covers the voice", record["covers"], fix)]
    return [fault("rights", "person", rule, got, how) for ok, rule, got, how in rules if not ok]


def judged(ws: Workspace, asset: dict) -> dict:
    """What a person's approval of a drawn asset covers, beside its picture and the style: its
    words and, when it says whether it is a real person, that statement and the record of consent
    as it is now. So a withdrawn or changed consent makes an approved asset stale."""
    words = {word: asset[word] for word in files.WORDS}
    if asset.get("sheet_notes"):
        words["sheet_notes"] = asset["sheet_notes"]
    if "real" not in asset:   # legacy asset without consent flag: keep its approved fingerprint stable
        return words
    words["real"] = asset["real"]
    if asset["real"]:
        record = files.person(ws, asset.get("person", "")) if asset.get("person") else None
        words["person"] = asset.get("person")
        words["consent"] = files.digest(record) if record else None
    return words
