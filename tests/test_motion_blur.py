"""Motion blur: drawn moves streak, while cuts, words, prices and footage stay as they were."""
from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from adapters import video_engine as engine
from core import data, timeline, video_build
from core.answer import Refused


def film(**changes) -> dict:
    canvas = {"width": 64, "height": 64, "fps": 30, "motion_blur": 180.0, **changes.pop("canvas", {})}
    beats = [{"id": "a", "device": "scene", "scene": "a.html", "start": 0.0, "end": 2.0}]
    return {"canvas": canvas, "duration_s": 2.0, "tracks": {"beats": beats, "visuals": []}, **changes}


PAGE = ('<head><script src="vendor/timeline.js"></script></head><body>\n'
        '<div id="composition" data-start="0" data-duration="2.0000" data-fps="30">{}</div></body>')
SCENE = '<div id="a" data-composition-id="a" data-start="{:.4f}" data-duration="{:.4f}" data-width="64"></div>'
VIDEO = '<video id="vis-0" src="a.mp4" muted data-start="{:.4f}" data-duration="{:.4f}" data-media-start="1.0000"></video>'


@pytest.mark.parametrize(("raw", "angle"), [(None, 0), (False, 0), (True, 180), (90, 90), (0, 0), (360, 360)])
def test_the_shutter_is_an_angle(raw, angle):
    assert timeline.motion_blur_degrees(raw) == angle


@pytest.mark.parametrize("raw", ["yes", -1, 400, {"shutter": 180}])
def test_another_shutter_is_refused(raw):
    with pytest.raises(Refused) as refused:
        timeline.motion_blur_degrees(raw, "edit.motion_blur")
    assert refused.value.errors[0]["field"] == "edit.motion_blur"


@pytest.mark.parametrize(("fps", "samples"), [(24, 8), (25, 8), (30, 8), (50, 4), (60, 4), (120, 2)])
def test_a_frame_is_drawn_as_often_as_the_engine_allows(fps, samples):
    plan = engine._blur_plan(film(canvas={"fps": fps}), PAGE.format(""))
    assert plan["samples"] == samples
    assert fps * samples <= engine.BLUR_CAPTURE_FPS


def test_a_plain_film_and_a_film_of_footage_are_drawn_once():
    assert engine._blur_plan(film(canvas={"motion_blur": 0}), PAGE.format("")) is None
    assert engine._blur_plan(film(canvas={"fps": 240}), PAGE.format("")) is None
    assert engine._blur_plan(film(), PAGE.format(VIDEO.format(0, 2))) is None


def test_a_film_in_which_nothing_could_blur_is_drawn_once():
    """The words of a widget stay sharp, so eight pictures of each frame would be eight equal ones."""
    words = film(tracks={"beats": [{"id": "a", "widget": "glass-title", "start": 0.0, "end": 2.0}], "visuals": []})
    assert engine._blur_plan(words, PAGE.format("")) is None
    assert engine._blur_plan(words, PAGE.format('<div id="oc-join-0" class="oc-join"></div>'))
    assert engine._blur_plan(words, PAGE.format('<div class="frame" data-kind="still"></div>'))


def test_the_frames_of_footage_stay_sharp():
    page = PAGE.format(VIDEO.format(.35, .5) + VIDEO.format(.85, .15))
    assert engine._blur_plan(film(), page)["sharp"] == [[11, 30]]
    beats = [{"id": "a", "device": "scene", "scene": "a.html", "start": 1.0, "end": 1.5, "media": ["shop.mp4"]},
             {"id": "b", "device": "scene", "scene": "b.html", "start": 1.5, "end": 2.0, "media": ["shop.png"]}]
    assert engine._blur_plan(film(tracks={"beats": beats}), PAGE.format(""))["sharp"] == [[30, 45]]


BLUR = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 60, "start": 0, "end": 60}


def test_a_shot_that_starts_between_two_frames_starts_on_the_next_one():
    """Else the pictures of one frame would show both shots, and the average a ghost of each."""
    page = engine._blur_page(PAGE.format(SCENE.format(.35, .65) + VIDEO.format(1.0, .5)), BLUR, 8)
    root, scene, video = page.split('id="composition"')[1], page.split('<div id="a"')[1], page.split("<video")[1]
    assert 'data-start="0" data-duration="2.000000"' in root
    assert f'data-start="{11 / 30 - 2e-5:.6f}"' in scene and 'data-clock="0.350000"' in scene
    assert f'data-start="{1 - 2e-5:.6f}"' in video and 'data-media-start="1.000000"' in video
    setting = json.loads(page.split("__openclipsShutter = ")[1].split(";</script>")[0])
    assert setting["fps"] == 30 and setting["open"] == .5 and "#oc-captions" in setting["sharp"]


