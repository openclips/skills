"""Make the person in a photo speak: look at the photo and the script before they have a price, say what a person has to know
of them, and finish the film that comes back. Nothing here opens a network, and nothing here is paid.

The voice comes first, and the film is made to that voice, so the words are checked and heard before the dear part is paid. What
makes a face look filmed is the light on it: one cheek brighter than the other, as beside a window. So the light of the photo is
measured before the price, and a flat photo can get a new light, which the person sees before the film.

The film gets the photo's colours again where the model moved them, the loudness of a phone video, and no long silence at its
ends. Its picture is written once, and no frame is drawn, moved or left out in between. `talking_words.py` holds the words."""
from __future__ import annotations

import hashlib
import io
import json
import math
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, face, given, letters_seen, talking_words
from adapters.providers.openclips_api import script_seconds

Unusable = given.Unusable
MADE = "film"
SLOW = True                    # finishing a long film takes as long as it plays, so the runner does the work beside the call
SUFFIX = "speaks"
SHAPES = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9}
SHORT = {"draft": 768, "1080p": 1080, "2k": 1620}      # the short side of the film, in pixels
RATES = {"draft": "14M", "1080p": "24M", "2k": "45M"}   # the most data a second. The grain of skin is the first thing that goes with less
SLOWER = 1.15                  # how much longer than counted a script may take before it is too long: a film that is cut off loses its last words
TRIED_S, TRIED_IN = 10, ("en", "es", "de")   # films up to this length and in these languages were made with the finished command
EYES = 0.34                    # where the eyes stand in a photo that is cut to another shape, from the top. Apps lay their names over the part above
SMALL_SHARE, SMALL_PX = 0.12, 110         # the smallest face: as a part of the picture's height, and in pixels
ASIDE, TURNED = 0.55, 0.3      # a profile: how far the nose stands from between the eyes, and how near the eyes stand to each other, by the width of the face
SOFT = 0.12                    # the detail of a face that is out of focus: 0.24 to 0.54 in eleven sharp photos, large and tiny, and 0.13 to 0.17 when they are blurred by a hundredth of the face
ENLARGED = 1.6                 # so many times larger than the photo is a film whose face is mostly invented
EDGE = 0.03                    # a face this near to the edge, by its own width, is cut off there
OTHER_FACE = 0.2               # a second face this large, by its area beside the first, could be the one that speaks
LIT = 0.35                     # from here on a face has light from one side: 0.43 to 1.28 in seven photos that made good films or were asked for so, and 0.19 and less in flat ones
FILTERED = 0.7                 # the detail of a face that a phone or a program has sharpened: 0.35 to 0.6 in fourteen photos, and 0.73 to 0.86 in most of them once they are sharpened
SHORTEST = 2.0                 # the seconds of the shortest voice that the better model takes
BEFORE, AFTER = 0.25, 0.5      # the silence that a voice gets at its ends, so that no word is cut off
LIGHT = ("Change only the light in this photo. Everything else stays exactly as it is, in the same place and at the same size: the same person, the same face shape, eyes, nose, mouth, age, "
         "every line, mole, spot and pore of the skin, the hair, glasses and clothes, the look, the framing, the room and every word in it. The new light is daylight from one large window beside the person, on the "
         "{side} side of the picture, at a right angle to the camera. The {side} half of the face is bright and the {other} half lies in open shade, less than half as bright, with a soft turn from "
         "light to shade down the forehead, the nose and the chin. The shade keeps every detail of the skin and never goes black. Nothing lights the face from the front. The room behind gets "
         "a little darker on the {other}. The skin stays raw and unretouched: do not smooth, beautify, slim, sharpen or make younger. No window has to be seen.")
LOUD = -14.0
HZ = 48_000
RATE = 44_100                  # of a recording as it leaves


# --- the call ---------------------------------------------------------------------------------------

def _voice(options: dict, takes: dict) -> tuple[str, str, str]:
    """The voice and the language of a script, and the language as a code. None of them is guessed: the voice has to fit a face
    that only the caller sees."""
    kinds, names, speaks = takes["voices"], {name.casefold(): name for name in takes["voice_names"]}, takes["languages"]
    asked = str(options.get("voice") or "").strip()
    if not asked:
        raise Unusable("a script needs a voice that fits the person in the photo", f"Look at the photo and give one of --voice {', '.join(kinds)}.", field="voice")
    voice = kinds.get(asked.casefold().replace(" ", "-").replace("_", "-")) or names.get(asked.casefold())
    if not voice:
        raise Unusable("this is a voice of the model", f"Give one of {', '.join(kinds)}, or one voice by its name: {', '.join(sorted(takes['voice_names']))}.", field="voice")
    code = str(options.get("language") or "").strip().replace("_", "-").casefold()
    if not code:
        raise Unusable("the voice has to know the language of the script", f"Give one of --language {', '.join(speaks)}.", field="language")
    language = next((name for name in speaks if name == code.split("-")[0]), None)   # en-US is en: the accent comes with the voice
    if not language:
        raise Unusable(f"this tool can check a script in {', '.join(speaks)}, and in no other language",
                       "Say so to the person. With a finished recording of the text in any language, give it as --recording in the place of --script. Do not try a language that is near to it.",
                       field="language")
    return voice, speaks[language], language


