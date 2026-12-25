"""Which part of a cut-out is the thing that the person named. An image model paints everything else in one flat colour
(the marked picture). It redraws the thing on the way, a little off and never pixel for pixel, so nothing of its picture
reaches the person. It is laid over the photo and says only what of the cut-out stays."""
from __future__ import annotations

import cv2
import numpy as np

from adapters import given

# The shapes in which the model draws, by the pixels that it really gives. In another shape it moves and redraws the thing,
# so the photo is brought to one of these before it leaves.
SHAPES = {"1:1": (2048, 2048), "2:3": (1696, 2528), "3:2": (2528, 1696), "3:4": (1792, 2400), "4:3": (2400, 1792), "4:5": (1856, 2304),
          "5:4": (2304, 1856), "9:16": (1536, 2752), "16:9": (2752, 1536), "21:9": (3168, 1344)}
SIDE = 2048                    # the longest side of the picture that leaves for the mark
GREEN, MAGENTA, BLUE = (0, 255, 0), (255, 0, 255), (255, 0, 0)   # as cv2 has them, blue first
NAMED = {GREEN: "green, #00FF00", MAGENTA: "magenta, #FF00FF", BLUE: "blue, #0000FF"}   # the first that is far from the photo is taken


def _key(picture: np.ndarray, colour: tuple) -> np.ndarray:
    """How much of the flat colour a pixel holds, from 0 to 1: its strong channels above its weak ones."""
    channels = picture.astype(np.float32) / 255
    strong = np.minimum.reduce([channels[:, :, n] for n in range(3) if colour[n]])
    weak = np.maximum.reduce([channels[:, :, n] for n in range(3) if not colour[n]])
    return np.clip(strong - weak, 0, 1)


def _colour_for(photo: np.ndarray) -> tuple:
    """The flat colour for all but the thing, chosen away from the colours of the photo: a plant would be lost on green, and
    so would a bottle that lets a green garden through."""
    small = cv2.resize(photo, (256, 256), interpolation=cv2.INTER_AREA)
    holds = {colour: (float((_key(small, colour) > 0.35).mean()), float((_key(small, colour) > 0.12).mean())) for colour in NAMED}
    return min(holds, key=holds.get)      # a small green sign on the thing would be cut out of it too


def _room(width: int, height: int) -> tuple[str, int, int, int, int]:
    """The nearest shape, the size of the photo with room around it in that shape, and where the photo lies in it."""
    shape = min(SHAPES, key=lambda name: abs(np.log(SHAPES[name][0] / SHAPES[name][1] / (width / height))))
    ratio = SHAPES[shape][0] / SHAPES[shape][1]
    wide, high = max(width, round(height * ratio)), max(height, round(width / ratio))
    return shape, wide, high, (wide - width) // 2, (high - height) // 2


