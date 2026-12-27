"""Look after small letters in a clip that is made larger: a name on a bottle, the print on a label.

The model draws such letters anew, crisp and often wrong: "15% VITAMIN C" became "TDE VTTANIN C", and a smudge became a name
that nobody wrote. A plain enlargement is softer and says what the original says. So the lines are looked for in both films
with the reader (`adapters/reader.py`), in the original for what stands there, and in the new film for what was invented.
Each line is followed through its shot, also over the frames in which the reader misses it, and `Kept` takes its place from the
plain enlargement, with a soft edge. A line stays crisp only when the reader says that the model got it right.

A line counts when the reader spells letters in the same place more than once. Hair, leaves and stitches give single signs."""
from __future__ import annotations

import difflib
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np

from adapters import change_clip, given, reader

SAFE = 20.0                    # pixels: in the frames in which its capital letters are higher than this, a line is left to the model
LOW = 12                       # and print that nobody can spell counts only when it is lower than this
SIZES = {"old": 2240, "new": 1600}   # the long side at which each film is read. The new one is crisp already
PACE = 3.0                     # how many times a second a clip is read
MOST = 160                     # and at most how many times
WORDS = 900                    # and so many lines in all of a film: a page full of words is read more seldom
FEWEST = 8                     # but so many times in any case
FEW = 30                       # with no more lines than this, a second look is taken where one was lost
AGAIN = 12                     # in at most so many frames
SPELLED = 0.2                  # how sure the reader is of a line that counts
SURE = 0.6                     # and of one that it saw only once, because the shot is that short
ALIKE = 0.4                    # so much its spellings have in common. Hair and leaves are read as another word every time
CLEAR = 0.75                   # how sure the reader is of a line that the model got right
NUMBER = 0.65                  # and of a number in the original. One that was read as another one had 0.52 at most
SAME = 0.8                     # a word of which the original shows so much, and no other letter
STEADY = 0.8                   # and that at so many of the looks
CUT = 16.0                     # how much a picture differs from the one before it when a new shot starts, of 255
LIKE = 0.55                    # how much a line looks like itself while it is followed, of 1
LEAP = 6.0                     # pixels: a line that goes further than this from one frame to the next is looked for twice
STILL = 0.35                   # below this the place of a line did not change from one frame to the next, of 255
ROOM = 48                      # pixels around a line in which it is looked for in the next frame
GONE = 0.65                    # and at most how much one frame after it has gone at once. One that fades looks like itself to its end
BARE = 0.8                     # and so much weaker its place is then. Where the next word stands already, nothing is wiped
CRISPER = 0.6                  # how much a plain enlargement is sharpened
SPOT = 6                       # and a picture is another one when a spot of it, 9 pixels wide, changed by more than this
FADE = 4                       # frames: a place that is let go in the middle of a shot goes over into the new film in so many
BRIDGE = 16                    # frames: so long can a line be lost, behind a hand or in a shake, and still be the same one
SHORT = 3                      # frames: a line that lives no longer than this in a longer shot would only blink


# --- reading

def _tall(corners: np.ndarray) -> float:
    """How high the capital letters of a line are. The reader's box has about two and a half pixels of air above and below."""
    return max(1.0, (float(np.linalg.norm(corners[3] - corners[0]) + np.linalg.norm(corners[2] - corners[1])) / 2 - 5) / 1.1)


def _letters(text: str) -> str:
    """The letters of a text without its spaces and signs, and without its figures."""
    return re.sub(r"[\W\d_]", "", text).casefold()


def _figures(text: str) -> tuple[str, ...]:
    """The numbers of a text with every sign that touches them: `$19.99`, `50+`, `15%`. A point more or less is another number."""
    text = re.sub(r"\s+(?=[%°])|(?<=[$€£¥+−~<>-])\s+(?=\d)", "", text)
    return tuple(re.findall(r"[^\w\s]*\d(?:[^\W\d_]?[^\w\s]*\d)*[^\w\s]*", text))


def _counts(one: dict) -> bool:
    """Whether this can be a line of letters. A price or an amount can be one sign long. A ring and a stroke alone are no figure:
    a button is read as 0 and a hair as 1."""
    if one["sure"] < SPELLED:
        return False
    figures = "".join(_figures(one["text"]))
    if re.fullmatch(r"\d+", one["text"].strip()) and one["sure"] < SURE:      # tools on a wall are read as 17 and 23
        return False
    return len(_letters(one["text"])) + len(re.findall(r"\d", figures)) >= 3 or len(figures) >= 2 or bool(re.search(r"[2-9]", figures) and one["sure"] >= SURE)


