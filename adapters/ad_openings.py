"""New openings for a finished ad: find where its old opening ends, say what each new one draws, and join each to the rest
of the ad, which stays as it is.

A test of ads says something only when the versions differ in one thing. So a new opening has exactly as many frames as the
old one, and every frame and every sound after it stands where it stood. That is measured on each finished file, frame by
frame, and a file in which it is not so is not handed over.

The rest of the ad is encoded once more, together with its new opening. Joining the old bytes to new ones would keep them to
the bit, but it makes a file whose two halves were written with different settings, and phones stumble over those."""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path

import cv2
import numpy as np

from adapters import ad_parts, audio, captions, change_clip, face, given
from adapters.ad_words import in_words, topics

Unusable = given.Unusable
MADE = "opening"
SLOW = True                    # an ad of a minute is looked at and written several times here, so it is done beside the call
MOST = 5                       # openings under one yes
SHEET = 24                     # shots of the ad that the sheet shows. The opening and what it leads to are among the first
LETTERS = 2000                 # the longest request that the film model takes
SHORTEST_S, LONGEST_S = 1.0, 8.0   # of an opening
USUAL_S = 3.0                  # where an opening ends when nobody says it and the ad has no cut near there
NEAR_S, SAME_S = 0.35, 0.07    # a cut that is as near as the first to the second that was named is told, and only one as near as the second is taken in its place
CLIP_S = 4                     # the shortest clip that the model makes
SPARE_S = 0.5                  # so much of a clip is there beside what is needed, so that a still beginning can be left out
CLAIMS = ("health", "savings", "a superlative", "ratings", "delivery", "a promise")   # what an ad has to be able to prove
CLIPS = {"minimax-h3": "clip", "seedance-2.6": "careful"}   # the step in which each model makes its clips
RESOLUTION = {"minimax-h3": "768P", "seedance-2.6": "720p"}   # in the look, larger ones could not be told from these once they had the size of a finished ad
PEOPLE = "When a person is in the picture, their whole head is in it, with a little room above, and never a face that is cut off. A shot of hands alone shows no face at all."
CROSSES_DB, ALIKE = -42.0, 0.83    # a sound louder than the first on both sides of a cut, and as alike as the second, runs through it
SAME_DB = 38.0                 # how near every frame after the opening has to come to the original's. Above it no eye sees a difference
SOUND_DB = 8.0                 # and how far below the sound of the ad the error of its second encoding has to lie. Music had 34 to 46, pure noise 11, and another sound has none
RIGHTS = "Do you have the rights to show this person in new pictures?"
AGAIN = "Give them as one sentence for each opening, with a slash and a space on both sides between two."


# --- what is asked for ---------------------------------------------------------------------------------

def _wishes(options: dict) -> list[dict]:
    """The new openings as they were asked for: what is seen in each, and which words stand on it."""
    shots, words = ad_parts.listed(options.get("shots")), ad_parts.listed(options.get("words"))
    if len(shots) > MOST:
        raise Unusable(f"one call makes at most {MOST} openings", "Make the others in a second call.", field="shots")
    for n, shot in enumerate(shots, 1):
        if not 6 <= len(shot.split()) <= 90:
            raise Unusable(f"opening {n} says in one or two whole sentences what happens", "Say who or what is seen, what happens in the first second, and where. " + AGAIN, field="shots")
        if found := ad_parts.drawn_claim(shot):
            raise Unusable(f"opening {n} would draw writing or a claim (“{found}”)", "Say only what happens. Words on the picture go into --words.", field="shots")
    if len({ad_parts.slug(shot, 40) for shot in shots}) < len(shots):
        raise Unusable("two of the openings are the same", "Give each its own idea.", field="shots")
    if words and len(words) != len(shots):
        raise Unusable(f"there are {len(shots)} openings and {len(words)} lines of words", "Give one line for each opening, and a - for one without words.", field="words")
    ends = ad_parts.listed(options.get("promise"))
    if shots and (len(ends) not in (1, len(shots)) or any(len(one.split()) < 3 for one in ends)):
        raise Unusable("nobody said how the product has to be at the end of an opening", "Give in --promise what the ad says that the product does, as a camera sees it when the opening ends, such as \"the cloth is dry and the water has run off it\". "
                       "One sentence for all openings, or one for each with slashes between them.", field="promise")
    lines = ["" if line in ("-", "") else line for line in words] or [""] * len(shots)
    return [{"shot": shot, "words": line, "end": ends[n] if len(ends) > 1 else ends[0]} for n, (shot, line) in enumerate(zip(shots, lines))]