def _words(options: dict, takes: dict) -> dict:
    """The script as it is said, with everything about it that a person has to hear before the price."""
    text, silent = talking_words.plain(talking_words.script_of(options["script"]))
    takes = takes["steps"]["voice"]
    voice, speaks, language = _voice(options, takes)
    if not talking_words.written_for(text, language):
        raise Unusable(f"the script stands in the letters of its language, {language}", "Give the script as this language writes it, or name the language that it is in.", field="script")
    warnings, guess = [], talking_words.language_of(text, language)
    if len(asked := str(options["language"]).strip()) > len(language):   # en-GB
        warnings.append(f"You asked for {asked}. The accent comes with the voice, and it cannot be chosen here.")
    if guess:
        name, certain = {"sr": "Serbian, Croatian, Bosnian or Montenegrin", "nl": "Dutch", "pl": "Polish", "en": "English", "es": "Spanish", "fr": "French", "de": "German",
                         "it": "Italian", "pt": "Portuguese"}[guess[0]], guess[1]
        if certain and guess[0] not in {code.split("-")[0] for code in takes["languages"]}:
            raise Unusable(f"the script is {name}, and this tool can check only {', '.join(takes['languages'])}",
                           "Say so to the person. With a finished recording of the text, give it as --recording in the place of --script.", field="script")
        warnings.append(f"The script {'is' if certain else 'could be'} {name}, and the voice was told {language}. When that is wrong, change --language, or it is said with a foreign accent.")
    said, by_ear, rest = talking_words.spoken_as(text, options.get("say"))
    if not talking_words.written_for(" ".join(ear for _, ear in by_ear) or "a", language) and by_ear:
        raise Unusable(f"how something is said is written in the letters of the language, {language}", "Write it as a reader of this language would say it.", field="say")
    seconds, count = script_seconds(takes["script"]["per_second"], said), talking_words.count(text)
    odd = talking_words.odd(rest)
    pace, adds, most = takes["script"]["lasts"], takes["script"]["adds"], takes["script"]["longest_seconds"]
    least, longer = pace.get(language[:2]) or pace["other"]
    far = talking_words.addresses(odd)
    quickest, slowest = max(1, math.floor(seconds * least)), math.ceil(seconds * longer + adds["ends"] + adds["piece"] * (len(odd) - far) + adds["address"] * far)
    if (can := max(slowest, math.ceil(seconds * SLOWER))) > most:
        raise Unusable(f"a film has at most {most} seconds, and this script has {count} words, which can take {can} seconds",
                       f"Shorten it to about {int(count * most / can) // 10 * 10} words, or make two films. Nothing is ever cut off in silence.", field="script")
    if strange := talking_words.strange(rest, language):
        warnings.append(f"The voice can say these wrong, because {speaks} does not have their letters: {', '.join(strange[:6])}. Say how they sound before the yes.")
    if labels := talking_words.labels(text):
        warnings.append(f"These stand before a colon, and they will be said: {', '.join(f'"{one}"' for one in labels[:6])}. Take them out when they only name a speaker or a part of the text.")
    if silent:
        warnings.append(f"These signs have no sound, so they are not said: {' '.join(silent[:12])}")
    if odd:
        named = ", ".join(odd[:8]) + (f" and {len(odd) - 8} more" if len(odd) > 8 else "")
        warnings.append(f"The voice decides by itself how to say {named}. If it has to be a certain way, say so now.")
    return {"text": said, "most": most, "by_ear": by_ear, "count": count, "seconds": seconds, "quickest": quickest, "slowest": slowest, "voice": voice, "speaks": speaks, "language": language, "warnings": warnings}


def _recording(options: dict, takes: dict) -> dict:
    """A finished voice track in the place of a script, as the model takes one."""
    path, rule = Path(options["recording"]).expanduser(), takes["audio"]
    if not path.is_file():
        raise Unusable("the recording is a file that exists", f"Give its path. The command looked for {path.absolute()}.", field="recording")
    try:   # a little more than the longest one, so that a film of an hour is not opened whole
        raw = audio._run_ffmpeg(["-v", "error", "-i", str(path), "-t", f"{rule['max_seconds'] + 1}", "-vn", "-map", "0:a:0", "-ac", "2", "-ar", str(RATE), "-f", "s16le", "-"],
                                binary=True, timeout=300).stdout
        sides = np.frombuffer(raw, "<i2").reshape(-1, 2).astype(np.float32) / 32768
        if not len(sides):
            raise ValueError("no sound")
    except Exception:
        raise Unusable("the recording can be opened, and it has sound", "Give a WAV, MP3 or M4A file, or a film with sound, that plays on this computer.", field="recording") from None
    seconds = round(len(sides) / RATE, 3)
    if not rule["min_seconds"] <= seconds <= rule["max_seconds"]:
        raise Unusable(f"a recording has {rule['min_seconds']} to {rule['max_seconds']} seconds, and this one has {'more' if seconds > rule['max_seconds'] else f'{seconds:.1f}'}", "Give a part of it that fits. It is never cut off here.", field="recording")
    loud = [float(np.sqrt(np.mean(side ** 2))) for side in (sides.mean(axis=1), sides[:, 0], sides[:, 1])]
    if max(loud) < 1e-3:
        raise Unusable("somebody speaks in the recording, and this one is silent", "Give another recording.", field="recording")
    sound = sides.mean(axis=1) if loud[0] > 0.3 * max(loud) else sides[:, int(np.argmax(loud[1:]))]   # two sides that cancel each other out, as some microphones write them
    out = io.BytesIO()
    with wave.open(out, "wb") as file:   # written here, so that the same recording is the same file with every ffmpeg
        file.setparams((1, 2, RATE, 0, "NONE", ""))
        file.writeframes(np.clip(np.round(sound * 32768), -32768, 32767).astype("<i2").tobytes())
    return {"blob": out.getvalue(), "seconds": seconds}


def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """What is paid for, in one spelling: the words and not the file that they came in, and the voice by its name. The options get
    the words and the whole path of a recording too, because the work beside the call has another folder."""
    if bool(options.get("script")) == bool(options.get("recording")):
        raise Unusable("the person in the photo says a script, or a finished recording", "Give one of the two: --script with the words, or --recording with a sound file.", field="script")
    same = {"shape": options["shape"], "quality": options["quality"], "light": options["light"]}
    if options.get("recording"):
        if odd := next((name for name in ("voice", "language", "say") if options.get(name)), "delivery" if options["delivery"] != "natural" else None):
            raise Unusable("a recording has its own voice, language and manner", "Leave this option out, or give a script in the place of the recording.", field=odd)
        options["recording"] = str(Path(options["recording"]).expanduser().absolute())
        return {**same, "recording": hashlib.sha256(_recording(options, takes)["blob"]).hexdigest()}
    options["script"] = talking_words.script_of(options["script"])
    words = _words(options, takes)
    return {**same, "script": words["text"], "voice": words["voice"], "language": words["language"], "delivery": options["delivery"]}


# --- the photo ---------------------------------------------------------------------------------------

def _faces(picture: np.ndarray, sure: float = 0.7) -> list[dict]:
    """The faces of a picture, the largest first: the box, the five places that the finder names (two eyes, the nose, the two
    ends of the mouth), all in its pixels, and how sure it is."""
    scale = min(1.0, 640 / max(picture.shape[:2]))
    small = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else picture
    finder = face._create_detector(str(face.model_path()), sure)
    finder.setInputSize((small.shape[1], small.shape[0]))
    found = finder.detect(small)[1]
    out = [{"box": one[:4] / scale, "marks": (one[4:14] / scale).reshape(5, 2).astype(np.float32), "sure": float(one[14])} for one in (found if found is not None else ())]
    return sorted(out, key=lambda one: -float(one["box"][2] * one["box"][3]))


