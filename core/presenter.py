"""A presenter who says the script in parts. Each part is a `video` item that says its words
on camera (`says`), with a `speech` item that reads it (`ref`). Before the timeline is compiled,
each part is cut to its spoken words and the cuts are joined into one picture of the presenter
and one voice track, in the run's edit folder. A chapter that names its `parts` then starts
where they start on that track and lasts as long as they do, so the joined chapters stay on
the voice."""
from __future__ import annotations

import copy

from adapters import video_engine
from core import anchors, files, recording, runs
from core.answer import Refused, fault
from core.timeline import letters, spelled
from core.workspace import Workspace

PAD_IN_S, PAD_OUT_S = 0.08, 0.22   # the breath kept before a part's first word and after its last


def cut(words: list[dict], says: str | None, seconds: float) -> tuple[float, float]:
    """Where a part is cut: just before its first word, and just after the word that ends what it
    says, matched letter by letter so that a word the reader splits in two still counts once. A
    take that says its line and then repeats its end is cut after the line. With no words, it is whole."""
    heard = [w for w in words if letters(w["word"])]
    if not heard:
        return 0.0, round(seconds, 3)
    line = anchors.parse_script(says or "")     # a line with marks is compared as captions show it, like the words heard
    want, got, last = letters(" ".join(unit["text"] for unit in line["display_units"]) if line["has_markup"] else says or ""), "", heard[-1]
    for word in heard:
        got += letters(word["word"])
        if want and len(got) >= len(want):
            last = word
            break
    return round(max(0.0, float(heard[0]["start"]) - PAD_IN_S), 3), round(min(seconds, float(last["end"]) + PAD_OUT_S), 3)


def prepare(ws: Workspace, run_id: str, plan: dict, rows: dict[str, dict]) -> tuple[dict, list[str], list[str]]:
    """The plan with the presenter's joined track in place of its parts: `edit.presenter.source`,
    the voice and the words of `edit.audio`, and each chapter's start on the track (`offset_s`) and
    length (`talk_s`). An episode on one recording gets it cut (`core.recording`). Else the plan is
    unchanged, with nothing written."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    pres = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
    parts = pres.get("parts")
    if not parts:
        return recording.cut_for_episode(ws, run_id, plan, rows) if recording.episode_cuts(ws, plan) else (plan, [], [])
    items = {item["id"]: item for item in plan["items"]}
    unmade = [p for p in parts if (items.get(p) or {}).get("job") != "video" or p not in rows]
    if unmade:
        raise Refused(fault("reference", "edit.presenter.parts", "each part names a `video` item of the plan whose clip is made",
                            unmade, "Make the parts first: `generate` with the yes, then `job` (`action: wait`)."))
    chapters = edit.get("chapters") or []
    named = [p for ch in chapters for p in (ch.get("parts") or ())]
    if chapters and (named != list(parts) or not all(ch.get("parts") for ch in chapters)):
        raise Refused(fault("shape", "edit.chapters", "the chapters name the presenter's parts in `parts`: each part once, "
                            "in the order of `edit.presenter.parts`", named,
                            f"Give each chapter its `parts`, so that read in order they are: {', '.join(parts)}."))
    reads = {item["ref"]: item["id"] for item in plan["items"] if item["job"] == "speech" and item.get("ref") in parts}
    scope, warnings, takes, heard = runs.scope(run_id), [], [], {}
    for p in parts:
        clip = ws.path(scope, rows[p]["file"])
        seconds = float(rows[p].get("seconds") or video_engine.probe_video(clip)["duration_s"])
        heard[p] = spelled(_words(ws, scope, rows.get(reads.get(p, ""))), items[p].get("says"))
        if not heard[p]:
            warnings.append(f"`{p}` has no transcript, so it is joined whole: add a `speech` item with `ref: {p}` to cut it to its words.")
        takes.append((clip, *cut(heard[p], items[p].get("says"), seconds)))
    folder = files.edit_folder(ws, run_id)
    picture, voice, record = folder / "presenter.mp4", folder / "presenter.wav", folder / "presenter.json"
    key = files.digest([[p, rows[p]["sha256"], start, end] for p, (_, start, end) in zip(parts, takes)])
    written = []
    if not (record.is_file() and ws.read_json(record).get("from") == key and picture.is_file() and voice.is_file()):
        try:
            made = video_engine.join_takes(takes, picture, voice)
        except video_engine.EngineError as err:
            raise Refused(fault("machine", "edit.presenter.parts", "the engine joins the presenter's parts", str(err), err.fix)) from None
        placed, said, at = [], [], 0.0
        for p, (start, end) in zip(parts, made["cuts"]):   # the cuts as made, on whole frames: the track's own times
            placed.append({"id": p, "start": round(at, 3), "end": round(at + end - start, 3), "cut": [round(start, 3), round(end, 3)],
                           "sha256": rows[p]["sha256"]})
            said += [{**w, "start": round(float(w["start"]) - start + at, 3), "end": round(float(w["end"]) - start + at, 3)}
                     for w in heard[p] if float(w["start"]) >= start - 0.01 and float(w["end"]) <= end + 0.01]
            at += end - start
        ws.write_json(record, {"from": key, "seconds": round(at, 3), "picture_sha256": files.sha256(picture), "parts": placed, "words": said})
        written = [ws.rel(picture), ws.rel(voice), ws.rel(record)]
    joined = ws.read_json(record)
    placed = {part["id"]: part for part in joined["parts"]}
    out = copy.deepcopy(plan)
    e = out["edit"]
    e["presenter"] = {**{k: v for k, v in pres.items() if k != "parts"}, "source": ws.rel(picture), "sha256": joined["picture_sha256"]}
    e.setdefault("audio", {}).setdefault("voice_file", ws.rel(voice))
    e["audio"].setdefault("speech_file", ws.rel(record))
    for ch in e.get("chapters") or ():
        first, last = placed[ch["parts"][0]], placed[ch["parts"][-1]]
        ch["presenter"] = {**e["presenter"], **(ch.get("presenter") or {}), "offset_s": first["start"]}
        ch["talk_s"] = round(last["end"] - first["start"], 3)
    if not chapters:
        e["talk_s"] = joined["seconds"]
    return out, warnings, written


def _words(ws: Workspace, scope: str, row: dict | None) -> list[dict]:
    """The words of a part's transcript (the `speech` step's `words`), each with its start and end."""
    return ws.read_json(ws.path(scope, row["file"]))["words"] if row else []
