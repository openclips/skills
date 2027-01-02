"""How long each scene of a film lasts when a person made it longer or shorter: `edit.longer`, seconds by the id of a beat.

A scene is what a viewer sees from one beat to the next. More seconds go in at its end, where the voice is quiet, and less
goes out there. Everything after that moves along, by the one map of time that `tight_cut` uses too: the voice, sounds,
captions, music cues and marks. Footage plays on, a scene rests as it ends, and somebody who speaks on camera pauses.

A scene that never cuts can hold several screens, one after the other, and its beat names them with the seconds in which each
is at rest (`screens`). Each is a scene here. It is held at the end of its rest, or its rest passes sooner, and the clock of
the whole scene is bent for that (`clock`, applied by `kit/vendor/timeline.js`), so the scene itself knows nothing of it.

No scene gets shorter than what is said in it, than its words take to read (`seam_gate.read_until`) or than a second. A Plan
that asks for less gets the shortest, with a warning. `laid` tells of each scene (`tl["scenes"]`) where it lies in the film, by
how much it is `longer`, the `least` that this could be, and how long its words take to read (`reads`). The page of the preview
offers just that (`core/changes.py`)."""
from __future__ import annotations

import math

import numpy as np

from adapters import audio, video_engine
from core import files, recording, seam_gate, swaps, timeline
from core.answer import Refused, fault
from core.workspace import Workspace

STEP_S = 0.5         # one press on the page
MOST_S = 5.0         # the most that a scene gets longer
LEAST_S = 1.0        # and the shortest that it gets
AFTER_WORDS_S = 0.2  # what stays of the quiet after the last word
CARD = "end_card"    # the name of the end card among the scenes
_NEAR_S = 0.4        # how far before the end of a scene a quiet moment is looked for
_AFTER_S = 0.12      # and how far after it, when the last word runs on
_TOUCH_S = 0.1
_SOUND_S = 0.15      # a sound that starts so shortly before a cut leads into it


def scenes(tl: dict) -> list[dict]:
    """The scenes of a compiled film in order: `id`, `beats`, `start` and `end`, and `rests` for a screen of a scene that never
    cuts. Beats that are seen together are one. A shot that starts where no beat is on is one too, but for a recording, which runs
    through the whole film."""
    tracks, last = tl.get("tracks") or {}, timeline.talk_end(tl)
    out: list[dict] = []
    for beat in sorted(tracks.get("beats") or (), key=lambda one: (one["start"], -one["end"])):
        start, end = float(beat["start"]), min(last, float(beat["end"]))
        if (under := next((one for one in out if one["start"] - _TOUCH_S < start < one["end"] - _TOUCH_S), None)):
            under["beats"].append(beat["id"])
            if "rests" not in under:
                under["end"] = max(under["end"], end)
        elif beat.get("screens"):     # each goes on until the next one begins, and the last until the scene is over
            since = start
            for screen in beat["screens"]:
                rests = [round(start + s, 3) for s in screen["rests"]]
                out.append({"id": screen["id"], "beats": [beat["id"]], "start": since, "end": end if screen is beat["screens"][-1] else rests[1], "rests": rests})
                since = rests[1]
        elif end - start > _TOUCH_S:
            out.append({"id": beat["id"], "beats": [beat["id"]], "start": start, "end": end})
    words = list(out)
    for shot in tracks.get("visuals") or ():
        start = float(shot["start"])
        if not shot.get("recording") and not any(one["start"] - _TOUCH_S < start < one["end"] - _TOUCH_S for one in words):
            end = min([float(shot["end"]), last, *(one["start"] for one in words if one["start"] > start)])
            if end - start > _TOUCH_S and all(one["id"] != shot["id"] for one in out):
                out.append({"id": shot["id"], "beats": [], "start": start, "end": end})
    out.sort(key=lambda one: one["start"])
    card = tracks.get("end_card") or {}
    if timeline._extends_film(card):
        out.append({"id": CARD, "beats": [CARD], "start": last, "end": float(tl["duration_s"])})
    return [{**one, "start": round(one["start"], 3), "end": round(one["end"], 3)} for one in out]


