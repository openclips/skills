"""The person's own recording: a clip in which somebody talks is one thing, so its picture and its
sound are cut by one list. `edit.trims` names the seconds to keep, and `edit.tight_cut` then takes
the pauses and the repeated takes out of those. The cut file is made once, from the original.

`core/timeline` finds the recording and places it (`timeline["recording"]`: its parts, in the film's
seconds). Here it is cut: for a film, whose other tracks then move with the cuts (`cut_for_film`), and
for an episode, whose chapters run on the cut recording (`cut_for_episode`)."""
from __future__ import annotations

import copy
from collections.abc import Iterable
from pathlib import Path

from adapters import audio as audio_adapter
from adapters import footage, video_engine
from core import files, frames, timeline
from core.answer import Refused, fault
from core.workspace import Workspace

CHIN_ROOM = 0.012     # between the chin and the captions, as a share of the height
MOST_LIFT = 0.16      # how far up a picture moves at most: what is under it is made up
HIGHEST_EYES = 0.24   # no higher than this, or the head leaves the frame

def cut_for_film(
    ws: Workspace, run_id: str, out_id: str, plan: dict, tl: dict, written: list[str], warnings: list[str],
) -> dict:
    """The timeline on the cut recording, with every other track where its words are now."""
    parts, audio = tl["recording"], dict(tl["tracks"].get("audio") or {})
    tight = bool(audio.get("tight_cut")) and audio.get("voice_file") in {part["source"] for part in parts}
    said = _said_in(ws, (tl.get("spoken_parts") or {}).values(), parts)     # who speaks, when it is more than one
    made = _cut(ws, run_id, out_id, parts, fps=int((tl.get("canvas") or {}).get("fps") or 30),
                words=said or _words(ws, plan, audio.get("speech_file"), tl.get("spoken_source") or parts[0]["source"]), tight=tight, pause_max_s=audio.get("pause_max_s"),
                keep_takes=audio.get("keep_takes"), spoken=sorted(said) if said else tl.get("spoken_source"),
                frame=(int(tl["canvas"]["width"]), int(tl["canvas"]["height"])), lift=room_for_captions(ws, tl, parts))
    warnings += [*made["said_again"], *made["notes"]]
    for source, share in made.get("lift", {}).items():
        warnings.append(f"The face is large and low, so the picture of `{source}` stands {share * 100:.0f}% higher: the captions stay off the mouth. "
                        "To set it yourself, name the recording in `edit.visuals` with a `framing` (`zoom`, `offset_px`).")
    written += [rel for rel in made["written"] if rel not in written]
    if made["cuts"]:
        tl = timeline.remap_timeline_by_cuts(
            tl, made["cuts"], trimmed_s=made["seconds"], original_s=made["original_s"], audio_track=audio)
    shown = timeline.show_cut_recording(
        ws, plan, tl, picture=made["picture"], picture_sha256=files.sha256(ws.path(made["picture"])),
        voice=made["voice"] if made["has_audio"] else None, seconds=made["seconds"], warnings=warnings)
    shown["recording"] = made["parts"]
    if made["cuts"]:
        shown["tight_cuts"] = made["cuts"]
    return shown


