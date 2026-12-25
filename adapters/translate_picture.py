"""Put a finished ad into other languages: read its words and check the translations before anything has a price, say what
each picture asks for, and put the finished ones together. Nothing here opens a network but the first fetch of the reader.

The model draws the whole ad anew. Only the places where words stand are taken from it: the photo, the product and its label
stay the ad's own pixels. Then every picture is read once more and compared with what was agreed (`picture_words.py`)."""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
from pathlib import Path

import cv2
import numpy as np

from adapters import given, paths, picture_words, reader

Unusable = given.Unusable
MADE = "picture"
SUFFIX = "translated"
SLOW = True                                # a large ad in many languages takes minutes here, so the runner does the work beside the call
LARGEST = 16_000_000                       # pixels: above that this computer would need more memory than many have
FEWEST, LEAST, MOST = 480, 1360, 2048      # the long side: the smallest ad that is taken, and between which two sizes it is drawn
STEP, PIXELS, SLIM = 16, 655_360, 3.0      # what the model takes: sides in whole steps, at least so many pixels, and no longer than this for its width
LANGUAGES = 10                             # how many one call takes
HEAVY = 9_000_000                          # a larger PNG is sent as a very good JPEG
PLACE = 0.25                               # how far around a line its place reaches, by its height
KEPT = 0.0                                 # the reader marks a line with some room around it already, so a kept one needs no more
NEXT = 1.3                                 # what was drawn anew together with a line, such as its button, ends within this distance of it, by its height
SAME_PLACE = 0.6                           # so far around a kept line, by its height, it still counts as standing in its place
OTHER, WIDE = 16.0, 0.35                   # how far colors differ before a part next to the words was drawn anew too, and how large such a part is, by the height of a line
ROUGH, NEARLY = 1.6, 11.0                  # how much a ground may vary from pixel to pixel and still be plain, and how near to it a color is taken for it
STRETCHED = 2.2                            # a line longer than this for each of its letters, by its height, was not read
SHADE = 7.0                                # how far a color may lie from the ground of a button and still be part of it
CLOSE = 800                                # the long side at which one line is read by itself
COUNTRIES = {"pt": "pt-BR for Brazil or pt-PT for Portugal", "es": "es-MX for Mexico or es-ES for Spain"}   # one name and two ways of speaking, and a buyer hears the difference
APART = 14.0                               # how far the two pictures may differ around the words before a joint can be seen
FONT = "inter-variable.ttf"


# --- what the person gives --------------------------------------------------------------------------

def _languages(said: str) -> list[str]:
    names = {name.casefold(): name for name in picture_words.NAMES}
    out = []
    for one in dict.fromkeys(part.strip().casefold() for part in re.split(r"[,;\s]+", said) if part.strip()):
        if one not in names:
            raise Unusable(f"the languages are codes of languages in Latin letters, and \"{one}\" is none of them",
                           f"Take one of {', '.join(picture_words.NAMES)}. Others are not offered, because the words of the finished picture could not be checked.", field="languages")
        out.append(names[one])
    if not 1 <= len(out) <= LANGUAGES:
        raise Unusable(f"one call takes 1 to {LANGUAGES} languages", "Name some of them now and the others in a second call.", field="languages")
    return out


def _agains(said: str | None, languages: list[str]) -> dict[str, int]:
    """Which try of a language `--again` asks for. One that it does not name takes the newest that there is."""
    out = {}
    for one in filter(None, re.split(r"[,;\s]+", said or "")):
        name, _, times = one.partition("=")
        name = next((language for language in languages if language.casefold() == name.casefold()), None)
        if name is None or not re.fullmatch(r"[2-9]?", times):
            raise Unusable("`--again` names one of the languages of this call, and the third time it says \"=3\"", f"Name one of {', '.join(languages)}, such as {languages[0]} or {languages[0]}=3.", field="again")
        out[name] = int(times or 2)
    return out


def _opened(blob: bytes) -> tuple[bytes, np.ndarray]:
    if given.is_clip(blob):
        raise Unusable("this command takes one still picture, and the file is a video", "Save the frame with the words as a picture, or take a tool that translates the voice of a video.")
    if not given.is_picture(blob):
        raise Unusable(*given.UNREAD)
    ad = given.upright(blob)
    picture = given.opened(ad)
    high, wide = picture.shape[:2]
    if picture.shape[2] == 4:
        if (picture[:, :, 3] < 250).any():
            raise Unusable("the picture has see-through parts", "Give the ad as people see it, on its ground.")
        picture = picture[:, :, :3].copy()
    if high * wide > LARGEST:
        raise Unusable(f"the picture has {wide} x {high} pixels, more than the {LARGEST // 1_000_000} megapixels that this command takes", "Give a smaller copy. A phone shows an ad with 1080 pixels.")
    if max(high, wide) < FEWEST:
        raise Unusable(f"the picture has {wide} x {high} pixels, too few to read small print in it", "Give the ad as large as it exists.")
    if max(high, wide) > SLIM * min(high, wide):
        raise Unusable("the picture is more than three times as long as it is wide", "Cut it into parts, or give another format of the ad.")
    return ad, picture


