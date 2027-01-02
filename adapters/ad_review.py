"""Review one finished ad (`review-an-ad`): what a computer can measure is measured here, a transcript says what the voice says,
and each finding has its second and one repair. Which words promise too much is
not judged here: every line that is spoken or stands on the picture is handed to the agent, and some of them are marked.

What the model says of things that can be measured is left out, because it guessed them wrong in the trials: a caption "at the
edge" that was not, a loudness, a stand of the picture. So is every sentence of it that says how people will react."""
from __future__ import annotations

import functools
import json
import math
import re
import shlex
import shutil
import tempfile
from pathlib import Path

import yaml

from adapters import ad_lines, ad_measure, ad_sheet, caption_words, given, paths
from adapters.given import Unusable

SLOW = True                    # measuring a film takes a while, so it runs beside the call
MADE = "review"                # what the paid part gives
SUFFIX = "review"
LONGEST, SHORTEST = 180.0, 2.0
SHORT_REST = 0.5               # a picture that stands no longer than this right after a gap belongs to the gap
LEFTOVER_S = 0.21              # a picture that is gone sooner is nobody's intention. One that stands a little longer can be, so a person looks
STILLS = 12                    # how many pictures of the film the model looks at. They are chosen here, and only they and the sound leave
MUSIC = 5.0                    # decibels between the voice and what sounds in its gaps, where the end of a word sounds on too. With music
#                                2 decibels under the voice it was 5.1, 6.4 with 6, and 9.4 with 10
LOUD, SOFT, AIM = -9.5, -18.0, -14.0   # LUFS. Between the first two nobody has to do anything
AREAS = ("Opening", "Sound", "Safe zones", "Captions", "Pace", "Ending", "Format")
NETWORKS = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok", "youtube": "YouTube"}
WIDE_TOO = ("facebook",)       # its feed shows a 16:9 film as it is

# The model calls words of the ad a claim that is a risk. That a name has another capital letter somewhere is none, whatever it says.
_RISK = re.compile(r"\bclaims?\b|unsubstantiat|unverif|unauthori[sz]ed|unproven|illegal|prohibit|false advert|decepti|mislead|sham(?:e|ing)|demean|clickbait|conspiracy|predatory|negative body", re.I)
_QUOTE = re.compile(r"[\"“‘]([^\"“”]{3,160}?)[\"”’](?![a-z])|(?<![a-zA-Z])'((?:[^']|'(?=[a-z])){3,160}?)'(?![a-z])")
_FILLERS = {"so", "um", "uh", "ok", "okay", "well", "alright", "pues", "bueno", "eh"}
_GREETS = re.compile(r"^(?:hey|welcome|in this|today|let me|hola|bienvenid|en este|hoy|[cć]ao|zdravo|pozdrav|dobrodo|u ovom|danas)", re.I)


# --- before the price ----------------------------------------------------------------------------------

