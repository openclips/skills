"""`remove-background`: one model shows which thing is meant, another finds the edges, and this computer joins them. The service here
is a fake, and the photos are drawn: a dark bag on a wooden table, with a lamp beside it that the cut-out keeps too."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import cutout, cutout_mark, given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import corekit
from tests.corekit import ROOT

SLUG = "remove-background"
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(not any((ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file() for folder in ("packs", "drafts")),
                                                          reason=f"{SLUG} is not in this repository")]
YES, BAG = "yes, cut it out (yes, do it)", "the black bag"
WIDE, HIGH = 640, 480
WHITE = {"ground": "white", "shadow": "none", "subject": BAG}


def png(picture: np.ndarray) -> bytes:
    return cv2.imencode(".png", picture)[1].tobytes()


def read(blob: bytes) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_UNCHANGED)


def grain(colour: tuple, strength: float, seed: int, shape=(HIGH, WIDE)) -> np.ndarray:
    """A surface of one colour with a grain, so that there are points to find on it."""
    spots = cv2.GaussianBlur(np.random.default_rng(seed).normal(0, 1, shape).astype(np.float32), (0, 0), 1.6)
    return np.clip(np.array(colour, np.float32) + (spots / spots.std() * strength)[:, :, None], 0, 255).astype(np.uint8)


def shape_of(draw) -> np.ndarray:
    mask = np.zeros((HIGH * 4, WIDE * 4), np.uint8)
    draw(mask)
    return cv2.resize(mask, (WIDE, HIGH), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def box(left, top, right, bottom):
    return lambda mask: cv2.rectangle(mask, (left * 4, top * 4), (right * 4, bottom * 4), 255, -1)


BODY, TABLE, LAMP = shape_of(box(240, 140, 420, 360)), shape_of(box(0, 300, 560, 479)), shape_of(box(60, 180, 130, 300))
ROOM, WOOD = (205, 200, 195), (60, 110, 175)


def laid_on(ground: np.ndarray, *things) -> np.ndarray:
    for colours, mask in things:
        ground = ground * (1 - mask[:, :, None]) + colours * mask[:, :, None]
    return ground.round().astype(np.uint8)


def scene(body: np.ndarray = BODY, colour=(38, 34, 30), strength=14.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The photo, the cut-out's transparency (bag, table and lamp together), and the bag's own colours."""
    own = grain(colour, strength, 3)
    photo = laid_on(grain(ROOM, 3, 1), (grain(WOOD, 12, 2), TABLE), (grain((150, 200, 230), 6, 4), LAMP), (own, body))
    return photo, np.maximum.reduce([body, TABLE, LAMP]), own


def drawn(own: np.ndarray, body: np.ndarray, colour=(0, 255, 0), *, move=(0.0, 0.0), size=1.0) -> np.ndarray:
    """What the image model answers: the thing on the flat colour, at its own size and a little off."""
    flat = np.full((HIGH, WIDE, 3), colour, np.uint8)
    lies = np.float32([[size, 0, move[0] + WIDE / 2 * (1 - size)], [0, size, move[1] + HIGH / 2 * (1 - size)]])
    picture = cv2.warpAffine(laid_on(flat, (own, body)), lies, (WIDE, HIGH), borderValue=colour)
    return cv2.resize(picture, (600, 448), interpolation=cv2.INTER_AREA)


def cut_of(photo: np.ndarray, alpha: np.ndarray) -> bytes:
    return png(np.dstack([photo, (alpha * 255).round().astype(np.uint8)]))


def joined(photo, alpha, marked, **options) -> dict:
    return cutout.finish(png(photo), {"mark": png(marked), "cut": cut_of(photo, alpha)}, {**WHITE, **options})


# --- the join ------------------------------------------------------------------------------------------------------

