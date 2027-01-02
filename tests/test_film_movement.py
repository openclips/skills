"""How a film moves (`adapters/pace.py`), and the moves that a scene gets for it (`kit/vendor/moves.js`)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import pace, video_measure
from core import data

SMOOTH = lambda u: u * u * u * (10 - 15 * u + 6 * u * u)   # noqa: E731
EVEN = lambda u: u   # noqa: E731


def _film(path: Path, start: float, takes: float, *, shape=SMOOTH, way: int = 600, seconds: float = 4.0, fps: int = 30, dark: bool = False, grain: int = 0) -> Path:
    """A card that crosses a still ground once."""
    ground, card = ((240, 235, 230), (40, 60, 220)) if not dark else ((30, 26, 22), (120, 120, 110))
    out, random = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (960, 540)), np.random.default_rng(1)
    for n in range(round(seconds * fps)):
        frame = np.full((540, 960, 3), ground, np.uint8)
        x = 40 + round(way * shape(min(1.0, max(0.0, (n / fps - start) / takes))))
        cv2.rectangle(frame, (x, 100), (x + 240, 440), card, -1)
        out.write(np.clip(frame.astype(int) + random.integers(-grain, grain + 1, frame.shape), 0, 255).astype(np.uint8) if grain else frame)
    out.release()
    return path


def test_a_move_has_its_seconds_and_a_curve_that_a_scene_can_use(tmp_path):
    found = pace.inside(_film(tmp_path / "a.mp4", 1.0, 1.0), [], 4.0)
    move, = found["movement"]
    assert move["from_s"] == pytest.approx(1.1, abs=.12) and move["to_s"] == pytest.approx(1.9, abs=.12) and move["ease"].endswith("inOut")
    keys = move["keys"]
    assert keys[0][1] == 0 and keys[-1][1] == 1 and [k[1] for k in keys] == sorted(k[1] for k in keys)
    for second, share in keys[2:-2]:
        assert share == pytest.approx(SMOOTH(second - 1.0), abs=.08)
    assert json.dumps(found)            # plain numbers, for a file


def test_neither_colours_nor_frames_a_second_change_the_pace(tmp_path):
    one, two = pace.speeds(_film(tmp_path / "light.mp4", 1, 1)), pace.speeds(_film(tmp_path / "dark.mp4", 1, 1, dark=True, fps=60))
    assert one[1] == two[1] == 30
    assert float(two[0].sum()) == pytest.approx(float(one[0].sum()), rel=.25)


@pytest.mark.parametrize(("start", "takes", "way", "off", "words"), [
    (1.0, 1.0, 600, [], ""), (0.7, 1.0, 600, ["early"], "too early"), (1.3, 1.0, 600, ["late"], "too late"),
    (1.3, 0.4, 600, ["late", "abrupt"], "jerks"), (1.0, 1.0, 200, ["less"], "of the way"), (9.0, 1.0, 600, ["still"], "stands still")])
def test_what_is_off_is_named_with_its_seconds(tmp_path, start, takes, way, off, words):
    example, film = _film(tmp_path / "example.mp4", 1.0, 1.0), _film(tmp_path / "film.mp4", start, takes, way=way)
    found = pace.beside(example, film, [], [], tmp_path / "out")
    assert [row["off"] for row in found["movement"]] == ([off] if off else [])
    assert (Path(found["sheet"]).is_file() and words in pace.notes(found)[0]) if off else ("sheet" not in found and not pace.notes(found))


def test_a_great_move_stands_apart_from_what_goes_on_before_it(tmp_path):
    speed = np.concatenate([np.full(30, 0.0), np.full(30, .05), .05 + 1.2 * np.sin(np.linspace(0, np.pi, 20)), np.full(20, 0.0)])
    found = pace._stretches(speed, 30, [])
    assert len(found) == 2 and found[0] == (pytest.approx(1.0, abs=.05), pytest.approx(2.05, abs=.08)) and found[1][1] - found[1][0] == pytest.approx(.6, abs=.1)


def test_footage_has_no_curve_and_a_cut_is_no_movement(tmp_path):
    assert pace.inside(_film(tmp_path / "grain.mp4", 1, 1, grain=9), [], 4.0)["unread"] == pace.FILMED
    assert pace.inside(tmp_path / "none.mp4", [], 4.0)["movement"] == []
    speed = np.zeros(60)
    speed[29] = 3.0
    assert pace._stretches(pace._without_cuts(speed, 30, [1.0]), 30, [1.0]) == []


def test_a_fast_page_is_no_cut():
    turn, cut = np.zeros(60), np.zeros(60)
    turn[27:33] = [.2, .8, 3.0, 2.4, 1.3, .3]
    cut[29], cut[30:40] = 1.4, .1
    assert not pace._is_cut(turn, 30, 1.0) and pace._is_cut(cut, 30, 1.0)
    assert pace._stretches(turn, 30, []) and pace.cuts_only(Path("none.mp4"), [1.0]) == [1.0]


def test_a_comparison_tells_the_movement(tmp_path):
    parity = video_measure.compare_videos_parity(_film(tmp_path / "film.mp4", .7, 1), _film(tmp_path / "example.mp4", 1, 1), sheet_dir=tmp_path / "out")
    assert parity["movement"][0]["off"] == ["early"] and Path(parity["movement_sheet"]).name == pace.SHEET
    assert any("too early" in note for note in video_measure.parity_notes(parity))


def _node(script: str) -> dict:
    done = subprocess.run(["node", "-e", f"require({json.dumps(str(data.vendor_dir() / 'moves.js'))}); const M = globalThis.OpenClipsMoves; {script}"],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


@needs_node
def test_a_way_through_points_never_stops_and_never_swings_over():
    said = _node("""
      const f = M.through([[0, 0], [1, 10], [2, 30], [3, 100]]), z = M.through([[0, {x: 0, zoom: 1}], [2, {x: 8, zoom: 4}]], {log: ["zoom"]});
      const xs = [...Array(301)].map((_, i) => f(i / 100)), v = xs.slice(1).map((x, i) => (x - xs[i]) * 100);
      let wrong = 0; for (const bad of [[[0, 1]], [[1, 0], [1, 2]], [[0, {a: 1}], [1, {b: 2}]]]) try { M.through(bad); } catch (e) { wrong++; }
      console.log(JSON.stringify({at: [f(0), f(1), f(2), f(3), f(-1), f(9)], least: Math.min(...v), inner: Math.min(...v.slice(30, 270)),
        jump: Math.max(...v.slice(1).map((x, i) => Math.abs(x - v[i]))), ends: [v[0], v[299]], zoom: z(1).zoom, x: z(1).x, wrong}));""")
    assert said["at"] == [0, 10, 30, 100, 0, 100] and said["least"] >= 0 and said["inner"] > 2 and said["jump"] < 5 and max(said["ends"]) < 3
    assert said["zoom"] == pytest.approx(2) and said["x"] == pytest.approx(4) and said["wrong"] == 3


@needs_node
def test_a_measured_curve_carries_a_move_and_a_camera_keeps_its_distance():
    said = _node("""
      const g = M.through([[1, [0, 10]], [2, [100, 20]]], {curve: [[1.1, 0], [1.3, 0.2], [1.6, 0.9], [1.9, 1]]});
      const eye = M.orbit([{t: 0, around: 0, above: 0, far: 10}, {t: 1, around: 180, above: 0, far: 10}]);
      const far = [...Array(11)].map((_, i) => Math.hypot(...eye(i / 10).position));
      console.log(JSON.stringify({g: [g(1), g(1.3), g(1.6), g(2)], far, half: eye(0.5).position}));""")
    assert said["g"][0] == [0, 10] and said["g"][1] == [pytest.approx(20), pytest.approx(12)] and said["g"][2][0] == pytest.approx(90) and said["g"][3] == [100, 20]
    assert all(far == pytest.approx(10) for far in said["far"]) and said["half"][0] == pytest.approx(10)


@needs_node
def test_a_flight_lands_softly_and_things_do_not_start_as_one():
    said = _node("""
      const f = M.flight({from: [0, 0, 9], to: [3, 0, 0], lands: 2, takes: 0.8, lift: [0, 1, 0]}), w = M.wave({count: 10, from: 1, to: 2, takes: 0.3}), r = M.rows({count: 9, from: 1, to: 1.3, takes: 0.4, reach: 30});
      const starts = [...Array(10)].map((_, i) => { let t = 1; while (w(t, i) <= 0.001) t += 0.005; return t; });
      console.log(JSON.stringify({before: f(1).at, after: f(2.5), slow: [f(1.21).speed, f(1.99).speed], top: Math.max(...[...Array(80)].map((_, i) => f(1.2 + i / 100).speed)),
        mid: f(1.6).at[1], starts, rows: [r(1, 4), r(2, 4), r(2, 3), Math.abs(r(1.2, 4)) > Math.abs(r(1.2, 0))]}));""")
    assert said["before"] == [0, 0, 9] and said["after"]["at"] == [pytest.approx(3), pytest.approx(0, abs=1e-9), pytest.approx(0)] and said["after"]["there"]
    assert max(said["slow"]) < .1 and 1.5 < said["top"] < 2.6 and said["mid"] > .7
    apart = np.diff(said["starts"])
    assert (apart > 0).all() and apart[0] > apart[-1]
    assert said["rows"] == [0, -30, 30, True]
