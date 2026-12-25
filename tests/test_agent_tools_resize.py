"""`resize-video-for-every-format` (ADR-0017): one film, several shapes, no price. What a viewer has to see is drawn here as plain
boxes, and the three finders are told where they are, so that the tests look at the window and not at the finders. One test
asks the real finders."""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from adapters import given, network, paths, reshape_clip
from core import agent_tools, data, local_work
from tests import corekit
from tests.corekit import ROOT

SLUG = "resize-video-for-every-format"
FILE = next((path for folder in ("packs", "drafts") if (path := ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file()), None)
pytestmark = pytest.mark.skipif(FILE is None, reason=f"{SLUG} is not in this repository")
WIDE, HIGH = 480, 270
RED, BLUE = (40, 40, 220), (220, 60, 40)   # the thing in front, and the words


def film(path: Path, frames: list[np.ndarray], sound: bool = True, rate: str = "24") -> Path:
    high, wide = frames[0].shape[:2]
    tone = ["-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000"] if sound else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{wide}x{high}", "-r", rate, "-i", "-", *tone, *(["-shortest", "-c:a", "aac"] if sound else []),
                    "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(path)], input=b"".join(f.tobytes() for f in frames), check=True)
    return path


def ground(seed: int | None = 1, size=(WIDE, HIGH)) -> np.ndarray:
    if seed is None:
        return np.full((size[1], size[0], 3), (150, 180, 170), np.uint8)
    return cv2.cvtColor(cv2.resize(np.random.default_rng(seed).integers(60, 190, (12, 20), np.uint8), size, interpolation=cv2.INTER_CUBIC), cv2.COLOR_GRAY2BGR)


def scene(x: float | None = None, words: tuple[float, float] | None = None, seed: int | None = 1, size=(WIDE, HIGH), y: float = 0.5) -> np.ndarray:
    """A frame with a red thing whose middle stands at `x`, and blue words from one share of the width to another."""
    out, (w, h) = ground(seed, size).copy(), size
    if x is not None:
        cv2.rectangle(out, (round(x * w - 20), round(y * h - 40)), (round(x * w + 20), round(y * h + 40)), RED, -1)
    if words:
        cv2.rectangle(out, (round(words[0] * w), round(0.8 * h)), (round(words[1] * w), round(0.87 * h)), BLUE, -1)
    return out


def _box(frame: np.ndarray, colour: tuple) -> tuple[int, int, int, int] | None:
    there = (np.abs(frame.astype(int) - colour).max(axis=2) < 60).astype(np.uint8)
    there = cv2.morphologyEx(there, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    rows, columns = np.flatnonzero(there.any(axis=1)), np.flatnonzero(there.any(axis=0))
    return (columns[0], rows[0], columns[-1] + 1, rows[-1] + 1) if len(rows) and len(columns) else None


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    only_keys({})
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    monkeypatch.setattr(network, "request", lambda *a, **k: pytest.fail("this tool opened the network"))
    monkeypatch.setattr(reshape_clip, "SHAPES", {"9:16": (144, 256), "4:5": (160, 200), "1:1": (160, 160), "16:9": (256, 144)})
    monkeypatch.setattr(local_work, "done", lambda ws, scope, work, module, what, args, until: getattr(module, what)(*args))

    def things(frame):
        if (box := _box(frame, RED)) is None:
            return []
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = box[0] / w, box[1] / h, box[2] / w, box[3] / h
        return [{"size": (x1 - x0) * (y1 - y0), "box": (x0, y0, x1, y1), "x": (x0, (x0 + x1) / 2, x1), "y": (y0, (y0 + y1) / 2, y1)}]
    monkeypatch.setattr(reshape_clip, "_things", things)
    monkeypatch.setattr(reshape_clip, "_words", lambda frame: [(*box, 0.95)] if (box := _box(frame, BLUE)) else [])
    monkeypatch.setattr(reshape_clip.face, "detect_face_boxes", lambda frame, **_: [])
    home = tmp_path / "home"
    home.mkdir()
    ws = corekit.stage(tmp_path / "ws")

    def call(frames, formats="9:16", sound=True, rate="24", **args):
        path = film(home / "clip.mp4", frames, sound, rate)
        return agent_tools.call(ws, SLUG, {"input": str(path), "formats": formats, **args})
    call.home, call.ws = home, ws
    call.on = lambda path, formats="9:16", **args: agent_tools.call(ws, SLUG, {"input": str(path), "formats": formats, **args}, wait_s=60.0)
    return call


def shown(path: str) -> list[np.ndarray]:
    reader, out = cv2.VideoCapture(path), []
    while (got := reader.read())[0]:
        out.append(got[1])
    return out


def test_one_call_gives_every_shape_with_its_frames_and_sound_for_nothing(desk):
    out = desk([scene(0.5)] * 30, "9:16, 1:1 and 4:5")
    assert out["state"] == "done" and agent_tools.code(out) == 0, out
    assert [Path(one).name for one in out["files"]] == ["clip-9x16.mp4", "clip-1x1.mp4", "clip-4x5.mp4"]
    for one, size in zip(out["files"], ((144, 256), (160, 160), (160, 200))):
        facts = given.measured(Path(one))
        assert (facts["width"], facts["height"]) == size and facts["frames"] == 30 and facts["sound"]
    assert out["measured"]["9:16"]["shots"][0]["does"] == "stands" and "cost nothing" in out["did"]


def test_the_frame_follows_a_thing_that_crosses_the_picture_softly(desk):
    walk = [scene(0.1 + 0.8 * n / 71) for n in range(72)]
    out = desk(walk)
    boxes = [_box(frame, RED) for frame in shown(out["files"][0])]
    assert all(box and box[2] - box[0] > 30 for box in boxes), "the whole thing is there in every frame"
    shot = out["measured"]["9:16"]["shots"][0]
    assert shot["does"] == "follows" and shot["start"][1] - shot["start"][0] > 0.4 and "follows the subject" in out["did"]
    looks = [{"n": n, "words": [], "faces": [], "things": [{"size": 0.1, "box": (0, 0, 0, 0), "x": (x - 0.04, x, x + 0.04), "y": (0.2, 0.5, 0.8)}]} for n, x in ((n, 0.1 + 0.8 * n / 71) for n in range(0, 72, 6))]
    path = reshape_clip._shot_plan(looks, 0, 72, "x", 0.316, 24, "auto", None)["starts"]
    assert np.abs(np.diff(path, 2)).max() < 0.003, "it does not go in jerks"


def test_a_small_step_aside_moves_nothing(desk):
    out = desk([scene(0.5 + 0.03 * np.sin(n / 5)) for n in range(48)])
    assert out["measured"]["9:16"]["shots"][0]["does"] == "stands"


def test_words_near_the_edges_are_never_cut(desk):
    out = desk([scene(0.5, (0.06, 0.94))] * 30, "9:16, 1:1")
    for one in out["files"]:
        frame = shown(one)[10]
        box = _box(frame, BLUE)
        assert box and box[0] > 2 and box[2] < frame.shape[1] - 2, one
    shot = out["measured"]["9:16"]["shots"][0]
    assert shot["does"] == "wider" and shot["because"] == "words" and "words on the picture" in out["did"]
    assert out["also"][0]["command"].endswith("--fit crop"), "the other way is one call away"
    full = desk([scene(0.5, (0.06, 0.94))] * 30, fit="crop")
    assert full["measured"]["9:16"]["shots"][0]["does"] == "stands"


def test_each_shot_is_decided_by_itself_and_a_cut_is_met_to_the_frame(desk):
    out = desk([scene(0.2, seed=1)] * 31 + [scene(0.8, (0.05, 0.95), seed=2)] * 30 + [scene(0.8, seed=3)] * 30)
    shots = out["measured"]["9:16"]["shots"]
    assert [shot["does"] for shot in shots] == ["stands", "wider", "stands"] and shots[0]["to"] == round(31 / 24, 2)
    frames = shown(out["files"][0])
    assert _box(frames[30], RED) and _box(frames[31], RED) and _box(frames[61], RED)
    assert np.abs(frames[30].astype(int) - frames[29]).mean() < 3 and np.abs(frames[31].astype(int) - frames[32]).mean() < 3, "no frame of the wrong shot"


def test_a_plain_ground_goes_on_and_a_busy_one_gets_a_blurred_copy(desk):
    plain = desk([scene(0.5, (0.06, 0.94), seed=None)] * 30)
    assert plain["measured"]["9:16"]["shots"][0]["ground"] == "plain"
    frame = shown(plain["files"][0])[10]
    assert np.abs(frame[:40].astype(int) - (150, 180, 170)).max() < 8 and np.abs(frame[-40:].astype(int) - (150, 180, 170)).max() < 8
    busy = desk([scene(0.5, (0.06, 0.94))] * 30)
    assert busy["measured"]["9:16"]["shots"][0]["ground"] == "blurred"


def test_a_strip_of_ground_is_never_thin(desk):
    looks = [{"n": n, "words": [(0.32, 0.8, 0.66, 0.9)], "faces": [], "things": []} for n in range(0, 24, 6)]
    plan = reshape_clip._shot_plan(looks, 0, 24, "x", 0.316, 24, "auto", None)
    assert plan["wide"] >= 1.2 * 0.316 and plan["why"] == "words"


def test_two_people_stay_together_and_a_small_face_behind_counts_for_nothing():
    def person(x, h):
        return {"x": x, "y": 0.2, "w": h * 0.45, "h": h, "sure": 0.95}
    two = [{"n": n, "words": [], "things": [], "faces": [person(0.2, 0.2), person(0.65, 0.19)]} for n in range(0, 24, 6)]
    plan = reshape_clip._shot_plan(two, 0, 24, "x", 0.316, 24, "auto", None)
    assert plan["wide"] > 0.5 and plan["why"] == "faces"
    behind = [{**look, "faces": [person(0.2, 0.3), person(0.8, 0.1)]} for look in two]
    plan = reshape_clip._shot_plan(behind, 0, 24, "x", 0.316, 24, "auto", None)
    assert plan["wide"] == 0.316 and plan["starts"][0] < 0.25


def test_a_place_that_the_person_names_wins_in_its_shot(desk):
    out = desk([scene(0.2, seed=1)] * 30 + [scene(0.2, seed=2)] * 30, focus="1.5=right")
    shots = out["measured"]["9:16"]["shots"]
    assert shots[0]["start"][0] < 0.2 and shots[1]["start"][0] == round(1 - shots[1]["shows"], 3)
    for wrong in ("up", "1.5=140%", "x=left"):
        assert desk([scene(0.2)] * 24, focus=wrong)["errors"][0]["field"] == "focus"


def test_formats_are_read_as_people_write_them():
    square = {"width": 1000, "height": 1000}
    assert reshape_clip._formats("9:16, 1:1 and 4x5") == ["9:16", "1:1", "4:5"]
    assert reshape_clip._formats("square; Reel") == ["1:1", "9:16"] and reshape_clip._formats("all", square) == ["9:16", "4:5", "16:9"]
    with pytest.raises(given.Unusable):
        reshape_clip._formats("3:7")


def test_an_upright_film_without_sound_and_with_an_odd_rate(desk):
    out = desk([scene(0.5, size=(180, 320), y=0.3)] * 40, "16:9", sound=False, rate="30000/1001")
    facts = given.measured(Path(out["files"][0]))
    assert out["state"] == "done" and (facts["width"], facts["height"], facts["frames"]) == (256, 144, 40) and not facts["sound"] and abs(facts["fps"] - 29.97) < 0.01


def test_what_cannot_be_taken_is_refused(desk, tmp_path, monkeypatch):
    assert "formats" == desk([scene(0.5)] * 24, "2:3")["errors"][0]["field"]
    monkeypatch.setattr(reshape_clip, "LONGEST", 0.5)
    assert "at most" in desk([scene(0.5)] * 24)["errors"][0]["rule"]
    with pytest.raises(given.Unusable, match="picture"):
        reshape_clip.take(cv2.imencode(".png", scene(0.5))[1].tobytes(), {"formats": "all", "fit": "auto", "focus": "auto"}, {})


def test_letters_that_lie_on_the_picture_are_told_from_a_sign_that_moves_with_it():
    big = cv2.resize(np.random.default_rng(3).integers(0, 255, (40, 60), np.uint8), (600, 400), interpolation=cv2.INTER_CUBIC)
    first, second = big[50:250, 50:350].copy(), big[50:250, 58:358].copy()   # the camera moves by eight pixels
    for frame in (first, second):
        cv2.putText(frame, "SALE", (30, 180), 0, 1.5, 255, 4)
    title, sign = (28, 145, 150, 185), (180, 40, 280, 90)
    assert reshape_clip._stands_still(title, first, [(second, 0.8)]) and not reshape_clip._stands_still(sign, first, [(second, 0.8)])


def test_a_note_that_points_at_the_thing_counts_also_when_it_moves_and_a_far_sign_does_not():
    cup = [{"box": (0.2, 0.2, 0.6, 0.9)}]
    assert reshape_clip._belongs((610, 300, 850, 340), cup, (1000, 600)) and not reshape_clip._belongs((700, 300, 850, 340), cup, (1000, 600))
    assert not reshape_clip._belongs((610, 300, 650, 310), cup, (1000, 600)), "too small to be read"


def test_the_window_is_there_before_the_words_and_does_not_wander():
    """Words appear at the right in the middle of a shot. No frame in which they may stand cuts them, and the window goes there once."""
    looks = [{"n": n, "words": [(0.6, 0.8, 0.95, 0.9)] if n >= 48 else [], "faces": [], "things": [{"size": 0.1, "box": (0.3, 0.2, 0.5, 0.8), "x": (0.35, 0.4, 0.45), "y": (0.2, 0.5, 0.8)}]} for n in range(0, 97, 6)]
    plan = reshape_clip._shot_plan(looks, 0, 97, "x", 0.5, 24, "auto", None)
    starts, wide = plan["starts"], plan["wide"]
    assert all(start + wide >= 0.955 and start <= 0.57 for start in starts[43:]), "every letter, from the look before they are seen"
    moved = np.diff(starts)
    assert (moved > -1e-3).all() and moved.max() < 0.03, "one soft move, and none back"
    calm = [{**look, "words": [], "things": [{**look["things"][0], "x": (0.35 + d, 0.4 + d, 0.45 + d)}]} for look, d in zip(looks, 0.05 * np.sin(np.arange(len(looks))))]
    assert np.ptp(reshape_clip._way(np.arange(0, 97, 6), np.array([look["things"][0]["x"][1] - 0.25 for look in calm]), np.zeros(17), np.full(17, 0.5), np.zeros(17, bool), 97, 0.5, 24)) < 0.03


def test_the_window_never_jumps_whatever_the_finders_say():
    """Forty shots in which words, things and faces come, go and leap at random. The window may lose something then, and never leaps itself."""
    rng = np.random.default_rng(4)
    for _ in range(40):
        looks = []
        for n in [*range(0, 120, 6), 119]:
            x, w = rng.uniform(0.1, 0.9), rng.uniform(0.03, 0.12)
            thing = [{"size": 0.1, "box": (x - w, 0.2, x + w, 0.8), "x": (max(0, x - w), x, min(1, x + w)), "y": (0.2, 0.5, 0.8)}] if rng.random() < 0.7 else []
            a = rng.uniform(0, 0.7)
            looks.append({"n": n, "words": [(a, 0.8, a + 0.25, 0.9)] if rng.random() < 0.3 else [], "faces": [], "things": thing})
        plan = reshape_clip._shot_plan(looks, 0, 120, "x", 0.316, 24, "auto", None)
        if len(plan["starts"]) > 3:
            assert np.abs(np.diff(plan["starts"], 2)).max() < 0.012, "in one frame it changes its pace by less than a hundredth of the picture"


def test_a_hand_with_a_jewel_beside_the_face_stays_when_there_is_room():
    def look(n, hand):
        head = {"size": 0.2, "box": (0.1, 0, 0.55, 0.9), "x": (0.1, 0.35, 0.55), "y": (0, 0.4, 0.9)}
        return {"n": n, "words": [], "faces": [{"x": 0.25, "y": 0.2, "w": 0.25, "h": 0.6, "sure": 0.95}], "things": [head, *([{"size": 0.02, "box": (0.45, 0.6, 0.67, 0.9), "x": (0.45, 0.55, 0.67), "y": (0.6, 0.7, 0.9)}] if hand else [])]}
    plan = reshape_clip._shot_plan([look(n, n < 72) for n in range(0, 120, 6)], 0, 120, "x", 0.5625, 24, "auto", None)
    assert plan["starts"].max() <= 0.24 and (plan["starts"] + plan["wide"]).min() >= 0.67


def test_a_thing_that_just_fits_and_loses_a_part_for_a_moment_still_fills_the_frame():
    looks = []
    for k, n in enumerate(range(0, 96, 6)):
        x = 0.2 + 0.6 * n / 96
        a, b = x - (0.15 if k % 4 else 0.06), x + 0.15
        looks.append({"n": n, "words": [], "faces": [], "things": [{"size": 0.1, "box": (a, 0.2, b, 0.8), "x": (a, x, b), "y": (0.2, 0.5, 0.8)}]})
    plan = reshape_clip._shot_plan(looks, 0, 96, "x", 0.316, 24, "auto", None)
    assert plan["wide"] == 0.316 and plan["moves"]
    left = np.interp(np.arange(96), range(0, 96, 6), [0.05 + 0.6 * n / 96 for n in range(0, 96, 6)])
    assert (plan["starts"][6:84] - left[6:84]).max() < 0.02, "also where the finder lost its left part"


def test_a_bottle_and_its_cap_are_one_thing():
    bottle = {"size": 0.09, "box": (0.35, 0.52, 0.65, 0.78), "x": (0.35, 0.5, 0.65), "y": (0.52, 0.65, 0.78)}
    cap, far = ({**bottle, "size": 0.008, "box": (0.45, a, 0.55, a + 0.09), "x": (0.45, 0.5, 0.55), "y": (a, a + 0.04, a + 0.09)} for a in (0.38, 0.1))
    need = reshape_clip._need({"n": 0, "words": [], "faces": [], "things": [bottle, cap, far]}, "y")
    assert need["core"] == pytest.approx((0.368, 0.792)) and need["small"][0] == pytest.approx(0.05)


def test_black_lines_and_bars_are_no_part_of_the_picture(desk):
    framed = scene(0.5, (0.06, 0.94))
    framed[:, -4:] = 0
    framed[:30], framed[-30:] = 0, 0
    path = film(desk.home / "bars.mp4", [framed] * 24)
    width, height, left, top = (int(v) for v in reshape_clip._border(path, given.measured(path))[5:-1].split(":"))
    assert left == 0 and WIDE - 8 <= width <= WIDE - 4 and 30 <= top <= 32 and height <= HIGH - 60
    told = framed.copy()   # words stand in the lower bar for a third of a second, and in none of the frames that are looked at first
    cv2.putText(told, "Thank you.", (180, 262), 0, 0.6, (255, 255, 255), 1)
    path = film(desk.home / "told.mp4", [framed] * 50 + [told] * 8 + [framed] * 62)
    assert int(reshape_clip._border(path, given.measured(path))[5:-1].split(":")[1]) >= HIGH - 34, "that bar stays"
    dark = [np.full((HIGH, WIDE, 3), 12, np.uint8)] * 24
    path = film(desk.home / "dark.mp4", dark)
    assert reshape_clip._border(path, given.measured(path)) == ""


def test_letters_that_are_seen_once_are_a_wheel_and_a_quick_caption_is_not():
    shot = np.zeros(20, int)
    once, clear, label, tall = (100, 100, 200, 150, 0.8), (100, 300, 300, 330, 0.95), (400, 100, 480, 120, 0.8), (500, 100, 560, 200, 0.9)
    looks = [{"n": 0, "words": [label, tall], "still": [tall]}, {"n": 6, "words": [once, clear, (408, 101, 488, 121, 0.75), tall], "still": [once, clear, tall]}, {"n": 12, "words": [tall], "still": []}]
    assert reshape_clip._lasting(looks, 1, shot, 400) == [clear, (408, 101, 488, 121, 0.75), tall], "a label that stays counts"
    assert reshape_clip._lasting(looks, 0, shot, 400) == [label, tall] and reshape_clip._lasting(looks, 2, shot, 400) == [], "a wheel that passes does not"


def test_a_face_does_not_give_way_to_the_captions_under_it():
    close = {"x": 0.2, "y": 0.06, "w": 0.6, "h": 0.52, "sure": 0.95}
    looks = [{"n": n, "words": [(0.2, 0.62, 0.8, 0.76)], "things": [], "faces": [close]} for n in range(0, 24, 6)]
    plan = reshape_clip._shot_plan(looks, 0, 24, "y", 0.703, 24, "auto", None)
    assert plan["starts"][0] <= 0.06 and plan["starts"][0] + plan["wide"] >= 0.76
    plan = reshape_clip._shot_plan(looks, 0, 24, "y", 0.5625, 24, "auto", None)
    assert plan["why"] == "words" and plan["starts"][0] <= 0.06 and plan["starts"][0] + plan["wide"] >= 0.76


def test_the_ground_beside_a_busy_picture_has_the_colour_of_its_edge(desk):
    frame = scene(0.5, (0.06, 0.94))
    frame[:60] = np.clip(frame[:60].astype(int) + 60, 0, 255).astype(np.uint8)
    out = desk([frame] * 30)
    made = shown(out["files"][0])[10].astype(float)
    top = round((256 - 144 * HIGH / WIDE / out["measured"]["9:16"]["shots"][0]["shows"]) / 2)
    assert made[top - 14:top - 4].mean() > 1.15 * made[256 - top + 4:256 - top + 14].mean(), "light above, where the picture is light"


def test_the_real_finders_see_words_and_a_thing():
    frame = np.full((720, 1280, 3), (190, 200, 205), np.uint8)
    cv2.putText(frame, "SUMMER SALE", (80, 640), cv2.FONT_HERSHEY_DUPLEX, 2, (20, 20, 20), 5)
    cv2.ellipse(frame, (900, 330), (120, 210), 0, 0, 360, (40, 50, 190), -1)
    (x0, y0, x1, y1, _), *_ = reshape_clip._words(frame)
    assert x0 < 110 and x1 > 480 and 560 < y0 < y1 < 690
    thing = reshape_clip._things(frame)[0]
    assert 0.55 < thing["x"][0] < 0.65 and 0.75 < thing["x"][2] < 0.85


def test_the_package_holds_the_models_with_their_licenses_and_the_file_says_the_limits():
    for name in ("SHAPES.md", "text_detection_en_ppocrv3_2023may.onnx", "u2netp.onnx", "LICENSE-ppocr.txt", "LICENSE-u2net.txt"):
        assert (paths.models_dir() / name).is_file()
    tool = yaml.safe_load(FILE.read_text(encoding="utf-8"))
    if tool["status"] == "tested":   # with the tool, both models go out, and their notices have to go with them
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        assert "LICENSE-ppocr.txt" in notices and "LICENSE-u2net.txt" in notices
    assert tool["limits"]["longest"]["seconds"] == reshape_clip.LONGEST and tool["price"]["free"] and tool["models"]["first"] is None


def test_a_ground_that_turns_busy_in_a_later_shot_takes_nothing_from_the_one_before(desk):
    """A shot with a wide title on a busy ground, then one that begins on plain grey and turns busy."""
    busy, plain = scene(None, (0.05, 0.95), seed=1), scene(0.3, (0.2, 0.62), seed=None)
    turned = scene(0.3, (0.2, 0.62), seed=2)
    frames = [busy] * 30 + [plain] * 20 + [cv2.addWeighted(plain, 1 - n / 20, turned, n / 20, 0) for n in range(20)] + [turned] * 20
    out = desk(frames, "9:16, 1:1")
    assert out["state"] == "done", out["errors"]
    assert given.measured(Path(out["files"][0]))["frames"] == 90


def test_a_picture_that_starts_after_the_sound_meets_its_cuts_to_the_frame(desk, tmp_path):
    first = film(tmp_path / "a.mp4", [scene(0.15, seed=1)] * 30 + [scene(0.85, seed=2)] * 30 + [scene(0.15, seed=3)] * 30, sound=False)
    late = desk.home / "late.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=4", "-itsoffset", "0.25", "-i", str(first), "-map", "1:v", "-map", "0:a", "-c:v", "copy", "-c:a", "aac", str(late)], check=True)
    out = desk.on(late)
    assert out["state"] == "done", out["errors"]
    boxes = [_box(frame, RED) for frame in shown(out["files"][0])]
    assert all(box and box[2] - box[0] > 30 for box in boxes), [n for n, box in enumerate(boxes) if not box]