def _second(told: object) -> float | None:
    """A second as somebody writes it: 3, 3.0, "3,0" and "3s" are the same."""
    told = str(told or "").strip().rstrip("s").strip().replace(",", ".")
    try:
        return float(told) if told else None
    except ValueError:
        raise Unusable("--until is a number of seconds", "Say where the old opening ends, such as 2.4.", field="until") from None


def _until(options: dict, facts: dict, cuts: list[float]) -> tuple[int, bool]:
    """The first frame that stays, and whether the ad has a cut there. The second that was named counts as it is, because words
    of the old opening can stand on for a moment after the cut."""
    rate, asked = facts["fps"], _second(options.get("until"))
    last = min(LONGEST_S, facts["seconds"] - 1.0)
    if asked is not None and not SHORTEST_S <= asked <= last:
        raise Unusable(f"an opening of this ad ends between second {SHORTEST_S:g} and {last:.1f}", "Name a second in between.", field="until")
    if last < SHORTEST_S:
        raise Unusable("the ad is too short to have an opening and a rest", f"Give an ad of at least {SHORTEST_S + 1:g} seconds.")
    usable = [at for at in cuts if SHORTEST_S <= at <= last]
    wanted = asked if asked is not None else next((at for at in usable if at >= 1.5), usable[0] if usable else min(USUAL_S, last))
    near = min(usable, key=lambda at: abs(at - wanted), default=None)
    at_cut = near is not None and abs(near - wanted) <= SAME_S
    return round((near if at_cut else wanted) * rate), at_cut


def _shown_people(pictures: list[np.ndarray]) -> bool:
    return any(one["h"] >= 0.022 * picture.shape[0] for picture in pictures for one in face.detect_face_boxes(picture, score_threshold=0.86)) if face.available() else False