def _drawn_at(wide: int, high: int) -> tuple[int, int]:
    """The size at which the model draws an ad of this size: its shape, in whole steps."""
    scale = min(max(max(wide, high), LEAST), MOST) / max(wide, high)
    scale = max(scale, math.sqrt(PIXELS / (wide * high)) * 1.01)
    sides = [max(STEP, round(side * scale / STEP) * STEP) for side in (wide, high)]
    if max(sides) > SLIM * min(sides):   # rounding made it a little too slim
        sides[sides.index(min(sides))] += STEP
    return sides[0], sides[1]


def _template(texts: list[str], languages: list[str]) -> str:
    return json.dumps({"keep": [], "lines": [{"original": text, **dict.fromkeys(languages, "")} for text in texts]}, ensure_ascii=False)


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(one, str) and one.strip() for one in value)


FORM = 'The file is {"keep": ["words that stay"], "lines": [{"original": "...", "de": "..."}]}, with every text in quotation marks.'


def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """The words themselves in the place of the path of their file, so that the work beside the call has them. Nothing of the
    options decides what a use is: each picture knows its own words."""
    if options.get("words"):
        path = Path(options["words"]).expanduser()
        try:
            options["words"] = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            options["words"] = f"{GONE}{path.absolute()}"
    return {}


GONE = "no file: "


def _words(told: str, languages: list[str]) -> tuple[list[dict], list[str]]:
    """The lines and the kept words of the file, with every translation that this call needs."""
    if told.startswith(GONE):
        raise Unusable("`--words` names a text file that exists", f"Give its path. The command looked for {told[len(GONE):]}. When the file is gone, the list that came with finished "
                       "pictures, `...words.json`, holds the agreed lines.", field="words")
    try:
        told = json.loads(told)
    except ValueError as e:
        raise Unusable(f"`--words` is a JSON file ({e})", FORM, field="words") from None
    lines, keep = (told.get("lines"), told.get("keep") or []) if isinstance(told, dict) else (None, None)
    if not isinstance(lines, list) or not lines or not all(isinstance(line, dict) and isinstance(line.get("original"), str) and line["original"].strip() for line in lines) \
            or not (keep == [] or _strings(keep)):
        raise Unusable("the file of words has `lines`, each with its `original`, and `keep`, a list of words", FORM, field="words")
    missing = [f"{language}: \"{line['original']}\"" for language in languages for line in lines if not isinstance(line.get(language), str) or not line[language].strip()]
    if missing:
        raise Unusable("every line of the file has a translation in every language, as a text", f"Write what is missing for {'; '.join(missing[:12])}.", field="words")
    for language in languages:
        for line in lines:
            if odd := [c for c in line[language] if c.isalpha() and ord(c) > 0x24F]:
                raise Unusable(f"the {picture_words.NAMES[language]} line \"{line[language]}\" has letters that cannot be checked in the picture, such as {odd[0]}",
                               "Write it in Latin letters.", field="words")
    one = lambda text: " ".join(text.split())   # a line break in the file is where the file was wrapped, and the model breaks the lines itself
    both = {picture_words.packed(line["original"]) for line in lines if any(one(line["original"]) != one(line[language]) for language in languages)} & {picture_words.packed(text) for text in keep}
    if both:
        same = next(line["original"] for line in lines if picture_words.packed(line["original"]) in both)
        raise Unusable(f"\"{same}\" stands in `lines` with a translation and in `keep`, and the two places in the picture cannot be told apart",
                       "Leave it as it is in both places, or take a tool in which you mark the place. Tell the person why.", field="words")
    for language in languages:
        if all(one(line["original"]) == one(line[language]) for line in lines):
            raise Unusable(f"at least one line is another one in {picture_words.NAMES[language]}", f"Is the ad in {picture_words.NAMES[language]} already? Then leave this language out. Else write its translations.", field="words")
    return [{"original": one(line["original"]), **{language: one(line[language]) for language in languages}} for line in lines], [one(text) for text in keep]


# --- before the price --------------------------------------------------------------------------------

def _read(picture: np.ndarray, sizes: tuple[int, ...] = reader.LONG[:2]) -> list[list[dict]]:
    return [picture_words.rows(found) for found in reader.looks(picture, sizes)]


def _first(reads: list[list[dict]]) -> list[str]:
    """The lines of the ad for a file to fill in, from the look that found the most letters."""
    best = max(reads, key=lambda found: sum(len(row["text"]) * row["sure"] for row in found))
    return [row["text"] for row in best if sum(c.isalnum() for c in row["text"]) and row["sure"] > 0.3]


def _unnamed(reads: list[list[dict]], texts: list[str], keep: list[str]) -> list[str]:
    """What stands in the ad and in neither list, as far as the reader is certain of it."""
    out = []
    for found in reads:
        for row, belongs in zip(found, picture_words.sorted_to(found, texts, keep), strict=True):
            if belongs is None and row["sure"] >= picture_words.CERTAIN and (sum(c.isalnum() for c in row["text"]) > 2 or re.search(r"\d", row["text"])):
                out.append(row["text"])
    return list(dict.fromkeys(out))


def _never_seen(reads: list[list[dict]], texts: list[str]) -> list[str]:
    """The texts of which the reader found no word."""
    seen = {word for found in reads for row in found for word in picture_words.units(row["text"])}
    whole = ["".join(picture_words.packed(row["text"]) for row in found) for found in reads]
    return [text for text in texts if not any(word in seen or (len(word) > 3 and any(word in one for one in whole)) for word in picture_words.units(text))]