def sent(photo: np.ndarray) -> dict:
    """The photo as it leaves for the mark (`blob`), the `shape` that is asked for and the `colour` of all the rest."""
    height, width = photo.shape[:2]
    shape, wide, high, left, top = _room(width, height)
    scale, colour = min(1.0, SIDE / max(wide, high)), _colour_for(photo)
    room = np.empty((round(high * scale), round(wide * scale), 3), np.uint8)
    room[:] = colour
    small = photo if scale == 1 else cv2.resize(photo, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    y, x = min(round(top * scale), room.shape[0] - small.shape[0]), min(round(left * scale), room.shape[1] - small.shape[1])
    room[max(y, 0):max(y, 0) + small.shape[0], max(x, 0):max(x, 0) + small.shape[1]] = small[:room.shape[0], :room.shape[1]]
    return {"blob": cv2.imencode(".jpg", room, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes(), "shape": shape, "colour": NAMED[colour]}


def asked(subject: str, colour: str) -> str:
    """The words for the model. Asked only to "replace everything else", it once laid a green glow over the room and left it standing."""
    return (f"Cut {subject} out of this photo and lay it on a flat chroma key ground. Every pixel that is not {subject} becomes one solid pure {colour}, "
            f"from edge to edge of the picture: the room, the floor, the furniture, every other object, and all that is seen through gaps and holes. "
            f"No gradient, no glow, no shadow, nothing left of the old scene. {subject[0].upper() + subject[1:]} stays exactly as it is, every pixel in the same place, "
            "at the same size, in the same light.")


WORK = 1200                    # the long side at which the marked picture is laid over the photo
FLAT = 0.06                    # the largest share of the picture that may lie between the flat colour and the thing
SHARE, POINTS = 0.72, 12       # how much nearer the best of two points is than the next, and the fewest that say how the picture lies
REACHES = (40, 24, 12, 8, 6, 5, 5)   # how far from the outline its edge in the photo is looked for, nearer each time
LINE, ALIKE = 0.75, 0.3        # the least share of the outline that lies on an edge of the photo, and how alike the inside is, from -1 to 1
PLAIN = 0.9                    # when the outline fits this well, the inside may be too plain to say anything, such as white on white


def _whole(marked: np.ndarray, cut: np.ndarray, asked_for: tuple) -> np.ndarray | None:
    """How much of each pixel is the thing, from 0 to 1, or None when the model did not separate it. The flat colour is the one
    that this picture really has. There are three ways to read it, and the first that leaves almost nothing between the two counts:
    how strong the colour is; its hue alone, because now and then the model lays the colour over the room like coloured glass, with the
    floor still to be seen in it; and whether it is that very colour, because glass lets some of it through. `cut` is the
    transparency of the cut-out, as this picture has it: black tools on such a floor have no hue, and are not in the cut-out."""
    # The colour that was asked for, and only when the model did not lay it, the one that it laid instead. A blue box can fill more of the picture.
    colour = asked_for if float((_key(marked, asked_for) > 0.5).mean()) > 0.02 else max(NAMED, key=lambda one: float((_key(marked, one) > 0.5).mean()))
    key = _key(marked, colour)
    if not (key > 0.5).any():
        return None
    strong = np.minimum.reduce([marked[:, :, n] for n in range(3) if colour[n]]).astype(np.float32) / 255
    flat = np.median(marked[key > 0.9 * float(key.max())], axis=0)
    off = cv2.GaussianBlur(np.abs(marked.astype(np.float32) - flat).max(axis=2) / 255, (0, 0), 0.7)
    for way, whole in (("strength", 1 - key / float(np.median(key[key > 0.5]))), ("hue", 1 - key / np.maximum(strong, 0.15)), ("same", (off - 0.05) / 0.08)):
        whole = np.clip(whole, 0, 1)
        if way == "hue":
            count, names, stats, _ = cv2.connectedComponentsWithStats((whole > 0.4).astype(np.uint8), connectivity=8)
            size = stats[:, cv2.CC_STAT_AREA]
            stray = (np.bincount(names.ravel(), cut.ravel(), count) < 0.5 * size) & (size < 0.05 * size[1:].max(initial=1))
            stray[0] = False
            whole[stray[names]] = 0
        if float(((whole > 0.3) & (whole < 0.8)).mean()) <= FLAT and 0.0005 < float((whole > 0.5).mean()) < 0.995:
            return whole
    return None


def _points(photo: np.ndarray, drawn: np.ndarray, thing: np.ndarray) -> np.ndarray | None:
    """How the marked picture lies over the photo, by points that both show. A plain thing has too few of them."""
    finder = cv2.SIFT_create(5000, contrastThreshold=0.02)
    (here, one), (there, two) = finder.detectAndCompute(photo, None), finder.detectAndCompute(drawn, (thing > 0.95).astype(np.uint8) * 255)
    if one is None or two is None or len(here) < 2 or len(there) < POINTS:
        return None
    pairs = [best for best, next_ in cv2.BFMatcher().knnMatch(two, one, k=2) if best.distance < SHARE * next_.distance]
    if len(pairs) < POINTS:
        return None
    lies, good = cv2.estimateAffine2D(np.float32([there[p.queryIdx].pt for p in pairs]), np.float32([here[p.trainIdx].pt for p in pairs]),
                                      ransacReprojThreshold=3.0, maxIters=5000, confidence=0.999)
    return lies if lies is not None and int(good.sum()) >= POINTS else None


def inside(thing: np.ndarray) -> np.ndarray:
    """How far each pixel lies inside the thing, in pixels, and outside of it below 0."""
    within = (thing > 0.5).astype(np.uint8)
    return cv2.distanceTransform(within, cv2.DIST_L2, 5) - cv2.distanceTransform(1 - within, cv2.DIST_L2, 5)


def _outline(photo: np.ndarray, cut: np.ndarray, thing: np.ndarray, lies: np.ndarray, reaches: tuple = REACHES) -> tuple[np.ndarray, float]:
    """Lay the outline of the thing on the edges of the photo and of the cut-out, which both show it where it really is. It
    gives the better place, and the share of the outline that has found an edge there. This works for a thin or plain thing too."""
    depth = cv2.GaussianBlur(inside(thing), (0, 0), 1.5)
    down, right = np.gradient(depth)
    ys, xs = np.nonzero((np.abs(inside(thing)) <= 1) & (thing > 0.5))
    height, width = thing.shape
    here = (xs > 6) & (ys > 6) & (xs < width - 6) & (ys < height - 6)       # where the photo ends there is no edge to find
    if here.sum() < 50:
        return lies, 0.0
    pick = np.random.default_rng(1).permutation(int(here.sum()))[:4000]
    xs, ys = xs[here][pick], ys[here][pick]
    at, inward = np.stack([xs, ys], 1).astype(np.float64), np.stack([right[ys, xs], down[ys, xs]], 1)

    def slope(picture: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        soft = cv2.GaussianBlur(picture.astype(np.float32), (0, 0), 1.0)
        return cv2.Sobel(soft, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(soft, cv2.CV_32F, 0, 1) / 8
    seen, known = slope(photo), slope(cut * 255)
    lies, share = np.float64(lies).copy(), 0.0
    for reach in reaches:
        now = at @ lies[:, :2].T + lies[:, 2]
        turned = inward @ np.linalg.inv(lies[:, :2])
        turned /= np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-6)
        steps = np.arange(-reach, reach + 1)
        x, y = ((now[:, None, n] + steps * turned[:, None, n]).astype(np.float32) for n in (0, 1))

        def across(slopes: tuple) -> np.ndarray:
            return sum(cv2.remap(one, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) * turned[:, None, n] for n, one in enumerate(slopes))
        found = (2 * np.maximum(across(known), 0) + np.minimum(np.abs(across(seen)), 30)) * np.exp(-(steps / (0.6 * reach)) ** 2 / 2)
        best = found.argmax(1)
        strong, off = found[np.arange(len(found)), best], steps[best]
        clear = strong > 4
        weight = base = clear * np.minimum(strong, 60)
        middle = now.mean(0)
        near = (now - middle) / 200
        turns = np.concatenate([turned[:, :1] * near, turned[:, :1], turned[:, 1:] * near, turned[:, 1:]], 1)
        for _ in range(8):   # one that is far off counts less each time
            pull = weight[:, None] * turns
            move = np.linalg.solve(pull.T @ turns + np.diag([30, 30, 1e-3, 30, 30, 1e-3]) * weight.mean() + 1e-6 * np.eye(6), pull.T @ off)
            wrong = np.abs(turns @ move - off)
            weight = base / (1 + (wrong / 2) ** 2)
        bend = np.eye(2) + np.array([[move[0], move[1]], [move[3], move[4]]]) / 200
        lies = np.concatenate([bend @ lies[:, :2], (bend @ (lies[:, 2] - middle) + middle + move[[2, 5]])[:, None]], 1)
        share = float((clear & (wrong <= 2)).mean())
    return lies, share


def _alike(photo: np.ndarray, drawn: np.ndarray, thing: np.ndarray) -> float:
    """How alike both are inside the thing, from -1 to 1: the fine shapes around each spot, light and colour taken out."""
    a, b, own = photo.astype(np.float32), drawn.astype(np.float32), (thing > 0.9).astype(np.float32)
    whole = np.maximum(cv2.GaussianBlur(own, (0, 0), 6), 1e-3)

    def mean(picture: np.ndarray) -> np.ndarray:
        return cv2.GaussianBlur(picture * own, (0, 0), 6) / whole
    a, b = a - mean(a), b - mean(b)
    one, two = np.maximum(mean(a * a), 0), np.maximum(mean(b * b), 0)
    counts = own * np.minimum(np.sqrt(one), 20)          # a spot with nothing on it says nothing
    return float((counts * mean(a * b) / np.sqrt(one * two + 4)).sum() / max(float(counts.sum()), 1e-3))


def _filled(thing: np.ndarray) -> np.ndarray:
    """The thing without its openings, for the outer outline alone."""
    count, names, stats, _ = cv2.connectedComponentsWithStats((thing < 0.5).astype(np.uint8), connectivity=4)
    small = stats[:, cv2.CC_STAT_AREA] < LARGE * float((thing > 0.5).sum())
    small[0] = False
    return np.where(small[names], 1, thing).astype(np.float32)


def laid(photo: np.ndarray, marked: np.ndarray, cut: np.ndarray) -> dict:
    """The thing as the marked picture shows it, brought to its place in the photo (`thing`, from 0 to 1), how well it fits
    (`outline`, `alike`), and `wrong`: why it cannot be used, or None. `cut` is the transparency of the cut-out, from 0 to 1."""
    height, width = photo.shape[:2]
    _, wide, high, left, top = _room(width, height)
    room = np.zeros((high, wide), np.float32)
    room[top:top + height, left:left + width] = cut
    whole = _whole(marked, cv2.resize(room, marked.shape[1::-1], interpolation=cv2.INTER_AREA), _colour_for(photo))
    out = {"outline": 0.0, "alike": 0.0, "thing": None}
    if whole is None:
        return {**out, "wrong": "the model did not separate it from the rest of the photo"}
    scale = WORK / max(width, height)
    size, room = (round(width * scale), round(height * scale)), (round(wide * scale), round(high * scale))
    here, drawn = (cv2.cvtColor(cv2.resize(one, to, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY) for one, to in ((photo, size), (marked, room)))
    mask, small = (cv2.resize(one.astype(np.float32), to, interpolation=cv2.INTER_AREA) for one, to in ((whole, room), (cut, size)))
    starts = [np.array([[1.0, 0, -left * scale], [0, 1, -top * scale]])]
    if (points := _points(here, drawn, mask)) is not None:
        starts.insert(0, points)
    def tried(lies: np.ndarray, reaches: tuple) -> tuple:
        lies, share = _outline(here, small, mask, lies, reaches)
        return lies, share, _alike(here, *(cv2.warpAffine(one, lies, size, flags=cv2.INTER_LINEAR) for one in (drawn, mask)))
    # An edge beside the thing, such as the one of the table under it, can pull the outline away. The grain inside it says so.
    found = [tried(start, reaches) for start in starts for reaches in (REACHES, REACHES[-1:])]
    best = max(found, key=lambda one: one[1] + one[2])
    lies, share, alike = best
    if share < LINE:   # the model painted openings where the photo shows none, such as holes with the thing's own far side in them
        filled = _filled(mask)
        lies, share = _outline(here, small, filled, lies, REACHES[-1:])
    out |= {"outline": round(share, 3), "alike": round(alike, 3)}
    if share < LINE or (alike < ALIKE and share < PLAIN):
        return {**out, "wrong": "the model drew it in another place or in another shape than in the photo"}
    full = np.concatenate([lies[:, :2] * [room[0] / whole.shape[1] / scale, room[1] / whole.shape[0] / scale], lies[:, 2:] / scale], 1)
    # The marked picture is smaller than the photo, so a narrow gap between two bars is only a dent in it, and a wire a faint line.
    whole = np.clip(whole + 1.2 * (cv2.GaussianBlur(whole, (0, 0), 0.6) - cv2.GaussianBlur(whole, (0, 0), 3)), 0, 1)
    return {**out, "thing": cv2.warpAffine(whole, full, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE).clip(0, 1), "wrong": None}


TILE = 1536                    # the side of the part of a photo that is worked on at once, so that a large one fits into the memory
NEAR, THIN = 0.003, 0.008      # how far from the outline the edge is drawn anew, and how thick a thin part is, as shares of the long side
ROUGH = 0.35                   # how far an outline wanders from its smooth course before it is fur, in pixels of a photo of 2,400
COURSE = 2400                  # the long side at which the course of an outline is looked at
SMALL, OTHER = 0.01, 30        # how small an opening is that has to prove itself, as a share of the thing, and how far its colour is from the thing's
CELLS = (20, 64, 64)           # into how many steps lightness and the two axes of colour are parted
LARGE = 0.05                   # up to this share of the thing an opening is judged by its colours. Real ones on 17 photos had -0.9 to -3.3,
#                                and the holes of a colander with its far side in them -0.9 to 4.7, most of them above 2
TOLD = 0.003                   # openings that make up more of the thing than this, and on which the two models differ, are named
SEEN = 0.02                    # how much stronger the marked picture has to show a thin part than what lies around it


def _fewer(picture: np.ndarray) -> np.ndarray:
    """A mask at the size at which its course is looked at. What is asked there is wide and soft, and a large photo would take minutes."""
    scale = COURSE / max(picture.shape)
    return picture if scale >= 1 else cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def _along(line: np.ndarray, value: np.ndarray, reach: float) -> np.ndarray:
    """The mean of a value along the outline, near each pixel."""
    return cv2.GaussianBlur(value, (0, 0), reach) / np.maximum(cv2.GaussianBlur(line, (0, 0), reach), 1e-4)


def _edge(photo: np.ndarray, solid: np.ndarray, reach: int) -> tuple[np.ndarray, np.ndarray]:
    """The outline of the thing drawn anew by the colours of the photo (He, "Guided Image Filtering", 2010): along a hard edge
    it is hard, and along fur it takes the hairs. The second answer says how hard it is, from 0 to 1. `solid` is 0 or 1. Only the pixels near the outline are worked on."""
    out, (height, width), around = solid.astype(np.float32), solid.shape, 4 * reach
    band = np.abs(inside(solid)) <= 2 * reach

    def mean(picture: np.ndarray) -> np.ndarray:
        return cv2.blur(picture, (2 * reach + 1, 2 * reach + 1), borderType=cv2.BORDER_REFLECT)
    for y in range(0, height, TILE):
        for x in range(0, width, TILE):
            mine = (slice(y, y + TILE), slice(x, x + TILE))
            if not band[mine].any():
                continue
            top, left = max(0, y - around), max(0, x - around)
            wide = (slice(top, y + TILE + around), slice(left, x + TILE + around))
            colours, own = photo[wide].astype(np.float32) / 255, solid[wide].astype(np.float32)
            mid, share = mean(colours), mean(own)
            differ = mean(colours * own[:, :, None]) - mid * share[:, :, None]
            def spread(i: int, j: int) -> np.ndarray:
                return mean(colours[:, :, i] * colours[:, :, j]) - mid[:, :, i] * mid[:, :, j] + (1e-4 if i == j else 0)
            a, b, c, d, e, f = (spread(*pair) for pair in ((0, 0), (0, 1), (0, 2), (1, 1), (1, 2), (2, 2)))
            # The three equations of each pixel, solved by their minors: a general solver takes thirty times as long.
            minors = d * f - e * e, c * e - b * f, b * e - c * d, a * f - c * c, b * c - a * e, a * d - b * b
            whole = a * minors[0] + b * minors[1] + c * minors[2]
            slope = np.dstack([sum(minors[n] * differ[:, :, k] for k, n in enumerate(row)) / whole for row in ((0, 1, 2), (1, 3, 4), (2, 4, 5))])
            made = (mean(slope) * colours).sum(axis=2) + mean(share - (slope * mid).sum(axis=2))
            here = (slice(y - top, y - top + TILE), slice(x - left, x - left + TILE))
            out[mine] = np.where(band[mine], made[here], out[mine])
    # Where the outline is smooth, the thing is hard, and a soft edge there is only the floor in the same tone: it is made steep and
    # drawn in by a hair. Where the outline is rough, those are hairs, and nothing of them is taken.
    small, near = _fewer(solid.astype(np.float32)), max(3, round(NEAR * min(max(height, width), COURSE)))
    whole = (small > 0.5).astype(np.uint8)
    even = (cv2.GaussianBlur(whole.astype(np.float32), (0, 0), near) > 0.5).astype(np.uint8)
    line = (whole != cv2.erode(whole, np.ones((3, 3), np.uint8))).astype(np.float32)
    rough = _along(line, (even != whole).astype(np.float32), 12 * near) * COURSE / max(whole.shape)
    hard = cv2.resize(np.clip((ROUGH - rough) / (ROUGH / 2), 0, 1), (width, height), interpolation=cv2.INTER_LINEAR)
    out += hard * (cv2.GaussianBlur(out, (0, 0), 0.3 * reach) - out)       # the grain of paper or cloth makes no teeth in it
    return np.clip((out - 0.5 - 0.15 * hard) * (1.1 + 2.4 * hard) + 0.5, 0, 1), hard


def _own_line(cut: np.ndarray, thing: np.ndarray, hard: np.ndarray, reach: int) -> tuple[np.ndarray, np.ndarray]:
    """Where the cut-out has found the edge of the thing itself, from 0 to 1, and how far out it may run there. Along a hard
    edge its own line is the smoother one, also for white on white."""
    long, depth = max(cut.shape), inside(thing)
    line = (np.abs(depth) <= 1).astype(np.float32)
    ends = line * (cv2.distanceTransform((cut > 0.5).astype(np.uint8), cv2.DIST_L2, 5) < 1.5 * reach)
    share = _along(_fewer(line), _fewer(ends), 3 * max(3, round(NEAR * min(long, COURSE))))
    found = hard * cv2.resize(np.clip(5 * share - 4, 0, 1), cut.shape[::-1], interpolation=cv2.INTER_LINEAR)
    return found, np.clip(depth / max(1.0, long / COURSE) + 2.5, 0, 1)


def _thin_parts(cut: np.ndarray, thing: np.ndarray) -> np.ndarray | None:
    """The thin parts of the cut-out, such as spokes and wires, of which the marked picture shows a trace."""
    long, whole = max(cut.shape), (cut > 0.5).astype(np.uint8)
    thick = max(3, round(THIN * long)) / 2
    stout = cv2.distanceTransform(whole, cv2.DIST_L2, 5) > thick
    fine = whole * (cv2.distanceTransform(1 - stout.astype(np.uint8), cv2.DIST_L2, 5) > thick)     # where no disk of this size fits
    count, names, stats, _ = cv2.connectedComponentsWithStats(fine, connectivity=8)
    if count < 2:
        return None
    grain = max(0.8, long / 1700)          # what one pixel of the marked picture covers here
    trace = cv2.GaussianBlur(thing, (0, 0), grain) - cv2.GaussianBlur(thing, (0, 0), 4 * grain)
    on = names > 0
    stays = np.bincount(names[on], trace[on], count) / np.maximum(stats[:, cv2.CC_STAT_AREA], 1) > SEEN
    stays[0] = False
    parts, wide = stays[names].astype(np.uint8), 2 * round(2 * thick) + 1
    # Where two of them cross, the cut-out often fills the corner between them. There each pixel needs its own trace.
    cross = (cv2.dilate(parts, np.ones((wide, wide), np.uint8)) > 0) & (trace > 3 * SEEN)
    return (cv2.dilate(parts, np.ones((5, 5), np.uint8)) > 0) | cross


def chosen(photo: np.ndarray, cut: np.ndarray, thing: np.ndarray) -> np.ndarray:
    """What of the cut-out stays: the part that the marked picture shows. Where the cut-out goes on into something else, such as a
    table under a bag, the photo says where the edge runs. A thin part, such as a spoke or a wire, keeps the edge of the cut-out,
    because the marked picture is too small for it."""
    reach = max(3, round(NEAR * max(cut.shape)))
    edge, hard = _edge(photo, (thing > 0.5).astype(np.uint8), reach)
    found, room = _own_line(cut, thing, hard, reach)
    left = np.minimum(cut, edge * (1 - found) + room * found)
    del edge, hard, found, room
    thin = _thin_parts(cut, thing)
    return left if thin is None else np.where(thin, cut, left)


def _hues(picture: np.ndarray, where: np.ndarray) -> np.ndarray:
    """How often each colour stands there: a soft count over lightness and the two axes of colour."""
    held = picture[where] if where.any() else np.zeros((1, 3), np.float32)
    out, _ = np.histogramdd(held, bins=CELLS, range=((0, 100), (-128, 128), (-128, 128)))
    for axis in range(3):
        out = (np.roll(out, 1, axis) + 2 * out + np.roll(out, -1, axis)) / 4
    return out / max(float(out.sum()), 1.0)


def _own_colour(photo: np.ndarray, cut: np.ndarray, thing: np.ndarray, spots: list[np.ndarray]) -> list[float]:
    """For each opening, how much more its colours belong to the thing than to what is around the thing, as a logarithm. Through the
    holes of a colander its own far side is seen, and through a stand the wall behind it."""
    scale = min(1.0, WORK / max(photo.shape[:2]))
    size = (round(photo.shape[1] * scale), round(photo.shape[0] * scale))
    small, a, b = (cv2.resize(one, size, interpolation=cv2.INTER_AREA) for one in (photo, cut.astype(np.float32), thing.astype(np.float32)))
    lab = cv2.cvtColor(small.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
    own, other = _hues(lab, (a > 0.95) & (b > 0.8)), _hues(lab, b < 0.05)      # all around the thing, also a table that the cut-out kept
    out = []
    for colours in spots:
        seen = cv2.cvtColor(colours[None].astype(np.float32) / 255, cv2.COLOR_BGR2LAB)[0]
        cell = tuple(np.clip(((seen[:, n] - low) / step).astype(int), 0, CELLS[n] - 1) for n, (low, step) in enumerate(((0, 100 / CELLS[0]), (-128, 256 / CELLS[1]), (-128, 256 / CELLS[2]))))
        out.append(float(np.log((own[cell] + 1e-6) / (other[cell] + 1e-5)).mean()))   # a colour that stands nowhere else is not the thing's
    return out


def without_false_gaps(photo: np.ndarray, cut: np.ndarray, thing: np.ndarray) -> tuple[np.ndarray, str | None]:
    """The thing without the small openings that the model only guessed and the cut-out does not have: the dark places in the weave of
    a basket, which are as dark as the shadows of the thing itself, and the holes of a colander, in which its own far side is seen.
    A real one, such as a hole in a metal stand, shows the colours that are around the thing. The second answer is what a person has to look at."""
    count, names, stats, _ = cv2.connectedComponentsWithStats((thing < 0.5).astype(np.uint8), connectivity=4)
    size, whole = stats[:, cv2.CC_STAT_AREA], float((thing > 0.5).sum())
    held = np.bincount(names.ravel(), (cut > 0.5).ravel(), count) > 0.8 * size
    out, few = thing.copy(), [n for n in np.flatnonzero(held & (size < LARGE * whole)) if n]
    if not few:
        return out, None
    boxes = [(slice(stats[n, 1], stats[n, 1] + stats[n, 3]), slice(stats[n, 0], stats[n, 0] + stats[n, 2])) for n in few]
    fits = _own_colour(photo, cut, thing, [photo[box][names[box] == n] for n, box in zip(few, boxes)])
    # Many holes of one thing mostly show the same. It helps as much as they are sure: 1.0 in a basket whose slots show its far side
    # and now and then the floor beside it, and 2.5 in a colander.
    help_ = float(np.clip(np.median(fits) / 2.5, 0, 1))
    closed = 0
    for n, fit in zip(few, fits):
        x, y, wide, high = stats[n, :4]
        more = max(8, round(0.7 * max(wide, high)))
        spot = (slice(max(0, y - more), y + high + more), slice(max(0, x - more), x + wide + more))
        mine, own, colours = names[spot] == n, thing[spot] > 0.7, photo[spot].astype(np.float32)
        dark = False
        if own.any():
            shade, around = np.median(colours[mine], axis=0), colours[own]
            dark = float((np.abs(around - shade).max(axis=1) < OTHER).mean()) > 0.004 and shade.mean() < np.percentile(around.mean(axis=1), 25)
        if dark and size[n] < SMALL * whole or fit + help_ > 0:
            closed += 1
            out[spot][cv2.dilate(mine.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0] = 1
    if sum(size[n] for n in few) < TOLD * whole:
        return out, None
    return out, f"The two models did not agree on {len(few)} opening{'s' * (len(few) != 1)} in the subject. {closed} stayed closed and {len(few) - closed} {'was' if len(few) - closed == 1 else 'were'} cut open. Compare them with the photo."


def _largest(spots: np.ndarray, least: float) -> str | None:
    """Where the largest of these spots lies in the photo, when it is larger than that."""
    height, width = spots.shape
    count, _, stats, middles = cv2.connectedComponentsWithStats(spots.astype(np.uint8), connectivity=8)
    if count < 2 or stats[1:, cv2.CC_STAT_AREA].max() < least:
        return None
    x, y = middles[1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))]
    return f"{round(100 * x / width)}% from the left and {round(100 * y / height)}% from the top"


def mended(cut: np.ndarray, thing: np.ndarray) -> tuple[np.ndarray, str | None]:
    """The cut-out without the holes that it has in the middle of the thing, such as a slit along the shiny rim of a tin, and where
    the largest one was. Only a hole that is closed all round counts, and only where the marked picture shows the thing well
    inside its outline. A real opening is painted over there, so it stays open."""
    count, names, stats, _ = cv2.connectedComponentsWithStats((cut < 0.5).astype(np.uint8), connectivity=4)
    height, width = cut.shape
    x, y, wide, high = (stats[:, n] for n in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    closed = (x > 0) & (y > 0) & (x + wide < width) & (y + high < height)
    closed[0] = False                                                          # that one is the cut-out itself
    for n in np.flatnonzero(closed):                                           # a dent in the thing there is a real opening, only too narrow for it
        spot = (slice(y[n], y[n] + high[n]), slice(x[n], x[n] + wide[n]))
        closed[n] = float(np.percentile(thing[spot][names[spot] == n], 10)) > 0.96
    if not closed.any():
        return cut, None
    reach = max(3, round(NEAR * max(cut.shape)))
    around = cv2.dilate(closed[names].astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    deep = np.clip(inside(thing) - reach, 0, 1).astype(np.float32) * around
    return np.maximum(cut, deep), _largest((deep > 0.5) & (cut < 0.5), max(20.0, 0.0005 * float((thing > 0.5).sum())))


def lacks(cut: np.ndarray, thing: np.ndarray) -> tuple[float, str | None]:
    """How much of the thing the cut-out holds, from 0 to 1, and where the largest piece lies that it does not hold."""
    own = (thing > 0.5).astype(np.uint8)
    size = 2 * max(3, round(NEAR * max(cut.shape))) + 1
    gone = cv2.erode(own, np.ones((size, size), np.uint8)) & (cut < 0.5)      # a hair at the edge is no missing part
    held = 1 - float(((own > 0) & (cut < 0.5)).sum()) / max(float(own.sum()), 1.0)
    return held, _largest(gone, max(20.0, 0.001 * float(own.sum())))