def cut_clips(ws: Workspace, run_id: str, out_id: str, tl: dict, written: list[str], warnings: list[str]) -> dict:
    """The timeline without the pauses inside the clips in which somebody speaks, when each of them has its own sound. Every
    clip is cut for itself, its picture and its sound by one list, and all other tracks move with the words. A clip stays
    whole where another voice is heard with it, and when it is not played at its own speed."""
    tracks = tl.get("tracks") or {}
    audio, visuals, canvas = tracks.get("audio") or {}, list(tracks.get("visuals") or ()), tl.get("canvas") or {}
    voice_s = float(audio.get("voice_seconds") or 0.0) if audio.get("voice_file") else 0.0
    speaks = sorted((float(v["start"]), n) for n, v in enumerate(visuals) if v.get("spoken_part") and not v.get("audio_mute"))
    lead, tail = {}, {}     # how long the sound of a clip is heard before its picture, and after it
    for start, n in speaks:
        v, lasts = visuals[n], tl["spoken_parts"][visuals[n]["spoken_part"]]["seconds"]
        into, slot = float(v.get("in_s") or 0.0), float(v["end"]) - start
        lead[n] = min(into, start, float(v.get("audio_pre_s") or 0.0))
        tail[n] = max(0.0, min(float(lasts or into + slot) - into - slot, float(v.get("audio_post_s") or 0.0)))
    kept: list[tuple[float, float]] = []
    at, left = 0.0, []
    for start, n in speaks:
        v, part = visuals[n], tl["spoken_parts"][visuals[n]["spoken_part"]]
        end, into = float(v["end"]), float(v.get("in_s") or 0.0)
        others = [(float(visuals[m]["start"]), float(visuals[m]["end"]), m) for _, m in speaks if m != n]
        if (v.get("speed") or v.get("hold_s") or start < voice_s - 0.05 or any(min(end, b) - max(start, a) > 0.05 for a, b, _ in others)
                or timeline.stretched(float(part["seconds"] or into + end - start) - into, end - start)):
            left.append(f"`{v['spoken_part']}`")
            continue
        first, last = into - lead[n], into + end - start + tail[n]
        # Where the sound of one clip runs under the picture of another, neither is cut.
        shared = [(0.0, lead[n]), (last - first - tail[n], last - first)] + [
            (max(start, a) - start + lead[n], min(end, b) - start + lead[n]) for s, e, m in others for a, b in ((s - lead[m], s), (e, e + tail[m]))]
        made = _cut(ws, run_id, f"{out_id}-{n + 1}", [{"source": v["source"], "src_in": first, "src_out": last, "at": 0.0, "duration_s": last - first, "crossfade_s": 0.015}],
                    fps=int(canvas.get("fps") or 30), words=audio_adapter.believable(timeline.timed_words(ws, part["transcript"]), ws.path(v["source"])),
                    tight=True, pause_max_s=audio.get("pause_max_s"), keep_takes=[t for t in audio.get("keep_takes") or () if first <= t <= last],
                    frame=(int(canvas["width"]), int(canvas["height"])), whole=[(a, b) for a, b in shared if b - a > 1e-3],
                    retakes=not v["source"].startswith("runs/"))     # a clip that a job made says every line once
        written += [name for name in made["written"] if name not in written]
        if not made["cuts"]:
            continue
        warnings += [f"`{v['spoken_part']}`: {note}" for note in (*made["said_again"], *made["notes"])]
        visuals[n] = {**{k: x for k, x in v.items() if k not in ("in_s", "out_s")}, "source": made["picture"], **({"in_s": round(lead[n], 3)} if lead[n] else {})}
        kept.append((at, start))
        kept += [(start + max(0.0, float(c["src_in"]) - lead[n]), start + min(end - start, float(c["src_out"]) - lead[n])) for c in made["cuts"]]
        at = end
    if left:
        warnings.append(f"`tight_cut` left {', '.join(dict.fromkeys(left))} whole: it is played at another speed, or another voice is heard at the same time.")
    if not kept:
        if speaks and not left:
            warnings.append("`tight_cut` took nothing out: no pause in the clips is longer than `pause_max_s`.")
        return tl
    cuts = _joined([*kept, (at, timeline.talk_end(tl))])
    out = timeline.remap_timeline_by_cuts({**tl, "tracks": {**tracks, "visuals": visuals}}, cuts, original_s=timeline.talk_end(tl))
    return {**out, "tight_cuts": _one_after_the_other(tl["tight_cuts"], cuts) if tl.get("tight_cuts") else cuts}


def _joined(spans: list[tuple[float, float]]) -> list[dict]:
    """Stretches that are kept, as a cut list in which those that touch are one."""
    cuts: list[dict] = []
    for a, b in sorted(spans):
        if b - a <= 1e-4:
            continue
        if cuts and a - cuts[-1]["src_out"] <= 1e-4:
            cuts[-1]["src_out"] = round(max(b, cuts[-1]["src_out"]), 4)
            continue
        cuts.append({"src_in": round(a, 4), "src_out": round(b, 4), "at": round(cuts[-1]["at"] + cuts[-1]["src_out"] - cuts[-1]["src_in"], 4) if cuts else 0.0})
    return cuts