def _person(picture: np.ndarray) -> dict:
    """The one face that will speak, or why this photo cannot be used."""
    high, wide = picture.shape[:2]
    found = _faces(picture)
    # The finder sees a face in a picture that lies on its side too, and draws it upright. It is surer of it once the picture is turned.
    turned = max((other[0]["sure"] for turn in (1, 2, 3) if (other := _faces(np.ascontiguousarray(np.rot90(picture, turn))))), default=0.0)
    if turned > (found[0]["sure"] if found else 0.0) + 0.03:
        raise Unusable("the person in the photo is upright, and this photo lies on its side or stands on its head", "Turn it, save it, and give that copy.")
    if not found:
        raise Unusable("no face can be seen in the photo", "Give a photo of one person who looks towards the camera, sharp and in good light. When there is one, the face may be too small, "
                       "too dark or covered: cut the photo to head and shoulders.")
    one = found[0]
    (x, y, w, h), (right, left, nose) = (float(v) for v in one["box"]), one["marks"][:3]
    others = [other for other in found[1:] if other["box"][2] * other["box"][3] >= OTHER_FACE * w * h]
    if others:
        raise Unusable(f"one person speaks, and the photo shows {len(others) + 1} faces of about the same size",
                       "Ask the person who should speak, and give a copy of the photo that is cut to that one alone.")
    across, middle = left - right, (left + right) / 2
    apart = float(np.linalg.norm(across))
    aside = abs(float((nose - middle) @ across)) / max(apart, 1e-3) ** 2
    if aside > ASIDE or apart < TURNED * w:
        raise Unusable("the person looks towards the camera, and this face is seen from the side", "Give a photo in which both eyes and the whole mouth can be seen.")
    near = EDGE * w
    if x < near or y < near or x + w > wide - near or y + h > high - near:
        raise Unusable("the whole face is in the photo, and this one is cut off at its edge", "Give the photo as it was taken, or another one with some room around the head.")
    if h < SMALL_SHARE * high or h < SMALL_PX:
        if h >= SMALL_PX and min(h * 3.2, high) >= 400:
            top, tall = max(0, round(y - 0.9 * h)), min(high, round(3.4 * h))
            side = min(wide, round(tall * 0.8))
            start = min(max(0, round(x + w / 2 - side / 2)), wide - side)
            how = f"Cut the photo to head and shoulders, such as the {side} x {min(tall, high - top)} pixels that start {start} from the left and {top} from the top, and give that copy."
        else:
            how = "Give a larger or closer photo, with head and shoulders filling it."
        raise Unusable(f"the face is large enough to speak, and here it is {round(h)} of {high} pixels high", how)
    return one


def _sharp(picture: np.ndarray, one: dict) -> float:
    """How much fine detail the face of a photo has beside its coarse one, looked at in one size. 0 is a blur."""
    x, y, w, h = (int(v) for v in one["box"])
    part = cv2.cvtColor(picture[max(0, y):y + h, max(0, x):x + w], cv2.COLOR_BGR2GRAY).astype(np.float32)
    part = cv2.resize(part, (200, 280), interpolation=cv2.INTER_AREA if w > 200 else cv2.INTER_CUBIC)
    fine, coarse = part - cv2.GaussianBlur(part, (0, 0), 2), cv2.GaussianBlur(part, (0, 0), 2) - cv2.GaussianBlur(part, (0, 0), 16)
    return float(fine.std() / max(1.0, coarse.std()))