def _prompt(lines: list[dict], keep: list[str], language: str) -> str:
    changes = [line for line in lines if line["original"] != line[language]]
    said = lambda text: text.replace('"', "”")   # the quotation marks around a text belong to the prompt
    listed = "\n".join(f"{n}. \"{said(line['original'])}\" becomes \"{said(line[language])}\"" for n, line in enumerate(changes, 1))
    stays = [*keep, *(line["original"] for line in lines if line["original"] == line[language])]
    return (f"Edit this finished ad. Replace its words with their {picture_words.NAMES[language]} version and change nothing else.\n\n{listed}\n\n"
            "Write each new text letter for letter as it stands between the quotation marks, with every accent, number and sign, once, in the place of the old one. "
            "Keep its typeface, weight, color, slant, alignment and line spacing. Where the new text is longer, break the line at a space or set it a little smaller, "
            "so that it stays in the room of the old one and covers nothing new. Break it so that the lines are about equally long and no word stands alone in the last one. "
            + (f"These words are printed on the product or are names and stay exactly as they are: {', '.join(stays)}. " if stays else "")
            + "The photo, the product, its label, the shapes, the badges, the buttons, the colors and the crop stay exactly as they are. Add no other text.")


def _asks(picture: np.ndarray, lines: list[dict], keep: list[str], languages: list[str], again: dict[str, int], done: list[str] = ()) -> dict[str, dict]:
    """What each picture asks for, by the id of its step. The id holds the words, so a changed line is another picture. Of a
    picture that was made more than once the newest counts (`done`), or a rejected one would come back."""
    wide, high = _drawn_at(picture.shape[1], picture.shape[0])
    out = {}
    for language in languages:
        prompt = _prompt(lines, keep, language)
        mark = f"{language.lower()}-{hashlib.sha256(prompt.encode()).hexdigest()[:8]}"
        made = [int(one[len(mark) + 1:] or 1) for one in done if one == mark or re.fullmatch(rf"{re.escape(mark)}-[2-9]", one)]
        turn = again.get(language) or max(made, default=1)
        out[mark if turn == 1 else f"{mark}-{turn}"] = {"language": language, "job": {"prompt": prompt, "size": f"{wide}x{high}"}}
    return out


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The ad and its words, checked. Without a file of words, the refusal holds one to fill in."""
    ad, picture = _opened(blob)
    languages = _languages(options["languages"])
    again = _agains(options.get("again"), languages)
    if not options.get("words"):
        texts = _first(_read(picture))
        if not texts:
            raise Unusable("no words were found in this picture", "Look at it. When there are words, write them into a file for `--words` yourself: " + _template(["..."], languages))
        where = [picture_words.NAMES[language] for language in languages if language in COUNTRIES]
        raise Unusable("the translations come before the price, and the person reads them first",
                       "Nothing was paid. " + (f"Ask first for which country the {' and the '.join(where)} is, unless you know it: {', '.join(COUNTRIES[language] for language in languages if language in COUNTRIES)}. " if where else "") + "Look at the ad and save this as a file such as ad-words.json. Join the lines of one sentence, mend what was read wrong, move what is printed on the "
                       "product, brand names and web addresses to `keep`, and write each translation. Then read each line beside the first one: a promise that became bigger or another one, such as 36 hours of handwork "
                       "for 36 hours in the making, is wrong. Mend it, and show the person a line that you are not sure of. Then make the call again with --words and its path. " + _template(texts, languages), field="words")
    lines, keep = _words(options["words"], languages)
    texts = [line["original"] for line in lines]
    reads = _read(picture)
    if odd := _unnamed(reads, texts, keep):
        raise Unusable("every word of the ad stands in `lines` or in `keep`, and these do not: " + "; ".join(f"\"{one}\"" for one in odd[:12]),
                       "Look at the ad. Add each of them to `lines` with its translations, or to `keep` when it has to stay. A pattern that was taken for letters goes to `keep` too.", field="words")
    warnings = [f"The reader did not find \"{text}\" in the ad, so this line cannot be checked afterwards. Compare it by eye." for text in _never_seen(reads, [*texts, *keep])]
    for language in languages:
        for n, line in enumerate(lines, 1):
            before, after = picture_words.numbers(line["original"]), picture_words.numbers(line[language])
            if before != after:
                gone, new = (", ".join(picture_words.written(text, one - other)) for text, one, other in ((line["original"], before, after), (line[language], after, before)))
                warnings.append(f"The {picture_words.NAMES[language]} line {n} has other numbers than the ad: {gone or 'nothing'} became {new or 'nothing'}. Say why, or mend the file.")
    small = _sent(picture)
    shown = [f"{picture_words.NAMES[language]}: " + " / ".join(f"\"{line['original']}\" becomes \"{line[language]}\"" for line in lines if line["original"] != line[language]) + "." for language in languages]
    for n, language in enumerate(languages):
        if same := [line["original"] for line in lines if line["original"] == line[language] and any(line["original"] != line[one] for one in languages)]:
            shown[n] += f" In {picture_words.NAMES[language]} this stays: {', '.join(same)}."
    stays = list(dict.fromkeys([*keep, *(line["original"] for line in lines if all(line["original"] == line[language] for language in languages))]))
    if stays:
        shown.append(f"These stay as they are: {', '.join(stays)}.")
    return {"blob": ad, "ending": given.ending(ad), "kind": "picture", "gives": ("jpg",), "beside": [*(f"{language}.png" for language in languages), "words.json"],
            "files": {f"ad.{small[0]}": small[1]}, "asks": {}, "shown": shown, "warnings": warnings,
            "say": {"languages": languages, "again": again, "size": [picture.shape[1], picture.shape[0]]}, "knows": {"lines": lines, "keep": keep, "converted": ad != blob}}


def _sent(picture: np.ndarray) -> tuple[str, bytes]:
    """The ad at the size at which it is drawn, so that the answer lies on it."""
    size = _drawn_at(picture.shape[1], picture.shape[0])
    small = picture if size == picture.shape[1::-1] else cv2.resize(picture, size, interpolation=cv2.INTER_AREA if size[0] < picture.shape[1] else cv2.INTER_CUBIC)
    blob = cv2.imencode(".png", small)[1].tobytes()
    return ("png", blob) if len(blob) < HEAVY else ("jpg", cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 97])[1].tobytes())


def steps(known: list[dict], taken: dict, options: dict, done: list[str]) -> list[dict]:
    """One paid picture for each language, and of those that were made more than once the newest."""
    say, lines, keep = taken["say"], taken["knows"]["lines"], taken["knows"]["keep"]
    taken["asks"] = asks = _asks(np.empty((*say["size"][::-1], 1), np.uint8), lines, keep, say["languages"], say["again"], done)
    for name, ask in asks.items():
        code = ask["language"].lower()
        if name not in done and any(one.split("-")[0] == code.split("-")[0] and one not in asks for one in done):
            taken["warnings"].append(f"A {picture_words.NAMES[ask['language']]} picture was paid for before, with other words or as an earlier try. It stays in the workspace, and this is a new one.")
    return [{**known[0], "id": name, "what": f"the {picture_words.NAMES[ask['language']]} picture"} for name, ask in asks.items()]


def request(step: str, taken: dict, options: dict) -> dict:
    return {**taken["asks"][step]["job"], "pictures": [{"input": next(iter(taken["files"]))}]}


# --- the finished pictures --------------------------------------------------------------------------

def _place(shape: tuple, row: dict, more: float) -> np.ndarray:
    """Where a line stands, with some room around it."""
    out = np.zeros(shape[:2], np.uint8)
    cv2.fillConvexPoly(out, cv2.convexHull(np.concatenate(row["corners"])).astype(np.int32), 1)
    reach = max(3, int(row["high"] * more)) if more else 0
    return cv2.dilate(out, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8))


def _places(shape: tuple, rows: list[dict], more: float = PLACE) -> np.ndarray:
    out = np.zeros(shape[:2], np.uint8)
    for row in rows:
        out |= _place(shape, row, more)
    return out


def _laid(ad: np.ndarray, drawn: np.ndarray, words: np.ndarray) -> np.ndarray:
    """The drawn picture moved so that it lies on the ad, by what both show outside the words. It is left alone where they
    show too little to tell, or where moving it brings nothing."""
    high, wide = ad.shape[:2]
    scale, free = 1000 / max(high, wide), 1 - words
    small = [cv2.cvtColor(cv2.resize(one, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY) for one in (ad, drawn)]
    look = cv2.resize(free * 255, small[0].shape[::-1], interpolation=cv2.INTER_NEAREST)
    sift = cv2.SIFT_create(4000)
    (points, marks), (others, theirs) = (sift.detectAndCompute(one, look) for one in small)
    if marks is None or theirs is None or min(len(marks), len(theirs)) < 12:
        return drawn
    pairs = [pair[0] for pair in cv2.BFMatcher().knnMatch(theirs, marks, k=2) if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance]
    here = np.float32([others[pair.queryIdx].pt for pair in pairs]).reshape(-1, 2) / scale
    there = np.float32([points[pair.trainIdx].pt for pair in pairs]).reshape(-1, 2) / scale
    near = np.linalg.norm(here - there, axis=1) < 0.03 * max(high, wide)
    if near.sum() < 12:
        return drawn
    move, _ = cv2.estimateAffine2D(here[near], there[near], ransacReprojThreshold=max(2.0, 1.5 / scale))
    if move is None or abs(np.linalg.det(move[:, :2]) - 1) > 0.04:
        return drawn
    moved = cv2.warpAffine(drawn, move, (wide, high), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    off = [float(cv2.absdiff(one, ad)[free > 0].mean()) for one in (drawn, moved)]
    return moved if off[1] < off[0] else drawn


def _lab(picture: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(picture.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)


def _filled(field: np.ndarray, known: np.ndarray) -> np.ndarray:
    """A field that is known in some places, carried smoothly into the others: from near by where that is known, and from
    further away where it is not."""
    shape = field.shape[1::-1]
    if min(shape) < 4 or known.all():
        return field * known[..., None] + (field * known[..., None]).sum(axis=(0, 1)) / max(float(known.sum()), 1e-6) * (1 - known[..., None])
    small = tuple(max(1, side // 2) for side in shape)
    weight = cv2.resize(known, small, interpolation=cv2.INTER_AREA)
    down = cv2.resize(field * known[..., None], small, interpolation=cv2.INTER_AREA).reshape(*small[::-1], -1) / np.maximum(weight, 1e-6)[..., None]
    up = cv2.resize(_filled(down * (weight > 1e-4)[..., None], np.minimum(1, weight * 4) * (weight > 1e-4)), shape, interpolation=cv2.INTER_LINEAR).reshape(field.shape)
    return field * known[..., None] + up * (1 - known[..., None])


def _shape(lab: np.ndarray, row: dict) -> np.ndarray | None:
    """The plain shape that a line stands on, such as a button or a badge, filled. None when it stands on the picture itself."""
    tight = _place(lab.shape, row, 0.0)
    band = (cv2.dilate(tight, np.ones((2 * max(2, int(0.2 * row["high"])) + 1,) * 2, np.uint8)) > 0) & (tight == 0)
    if not band.any():
        return None
    color = np.median(lab[band], axis=0)
    if np.median(np.linalg.norm(lab[band] - color, axis=1)) > 3:
        return None
    same = ((np.linalg.norm(lab - color, axis=2) < SHADE) | (tight > 0)).astype(np.uint8)
    _, parts, facts, _ = cv2.connectedComponentsWithStats(same, connectivity=4)
    n = int(np.bincount(parts[tight > 0]).argmax())
    x, y, wide, high, area = facts[n]
    if x < 2 or y < 2 or x + wide > lab.shape[1] - 2 or y + high > lab.shape[0] - 2 or wide * high > 0.25 * parts.size:
        return None
    if area < 0.5 * wide * high:   # a card with a photo on it is no plain shape
        return None
    out = np.zeros(parts.shape, np.uint8)
    cv2.drawContours(out, cv2.findContours((parts == n).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], -1, 1, -1)
    return out if out.sum() > 0.7 * wide * high else None


def _on_shapes(looks: tuple[np.ndarray, np.ndarray], before: list[dict], after: list[dict], places: np.ndarray, unit: float) -> tuple[np.ndarray, list[np.ndarray], list[tuple[np.ndarray, np.ndarray]]]:
    """The places again, with every button and badge taken as one thing. When the new words fit on the ad's own shape, its edge
    stays the ad's: these are the second answer. When it had to grow for them, the whole new one is taken: the third answer
    has it together with the old one, whose color it gets."""
    wider = lambda one, by: cv2.dilate(one, np.ones((2 * max(1, int(by * unit)) + 1,) * 2, np.uint8))
    olds: list[np.ndarray] = []
    for row in before:
        shape = _shape(looks[0], row)
        if shape is not None and not any((shape & one).sum() > 0.8 * shape.sum() for one in olds):
            olds.append(shape)
    tights, stay, grown = [_place(places.shape, row, 0.0) for row in after], [], []
    for old in olds:
        mine = [n for n, tight in enumerate(tights) if (tight & old).sum() > 0.5 * tight.sum()]
        if all((tights[n] & old).sum() > 0.995 * tights[n].sum() for n in mine):
            others = _places(places.shape, [row for n, row in enumerate(after) if n not in mine] + [row for row in before if not (_place(places.shape, row, 0.0) & old).any()], 0.0)
            edge = wider(old, 8) & (1 - cv2.erode(old, np.ones((2 * max(1, int(5 * unit)) + 1,) * 2, np.uint8))) & (1 - others)
            places = places & (1 - edge)
            stay.append(old)
        else:
            news = [shape for n in mine if (shape := _shape(looks[1], after[n])) is not None]
            new = np.maximum.reduce(news) if news else old
            places = places | wider(old | new, 5)
            grown.append((old, new))
    return places, stay, grown


def _toned(own: np.ndarray, new: np.ndarray, places: np.ndarray, kept: np.ndarray, old: np.ndarray, on: np.ndarray | None, unit: float) -> np.ndarray:
    """The drawn words in the light of the ad, by what the two show around them. Where no `old` word stood, the ad itself says
    what lies behind a new one. Under the old ones a plain ground is that ground and nothing near to it, or a pale patch
    would stay around the words."""
    blur = lambda one, size: cv2.GaussianBlur(one, (0, 0), size)
    # What stands around the words, in a narrow ring: so far from them that nothing of a letter is in it, and no further.
    square = lambda by: np.ones((2 * max(1, int(by * unit)) + 1,) * 2, np.uint8)
    ring = ((cv2.dilate(places, square(12)) > 0) & (cv2.dilate(places, square(2)) == 0) & (cv2.dilate(kept, square(3)) == 0)).astype(np.float32)
    if on is not None:   # a button or a badge has its own ground, and what lies beside it says nothing of it
        on = cv2.erode(on, square(2))   # without the soft pixels of its edge
        ring = ((on > 0) & (cv2.dilate(places, square(16)) > 0) & (cv2.dilate(places, square(1)) == 0) & (kept == 0)).astype(np.float32)
    if ring.sum() < 50:
        return new
    new = new + np.clip(_filled(own - new, ring), -16, 16)
    rough = _filled(blur(np.abs(own - blur(own, 2 * unit)).mean(axis=2), 3 * unit)[..., None], ring)
    base = _filled(own, ring) if on is None else np.broadcast_to(np.median(own[ring > 0], axis=0), own.shape)
    plain = np.clip((ROUGH - rough) / (ROUGH / 2), 0, 1)
    seen = blur((cv2.dilate(old, square(2)) == 0).astype(np.float32), 1.5 * unit)[..., None]
    base, plain = own * seen + base * (1 - seen), np.maximum(plain, seen)
    off = np.linalg.norm(new - base, axis=2, keepdims=True)
    return base + (new - base) * (1 - plain * (1 - np.clip((off - NEARLY) / NEARLY, 0, 1)))


def _joined(ad: np.ndarray, drawn: np.ndarray, before: list[dict], after: list[dict], kept: np.ndarray) -> tuple[np.ndarray, float, bool]:
    """The ad with the drawn picture where words stood or stand, how much the two differ around them, and whether a button or a
    badge had to grow and was taken whole. What was drawn anew
    next to the words with them comes along when all of it lies near. What reaches further is the photo itself, drawn a little
    differently, and that stays the ad's own. The kept words never come along."""
    unit, rows = max(ad.shape[:2]) / 1350, [*before, *after]
    square = lambda by: np.ones((2 * max(1, int(by * unit)) + 1,) * 2, np.uint8)
    blur = lambda one, size: cv2.GaussianBlur(one, (0, 0), size)
    looks = _lab(ad), _lab(drawn)
    old_places, places, near = _places(ad.shape, before), _places(ad.shape, rows), _places(ad.shape, rows, NEXT)
    places, stay, grown = _on_shapes(looks, before, after, places, unit)
    locked = np.maximum.reduce([cv2.dilate(one, square(8)) for one in stay]) if stay else np.zeros(places.shape, np.uint8)
    drawn = drawn.astype(np.float32)
    for old, new in grown:   # the new button in the color of the old one
        drawn += np.clip(np.median(ad[old > 0].astype(np.float32), axis=0) - np.median(drawn[new > 0], axis=0), -24, 24) * blur(new.astype(np.float32), 0.8 * unit)[..., None]
    other = np.linalg.norm(blur(looks[1], 1.5 * unit) - blur(looks[0], 1.5 * unit), axis=2)
    _, parts, facts, _ = cv2.connectedComponentsWithStats(((other > OTHER) & (places == 0)).astype(np.uint8), connectivity=8)
    edge, line = cv2.dilate(places, np.ones((5, 5), np.uint8)) > 0, min(row["high"] for row in rows)
    for n in np.unique(parts[edge]):
        part = parts == n
        if n and facts[n][4] > (WIDE * line) ** 2 and near[part].mean() > 0.97 and not locked[part].any():
            places = places | cv2.dilate(part.astype(np.uint8), square(4))
    around = (cv2.dilate(places, square(6)) > 0) & (places == 0) & (kept == 0) & (locked == 0)
    apart = float(np.percentile(other[around], 90)) if around.any() else 0.0
    soft = blur(cv2.erode(places, square(2), borderType=cv2.BORDER_CONSTANT, borderValue=1).astype(np.float32), 1.8 * unit)
    soft[places == 0] = 0
    soft *= 1 - blur(kept.astype(np.float32), 0.6 * unit)   # a kept line can stand right under one that changes, so the joint there is short
    soft[kept > 0] = 0
    made, room = ad.astype(np.float32), int(16 * unit)
    count, blocks, facts, _ = cv2.connectedComponentsWithStats(places, connectivity=8)
    for n in range(1, count):   # each block by itself, so that the ground of one never shades another
        x, y, wide, high, _ = facts[n]
        part = np.s_[max(0, y - room):y + high + room, max(0, x - room):x + wide + room]
        mine = (blocks[part] == n).astype(np.uint8)
        gone = old_places[part]
        on = next((one[part] for one in stay if (one[part] & mine).sum() > 0.8 * mine.sum()), None)
        new = _toned(ad[part].astype(np.float32), drawn[part], mine, np.maximum(kept[part], (places[part] > 0).astype(np.uint8) - mine), gone, on, unit)
        alpha = (soft[part] * mine)[..., None]
        made[part] = made[part] * (1 - alpha) + np.clip(new, 0, 255) * alpha
    return made.round().clip(0, 255).astype(np.uint8), apart, bool(grown)


