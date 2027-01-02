"""Who speaks in a film, and at which second of it each word and each mark lies.

A spoken part is one stretch of speech with a script of its own: a clip in which somebody talks, a voice-over or a
recording. Its transcript counts the seconds of its own file. The film plays that file at a place of its own: later,
from another second of it on, faster, cut into pieces, or twice. Here words and Semantic Anchors go from the seconds of
the file to those of the film. The marks of all parts share one space of names, so a picture can hang on a word whoever
says it. No file is read here: `core/timeline` brings the transcripts and says where each file plays."""
from __future__ import annotations

import re

from core import anchors

PAUSE_S = 0.6       # a pause after which a speaker's next words are a new turn
_DIRECTION = re.compile(r"\[[^\W\d_][^\[\]]*\]")    # `[whispers]` is performed and never said. A number in brackets is a word


# --- What a Plan says ---------------------------------------------------------------------------------------------------


def film_script(plan: dict) -> str | None:
    """The one script of the whole film, `edit.script`. With it, no line of an item is read for marks."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    return next((text for text in (edit.get("script"), plan.get("script")) if isinstance(text, str) and text.strip()), None)


def parts(plan: dict) -> list[dict]:
    """The spoken parts of a Plan, in the order of its items: `{id, items, source, script, field, voiced, reads, speaker}`.

    A voice, the Presenter Take that it drives and the `speech` items that read either of them are one part, and so is a
    recording with its transcript. `items` are those whose file holds the part's sound, `source` is a file that a `speech`
    item names, `voiced` says that a voice read exactly the script, and `reads` is the item with the transcript."""
    listed = [(n, item) for n, item in enumerate(plan.get("items") or ()) if isinstance(item, dict) and item.get("id")]
    by_id = {str(item["id"]): item for _, item in listed}
    named = {str(item["ref"]) for _, item in listed if item.get("job") == "speech" and item.get("ref")}     # somebody reads it, so it speaks
    found: dict[str, dict] = {}
    lines: dict[str, list[tuple[int, str, str]]] = {}
    for n, item in listed:
        job, name = item.get("job"), str(item["id"])
        said = item.get("text") if job == "voice" else item.get("says")
        if job == "speech":
            key = _origin(by_id, str(item["ref"])) if item.get("ref") else str(item.get("source") or name)
        elif job in ("voice", "presenter") or job == "video" and (name in named or said or item.get("speakers") or item.get("audio_mode") == "speech"):
            key = _origin(by_id, name)
        else:
            continue
        part = found.setdefault(key, {"id": key, "items": [], "source": None, "script": None, "field": None,
                                      "voiced": (by_id.get(key) or {}).get("job") == "voice", "reads": None, "speaker": None})
        if job == "speech":
            part["reads"] = part["reads"] or name
            part["source"] = part["source"] or (None if item.get("ref") else key)
        else:
            part["items"].append(name)
            who = item.get("speakers") or [item.get("speaker") or item.get("asset")]
            part["speaker"] = part["speaker"] or (str(who[0]) if len(who) == 1 and who[0] else None)
        if isinstance(said, str) and said.strip():     # the words of the transcript's own item come before those of the clip
            lines.setdefault(key, []).append((0 if job == "speech" else 1, said, f"items[{n}].{'text' if job == 'voice' else 'says'}"))
    for key, given in lines.items():
        given.sort(key=lambda line: (not anchors.parse_script(line[1])["has_markup"], line[0]))
        found[key].update(script=given[0][1], field=given[0][2])
    return list(found.values())


def _origin(items: dict[str, dict], name: str) -> str:
    """The item in which the words are first said: the voice behind a Presenter Take, else the item itself."""
    passed: set[str] = set()
    while (items.get(name) or {}).get("job") == "presenter" and isinstance(items[name].get("audio_ref"), str) and name not in passed:
        passed.add(name)
        name = items[name]["audio_ref"]
    return name


def spoken(part: dict) -> str:
    """The script of a part without the directions in brackets that a voice performs."""
    return _DIRECTION.sub(" ", part["script"] or "") if part["voiced"] else part["script"] or ""


def read(part: dict) -> dict:
    return anchors.parse_script(spoken(part))


def scripts(plan: dict) -> list[dict]:
    """Every script whose marks a Plan may name: `{field, parsed, id}`. One script of the whole film stands alone."""
    if (whole := film_script(plan)):
        return [{"field": "edit.script", "parsed": anchors.parse_script(whole), "id": None}]
    return [{"field": part["field"], "parsed": read(part), "id": part["id"]} for part in parts(plan) if part["script"]]


def names(parsed: dict) -> list[str]:
    return [*(parsed.get("selections") or {}), *(parsed.get("moments") or {})]


def twice(found: list[dict]) -> list[tuple[str, dict, dict]]:
    """The names that two scripts use, each with the first script and the one that uses it again."""
    first: dict[str, dict] = {}
    return [(name, first[name], script) for script in found for name in names(script["parsed"]) if first.setdefault(name, script) is not script]


# --- From the seconds of a file to those of the film ---------------------------------------------------------------------
#
# A spot is where the film plays a stretch of a file: `{at, end, src_in, src_out, speed}`.


def spot(at: float, src_in: float, src_out: float, speed: float = 1.0) -> dict:
    return {"at": round(at, 4), "end": round(at + (src_out - src_in) / speed, 4), "src_in": round(src_in, 4), "src_out": round(src_out, 4), "speed": speed}


def passes(places: list[dict]) -> list[list[dict]]:
    """The spots of one part in the order of the film, a new list where its file starts over: it is said once in each."""
    out: list[list[dict]] = []
    for one in sorted(places, key=lambda p: (p["at"], p["src_in"])):
        if out and one["src_in"] >= out[-1][-1]["src_out"] - 0.05:
            out[-1].append(one)
        else:
            out.append([one])
    return out


def back(words: list[dict], places: list[dict]) -> list[dict]:
    """Words at the seconds of the film, given by hand, at those of the file that plays there."""
    out = []
    for w in words:
        middle = (float(w["start"]) + float(w["end"])) / 2
        here = next((p for p in places if p["at"] <= middle < p["end"]), None)
        if here:
            out.append({**w, **{edge: here["src_in"] + (float(w[edge]) - here["at"]) * here["speed"] for edge in ("start", "end")}})
    return out


def remap_words_by_cuts(words: list[dict], cuts: list[dict], *, tol_s: float = 0.05, source: str | None = None) -> list[dict]:
    """The words inside the kept `cuts`, at their new seconds and in the order of the film, whatever order the cuts
    take from the file. A word belongs to a cut by its middle, or by a good part of it: a recogniser starts the first
    word of a clip at 0, and most of that is silence. `source` is the file that the words were read from:
    a cut out of another file has none of them. Where a cut leaves the passage before it, a caption starts anew
    (`cue_break`): two passages are no phrase. A cut with a `speed` plays its seconds so much faster."""
    if not words or not cuts:
        return list(words or ())
    timed = []
    for w in words:
        if isinstance(w, dict) and w.get("start") is not None:
            start = float(w["start"])
            timed.append((w, start, float(w.get("end", start))))
    ours = [s for s in cuts if source is None or s.get("source") in (None, source)]

    def holds(seg: dict, mid: float, slack: float = 0.0) -> bool:
        return float(seg["src_in"]) - slack <= mid <= float(seg["src_out"]) + slack

    def shares(seg: dict, start: float, end: float) -> float:
        """How much of a word a cut holds, when that is enough to hear it."""
        inside = min(end, float(seg["src_out"])) - max(start, float(seg["src_in"]))
        return inside if inside >= max(0.12, (end - start) / 3.0) else 0.0

    out: list[dict] = []
    ended: tuple[object, float] | None = None
    for seg in ours:
        s0, s1, out0, speed = float(seg["src_in"]), float(seg["src_out"]), float(seg["at"]), float(seg.get("speed") or 1.0)
        fresh = ended is not None and not (ended[0] == seg.get("source") and -0.02 <= s0 - ended[1] <= 0.6)
        ended = (seg.get("source"), s1)

        def there(t: float) -> float:
            return t + out0 - s0 if speed == 1.0 else out0 + (t - s0) / speed

        for w, ws0, we0 in timed:
            mid = 0.5 * (ws0 + we0)
            if mid == s1 and any(s is not seg and float(s["src_in"]) == mid for s in ours):   # on the seam of two cuts that follow each other: the later one has it
                continue
            if not holds(seg, mid):   # in none: the cut that holds most of it takes it, or else the first cut beside it
                near = None if any(holds(s, mid) for s in ours) else (
                    max(ours, key=lambda s: shares(s, ws0, we0)) if any(shares(s, ws0, we0) for s in ours)
                    else next((s for s in ours if holds(s, mid, tol_s)), None))
                if near is not seg:
                    continue
            ns = round(min(there(s1), max(out0, there(ws0))), 3)
            out.append({**w, "start": ns, "end": round(min(there(s1), max(ns, there(we0))), 3), **({"cue_break": True} if fresh else {})})
            fresh = False
    return out


# --- Marks -------------------------------------------------------------------------------------------------------------


def marks(parsed: dict, times: list[tuple[float, float]], places: list[dict]) -> tuple[dict, dict[str, float]]:
    """The marks of one part in the film: `({selections, moments}, gone)`. A mark is where its word is, so it is in the film
    where that word is heard, the first time when the clip plays twice. `gone` holds the second, in the file, of each mark
    whose word was trimmed away."""
    told = [{"word": "", "n": n, "start": start, "end": end} for n, (start, end) in enumerate(times)]
    runs = [(run, {w["n"]: w for w in remap_words_by_cuts(told, run)}) for run in passes(places)]
    count = len(told)
    selections, moments, gone = {}, {}, {}

    def edge(run: list[dict], heard: dict[int, dict], at: int, affinity: str) -> float | None:
        """Where the gap before word `at` lies: at the start of that word (`next`) or at the end of the one before (`prev`)."""
        n = at if affinity == "next" and at < count else at - 1
        word = heard.get(max(0, n))
        if word is None:
            return None
        if affinity == "next" and at < count:
            return word["start"]
        if at > 0 and affinity == "prev":
            return word["end"]
        inside = _at(run, word)         # before the first word, or after the last one: as far as the clip goes
        return inside["at"] if at <= 0 else inside["end"]

    for name, mark in parsed["moments"].items():
        found = next((t for run, heard in runs if (t := edge(run, heard, mark["idx"], mark["affinity"])) is not None), None)
        if found is not None:
            moments[name] = round(found, 3)
        elif count:
            gone[name] = times[min(mark["idx"], count - 1)][0]
    for name, mark in parsed["selections"].items():
        first, last = mark["start_idx"], mark["end_idx"]
        held = [(sum(n in heard for n in range(first, max(last, first + 1))), run, heard) for run, heard in runs]
        most, run, heard = max(held, key=lambda one: one[0], default=(0, [], {}))
        if not most:
            if count:
                gone[name] = times[min(first, count - 1)][0]
            continue
        inside = [heard[n] for n in range(first, max(last, first + 1)) if n in heard]
        start, end = edge(run, heard, first, mark["start_affinity"]), edge(run, heard, last, mark["end_affinity"])
        start = _at(run, inside[0])["at"] if start is None else start       # its start was cut off: it holds from the cut on
        end = _at(run, inside[-1])["end"] if end is None else end
        selections[name] = {"start": round(start, 3), "end": round(max(start, end), 3)}
    return {"selections": selections, "moments": moments}, gone


def _at(run: list[dict], word: dict) -> dict:
    return next((p for p in run if p["at"] - 1e-3 <= word["start"] <= p["end"] + 1e-3), run[-1])


# --- One line of words --------------------------------------------------------------------------------------------------


def in_turn(spoken: list[tuple[str, list[dict]]]) -> list[dict]:
    """The words of all parts, given as `(part, its words in the film)`, as one line for the captions. Each speaker's turn
    starts a caption. While two speak at once, the captions stay with the one who began."""
    turns: list[tuple[str, list[dict]]] = []
    for name, words in spoken:
        for w in sorted(words, key=lambda w: (float(w["start"]), float(w["end"]))):
            if turns and turns[-1][0] == name and float(w["start"]) - float(turns[-1][1][-1]["end"]) <= PAUSE_S:
                turns[-1][1].append(w)
            else:
                turns.append((name, [w]))
    out: list[dict] = []
    last, until = None, 0.0
    for name, words in sorted(turns, key=lambda turn: float(turn[1][0]["start"])):
        words = words if name == last else [w for w in words if (float(w["start"]) + float(w["end"])) / 2 >= until]
        if not words:
            continue
        if last is not None and name != last:
            words = [{**words[0], "cue_break": True}, *words[1:]]
        out += words
        last, until = name, max(until, float(words[-1]["end"]))
    return out


def by_whom(words: list[dict], speaker: str | None) -> list[dict]:
    """The words with the Cast member who says them as the caption role, where the script names no role itself."""
    return [w if w.get("role") or not speaker else {**w, "role": speaker} for w in words]