def _light(picture: np.ndarray, one: dict) -> float:
    """How much brighter the left cheek of the picture is than the right one, in doublings of what the eye sees as lightness. 0 is
    a face that is lit from the front."""
    near = cv2.cvtColor(_laid(picture, one["marks"], CLOSER), cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
    left, right = STANCE[0] * CLOSER, STANCE[1] * CLOSER
    apart = float(right[0] - left[0])
    eyes = one["marks"][1] - one["marks"][0]
    aside = float((one["marks"][2] - (one["marks"][0] + one["marks"][1]) / 2) @ eyes / max(float(eyes @ eyes), 1e-3))   # the nose stands nearer to the cheek that is turned away, and less of that one is seen
    rows = slice(int(left[1] + 0.3 * apart), int(left[1] + 0.65 * apart))
    cheeks = [near[rows, int(x - a * apart):int(x + b * apart)].mean() for x, a, b in (
        (left[0], max(0.0, 0.3 + min(0.0, 1.5 * aside)), 0.1), (right[0], 0.1, max(0.0, 0.3 - max(0.0, 1.5 * aside))))]
    return float(np.log2((cheeks[0] + 1) / (cheeks[1] + 1)))


def _cut(picture: np.ndarray, one: dict, shape: str) -> tuple[np.ndarray, str]:
    """The photo in the shape of the film, never squeezed, with the whole head in it. Its own shape stays, unless it is
    narrower or wider than any app shows."""
    high, wide = picture.shape[:2]
    x, y, w, h = (float(v) for v in one["box"])
    own = wide / high
    ratio = SHAPES.get(shape) or min(max(own, SHAPES["9:16"]), SHAPES["16:9"])
    left, right, top, bottom = max(0.0, x - 0.3 * w), min(wide, x + 1.3 * w), max(0.0, y - 0.35 * h), min(high, y + 1.1 * h)   # the head with its hair and its chin
    if abs(ratio / own - 1) < 0.01:
        across, tall = wide, high
    elif ratio < own:
        across, tall = round(high * ratio), high
    else:
        across, tall = wide, round(wide / ratio)
    if right - left > across or bottom - top > tall:
        if shape == "own":
            raise Unusable("the whole head fits into a film of 9:16 or 16:9, and this photo is too narrow or too flat for that", "Give a photo with more room around the head.")
        raise Unusable(f"the whole head fits into the shape of the film, and it does not fit into {shape} here", "Take --shape own, or a shape that is nearer to the photo's.", field="shape")
    from_left = min(max(0.0, (left + right - across) / 2), wide - across)
    eyes = float((one["marks"][0] + one["marks"][1])[1] / 2)
    from_top = min(max(0.0, eyes - EYES * tall), high - tall)
    from_top = max(min(from_top, max(0.0, y - 0.6 * h)), bottom - tall)   # with room for high hair, where there is some
    a, b = round(from_left), round(min(max(0.0, from_top), high - tall))
    cut = picture[b:b + tall, a:a + across]
    if across == wide and tall == high:
        return cut, "the whole photo"
    lost = round(100 * (1 - across * tall / (wide * high)))
    return cut, f"the photo cut to {shape if shape in SHAPES else '9:16' if own < 1 else '16:9'} around the head, without {lost} percent of its {'sides' if across < wide else 'height'}"


def _size(wide: int, high: int, asked: str) -> tuple[int, int, bool]:
    """How large the film of a photo is, and whether that is exact: a photo in one of the shapes that apps know gives a film of
    their very size. The model gives other shapes back in a size of its own, which is near to this one."""
    known = next((ratio for ratio in SHAPES.values() if abs(wide / high / ratio - 1) < 0.02), None)
    ratio, short = known or wide / high, SHORT[asked]
    across, tall = (short, short / ratio) if ratio < 1 else (short * ratio, short)
    return round(across / 2) * 2, round(tall / 2) * 2, known is not None


def _middle(picture: np.ndarray, wide: int, high: int) -> np.ndarray:
    """A picture in another size: its middle where the shape is another one, and never squeezed. The model does the same."""
    scale = max(wide / picture.shape[1], high / picture.shape[0])
    large = cv2.resize(picture, (max(wide, round(picture.shape[1] * scale)), max(high, round(picture.shape[0] * scale))), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    top, left = (large.shape[0] - high) // 2, (large.shape[1] - wide) // 2
    return large[top:top + high, left:left + wide]


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The photo and the words, checked and made ready, before anything has a price."""
    if given.is_clip(blob):
        raise Unusable("this is a clip, and the command takes a photo", "Give a still picture of the person. To translate or change a finished video, use the tool for that.")
    if not given.is_picture(blob):
        raise Unusable(*given.UNREAD)
    picture = given.opened(given.upright(blob))
    if picture.shape[2] == 4:
        if (picture[..., 3] < 250).mean() > 0.001:
            raise Unusable("the photo has a ground, and this one has transparent parts", "Give the photo as it was taken, or put it on a color or a picture first.")
        picture = picture[..., :3]
    one, warnings = _person(picture), []
    cut, how = _cut(picture, one, options["shape"])
    if where := _writing(cut):
        warnings.append(f"This photo has writing {_place(where[0])}, so look there, or give one without.")
    if len(_faces(cut)) > 1:
        warnings.append("There are other faces behind this person, and nobody has tried whether they stay still.")
    if (soft := _sharp(picture, one)) < SOFT:
        warnings.append("The face is out of focus in this photo, and the film cannot be sharper. Give a sharper one.")
    elif soft > FILTERED:
        warnings.append("This photo looks sharpened, and a film shows that as rough skin. Give the original if there is one.")
    picture_cut, before = cut.shape[:2], min(cut.shape[:2])
    if (scale := takes["pictures"]["side"] / max(cut.shape[:2])) < 1:
        cut = cv2.resize(cut, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    sent = cv2.imencode(".png", cut)[1].tobytes()
    if len(sent) > takes["pictures"]["bytes"]:
        sent = cv2.imencode(".jpg", cut, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
    name, (wide, high, exact) = f"photo.{given.ending(sent)}", _size(cut.shape[1], cut.shape[0], options["quality"])
    large = f"{'' if exact else 'about '}{wide} x {high} pixels"
    if SHORT[options["quality"]] / before > ENLARGED:
        warnings.append(f"The photo has only {cut.shape[1]} x {cut.shape[0]} pixels, so the face comes out soft or invented. Give the original, not a copy from a chat.")
    elif one["box"][3] / min(picture_cut) < 0.2:
        warnings.append("The face is small in this photo, so its lips are small in the film too.")
    side = _light(picture, one)
    if options["light"] == "own" and abs(side) < LIT:
        warnings.append("The light on this face is flat, and a film can make it look like plastic. For one picture more I can put daylight from one side on it, and you see that first.")
    files, out = {name: sent}, {"photo": name, "size": [cut.shape[1], cut.shape[0]], "lit_from": "right" if side < 0 else "left"}
    lit = "First the photo gets daylight from one side, and you see it. " if options["light"] == "side" else ""
    if options.get("recording"):
        track = _recording(options, takes)
        files["voice.wav"], out["seconds"] = track["blob"], track["seconds"]
        makes = f"for a film of {math.ceil(track['seconds'])} seconds, as long as the recording and with its voice. {lit}It shows {how}, {large}"
        leaves = "The photo and the recording leave this computer only after your yes."
        long_ = track["seconds"]
    else:
        words, voices = _words(options, takes), takes["steps"]["voice"]["voices"]
        out |= {"words": words, "seconds": words["slowest"]}
        warnings = [*(warnings[:1] if where else []), *words["warnings"], *warnings[1 if where else 0:]]   # the writing stands right behind what is said of writing
        by_ear = f" In the place of {', '.join(f'{eye} it is given {ear}' for eye, ear in words['by_ear'])}." if words["by_ear"] else ""
        kind = next((kind for kind, name in voices.items() if kind == str(options["voice"]).strip().casefold().replace(" ", "-") and name == words["voice"]), None)
        voice = f"The voice of a{'n' if kind[0] in 'aeiou' else ''} {kind.replace('-', ' ')} ({words['voice']})" if kind else f"The voice {words['voice']}"
        makes = (f"for a film of {RANGE.format(**words)}. {voice} says the {words['count']} words of the script in {words['speaks']}."
                 f"{by_ear} {lit}The film shows {how}, {large}")
        leaves = "The script goes to OpenClips for the price, and the photo only after your yes."
        long_ = words["slowest"]
    makes += ", as a draft, in which the face looks less real." if options["quality"] == "draft" else "."
    if new := _untried(options, out.get("words"), long_):
        warnings.append(f"Nobody has run this command yet {' or '.join([', '.join(new[:-1]), new[-1]] if len(new) > 1 else new)}. So look at the film with more care than usual.")
    return {"blob": sent, "ending": given.ending(sent), "kind": "picture", "gives": ("mp4",), "beside": ("jpg",), "files": files, "facts": out, "knows": {"writing": where}, "warnings": warnings, "short": {"makes": makes, "leaves": leaves}}


def _untried(options: dict, words: dict | None, seconds: float) -> list[str]:
    """What of this film was never made with the finished command. The person hears it before the yes, and only where it applies."""
    return [*(["with a person's own recording"] if options.get("recording") else []),
            *({"2k": ["in 2k"], "draft": ["for a draft"]}.get(options["quality"], [])),
            *([f"for a film of more than {TRIED_S} seconds"] if seconds > TRIED_S else []),
            *([f"in {words['speaks']}"] if words and words["language"] not in TRIED_IN else []),
            *([f"with the delivery `{options['delivery']}`"] if words and options["delivery"] != "natural" else [])]


RANGE = "about {quickest} to {slowest} seconds"


def short(taken: dict) -> dict:
    """What the question says of the film. Once the voice is made, its length is known and no guess is left."""
    words, voice = taken["facts"].get("words"), (taken.get("made") or {}).get("voice")
    if not words or not voice:
        return taken["short"]
    lasts = _lasts(ready("voice", voice, {}))
    makes = taken["short"]["makes"].replace(RANGE.format(**words), f"{math.ceil(lasts)} seconds, as long as the voice that is made", 1)
    return {**taken["short"], "makes": makes + (f" Nobody has made a film of more than {TRIED_S} seconds with this command yet." if lasts > TRIED_S >= words["slowest"] else "")}


def request(step: str, taken: dict, options: dict) -> dict | None:
    """What each step asks the service for. A recording is not spoken and not transcribed: its words are the person's own. The film
    and its draft are two steps with two models, and one of them is always left out."""
    facts, made = taken["facts"], taken.get("made") or {}
    words = facts.get("words")
    if step == "light":
        if options["light"] != "side":
            return None
        side, other = (facts["lit_from"], "left" if facts["lit_from"] == "right" else "right")
        wrong = f" This was done once before and came out wrong: {taken['again'].strip().rstrip('.')}. This time that is right." if taken.get("again") else ""
        scale = min(2048, max(1536, max(facts["size"]))) / max(facts["size"])
        return {"prompt": LIGHT.format(side=side, other=other) + wrong, "size": "x".join(str(round(one * scale / 16) * 16) for one in facts["size"]), "pictures": [{"input": facts["photo"]}]}
    if step == "voice":
        return words and {"prompt": words["text"], "voice_id": words["voice"], "language": words["language"], "delivery": TONES[options["delivery"]]}
    if step == "heard":   # priced before the voice is there, so at the longest that it can be. What is shorter costs less
        return words and {"prompt": "", "audio": {"from": "voice"}, "language": words["language"], "seconds": _lasts(made["voice"]) if "voice" in made else float(facts["seconds"])}
    if (step == "draft") != (options["quality"] == "draft"):
        return None
    seconds = facts["seconds"] if not words else _lasts(ready("voice", made["voice"], options)) if "voice" in made else float(facts["seconds"])
    same = {"prompt": "", "pictures": [{"from": "light"} if options["light"] == "side" else {"input": facts["photo"]}],
            "audio": {"from": "voice", "ready": "voice.wav"} if words else {"input": "voice.wav"}, "seconds": seconds}
    # No words for the movement, in either model: beside a finished voice they made a person who listens, with a closed mouth, in both trials of 25 December 2026.
    return {**same, "resolution": "768p"} if step == "draft" else {**same, "resolution": options["quality"], "expressiveness": "less"}


TONES = {"natural": "testimonial", "calm": "premium", "explaining": "educational", "selling": "soft-sell", "lively": "hype"}


def _lasts(sound: bytes) -> float:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sound"
        path.write_bytes(sound)
        return len(audio._run_ffmpeg(["-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], binary=True, timeout=120).stdout) / 32000


def ready(step: str, blob: bytes, options: dict) -> bytes:
    """The voice as the film is made to it: from the first sound to the last, with a short silence at both ends, so that no
    word is cut off and the person comes to rest. The service bills whole seconds, so the silence is a little shorter where that saves one."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "voice"
        path.write_bytes(blob)
        sound = np.frombuffer(audio._run_ffmpeg(["-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], binary=True, timeout=120).stdout, "<i2")
    loud = np.flatnonzero(np.abs(sound.astype(np.int32)) > 200)
    if len(loud):
        sound = sound[max(0, loud[0] - RATE // 50):loud[-1] + RATE // 20]
    speaks = len(sound) / RATE
    silence = max(0.6 * (BEFORE + AFTER), min(BEFORE + AFTER, math.ceil(speaks + 0.6 * (BEFORE + AFTER)) - speaks))
    silence = max(silence, SHORTEST - speaks)
    before = round(RATE * min(silence, BEFORE + AFTER) * BEFORE / (BEFORE + AFTER))
    whole = math.floor(RATE * (speaks + silence) + 1e-6)   # never a sample above a whole second, which would be billed as one more
    sound = np.concatenate([np.zeros(before, "<i2"), sound, np.zeros(whole - len(sound) - before, "<i2")])
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", ""))
        file.writeframes(sound.tobytes())
    return out.getvalue()


def compare(step: str, taken: dict, blob: bytes, options: dict) -> dict:
    """What the person sees or hears before the film is paid: what to `ask`, what belongs `beside` it, and a `doubt` that a program has."""
    facts = taken["facts"]
    if step == "light":
        photo, new = given.opened(taken["files"][facts["photo"]]), given.opened(blob)
        one, two = _faces(photo), _faces(new)
        like = _same_face(*(_laid(picture, found[0]["marks"], CLOSER) for picture, found in ((photo, one), (new, two)))) if one and two else 0.0
        doubt = "The face in the new picture is not the face of the photo any more." if like < SAME else \
            "The light in the new picture is as flat as before." if abs(_light(new, two[0])) < LIT else None
        return {"ask": "Open the photo and the new picture at full size, and compare the shape of the eyes, the nose and the mouth, every mole, scar and line, the age, the hair, the clothes, and any "
                       "writing. Only the light may be another one. Then show the person both, and ask whether this is still them.", "beside": [facts["photo"]], **({"doubt": doubt} if doubt else {})}
    words = facts["words"]
    said, warnings = _heard(taken["made"].get("heard"), options)
    lost = [one for one in warnings if "in another way" not in one and "nobody has checked" not in one]
    if (long_ := _lasts(ready("voice", blob, options))) > (most := words["most"]):
        lost.insert(0, f"This reading has {long_:.0f} seconds, and a film has at most {most}. Have it read again, or make the script shorter.")
    return {"ask": f"Play this voice to the person. It is {_lasts(blob):.0f} seconds long, {words['voice']} in {words['speaks']}. {' '.join([*said, *warnings])} Ask whether this person in the photo may sound so. "
                   "`again` is a new reading of the same words by the same voice. For another voice, other words or another way to say a name, make the first call again with that option: the voice is "
                   "paid again then, and the film was not.", "beside": [], **({"doubt": lost[0]} if lost else {})}



# --- the film -----------------------------------------------------------------------------------------

STANCE = np.float32([[52, 62], [108, 62], [80, 96]])   # where the eyes and the nose stand in a face that is laid upright, 160 x 170 pixels


def _laid(picture: np.ndarray, marks: np.ndarray, larger: int = 1) -> np.ndarray:
    """A face laid upright in one size, by its eyes and its nose, so that two of them can be compared."""
    way = cv2.estimateAffinePartial2D(marks[:3], STANCE * larger)[0]
    return cv2.warpAffine(picture, way, (160 * larger, 170 * larger), flags=cv2.INTER_AREA)


def _found(face_: np.ndarray, own: np.ndarray, at: tuple[int, int], half: tuple[int, int], room: tuple[int, int]) -> float:
    """How much a part of the photo's face is the same in another one, both laid `CLOSER`. It is looked for a little around its
    place, because an eye and a mouth move in a face."""
    (x, y), (wide, high), (across, down) = at, half, room
    here, there = (cv2.GaussianBlur(cv2.cvtColor(one[y - high - down:y + high + down, x - wide - across:x + wide + across], cv2.COLOR_BGR2GRAY), (0, 0), 1.5) for one in (face_, own))
    return float(cv2.matchTemplate(here, there[down:-down, across:-across], cv2.TM_CCOEFF_NORMED).max())


def _awake(face_: np.ndarray, own: np.ndarray) -> float:
    """How much the eyes of a face are as open as in the photo, by the eye that is less so: 0.8 and more for open ones, 0.5 to
    0.6 for closed ones. The rim of glasses is left out."""
    return min(_found(face_, own, (int(x), int(y)), (28, 18), (18, 16)) for x, y in STANCE[:2] * CLOSER)


def _shut(face_: np.ndarray, own: np.ndarray) -> float:
    """The same for the mouth, which is shut in most photos."""
    return _found(face_, own, (240, 381), (56, 24), (20, 26))


def _same_face(one: np.ndarray, two: np.ndarray) -> float:
    """How much two faces, both laid `CLOSER`, are one and the same between the brows and the mouth, whatever light falls on them:
    each spot is weighed against what stands around it. 0.58 to 0.9 for a photo and its film or its new light, and at most
    0.52 between two people, of ten."""
    def bare(picture):
        light = cv2.GaussianBlur(np.log(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(np.float32) + 1), (0, 0), 2)
        fine = light - cv2.GaussianBlur(light, (0, 0), 12)
        return fine / (np.sqrt(cv2.GaussianBlur(fine * fine, (0, 0), 12)) + 0.02)
    part = np.s_[34 * CLOSER:112 * CLOSER, 28 * CLOSER:132 * CLOSER]
    here, there = bare(one)[part], bare(two)[34 * CLOSER - 6:112 * CLOSER + 6, 28 * CLOSER - 6:132 * CLOSER + 6]
    return float(cv2.matchTemplate(there, here, cv2.TM_CCOEFF_NORMED).max())


MOUTH_PART = np.s_[104:150, 42:118]
TURNED_TO = 20.0               # from here on writing is another one
CLOSER = 3                     # the eyes are looked at in a face that is laid this many times larger
SAME = 0.55                    # how much of the face has to be the photo's own, in the picture with the new light and at the end of the film
FAR = 0.05                     # how far the tone of the skin can be off and be mended: 0.006 to 0.015 in the four paid films
MOVES = 8.0                    # how much the mouth changes from one look to the next: 32 and 43 in the two paid films, and a still picture has none


def _looks(film: Path, wanted: set[int]) -> dict[int, np.ndarray]:
    reader, out = cv2.VideoCapture(str(film)), {}
    try:
        for n in range(max(wanted) + 1):
            if not reader.grab():
                break
            if n in wanted:
                out[n] = reader.retrieve()[1]
    finally:
        reader.release()
    return out


def _writing(picture: np.ndarray) -> list[tuple[float, float]]:
    """Where letters stand in a photo, as shares of its width and height, the surest first. Empty also when they are too small
    to be sure. In 38 photos it found writing in each of the ten that have some, and in no other."""
    return [row["at"] for row in letters_seen.rows(picture) if row["sure"] >= 1.0] if letters_seen.seen(picture) else []


def _place(at: tuple[float, float]) -> str:
    """A place in a picture as somebody would say it."""
    x, y = at
    return f"at the {' '.join(part for part in ('upper' if y < 0.34 else 'lower' if y > 0.66 else '', 'left' if x < 0.34 else 'right' if x > 0.66 else '') if part) or 'middle'}"


def _rewritten(frame: np.ndarray, before: np.ndarray, at: tuple[float, float]) -> float:
    """How far the writing at a place is from the one in the frame `before`, at its worst spot. In the paid film with a date it
    stayed under 15 while the date was right, and it was 21 to 33 from the moment on in which it was another one."""
    high, wide = before.shape[:2]
    a, b = max(0, int((at[1] - 0.05) * high)), max(0, int((at[0] - 0.1) * wide))
    part = np.s_[a:a + int(0.1 * high), b:b + int(0.2 * wide)]
    one, two = (cv2.morphologyEx(cv2.GaussianBlur(cv2.cvtColor(p[part], cv2.COLOR_BGR2GRAY), (0, 0), 1), cv2.MORPH_TOPHAT, np.ones((15, 15), np.uint8)).astype(np.float32)
                for p in (frame, before))
    return float(np.abs(cv2.GaussianBlur(one - two, (0, 0), 2)).max())


def _calm(film: Path, own: np.ndarray, first: int, frames: int, where: list[tuple[float, float]]) -> tuple[int | None, dict[tuple[float, float], int]]:
    """The frame for the cover: open eyes, a closed mouth as in the photo, and its writing as it was at the start. And for each
    piece of writing the first frame in which it looks like another one. The whole film is looked at, frame by frame, so that
    none of them is kept."""
    best, reader, step = (-9.0, None), cv2.VideoCapture(str(film)), max(1, (frames - first) // 160)
    start, turned = None, {}
    try:
        for n in range(frames):
            if not reader.grab():
                break
            if n < first or (n - first) % step:
                continue
            frame = reader.retrieve()[1]
            start = frame if start is None else start
            other = [_rewritten(frame, start, at) for at in where]
            turned |= {at: n for at, far in zip(where, other) if far >= TURNED_TO and at not in turned}
            if not (one := _faces(frame)):
                continue
            near = _laid(frame, one[0]["marks"], CLOSER)
            like = 2 * min(0.85, _awake(near, own)) + 2 * _shut(near, own) - 2 * (max(other, default=0.0) > 0.75 * TURNED_TO)
            best = max(best, (like, n), key=lambda one: one[0])
    finally:
        reader.release()
    return best[1], turned


def _tones(photo: np.ndarray, frames: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray | None, float]:
    """How far each colour of the film has to go to be the photo's again, for each lightness and both tones, and how far the
    skin was off. The model turns skin warmer. The way back is learned on the face, laid over the photo's by its eyes and
    nose, and on the ground where it shows the same thing. It goes by the colour and not by the place, so it leaves no seam,
    it is one table for the whole film, so nothing flickers, and it never touches the lightness."""
    high, wide = photo.shape[:2]
    mine = _faces(photo)
    if not mine:
        return None, 0.0
    base, seen, way, skins = _yuv(cv2.GaussianBlur(photo, (0, 0), max(1.0, wide / 150))), [], [], []
    for frame, marks in frames:
        soft = _yuv(cv2.GaussianBlur(frame, (0, 0), max(1.0, wide / 150)))
        over = cv2.warpAffine(base, cv2.estimateAffinePartial2D(mine[0]["marks"][:3], marks[:3])[0], (wide, high), borderMode=cv2.BORDER_REPLICATE)
        eyes, skin = float(np.linalg.norm(marks[1] - marks[0])), np.zeros((high, wide), np.uint8)
        centre = (marks[0] + marks[1]) / 2 + (0, 0.15 * eyes)
        cv2.ellipse(skin, (tuple(map(float, centre)), (1.7 * eyes, 2.0 * eyes), 0), 1, -1)
        on_face = (skin > 0) & (np.abs(soft[..., 0] - over[..., 0]) < 0.08)
        around = cv2.dilate(skin, np.ones((3, 3), np.uint8), iterations=max(1, int(eyes))) == 0
        still = around & (np.abs(soft - base).max(axis=2) < 0.05)
        for where, there, step in ((on_face, over, 5), (still, base, 23)):
            seen.append(soft[where][::step])
            way.append((there - soft)[where][::step, 1:])
        skins.append(way[-2])
    seen, way, skins = np.concatenate(seen), np.concatenate(way), np.concatenate(skins)
    if len(skins) < 500:
        return None, 0.0
    steps = np.clip((seen * (24, 64, 64)).astype(int), 0, (23, 63, 63)) @ (4096, 64, 1)
    count = np.bincount(steps, minlength=24 * 4096)
    known = np.flatnonzero(count >= 20)
    at, off = (np.stack([np.bincount(steps, one, 24 * 4096)[known] / count[known] for one in values.T], axis=1) for values in (seen, way))
    weight = np.minimum(count[known] / np.percentile(count[known], 60), 1)
    grid = np.stack(np.meshgrid(*[np.linspace(0, 1, CUBE)] * 3, indexing="ij"), axis=-1).reshape(-1, 3)   # each red, green and blue
    colours = _yuv(grid[:, None, ::-1].astype(np.float32), 1.0)[:, 0]
    table = np.zeros((len(grid), 2))
    for n in range(0, len(grid), 4096):
        near = np.exp(-(((colours[n:n + 4096, None] - at[None]) / (0.15, 0.03, 0.03)) ** 2).sum(axis=2) / 2) * weight
        table[n:n + 4096] = (near @ off) / (near.sum(axis=1, keepdims=True) + 0.05)   # nothing where no such colour was seen
    table = np.clip(table, -0.05, 0.05)
    red, blue = 1.5748 * table[:, 1], 1.8556 * table[:, 0]
    moved = grid + np.stack([red, -(0.2126 * red + 0.0722 * blue) / 0.7152, blue], axis=1)
    return np.clip(moved, 0, 1), float(np.linalg.norm(np.median(skins, axis=0)))


CUBE = 33


def _yuv(picture: np.ndarray, white: float = 255.0) -> np.ndarray:
    """Lightness and two tones, each from 0 to 1, with the middle of the tones at one half."""
    b, g, r = (picture[..., n].astype(np.float32) / white for n in range(3))
    light = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return np.stack([light, (b - light) / 1.8556 + 0.5, (r - light) / 1.5748 + 0.5], axis=-1)


def _cube(path: Path, table: np.ndarray) -> Path:
    """The table as ffmpeg reads one: red goes fastest."""
    rows = table.reshape(CUBE, CUBE, CUBE, 3).transpose(2, 1, 0, 3).reshape(-1, 3)
    path.write_text(f"LUT_3D_SIZE {CUBE}\n" + "\n".join("%.6f %.6f %.6f" % tuple(row) for row in rows) + "\n")
    return path


def _level(film: Path) -> np.ndarray:
    """How loud the film is, in dB, for each hundredth of a second."""
    raw = audio._run_ffmpeg(["-v", "error", "-i", str(film), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], binary=True, timeout=300).stdout
    sound = np.frombuffer(raw, np.float32)
    sound = sound[:len(sound) // 160 * 160].reshape(-1, 160)
    return 20 * np.log10(np.sqrt((sound.astype(np.float64) ** 2).mean(axis=1)) + 1e-6)


def _speech(level: np.ndarray) -> tuple[float, float]:
    """The seconds in which somebody speaks: from the first to the last tenth of a second that is not far under the loud parts."""
    floor = max(float(np.percentile(level, 95)) - 30, -60)
    loud = np.convolve((level > floor).astype(float), np.ones(5) / 5, "same") > 0.7
    at = np.flatnonzero(loud)
    return (float(at[0]) / 100, float(at[-1] + 1) / 100) if len(at) else (0.0, 0.0)


def finish(source: bytes, answer: dict[str, bytes], options: dict, ending: str) -> dict:
    """The film as the person gets it, with a picture for its cover, and what could be proved of it here."""
    photo = given.opened(answer.get("light") or source)   # what the film was made from
    sent = photo.shape[1] / photo.shape[0]
    with tempfile.TemporaryDirectory() as folder:
        film, out = Path(folder) / "film.mp4", Path(folder) / f"out.{ending}"
        film.write_bytes(answer.get("film") or answer["draft"])
        try:
            facts = given.measured(film)
        except Unusable:
            raise Unusable("the film that the service sent cannot be opened", "Report this fault. The paid file is kept.") from None
        if not facts["sound"]:
            raise Unusable("the film that the service sent has no sound", "Report this fault. The paid file is kept.")
        fps, frames, wide, high = facts["fps"], facts["frames"], facts["width"], facts["height"]
        level = _level(film)
        begins, ends = _speech(level)
        if ends <= begins:
            raise Unusable("nobody speaks in the film that the service sent", "Report this fault. The paid file is kept.")
        across, tall, exact = _size(photo.shape[1], photo.shape[0], options["quality"])
        photo = _middle(photo, wide, high)
        whole = not options.get("script")   # a recording is the person's own, with every silence in it
        early = max(0, min(frames - 1, int((begins - 0.08) * fps)))   # the last frame before the voice
        wait = 0 if whole else max(0, min(early, int((begins - 0.5) * fps)))   # a film may start later within the silence before the first word
        wanted = {0} | set(range(wait, 0 if whole else early + 1)) | set(np.linspace(0, frames - 1, min(frames, 48)).astype(int).tolist()) | set(range(max(0, frames - int(fps)), frames, 3))
        looks = _looks(film, wanted)
        found = {n: _faces(frame) for n, frame in looks.items()}
        faces = {n: one[0]["marks"] for n, one in found.items() if one}
        mine = _faces(photo)
        last = min(frames, math.ceil((ends + 0.7) * fps)) if frames / fps - ends > 1.0 and not whole else frames
        first, cover, same, off, table, turned = wait, wait, 1.0, 0.0, None, {}
        where = [tuple(at) for at in options.get("writing") or ()]
        if mine and faces:
            near = _laid(photo, mine[0]["marks"], CLOSER)
            if not whole:   # where the eyes are open, and the mouth as calm as it gets there
                early_ = {n: _laid(looks[n], faces[n], CLOSER) for n in faces if wait <= n <= early}
                awake = {n: 2 * _awake(one, near) + 0.3 * _shut(one, near) for n, one in early_.items()}
                first = max(awake, key=lambda n: (round(awake[n], 2), -n), default=wait)
            calm, turned = _calm(film, near, first, last, where)
            cover = cover if calm is None else calm
            spread = [n for n in faces if n >= first]
            same = float(np.percentile([_same_face(_laid(looks[n], faces[n], CLOSER), near) for n in spread[-len(spread) // 4:]], 80))   # a head that turns away is no other head
            table, off = _tones(photo, [(looks[n], faces[n]) for n in spread[:: max(1, len(spread) // 16)]])
            if off > FAR:   # not the drift of the model, but another picture, such as a film in color of a gray photo
                table = None
        start, stop = first / fps, last / fps
        colour = f"scale=in_color_matrix={facts['matrix']}:in_range=auto,format=gbrpf32le,lut3d=file={_cube(Path(folder) / 'back.cube', table)}:interp=tetrahedral," if table is not None else ""
        if exact:   # the model's own size is a few pixels off, such as 1088 x 1904
            inner = min(wide, math.floor(high * across / tall / 2) * 2), min(high, math.floor(wide * tall / across / 2) * 2)
            across, tall = (across, tall) if abs(min(inner) / min(across, tall) - 1) < 0.05 else inner
        else:
            inner = across, tall = wide // 2 * 2, high // 2 * 2
        fit = f"crop={inner[0]}:{inner[1]},scale={across}:{tall}:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1"
        voice = Path(folder) / "voice.wav"
        long_ = stop - start
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:a:0", "-af", f"atrim={start:.4f}:{stop:.4f},asetpts=PTS-STARTPTS,aresample={HZ},"
                           f"apad=whole_dur={long_:.4f},afade=t=in:d=0.01,afade=t=out:st={max(0.0, long_ - 0.03):.4f}:d=0.03", "-ac", "2", "-c:a", "pcm_s16le", str(voice)], timeout=600)
        ready = Path(folder) / "ready.wav"
        audio.loudnorm(voice, ready, target=LOUD)
        loud, _ = audio._converge_loudness(ready, target_lufs=LOUD, tol_lu=0.5)
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-i", str(ready), "-map", "0:v:0", "-map", "1:a:0", "-vf",
                           f"trim=start_frame={first}:end_frame={last},setpts=PTS-STARTPTS,{colour}{fit}", "-fps_mode", "passthrough", "-c:v", "libx264", "-profile:v", "high", "-preset", "medium",
                           "-crf", "17", "-maxrate", RATES[options["quality"]], "-bufsize", RATES[options["quality"]], "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", "-c:a", "aac", "-b:a", "192k",
                           "-t", f"{long_:.4f}", "-map_metadata", "-1", "-movflags", "+faststart", str(out)], timeout=1800)
        blob, done = out.read_bytes(), given.measured(out)
        still = _looks(out, {cover - first}).get(cover - first)
        picture = cv2.imencode(".jpg", still if still is not None else photo, [cv2.IMWRITE_JPEG_QUALITY, 94])[1].tobytes()
    said = [f"The film is {done['seconds']:.1f} seconds long, {done['width']} x {done['height']} pixels, and the JPG beside it is a picture for its cover."]
    warnings = ["The film has other colors than the photo. Compare the two before you use it."] if off > FAR else []
    if where:
        at, n = next(iter(turned.items()), (where[0], None))
        warnings.append(f"The photo has writing in it, {_place(at)}." + (f" In the film it is no longer the same from about {talking_words.clock((n - first) / fps)} on. Do not publish it before you have looked."
                                                                         if n is not None else " Look there before you publish."))
    warnings += _doubts(sent, looks, faces, found, level, (begins, ends), facts, same)
    measured = {"width": done["width"], "height": done["height"], "fps": done["fps"], "frames": done["frames"], "seconds": done["seconds"], "speech_from": round(begins - start, 2),
                "speech_to": round(ends - start, 2), "lufs": loud.get("integrated_lufs"), "true_peak_db": loud.get("true_peak_db"), "same_face": round(same, 2), "skin_was_off": round(off, 3)}
    if options.get("script"):
        told, more = _heard(answer.get("heard"), options)
        if "voice" in answer and not _same_voice(level, answer["voice"], options):
            more = ["The sound of the film is not the voice that was heard before. Listen to the whole film with the script in your hand.", *more]
        said, warnings, measured = [*said, *told], [*more, *warnings], {**measured, "words_checked": "heard" in answer}
    if table is not None and off > 0.004:
        said.append("The skin had come back in another tone than in the photo, and it has the photo's tone again.")
    return {"blob": blob, "ending": ending, "suffix": SUFFIX, "beside": {"jpg": picture}, "measured": measured, "said": said, "warnings": warnings, "also": []}


def _same_voice(level: np.ndarray, voice: bytes, options: dict) -> bool:
    """Whether the film speaks with the very voice that it was made to: the words were checked there."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "voice.wav"
        path.write_bytes(ready("voice", voice, options))
        own = np.maximum(_level(path), -60)
    film = np.maximum(level, -60)
    if len(film) < 0.95 * len(own):
        return False
    near = [np.corrcoef(own[max(0, -by):][:n], film[max(0, by):][:n])[0, 1] for by in range(-30, 31, 2) if (n := min(len(own) - max(0, -by), len(film) - max(0, by))) > 50]
    return max(near, default=0.0) > 0.85


def _heard(blob: bytes | None, options: dict) -> tuple[list[str], list[str]]:
    """What the transcript of the film proves of the words."""
    if blob is None:
        return [], ["No transcript was made of this voice, so nobody has checked whether every word is said. Listen to it with the script in your hand."]
    said = json.loads(blob.decode("utf-8"))
    text, _ = talking_words.plain(talking_words.script_of(options["script"]))
    spoken, by_ear, _ = talking_words.spoken_as(text, options.get("say"))
    language = str(options["language"]).casefold()
    if not said.get("words"):
        return [], ["The transcript of this voice has no words in it. Listen to it before you use it."]
    found = talking_words.heard(spoken, said["words"], language, by_ear)
    if by_ear and not found["lost"] + found["near"]:   # the person counts the words of the script, and not how they sound
        found["words"] = talking_words.count(text)
    one, more = talking_words.told(found, language.startswith("ja"))
    return [one], more


def _doubts(sent: float, looks: dict, faces: dict, found: dict, level: np.ndarray, speech: tuple[float, float], facts: dict, same: float) -> list[str]:
    """What looks wrong in the film and can be seen without anybody listening."""
    out, order = [], sorted(looks)
    if len(faces) < 0.8 * len(looks):
        out.append("In some parts of the film no face can be seen. Watch it before you use it.")
    elif same < SAME:
        out.append("Towards the end the face is less like the one in the photo. Compare the two before you use the film.")
    spread = [n for n in order if n in faces]
    mouths = [_laid(looks[n], faces[n])[MOUTH_PART].astype(np.float32) for n in spread]
    moves = [float(np.abs(a - b).mean()) for a, b in zip(mouths, mouths[1:])]
    if moves and np.median(moves) < MOVES:
        out.append("The mouth hardly moves in this film. Watch it before you use it.")
    if len(level) / 100 - speech[1] < 0.04:
        out.append("The voice goes on to the very end of the film, so the last word can be cut. Listen to the end.")
    inside = level[int(speech[0] * 100):int(speech[1] * 100)]
    quiet = longest = 0
    for one in inside < -50:
        quiet = quiet + 1 if one else 0
        longest = max(longest, quiet)
    if longest > 200:
        out.append(f"There is a pause of {longest / 100:.1f} seconds in the middle of the film.")
    if abs(sent / (facts["width"] / facts["height"]) - 1) > 0.04:
        out.append("The film has another shape than the photo that was sent. Look whether the head is whole.")
    return out