def test_only_the_named_thing_stays_with_the_photos_own_pixels():
    photo, alpha, own = scene()
    out = joined(photo, alpha, drawn(own, BODY, move=(3, -2), size=1.01), ground="transparent")
    made = read(out["blob"])
    clear, solid = made[:, :, 3] == 0, made[:, :, 3] == 255
    assert clear[TABLE * (BODY == 0) > 0.5][: 60 * WIDE].mean() > 0.97 and clear[LAMP > 0].all(), "the table or the lamp stayed"
    assert solid[cv2.erode(BODY, np.ones((7, 7))) == 1].all() and np.array_equal(made[:, :, :3][solid], photo[solid])
    assert out["measured"]["taken_away"] > 0.4 and "more than the marked picture shows" in " ".join(out["said"])
    assert out["measured"]["outline_fits"] > 0.9 and out["warnings"] == []


def test_nothing_of_the_table_is_left_around_the_thing():
    """The rim: beside the table the cut-out has no edge of its own, so a line of wood would stand out on white."""
    photo, alpha, own = scene()
    made = read(joined(photo, alpha, drawn(own, BODY, move=(1, 1)))["blob"]).astype(int)
    beside = (cv2.dilate(BODY, np.ones((3, 3))) == 0) & (np.indices(BODY.shape)[0] > 306)
    assert made[beside].min() > 235, "wood is left outside of the outline"
    line = (cv2.dilate(BODY, np.ones((5, 5))) > 0) & (cv2.erode(BODY, np.ones((5, 5))) < 1) & (np.indices(BODY.shape)[0] > 306)
    brown = made[:, :, 2] - made[:, :, 0]          # the wood is far redder than it is blue, and neither the bag nor white is
    assert np.percentile(brown[line], 99) < 40 < np.percentile(photo[:, :, 2].astype(int)[line] - photo[:, :, 0][line], 60)


def furry() -> np.ndarray:
    def draw(mask):
        cv2.ellipse(mask, (330 * 4, 250 * 4), (85 * 4, 95 * 4), 0, 0, 360, 255, -1)
        turns = np.random.default_rng(5)
        for angle in np.arange(0, 2 * np.pi, 0.035):
            way, long = angle + turns.normal(0, 0.35), turns.uniform(8, 17)
            start = np.array([330 + 84 * np.cos(angle), 250 + 94 * np.sin(angle)])
            end = start + long * np.array([np.cos(way), np.sin(way)])
            cv2.line(mask, *(tuple(int(v * 4) for v in point) for point in (start, end)), 255, 7, cv2.LINE_AA)
    return shape_of(draw)


def test_fur_keeps_its_tufts_and_a_hard_edge_gets_none():
    fur = furry()
    photo, alpha, own = scene(fur, colour=(70, 160, 205), strength=16)
    made = read(joined(photo, np.maximum(alpha, fur), drawn(own, fur), ground="transparent")["blob"])[:, :, 3] / 255
    tufts = (fur > 0.6) & (shape_of(lambda mask: cv2.ellipse(mask, (330 * 4, 250 * 4), (87 * 4, 97 * 4), 0, 0, 360, 255, -1)) == 0)
    assert tufts.sum() > 400 and made[tufts].mean() > 0.6, "the tufts were trimmed away"
    edge, hard = cutout_mark._edge(photo, (fur > 0.5).astype(np.uint8), 3)
    straight = cutout_mark._edge(scene()[0], (BODY > 0.5).astype(np.uint8), 3)[1]
    assert hard[fur > 0].mean() < 0.3 and straight[BODY > 0].mean() > 0.8


def test_a_thing_with_no_grain_is_laid_down_by_its_outline():
    """A white pot on white has no points to find. Its outline still says where it lies."""
    pot = shape_of(lambda mask: (cv2.ellipse(mask, (330 * 4, 250 * 4), (90 * 4, 70 * 4), 0, 0, 360, 255, -1), cv2.rectangle(mask, (400 * 4, 215 * 4), (460 * 4, 235 * 4), 255, -1)))
    own = np.full((HIGH, WIDE, 3), (226, 228, 230), np.uint8)
    photo = laid_on(np.full((HIGH, WIDE, 3), (204, 206, 210), np.uint8), (own, pot))
    marked = drawn(own, pot, move=(5, 4))
    small = [cv2.cvtColor(one, cv2.COLOR_BGR2GRAY) for one in (photo, cv2.resize(marked, (WIDE, HIGH)))]
    assert cutout_mark._points(*small, pot) is None
    made = read(joined(photo, pot, marked, ground="transparent")["blob"])[:, :, 3] > 127
    assert (made != (pot > 0.5)).sum() < 0.01 * pot.sum()