def _one_after_the_other(first: list[dict], then: list[dict]) -> list[dict]:
    """Two cut lists as one: what the second keeps of the film that the first made, in the seconds before both."""
    out = []
    for cut in then:
        at = float(cut["at"])
        for part in first:
            t0, t1 = float(part["at"]), float(part["at"]) + float(part["src_out"]) - float(part["src_in"])
            a, b = max(t0, float(cut["src_in"])), min(t1, float(cut["src_out"]))
            if b - a > 1e-4:
                out.append({"src_in": round(float(part["src_in"]) + a - t0, 4), "src_out": round(float(part["src_in"]) + b - t0, 4), "at": round(at + a - float(cut["src_in"]), 4)})
    return out


def room_for_captions(ws: Workspace, tl: dict, parts: list[dict]) -> dict[str, float]:
    """The recordings whose picture moves up, each by a share of its height: at arm's length a face is large and low,
    and the captions, which stay above the channel's own words, would lie on the mouth. A picture that the plan has
    placed itself stays where it is."""
    canvas, tracks = tl.get("canvas") or {}, tl.get("tracks") or {}
    high, wide = float(canvas.get("height") or 0), float(canvas.get("width") or 0)
    if high <= wide or (tl.get("presenter") or {}).get("matte"):   # what stands behind the person is cut to the picture as it is
        return {}
    alone = shots_of_the_person(tl)
    boxes = [(c["position"]["box"][1] / high, c["position"]["box"][3] / high) for c in captions_over(tl, alone)]
    if not boxes or any(v.get("recording") and _placed(v.get("framing")) for v in tracks.get("visuals") or ()):
        return {}
    up = {}
    for source in {str(v["source"]) for v in alone} & {str(p["source"]) for p in parts}:
        clip = footage.shown(ws.path(source))
        used = tuple((float(p["src_in"]), float(p["src_out"])) for p in parts if p["source"] == source)
        if not clip or clip["width"] / clip["height"] > wide / high * 1.1 or not (
                found := footage.chin_and_eyes(ws.path(source), parts=used)):
            continue   # a wide clip is cropped around the face, and has no picture to spare
        chin, eyes = found
        under = [top for top, bottom in boxes if bottom > eyes]   # a caption over the head has room of its own
        needs = chin + CHIN_ROOM - min(under) if under else 0.0
        if needs > 0.01:
            up[source] = round(max(0.0, min(needs, MOST_LIFT, eyes - HIGHEST_EYES)), 4)
    return {source: share for source, share in up.items() if share > 0.01}


def shots_of_the_person(tl: dict) -> list[dict]:
    """The shots in which the recording fills the frame, with no cutaway over it."""
    return [v for v in (tl.get("tracks") or {}).get("visuals") or () if v.get("recording") and _fills_the_frame(v.get("framing"))]


def captions_over(tl: dict, shots: list[dict]) -> list[dict]:
    """The captions that lie over these shots, and over nothing that covers them."""
    tracks = tl.get("tracks") or {}
    covers = [b for b in tracks.get("beats") or () if b.get("placement") in timeline.COVER_PLACEMENTS]

    def over(cap: dict, spans: list[dict]) -> bool:
        middle = (float(cap["start"]) + float(cap["end"])) / 2.0
        return any(float(s["start"]) <= middle < float(s["end"]) for s in spans)

    return [c for c in tracks.get("captions") or () if (c.get("position") or {}).get("box") and over(c, shots) and not over(c, covers)]


def _fills_the_frame(framing: object) -> bool:
    return (framing.get("shape") if isinstance(framing, dict) else framing) in (None, "full")


def _placed(framing: object) -> bool:
    return isinstance(framing, dict) and any(framing.get(k) for k in ("focus", "offset_px", "offset_x_px")) or (
        isinstance(framing, dict) and float(framing.get("zoom") or 1.0) != 1.0)


