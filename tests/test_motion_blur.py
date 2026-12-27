"""Motion blur: drawn moves streak, while cuts, words, prices and footage stay as they were."""
from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from adapters import video_engine as engine
from core import data, timeline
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


def test_a_shot_that_starts_between_two_frames_starts_on_the_next_one():
    """Else the pictures of one frame would show both shots, and the average a ghost of each."""
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 60}
    page = engine._blur_page(PAGE.format(SCENE.format(.35, .65) + VIDEO.format(1.0, .5)), blur)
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
                         graph=engine._blur_graph(blur))
    probe = engine.probe_video(out)
    assert (probe["fps"], round(probe["duration_s"] * blur["fps"])) == (blur["fps"], 4)
    done = subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-v", "error", "-i", str(out), "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], capture_output=True, stdin=subprocess.DEVNULL, check=True)
    return np.frombuffer(done.stdout, np.uint8).reshape(4, -1).mean(axis=1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_average_adds_light_and_leaves_footage_alone(tmp_path):
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [[2, 3]]}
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
    length = float(engine._blur_page(PAGE.format(""), blur).split('data-duration="')[1].split('"')[0])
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
const x = (e) => Number((/translate3d\\(([\\d.]+)/.exec(e.style.transform) || [0, 0])[1]);
const at = (film) => { tl.seek(film - (11 / 30 - 2e-5)); return [x(moves), x(price), x(caption), state.t * 1000, tl.time() * 1000, tl.frameTime() * 1000, Number(cut.style.opacity)]; };
const plain = at(0.5);
globalThis.__openclipsShutter = {fps: 30, open: .5, sharp: ["#oc-captions"]};
const seen = {plain, open: at(15 / 30), last: at(15 / 30 + 7 / 240), before: at(13 / 30 + 7 / 240)};
// The same scene on a page that starts at frame 12 and plays 4 times slower: its host is up from the first picture.
globalThis.document = {querySelector: (q) => q.includes('"s"') ? {dataset: {start: "0", clock: "0.35"}} : null};
delete tl._clock; globalThis.__openclipsShutter = {slow: 4, from: 12 / 30, fps: 30, open: .5, sharp: ["#oc-captions"]};
tl.seek((3 / 30 + 7 / 240) * 4); seen.slow = [x(moves), x(price)];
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
    assert seen["slow"] == pytest.approx([moved, 150], abs=.1)                  # frame 15 again, drawn from the slowed page
    # The cut at 0.45 s of the film falls inside frame 13. That frame keeps the first shot in all its pictures.
    assert seen["before"][6] == 0 and seen["open"][6] == 1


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


# --- A stretch that moves too fast to blend is drawn once more, slower ---------------------------


def _block(left: float, size: int = 270) -> np.ndarray:
    """A dark block on pale paper, `left` pixels in."""
    picture = np.full((size, size, 3), 240, np.uint8)
    picture[100:160, round(left):round(left) + 60] = 20
    return picture


def _open_shutter(pictures) -> np.ndarray:
    """Pictures added up as light, the way the film's own filter does it."""
    return (np.mean([(p / 255.0) ** 2.2 for p in pictures], axis=0) ** (1 / 2.2) * 255).round().astype(np.uint8)


def _film(path, pictures, fps: int):
    subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                    "-s", "270x270", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-qp", "4", "-pix_fmt", "yuv420p", str(path)],
                   input=b"".join(p.tobytes() for p in pictures), check=True)
    return path


def test_only_a_gap_that_the_eye_can_see_is_too_far():
    still, near, far = (engine._small_grey(_block(left)) for left in (50, 51, 56))
    assert not engine._moved_far(still, still)
    assert not engine._moved_far(still, near)        # 4 px of a side of 1080
    assert engine._moved_far(still, far)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_fast_frames_are_found_and_those_of_footage_are_left_out(tmp_path):
    blur = {"fps": 30, "samples": 4, "shutter": 180.0, "sharp": [[20, 30]], "total": 40}
    # Frames 5 and 6 move 5 px a picture, and so do 25 (footage) and 38.
    places = [20 + 5 * (n % 4) if n // 4 in (5, 6, 25, 38) else 20 for n in range(160)]
    picture = _film(tmp_path / "picture.mp4", [_block(x) for x in places], 120)
    assert engine._fast_runs(picture, blur) == [[5, 7], [38, 39]]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_move_that_is_slow_at_first_is_found_inside_its_frame(tmp_path):
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 6}
    start, middle = [20, 20, 20, 20, 21, 24, 32, 50], [20, 20, 21, 40, 60, 61, 61, 61]
    places = [20] * 8 + start + [50] * 8 + middle + [61] * 16
    assert engine._fast_runs(_film(tmp_path / "picture.mp4", [_block(x) for x in places], 240), blur) == [[1, 4]]


def test_a_film_that_is_drawn_already_survives_whatever_the_second_drawing_does(tmp_path, monkeypatch):
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 60}

    def broken(*_):
        raise engine.cv2.error("cannot read")

    monkeypatch.setattr(engine, "_fast_runs", broken)
    assert engine._draw_fast_runs(tmp_path / "picture.mp4", tmp_path, blur, [], 1) == ([], [])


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


def test_the_short_runs_get_the_most_pictures_and_all_of_them_no_more_than_the_film():
    runs = [[29, 40], [73, 82], [110, 142], [170, 196], [303, 326], [350, 351], [374, 471], [561, 579]]
    slow = engine._how_slow(runs, 720)
    assert slow == [8, 8, 2, 2, 4, 8, 2, 8]
    assert sum(times * (end - start) for times, (start, end) in zip(slow, runs)) <= 720
    assert engine._how_slow([[0, 700]], 720) == [1] and engine._how_slow([], 720) == []