def _together(ad: np.ndarray, reads: list[list[dict]], blob: bytes, texts: list[str], agreed: list[str], keep: list[str]) -> dict:
    """One finished picture: the drawn words on the ad's own photo, and what a second reading of it shows."""
    drawn = given.answered(blob)[:, :, :3]
    if abs(drawn.shape[1] / drawn.shape[0] * ad.shape[0] / ad.shape[1] - 1) > 0.03:
        raise Unusable("the service gave a picture of another shape", "Ask for this language again with `--again`, or report it.")
    drawn = cv2.resize(drawn, ad.shape[1::-1], interpolation=cv2.INTER_AREA if drawn.shape[1] > ad.shape[1] else cv2.INTER_CUBIC)
    changed = [n for n, text in enumerate(texts) if text != agreed[n]]
    stays = [*keep, *(texts[n] for n in range(len(texts)) if n not in changed)]
    old = [texts[n] for n in changed]

    def split(found: list[dict], lines: list[str]) -> tuple[list[dict], list[dict]]:
        belongs = picture_words.sorted_to(found, lines, stays)
        # What nobody named is left as it was in the ad, and taken along where the model wrote it.
        return [row for row, one in zip(found, belongs, strict=True) if one and one[0] == "text"], [row for row, one in zip(found, belongs, strict=True) if one and one[0] == "keep"]

    def loose(found: list[dict], lines: list[str], there: np.ndarray) -> list[dict]:
        """Scraps of letters that belong to no text by themselves, such as an "n" that was read apart from its word."""
        return [row for row, one in zip(found, picture_words.sorted_to(found, lines, stays), strict=True) if one is None and (_place(ad.shape, row, 0.5) & there).any()]

    def clean(found: list[dict]) -> list[dict]:
        """Without the scraps that a reader makes of leaves or of a chain: no letter in them, or one or two of them far from every line."""
        found = [row for row in found if row["wide"] < STRETCHED * row["high"] * len(picture_words.packed(row["text"]))]   # a curved line that came back as one letter
        full = [row for row in found if len(picture_words.packed(row["text"])) > 2 and row["sure"] > 0.3]
        whole = _places(ad.shape, full, 1.0)
        return [row for row in found if any(c.isalnum() for c in row["text"])
                and (any(row is one for one in full) or picture_words.packed(row["text"]) in short or (_place(ad.shape, row, 0.0) & whole).any())]

    short = {picture_words.packed(text) for text in (*texts, *agreed, *keep)}
    reads = [clean(found) for found in reads]
    before = [split(found, old) for found in reads]
    first = _places(ad.shape, [row for words, _ in before for row in words])
    sizes = _read(drawn)
    drawn = _laid(ad, drawn, first | _places(ad.shape, [row for found in sizes for row in found]))
    now, news = [clean(found) for found in _read(drawn)], [agreed[n] for n in changed]
    after = [split(found, news) for found in now]
    was, now_text = [row for words, _ in before for row in words], [row for words, _ in after for row in words]
    there = _places(ad.shape, [*was, *now_text])
    was += [row for found in reads for row in loose(found, old, there)]
    now_text += [row for found in now for row in loose(found, news, there)]
    own = [row for _, kept in before for row in kept]
    # A kept text can move together with the words around it, such as an address under a line that got shorter. It moved only
    # when nothing kept is read in its old place any more, and it is read in another one. The reader can cut a line in two in one
    # picture and not in the other, so the places are compared and not the lines.
    now_kept = [row for _, kept in after for row in kept]
    moved = [row for row in own if not any((_place(ad.shape, row, 0.0) & _place(ad.shape, one, 0.0)).any() for one in now_kept)]
    olds = _places(ad.shape, own, SAME_PLACE) if own else np.zeros(ad.shape[:2], np.uint8)
    away = [row for row in now_kept if not (_place(ad.shape, row, 0.0) & olds).any()
            and any(picture_words.packed(row["text"]) in one or one in picture_words.packed(row["text"]) for one in (picture_words.packed(gone["text"]) for gone in moved))]
    if away:
        was, now_text, own = [*was, *moved], [*now_text, *away], [row for row in own if not any(row is one for one in moved)]
    if not now_text:
        raise Unusable("no words were found in the picture that the service made", "Look at it, and ask for this language again with `--again`.")
    made, apart, whole = _joined(ad, drawn, was, now_text, _places(ad.shape, own, KEPT))
    # The kept words are the ad's own pixels, so there is nothing to read back, unless they moved.
    checks = keep if away else []
    known = _unnamed(reads, texts, stays)   # a pattern that was taken for letters in the ad is one in the picture too
    looked = [clean(found) for found in _read(made)]
    say = lambda found: picture_words.compared(old, [*news, *checks], found, also=[text for text in stays if text not in checks], known=known)
    told = say(looked)
    if told["differs"] or told["left"]:   # a third look, larger, before anything is called wrong
        looked += [clean(found) for found in _read(made, reader.LONG[2:])]
        told = say([*looked, *_closer(made, looked[1], [*news, *checks], [text for text in stays if text not in checks], {odd["line"] - 1 for odd in told["differs"]})])
    for odd in told["differs"]:   # by the number of the line in the file, and None for a kept text
        odd["line"] = changed[odd["line"] - 1] + 1 if odd["line"] <= len(changed) else None
    return {"picture": made, "apart": apart, "whole": whole, "moved": list(dict.fromkeys(row["text"] for row in moved)) if away else [], **told}