def episode_cuts(ws: Workspace, plan: dict) -> bool:
    """True when an episode asks for its presenter's recording to be cut, or that recording is HDR and must become SDR."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    pres = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
    audio = edit.get("audio") if isinstance(edit.get("audio"), dict) else {}
    source = pres.get("source") or pres.get("file")
    own = [ch for ch in edit.get("chapters") or () if isinstance(ch, dict) and (
        ch.get("presenter") or ch.get("avatar") or ch.get("avatar_file") or (ch.get("audio") or {}).get("voice_file"))]
    return bool(edit.get("chapters") and source and not own and not pres.get("parts") and not audio.get("mix_file")
                and audio.get("voice_file") in (None, source)
                and (edit.get("trims") or edit.get("tight_cut") or audio.get("tight_cut") or _is_hdr(ws, source)))


def _is_hdr(ws: Workspace, source: str) -> bool:
    try:
        return bool(footage.shown(ws.path(str(source))).get("hdr"))
    except ValueError:
        return False   # not a file of this Account: the check of the plan says so


def cut_for_episode(ws: Workspace, run_id: str, plan: dict, rows: dict[str, dict]) -> tuple[dict, list[str], list[str]]:
    """The plan on the cut recording: `edit.presenter.source`, and the voice and the words of `edit.audio`.
    The chapters are timed on the cut recording, whose words and length are in `edit/recording-episode.json`."""
    edit = plan["edit"]
    audio = edit.get("audio") if isinstance(edit.get("audio"), dict) else {}
    source = timeline._safe_source(ws, edit["presenter"].get("source") or edit["presenter"].get("file"), run_id=run_id,
                                   field="presenter.source")
    made = [row for row in rows.values() if isinstance(row, dict) and row.get("file")]
    if any(row.get("job") == "voice" or str(source).endswith(str(row["file"])) for row in made):
        return plan, [], []   # a take that a model made, or a voice of its own, which was cut before it
    trims = [{**t, "source": timeline._safe_source(ws, t.get("source"), run_id=run_id, field="trims.source")}
             for t in edit.get("trims") or () if isinstance(t, dict)]
    whole = [{"source": source, "in_s": 0.0, "out_s": timeline._media_seconds(ws, source) or 0.0}]
    parts = timeline.build_trim_cuts(trims or whole)
    speech_file = audio.get("speech_file") or next(
        (row.get("file") for row in rows.values() if isinstance(row, dict) and row.get("job") == "speech"), None)
    speech_file = timeline._safe_source(ws, speech_file, run_id=run_id, field="audio.speech_file")
    said = _said_in(ws, timeline.spoken_parts(ws, run_id, plan, rows), parts)
    words = said or _words(ws, plan, speech_file, source)
    tight = bool(edit.get("tight_cut") or audio.get("tight_cut"))
    pause, keep = (audio.get(k) if audio.get(k) is not None else edit.get(k) for k in ("pause_max_s", "keep_takes"))
    pause = pause if pause is not None else timeline.load_manner(ws, plan["board"])["pacing"]["pause_max_s"]
    fps = edit.get("fps") or _frame_rate(ws, source)
    sizes = [size["px"] for name in plan.get("sizes") or () if (size := frames.video_size(name))]
    made = _cut(ws, run_id, "episode", parts, fps=int(fps), words=words, tight=tight, pause_max_s=pause, keep_takes=keep,
                spoken=sorted(said) if said else source if len({part["source"] for part in parts}) > 1 else None,
                frame=(max(int(px[0]) for px in sizes), max(int(px[1]) for px in sizes)) if sizes else None)
    out = copy.deepcopy(plan)
    e = out["edit"]
    for name in ("trims", "tight_cut", "words"):
        e.pop(name, None)
    e["presenter"] = {**{k: v for k, v in e["presenter"].items() if k not in ("file", "sha256")}, "source": made["picture"]}
    e["audio"] = {**{k: v for k, v in audio.items() if k not in ("tight_cut", "keep_takes")},
                  "voice_file": made["voice"], "speech_file": made["record"]}
    return out, [*made["said_again"], *made["notes"]], made["written"]


def _frame_rate(ws: Workspace, source: str) -> int:
    """The whole frame rate of a recording, as the timeline rounds it."""
    try:
        return max(1, int(round(float(video_engine.probe_video(ws.path(source))["fps"]))))
    except Exception:
        return timeline.DEFAULT_FPS


def _words(ws: Workspace, plan: dict, speech_file: str | None, source: str | None) -> list[dict]:
    """The words said in the recording `source`, in its own seconds: `edit.words`, else the transcript."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    words = edit.get("words")
    if not words and speech_file:
        try:
            doc = ws.read_json(ws.path(speech_file))
        except (OSError, ValueError):
            doc = None
        words = doc.get("words") if isinstance(doc, dict) else doc
    return audio_adapter.believable([w for w in words or () if isinstance(w, dict) and (w.get("word") or w.get("text"))
                                     and w.get("start") is not None and w.get("end") is not None],
                                    ws.path(source) if source else None)