def test_the_slowed_page_holds_one_run_and_nothing_else():
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 60}
    page = engine._blur_page(PAGE.format(SCENE.format(.5, .5) + SCENE.format(1.0, .5).replace('"a"', '"b"') + VIDEO.format(1.8, .2)), blur)
    slowed = engine._slow_page(page, blur, [24, 36], 4)         # 0.8 s to 1.2 s of the film, in 1.6 s
    setting = json.loads(slowed.split("__openclipsShutter = ")[1].split(";</script>")[0])
    assert setting["slow"] == 4 and setting["from"] == .8 and setting["fps"] == 30
    root, first, second, video = (slowed.split(mark)[1] for mark in ('id="composition"', '<div id="a"', '<div id="b"', "<video"))
    assert 'data-start="0" data-duration="1.600000"' in root
    assert 'data-start="0.000000"' in first and 'data-clock="0.500000"' in first        # already up when the run begins
    assert f'data-start="{.8 - 8e-5:.6f}"' in second and 'data-clock="1.000000"' in second
    assert 'data-start="2.600000"' in video                                              # after the end: never shown


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_run_that_shows_another_moment_is_thrown_away(tmp_path):
    blur = {"fps": 30, "samples": 4, "shutter": 180.0, "sharp": []}
    picture = _film(tmp_path / "picture.mp4", [_block(20 + 2 * n) for n in range(16)], 120)
    right = _film(tmp_path / "right.mp4", [_open_shutter([_block(20 + 2 * (4 * f + n / 8)) for n in range(32)]) for f in (1, 2)], 30)
    wrong = _film(tmp_path / "wrong.mp4", [_block(150), _block(150)], 30)
    assert engine._same_moment(picture, right, blur, [1, 3])
    assert not engine._same_moment(picture, wrong, blur, [1, 3])
    assert not engine._same_moment(picture, right, blur, [1, 4])        # too short


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_thin_light_lines_on_a_dark_block_keep_their_smooth_blur(tmp_path):
    """They blend to a much lighter grey than a small copy made without regard to light would have."""
    def lines(left: float) -> np.ndarray:
        picture = np.full((270, 270, 3), 20, np.uint8)
        for x in range(round(left) % 12, 270, 12):
            picture[:, x:x + 2] = 240
        return picture

    blur = {"fps": 30, "samples": 4, "shutter": 180.0, "sharp": []}
    picture = _film(tmp_path / "picture.mp4", [lines(3 * n) for n in range(8)], 120)
    smooth = _film(tmp_path / "smooth.mp4", [_open_shutter([lines(3 * (4 * f + n / 8)) for n in range(32)]) for f in (0, 1)], 30)
    dark = _film(tmp_path / "dark.mp4", [lines(0) // 12] * 2, 30)
    assert engine._same_moment(picture, smooth, blur, [0, 2])
    assert not engine._same_moment(picture, dark, blur, [0, 2])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_new_pictures_of_a_run_replace_its_frames(tmp_path):
    blur = {"fps": 30, "samples": 4, "shutter": 180.0, "sharp": [[3, 4]], "fast": [[1, 2]]}
    picture = _film(tmp_path / "picture.mp4", [np.full((270, 270, 3), 40, np.uint8)] * 16, 120)
    clip = _film(tmp_path / "fast.mp4", [np.full((270, 270, 3), 200, np.uint8)], 30)
    out = tmp_path / "film.mp4"
    engine._encode_final(picture, None, out, {"canvas": {"width": 270, "height": 270, "fps": 30}, "duration_s": 4 / 30},
                         graph=engine._blur_graph(blur), over=[clip])
    done = subprocess.run([engine.audio_adapter._command_binary("ffmpeg"), "-v", "error", "-i", str(out), "-f", "rawvideo",
                           "-pix_fmt", "rgb24", "-"], capture_output=True, stdin=subprocess.DEVNULL, check=True)
    assert np.frombuffer(done.stdout, np.uint8).reshape(4, -1).mean(axis=1) == pytest.approx([40, 200, 40, 40], abs=8)


@pytest.mark.parametrize("wrong", [subprocess.TimeoutExpired("engine", 1), OSError("No space left on device"), RuntimeError("ffmpeg failed"),
                                   engine.cv2.error("no picture")])
def test_a_second_drawing_that_fails_leaves_the_film_as_it_was(tmp_path, monkeypatch, wrong):
    (tmp_path / "comp").mkdir()
    blur = {"fps": 30, "samples": 8, "shutter": 180.0, "sharp": [], "total": 60}
    (tmp_path / "comp" / "index.html").write_text(engine._blur_page(PAGE.format(""), blur), encoding="utf-8")

    def broken(args, **_):
        (tmp_path / "fast-5.mp4").write_bytes(b"half")
        raise wrong

    monkeypatch.setattr(engine, "_fast_runs", lambda *_: [[5, 7]])
    monkeypatch.setattr(engine.renderer, "run", broken)
    assert engine._draw_fast_runs(tmp_path / "picture.mp4", tmp_path / "comp", blur, [], 1) == ([], [])
    assert [p.name for p in tmp_path.iterdir()] == ["comp"]             # and no leftovers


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
require(process.argv[1]); eval(process.argv[2]);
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