def _closer(picture: np.ndarray, found: list[dict], texts: list[str], stays: list[str], doubted: set[int]) -> list[list[dict]]:
    """A look in which each line of a doubted text was read once more by itself, close up and with some room at its ends: a
    reader that marks a line a little too short loses the sign behind a price."""
    out, again = [], False
    for row, one in zip(found, picture_words.sorted_to(found, texts, stays), strict=True):
        if not one or one[0] != "text" or one[1] not in doubted:
            out.append(row)
            continue
        corners, high = np.concatenate(row["corners"]), row["high"]
        (left, top), (right, low) = corners.min(axis=0), corners.max(axis=0)
        x, y = max(0, int(left - 2 * high)), max(0, int(top - 0.5 * high))
        part = picture[y:int(low + 0.5 * high), x:int(right + 2.5 * high)]
        near = [new for new in picture_words.rows(reader.looks(part, (CLOSE,))[0]) if len(new["text"]) >= 0.8 * len(row["text"])]
        for new in near:
            new["corners"] = [corner + np.float32([x, y]) for corner in new["corners"]]
        out += near or [row]
        again = again or bool(near)
    return [out] if again else []


def _overview(ad: np.ndarray, made: dict[str, np.ndarray]) -> bytes:
    """The ad and its versions beside each other, large enough to read a headline and to compare a label."""
    from PIL import Image, ImageDraw, ImageFont

    shown = [("Original", ad), *((picture_words.NAMES[language], picture) for language, picture in made.items())]
    wide = ad.shape[1] >= 1.4 * ad.shape[0]
    columns = min(len(shown), 2 if wide else 3 if len(shown) in (3, 5, 6, 9) else 4 if len(shown) > 3 else len(shown))
    across = 1100 if wide else 760
    down, gap, top = round(across * ad.shape[0] / ad.shape[1]), 36, 52
    lines = math.ceil(len(shown) / columns)
    sheet = Image.new("RGB", (gap + columns * (across + gap), gap + lines * (down + top + gap)), (244, 243, 240))
    draw, font = ImageDraw.Draw(sheet), ImageFont.truetype(str(paths.fonts_dir() / FONT), 28)
    for n, (name, picture) in enumerate(shown):
        x, y = gap + n % columns * (across + gap), gap + n // columns * (down + top + gap)
        draw.text((x, y), name, font=font, fill=(40, 40, 38))
        small = cv2.resize(picture, (across, down), interpolation=cv2.INTER_AREA)
        sheet.paste(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)), (x, y + top))
    out = io.BytesIO()
    sheet.save(out, "JPEG", quality=90, subsampling=0)
    return out.getvalue()