def _said_in(ws: Workspace, spoken: Iterable[dict], parts: list[dict]) -> dict[str, list[dict]]:
    """The words of each recording in the film by its file, when more than one of them has a transcript. Else nothing."""
    sources = {part["source"] for part in parts}
    said = {source: audio_adapter.believable(words, ws.path(source)) for one in spoken for source in one["files"]
            if source in sources and (words := timeline.timed_words(ws, one["transcript"]))}
    return said if len(said) > 1 else {}


def _cut(
    ws: Workspace, run_id: str, name: str, parts: list[dict], *, fps: int, words: list[dict] | dict[str, list[dict]], tight: bool,
    pause_max_s: float | None, keep_takes: list[float] | None, spoken: str | list[str] | None = None,
    frame: tuple[int, int] | None = None, lift: dict[str, float] | None = None, retakes: bool = True,
    whole: list[tuple[float, float]] = (),
) -> dict:
    """Make `edit/recording-<name>.mp4` and `.wav`: the parts, and with `tight` only their speech. The `.json`
    beside them says which seconds are in it and where each word is now. The same cut is made once: a snapshot,
    a preview and the film show the same file. When several people speak, `words` holds those of each file, and `spoken` their files.
    `whole` are seconds of the parts that `tight` leaves as they are."""
    folder = files.edit_folder(ws, run_id)
    picture, voice, record = (folder / f"recording-{name}.{kind}" for kind in ("mp4", "wav", "json"))
    on_disk = _on_disk(ws, parts)
    key = files.digest([parts, words, fps, tight, pause_max_s, list(keep_takes or ()), spoken, frame, *([lift] if lift else ()), *(() if retakes else ("said once",)), *([[list(span) for span in whole]] if whole else ()),
                        {p["source"]: files.sha256(Path(path["source"])) for p, path in zip(parts, on_disk)}])
    if picture.is_file() and voice.is_file() and record.is_file():
        made = ws.read_json(record)
        if made.get("from") == key:
            return {**made, "written": []}
    words = timeline.remap_words_by_cuts(words, parts, source=spoken) if isinstance(words, list) else sorted(
        (w for source, said in words.items() for w in timeline.remap_words_by_cuts(said, parts, source=source)), key=lambda w: w["start"])
    cuts, takes, unread = [], [], []
    original_s = round(sum(float(part["duration_s"]) for part in parts), 3)
    parts_before = parts
    try:
        if tight:
            cuts, again, unread = _tight(parts, on_disk, words, folder / f"recording-{name}-uncut.wav", fps=fps, spoken=spoken,
                                         pause_max_s=float(pause_max_s or 0.25), keep_takes=keep_takes or (), once=not retakes)
            cuts = _joined([*((c["src_in"], c["src_out"]) for c in cuts), *whole]) if cuts and whole else cuts
            takes = _takes(again, parts, cuts)
            if cuts:
                parts, words = _parts_after(parts, cuts), timeline.remap_words_by_cuts(words, cuts)
        # Whoever reads the cut while it is made again keeps the old file until the new one is whole.
        new_picture, new_voice = folder / f"recording-{name}.new.mp4", folder / f"recording-{name}.new.wav"
        cut = audio_adapter.trim_media_segments(_on_disk(ws, parts), new_picture, dst_wav=new_voice, fps=fps, frame=frame,
                                                lift={str(ws.path(source)): share for source, share in (lift or {}).items()})
        record.unlink(missing_ok=True)
        new_picture.replace(picture)
        new_voice.replace(voice)
    except (OSError, RuntimeError, ValueError) as exc:
        raise Refused(fault(
            "machine", "edit.trims", "the recording is cut before the film is drawn", str(exc),
            "Check that the recording plays from start to end, and that each `edit.trims` range lies inside it.",
        )) from None
    seconds = float(cut["duration_s"])
    made = {"from": key, "seconds": seconds, "words": words, "parts": parts, "cuts": cuts, "original_s": original_s,
            "unread": [[timeline.map_time_by_cuts(t, cuts) for t in span] for span in unread],
            "takes": takes, "said_again": _said_again(takes),
            "notes": _notes(ws, parts_before, tight=tight, words=bool(words), cuts=cuts, unread=unread, keep_takes=keep_takes or ()),
            **({"lift": lift} if lift else {}), "has_audio": cut["has_audio"], "picture": ws.rel(picture), "voice": ws.rel(voice), "record": ws.rel(record)}
    ws.write_json(record, made)
    return {**made, "written": [made["picture"], made["voice"], made["record"]]}