def laid(ws: Workspace, run_id: str, out_id: str, tl: dict, written: list[str], warnings: list[str]) -> dict:
    """The film with its scenes as long as `edit.longer` says, and what can still be said of each (`tl["scenes"]`)."""
    found, wish = scenes(tl), dict(tl.get("longer") or {})
    if not found or (whole := _whole(tl)):
        warnings += [f"`edit.longer` changed nothing: {whole or 'the film has no scenes'}."] if wish else []
        return tl
    fps, last = int((tl.get("canvas") or {}).get("fps") or timeline.DEFAULT_FPS), timeline.talk_end(tl)
    voice, card, moves = _Voice(ws, tl), dict((tl["tracks"].get("end_card") or {})), []
    beats = {beat["id"]: beat for beat in tl["tracks"].get("beats") or ()}
    bent: dict[str, list[list[float]]] = {}
    for one in found:
        one["reads"] = round(_read_on_screen(ws, beats[one["beats"][0]], one["id"]) if "rests" in one else (
            seam_gate.read_until({**card, "start": last, "end": one["end"]}, ws) if one["id"] == CARD else max([one["start"], *(seam_gate.read_until(beats[name], ws) for name in one["beats"])])) - one["start"], 2)
        room = _room(tl, one, voice, last)
        asked = wish.pop(one["id"], 0.0)
        by = max(0.0 - room, min(MOST_S, asked))
        one.update(longer=by, least=0.0 - room)
        if by != asked:
            warnings.append(f"`edit.longer.{one['id']}`: {asked:+g} s is {'more than a scene gets longer' if asked > by else 'shorter than its words and the voice allow'}, so it is {by:+g} s.")
        if one["id"] == CARD:
            card["duration_s"] = round(float(card.get("duration_s") or 0.0) + by, 3)
        elif by:
            first, end = one.get("rests") or (one["start"], one["end"])
            at, quiet = voice.pause({"start": first, "end": end}, 1 / fps) if by > 0 else (end - 1 / fps, 0.0)
            if "rests" in one:
                at = min(max(at, first), end - 1 / fps)
            at = last if by < 0 and end > last - 1e-3 else round(at * fps) / fps     # the end of the film goes as it is
            if at > one["end"] - 1e-6 and at < last:     # the last word runs on under the next scene: that one comes after it
                tl = _edge(tl, found, one["end"], round(at + 1 / fps, 3))
            by = math.floor(by * fps + 0.5) / fps
            moves.append((at, by, quiet))
            if "rests" in one:
                _bend(bent.setdefault(one["beats"][0], []), beats[one["beats"][0]]["start"], (first, end), at, by)
    warnings += [f"`edit.longer` names `{name}`, and the film has no such scene. There are: {', '.join(one['id'] for one in found)}." for name in wish]
    if card != (tl["tracks"].get("end_card") or {}):
        tl = {**tl, "tracks": {**tl["tracks"], "end_card": card}, "duration_s": round(last + float(card["duration_s"]), 3)}
    if bent:
        tl = {**tl, "tracks": {**tl["tracks"], "beats": [{**beat, "clock": bent[beat["id"]]} if beat["id"] in bent else beat for beat in tl["tracks"]["beats"]]}}
    if moves:
        tl = _moved(ws, run_id, out_id, tl, found, moves, voice, fps, last, written)
        cuts = tl["paced"]
        for one in found:
            one["start"], one["end"] = (timeline.map_time_by_cuts(one[edge], cuts, original_s=last) for edge in ("start", "end"))
            if "rests" in one:
                one["rests"] = [timeline.map_time_by_cuts(s, cuts, original_s=last) for s in one["rests"]]
    if found[-1]["id"] == CARD:
        found[-1]["end"] = round(float(tl["duration_s"]), 3)
    return {**tl, "scenes": found}