def test_left_and_right_say_nothing_of_a_shape_that_is_cut_above_and_below(desk):
    out = desk([scene(0.2, size=(216, 270))] * 30, "9:16, 16:9", focus="right")
    assert out["measured"]["9:16"]["shots"][0]["start"][0] > 0.2 and out["measured"]["16:9"]["shots"][0]["start"][0] < 0.5
    assert any("In 16:9 the picture is cut above and below" in told for told in out["warnings"])
    assert reshape_clip._places("0=left, right") == [(0.0, 0.0, "x"), (None, 1.0, "x")] == reshape_clip._places("right, 0=left")
    assert desk([scene(0.2)] * 24, focus="99=left")["errors"][0]["field"] == "focus"


def test_words_that_come_where_the_window_cannot_be_in_time_get_more_room():
    rng, cut = np.random.default_rng(9), 0
    for _ in range(150):
        looks = []
        for n in range(0, 97, 6):
            x = 0.1 + 0.8 * (n / 96 if rng.random() < 0.9 else rng.random())
            a = rng.uniform(0, 0.75)
            looks.append({"n": n, "faces": [], "words": [(a, 0.8, a + 0.22, 0.9)] if rng.random() < 0.25 else [], "things": [{"size": 0.1, "box": (x - 0.05, 0.2, x + 0.05, 0.8), "x": (max(0, x - 0.05), x, min(1, x + 0.05)), "y": (0.2, 0.5, 0.8)}]})
        plan = reshape_clip._shot_plan(looks, 0, 97, "x", 0.316, 24, "auto", None)
        for look in looks:
            for a, _, b, _ in look["words"]:
                start = plan["starts"][look["n"]]
                cut += a < start - 0.004 or b > start + plan["wide"] + 0.004
    assert cut == 0