def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The ad, checked and measured before any price. What was found that way is said with the price and costs nothing."""
    _code(options["language"])
    if not given.is_clip(blob):
        raise Unusable("the file is not a video that can be opened", "Give the finished ad as an MP4 or MOV file. This command does not review pictures.")
    with tempfile.TemporaryDirectory(prefix="openclips-ad-") as folder:
        film = Path(folder) / "film.mp4"
        film.write_bytes(blob)
        facts = given.measured(film)
        if not SHORTEST <= facts["seconds"] <= LONGEST:
            raise Unusable(f"an ad here lasts from {SHORTEST:g} seconds to {LONGEST / 60:g} minutes, and this film has {facts['seconds']:.1f} seconds",
                           "Give the finished ad alone, and not a longer film that it is a part of.")
        codec = (ad_measure.audio._run_ffprobe(["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(film)]).stdout or "").strip().strip(",")
        if min(facts["width"], facts["height"]) < 240:
            raise Unusable(f"the video has {facts['width']} x {facts['height']} pixels, too few to see words on it", "Give a larger copy.")
        seen, heard = ad_measure.picture(film, facts), ad_measure.sound(film, facts)
        if any(b - a > facts["seconds"] - 0.3 for a, b in seen["black"]):
            raise Unusable("the film shows nothing but black", "Check that it is the right file, and that it plays.")
        at = ad_measure.moments(seen, facts["seconds"], STILLS)
        stills = ad_measure.stills(film, facts, at)
    wav = heard.pop("blob") if heard else None
    listens = bool(heard and not heard["mute"])
    known = {"film": {**{name: facts[name] for name in ("width", "height", "seconds", "fps")}, "codec": codec}, "picture": seen, "sound": heard, "looked_at": at}
    found = _measured(known, options["network"])
    first = [f"Measured already, for nothing: {len(found)} thing{'s' * (len(found) != 1)} to repair. " + " ".join(f"{one['says']}" for one in found[:6])] if found else \
        ["Measured already, for nothing: no fault was found in the sound, the picture or the place of the words."]
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip", "gives": ("md",), "beside": ("jpg",),
            "files": {"stills.mp4": stills, **({"sound.wav": wav} if listens else {})}, "facts": {"listens": listens, "seconds": heard["seconds"] if listens else 0.0},
            "warnings": first, "knows": {"known": known}}


def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """What is paid for, in one spelling: `EN` and `en-US` ask for the same as `en`. A language that is no code is refused here."""
    return {"language": _code(options["language"]) or "auto"}


def request(step: str, taken: dict, options: dict) -> dict | None:
    """What each of the two readers is asked. A film that makes no sound needs no transcript."""
    language = _code(options["language"])
    if step == "words":
        if not taken["facts"]["listens"]:
            return None
        return {"prompt": "", "audio": {"input": "sound.wav"}, "seconds": round(taken["facts"]["seconds"], 3), **({"language": language} if language else {})}
    at = taken["knows"]["known"]["looked_at"]
    return {"prompt": "", "video": {"input": "stills.mp4"}, "stills": len(at), "moments": at, **({"language": language} if language else {}),
            **({"words": {"from": "words"}} if taken["facts"]["listens"] else {})}


def _code(language: str) -> str | None:
    if language == "auto":
        return None
    if not re.fullmatch(r"[A-Za-z]{2}(-[A-Za-z]{2,4})?", language):
        raise Unusable("a language is a code of two letters, such as en or es", "Use such a code, or leave `--language` out.", field="language")
    return language[:2].lower()


# --- the sizes of the networks ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=None)
def _sizes(network: str) -> dict:
    return yaml.safe_load((paths.packs_dir() / "sizes" / f"{network}.yaml").read_text(encoding="utf-8"))["sizes"]


def _size(network: str, film: dict) -> tuple[str, dict] | None:
    """The size of a network that has the shape of this film, by its name. With every network at once, the strictest one."""
    for one in (["instagram", "tiktok", "youtube", "facebook"] if network == "all" else [network]):
        fits = [(name, size) for name, size in _sizes(one).items() if name not in ("thumbnail", "photo", "video-4k")
                and abs(math.log(size["px"][0] / size["px"][1]) - math.log(film["width"] / film["height"])) < 0.04]
        fits.sort(key=lambda pair: pair[0] == "story")
        if fits:
            return f"{one}/{fits[0][0]}", fits[0][1]
    return None


def covered(network: str, film: dict) -> dict[str, list[tuple[float, float, float, float]]]:
    """What each network lays over a film of this shape, as shares of the picture: left, top, right, bottom."""
    out = {}
    for one in (NETWORKS if network == "all" else [network]):
        if (size := _size(one, film)) is None:
            continue
        wide, high = size[1]["px"]
        if size[1].get("covered"):
            out[one] = [(b[0] / wide, b[1] / high, b[2] / wide, b[3] / high) for b in (c["box"] for c in size[1]["covered"])]
        elif "visual_stage" in size[1]:   # everything above and below its safe box is under the app's own words
            out[one] = [(0.0, 0.0, 1.0, size[1]["safe"][1] / high), (0.0, size[1]["safe"][3] / high, 1.0, 1.0)]
    return out


# --- what was measured, as findings ----------------------------------------------------------------------

def _at(seconds: float) -> str:
    tenths = round(10 * seconds)
    return f"{tenths // 600}:{tenths % 600 / 10:04.1f}"


def _finding(area: str, at: float | None, says: str, fix: str, *, until: float | None = None, how: str = "measured", **more) -> dict:
    return {"area": area, "at": None if at is None else round(at, 2), "until": None if until is None else round(until, 2), "says": says, "fix": fix, "how": how, **more}


def _measured(known: dict, network: str) -> list[dict]:
    """The findings that need no words and no model."""
    film, seen, heard, out = known["film"], known["picture"], known["sound"], []
    end = film["seconds"]
    lead = next((b for a, b in seen["black"] if a < 0.05 and b >= 0.2), 0.0)
    quiet = (heard or {}).get("starts") or 0.0
    if lead:
        cuts = bool(heard) and not heard["mute"] and quiet < lead - 0.15
        out.append(_finding("Opening", 0.0, f"The ad begins with {lead:.1f} seconds of black.",
                            "Put the first shot over the black, because the sound has begun already." if cuts else "Cut the black off, so that the first shot is the first frame.",
                            until=lead, kind="black_start", **({} if cuts else {"mend": {"from": lead}})))
    if heard and not heard["mute"] and quiet >= lead + 0.8:
        out.append(_finding("Opening", 0.0, f"Nothing is heard for the first {quiet:.1f} seconds.", "Let the voice or the music start with the first frame.", until=quiet, kind="silent_start"))
    stands = [span for span in seen["still"] if span[0] >= lead + 0.2 and span[1] <= end - 0.3 and span[1] - span[0] >= 2.0]
    if len(stands) > 2:
        a, b = max(stands, key=lambda span: span[1] - span[0])
        out.append(_finding("Pace", a, f"Several parts of the ad hardly move, such as from {_at(a)} to {_at(b)}. Words that change on them are not counted.",
                            "Let something move in them, such as a slow push toward the product, or show each for a shorter time.", until=b, kind="still"))
    for a, b in seen["still"]:
        if len(stands) > 2 and [a, b] in stands:
            continue
        last = b > end - 0.3
        if last and a < lead + 0.2 and not any(cut > lead + 0.1 for cut in seen["cuts"]):
            out.append(_finding("Pace", a, "Hardly anything moves in the whole ad.", "Let something move: a slow push toward the product, or a second shot.", until=b, kind="one_picture"))
        elif a < lead + 0.2 and b - a >= 1.2:
            out.append(_finding("Opening", a, f"The first shot hardly moves until {_at(b)}.", "Start later in the shot, where something moves already." if not last and not any(abs(cut - b) < 0.1 for cut in seen["cuts"]) else "Let something move in it, or show it for a shorter time.", until=b, kind="still_start"))
        elif b - a >= (5.0 if last else 2.0):
            out.append(_finding("Pace", a, f"The picture hardly moves from {_at(a)} to {_at(b)}, {b - a:.1f} seconds. Words that change on it are not counted.",
                                "Let something move in the last picture. Shorten it only when nobody speaks there." if last else "Put another shot over this part. Cut it out only when nobody speaks there.",
                                until=b, kind="still"))
    for a, b in seen["gone"]:
        out.append(_finding("Pace", a, f"The picture is black for {_span(b - a)} between two shots.", "Close the gap." + (" Another picture stands for a moment right after it. Take that out too if it is a leftover." if any(b - 0.05 <= x <= b + 0.05 and y - x <= SHORT_REST for x, y in seen["stray"]) else ""), until=b, kind="black_gap"))
    for a, b in seen["black"]:
        if a >= 0.05 and b >= end - 0.1 and b - a >= 0.8:
            free = not heard or heard["mute"] or heard["seconds"] <= a + 0.3 or any(s <= a + 0.3 and e > min(end, heard["seconds"]) - 0.4 for s, e in heard["silent"])
            out.append(_finding("Ending", a, f"The ad ends with {b - a:.1f} seconds of black.", "Cut the black off." if free else "Put a picture over the black, because the sound goes on.", until=b, kind="black_end",
                                **({"mend": {"to": a}} if free else {})))
    for a, b in seen["stray"]:
        if b - a <= LEFTOVER_S and not any(x - 0.05 <= a <= y + 0.05 for x, y in seen["black"]):
            out.append(_finding("Opening" if a == 0 else "Pace", a, f"{'The ad begins with another picture, which stands' if a == 0 else 'Another picture flashes up'} for {_span(b - a)} and is gone again{'' if a == 0 else f', from second {a:.2f} to {b:.2f}'}.",
                                "Remove these frames. They look like a leftover of the cut.", until=b, kind="stray"))
    out += _of_sound(film, heard) + _of_words_on_it(known, network)
    if odd := [name for name in NETWORKS if network in ("all", name) and name not in WIDE_TOO and _size(name, film) is None]:
        out.append(_finding("Format", None, f"The ad has {film['width']} x {film['height']} pixels, a shape that {_and([NETWORKS[name] for name in odd])} show{'s' * (len(odd) == 1)} with empty bars in the full-screen feed.",
                            f"Make a version in 9:16{' for them, or name the network that this ad is for' if network == 'all' else ''}.", kind="shape"))
    if min(film["width"], film["height"]) < 700:
        out.append(_finding("Format", None, f"The ad has only {film['width']} x {film['height']} pixels, and can look soft on a phone.",
                            "Export it again from the project with 1080 pixels on the short side. Making this file larger does not bring the detail back.", kind="small"))
    return out


def _span(seconds: float) -> str:
    return f"{seconds:.1f} seconds" if seconds >= 0.95 else f"{max(seconds, 0.01):.2f} seconds"


def _of_sound(film: dict, heard: dict | None) -> list[dict]:
    if heard is None or heard["mute"]:
        return [_finding("Sound", None, "The ad has no sound." if heard is None else "The ad has a sound track, and it is silent.",
                         "Add a voice or music. If it is silent on purpose, make sure that the words on the picture say everything.", kind="no_sound")]
    out = []
    loud, peak = heard["lufs"], heard["peak"]
    if loud is not None and not SOFT <= loud <= LOUD:
        gain = AIM - loud - (3.0 if heard["side"] else 0.0)   # a sound that is put on both sides is louder by that much
        out.append(_finding("Sound", None, f"The ad is too {'quiet' if gain > 0 else 'loud'}: {loud:.1f} LUFS, where about {AIM:g} is usual.",
                            f"{'Raise' if gain > 0 else 'Lower'} the whole sound by {abs(gain):.1f} decibels.", kind="loudness", mend={"gain": round(gain, 1)}))
    elif peak is not None and peak > 0.5:
        out.append(_finding("Sound", None, f"The loudest moments go {peak:.1f} decibels over the limit and can crackle.", "Lower the peaks to one decibel under the limit.",
                            kind="peak", mend={"gain": 0.0}))
    if heard["side"]:
        out.append(_finding("Sound", None, f"Almost nothing is heard on the {heard['side']} side. Somebody with one earphone may hear nothing.", "Put the sound on both sides.",
                            kind="one_side", mend={"side": heard["side"]}))
    for a, b in heard["silent"]:
        if a > 0.05 and b < film["seconds"] - 0.4 and b - a >= 1.0:
            out.append(_finding("Sound", a, f"Nothing is heard from {_at(a)} to {_at(b)}.", "Let the music go on under this part, or close the gap.", until=b, kind="hole"))
    return out


def _of_words_on_it(known: dict, network: str) -> list[dict]:
    """Where the words that somebody set on the film stand, against what the networks lay over it, and against mouths."""
    film, lines, out = known["film"], known["picture"]["lines"], []
    zones = covered(network, film)
    hit: dict[str, list[dict]] = {}
    for line in lines:
        left, top, right, bottom = line["box"]
        whole = max(1e-6, (right - left) * (bottom - top))
        for name, boxes in zones.items():
            for a, b, c, d in boxes:
                over = max(0.0, min(right, c) - max(left, a)) * max(0.0, min(bottom, d) - max(top, b))
                if over > 0.3 * whole and line["end"] - line["start"] >= 0.6:
                    where = "side" if a > 0.5 else "top" if d < 0.5 else "bottom"
                    hit.setdefault(where, []).append({**line, "by": name, "edge": (a, b, c, d)})
                    break
    for where, found in hit.items():
        names = [NETWORKS[name] for name in NETWORKS if any(one["by"] == name for one in found)]
        start, end = min(one["start"] for one in found), max(one["end"] for one in found)
        limit = {"bottom": min(one["edge"][1] for one in found), "top": max(one["edge"][3] for one in found), "side": min(one["edge"][0] for one in found)}[where]
        side, length = ("left", film["width"]) if where == "side" else ("up" if where == "bottom" else "down", film["height"])
        lays = {"bottom": "its own text and buttons at the bottom", "top": "its menu at the top", "side": "its buttons on the right"}[where]
        out.append(_finding("Safe zones", start, f"Words on the picture stand where {_and(names)} lay{'s' * (len(names) == 1)} {lays if len(names) == 1 else lays.replace('its', 'their')}, such as at {_at(start)}.",
                            f"Move them {side}, {'above' if where == 'bottom' else 'below' if where == 'top' else 'to the left of'} {'line' if where != 'side' else 'column'} {round(limit * length)} of the {length} pixels.",
                            until=end, kind=f"under_{where}", **dict(zip(("boxes", "box_at"), _blocks(found)))))
    faces = [line for line in lines if line["face"]]
    if faces:
        start, end = faces[0]["face"]
        out.append(_finding("Captions", (start + end) / 2, f"Words stand on somebody's face, such as at {_at((start + end) / 2)}.",
                            "Set them under the chin or above the head in these shots.", kind="on_face", boxes=[line["box"] for line in faces[:1]], box_at=(start + end) / 2))
    # A small letter is about half as high as the type it is set in, and a phone needs type of 30 pixels on a picture of 1080.
    def type_of(line: dict) -> float:
        return line["letter"] * film["height"] * 1080 / min(film["width"], film["height"]) / 0.52
    if small := [line for line in lines if type_of(line) < 26 and line["end"] - line["start"] >= 0.6]:
        out.append(_finding("Captions", small[0]["start"], f"A line of words is set in type of roughly {type_of(small[0]):.0f} pixels, counted on a short side of 1080, which is hard to read on a phone.",
                            "Set it in 30 pixels or more, or leave it out.", until=small[0]["end"], kind="small_words", boxes=[small[0]["box"]], box_at=(small[0]["start"] + small[0]["end"]) / 2))
    return out


def _blocks(lines: list[dict]) -> tuple[list[list[float]], float]:
    """Where the lines stand at one time, the time with the most of them, and that time."""
    boxes, when = max((([one["box"] for one in lines if one["start"] <= at["start"] + 0.3 < one["end"]], at["start"] + 0.3) for at in lines), key=lambda pair: len(pair[0]))
    blocks: list[list[float]] = []
    for box in sorted(boxes, key=lambda b: b[1]):   # lines that stand one under the other are one block
        near = next((b for b in blocks if box[1] - b[3] < 0.8 * (box[3] - box[1]) and min(box[2], b[2]) > max(box[0], b[0])), None)
        if near is None:
            blocks.append(list(box))
        else:
            near[:] = [min(near[0], box[0]), min(near[1], box[1]), max(near[2], box[2]), max(near[3], box[3])]
    return blocks[:6], when


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


# --- after the words are there ----------------------------------------------------------------------------

def _of_voice(known: dict, words: list[dict], told: dict, lines: list[dict] = ()) -> list[dict]:
    seen, film, out = known["picture"], known["film"], []
    if told["words"] < 5:
        return out
    if known["sound"]["voice"] is False or told["over_music"] is not None and told["over_music"] <= MUSIC:
        out.append(_finding("Sound", told["first"], "The voice can hardly be told from what sounds behind it, and the transcript may have missed a part of it." if known["sound"]["voice"] is False else
                            f"What sounds behind the voice, such as music, is nearly as loud: only about {max(0.0, told['over_music']):.0f} decibels between them.",
                            "Lower it until the voice stands 12 decibels or more above it. That needs the project with its separate tracks. In a song that is meant to be one, nothing has to be done.", kind="music"))
    if opener := _greets(words):
        out.append(_finding("Opening", told["first"], f"The voice opens with \"{opener}\", which says nothing of the product.",
                            "Cut that, and start with the first sentence about the product or the problem that it solves.", kind="greeting"))
    if told["a_minute"] > 215 and not ad_lines._RUNS_ON.search("".join(w["word"] for w in words)):
        out.append(_finding("Pace", told["first"], f"The voice speaks {told['a_minute']} words a minute, which is hard to follow.", "Take out about every fifth word, and speak the rest again.", kind="fast"))
    if told["after"] is not None and told["after"] < 0.2:
        out.append(_finding("Ending", told["last"], f"By the times of the transcript the ad ends {'with' if told['after'] < 0.05 else 'less than a quarter of a second after'} the last word, \"{words[-1]['word'].strip(' .,!?')}\".",
                            "Check that the word is whole, and let the picture and the sound run on for half a second after it.", kind="cut_off"))
    spoken = sum(w["end"] - w["start"] for w in words)
    under = sum(min(w["end"], b) - max(w["start"], a) for w in words for a, b in _union([(line["start"], line["end"]) for line in seen["lines"]]) if min(w["end"], b) > max(w["start"], a))
    # One line that stands for a while, such as a claim, is no caption, also when the finder took it for one. Captions stand under
    # most of what is said, or come in several pieces.
    texts = _union([(line["start"], line["end"]) for line in seen["lines"]])
    alone = len(texts) <= 2 and (seen["captions"] is None or any(a - 0.3 <= seen["captions"] <= b + 0.3 for a, b in texts))
    voiced = [line for line in lines if line["where"] == "voice"]
    captioned, every = (sum(len(ad_lines.tokens(line["line"])) for line in some) for some in ([line for line in voiced if line.get("on_picture") in ("all", "most")], voiced))
    if captioned >= 0.6 * max(1, every):      # the reader has read captions there, so there are some
        return [{**one, "how": "transcript"} for one in out]
    if told["words"] >= 8 and under < 0.6 * spoken and (alone if texts else seen["captions"] is None):
        out.append(_finding("Captions", told["first"], "Words are heard, and no captions were found under a large part of them.", "Look whether there are some. If not, add captions, for everybody who watches without sound. The command does it on this computer for nothing where it can, and else shows a price first.", kind="no_captions",
                            tool="add-captions-to-video"))
    return [{**one, "how": "transcript"} for one in out]


@functools.lru_cache(maxsize=1)
def _openers() -> list[list[str]]:
    rules = yaml.safe_load((paths.packs_dir() / "guides" / "hook_rules.yaml").read_text(encoding="utf-8"))["banned_openers"]
    return sorted((ad_lines.tokens(one) for group in rules.values() for one in group if _GREETS.search(one)), key=len, reverse=True)


def _greets(words: list[dict]) -> str | None:
    """The words with which the voice greets or fills before it says anything, by the list that every film here is held to."""
    said = [(token, n) for n, w in enumerate(words[:14]) for token in ad_lines.tokens(w["word"])]
    said = [("hey" if token in ("hi", "hello") else token, n) for token, n in said]
    at, last = 0, None
    while at < len(said):   # only fillers and other greetings may stand before one
        one = next((one for one in _openers() if [token for token, _ in said[at:at + len(one)]] == one), None)
        if one:
            ends = said[at + len(one) - 1][1]
            at += len(one)
            if re.search(r"[.,!?;:]$", str(words[ends]["word"]).strip()):     # "welcome to Dot's diner" goes on to the thing itself
                last = ends
        elif said[at][0] in _FILLERS:
            at += 1
        else:
            break
    if last is None:
        return None
    return " ".join(str(w["word"]).strip() for w in words[:last + 1]).rstrip(",.")


def _union(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def _those(answer: dict, name: str) -> list[dict]:
    """The entries of an answer that can be read. The film is paid for, so an odd one must not hold the report back."""
    there = answer.get(name) if isinstance(answer, dict) else None
    return [one for one in there if isinstance(one, dict)] if isinstance(there, list) else []


def _quotes(text: str) -> list[str]:
    return [(a or b).strip() for a, b in _QUOTE.findall(text or "")]


def _marked(answer: dict, words: list[dict], lines: list[dict]) -> None:
    """Mark the lines of the ad that the model stopped at as a promise. Nothing else that it says is handed on, and neither is its
    judgment of a line. In five live tests it named what was not so: places, lengths, a missing call to action that stood there."""
    for gate in _those(answer, "gates"):
        if str(gate.get("gate")) in ("speech", "visual") and gate.get("checked") is not False:
            for one in _those(gate, "findings"):
                issue = str(one.get("issue") or "")
                if _RISK.search(_QUOTE.sub(" ", issue)):   # what the model says itself, without the words of the ad
                    ad_lines.noticed(lines, _quotes(issue), words, "voice" if gate["gate"] == "speech" else "picture")


def _unread(answer: dict, words: list[dict]) -> list[str]:
    """What the model was asked to read and did not."""
    gates = {gate.get("gate"): gate for gate in _those(answer, "gates") if isinstance(gate.get("gate"), str)}
    out = [] if gates.get("visual", {}).get("checked") else ["the pictures"]
    return out + ([] if not words or gates.get("speech", {}).get("checked") else ["the words of the voice"])


# --- what the person gets ----------------------------------------------------------------------------------

def finish(source: bytes, answer: dict[str, bytes], options: dict, ending: str) -> dict:
    """The report and its picture, and what the answer says of them."""
    known, eye = options["known"], json.loads(answer["eye"])
    heard = json.loads(answer["words"]) if "words" in answer else {}
    named = options.get("source") or "the-ad.mp4"
    with tempfile.TemporaryDirectory(prefix="openclips-ad-") as folder:
        film = Path(folder) / "film.mp4"
        film.write_bytes(source)
        words, told = [], None
        if heard:
            ad_measure.captions._sound(film)
            wav = film.with_name("sound.wav")
            words = ad_lines.timed(heard.get("words"))
            told = ad_measure.speech(words, wav, known["film"]["seconds"]) if words else None
        lines, blind = ad_lines.all_of(film, known, words)
        _marked(eye, words, lines)
        remarks = []
        unread = _unread(eye, words)
        remarks += [{"says": f"The ad begins with a shot of only {b - a:.1f} seconds." if a == 0 else f"A shot of only {b - a:.1f} seconds stands between two longer ones at {_at(a)}.", "fix": "Take it out if it is a leftover of the cut."}
                    for a, b in known["picture"]["stray"] if b - a > LEFTOVER_S and not any(abs(a - y) < 0.05 for _, y in known["picture"]["gone"])]
        if (close := [line["near"][0] for line in known["picture"]["lines"] if line.get("near")]) and not any(line["face"] for line in known["picture"]["lines"]):
            remarks.append({"says": f"Words, or the plate that they stand on, come very close to somebody's mouth at {_at(close[0])}.", "fix": "Move them when they cover a part of the face."})
        found = [*_measured(known, options["network"]), *(_of_voice(known, words, told, lines) if told else [])]
        found.sort(key=lambda one: (AREAS.index(one["area"]), one["at"] if one["at"] is not None else -1))
        _commands(found, named, known)
        for n, one in enumerate(found, 1):
            one["n"] = n
        sheet = ad_sheet.drawn(film, known, found, covered(options["network"], known["film"]))
    stills = [one for one in (eye.get("moments") or known["looked_at"]) if isinstance(one, (int, float))][:len(_those(eye, "frames"))]
    text = _report(Path(named).name, known, told, lines, found, remarks, options["network"], stills, unread, blind)
    marked = [one for one in lines if one.get("noticed_by")]
    many = len(found)
    said = [f"{many} thing{'s' * (many != 1)} to repair: {'; '.join(_short(one) for one in found)}." if many else "Nothing to repair was found in the picture, the sound and the place of the words.",
            f"{len(marked)} line{'s' * (len(marked) != 1)} that a network may ask you to prove: {'; '.join(_at(one['at']) for one in marked)}. This is a mark and no judgment." if marked else "",
            "Read every one of the `lines` yourself, the marked and the unmarked ones." if lines else "",
            f"Times are right to about {_about(known)}, and words on the picture have the second at which they were first read.",
            f"Look at {'this' if len(remarks) == 1 else 'these'} yourself: {' '.join(one['says'] for one in remarks)}" if remarks else ""]
    return {"blob": text.encode(), "ending": ending, "suffix": SUFFIX, "beside": {"jpg": sheet}, "said": [one for one in said if one], "also": [],
            "warnings": [*([f"The model did not read {_and(unread)}, though it was paid for. Look at that yourself, and report this fault."] if unread else []), *([blind] if blind else [])],
            "measured": {"findings": [{name: one[name] for name in ("n", "area", "at", "until", "says", "fix", "how", "command") if one.get(name) is not None} for one in found],
                         "lines": lines, **({"lines_note": blind} if blind else {}),
                         "look_at": [{name: one[name] for name in ("says", "fix")} for one in remarks],
                         "times_right_to": ad_lines.exact(known["film"]["seconds"]), "seconds": known["film"]["seconds"], "lufs": (known["sound"] or {}).get("lufs"), "cuts": len(known["picture"]["cuts"]),
                         **({"words_a_minute": told["a_minute"]} if told else {}), "stills_read_at": stills}}


def _about(known: dict) -> str:
    """How exact the times are, in words."""
    exact = ad_lines.exact(known["film"]["seconds"])
    return "half a second" if exact == 0.5 else f"{exact:.1f} seconds"


def _short(one: dict) -> str:
    return f"{one['area'].lower()}{'' if one['at'] is None else ' at ' + _at(one['at'])}"


def _commands(found: list[dict], named: str, known: dict) -> None:
    """The line that makes a repair, where a machine can do it alone. One line does all of them that belong together."""
    mends = [one for one in found if one.get("mend")]
    if mends:
        do = {key: value for one in mends for key, value in one["mend"].items()}
        path, half = Path(named), 0.5 / (known["film"].get("fps") or 25)      # half a frame early, so that the first frame that stays is not lost
        out = path.with_name(f"{path.stem}-repaired.mp4")
        sound = [f"pan=stereo|c0=c{int(do['side'] == 'left')}|c1=c{int(do['side'] == 'left')}"] if "side" in do else []
        if "gain" in do:
            sound += [f"volume={do['gain']:g}dB", "alimiter=limit=0.84:level=false"]
        cut = [*(["-ss", f"{max(0.0, do['from'] - half):.3f}"] if "from" in do else []), *(["-to", f"{do['to'] - half:.3f}"] if "to" in do else [])]
        line = ["ffmpeg", "-n", "-i", named, *cut, *(["-af", ",".join(sound)] if sound else []),
                *(["-c:v", "copy"] if not cut and known["film"].get("codec") in ("h264", "hevc") else ["-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p"]), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
        for one in mends:
            # Where the computer had no ffmpeg, the one that was fetched is not in the person's path.
            one["command"] = " ".join(shlex.quote(word) for word in [line[0] if shutil.which(line[0]) else ad_measure.audio.resolve_media_binary(line[0]) or line[0], *line[1:]])
            # A report is passed on, so it does not tell in which folders the person keeps their files.
            one["line"] = " ".join(shlex.quote(word) for word in [*line[:3], path.name, *line[4:-1], out.name])
            one["mends"] = len(mends)
    for one in found:
        if (tool := one.get("tool")) and (paths.packs_dir() / "agent-tools" / f"{tool}.yaml").is_file():
            given_ = out if mends else Path(named)
            one["command"], one["line"] = (f"openclips {tool} --input {shlex.quote(str(path))}" for path in (given_, given_.name))
            one["fix"] += " It takes the repaired film, so run the other command first." if mends else ""


def _report(name: str, known: dict, told: dict | None, lines: list[dict], found: list[dict], remarks: list[dict], network: str, stills: list[float], unread: list[str], blind: str) -> str:
    film, sound, seen = known["film"], known["sound"], known["picture"]
    where = "Instagram, Facebook, TikTok and YouTube" if network == "all" else NETWORKS[network]
    out = [f"# Review of {name}", "", f"{film['width']} x {film['height']}, {film['seconds']:.1f} seconds. Checked for {where}.", "",
           f"Times are right to about {_about(known)}. Words on the picture have the second at which they were first read, and can have stood there before.", "",
           f"**{len(found)} thing{'s' * (len(found) != 1)} to repair**{', below the part on the words' if lines else ''}." if found else "**Nothing to repair was found in what was measured.** That says nothing of what the ad promises, or how it will do.", ""]
    marked = [one for one in lines if one.get("noticed_by")]
    by = {name for one in marked for name in one["noticed_by"]}
    who = "A list of words or a model, or both," if len(by) == 2 else "A list of words" if by == {"list"} else "A model"
    if lines:
        out += ["## Lines that a network may ask you to prove", "",
                f"{who} stopped at the lines below. That is a mark and no judgment. A name or an honest sentence can be among them, and a promise in other words can be missing, so read all the lines at the end too." if marked else
                "No line is marked. A promise in other words can be there all the same, so read the lines at the end.", "",
                *(f"- {_at(one['at'])}, {'the voice' if one['where'] == 'voice' else 'on the picture'}: \"{one['line']}\"{ {'all': ' The picture says it too.', 'most': ' Most of these words stand on the picture too.', 'part': ' A part of it stands on the picture too.'}.get(one.get('on_picture'), '')}" for one in marked), *([""] if marked else [])]
    for one in found:
        when = "" if one["at"] is None else f", {_at(one['at'])}" + (f" to {_at(one['until'])}" if one.get("until") and one["until"] - one["at"] >= 0.1 else "")
        out += [f"## {one['n']}. {one['area']}{when}", "", one["says"], "", f"**Repair:** {one['fix']}", ""]
        if one.get("command"):
            others = [str(other["n"]) for other in found if other.get("command") == one["command"] and other is not one]
            if others and int(others[0]) < one["n"]:
                out += [f"The command under {others[0]} does this too.", ""]
            else:
                out += ["In the folder of the ad:", "", "```", one["line"], "```", ""]
        out += ["*Measured in the file.*" if one["how"] == "measured" else "*Worked out from the transcript and the file.*", ""]
    if remarks:
        out += ["## Look at this yourself", "", *(f"- {one['says']} {one['fix']}" for one in remarks), ""]
    out += ["## What was checked", "", "| | |", "|---|---|"]
    black = "none found" if not seen["black"] else ", ".join(f"{_at(a)} to {_at(b)}" for a, b in seen["black"])
    still = "none found" if not seen["still"] else ", ".join(f"{_at(a)} to {_at(b)}" for a, b in seen["still"])
    level = "no sound" if sound is None else "silent" if sound["mute"] or sound["lufs"] is None else f"{sound['lufs']:.1f} LUFS, loudest moment {sound['peak'] + 0.0 if abs(sound['peak']) >= 0.05 else 0.0:.1f} dBTP"
    out += [f"| Loudness | {level} |", f"| Black picture | {black} |", f"| Picture that stands still | {still} |", f"| Cuts to another picture | {len(seen['cuts'])} found. A jump inside the same view is not counted |"]
    out += ["| Also measured | the place and the size of words that were set on the picture, faces under them, " + ("gaps in the sound and one empty side of it, " if sound and not sound["mute"] else "") + "leftover frames, the shape |"]
    if told:
        over = "" if told["over_music"] is None else f". It stands about {told['over_music']:.0f} decibels above what sounds between its words"
        out += [f"| Voice | {told['words']} words in the transcript, about {told['a_minute']} a minute while it speaks{over} |"]
    out += [f"| Read by a model | {'no pictures' if 'the pictures' in unread else f'{len(stills)} still pictures, at ' + ', '.join(_at(at) for at in stills) if stills else 'still pictures'}{', and the words of the voice' if told and 'the words of the voice' not in unread else ''} |", "",
            "**Not checked:** " + (f"{_and(unread)}, which the model left out, " if unread else "") + "whether the ad says what to do next, whether its claims are true, who owns the music and the pictures, the page behind the ad, and what else the pictures show. " + (f"The buttons at the right edge of {_and(rails)} were not looked at. " if (rails := [NETWORKS[one] for one in (NETWORKS if network == "all" else [network]) if film["height"] > 1.6 * film["width"] and (size := _size(one, film)) and not size[1].get("covered")]) else "") + ""
            "Nobody listened to the ad. No view and no sale is predicted.", ""]
    for where, title, first in (("voice", "## What the voice says", "As the transcript heard it. A word can be wrong or missing, most of all a name."),
                                ("picture", "## The words on the picture", "Read on this computer, twice a second or less often. A word can be missing, spelled wrong, or seen in a pattern where there is none. Captions that only repeat the voice can be left out.")):
        if here := [one for one in lines if one["where"] == where]:
            out += [title, "", first, "", *(f"- {_at(one['at'])}: {one['line']}{' (marked)' if one.get('noticed_by') else ''}" for one in here), ""]
    if blind:
        out += [blind, ""]
    return "\n".join(out)