def _bend(clock: list[list[float]], start: float, rests: tuple[float, float], at: float, by: float) -> None:
    """The clock of a scene (`[second of the film, second of the scene]`, both from its start) with one screen that is held `at` a
    moment for so many seconds, or whose rest passes in so many less. It never jumps, so what drifts goes on drifting."""
    later = clock[-1][0] - clock[-1][1] if clock else 0.0
    first, last = (at - start, at - start) if by > 0 else (rests[0] - start, rests[1] - start)
    clock += [[round(first + later, 4), round(first, 4)], [round(last + later + by, 4), round(last, 4)]]


def _read_on_screen(ws: Workspace, beat: dict, screen: str) -> float:
    """The seconds in which the words of a screen are read once. What stood on the screen before it was read there."""
    page, shows = swaps.named(ws.path(beat["scene"]).read_text(encoding="utf-8")), [one["shows"] for one in beat["screens"]]
    n = next(n for n, one in enumerate(beat["screens"]) if one["id"] == screen)
    return seam_gate.takes_to_read([page[name][2] for name in shows[n] if name in page and not (n and name in shows[n - 1])])


def _whole(tl: dict) -> str:
    """Why the time of a film cannot be changed at all, or nothing."""
    tracks = tl["tracks"]
    if (tracks.get("audio") or {}).get("mix_file"):
        return "its sound is one finished file (`edit.audio.mix_file`)"
    shown = {media.get("file") if isinstance(media, dict) else media for beat in tracks.get("beats") or () for media in beat.get("media") or ()}
    voice = (tracks.get("audio") or {}).get("voice_file")
    return f"a scene plays `{voice}` itself, whose sound is the voice" if voice in shown else ""


def _edge(tl: dict, found: list[dict], was: float, now: float) -> dict:
    """The film with what starts or ends at one second starting or ending at another one, a few frames away."""
    def moved(row: dict) -> dict:
        row = {**row, **{edge: now for edge in ("start", "end") if abs(float(row[edge]) - was) < 2e-3}}
        return {**row, "duration_s": round(row["end"] - row["start"], 3)} if "duration_s" in row else row
    for one in found:
        one.update(moved(one))
    return {**tl, "tracks": {**tl["tracks"], **{name: [moved(row) for row in tl["tracks"].get(name) or ()] for name in ("beats", "visuals")}}}


class _Voice:
    """What is heard of a voice at each hundredth of a second of the film: from the track of the voice, or from the clips in
    which somebody speaks."""

    def __init__(self, ws: Workspace, tl: dict):
        tracks = tl["tracks"]
        track = (tracks.get("audio") or {}).get("voice_file")
        parts = [(track, 0.0, 0.0, math.inf)] if track else [
            (v["source"], float(v.get("in_s") or 0.0), float(v["start"]), float(v["end"])) for v in tracks.get("visuals") or () if v.get("spoken_part") and not v.get("audio_mute")]
        self.level = np.full(int(float(tl["duration_s"]) / audio.HOP_S) + 1, -180.0)
        self.said = np.zeros(len(self.level), dtype=bool)
        self.unknown = False
        for source, into, start, end in parts:
            if (told := audio.heard(ws.path(source))) is None:
                self.unknown = True     # nobody knows where it speaks, so nothing is taken out
                continue
            a, b, skip = int(start / audio.HOP_S), min(len(self.level), int(min(end, 1e6) / audio.HOP_S)), int(into / audio.HOP_S)
            level, said = (one[skip:skip + b - a] for one in told)
            self.level[a:a + len(level)] = np.maximum(self.level[a:a + len(level)], level)
            self.said[a:a + len(said)] |= said

    def until(self, start: float, end: float) -> float:
        """When the last word between two seconds is over. The start, when there is none."""
        spoken = np.flatnonzero(self.said[int(start / audio.HOP_S):int(end / audio.HOP_S)])
        return start + (int(spoken[-1]) + 1) * audio.HOP_S if len(spoken) else start

    def pause(self, scene: dict, frame: float) -> tuple[float, float]:
        """Where a scene is held: in the quiet that is nearest to its end, just before the next word, and how long it was quiet there
        already. A frame before the end when it can be, and a little after it when the last word runs on."""
        hop = audio.HOP_S
        end = int((scene["end"] - frame) / hop)
        first, last = int(max(scene["start"], scene["end"] - _NEAR_S) / hop), min(len(self.level) - 1, int((scene["end"] + _AFTER_S) / hop))
        quiet = [n for n in range(first, last) if not self.said[n] and not self.said[n + 1]]
        if not quiet:
            return (first + int(np.argmin(self.level[first:last + 1]))) * hop, 0.0
        near = begins = ends = min(quiet, key=lambda n: (abs(n - end), n))
        while begins > first and not self.said[begins - 1]:
            begins -= 1
        while ends < max(near, end) and not self.said[ends + 1]:
            ends += 1
        low = float(self.level[begins:ends + 1].min()) + 15.0     # not in the breath before the next word
        at = max(n for n in range(begins, ends + 1) if self.level[n] <= low)
        return at * hop, (at - begins) * hop