def _tight(
    parts: list[dict], on_disk: list[dict], words: list[dict], heard: Path, *, fps: int, spoken: str | list[str] | None,
    pause_max_s: float, keep_takes: list[float], once: bool = False,
) -> tuple[list[dict], list[dict], list[tuple[float, float]]]:
    """What `tight_cut` keeps of the film that the parts make, the lines said more than once, and the speech that has
    no words, in its seconds.
    Only the clips in which somebody talks are cut: another clip between their parts stays whole. Each of several
    speakers is read alone, since an answer that repeats the question is no second take. No cuts are given when
    nothing worth a cut is left out, or `once` says that every line is said once."""
    voices = None if spoken is None else {spoken} if isinstance(spoken, str) else set(spoken)
    runs: list[list[int]] = []
    for i, part in enumerate(parts):
        talks = voices is None or part["source"] in voices
        if runs and talks and (voices is None or parts[runs[-1][-1]]["source"] in voices) and (
                voices is None or len(voices) == 1 or parts[runs[-1][-1]]["source"] == part["source"]):
            runs[-1].append(i)
        else:
            runs.append([i])
    cuts, retakes, unread, at, gone = [], [], [], 0.0, 0.0
    for run in runs:
        start = float(parts[run[0]]["at"])
        end = float(parts[run[-1]]["at"]) + float(parts[run[-1]]["duration_s"])
        kept = [(start, end)]
        if (voices is None or parts[run[0]]["source"] in voices) and audio_adapter.splice_audio(
                [on_disk[i] for i in run], heard)["has_audio"]:
            here = [{**w, "start": float(w["start"]) - start, "end": float(w["end"]) - start}
                    for w in words if start <= (float(w["start"]) + float(w["end"])) / 2 < end]
            keep = [t - float(parts[i]["src_in"]) + float(parts[i]["at"]) - start for t in keep_takes for i in run
                    if float(parts[i]["src_in"]) <= t <= float(parts[i]["src_out"])]
            found = audio_adapter.tight_cut_list(heard, words=here or None, fps=fps, max_pause_s=pause_max_s, keep_takes=keep, retakes=not once)
            retakes += [{**group, "takes": [{**take, "at_s": take["at_s"] + start, "end_s": take["end_s"] + start}
                                            for take in group["takes"]]} for group in found["retakes"]]
            unread += [(a + start, b + start) for a, b in found["unread"]]
            if found["cuts"]:
                kept = [(start + float(c["src_in"]), min(end, start + float(c["src_out"]))) for c in found["cuts"]]
        heard.unlink(missing_ok=True)
        for a, b in kept:
            cuts.append({"src_in": round(a, 4), "src_out": round(b, 4), "at": round(at, 4)})
            at += b - a
        gone += end - start - sum(b - a for a, b in kept)
    return (cuts if gone > 0.05 else []), retakes, unread


def _on_disk(ws: Workspace, parts: list[dict]) -> list[dict]:
    gone = sorted({str(p.get("source")) for p in parts if not p.get("source") or not Path(ws.path(p["source"])).is_file()})
    if gone or not parts:
        raise Refused(fault("file", "edit.trims", "each recording in the film is a file in the Workspace", gone,
                            "Put the recording in the Account folder and give its path from there, such as `inbox/me.mp4`."))
    return [{**p, "source": str(ws.path(p["source"]))} for p in parts]