@pytest.mark.parametrize("name", ["another thing", "another shape", "a glow over the room", "nothing marked", "a part of it"])
def test_a_marked_picture_that_does_not_fit_gives_no_file(name):
    photo, alpha, own = scene()
    marked = {"another thing": lambda: drawn(grain((90, 90, 200), 20, 9), shape_of(box(120, 60, 230, 400))),
              "another shape": lambda: drawn(grain((38, 34, 30), 14, 8), shape_of(lambda mask: cv2.ellipse(mask, (330 * 4, 250 * 4), (120 * 4, 70 * 4), 20, 0, 360, 255, -1))),
              "a glow over the room": lambda: cv2.resize(laid_on(photo, (np.full_like(photo, (20, 240, 30)), cv2.GaussianBlur(BODY, (0, 0), 60) * 0.8 * (1 - BODY))), (600, 448)),
              "nothing marked": lambda: cv2.resize(photo, (600, 448)),
              "a part of it": lambda: drawn(own, np.zeros_like(BODY))}[name]()
    with pytest.raises(cutout.Unusable, match="nobody can tell which part") as no:
        joined(photo, alpha, marked)
    assert BAG in no.value.rule and "new price" in no.value.fix


def test_a_thing_that_was_drawn_smaller_and_elsewhere_is_laid_back_where_it_is():
    photo, alpha, own = scene()
    made = read(joined(photo, alpha, drawn(own, BODY, move=(-150, 60), size=0.6), ground="transparent")["blob"])[:, :, 3] > 127
    assert (made != (BODY > 0.5)).sum() < 0.02 * BODY.sum()


def test_a_cut_out_that_lacks_the_thing_is_refused_and_a_missing_part_is_named():
    photo, _, own = scene()
    with pytest.raises(cutout.Unusable, match="holds only"):
        joined(photo, shape_of(box(240, 140, 420, 230)), drawn(own, BODY))
    out = joined(photo, BODY * (1 - shape_of(box(380, 300, 420, 360))), drawn(own, BODY))
    assert "may be missing, about 62% from the left and 68% from the top" in out["warnings"][0]


def test_a_room_that_still_shows_through_the_flat_colour_is_read_by_its_hue():
    photo, alpha, own = scene()
    light = cv2.cvtColor(photo, cv2.COLOR_BGR2GRAY).astype(np.float32)[:, :, None] / 255
    marked = cv2.resize(laid_on((np.array((4, 255, 6)) * (0.1 + 0.9 * light ** 1.5)).round().astype(np.uint8), (own, BODY)), (600, 448), interpolation=cv2.INTER_AREA)
    made = read(joined(photo, alpha, marked, ground="transparent")["blob"])[:, :, 3] > 127
    assert (made != (BODY > 0.5)).sum() < 0.02 * BODY.sum()


def test_glass_that_lets_the_flat_colour_through_stays_whole():
    photo, _, own = scene(colour=(150, 160, 150), strength=20)
    flat = np.full_like(photo, (4, 250, 8))
    marked = cv2.resize(laid_on(flat, ((own * 0.35 + flat * 0.65).astype(np.uint8), BODY)), (600, 448), interpolation=cv2.INTER_AREA)
    made = read(joined(photo, BODY, marked, ground="transparent")["blob"])[:, :, 3] > 127
    assert (made != (BODY > 0.5)).sum() < 0.02 * BODY.sum()


def test_a_slit_in_the_cut_out_is_closed_and_a_real_opening_is_opened():
    window, slit = shape_of(box(300, 200, 340, 240)), shape_of(box(270, 320, 390, 323))
    body = BODY * (1 - window)
    photo, _, own = scene(body)
    out = joined(photo, BODY * (1 - slit), drawn(own, body), ground="transparent")     # the cut-out missed the opening, and has a slit
    made = read(out["blob"])[:, :, 3]
    assert made[slit == 1].min() == 255 and "closed with the photo's own pixels" in " ".join(out["warnings"])
    assert made[cv2.erode(window, np.ones((7, 7))) == 1].max() == 0


