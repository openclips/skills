"""Joins of the Kit: a drawn passage that covers the cut between two shots (`edit.joins`).

A join is data (`kit/video/joins/<kind>.yaml` + `.html`). Its record names what it takes, and its
HTML and CSS draw it from two numbers that the engine moves: `--in` goes from 0 to 1 until the frame
is covered, and `--out` from 0 to 1 after the cut. This module checks the plan's entries against the
record and times them. It names no join of its own.
"""
from __future__ import annotations

import copy

from core import anchors, data, shape
from core.answer import Refused, fault

COLOURS = ("accent", "ink", "paper")    # the Board colours that a join may cover the frame with
SHORTEST_S, LONGEST_S = 0.3, 2.0
ON_CUT_S = 0.05                         # a join this near to a cut covers it
_COMMON = ("kind", "at", "at_moment", "duration_s", "color")


def _record(entry: object, where: str) -> dict:
    known = data.video_joins()
    kind = entry.get("kind") if isinstance(entry, dict) else entry
    record = data.video_join(kind)
    if record is None:
        raise Refused(fault("reference", f"{where}.kind", "`kind` names a join shipped in `kit/video/joins/`.", kind,
                            f"Use one of: {', '.join(known)}.", allowed=known))
    return record


def _settings(entry: dict, record: dict, where: str) -> dict:
    """The entry's own settings, checked against the record and completed with its defaults."""
    specs = record["vars"]
    if (strange := sorted(set(entry) - set(specs) - set(_COMMON))):
        raise Refused(fault("shape", f"{where}.{strange[0]}", f"Join `{record['join']}` takes only its own settings.", strange[0],
                            f"Remove it. It takes: {', '.join([*_COMMON, *specs])}.", allowed=[*_COMMON, *specs]))
    out = {}
    for key, spec in specs.items():
        value = entry.get(key, copy.deepcopy(spec.get("default")))
        if value is None:
            raise Refused(fault("shape", f"{where}.{key}", f"Join `{record['join']}` needs `{key}`.", None, str(spec.get("description"))))
        if (errors := shape.faults(value, {k: v for k, v in spec.items() if k not in ("required", "default", "description")},
                                   field=f"{where}.{key}", what=f"`{key}`")):
            raise Refused(*errors)
        if isinstance(value, list) and len(value) > spec.get("maxItems", len(value)):
            raise Refused(fault("shape", f"{where}.{key}", f"`{key}` holds {spec['maxItems']} numbers.", value, str(spec.get("description"))))
        out[key] = value
    return out


def waits(entry: object) -> bool:
    """Whether an entry of the plan is timed by a spoken moment alone, whose second only the voice can tell."""
    name = entry.get("at_moment") if isinstance(entry, dict) else None
    return isinstance(name, str) and bool(name.strip()) and entry.get("at") is None


def compile_joins(raw: object, *, resolved_anchors: dict | None = None, field: str = "edit.joins") -> list[dict]:
    """`edit.joins` as timed entries in order: `{kind, at, start, end, color, settings}`. `at` is the cut."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise Refused(fault("shape", field, "`joins` is a list with one entry for each cut that it covers.", type(raw).__name__,
                            "Write [{\"kind\": ..., \"at\": the second of the cut}]."))
    out = []
    for idx, entry in enumerate(raw):
        where = f"{field}[{idx}]"
        record = _record(entry, where)
        settings = _settings(entry, record, where)
        if entry.get("at_moment") is not None and not waits(entry):
            raise Refused(fault("shape", f"{where}.at_moment", "A join has one time: the second of its cut, or the name of a spoken moment.",
                                entry["at_moment"], "Keep `at`, or keep `at_moment` with the name of a moment that `edit.script` marks."))
        at = entry.get("at")
        if waits(entry):
            at, _ = anchors.resolve_instant(entry, resolved_anchors)
            if at is None:
                name = entry["at_moment"].strip()
                raise Refused(fault("reference", f"{where}.at_moment", "The join names a moment that is not spoken in this film or chapter.", name,
                                    f"Mark `{name}` in the words that are spoken here, or give the cut in seconds with `at`."))
        length = entry.get("duration_s", record.get("duration_s", 0.7))
        for key, value, low, high in (("at", at, 0.0, None), ("duration_s", length, SHORTEST_S, LONGEST_S)):
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or value < low or (high and value > high)
                    or (key == "at" and value == 0)):
                raise Refused(fault("shape", f"{where}.{key}",
                                    "`at` is the second of the cut that the join covers." if key == "at" else
                                    f"A join lasts from {SHORTEST_S} to {LONGEST_S} seconds.", value,
                                    "Give the start of the next shot in seconds." if key == "at" else "Leave it out for the join's own length."))
        colour = entry.get("color", record.get("color"))
        if colour not in COLOURS:
            raise Refused(fault("shape", f"{where}.color", "A join is drawn in a Board colour.", colour,
                                f"Use one of: {', '.join(COLOURS)}.", allowed=list(COLOURS)))
        out.append({"kind": record["join"], "at": round(float(at), 3), "start": round(max(0.0, float(at) - float(length) / 2), 3),
                    "end": round(float(at) + float(length) / 2, 3), "color": colour, "settings": settings})
    out.sort(key=lambda join: join["at"])
    for one, two in zip(out, out[1:]):
        if two["start"] < one["end"]:
            raise Refused(fault("shape", field, f"The joins at {one['at']:.2f} s and {two['at']:.2f} s overlap.", two["at"],
                                "Keep one of them, or make both shorter with duration_s."))
    return out


def off_cut(joins: list[dict], cuts: list[float]) -> list[str]:
    """What to say about each join that covers no cut: it would hide the picture and bring back the same one."""
    said = []
    for join in joins:
        near = min(cuts, key=lambda cut: abs(cut - join["at"]), default=None)
        if near is None or abs(near - join["at"]) > ON_CUT_S:
            nearest = f"The nearest cut is at {near:.2f} s." if near is not None else "The film has no cut."
            said.append(f"The `{join['kind']}` join at {join['at']:.2f} s covers no cut, so the same picture would come back. {nearest} "
                        "Set `at` to the second where the next shot starts.")
    return said


def moved(joins: list[dict], move) -> list[dict]:
    """The joins on a timeline whose seconds `move` maps. One that lands on another is dropped."""
    out: list[dict] = []
    for join in joins:
        at = move(join["at"])
        entry = {**join, "at": round(at, 3), "start": round(max(0.0, at - (join["at"] - join["start"])), 3),
                 "end": round(at + join["end"] - join["at"], 3)}
        if at > 0 and (not out or entry["start"] >= out[-1]["end"]):
            out.append(entry)
    return out