def _parts_after(parts: list[dict], cuts: list[dict]) -> list[dict]:
    """The recording's parts once `cuts` are taken out of the film that they made."""
    out: list[dict] = []
    at = 0.0
    for cut in cuts:
        for part in parts:
            t0, t1 = float(part["at"]), float(part["at"]) + float(part["duration_s"])
            a, b = max(t0, float(cut["src_in"])), min(t1, float(cut["src_out"]))
            if b - a <= 1e-4:
                continue
            src = float(part["src_in"]) + a - t0
            out.append({**part, "src_in": round(src, 4), "src_out": round(src + b - a, 4),
                        "at": round(at, 4), "duration_s": round(b - a, 4)})
            at += b - a
    return out


def _filmed_at(parts: list[dict], t: float) -> float:
    """The second of the recording that the film shows at `t`."""
    part = next((p for p in parts if t <= float(p["at"]) + float(p["duration_s"])), parts[-1])
    return round(float(part["src_in"]) + t - float(part["at"]), 2)


def _notes(
    ws: Workspace, parts: list[dict], *, tight: bool, words: bool, cuts: list[dict], unread: list[tuple[float, float]], keep_takes: list[float],
) -> list[str]:
    """What the cut could not do as it was asked, in words that say what to do next."""
    out = []
    if unread:
        spans = ", ".join(f"{_filmed_at(parts, a):.1f}-{_filmed_at(parts, b):.1f} s" for a, b in unread)
        out.append(
            f"Somebody speaks at {spans} of the recording, and the transcript has no words there. It stays in the film without "
            "captions. Recognisers skip a last sentence or one of two takes: listen to it, then add its words, or leave it out with `edit.trims`.")
    outside = [t for t in keep_takes if not any(float(p["src_in"]) <= t <= float(p["src_out"]) for p in parts)]
    if outside:
        out.append(f"`keep_takes` names {', '.join(f'{t:g} s' for t in outside)}, which is not in the recording.")
    if tight and not cuts:
        sound = any(timeline._has_sound(ws, p["source"]) for p in parts)
        out.append("`tight_cut` took nothing out: " + (
            "the recording has no sound to find pauses in." if not sound else
            "no pause is longer than `pause_max_s`." if words else
            "without words it finds only silence, and there is none. With music or noise under the voice, give it a "
            "transcript: a `speech` item with this `source`, or `edit.audio.speech_file`."))
    return out


def _takes(retakes: list[dict], parts: list[dict], cuts: list[dict]) -> list[dict]:
    """Each line that was said more than once, with where it is in the film (`at_s`) and its takes, those that are in
    the film and those that are not, at their seconds of the recording."""
    def filmed(take: dict) -> dict:
        return {"filmed_s": _filmed_at(parts, take["at_s"]), "said": take["said"]}

    out = []
    for group in retakes:
        kept = [t for i, t in enumerate(group["takes"]) if i in group["kept"]]
        left = [t for i, t in enumerate(group["takes"]) if i not in group["kept"]]
        if left:
            out.append({"at_s": timeline.map_time_by_cuts(kept[-1]["at_s"], cuts), "kept": [filmed(t) for t in kept], "left_out": [filmed(t) for t in left]})
    return out


def said_again_in_a_voice(retakes: list[dict], cuts: list[dict], seconds: float) -> list[str]:
    """The same for a voice that somebody recorded alone, without a picture."""
    return _said_again(_takes(retakes, [{"src_in": 0.0, "at": 0.0, "duration_s": seconds}], cuts))


def _said_again(takes: list[dict]) -> list[str]:
    """What a person should know about those lines: which take is in the film, what is left out, and how to have it."""
    def short(said: str) -> str:
        return f'"{said[:80]}{"..." if len(said) > 80 else ""}"'

    return [
        f"Said {len(line['kept']) + len(line['left_out'])} times: {short(line['kept'][-1]['said'])}. The film has the take at "
        f"{' and '.join(f'{t['filmed_s']:.2f} s' for t in line['kept'])} of the recording and leaves out "
        f"{', '.join(f'{short(t['said'])} at {t['filmed_s']:.2f} s' for t in line['left_out'])}. Listen to them, or ask the person. "
        f"To have another one, name its second, and to have several, name them all: "
        f"`edit.audio.keep_takes: [{line['left_out'][0]['filmed_s']}]`."
        for line in takes
    ]