def _references(path: Path, facts: dict, options: dict, first: int, cuts: list[float]) -> list[float]:
    """The seconds of the two frames that show the model how this ad looks: the ones that were named, or the sharpest frames
    of the two longest shots after the opening."""
    if told := (options.get("frames") or "").strip():
        named = [float(one) for one in re.findall(r"\d+(?:\.\d+)?", told)]
        if not 1 <= len(named) <= 3 or any(not 0 <= at < facts["seconds"] for at in named):
            raise Unusable("--frames names one to three seconds of the ad", "Such as \"3.2, 8.5\": take frames that show the product whole, and the place.", field="frames")
        return named
    edges = [first / facts["fps"], *(at for at in cuts if at > first / facts["fps"] + 0.05), facts["seconds"]]
    parts = sorted(zip(edges, edges[1:]), key=lambda one: one[0] - one[1])[:2]
    found = []
    for start, stop in sorted(parts):
        tries = [start + (stop - start) * share for share in (0.25, 0.5, 0.75)]
        found.append(max(tries, key=lambda at: float(cv2.Laplacian(cv2.cvtColor(ad_parts.still(path, facts, at, 640), cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())))
    return [round(at, 2) for at in found]


# --- before the price ------------------------------------------------------------------------------------

def _through(heard: np.ndarray, at: int) -> bool:
    """Whether one sound runs through this place, such as music or a voice: it is about as loud and has the same tones on both
    sides, in the half second or in the second beside it."""
    bands, likeness = np.geomspace(80, 8000, 25), []
    for size in (audio.SR // 2, audio.SR):
        parts = [heard[:, max(0, at - size):at].mean(0), heard[:, at:at + size].mean(0)]
        if min(part.size for part in parts) < audio.SR // 4:
            return False
        levels = [10 * math.log10(float((part ** 2).mean()) + 1e-12) for part in parts]
        if min(levels) < CROSSES_DB or abs(levels[0] - levels[1]) > 10:
            continue
        tones = []
        for part in parts:
            power, scale = np.abs(np.fft.rfft(part * np.hanning(part.size))) ** 2, np.fft.rfftfreq(part.size, 1 / audio.SR)
            tones.append(np.sqrt(np.array([power[(scale >= a) & (scale < b)].sum() for a, b in zip(bands, bands[1:])])))
        likeness.append(float((tones[0] * tones[1]).sum() / (np.linalg.norm(tones[0]) * np.linalg.norm(tones[1]) + 1e-12)))
    return max(likeness, default=0.0) >= ALIKE


def settled(blob: bytes, options: dict, takes: dict | None = None) -> dict:
    """What a call pays for, in one spelling. The words are drawn here, so other words are no other request."""
    return {"shots": [f"{one['shot'].strip(' .')}. {one['end'].strip(' .')}" for one in _wishes(options)], "model": options["model"], "until": _second(options.get("until")), "frames": [float(one) for one in re.findall(r"\d+(?:\.\d+)?", options.get("frames") or "")]}


def _length(opening: float) -> int:
    return max(CLIP_S, math.ceil(opening + SPARE_S - 1e-6))


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The ad, where its opening ends, and what each new one will be."""
    wishes = _wishes(options)
    with tempfile.TemporaryDirectory(prefix="openclips-openings-") as folder:
        path = Path(folder) / "ad.mp4"
        facts = ad_parts.film(blob, path)
        cuts = ad_parts.cuts(path, facts)
        first, at_cut = _until(options, facts, cuts)
        until, width, height = first / facts["fps"], *ad_parts.size_of(facts)
        ats = _references(path, facts, options, first, cuts)
        seen, sounds = [ad_parts.still(path, facts, at) for at in ats], ad_parts.tracks(path)
        heard = ad_parts.sound(path) if facts["sound"] else None
        through = _through(heard, round(until * audio.SR)) if heard is not None else False
        pauses = ad_parts.pauses(heard, LONGEST_S) if heard is not None else []
        edges = [0.0, *cuts, facts["seconds"]]
        overview, joint = ad_parts.sheet(path, facts, list(zip(edges, edges[1:]))[:SHEET]), _joint(path, facts, first)
    _places(options, max(1, len(wishes)))
    keeps = facts["sound"] and (options["sound"] == "keep" or options["sound"] == "auto" and through)
    warnings, shown = [], []
    for n, one in enumerate(wishes, 1):
        if one["words"]:
            if missing := captions.lacks(one["words"]):
                raise Unusable(f"these letters cannot be drawn: {missing[:12]}", "The film can show Latin, Cyrillic and Greek letters.", field="words")
            if ad_parts.reading(one["words"]) > until + 0.35 or ad_parts.line(one["words"], width, height) is None:
                raise Unusable(f"“{one['words']}” cannot be read in the {until:.1f} seconds of the opening", f"Take at most {max(2, int((until - 0.05) * 3.4))} short words.", field="words")
            if found := [name for name in topics(one["words"]) if name in CLAIMS] + (["a number"] if re.search(r"\d", one["words"]) else []):
                warnings.append(f"“{one['words']}” speaks of {in_words(list(dict.fromkeys(found)))}. This command does not read what the ad says, so make sure that it is true.")
        shown.append(f"Opening {n}: {one['shot'].rstrip('.')}. At its end: {one['end'].rstrip('.')}. " + (f"On it: “{one['words']}”" if one["words"] else "No words on it."))
    people = _shown_people(seen)
    if people and wishes:
        said = ad_parts.plain(options.get("rights"))
        if not said or change_clip._yes_to(said) is not True:
            raise Unusable("a person is seen in the frames of the ad that go to the model, and the new openings would show them in pictures that were never filmed",
                           "Ask the person who gives the ad, and give their words in --rights. Or name other seconds in --frames, in which no face is seen.", field="rights", ask=RIGHTS)
    if not at_cut:
        near = min(cuts, key=lambda at: abs(at - until), default=None)
        warnings.append(f"The opening ends {abs(near - until):.2f} seconds {'after' if near < until else 'before'} the ad's cut at {near:.2f}. That is right only when words of the old opening stand on until then." if near is not None and abs(near - until) <= NEAR_S else
                        f"The ad has no cut at second {until:.2f}, so the new opening ends in the middle of a shot. " + (f"Its cuts are at {', '.join(f'{at:.2f}' for at in cuts[:6])}." if cuts else "It has no cut at all."))
    if facts["sound"]:
        warnings.append(f"The ad's own sound goes on under the new openings, with the sound of the new pictures quietly under it, and the noises of the old pictures stay in it, because {'you chose it' if options['sound'] == 'keep' else 'it runs through the cut'}. When somebody speaks in the first {until:.1f} seconds, their old words stay: then take --sound new." if keeps
                        else f"The first {until:.1f} seconds get the sound of the new picture, without a voice" + (". The ad's sound starts hard after that, because it runs through the cut: listen to it." if through else "."))
    if sounds["tracks"] > 1:
        warnings.append(f"The ad has {sounds['tracks']} sound tracks. The versions get the first one only.")
    kept = facts["frames"] - first
    shown = [*shown, f"The first {until:.2f} seconds are new. The {kept} frames after that stay as they are and where they are, so each version is {facts['seconds']:.1f} seconds long, like the ad."]
    plan = {"found": {"seconds": facts["seconds"], "size": [width, height], "fps": facts["fps"], "cuts": cuts, "pauses": pauses, "sound_runs_through": through, "faces": people},
            "opening": {"until": round(until, 3), "at_cut": at_cut, "sound": "none" if not facts["sound"] else "the ad's own" if keeps else "of the new picture"}, "frames": ats,
            "openings": [{"name": _name(n, one, options), **one} for n, one in enumerate(wishes, 1)]}
    if not wishes:
        plan["better"] = (f"Open sheet.jpg: a row for each shot of the ad{f', of which it shows the first {SHEET}' if len(cuts) >= SHEET else ''}. The opening ends at second {until:.2f} now. Open end-of-opening.jpg: the frames on its left are replaced, and the ones on its right stay. If words of the old opening are still on the right, name a later second in --until. Then write --shots and --words, one opening each. " + AGAIN)
    out = {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "ad", "gives": ("mp4",), "warnings": warnings, "shown": shown, "plan": plan,
            "files": {f"frame{n}.png": ad_parts.png(one) for n, one in enumerate(seen, 1)}, "looks": {"sheet.jpg": overview, "end-of-opening.jpg": joint},
            "facts": {"wishes": wishes, "shape": ad_parts.shape(width, height), "seconds": _length(until), "until": until, "references": len(seen)},
            "knows": {"first": first, "keeps": keeps, "wishes": wishes},
            **({} if wishes else {"idea": {"why": plan["better"], "with": {"shots": "<what happens in opening 1> / <in opening 2> / <in opening 3>", "promise": "<how the product is at the end, as the ad says it>", "words": "<words on 1> / <on 2> / -"}}})}
    for n in range(1, len(wishes) + 1):
        if (many := len(request(f"{CLIPS[options['model']]}-{n}", out, options)["prompt"])) > LETTERS:
            raise Unusable(f"what opening {n} asks for is {many - LETTERS} letters too long", "Say it in fewer words, in --shots or in --promise.", field="shots")
    return out


def _promises(wishes: list[dict], options: dict) -> list[tuple[str, str]]:
    """What each opening has to show at its end, each promise once with the openings that it belongs to."""
    ends = dict.fromkeys(one["end"] for one in wishes)
    return [(end, "every opening" if len(ends) == 1 else in_words([_name(n, one, options) for n, one in enumerate(wishes, 1) if one["end"] == end])) for end in ends]


def _joint(path: Path, facts: dict, first: int) -> bytes:
    """The last three frames that are replaced and the first six that stay, next to each other."""
    row = [ad_parts.still(path, facts, n / facts["fps"], 560) for n in range(max(0, first - 3), min(facts["frames"], first + 6))]
    gap = np.full((row[0].shape[0], 36, 3), 255, np.uint8)
    cut = min(3, first)
    return cv2.imencode(".jpg", np.hstack([*row[:cut], gap, *row[cut:]]), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def _places(options: dict, count: int) -> list[str]:
    """Where the words of each opening stand: one place for all, or one for each."""
    named = [one.casefold() for one in ad_parts.listed(options.get("place"))] or ["auto"]
    if len(named) not in (1, count) or set(named) - {"auto", "high", "low", "left", "right"}:
        raise Unusable("--place is auto, high, low, left or right, once for all openings or once for each with slashes between them", "Such as \"auto / low\".", field="place")
    return named * count if len(named) == 1 else named


def _name(n: int, wish: dict, options: dict) -> str:
    start = options.get("number") or "1"
    return f"hook-{int(start) + n - 1:02d}-{ad_parts.slug(wish['words']) or ad_parts.slug(wish['shot'], 4)}"


# --- the paid steps ----------------------------------------------------------------------------------------

def request(step: str, taken: dict, options: dict) -> dict | None:
    """What a paid step asks for: the first frame of an opening, or the clip that starts on it. None for one that is not needed."""
    kind, n = step.rsplit("-", 1)
    facts, n = taken["facts"], int(n)
    if n > len(facts["wishes"]) or kind != "frame" and kind != CLIPS[options["model"]]:
        return None
    shot, end, until = facts["wishes"][n - 1]["shot"].rstrip("."), facts["wishes"][n - 1]["end"].rstrip("."), facts["until"]
    middle = "" if facts["shape"] in ("9:16", "16:9") else " Everything that matters stands well inside the picture, because a little of its edges is cut off."
    if kind == "frame":
        wrong = f" This picture was drawn once before and was wrong: {taken['again'].strip().rstrip('.')}. This time that is right." if taken.get("again") else ""
        return {"prompt": f"{'These are frames' if facts['references'] > 1 else 'This is a frame'} of a finished ad. Draw the very first frame of a new opening shot for it, as if the same people had filmed it on the same day: the same "
                f"product in every detail, the same place, the same light, the same colors. If a person is part of the new shot and is seen in the frames, it is the same person. The new shot shows this: {shot}. "
                "This is an instant in the middle of the movement: what moves is already on its way, in the air or under the fingers, with the light blur of a real film still, and the decisive thing is only a moment away. Nobody poses and nothing waits. The composition is another one than in the frames, "
                "and it reads at a glance on a phone. " + ad_parts.ROOM + PEOPLE + " The product keeps its shape, its parts, its colors and every word that is printed on it, and it gets nothing that it does not have. Words, captions, logos or buttons that were laid over "
                f"the frames afterwards are not part of the scene and are left out. An honest film still with natural skin and real materials, no gloss and no effects. No other text anywhere.{middle}{wrong}",
                "shape": facts["shape"], "pictures": [{"input": f"frame{k}.png"} for k in range(1, facts["references"] + 1)]}
    return {"prompt": f"One continuous shot with no cut. It starts in the middle of the action, from the very first frame: {shot}. It is fast and real, and by second {max(0.8, until * 0.6):.1f} the decisive thing has happened. "
            f"This is how it has to end, because it is what the ad says about the product: by second {max(1.0, until - 0.4):.1f}, {end}. The product never does the opposite of that, not even for a moment. "
            "The camera stays calm. Everything behaves as it does in life: things have weight, bread breaks and does not stretch, nothing floats, melts, grows, appears or vanishes, and a hand that holds something goes on holding it. The product and every person stay exactly as they are in the first frame: same shape, same parts, same proportions, same colors, same surface, same face, same clothes. Nothing is added to the product. "
            "No new text, no logo, no cut. Sound: only what is seen, recorded close. No music, no voice, no speech.",
            "shape": facts["shape"], "seconds": facts["seconds"], "resolution": RESOLUTION[options["model"]], "audio_mode": "native", "frame": {"from": f"frame-{n}"}}


def compare(step: str, taken: dict, blob: bytes, options: dict) -> dict:
    """What the agent looks at on the first frame of an opening before its clip is paid."""
    n = int(step.rsplit("-", 1)[1])
    picture = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR)
    doubt = f"The first frame of opening {n} cannot be opened as a picture." if picture is None else f"On the first frame of opening {n} a head runs out of the picture {side}." if (side := ad_parts.cut_head(picture)) else None
    return {"ask": f"Opening {n} is to show: “{taken['facts']['wishes'][n - 1]['shot'].rstrip('.')}.” Compare its frame with the frames of the ad: the product with all its parts and every word on it, how many pieces there are, the hands, whether what "
            "moves is already moving, and whether the decisive thing is still to come. If nobody has started, the first second of the ad stands still. If it has happened already, nothing will happen.", "beside": list(taken["files"]), "doubt": doubt}


# --- the finished files ------------------------------------------------------------------------------------------

def finish(source: bytes, answer: dict, options: dict, ending: str) -> dict:
    """The ad once for each new opening, with what was measured on each, and a plan for the test."""
    first, wishes = int(options["first"]), options["wishes"]
    with tempfile.TemporaryDirectory(prefix="openclips-openings-") as name:
        folder = Path(name)
        old = folder / "ad.mp4"
        facts = ad_parts.film(source, old)
        heard = ad_parts.sound(old) if facts["sound"] else None
        if heard is not None:   # a sound can end before its picture
            heard = ad_parts.fitted(heard, max(heard.shape[1], round(facts["seconds"] * audio.SR)))
        made, measured, warnings, said = [], [], [], []
        places = _places(options, len(wishes))
        for n, wish in enumerate(wishes, 1):
            clip = folder / f"clip{n}.mp4"
            clip.write_bytes(answer[f"{CLIPS[options['model']]}-{n}"])
            out, told = _joined(old, facts, heard, clip, first, wish["words"], places[n - 1], options["keeps"], folder)
            called = _name(n, wish, options)
            made.append({"suffix": called, "ending": ending, "blob": out.read_bytes()})
            measured.append({"name": called, **told})
            if not told["words_clear"]:
                warnings.append(f"The words of {called} stand near a face, because no other place was free. Look at them.")
            if not told["moves_at_once"]:
                warnings.append(f"In {called} hardly anything moves in the first half second, and that is when somebody scrolls on. Do not use it as a hook before you have looked at it. A new take with another movement is one new call with that shot alone.")
            if told["words_on"]:
                warnings.append(f"The words of {called} lie on something in the picture. Look at them, and try --place high or low. It costs nothing.")
            if told.get("quieter_db", 0) >= 12:
                warnings.append(f"The opening of {called} is {told['quieter_db']:.0f} dB quieter than what follows. Whoever listens hears a hole and then a jump. Take --sound keep if the old sound fits, or lay a voice or music under it where you publish it.")
            if told["head_cut"]:
                warnings.append(f"In {called} a head runs out of the picture {told['head_cut']}. Look whether it can stay like that.")
            if told["cut_inside"]:
                warnings.append(f"The opening of {called} has a cut that nobody asked for, at second {told['cut_inside']}. Look at it.")
        rest = f"{facts['frames'] - first} frames"
        said.append(f"{len(made)} version{'s' if len(made) > 1 else ''} of {facts['seconds']:.1f} seconds, {ad_parts.size_of(facts)[0]} x {ad_parts.size_of(facts)[1]}. Only the first {first / facts['fps']:.2f} seconds differ.")
        if late := [f"{one['left_out_s']:.1f} seconds of {one['name']}" for one in measured if one["left_out_s"] >= 0.2]:
            said.append(f"Nothing moved at first in what the service made, so {in_words(late)} were left out.")
        said.append(f"The {rest} after that were compared with the original one by one: none is missing, doubled or moved, and the weakest is {min(one['weakest_frame_db'] for one in measured):.0f} dB from its original, which nobody sees." +
                    ("" if heard is None else " The sound after the opening starts and ends at the same moment and is the same."))
        return {"files": [*made, {"suffix": f"test-plan-{ad_parts.slug(wishes[0]['words']) or ad_parts.slug(wishes[0]['shot'], 4)}", "ending": "md", "blob": _plan_of(measured, wishes, facts, first).encode()}], "said": said, "older": True, "measured": {"until": round(first / facts["fps"], 3), "kept_frames": facts["frames"] - first, "versions": measured},
                "warnings": [*(f"It has to end like this: {end.rstrip('.')}. Look at the last half second of {of}, before second {first / facts['fps']:.1f}. If it shows the opposite, do not publish that opening." + (
                                 " A new take with --model seedance-2.6 is more careful with this, at its own price." if options["model"] != "seedance-2.6" else "")
                                 for end, of in _promises(wishes, options)), *warnings, "Watch each one with sound up to the second after the cut, and look at the hands and feet of everybody who moves. Nobody has listened to it."],
                "also": [{"what": "Other words on the same openings", "options": {"words": " / ".join("<words>" for _ in wishes)}}, {"what": "The words in another place, high or low", "options": {"place": "low"}}]}


def _joined(old: Path, facts: dict, heard: np.ndarray | None, clip: Path, first: int, words: str, where: str, keeps: bool, folder: Path) -> tuple[Path, dict]:
    """One new opening and the rest of the ad, as one film, with what was measured on it."""
    size, rate = ad_parts.size_of(facts), ad_parts.rate(facts["fps"])
    new = given.measured(clip)
    if new["seconds"] < first / facts["fps"] - 0.05:
        raise Unusable(f"the service sent a clip of {new['seconds']:.1f} seconds, shorter than the opening", "Report this fault. The paid file is kept.")
    late = ad_parts.begins(clip, first / facts["fps"])

    def shots(how: tuple[int, int]):   # read anew each time, because a few seconds of a large film fill the memory
        last, n = None, 0
        for last in ad_parts.frames(clip, how, fps=rate, start=round(late * facts["fps"]), count=first):
            yield last
            n += 1
        for _ in range(first - n if last is not None else 0):
            yield last
    looks = list(shots((round(ad_parts.SEEN * size[0] / max(size)), round(ad_parts.SEEN * size[1] / max(size)))))
    small = looks[::3]
    block, spot = ad_parts.set_line(words, small, *size, where) if words else (None, None)

    def drawn():
        for one in shots(size):
            if block is None:
                yield one
                continue
            frame = one.copy()
            ad_parts.lay(frame, block, spot, 1.0)
            yield frame

    opening, picture, out = folder / "opening.mp4", folder / "picture.mp4", folder / "out.mp4"
    ad_parts.write(opening, drawn(), size, rate, facts["matrix"], lossless=True)
    comes = (facts["stored"]["height"], facts["stored"]["width"]) if facts["turned"] else (facts["stored"]["width"], facts["stored"]["height"])
    whole = "" if comes == size else f"scale={size[0]}:{size[1]}:flags=lanczos,"
    for quality in (13, 9, 5):   # a restless picture needs more room to come out the same
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(opening), "-i", str(old), "-filter_complex",
                           f"[0:v]setpts=N/({rate})/TB,setsar=1[a];[1:V:0]trim=start_frame={first},{whole}format=yuv420p,setpts=N/({rate})/TB,setsar=1[b];[a][b]concat=n=2:v=1:a=0,fps={rate}[v]", "-map", "[v]",
                           *ad_parts.tags(facts["matrix"]), "-c:v", "libx264", "-preset", "medium", "-crf", str(quality), "-pix_fmt", "yuv420p", "-force_key_frames", f"expr:eq(n,{first})", "-an", str(picture)])
        same = _same(old, picture, first, whole)
        if len(same) == facts["frames"] - first and min(same) >= SAME_DB:
            break
    if len(same) != facts["frames"] - first or min(same) < SAME_DB:
        raise RuntimeError(f"the rest of the ad did not stay the same: {len(same)} of {facts['frames'] - first} frames, the weakest at {min(same, default=0):.1f} dB")
    told = {"weakest_frame_db": round(min(same), 1), "compared_frames": len(same)}
    if heard is not None:
        at = round(first / facts["fps"] * audio.SR)
        sound = heard.copy()
        sound[:, :at] = _opening_sound(heard, ad_parts.sound(clip)[:, round(late * audio.SR):] if new["sound"] else None, at, keeps, folder)
        wav = folder / "sound.wav"
        audio.write_wav(wav, sound)
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(picture), "-i", str(wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", *(["-af", "pan=mono|c0=0.5*c0+0.5*c1"] if ad_parts.tracks(old)["channels"] == 1 else []), "-map_metadata", "-1", "-movflags", "+faststart", str(out)])
        told |= _same_sound(heard, ad_parts.sound(out), at)
        first_, then = (float(10 * np.log10((part.mean(axis=0) ** 2).mean() + 1e-9)) if part.shape[1] else -90.0 for part in (sound[:, audio.SR // 2:at], heard[:, at:at + 3 * audio.SR]))
        told["quieter_db"] = round(max(0.0, then - first_), 1)
    else:
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(picture), "-c", "copy", "-map_metadata", "-1", "-movflags", "+faststart", str(out)])
    now = given.measured(out)
    if now["frames"] != facts["frames"]:
        raise RuntimeError(f"the finished ad has {now['frames']} frames, and the original {facts['frames']}")
    heads = [ad_parts.cut_head(one) for one in small[::4]]
    inside = [at for at in ad_parts.cuts(opening, given.measured(opening)) if at < first / facts["fps"] - 0.1]
    return out, {**told, "left_out_s": round(late, 2), "seconds": now["seconds"], "frames": now["frames"], "words_at": [spot["top"], spot["top"] + block["high"]] if block else None, "words_clear": spot["clear"] if spot else True,
                 "letters_px": block["smallest"] if block else None, "words_on": bool(spot and spot["on"]), "moves_at_once": ad_parts.stirs(looks, facts["fps"]),
                 "head_cut": next((one for one in heads if one), None) if sum(map(bool, heads)) > len(heads) / 3 else None, "cut_inside": inside[0] if inside else None}


def _opening_sound(heard: np.ndarray, own: np.ndarray | None, at: int, keeps: bool, folder: Path) -> np.ndarray:
    """The sound of a new opening: the clip's own at the loudness of the ad, or the ad's with the clip's quietly under it."""
    own = ad_parts.fade_out(ad_parts.fitted(own, at)) if own is not None else np.zeros((2, at))
    loud, wanted = ad_parts.loudness(own, folder), ad_parts.loudness(heard, folder)
    gain = audio.db2lin(max(-24.0, min(9.0, wanted - loud - (7.0 if keeps else 0.0)))) if loud is not None and wanted is not None else 1.0
    out = own * gain
    if keeps:
        return heard[:, :at] + out * _room(heard[:, :at], out)
    peak = float(np.abs(out).max(initial=0.0))
    return out * min(1.0, 0.94 / peak) if peak > 0.94 else out


def _room(under: np.ndarray, over: np.ndarray, top: float = 0.89) -> np.ndarray:
    """How much of a second sound fits on the first at each moment, so that the two together are never cut off at the top.
    It gives way for a few hundredths of a second, and the first sound stays as it is."""
    fits = np.clip((top - np.abs(under)) / np.maximum(np.abs(over), 1e-9), 0.0, 1.0).min(0)
    step = audio.SR // 100
    least = np.pad(np.array([fits[n:n + step].min() for n in range(0, len(fits), step)]), 1, mode="edge")
    least = np.minimum(np.minimum(least[:-2], least[1:-1]), least[2:])
    return np.interp(np.arange(len(fits)), np.arange(len(least)) * step + step / 2, least)


def _same(old: Path, new: Path, first: int, whole: str) -> list[float]:
    """How near each frame after the opening comes to the original's, in dB of lightness, in order."""
    with tempfile.TemporaryDirectory(prefix="openclips-same-") as folder:
        log = Path(folder) / "psnr.txt"
        audio._run_ffmpeg(["-v", "error", "-i", str(old), "-i", str(new), "-filter_complex",
                           f"[0:V:0]trim=start_frame={first},{whole}format=yuv420p,setpts=N/25/TB,setsar=1[a];[1:v]trim=start_frame={first},setpts=N/25/TB,setsar=1[b];[a][b]psnr=stats_file='{log}':shortest=1", "-f", "null", "-"])
        return [99.0 if found == "inf" else float(found) for found in re.findall(r"psnr_y:(\S+)", log.read_text())]


def _same_sound(before: np.ndarray, now: np.ndarray, at: int) -> dict:
    """Whether the sound after the opening is the ad's own, at the same moment. The first hundredth of a second takes the end
    of the opening with it, as every sound in an MP4 does."""
    start = at + audio.SR // 50
    count = min(before.shape[1], now.shape[1]) - start
    one, two = before[:, start:start + count].mean(0), now[:, start:start + count].mean(0)
    power = float((one ** 2).mean())
    if count < audio.SR // 10 or power < 1e-8:   # nothing is heard there
        return {"sound_moved_ms": 0.0, "sound_error_db": None}
    size = 1 << (2 * min(count, 20 * audio.SR) - 1).bit_length()
    part = slice(0, min(count, 20 * audio.SR))
    close = np.fft.irfft(np.fft.rfft(two[part], size) * np.conj(np.fft.rfft(one[part], size)), size)
    moved = int(np.argmax(close))
    moved = moved - size if moved > size // 2 else moved
    error = 10 * math.log10(power / (float(((one - two) ** 2).mean()) + 1e-14))
    if abs(moved) > 2 or error < SOUND_DB:
        raise RuntimeError(f"the sound of the ad did not stay the same: it moved by {moved} samples, and its error lies {error:.0f} dB below it")
    return {"sound_moved_ms": round(1000 * moved / audio.SR, 2), "sound_error_db": round(-error, 1)}


def _plan_of(measured: list[dict], wishes: list[dict], facts: dict, first: int) -> str:
    """A page for whoever puts the versions into an ads manager."""
    until = first / facts["fps"]
    rows = [f"| `{one['name']}` | {wish['shot'].rstrip('.')} | {wish['words'] or 'none'} |" for one, wish in zip(measured, wishes)]
    return "\n".join([
        "# Test plan", "",
        f"One thing differs between these versions and your ad: the first {until:.1f} seconds. Everything after that is the same, frame by frame and sound by sound.", "",
        "| Version | What is seen first | Words on it |", "|---|---|---|", "| your ad | as it is | as it is |", *rows, "",
        "1. Run your ad and the versions at the same time, for the same audience and with the same text, link and budget. Anything else that differs spoils the answer.",
        "2. Look at one number first: how many of the people who saw the ad were still there at second three. The opening decides that one. Then look at the cost of a result, because an opening can stop the wrong people.",
        "3. Write down before the start how long the test runs, and do not end it on the first good day.",
        "4. When a version wins, keep its opening and change the next thing, such as the offer or the end.", "",
        "The names stand at the front of each file, so they can be used as the names of the ads.", ""])