def _room(tl: dict, scene: dict, voice: _Voice, last: float) -> float:
    """How much shorter a scene can be, in whole steps."""
    start, end = scene["start"], scene["end"]
    needs = max(start + scene["reads"], start + LEAST_S)
    if "rests" in scene:     # only from the rest, and never more than half of it: what drifts there would run
        end = scene["rests"][1]
        needs = max(needs, scene["rests"][0] + scene["reads"], sum(scene["rests"]) / 2)
    if scene["id"] != CARD:
        speaks_on = any(_speaks(v) and float(v["start"]) < end - _TOUCH_S and float(v["end"]) > end + _TOUCH_S for v in tl["tracks"].get("visuals") or ()) \
            or bool((tl.get("presenter") or {}).get("source"))
        if (speaks_on or voice.unknown) and end < last - _TOUCH_S:
            return 0.0     # a picture with its sound: nothing goes out of its middle
        needs = max(needs, voice.until(start, end - 0.05) + AFTER_WORDS_S)
    return max(0, math.floor((end - needs + 1e-6) / STEP_S)) * STEP_S


def _speaks(shot: dict) -> bool:
    return bool(shot.get("recording") or shot.get("spoken_part"))


def _moved(ws: Workspace, run_id: str, out_id: str, tl: dict, found: list[dict], moves: list[tuple[float, float, float]], voice: _Voice, fps: int, last: float, written: list[str]) -> dict:
    """The film with these seconds put in (or taken out, below zero) at their moments, on all tracks."""
    cuts, at, since = [], 0.0, 0.0
    for moment, by, _ in moves:
        until = moment + min(0.0, by)
        cuts.append({"src_in": round(since, 4), "src_out": round(until, 4), "at": round(at, 4)})
        at, since = at + until - since + max(0.0, by), moment
    if last - since > 1e-4:
        cuts.append({"src_in": round(since, 4), "src_out": round(last, 4), "at": round(at, 4)})
    folder, tracks = files.edit_folder(ws, run_id), dict(tl["tracks"])
    folder.mkdir(parents=True, exist_ok=True)
    sound, there = dict(tracks.get("audio") or {}), []

    def keep(path) -> str:
        there.append(path)
        if ws.rel(path) not in written:
            written.append(ws.rel(path))
        return ws.rel(path)

    if sound.get("voice_file") and not voice.unknown:
        audio.spread(ws.path(sound["voice_file"]), (track := folder / f"longer-{out_id}.wav"), cuts)
        sound["voice_file"] = keep(track)
        if sound.get("voice_seconds"):
            sound["voice_seconds"] = timeline.map_time_by_cuts(float(sound["voice_seconds"]), cuts, original_s=last)

    def held(source: str, into: float, start: float, end: float, *, heard: bool = False) -> str:
        """A clip in which somebody speaks, with the pauses that fall into it."""
        here = [(round((into + moment - start) * fps), round(by * fps), max(1, round(quiet * fps))) for moment, by, quiet in moves if by > 0 and start < moment < end]
        if not here:
            return source
        clip = ws.path(source)
        made = folder / f"longer-{out_id}-{files.digest([files.sha256(clip), here, fps, heard])[:12]}.mp4"
        if not made.is_file():
            track = made.with_suffix(".wav") if heard and timeline._has_sound(ws, source) else None
            if track:
                marks, spans, gone = [0.0, *(frame / fps for frame, _, _ in here), timeline._media_seconds(ws, source) or 0.0], [], 0.0
                for (a, b), more in zip(zip(marks, marks[1:]), [*(more / fps for _, more, _ in here), 0.0]):
                    spans.append({"src_in": a, "src_out": b, "at": a + gone})
                    gone += more
                audio.spread(clip, track, spans)
            half = made.with_name(f"new-{made.name}")
            try:
                video_engine.hold_in_clip(clip, half, here, fps=fps, frame=(int(tl["canvas"]["width"]), int(tl["canvas"]["height"])), sound=track).replace(made)
            except video_engine.EngineError as err:
                raise Refused(fault("machine", "edit.longer", "a clip in which somebody speaks gets a pause", str(err), err.fix)) from None
            finally:
                if track:
                    track.unlink(missing_ok=True)
        return keep(made)

    tracks["visuals"] = [{**v, "source": held(v["source"], float(v.get("in_s") or 0.0), float(v["start"]), float(v["end"]), heard=bool(v.get("spoken_part")) and not v.get("audio_mute"))}
                         if _speaks(v) and v.get("source") else v for v in tracks.get("visuals") or ()]
    presenter = dict(tl.get("presenter") or {})
    if presenter.get("source"):
        into, was = float(presenter.get("offset_s") or 0.0), presenter["source"]
        presenter.update({key: held(presenter[key], into, 0.0, last) for key in ("source", "matte") if presenter.get(key)})
        if presenter["source"] != was:
            presenter["sha256"] = files.sha256(ws.path(presenter["source"]))
    for old in folder.glob(f"longer-{out_id}-*.mp4"):
        if old not in there:
            old.unlink(missing_ok=True)

    more = round(sum(by for _, by, _ in moves), 3)
    if any("rests" in one for one in found):     # the music of a scene that never cuts was made for its moves, so it waits with them
        sound["music_waits"] = [[at, by] for at, by, _ in moves]
    elif more > 0:
        sound["music_more_s"] = more
    out = timeline.remap_timeline_by_cuts({**tl, "tracks": tracks, "presenter": presenter}, cuts, original_s=last, audio_track=sound)
    if sound.get("sfx"):     # what leads into a cut belongs to the cut, and not to the scene that is held
        def with_the_cut(t: float) -> float:
            cut = next((one["end"] for one in found if 0 < one["end"] - t <= _SOUND_S and t >= one.get("rests", [0.0])[0]), t)     # a sound before the rest belongs to the move that ends there
            return round(timeline.map_time_by_cuts(cut, cuts, original_s=last) - (cut - t), 3)
        out["tracks"]["audio"]["sfx"] = [timeline.moved_sfx(cue, with_the_cut) if isinstance(cue, dict) and cue.get("at") is not None else cue for cue in sound["sfx"]]
    if (heads := tracks.get("caption_region_track")) and heads.get("regions"):     # the captions follow the head, frame by frame
        rows = heads["regions"]
        shown = [timeline.time_before_cuts(n / fps, cuts) for n in range(round(float(out["duration_s"]) * fps))]
        out["tracks"]["caption_region_track"] = {**heads, "regions": [rows[min(len(rows) - 1, round(t * float(heads.get("fps") or fps)))] for t in shown]}
    return {**out, "paced": cuts, "tight_cuts": recording._one_after_the_other(tl["tight_cuts"], cuts) if tl.get("tight_cuts") else cuts}