def test_slow_motion_says_how_many_pictures_it_lost(desk, tmp_path):
    fast = film(tmp_path / "fast.mp4", [scene(0.5 + 0.001 * n) for n in range(240)], sound=False, rate="120")
    odd = desk.home / "odd.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(fast), "-vf", "setpts='if(lt(N,120),N,120+(N-120)*4)/120/TB'", "-fps_mode", "vfr", "-enc_time_base", "1/1200", "-c:v", "libx264", str(odd)], check=True)
    out = desk.on(odd)
    assert out["state"] == "done" and any("pictures were left out" in told for told in out["warnings"]), out["warnings"]


def test_a_film_that_would_take_hours_is_refused(desk, monkeypatch):
    monkeypatch.setattr(reshape_clip, "LARGEST", WIDE * HIGH * 12)
    assert "at most 0 seconds here" in desk([scene(0.5)] * 24)["errors"][0]["rule"]


def test_the_worker_beside_the_call_does_the_same_work(desk, monkeypatch):
    monkeypatch.undo()
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    monkeypatch.setattr(reshape_clip, "SHAPES", {"9:16": (144, 256)})
    monkeypatch.setattr(local_work.time, "sleep", lambda _s: corekit.work(desk.ws))
    out = desk.on(film(desk.home / "real.mp4", [scene(0.5)] * 24))
    assert out["state"] == "done" and Path(out["files"][0]).is_file(), out
    assert not list(desk.ws.path("agent-tools").glob("*/here/*")), "what it made on the way is cleared"