def test_dark_places_that_the_model_took_for_openings_stay_closed(monkeypatch):
    """The weave of a basket: the model painted some of its shadows as openings."""
    photo, _, own = scene(colour=(60, 90, 130), strength=20)
    monkeypatch.setattr(cutout_mark, "_own_colour", lambda photo, cut, thing, spots: [-3.0] * len(spots))   # a dark doorway has the colour of these shadows too
    for x in range(260, 400, 24):
        for y in range(170, 340, 18):
            photo[y:y + 5, x:x + 12] = own[y:y + 5, x:x + 12] = (10, 14, 20)
    photo, own = (cv2.GaussianBlur(one, (0, 0), 1.5) for one in (photo, own))          # a shadow has no sharp edge
    guessed = shape_of(lambda mask: [cv2.rectangle(mask, (x * 4, 260 * 4), (x * 4 + 48, 260 * 4 + 20), 255, -1) for x in (284, 332)])
    made = read(joined(photo, BODY, drawn(own, BODY * (1 - guessed)), ground="transparent")["blob"])[:, :, 3]
    assert made[guessed > 0].min() == 255


def holes(seen: str, half=(6, 9), wall=None, kept=None):
    """A green box with twenty openings, in which its own lighter far side is seen, or the wall, or what stands behind it."""
    photo, _, own = scene(colour=(70, 110, 90), strength=8)
    if wall is not None:
        photo = laid_on(grain(wall, 3, 1), (own, BODY))
    photo[170:345, 250:270] = own[170:345, 250:270] = (170, 200, 180)                     # where the light falls on the thing
    spots = [(x, y) for x in range(290, 400, 26) for y in range(190, 330, 34)]
    through = {"far side": (170, 200, 180), "wall": tuple(int(v) for v in np.median(photo[:60, :60], axis=(0, 1))), "lemon": (40, 210, 235), "table": (75, 120, 170)}[seen]
    for x, y in spots:
        for one in (photo, own):
            cv2.rectangle(one, (x - half[0], y - half[1]), (x + half[0], y + half[1]), through, -1)
    alpha = BODY
    if kept:   # a table beside the thing that the cut-out has kept
        photo[360:, :], alpha = np.where(BODY[360:, :, None] > 0.5, photo[360:, :], through), np.maximum(BODY, (np.arange(HIGH)[:, None] >= 360).astype(np.float32) * np.ones(WIDE, np.float32))
    guessed = shape_of(lambda mask: [cv2.rectangle(mask, ((x - half[0]) * 4, (y - half[1]) * 4), ((x + half[0]) * 4, (y + half[1]) * 4), 255, -1) for x, y in spots])
    out = joined(photo, alpha, drawn(own, BODY * (1 - guessed)), ground="transparent")
    made = read(out["blob"])[:, :, 3]
    return np.array([made[y, x] for x, y in spots]), out


@pytest.mark.parametrize("case, stays", [
    ({"seen": "far side"}, True), ({"seen": "far side", "half": (9, 14)}, True), ({"seen": "wall"}, False), ({"seen": "lemon"}, False),
    ({"seen": "wall", "wall": (0, 200, 255)}, False), ({"seen": "table", "kept": True}, False)])
def test_an_opening_stays_closed_only_when_the_thing_itself_is_seen_in_it(case, stays):
    """In a live test the holes in the middle of a green colander were cut open, and its lighter far side was gone. A colour that
    stands nowhere else, a vivid wall and a table that the cut-out kept are not the thing."""
    middle, out = holes(**case)
    assert (middle.min() == 255) if stays else (middle.max() == 0), middle
    (told,) = [one for one in out["warnings"] if "did not agree" in one]
    assert f"on {len(middle)} openings" in told and f"{len(middle) * stays} stayed closed" in told


@pytest.mark.parametrize("most, doubtful, closed", [(1.0, -0.72, False), (1.0, -0.93, False), (2.5, -0.87, True), (1.0, 0.6, True)])
def test_the_other_holes_help_only_as_much_as_they_are_sure(monkeypatch, most, doubtful, closed):
    """In the last live test two slots of a basket kept strips of the floor, because its other slots showed the basket itself."""
    monkeypatch.setattr(cutout_mark, "_own_colour", lambda photo, cut, thing, spots: [most] * (len(spots) - 1) + [doubtful])
    middle, _ = holes("wall")
    assert sorted(set(middle.tolist())) == ([255] if closed else [0, 255]) and (middle == 0).sum() == (0 if closed else 1)