def finish(source: bytes, answer: dict[str, bytes], options: dict, ending: str) -> dict:
    """Every language put together and read back, an overview, and the list of agreed and read words. A picture that cannot be
    used holds none of the others back."""
    picture = given.opened(source)[:, :, :3]
    languages, lines, keep = _languages(options["languages"]), options["lines"], options["keep"]
    asks = _asks(picture, lines, keep, languages, _agains(options.get("again"), languages), list(answer))
    texts, reads = [line["original"] for line in lines], _read(picture)
    made, warnings, told, right, lost, whole = {}, [], {}, [], [], []
    for step, ask in asks.items():
        language = ask["language"]
        name, agreed = picture_words.NAMES[language], [line[language] for line in lines]
        try:
            one = _together(picture, reads, answer[step], texts, agreed, keep)
        except Unusable as no:
            lost.append(f"The {name} picture was made and paid for, and cannot be used: {no.rule}. `--again {language}` makes it once more, for a new price.")
            continue
        made[language] = one["picture"]
        whole += [name] if one["whole"] else []
        told[language] = {"language": name, "read_back": not one["differs"] and not one["left"],
                          "lines": [{"original": text, "agreed": agreed[n], "not_read_as_agreed": [{"word": odd["agreed"], "read": odd["read"]} for odd in one["differs"] if odd["line"] == n + 1]}
                                    for n, text in enumerate(texts)],
                          "kept": keep, "kept_not_read": [odd["agreed"] for odd in one["differs"] if odd["line"] is None], "should_not_be_there": one["left"], "kept_but_moved": one["moved"]}
        for odd in one["differs"]:
            where = f"line {odd['line']}" if odd["line"] else "the words that stay"
            warnings.append(f"{name}, {where}: \"{odd['agreed']}\" was agreed, and the picture " + (f"reads \"{odd['read']}\"." if odd["read"] else "does not show it clearly there.") + " Open it and look there.")
        if one["left"]:
            warnings.append(f"{name}: these should not be there: {', '.join(one['left'])}. Open the picture and look.")
        if one["moved"]:
            warnings.append(f"{name}: {', '.join(one['moved'])} moved together with the text around it, so it was drawn anew. Compare it with the ad.")
        if one["apart"] > APART:
            warnings.append(f"{name}: the model drew the ground around the words a little differently, so look for an edge around them.")
        if not one["differs"] and not one["left"]:
            right.append(name)
    if not made:
        raise Unusable(" ".join(lost), "Look at the files that the service sent. When they are wrong, ask for the price of another try with `--again`.")
    count = len({word for line in lines for word in picture_words.units(line["original"])})
    said = [f"{len(made)} picture{'s' if len(made) > 1 else ''} in {picture.shape[1]} x {picture.shape[0]} pixels, the size of the ad, and an overview."]
    if right:
        said.append(f"Every agreed word was read back in {', '.join(right)}.")
    if wrong := [one["language"] for one in told.values() if not one["read_back"]]:
        said.append(f"In {', '.join(wrong)} some words were read differently, and the warnings name them.")
    said.append("Outside the texts each picture is the ad's own, pixel for pixel" + (", after its colors were brought to the ones of the web" if options.get("converted") else "")
                + (f", but for a button or a badge in {', '.join(whole)} that had to grow for its words." if whole else "."))
    beside = {f"{language}.png": cv2.imencode(".png", one)[1].tobytes() for language, one in made.items()}
    beside["words.json"] = json.dumps({"note": "Agreed is what the person said yes to. A reader on this computer read each picture back. No native speaker has read the translations. "
                                       "`keep` and `lines` can be given as --words again.", "keep": keep, "lines": lines, "pictures": told}, ensure_ascii=False, indent=2).encode()
    return {"blob": _overview(picture, made), "ending": ending, "suffix": SUFFIX, "beside": beside, "said": said, "warnings": [*lost, *warnings], "also": [],
            "measured": {"width": picture.shape[1], "height": picture.shape[0], "words": count, "read_back": {language: one["read_back"] for language, one in told.items()}}}