def _read(picture: np.ndarray, long: int, scale: float) -> list[dict]:
    """The lines of one picture, in pixels of the original: `corners`, `text`, how `sure`, and how `tall`."""
    out = []
    for corners in reader._found(picture, long):
        text, sure = reader.spelled(picture, corners)
        out.append({"corners": corners * scale, "text": text, "sure": sure, "tall": _tall(corners * scale)})
    return out


def _pictures(film: Path, how: str, size: tuple[int, int], every: list[int]) -> Iterator[tuple[int, np.ndarray]]:
    """These frames of a film, in colours."""
    wanted = set(every)
    for n, raw in enumerate(change_clip._film(film, how, size)):
        if n in wanted:
            yield n, cv2.cvtColor(raw.reshape(size[1] * 3 // 2, size[0]), cv2.COLOR_YUV2BGR_I420)


def _cuts(frames: np.ndarray) -> list[int]:
    """The first frame of every shot."""
    small = [cv2.resize(frame, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32) for frame in frames]
    moved = [0.0, *(float(np.abs(b - a).mean()) for a, b in zip(small, small[1:]))]
    return [0, *(n for n in range(1, len(moved)) if moved[n] > CUT and moved[n] > 2.5 * max(moved[max(1, n - 3):n] + moved[n + 1:n + 4] or [0.0]))]


def _when(many: int, rate: float, cuts: list[int], most: int = MOST) -> list[int]:
    """The frames that are read: at an even pace, and the first and the last one of every shot."""
    step = max(1, round(rate / PACE), -(-many // most))
    return sorted({n for start, end in zip(cuts, [*cuts[1:], many]) for n in (*range(start, end, step), end - 1)})


# --- following

class _Line:
    """One line of letters: where it stands in every frame of its life, and what was read of it."""

    def __init__(self, frames: np.ndarray, shot: tuple[int, int], n: int, seen: dict):
        self.n, self.corners, self.places, self.read, self.more = n, seen["corners"], {n: np.float64([[1, 0, 0], [0, 1, 0]])}, [], []
        self.shot, self.dropped, self.lost, self.sudden = shot, False, 0, (False, False)
        self.boxes: list[np.ndarray] = []   # what is taken from the original, as it stands in frame `n`
        for way, stop in ((1, shot[1]), (-1, shot[0] - 1)):
            self._follow(frames, way, stop)
        self.first, self.last = min(self.places), max(self.places)

    def _follow(self, frames: np.ndarray, way: int, stop: int) -> None:
        base, held, to_base = self.n, self.corners, np.float64([[1, 0, 0], [0, 1, 0], [0, 0, 1]])   # the frame that it is compared with, and the way there
        place, moves = to_base[:2], False
        points = _marks(frames[base], held)
        for n in range(self.n + way, stop, way):
            if not _still(frames[n - way], frames[n], self.at(n - way)):
                step = _step(frames[base], frames[n], points, place)
                if step is None and base != n - way:   # it has turned or changed its light since then: go on from the frame before
                    to_base = np.vstack([self.places[n - way], [0, 0, 1]])
                    base, held, place = n - way, _moved(self.corners, self.places[n - way]), np.float64([[1, 0, 0], [0, 1, 0]])
                    points = _marks(frames[base], held)
                    step = _step(frames[base], frames[n], points, place)
                lost = step is None or _like(frames[base], frames[n], held, step) < LIKE
                if lost and not moves:   # what stood on the glass until now, as a caption does, has gone, and only its ground is left
                    return
                if lost or float(np.linalg.norm(_moved(held, step).mean(axis=0) - _moved(held, place).mean(axis=0))) > LEAP:
                    # In a shake or after a leap the points can lie. So the label around the line has a say too.
                    ways = [one for one in (step, _again(frames[base], frames[n], held, place)) if one is not None]
                    sure = [_like(frames[base], frames[n], _wider(held, 0.8), one) for one in ways]
                    if max(sure, default=0.0) < LIKE:
                        return
                    step = ways[int(np.argmax(sure))]
                place = step
            self.places[n] = (np.vstack([place, [0, 0, 1]]) @ to_base)[:2]
            moves = moves or float(np.abs(self.at(n) - self.corners).max()) > 1.5

    def at(self, n: int, corners: np.ndarray | None = None) -> np.ndarray:
        return _moved(self.corners if corners is None else corners, self.places[n])

    def back(self, n: int, corners: np.ndarray) -> np.ndarray:
        """Corners in frame `n` as they stand in the frame in which the line was found."""
        return _moved(corners, cv2.invertAffineTransform(self.places[n]))

    def grows(self, n: int) -> float:
        """How much larger the line is in frame `n` than in the frame in which it was found."""
        return float(np.hypot(*self.places[n][:, 0]))

    def holds(self, n: int, seen: dict) -> bool:
        """Whether a line that was read in frame `n` is this one, or a part of it, or the whole of which this one is a part."""
        if n not in self.places or not 0.55 < seen["tall"] / max(1.0, _tall(self.at(n))) < 1.6:
            return False
        here = self.at(n)
        return any(cv2.pointPolygonTest(box.astype(np.float32), tuple(map(float, other.mean(axis=0))), False) >= 0 for box, other in ((here, seen["corners"]), (seen["corners"], here)))

    def tall(self, n: int | None = None) -> float:
        """How high its capital letters are, usually or in one frame, by all that was read of it."""
        if n is None:
            return float(np.median([self.tall(one) for one in self.places]))
        return self.grows(n) * self.base

    @property
    def base(self) -> float:
        """The height of its letters in the frame in which it was found."""
        if getattr(self, "_base", (0, 0.0))[0] != len(self.read):
            self._base = len(self.read), float(np.median([one["tall"] / self.grows(n) for n, _, one in self.read]))
        return self._base[1]

    def small(self) -> dict[int, float]:
        """How much of the line is taken from the original in each frame because of its size, from 0 to 1. A line that the camera
        comes close to goes over into the new film in some frames, and one that stands near the limit does not go to and fro."""
        frames = sorted(self.places)
        low, was = [], self.tall(frames[0]) < SAFE
        for n in frames:
            low.append(float(was := self.tall(n) < SAFE * (1.06 if was else 0.94)))
        if all(low) or not any(low):
            return dict(zip(frames, low))
        later = [max(low[max(0, n - FADE):n + FADE + 1]) for n in range(len(low))]   # it goes over where it is large already
        return dict(zip(frames, np.convolve(np.pad(later, FADE, mode="edge"), np.full(2 * FADE + 1, 1 / (2 * FADE + 1)), "valid").tolist()))

    def at_once(self, frames: np.ndarray) -> tuple[bool, bool]:
        """Whether a line that stands on the glass comes, and goes, from one frame to the next. Then its place does not go over slowly."""
        if any(float(np.abs(self.at(n) - self.corners).max()) >= 1 for n in self.places):
            return False, False
        return tuple(self.shot[0] <= other < self.shot[1] and _like(frames[n], frames[other], self.corners, self.places[self.n]) < GONE
                     for n, other in ((self.first, self.first - 1), (self.last, self.last + 1)))

    def drops(self, frames: np.ndarray) -> bool:
        """Whether it is a caption that goes from one frame to the next and leaves its place bare: it stands on the glass and not
        in the scene, and it is as strong at its end as before. What fades out has no such edge at its end."""
        if self.last + 1 >= self.shot[1] or any(float(np.abs(self.at(n) - self.corners).max()) >= 1 for n in self.places):
            return False
        left, top, wide, high = cv2.boundingRect(self.corners.astype(np.float32))
        middle, end, after = (float(frames[n, max(0, top):top + high, max(0, left):left + wide].std()) for n in ((self.first + self.last) // 2, self.last, self.last + 1))
        return end >= 0.9 * middle and after < BARE * end and _like(frames[self.last], frames[self.last + 1], self.corners, self.places[self.n]) < GONE


def _moved(corners: np.ndarray, place: np.ndarray) -> np.ndarray:
    return corners @ place[:, :2].T + place[:, 2]


def _part(shape: tuple[int, int], *corners: np.ndarray, room: int = 0) -> tuple[int, int, int, int]:
    """The part of a frame that holds these corners: left, top, right, bottom."""
    points = np.concatenate(corners)
    (left, top), (right, bottom) = np.floor(points.min(axis=0)).astype(int) - room, np.ceil(points.max(axis=0)).astype(int) + 1 + room
    left, top = min(max(0, left), shape[1] - 1), min(max(0, top), shape[0] - 1)
    return left, top, max(left + 1, min(shape[1], right)), max(top + 1, min(shape[0], bottom))


def _still(old: np.ndarray, new: np.ndarray, corners: np.ndarray) -> bool:
    """Whether nothing moved at a line from one frame to the next, as on the recording of a screen."""
    left, top, right, bottom = _part(old.shape, _wider(corners, 0.4))
    return cv2.norm(np.ascontiguousarray(old[top:bottom, left:right]), np.ascontiguousarray(new[top:bottom, left:right]), cv2.NORM_L1) < STILL * (right - left) * (bottom - top)


def _marks(frame: np.ndarray, corners: np.ndarray) -> np.ndarray | None:
    """Points on a line and close around it that can be found again."""
    around = _wider(corners, 0.4)
    left, top, right, bottom = _part(frame.shape, around, room=2)
    room = np.zeros((bottom - top, right - left), np.uint8)
    cv2.fillPoly(room, [(around - (left, top)).astype(np.int32)], 1)
    found = cv2.goodFeaturesToTrack(np.ascontiguousarray(frame[top:bottom, left:right]), 60, 0.02, 3, mask=room, blockSize=3)
    return None if found is None else found + np.float32([left, top])


def _step(old: np.ndarray, new: np.ndarray, points: np.ndarray | None, guess: np.ndarray) -> np.ndarray | None:
    """How these points move from one frame to another: a shift, a turn and a size. None when they are lost."""
    if points is None or len(points) < 6:
        return None
    start = _moved(points[:, 0].astype(np.float64), guess)
    parts = [_part(frame.shape, at, room=ROOM) for frame, at in ((old, points[:, 0]), (new, start))]
    wide, high = (max(part[2 + n] - part[n] for part in parts) for n in (0, 1))   # both parts need one size
    views, shifts = [], []
    for frame, (left, top, _, _) in zip((old, new), parts):
        left, top = max(0, min(left, frame.shape[1] - wide)), max(0, min(top, frame.shape[0] - high))
        views.append(np.ascontiguousarray(frame[top:top + high, left:left + wide]))
        shifts.append(np.float32([left, top]))
    found, there, _ = cv2.calcOpticalFlowPyrLK(*views, *(np.ascontiguousarray(at, np.float32) for at in (points - shifts[0], (start - shifts[1])[:, None])),
                                               winSize=(17, 17), maxLevel=2, flags=cv2.OPTFLOW_USE_INITIAL_FLOW)
    good = there.ravel() > 0
    if good.sum() < 6:
        return None
    place, held = cv2.estimateAffinePartial2D(points[good], found[good] + shifts[1], method=cv2.RANSAC, ransacReprojThreshold=1.0)
    return place if place is not None and held.sum() >= max(5, 0.5 * len(points)) and 0.7 < np.hypot(*place[:, 0]) < 1.4 else None


def _again(old: np.ndarray, new: np.ndarray, corners: np.ndarray, guess: np.ndarray) -> np.ndarray | None:
    """Where a line is after a leap, such as in the shake of a hand: its picture, looked for around the place where it was."""
    if abs(np.hypot(*guess[:, 0]) - 1) > 0.1:
        return None
    left, top, right, bottom = _part(old.shape, _wider(corners, 0.8))
    around = _moved(np.float64([[left, top], [right, bottom]]), guess)
    a, b, c, d = _part(new.shape, around, room=ROOM)
    if min(right - left, bottom - top) < 4 or c - a < right - left or d - b < bottom - top:
        return None
    line, field = (cv2.GaussianBlur(np.ascontiguousarray(one), (0, 0), 1.0) for one in (old[top:bottom, left:right], new[b:d, a:c]))
    _, best, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(field, line, cv2.TM_CCOEFF_NORMED))
    return np.float64([[1, 0, a + x - left], [0, 1, b + y - top]]) if best >= LIKE else None


def _like(old: np.ndarray, new: np.ndarray, corners: np.ndarray, place: np.ndarray) -> float:
    """How much the line in the new frame looks like the one in the old frame."""
    left, top, wide, high = cv2.boundingRect(corners.astype(np.float32))
    shift = np.float64([[1, 0, left], [0, 1, top], [0, 0, 1]])
    here = cv2.warpAffine(new, (np.vstack([place, [0, 0, 1]]) @ shift)[:2], (wide, high), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    was = cv2.warpAffine(old, shift[:2], (wide, high), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    a, b = (cv2.GaussianBlur(one.astype(np.float32), (0, 0), 0.8) for one in (was, here))
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum() + 1e-3))


def _wider(corners: np.ndarray, share: float) -> np.ndarray:
    """The box of a line with so much of its height added on every side."""
    along, down = corners[1] - corners[0], corners[3] - corners[0]
    high = max(1e-3, np.linalg.norm(down))
    along, down = along / max(1e-3, np.linalg.norm(along)) * high * share, down * share
    return corners + np.float64([-along - down, along - down, along + down, -along + down])


# --- which lines, and what becomes of them

def _words(line: _Line) -> list[str]:
    return [_letters(one["text"]) + "".join(_figures(one["text"])) for _, _, one in line.read]


def _alike(one: list[str], other: list[str] | None = None) -> float:
    """How much some spellings have in common, on average."""
    pairs = [(a, b) for n, a in enumerate(one) for b in one[n + 1:]] if other is None else [(a, b) for a in one for b in other]
    if len(pairs) > 200:   # a line that was read a hundred times
        pairs = pairs[::len(pairs) // 200]
    return float(np.mean([difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() for a, b in pairs] or [1.0]))


def _lines(frames: np.ndarray, cuts: list[int], reads: list[tuple[int, str, list[dict]]]) -> list[_Line]:
    """The lines of letters of a film, each followed through its shot. `reads` has what was read in a frame of a film."""
    lines: list[_Line] = []
    ends = [*cuts[1:], len(frames)]
    for n, film, seen in sorted(reads, key=lambda one: (one[0], one[1] != "old")):
        shot = next((start, end) for start, end in zip(cuts, ends) if start <= n < end)
        for one in seen:
            if not _counts(one):
                continue
            line = next((line for line in lines if line.holds(n, one)), None)
            if line is None:
                line = _Line(frames, shot, n, one)
                lines.append(line)
            line.read.append((n, film, one))
    good, looked = [], {n for n, _, _ in reads}
    for line in _joined(lines):
        times, chances = {n for n, _, _ in line.read}, len([n for n in looked if n in line.places])
        if line.last - line.first + 1 <= SHORT < line.shot[1] - line.shot[0]:   # it would only blink
            continue
        if _alike(_words(line)) >= ALIKE and (len(times) >= 2 or chances <= 2 and max(one["sure"] for _, _, one in line.read) >= SURE):
            good.append(line)
    for n, _, seen in reads:   # print beside it that nobody can spell: the model makes letters of that too
        for one in seen:
            if one["tall"] >= LOW or _counts(one) or any(line.holds(n, one) for line in good):
                continue
            near = [line for line in good if n in line.places and line.tall(n) < SAFE and _beside(line.at(n), one["corners"])]
            if near:
                near[0].more.append(near[0].back(n, one["corners"]))
    return good


def _joined(lines: list[_Line]) -> list[_Line]:
    """The lines, with the ones made one that are the same line before and after something hid it, such as a hand or a shake. In
    between, it is taken to move evenly. That needs no exact place: what comes there is the original."""
    out: list[_Line] = []
    for line in sorted(lines, key=lambda line: (line.first, line.last)):
        before = [one for one in out if one.shot == line.shot and 0 < line.first - one.last <= BRIDGE and 0.7 < line.tall(line.first) / one.tall(one.last) < 1.4
                  and _alike(_words(one), _words(line)) >= 0.65]
        one = min(before, key=lambda one: float(np.linalg.norm(_middle(one, one.last) - _middle(line, line.first))), default=None)
        if one is None or np.linalg.norm(_middle(one, one.last) - _middle(line, line.first)) > 8 * line.tall(line.first) + 6 * (line.first - one.last):
            out.append(line)
            continue
        # The way from the one line's own frame to the other's: their words stand at the same place on the label.
        over = _lay(one.at(one.last), line.at(line.first), one, line)
        start, end = one.places[one.last], (np.vstack([over, [0, 0, 1]]) @ np.vstack([one.places[one.last], [0, 0, 1]]))[:2]
        gap = line.first - one.last
        for n in range(1, gap):
            one.places[one.last + n] = start + (end - start) * n / gap
        to_line = np.vstack([line.places[line.first], [0, 0, 1]])
        for n, place in line.places.items():
            one.places[n] = (np.vstack([place, [0, 0, 1]]) @ np.linalg.inv(to_line) @ np.vstack([end, [0, 0, 1]]))[:2]
        one.read += line.read
        one.lost += gap - 1
        one.last = line.last
    return out


def _middle(line: _Line, n: int) -> np.ndarray:
    return line.at(n).mean(axis=0)


def _lay(old: np.ndarray, new: np.ndarray, one: _Line, other: _Line) -> np.ndarray:
    """The shift and the size that lay one box on another. When only a part of the line was read in one of them, the side counts at
    which both begin or end."""
    size = float(np.linalg.norm(new[3] - new[0]) / max(1e-3, np.linalg.norm(old[3] - old[0])))
    a, b = _words(one)[-1], _words(other)[0]
    side = 0 if a[:3] == b[:3] or a[-3:] != b[-3:] else 1   # the left edge, or the right one
    turn = np.float64([[size, 0], [0, size]])
    shift = (new[side] + new[3 - side]) / 2 - turn @ ((old[side] + old[3 - side]) / 2)
    return np.hstack([turn, shift[:, None]])


def _beside(line: np.ndarray, other: np.ndarray) -> bool:
    """Whether a box lies on the same label as a line: right above or below it, and no longer than it by much."""
    high = np.linalg.norm(line[3] - line[0])
    along = (line[1] - line[0]) / max(1e-3, np.linalg.norm(line[1] - line[0]))
    off = other.mean(axis=0) - line.mean(axis=0)
    across, wide = abs(off @ along), np.linalg.norm(line[1] - line[0])
    return across < 0.6 * wide and abs(off @ np.float64([-along[1], along[0]])) < 6 * high and np.linalg.norm(other[1] - other[0]) < 1.5 * wide


def _right(line: _Line) -> bool:
    """Whether the new film spells a line as the original does, in the frames in which it is small: at nearly every look, and
    surely, a word that the original says too. The reading that the original gives best counts at every look, and beside it the
    one that it gives surely at that look. A letter more or less at an end is how the reader reads a small line, and one that differs in the
    middle is a fault. A line with a number has to be the same to the last letter, because `30 m` is not `30 ml`, and its
    numbers have to be the same with their point and their sign, at every look. Of 600 made pairs with another number none
    came through but a 0 that had become the letter O. What the original does not let anybody read is no word of the original."""
    read = [(n, film, one["text"], one["sure"]) for n, film, one in line.read if line.tall(n) < SAFE]
    old, new = ([(n, text, sure) for n, name, text, sure in read if name == film] for film in ("old", "new"))
    if not old or not new:
        return False
    votes: Counter = Counter()
    for _, text, sure in old:
        votes[_letters(text), _figures(text)] += sure
    best = votes.most_common(1)[0][0]

    def same(word: str, others: list[tuple[str, tuple]]) -> bool:
        said = _letters(word)
        return any(_figures(word) == figures and (said == other or not figures and (said in other or other in said) and min(len(said), len(other)) >= SAME * max(len(said), len(other), 1))
                   for other, figures in others)
    good = [same(text, [(_letters(word), _figures(word)) for m, word, sure_ in old if m == n and sure_ >= SURE] + [best]) for n, text, _ in new]
    # Words can take turns in one place, and one that stands there shortly must not be outvoted by the others.
    turns: dict[str, list[bool]] = {}
    for one, (n, _, _) in zip(good, new):
        surely = max(((sure, _letters(text)) for m, text, sure in old if m == n and sure >= SURE), default=(0, best[0]))[1]
        turns.setdefault(surely, []).append(one)
    if any(np.mean(looks) < 0.5 for looks in turns.values()):
        return False
    numbers = {_figures(text) for _, _, text, _ in read}
    if numbers != {()} and (len(numbers) > 1 or float(np.median([sure for *_, sure in old])) < NUMBER):
        return False
    return bool(np.median([sure for *_, sure in new]) >= CLEAR and np.mean(good) >= STEADY)


def _greys(film: Path, how: str, size: tuple[int, int], many: int, path: Path) -> np.ndarray:
    """The light of every frame, in a file and not in the memory. It is written plainly, because a file that is only reserved
    ends the whole program when the disk turns out to be full."""
    try:
        with path.open("wb") as out:
            for n, raw in enumerate(change_clip._film(film, how, size)):
                if n < many:
                    out.write(raw[:size[0] * size[1]].tobytes())
    except OSError as fault:
        raise given.Unusable("this computer has too little room on its disk", f"Free {-(-many * size[0] * size[1] // 10**9) + 1} GB, then make the same call again.") from fault
    if path.stat().st_size != many * size[0] * size[1]:
        raise RuntimeError("the clip has fewer frames than were counted")
    return np.memmap(path, np.uint8, "r", shape=(many, size[1], size[0]))


def looked_at(old: Path, facts: dict, rate: float, even: str, many: int, folder: Path, new: Path | None = None, now: dict | None = None,
              pairs: list[int] | None = None) -> tuple[list[_Line], list[_Line]]:
    """The lines of small letters in a clip: in the original alone, before the price, or against the new film as well, and then
    only the ones that have to be taken from the original. The second list has the large lines, such as a caption, which stay as
    the model drew them. `pairs` names the frame of the new film for each one of the original."""
    size, path = change_clip._within(facts, 720), folder / "grey.raw"
    try:
        how = even + change_clip._plain(facts, *size)
        frames = _greys(old, how, size, many, path)
        cuts = _cuts(frames)
        when, seen = _when(many, rate, cuts), {}
        # How many lines there are shows how often they can be read: first a few looks, and then the rest.
        few = when[::max(1, len(when) // 4)][:5]
        reads = _reads(old, how, size, few, SIZES["old"], 1.0, seen)
        lines = max((len(one) for _, one in reads), default=0)
        if lines * len(when) > WORDS:
            when = sorted({*_when(many, rate, cuts, max(FEWEST, WORDS // lines)), *few})
        reads += _reads(old, how, size, [n for n in when if n not in few], SIZES["old"], 1.0, seen)
        both = [(n, "old", one) for n, one in reads]

        def in_new(frames_: list[int]) -> list[tuple[int, str, list[dict]]]:
            if new is None or now is None:
                return []
            large = change_clip._within({"width": size[0] * 9 / 4, "height": size[1] * 9 / 4})
            there = {n: pairs[n] if pairs is not None else n for n in frames_}
            read = dict(_reads(new, change_clip._plain(now, *large), large, sorted(set(there.values())), SIZES["new"], size[0] / large[0], {}))
            return [(n, "new", read[m]) for n, m in there.items() if m in read]
        both += in_new(when)
        found = _lines(frames, cuts, both)
        # Where a line is lost in the middle of its shot, such as in a shake, a second look close to that finds it again.
        again = sorted({n for line in found for edge, way, end in ((line.last, 1, line.shot[1] - 1), (line.first, -1, line.shot[0])) if edge != end
                        for n in (edge + 2 * way, edge + 5 * way) if line.shot[0] <= n < line.shot[1]} - set(when))
        if found and len(found) <= FEW and again:
            again = again[::-(-len(again) // AGAIN)]
            both += [(n, "old", one) for n, one in _reads(old, how, size, again, SIZES["old"], 1.0, {})] + in_new(again)
            found = _lines(frames, cuts, both)
        for line in found:
            line.part = line.small()
            own = new is None or not _right(line)
            line.boxes = [*([line.corners, *(line.back(n, one["corners"]) for n, _, one in line.read)] if own else []), *line.more]
            line.sudden = line.at_once(frames)
            line.dropped = not any(line.part.values()) and line.drops(frames)
        return [line for line in found if any(line.part.values()) and line.boxes], [line for line in found if not any(line.part.values())]
    finally:
        frames = None
        path.unlink(missing_ok=True)


def _reads(film: Path, how: str, size: tuple[int, int], when: list[int], long: int, scale: float, seen: dict) -> list[tuple[int, list[dict]]]:
    """What stands in these frames of a film. A picture that is the same as the last one that was read is not read again. It is the
    same when no small spot of it has changed: over a whole still picture a price that changes is next to nothing."""
    out = []
    for n, picture in _pictures(film, how, size, when):
        grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
        if "was" not in seen or cv2.blur(cv2.absdiff(grey, seen["was"]), (9, 9)).max() > SPOT:
            seen |= {"was": grey, "read": _read(picture, long, scale)}
        out.append((n, seen["read"]))
    return out


def told(lines: list[_Line], facts: dict, rate: float) -> str:
    """Where the small letters stand, in words: the seconds, the place and the height of the ones that stay longest."""
    size, blocks = change_clip._within(facts, 720), []
    for line in sorted(lines, key=lambda line: line.first - line.last):
        frames = [n for n, part in line.part.items() if part > 0]
        first, last, tall = min(frames), max(frames), float(np.median([line.tall(n) for n in frames]))
        x, y = line.at(frames[len(frames) // 2]).mean(axis=0)
        place = _place(x / size[0], y / size[1])
        same = next((one for one in blocks if one["place"] == place and first <= one["last"] + rate / 2 and one["first"] <= last + rate / 2), None)
        if same:
            same |= {"first": min(same["first"], first), "last": max(same["last"], last), "tall": min(same["tall"], tall)}
        else:
            blocks.append({"place": place, "first": first, "last": last, "tall": tall})
    words = [f"at {one['first'] / rate:.1f} to {max((one['last'] + 1) / rate, one['first'] / rate + 0.1):.1f} seconds, {one['place']}, about {max(5, round(one['tall'] * facts['width'] / size[0]))} pixels high"
             for one in sorted(blocks[:3], key=lambda one: one["first"])]
    more = len(blocks) - 3
    return "; ".join(words) + (f"; and in {more} more place{'s' if more > 1 else ''}" if more > 0 else "")


def _place(across: float, down: float) -> str:
    across, down = (min(2, max(0, int(3 * one))) for one in (across, down))
    words = f"{('at the top', '', 'at the bottom')[down]} {('on the left', '', 'on the right')[across]}".strip()
    return words or "in the middle"


class Kept:
    """The places of the lines in every frame, and the plain enlargement that comes there."""

    def __init__(self, lines: list[_Line], large: list[_Line]):
        self.lines, self.large = lines, large

    def into(self, n: int, made: np.ndarray, old: np.ndarray, small: tuple[int, int], size: tuple[int, int]) -> np.ndarray:
        """The finished frame `n` with its small letters as the original has them. Both frames are the bytes of yuv420p."""
        share = self.share(n, small)
        if share is None:
            return made
        out, at, here = made.copy(), 0, 0
        for plane in range(3):
            (w, h), (wide, high) = ((side[0] >> (plane > 0), side[1] >> (plane > 0)) for side in (small, size))
            part = cv2.resize(share, (w, h), interpolation=cv2.INTER_AREA) if plane else share
            rows, columns = np.flatnonzero((part > 0.002).any(axis=1)), np.flatnonzero((part > 0.002).any(axis=0))
            if rows.size:
                area = np.s_[rows[0] * high // h:min(high, -(-(rows[-1] + 1) * high // h)), columns[0] * wide // w:min(wide, -(-(columns[-1] + 1) * wide // w))]
                plain = cv2.resize(old[here:here + w * h].reshape(h, w), (wide, high), interpolation=cv2.INTER_LANCZOS4)[area].astype(np.float32)
                if plane == 0:   # a little crisper, and no more: an edge that rings is a new stroke
                    plain += CRISPER * (plain - cv2.GaussianBlur(plain, (0, 0), 0.9 * wide / w))
                view, much = out[at:at + wide * high].reshape(high, wide), cv2.resize(part, (wide, high), interpolation=cv2.INTER_LINEAR)[area]
                view[area] = np.clip(view[area] * (1 - much) + plain * much + 0.5, 0, 255).astype(np.uint8)
            at, here = at + wide * high, here + w * h
        return out

    def share(self, n: int, size: tuple[int, int]) -> np.ndarray | None:
        """How much of each point is taken from the plain enlargement in frame `n`, from 0 to 1. None when nothing is. All places
        are drawn into one mask, the weak ones first, and get one soft edge."""
        places = [(1.0, 10.0, [line.at(line.last)]) for line in self.large if n == line.last + 1 and line.dropped]   # a caption that has just gone leaves a trace of its edges, for one frame
        for line in self.lines:
            if strong := self._strong(line, n):
                places.append((strong, float(np.linalg.norm(line.corners[3] - line.corners[0])) * line.grows(n), [_wider(line.at(n, corners), 0.25) for corners in line.boxes]))
        if not places:
            return None
        out = np.zeros(size[::-1], np.float32)
        for strong, _, boxes in sorted(places, key=lambda one: one[0]):
            for box in boxes:
                _fill(out, box, strong)
        out = cv2.GaussianBlur(out, (0, 0), max(1.0, 0.2 * float(np.median([high for _, high, _ in places]))))
        front = [line.at(n) for line in self.large if n in line.places]   # a caption that stands in front of a label stays crisp
        if front:
            mask = np.zeros(size[::-1], np.float32)
            for box in front:
                _fill(mask, box, 1.0)
            out *= 1 - cv2.GaussianBlur(mask, (0, 0), 1.5)
        return out

    @staticmethod
    def _strong(line: _Line, n: int) -> float:
        """How much of a line is taken from the original in frame `n`. Where it is lost in the middle of its shot, its place goes
        over slowly. At a cut it ends with the shot."""
        if n not in line.places:
            return 0.0
        return line.part[n] * min(1.0, (n - line.first + 1) / (FADE + 1) if line.first > line.shot[0] and not line.sudden[0] else 1.0, (line.last - n + 1) / (FADE + 1) if line.last < line.shot[1] - 1 and not line.sudden[1] else 1.0)


def _fill(mask: np.ndarray, box: np.ndarray, strong: float) -> None:
    cv2.fillPoly(mask, [np.round(box * 16).astype(np.int32)], strong, cv2.LINE_AA, 4)