def test_the_colour_of_an_opening_speaks_for_the_thing_or_against_it():
    photo, _, own = scene(colour=(70, 110, 90), strength=8)
    fits = cutout_mark._own_colour(photo, BODY, BODY, [np.full((20, 3), c, np.uint8) for c in ((70, 110, 90), tuple(ROOM), (0, 255, 255))])
    assert fits[0] > 1 and fits[1] < -1 and fits[2] < -1        # the last one stands nowhere in the photo


@pytest.mark.parametrize("colour", [(50, 205, 50), (160, 0, 255), (220, 50, 0)])
def test_a_vivid_sign_on_the_thing_and_a_vivid_thing_stay(colour):
    photo, _, own = scene()
    cv2.circle(photo, (330, 260), 14, colour, -1), cv2.circle(own, (330, 260), 14, colour, -1)
    flat = cutout_mark._colour_for(photo)
    assert read(joined(photo, BODY, drawn(own, BODY, colour=flat), ground="transparent")["blob"])[260, 330, 3] == 255
    big = shape_of(lambda mask: cv2.rectangle(mask, (60 * 4, 40 * 4), ((WIDE - 60) * 4, (HIGH - 40) * 4), 255, -1))
    photo, own = laid_on(grain(ROOM, 3, 1), (grain(colour, 8, 2), big)), grain(colour, 8, 2)
    made = read(joined(photo, big, drawn(own, big, colour=cutout_mark._colour_for(photo)), ground="transparent")["blob"])[:, :, 3]
    assert made[HIGH // 2, WIDE // 2] == 255 and made[5, 5] == 0


def test_what_the_marked_picture_drops_is_named_with_its_place():
    photo, alpha, own = scene()
    said = joined(photo, alpha, drawn(own, BODY), ground="transparent")["said"]
    assert any("more than the marked picture shows" in one and "% from the left" in one and "new price" in one for one in said)


def test_a_shadow_that_nobody_would_see_is_named():
    photo, alpha, own = scene()
    out = joined(photo, BODY, drawn(own, BODY), ground="141414", shadow="soft")
    assert out["measured"]["shadow"] is False and any("on a ground this dark" in one for one in out["said"])


def test_a_wire_that_the_marked_picture_hardly_shows_stays_and_one_beside_it_goes():
    wire, other = shape_of(lambda mask: cv2.line(mask, (420 * 4, 180 * 4), (560 * 4, 120 * 4), 255, 8)), shape_of(lambda mask: cv2.line(mask, (420 * 4, 260 * 4), (600 * 4, 230 * 4), 255, 8))
    photo, alpha, own = scene(np.maximum(BODY, wire))
    photo = laid_on(photo, (np.full_like(photo, (40, 40, 200)), other))
    made = read(joined(photo, np.maximum.reduce([alpha, wire, other]), drawn(own, np.maximum(BODY, wire * 0.35)), ground="transparent")["blob"])[:, :, 3]
    away = np.indices(wire.shape)[1] > 430
    assert made[(wire > 0.95) & away].mean() > 200 and made[(other > 0) & away].max() < 60


# --- what leaves ---------------------------------------------------------------------------------------------------

def test_the_flat_colour_is_chosen_away_from_the_photo_and_named_in_the_request():
    plain = grain(ROOM, 3, 1)
    def with_(*colours):
        picture = plain.copy()
        for n, colour in enumerate(colours):
            picture[100:220, 60 + 180 * n:200 + 180 * n] = colour
        return cutout_mark.sent(picture)["colour"]
    assert with_((60, 60, 60)).startswith("green") and with_((40, 150, 50)).startswith("magenta")
    assert with_((40, 150, 50), (190, 40, 200)).startswith("blue")
    taken = cutout.take(png(laid_on(plain, (np.full_like(plain, (40, 150, 50)), BODY))), {"subject": "the fern"}, {})
    assert "magenta, #FF00FF" in cutout.request("mark", taken, {"subject": "the fern"})["prompt"]


def test_a_green_plant_is_cut_out():
    photo, alpha, own = scene(colour=(45, 150, 50), strength=22)
    taken = cutout.take(png(photo), {"subject": "the plant"}, {})
    assert taken["facts"]["colour"].startswith("magenta")
    made = read(joined(photo, alpha, drawn(own, BODY, (255, 0, 255)), ground="transparent")["blob"])[:, :, 3] > 127
    assert (made != (BODY > 0.5)).sum() < 0.02 * BODY.sum()


@pytest.mark.parametrize("width, height, shape", [(640, 480, "4:3"), (480, 640, "3:4"), (700, 480, "3:2"), (500, 480, "1:1"), (400, 900, "9:16"), (1600, 400, "21:9")])
def test_the_photo_leaves_in_a_shape_that_the_model_can_draw_and_the_answer_lies_right_again(width, height, shape):
    photo = grain(ROOM, 3, 1, (height, width))
    body = np.zeros((height, width), np.float32)
    body[height // 4:height * 3 // 4, width // 3:width * 2 // 3] = 1
    photo = laid_on(photo, (own := grain((38, 34, 30), 14, 3, (height, width)), body))
    left = cutout_mark.sent(photo)
    room, (wide, high) = read(left["blob"]), cutout_mark.SHAPES[shape]
    assert left["shape"] == shape and abs(room.shape[1] / room.shape[0] / (wide / high) - 1) < 0.004
    y, x = (room.shape[0] - height) // 2, (room.shape[1] - width) // 2
    marked = np.full((*room.shape[:2], 3), (0, 255, 0), np.uint8)
    marked[y:y + height, x:x + width] = laid_on(np.full_like(photo, (0, 255, 0)), (own, body))
    made = read(cutout.finish(png(photo), {"mark": png(cv2.resize(marked, (wide // 4, high // 4), interpolation=cv2.INTER_AREA)), "cut": cut_of(photo, body)},
                              {**WHITE, "ground": "transparent"})["blob"])[:, :, 3] > 127
    assert made.shape == (height, width) and (made != (body > 0.5)).sum() < 0.02 * body.sum()


# --- the command ---------------------------------------------------------------------------------------------------

class Service:
    """The hosted service for both models. It keeps every paid body, and either model can fail."""

    def __init__(self, photo, alpha, marked):
        self.answers = {"mark": png(marked), "cut": cut_of(photo, alpha)}
        self.quotes, self.paid, self.uploads, self.fails = [], [], [], set()

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        step = "cut" if "/enhance_proxy/" in url else "mark"
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/preview_cost/"):
            self.quotes.append(step)
            return self._say({"tokenCost": {"mark": 11, "cut": 3}[step], "currentBalance": 900, "sufficient": True, "upTo": False})
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/in", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if "/generate/" in url:
            self.paid.append((step, body))
            return self._say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if "/generated_creatives/" in url:
            step = self.paid[int(url.rstrip("/").rsplit("/", 1)[1]) - 101][0]
            if step in self.fails:
                return self._say({"actionStatus": "failed", "error": "it could not be made", "aiGenerationTokenCost": 0})
            return self._say({"actionStatus": "success", "imageUrl": f"https://cdn.example.com/{step}", "aiGenerationTokenCost": {"mark": 11, "cut": 3}[step]})
        if url.startswith("https://cdn.example.com/"):
            return 200, {}, self.answers[url.rsplit("/", 1)[1]]
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    photo, alpha, own = scene()
    service, ws, home = Service(photo, alpha, drawn(own, BODY, move=(2, 1))), corekit.stage(tmp_path / "ws"), tmp_path / "home"
    monkeypatch.setattr(network, "request", service)
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home.mkdir()
    (home / "bag.png").write_bytes(png(photo))

    def call(**args):
        return agent_tools.call(ws, SLUG, {"input": str(home / "bag.png"), "subject": BAG, "where": "service", **args}, wait_s=20.0)   # the free way is in test_agent_tools_here.py

    def buy(**args):
        return call(approve=call(**args)["estimate"]["digest"], said=YES, **args)
    yield type("Desk", (), {"service": service, "home": home, "own": own, "call": staticmethod(call), "buy": staticmethod(buy)})
    openclips_api.clear_cache()


def test_one_yes_pays_both_requests_and_the_limits_are_said_before_it(desk):
    asked = desk.call()
    assert asked["state"] == "estimate" and [row["credits"] for row in asked["estimate"]["rows"]] == [11, 3] and desk.service.paid == [] == desk.service.uploads
    ask = asked["next"]["ask"]
    assert f"keeps “{BAG}”" in ask     # a slip in the name is seen before it is paid
    assert "hosted server" not in ask and "top-up credits only" in ask     # this tool has no hosted way
    assert "at most ⚡14" in ask and "Clear glass" in ask and "same kind" in ask and "hidden behind" in ask and "the work is paid for all the same" in ask
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "done" and agent_tools.code(out) == 0 and out["files"] == [str(desk.home / "bag-no-background.png")]
    (first, mark), (second, cut) = desk.service.paid
    assert (first, second) == ("mark", "cut") and mark["model"] == "gemini-3-pro-image" and cut["model"] == "recraft-remove-background"
    assert mark["params"] == {"imageSize": "1K", "aspectRatio": "4:3"} and BAG in mark["prompt"] and "green, #00FF00" in mark["prompt"]
    assert read(Path(out["files"][0]).read_bytes())[240, 90, 3] == 0      # where the lamp stands


def test_the_same_thing_again_costs_nothing_and_another_thing_does(desk):
    first = desk.buy()
    outs = [desk.call(), desk.call(ground="white"), desk.call(subject="  the   black bag. ", ground="C8102E", shadow="none")]
    assert first["state"] == "done" and [agent_tools.code(out) for out in outs] == [0, 0, 0] and len(desk.service.paid) == 2
    assert all("nothing was charged now" in out["did"] for out in outs)
    other = desk.call(subject="the lamp")
    assert other["state"] == "estimate" and len(desk.service.paid) == 2


def test_a_picture_that_does_not_fit_says_what_was_paid_and_hands_over_no_finished_file(desk):
    desk.service.answers["mark"] = png(drawn(grain((90, 90, 200), 20, 9), shape_of(box(120, 60, 230, 400))))
    out = desk.buy()
    assert agent_tools.code(out) == 1 and out["state"] == "stopped" and "cut-out was made but cannot be used" in out["did"] and "was charged for 2 steps" in out["did"]
    assert Path(out["files"][0]).read_bytes() == desk.service.answers["cut"] and "plain cut-out" in out["errors"][0]["fix"]
    assert [path.name for path in desk.home.iterdir()] == ["bag.png"]
    again = desk.call()
    assert agent_tools.code(again) == 1 and len(desk.service.paid) == 2, "the same call pays nothing more"


def test_when_the_second_request_fails_only_that_one_is_asked_again(desk):
    desk.service.fails = {"cut"}
    out = desk.buy()
    assert agent_tools.code(out) == 1 and "⚡11, $0.14 was charged" in out["did"]
    desk.service.fails = set()
    again = desk.call()
    assert [row["credits"] for row in again["estimate"]["rows"]] == [3]
    assert desk.call(approve=again["estimate"]["digest"], said=YES)["state"] == "done" and [step for step, _ in desk.service.paid] == ["mark", "cut", "cut"]


@pytest.mark.parametrize("subject", ["", " . ", "x", "123", "a" * 201])
def test_a_subject_that_names_nothing_is_refused_before_a_price(desk, subject):
    out = desk.call(subject=subject)
    assert agent_tools.code(out) == 1 and "subject" in out["errors"][0]["field"] and out["errors"][0]["fix"] and desk.service.quotes == []
    without = agent_tools.call(corekit.stage(desk.home / "ws"), SLUG, {"input": str(desk.home / "bag.png"), "where": "service"})
    assert agent_tools.code(without) == 1 and "subject" in json.dumps(without["errors"])


def test_a_photo_that_is_transparent_already_is_refused_before_a_price(desk):
    (desk.home / "bag.png").write_bytes(desk.service.answers["cut"])
    out = desk.call()
    assert "transparent background already" in out["errors"][0]["rule"] and desk.service.quotes == []
    assert given.is_picture(desk.service.answers["cut"])