def _render(tmp_path, blur: dict, draw) -> np.ndarray:
    """The frames that the filter makes of `draw(n)`, the grey picture n of the engine."""
    count = 4 * blur["samples"]
    raw = b"".join(np.full((32, 32, 3), draw(n), np.uint8).tobytes() for n in range(count))
    drawn = tmp_path / "drawn.mkv"
    subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "32x32", "-r", str(blur["fps"] * blur["samples"]), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv",
                    "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_range", "tv", "-c:v", "ffv1", str(drawn)],
                   input=raw, check=True)
    out = tmp_path / "film.mp4"
    engine._encode_final(drawn, None, out, {"canvas": {"width": 32, "height": 32, "fps": blur["fps"]}, "duration_s": 4 / blur["fps"]},
                         graph=engine._blur_graph(blur, blur["samples"]))
    probe = engine.probe_video(out)
    assert (probe["fps"], round(probe["duration_s"] * blur["fps"])) == (blur["fps"], 4)
    done = subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-v", "error", "-i", str(out), "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return np.frombuffer(done.stdout, np.uint8).reshape(4, -1).mean(axis=1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_average_adds_light_and_leaves_footage_alone(tmp_path):
    blur = {**BLUR, "sharp": [[2, 3]]}
    # White for the second half of the pictures of frames 1 and 2, and an even grey in frame 3.
    frames = _render(tmp_path, blur, lambda n: 128 if n // 8 == 3 else 255 if n // 8 in (1, 2) and n % 8 >= 4 else 0)
    assert frames[0] == pytest.approx(0, abs=3)
    assert frames[1] == pytest.approx(255 * .5 ** (1 / 2.2), abs=4)     # half the light, not half the number
    assert frames[2] == pytest.approx(0, abs=3)                         # a frame of footage is its first picture
    assert frames[3] == pytest.approx(128, abs=3)


@pytest.mark.parametrize(("seconds", "fps", "frames"), [(4.19, 30, 126), (12.45, 30, 374), (5.03, 24, 121), (5.03, 50, 252)])
def test_a_film_that_ends_between_two_frames_is_drawn_to_its_last_frame(seconds, fps, frames):
    """The engine draws whole pictures of the length it is given. Short of a frame, the last one would mix in nothing."""
    blur = engine._blur_plan(film(canvas={"fps": fps}, duration_s=seconds), PAGE.format(""))
    length = float(engine._blur_page(PAGE.format(""), blur, 8).split('data-duration="')[1].split('"')[0])
    assert blur["total"] == frames and round(length * fps * blur["samples"], 2) == frames * blur["samples"]


NODE = """
const el = (name, sharp) => ({nodeType: 1, name, style: {}, dataset: {},
  closest(q) { return sharp && q.includes(sharp) ? {dataset: sharp === "[data-motion-blur]" ? {motionBlur: "off"} : {}} : null; }});
globalThis.window = globalThis; globalThis.CSS = {escape: (x) => x};
globalThis.document = {querySelector: (q) => q.includes('"s"') ? {dataset: {start: String(11 / 30 - 2e-5), clock: "0.35"}} : null};
require(process.argv[1]);
const moves = el("moves"), price = el("price", "[data-motion-blur]"), caption = el("caption", "#oc-captions"), cut = el("cut"), state = {t: 0};
const tl = OpenClipsTimeline.timeline({paused: true});
for (const e of [moves, price, caption]) tl.fromTo(e, {x: 0}, {x: 1000, duration: 1, ease: "none"}, 0);
tl.to(state, {t: 1, duration: 1, ease: "none"}, 0); tl.set(cut, {opacity: 0}, 0); tl.set(cut, {opacity: 1}, .1);
globalThis.__timelines = {s: tl};
const long = () => [tl.duration(), tl._ends()];
const x = (e) => Number((/translate3d\\(([\\d.]+)/.exec(e.style.transform) || [0, 0])[1]);
const at = (film) => { tl.seek(film - (11 / 30 - 2e-5)); return [x(moves), x(price), x(caption), state.t * 1000, tl.time() * 1000, tl.frameTime() * 1000, Number(cut.style.opacity)]; };
const plain = at(0.5);
globalThis.__openclipsShutter = {fps: 30, open: .5, sharp: ["#oc-captions"]};
const seen = {plain, open: at(15 / 30), last: at(15 / 30 + 7 / 240), before: at(13 / 30 + 7 / 240)};
// The same scene on a page of two runs, frame 12 with 4 pictures and frames 14 and 15 with 32: its host is up from the first picture.
globalThis.document = {querySelector: (q) => q.includes('"s"') ? {dataset: {start: "0", clock: "0.35"}} : null};
delete tl._clock; globalThis.__openclipsShutter = {rate: 240, runs: [[12, 13, 4, .5], [14, 16, 32, .5]], fps: 30, open: .5, sharp: ["#oc-captions"]};
seen.long = long(); let heard = 0; const other = OpenClipsTimeline.timeline({paused: true});
other.to({t: 0}, {t: 1, duration: .1, onUpdate: () => { heard = other.duration(); }}, 0); __timelines.o = other; other.seek(0); seen.heard = [heard, other.duration()];
const run = (picture) => { tl.seek(picture / 240); return [x(moves), x(price)]; };
seen.slow = run(4 + 32 + 28); seen.start = run(4 + 32); seen.few = run(3); seen.over = run(4 + 64);
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_runtime_moves_only_while_the_shutter_is_open():
    done = subprocess.run(["node", "-e", NODE, str(data.vendor_dir() / "timeline.js")], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["plain"][0] == pytest.approx(1000 * (.5 - 11 / 30), abs=.1)     # no shutter: the scene's own clock
    # Frame 15 of the film is 0.15 s into a scene that was cut in at 0.35 s, whatever frame its host was moved to.
    assert seen["open"][:6] == pytest.approx([150] * 6, abs=.1)
    moved = 150 + 1000 * 7 / 8 * .5 / 30
    assert seen["last"][0] == pytest.approx(moved, abs=.1) and seen["last"][3] == pytest.approx(moved, abs=.1)
    assert seen["last"][1:3] == pytest.approx([150, 150], abs=.1)
    assert seen["last"][5] == pytest.approx(150, abs=.1)
    # Frame 15 again, from the page of runs: picture 28 of 32 is the moment of picture 7 of 8.
    assert seen["slow"] == pytest.approx([moved, 150], abs=.1) and seen["start"] == pytest.approx([150, 150], abs=.1)
    assert seen["few"] == pytest.approx([50 + 1000 * 3 / 4 * .5 / 30, 50], abs=.1)
    assert seen["over"] == pytest.approx([150 + 1000 * 31 / 32 * .5 / 30, 150], abs=.1)      # past the end it stands still
    # The engine seeks no scene past its end, and on this page a scene lasts longer: 4 pictures and 64. The scene hears its own length.
    assert seen["long"] == pytest.approx([1, 1]) and seen["heard"] == pytest.approx([.1, 68 / 240])
    # The cut at 0.45 s of the film falls inside frame 13. That frame keeps the first shot in all its pictures.
    assert seen["before"][6] == 0 and seen["open"][6] == 1


NODE_HELD = """
globalThis.window = globalThis; globalThis.CSS = {escape: (x) => x};
const host = {dataset: {start: "10", clockMap: "[[2,2],[3,2],[5,4],[5.5,5]]"}};
globalThis.document = {querySelector: (q) => q.includes('"s"') ? host : null};
require(process.argv[1]);
const state = {t: 0}, tl = OpenClipsTimeline.timeline({paused: true}); let heard = 0;
tl.to(state, {t: 8, duration: 8, ease: "none", onUpdate: () => { heard = tl.duration(); }}, 0); globalThis.__timelines = {s: tl};
const at = (t) => { tl.seek(t); return [state.t, tl.time(), tl.frameTime()]; }, seen = {plain: [1, 2.5, 4, 5.25, 7].map(at), long: tl.duration(), heard};
globalThis.__openclipsShutter = {fps: 30, open: .5};
seen.blur = [1, 2.5, 4].map((t) => [at(t), at(t + 7 / 240)]);
const alone = OpenClipsTimeline.timeline({paused: true}); alone.to({t: 0}, {t: 1, duration: 1}, 0); seen.alone = alone.duration();
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_a_scene_that_is_held_stands_still_and_its_shutter_too():
    """`data-clock-map`: held for a second at 2 s, and half a second quicker through the rest from 4 to 5 s."""
    done = subprocess.run(["node", "-e", NODE_HELD, str(data.vendor_dir() / "timeline.js")], capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    for row, second in zip(seen["plain"], [1, 2, 3, 4.5, 6.5]):
        assert row == pytest.approx([second] * 3)
    assert seen["long"] == pytest.approx(8.5) and seen["heard"] == pytest.approx(8) and seen["alone"] == 1     # the renderer may go to the end, and the scene hears its own length
    swept = 7 / 8 * .5 / 30
    for (first, last), second, way in zip(seen["blur"], [1, 2, 3], [swept, 0, swept]):
        assert first == pytest.approx([second] * 3, abs=1e-4) and last == pytest.approx([second + way, second + way, second], abs=1e-4)     # as wide as before the hold and after it, and nothing in it


NODE_LONG = """
globalThis.window = globalThis; require(process.argv[1]);
const one = {x: 0, y: 0}, many = Array.from({length: 60}, () => ({x: 0}));
const tl = OpenClipsTimeline.timeline({paused: true});
for (let i = 0; i < 60; i++) {
  tl.to(one, i % 2 ? {y: i + 1, duration: .1, ease: "none"} : {x: i + 1, duration: .1, ease: "none"}, i * .1);
  tl.to(many[i], {x: i + 1, duration: .1, ease: "none"}, i * .1);
}
const seen = []; for (const t of [6, 2.05, 0]) { tl.seek(t); seen.push([one.x, one.y, many[20].x, many[59].x]); }
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_a_scene_of_many_moves_is_drawn_at_once():
    """Each `to` used to double the work of the next one: thirty of them never finished a picture."""
    done = subprocess.run(["node", "-e", NODE_LONG, str(data.vendor_dir() / "timeline.js")], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False, timeout=10)
    assert done.returncode == 0, done.stderr
    end, middle, start = json.loads(done.stdout)
    assert end == pytest.approx([59, 60, 21, 60]) and start == [0, 0, 0, 0]
    assert middle == pytest.approx([20, 20, 10.5, 0])        # halfway from 19 to 21, and from 0 to 21


# --- Each frame gets as many pictures as its movement needs --------------------------------------


def _block(left: float, size: int = 270) -> np.ndarray:
    """A dark block on pale paper, `left` pixels in."""
    picture = np.full((size, size, 3), 240, np.uint8)
    picture[100:160, round(left):round(left) + 60] = 20
    return picture


def _film(path, pictures, fps: int):
    side = pictures[0].shape[0]
    subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                    "-s", f"{side}x{side}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p", str(path)],
                   input=b"".join(p.tobytes() for p in pictures), check=True)
    return path


def _frames(path, count: int, side: int = 270) -> list[float]:
    """How light each frame of a film is."""
    done = subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-v", "error", "-i", str(path), "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return np.frombuffer(done.stdout, np.uint8).reshape(count, side * side * 3).mean(axis=1).tolist()


def test_two_pictures_stand_at_the_ends_of_the_shutter_and_more_of_them_follow_its_whole_way():
    """The average of any number has its middle where the usual eight have it: no step shows where the number changes."""
    middle = {n: sum(k / n * engine._blur_open(BLUR, n) for k in range(n)) / n for n in (2, 4, 8)}
    assert middle[2] == pytest.approx(middle[8]) and middle[4] == pytest.approx(middle[8])
    assert engine._blur_open(BLUR, 2) / 2 == pytest.approx(7 / 8 * .5)
    assert engine._blur_open(BLUR, 8) == engine._blur_open(BLUR, 64) == .5


def test_only_a_gap_that_the_eye_can_see_is_too_far():
    still, near, far = (engine._small_grey(_block(left)) for left in (50, 51, 56))
    assert not engine._moved_far(still, still)
    assert not engine._moved_far(still, near)        # 4 px of a side of 1080
    assert engine._moved_far(still, far)
    assert engine._moved_far(still, far, reach=2) and not engine._moved_far(still, engine._small_grey(_block(52)), reach=2)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_frame_is_drawn_again_only_when_something_moves_in_it(tmp_path):
    blur = {**BLUR, "sharp": [[7, 8]], "total": 10, "end": 10}
    left = [(100, 100), (100, 101), (100, 102), (102, 102), (102, 160), (160, 160), (160, 162), (162, 220), (220, 220), (220, 240)]
    ends = [_block(x, 1080) for pair in left for x in pair]
    picture = _film(tmp_path / "picture.mp4", ends, 60)
    # One pixel is no movement, two are little. Frame 7 shows footage.
    assert engine._moving_runs(picture, blur) == [[2, 3, 4], [4, 5, 8], [6, 7, 4], [9, 10, 8]]
    assert engine._moving_runs(picture, {**blur, "start": 3, "end": 7}, 3) == [[4, 5, 8], [6, 7, 4]]
    dot = [np.full((1080, 1080, 3), 240, np.uint8) for _ in range(2)]
    dot[0][500:514, 500:514], dot[1][500:514, 540:554] = 20, 20
    assert engine._moving_runs(_film(tmp_path / "dot.mp4", dot, 60), {**blur, "sharp": [], "end": 1}) == [[0, 1, 8]]      # small, and seen
    red = [np.full((1080, 1080, 3), (0, 100, 0), np.uint8) for _ in range(2)]
    red[0][500:600, 100:200], red[1][500:600, 300:400] = (0, 0, 196), (0, 0, 196)       # as light as the green around it
    assert engine._moving_runs(_film(tmp_path / "red.mp4", red, 60), {**blur, "sharp": [], "end": 1}) == [[0, 1, 8]]
    with pytest.raises(RuntimeError):
        engine._moving_runs(picture, {**blur, "end": 12})


def test_neighbours_that_need_the_same_are_one_run_and_there_are_never_too_many(monkeypatch):
    assert engine._as_runs({4: 8, 5: 8, 6: 4, 8: 4, 9: 4}) == [[4, 6, 8], [6, 7, 4], [8, 10, 4]]
    monkeypatch.setattr(engine, "_BLUR_RUNS", 2)
    runs = engine._as_runs({0: 8, 1: 8, 2: 4, 9: 8, 30: 64})
    assert runs == [[0, 10, 8], [30, 31, 64]]               # the join that draws the fewest pictures for nothing
    assert engine._as_runs({}) == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_fast_frames_are_found_and_those_of_footage_are_left_out(tmp_path):
    blur = {**BLUR, "samples": 4, "sharp": [[20, 30]], "total": 40, "end": 40}
    # Frames 5 and 6 move 5 px a picture, and so do 25 (footage) and 38, and frame 12 moves 2 px.
    places = [20 + (5 if n // 4 != 12 else 2) * (n % 4) if n // 4 in (5, 6, 12, 25, 38) else 20 for n in range(160)]
    picture = _film(tmp_path / "picture.mp4", [_block(x) for x in places], 120)
    assert engine._fast_frames(picture, blur, 4) == {5: 8, 6: 8, 12: 4, 38: 8}


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_move_that_is_slow_at_first_is_found_inside_its_frame(tmp_path):
    start, middle = [20, 20, 20, 20, 21, 24, 32, 50], [20, 20, 21, 40, 60, 61, 61, 61]
    places = [20] * 8 + start + [50] * 8 + middle + [61] * 16
    assert engine._fast_frames(_film(tmp_path / "picture.mp4", [_block(x) for x in places], 240), {**BLUR, "end": 6}, 8) == {1: 8, 3: 8}


def test_each_fast_frame_gets_what_its_speed_needs():
    assert engine._fast_runs({10: 4, 11: 8, 12: 8, 40: 4}, BLUR) == [[10, 11, 32], [11, 13, 64], [40, 41, 32]]
    assert engine._fast_runs({}, BLUR) == []
    film = {**BLUR, "start": 0, "end": 720}
    # the greatest move is the longest one too: short ones before it take nothing away from it
    assert engine._fast_runs({**dict.fromkeys(range(60, 74), 8), **dict.fromkeys(range(550, 590), 8)}, film) == [[60, 74, 64], [550, 590, 64]]
    # where nearly everything is fast, every frame gives up the same share
    all_fast = engine._fast_runs({**dict.fromkeys(range(600), 8), **dict.fromkeys(range(600, 700), 4)}, film)
    assert all_fast == [[0, 700, 16]] and engine._pictures(all_fast) <= engine._BLUR_MOST * 720 * BLUR["samples"]


def test_the_page_of_runs_holds_them_and_nothing_else():
    page = engine._blur_page(PAGE.format(SCENE.format(.5, .5) + SCENE.format(1.0, .5).replace('"a"', '"b"') + VIDEO.format(1.8, .2)), BLUR, 2)
    runs = engine._runs_page(page, BLUR, [[24, 27, 4], [29, 33, 16]])       # 12 pictures, then 16 for the frame before the cut and 48 after it
    setting = json.loads(runs.split("__openclipsShutter = ")[1].split(";</script>")[0])
    assert setting["rate"] == 240 and setting["fps"] == 30 and [run[:3] for run in setting["runs"]] == [[24, 27, 4], [29, 33, 16]]
    assert setting["runs"][1][3] == .5 and setting["runs"][0][3] == pytest.approx(engine._blur_open(BLUR, 4), abs=1e-6)
    root, first, second, video = (runs.split(mark)[1] for mark in ('id="composition"', '<div id="a"', '<div id="b"', "<video"))
    assert f'data-start="0" data-duration="{76 / 240:.6f}"' in root
    assert f'data-start="0.000000" data-duration="{28 / 240 - 2e-5:.6f}"' in first and 'data-clock="0.500000"' in first   # already up when it begins
    assert f'data-start="{28 / 240 - 2e-5:.6f}"' in second and 'data-clock="1.000000"' in second
    assert f'data-start="{76 / 240 + 1:.6f}"' in video                                       # after the end: never shown


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_new_pictures_of_the_runs_replace_their_frames(tmp_path):
    blur = {**BLUR, "sharp": [[7, 8]], "total": 8, "end": 8}
    grey = lambda level: np.full((270, 270, 3), level, np.uint8)   # noqa: E731
    picture = _film(tmp_path / "picture.mp4", [grey(40)] * 16, 60)
    moving, fast = _film(tmp_path / "a.mp4", [grey(200), grey(160), grey(120)], 30), _film(tmp_path / "b.mp4", [grey(250)], 30)
    laid = [[[1, 2, 8], [4, 5, 8], [6, 7, 8]], [[4, 5, 64]]]
    out = tmp_path / "film.mp4"
    engine._encode_final(picture, None, out, {"canvas": {"width": 270, "height": 270, "fps": 30}, "duration_s": 8 / 30},
                         graph=engine._blur_graph(blur, 2, laid), over=[moving, fast])
    assert _frames(out, 8) == pytest.approx([40, 200, 40, 40, 250, 40, 120, 40], abs=8)
    part = {**blur, "start": 3, "end": 7}       # the same four frames of a drawing that starts at the film's start
    engine._encode_final(picture, None, out, {"canvas": {"width": 270, "height": 270, "fps": 30}, "duration_s": 8 / 30}, range_s=(.1, 7 / 30),
                         graph=engine._blur_graph(part, 2, [[[4, 5, 8]]], 3), over=[fast])
    assert _frames(out, 4) == pytest.approx([40, 250, 40, 40], abs=8)


class Engine:
    """Stands in for the engine: a block that moves, drawn at the moments that a page asks for. `clock` moves it by its own time instead."""

    def __init__(self, monkeypatch, speed, *, clock: bool = False, broken: str = "", size: int = 270):
        self.calls, self.speed, self.clock, self.broken, self.size = [], speed, clock, broken, size
        monkeypatch.setattr(engine.renderer, "run", self.run)

    def run(self, args, cwd, timeout=None):
        if args[0] != "render":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        name = next((a.split("=", 1)[1] for a in args if a.startswith("--composition=")), "index.html")
        page, rate = (cwd / name).read_text(encoding="utf-8"), int(args[args.index("--fps") + 1])
        setting = json.loads(page.split("__openclipsShutter = ")[1].split(";</script>")[0]) if "__openclipsShutter" in page else {"fps": rate, "open": 0}
        length = round(float(page.split('data-duration="')[1].split('"')[0]) * rate)
        fps, moments = setting["fps"], []
        if "runs" in setting:
            moments = [(frame + k / n * wide) / fps for start, end, n, wide in setting["runs"] for frame in range(start, end) for k in range(n)]
            assert len(moments) == length and rate == setting["rate"]
        else:
            each = rate // fps
            moments = [(n // each + n % each / each * setting["open"]) / fps for n in range(length)]
        first, last = (round(float(args[args.index(flag) + 1]) * rate) if flag in args else other for flag, other in (("--start", 0), ("--end", length)))
        self.calls.append((name.removesuffix(".html"), rate, last - first))
        if name.startswith(self.broken or "-"):
            return subprocess.CompletedProcess(args, 1, stdout="✗ Render failed", stderr="")
        if self.clock:
            moments = [n / rate for n in range(length)]
        _film(args[args.index("-o") + 1], [_block(self.speed(t), self.size) for t in moments[first:last]], rate)
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")


def _drawn(tmp_path, seconds: float = 1.0, **more):
    timeline_doc = film(canvas={"width": 270, "height": 270}, duration_s=seconds)
    (tmp_path / "a.html").write_text("<template></template>", encoding="utf-8")
    return engine.render_hyperframes({**timeline_doc, "_media_root": str(tmp_path)}, tmp_path / "work", tmp_path / "film.mp4", **more)


def _hop(t: float) -> float:
    """Still, then slow for frames 6 to 8, then across the frame in frames 15 and 16, then still."""
    return 20 + 15 * min(max(t - .2, 0), .1) + 1800 * min(max(t - .5, 0), 2 / 30)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_film_is_drawn_twice_a_frame_and_again_only_where_it_moves(tmp_path, monkeypatch):
    drawn = Engine(monkeypatch, _hop)
    answer = _drawn(tmp_path)
    assert [call[0] for call in drawn.calls] == ["index", "moving", "fast"] and drawn.calls[0] == ("index", 60, 60)
    assert drawn.calls[1][2] <= 5 * 8 and drawn.calls[2] == ("fast", 240, 2 * 64)
    assert answer["motion_blur"]["fast_s"] == [[.5, .567]] and answer["motion_blur"]["pictures"] == sum(call[2] for call in drawn.calls)
    assert engine.probe_video(tmp_path / "film.mp4")["duration_s"] == pytest.approx(1)
    assert sorted(p.name for p in (tmp_path / "work").iterdir()) == []                      # and no leftovers


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize(("fps", "alone", "first"), [(30, True, ("index", 60, 24)), (30, False, ("index", 60, 60)), (25, True, ("index", 50, 50))])
def test_a_part_of_the_film_has_the_frames_that_the_whole_film_has(tmp_path, monkeypatch, fps, alone, first):
    """The engine cuts a part out of a film only at some rates, and only where that is worth it. Else the first drawing is the whole film."""
    monkeypatch.setattr(engine, "_worth_a_cut", lambda *a: alone)
    def level(path, count):
        cap = engine.cv2.VideoCapture(str(path))
        return [cap.read()[1][130].mean(axis=1) for _ in range(count)]

    drawn, whole = Engine(monkeypatch, _hop), tmp_path / "whole.mp4"
    doc = {**film(canvas={"width": 270, "height": 270, "fps": fps}, duration_s=1.0), "_media_root": str(tmp_path)}
    (tmp_path / "a.html").write_text("<template></template>", encoding="utf-8")
    engine.render_hyperframes(doc, tmp_path / "work", whole)
    drawn.calls.clear()
    part = engine.render_hyperframes(doc, tmp_path / "work", tmp_path / "part.mp4", range_s=(.4, .8), blurred=True)
    frames = round(.4 * fps)
    assert drawn.calls[0] == first and part["motion_blur"]["fast_s"] and "drawing" not in part
    assert engine.probe_video(tmp_path / "part.mp4")["duration_s"] == pytest.approx(.4, abs=.01)
    for one, two in zip(level(whole, fps)[round(.4 * fps):], level(tmp_path / "part.mp4", frames)):
        assert np.abs(one - two).mean() < 1
    drawn.calls.clear()
    assert "motion_blur" not in _plain(doc, tmp_path) and drawn.calls == [("index", fps, frames if alone else fps)]
    sharp = level(tmp_path / "plain.mp4", frames)
    assert engine.probe_video(tmp_path / "plain.mp4")["duration_s"] == pytest.approx(.4, abs=.01)
    drawn.calls.clear()
    engine.render_hyperframes(doc, tmp_path / "work", tmp_path / "draft.mp4", quality="draft")
    for one, two in zip(level(tmp_path / "draft.mp4", fps)[round(.4 * fps):], sharp):
        assert np.abs(one - two).mean() < 1


def test_a_missing_chip_and_a_broken_shader_are_told(tmp_path, monkeypatch):
    """The engine draws on without a word when the browser may not use the chip, and when a shader does not compile."""
    said = "capture · software gpu ·\n[Browser:ERROR] THREE.WebGLProgram: Shader Error 0 - VALIDATE_STATUS false\\x0aERROR: 0:12: 'tone' : undeclared identifier\\x0a  11: vec3 c;\n"
    monkeypatch.setattr(engine.renderer.sys, "platform", "darwin")
    monkeypatch.setattr(engine.renderer, "run", lambda args, **_: subprocess.CompletedProcess(args, 0, said, ""))
    (tmp_path / "index.html").write_text("new THREE.WebGLRenderer()", encoding="utf-8")
    told: dict = {}
    engine._draw_page(tmp_path, tmp_path / "a.mp4", 30, [], 9, told)
    assert told == {"no_chip": True, "shader": "ERROR: 0:12: 'tone' : undeclared identifier"}
    notes = video_build._drawing_notes(told, "film")
    assert "outside the sandbox" in notes[0] and "undeclared identifier" in notes[1]
    (tmp_path / "index.html").write_text("<p></p>", encoding="utf-8")       # a film without 3D never waits for a chip
    engine._draw_page(tmp_path, tmp_path / "a.mp4", 30, [], 9, told := {})
    assert "no_chip" not in told


def test_a_part_is_cut_out_only_where_that_is_quicker(tmp_path, monkeypatch):
    page = tmp_path / "index.html"
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 18)
    monkeypatch.setattr(engine.renderer.sys, "platform", "darwin")
    page.write_text("<div></div>", encoding="utf-8")
    assert engine._worth_a_cut(tmp_path, 30, 750) and not engine._worth_a_cut(tmp_path, 90, 750) and not engine._worth_a_cut(tmp_path, 750, 750)
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 4)
    assert engine._worth_a_cut(tmp_path, 90, 750)
    page.write_text('<video src="a.mp4"></video>', encoding="utf-8")
    assert engine._worth_a_cut(tmp_path, 740, 750)          # taking the footage of a whole film apart costs more
    page.write_text('<script src="../vendor/three.min.js"></script>', encoding="utf-8")
    assert not engine._worth_a_cut(tmp_path, 30, 750)       # the engine would draw it on the processor


def test_a_scene_in_3d_is_drawn_by_the_graphics_chip_of_a_mac(tmp_path, monkeypatch):
    graphics = engine.renderer.graphics
    monkeypatch.setattr(engine.renderer.sys, "platform", "darwin")
    (tmp_path / "index.html").write_text("<p>Three.js is only a word here</p>", encoding="utf-8")
    assert graphics(tmp_path) == ["--no-browser-gpu"]
    (tmp_path / "scenes").mkdir()
    scene = tmp_path / "scenes" / "wall.html"
    for said in ('<script src="vendor/three.min.js"></script>', "new THREE.WebGLRenderer({canvas})", 'canvas.getContext("webgl2")'):
        scene.write_text(said, encoding="utf-8")
        assert graphics(tmp_path) == []
        assert engine._graphics(tmp_path, []) == ["--experimental-fast-capture=false"] and engine._graphics(tmp_path, list(engine._SAFE_FLAGS)) == []
    monkeypatch.setattr(engine.renderer.sys, "platform", "linux")
    assert graphics(tmp_path) == ["--no-browser-gpu"] and "--no-browser-gpu" in engine._SAFE_FLAGS


def _plain(doc: dict, tmp_path) -> dict:
    """A part of the film as every preview is drawn, without blur."""
    return engine.render_hyperframes(doc, tmp_path / "work", tmp_path / "plain.mp4", range_s=(.4, .8))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_film_that_only_one_browser_can_draw_says_why(tmp_path, monkeypatch):
    drawn = Engine(monkeypatch, _hop)
    seen, run = [], drawn.run

    def crowded(args, cwd, timeout=None):
        if args[0] == "render":
            seen.append("--low-memory-mode" in args)
            if not seen[-1]:
                return subprocess.CompletedProcess(args, 1, stdout="render_cancelled_parent_exited", stderr="")
        return run(args, cwd, timeout)

    monkeypatch.setattr(engine.renderer, "run", crowded)
    assert "render_cancelled_parent_exited" in _drawn(tmp_path)["slowly"]
    assert seen == [False, True, True, True]            # what failed once is not tried again for each drawing


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_film_in_which_nothing_moves_is_drawn_once(tmp_path, monkeypatch):
    drawn = Engine(monkeypatch, lambda t: 40)
    assert _drawn(tmp_path)["motion_blur"]["pictures"] == 60 and drawn.calls == [("index", 60, 60)]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize(("wrong", "fast"), [({"clock": True}, []), ({"broken": "moving"}, [[.5, .567]])])
def test_a_scene_on_another_clock_and_a_drawing_that_fails_are_drawn_in_the_film_s_own_time(tmp_path, monkeypatch, wrong, fast):
    """On the page of runs a scene with a clock of its own stands at another moment. Every frame is drawn eight times
    then, as the film goes, and a fast stretch keeps those pictures when it cannot be drawn better."""
    drawn = Engine(monkeypatch, _hop, **wrong)
    answer = _drawn(tmp_path)
    assert [call[0] for call in drawn.calls] == ["index", "moving", "index", "fast"] and drawn.calls[2] == ("index", 240, 240)
    assert answer["motion_blur"]["fast_s"] == fast and engine.probe_video(tmp_path / "film.mp4")["duration_s"] == pytest.approx(1)
    assert not list((tmp_path / "work").iterdir())


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_fast_drawing_that_fails_leaves_the_film_as_it_was(tmp_path, monkeypatch):
    drawn = Engine(monkeypatch, _hop, broken="fast")
    answer = _drawn(tmp_path)
    assert [call[0] for call in drawn.calls] == ["index", "moving", "fast"] and answer["motion_blur"]["fast_s"] == []
    assert engine.probe_video(tmp_path / "film.mp4")["duration_s"] == pytest.approx(1) and not list((tmp_path / "work").iterdir())


@pytest.mark.parametrize("wrong", [subprocess.TimeoutExpired("engine", 1), OSError("No space left on device"), RuntimeError("ffmpeg failed"),
                                   engine.cv2.error("no picture")])
def test_a_drawing_of_runs_that_breaks_leaves_nothing_behind(tmp_path, monkeypatch, wrong):
    (tmp_path / "comp").mkdir()

    def broken(args, **_):
        (tmp_path / "fast.mp4").write_bytes(b"half")
        raise wrong

    monkeypatch.setattr(engine.renderer, "run", broken)
    with pytest.raises(engine._BLUR_LETS_GO):
        engine._draw_runs("fast", tmp_path / "comp", engine._blur_page(PAGE.format(""), BLUR, 2), BLUR, [[5, 7, 64]], (tmp_path / "picture.mp4", 2, 0), [], 1, (1, 0))
    assert [p.name for p in tmp_path.iterdir()] == ["comp"]


def test_the_pages_of_a_build_that_was_stopped_do_not_stand_in_the_way_of_the_next_one(tmp_path):
    """The engine refuses to draw a folder that holds two films."""
    (tmp_path / "a.html").write_text("<template></template>", encoding="utf-8")
    comp = tmp_path / "work" / "comp"
    comp.mkdir(parents=True)
    (comp / "moving.html").write_text("half a film", encoding="utf-8")
    engine._stage_hyperframes_comp({**film(), "_media_root": str(tmp_path)}, tmp_path / "work")
    assert [page.name for page in comp.glob("*.html")] == ["index.html"]


def test_a_large_mac_draws_with_more_hands_and_every_other_machine_as_the_engine_likes(monkeypatch):
    monkeypatch.setattr(engine.sys, "platform", "darwin")
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 18)
    assert engine._workers(5000, []) == ["--workers", "10"]
    assert engine._workers(100, []) == [] == engine._workers(5000, list(engine._SAFE_FLAGS))
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 10)
    assert engine._workers(5000, []) == []
    monkeypatch.setattr(engine.os, "cpu_count", lambda: 64)
    monkeypatch.setattr(engine.sys, "platform", "linux")
    assert engine._workers(5000, []) == []


def test_a_preview_of_scenes_that_are_drawn_apart_has_no_blur(tmp_path, monkeypatch):
    film = {"canvas": {"width": 270, "height": 480, "fps": 30, "motion_blur": 180.0}, "duration_s": 2.0,
            "tracks": {"beats": [{"id": "a", "scene": "a.html", "start": 0.0, "end": 2.0}]}}
    asked = []

    def drawn(one, work, out, *, quality=None, **_):
        asked.append((one["canvas"].get("motion_blur"), quality))
        return {"motion_blur": {"shutter": 180.0}} if one["canvas"].get("motion_blur") else {}

    monkeypatch.setattr(engine, "render_hyperframes", drawn)
    assert engine._scenes_as_clips(film, tmp_path)["scene_blur"] == {"shutter": 180.0}
    assert "scene_blur" not in engine._scenes_as_clips(film, tmp_path, preview=True, quality="draft")
    assert asked == [(180.0, None), (None, "draft")]


# --- A still of a scene whose script failed ------------------------------------------------------


def test_a_still_says_what_a_failed_script_says(tmp_path, monkeypatch):
    """The engine reports a still as good when its scene's script threw, and the picture is blank."""
    seen = {}

    def stills(comp, out, **_):
        seen["page"] = (comp / "index.html").read_text(encoding="utf-8")
        return {"engine": "x", "version": "1", "files": [], "out_dir": out}

    monkeypatch.setattr(engine.renderer, "video_snapshots", stills)
    timeline_doc = {"canvas": {"width": 320, "height": 180, "fps": 30}, "duration_s": 1, "tracks": {"beats": [], "visuals": []}}
    engine.snapshot_timeline(timeline_doc, tmp_path / "work", tmp_path / "out", at=[.5])
    before, after = seen["page"].split(engine._SHOW_ERRORS)
    assert before.endswith(engine._TIMELINE_SCRIPT) and "oc-script-error" not in after


NODE_ERRORS = """
const made = []; globalThis.window = globalThis; globalThis.addEventListener = () => {};
globalThis.document = {getElementById: () => made[0] || null, documentElement: {appendChild: (e) => made.push(e)},
  createElement: () => ({style: {}, textContent: ""})};
const quiet = console.error; console.error = () => {};
require(process.argv[1]); require("vm").runInThisContext(process.argv[2]);
console.error("[HyperFrames] composition script error:", "a", new Error("no such thing"));
console.error("a plain note");
const tl = OpenClipsTimeline.timeline({paused: true}), s = {t: 0};
tl.fromTo(s, {t: 0}, {t: 1, duration: 1, onUpdate: () => { throw new Error("broke while drawing"); }}, 0);
let thrown = 0; for (const t of [.1, .2]) try { tl.seek(t); } catch (e) { thrown++; }
console.log(JSON.stringify({said: made.map((e) => e.textContent), thrown}));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_words_on_the_still_are_the_errors_once_each():
    script = engine._SHOW_ERRORS.removeprefix("<script>").removesuffix("</script>")
    done = subprocess.run(["node", "-e", NODE_ERRORS, str(data.vendor_dir() / "timeline.js"), script], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen == {"said": ["This scene's script failed:\na no such thing\nbroke while drawing"], "thrown": 2}
