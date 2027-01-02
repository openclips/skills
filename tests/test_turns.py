"""What the drawing engine sees in a film (`adapters/turns.py`), and what is told about a remake beside its example."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import audio, renderer, turns, video_lab, video_measure
from core import seam_gate, tools, video_verify
from tests import corekit
from tests.test_reference_transfer import _study


def _engine(monkeypatch, answer: dict, seen: list | None = None, picture: str = ""):
    def run(args, cwd, timeout=0):
        if seen is not None:
            seen.append(args)
        folder = Path(args[args.index("--out") + 1])
        folder.mkdir(parents=True, exist_ok=True)
        said = dict(answer)
        if picture:
            (folder / picture).write_bytes(b"picture")
            said["strip" if args[0] == "measure" else "sheet"] = str(folder / picture)
        return subprocess.CompletedProcess(args, 0, json.dumps(said), "")

    monkeypatch.setattr(renderer, "run", run)


def test_turns_are_told_with_their_place_and_a_picture(tmp_path, monkeypatch):
    whole = ",".join(f"r{row}c{col}" for row in range(4) for col in range(4))
    _engine(monkeypatch, {"windows": [
        {"start": 2.1, "end": 3.55, "what": [f"change {whole}"]},
        {"start": 8.5, "end": 8.983, "what": ["appear r0c0,r0c1", "appear r1c0", "change r0c0"]},
        {"start": 22.0, "end": 22.6, "what": ["appear r3c3"]},
        {"start": 23.0, "end": 23.1, "what": []}]}, picture="events.png")
    found = turns.inside(tmp_path / "film.mp4", tmp_path / "out", 25.0)
    assert [(one["from_s"], one["to_s"], one["what"], one["where"]) for one in found["turns"]] == [
        (2.1, 3.55, ["change"], "the whole picture"), (8.5, 8.98, ["appear", "change"], "top left"), (22.0, 22.6, ["appear"], "bottom right")]
    assert found["turns"][1]["box"] == [0.0, 0.0, 0.5, 0.5] and found["turns"][2]["box"] == [0.75, 0.75, 0.25, 0.25]
    assert Path(found["strip"]).read_bytes() == b"picture" and [path.name for path in (tmp_path / "out").iterdir()] == ["turns.png"]


@pytest.mark.parametrize("broken", [lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("no engine")),
                                    lambda args, *a, **k: subprocess.CompletedProcess(args, 1, "not json", ""),
                                    lambda args, *a, **k: subprocess.CompletedProcess(args, 0, "{}", "")])
def test_a_film_is_measured_also_without_the_engine(tmp_path, monkeypatch, broken):
    monkeypatch.setattr(renderer, "run", broken)
    assert turns.inside(tmp_path / "a.mp4", tmp_path, 9.0)["turns"] == [] and turns.inside(tmp_path / "a.mp4", tmp_path, 9.0)["unread"]
    assert turns.left_empty(tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path, 9.0)["unread"]


def test_a_long_film_is_not_looked_through(tmp_path, monkeypatch):
    seen: list = []
    _engine(monkeypatch, {"windows": []}, seen)
    assert "longer than 120 s" in turns.inside(tmp_path / "a.mp4", tmp_path, 121.0)["unread"] and not seen


def test_near_empty_stretches_are_one_and_a_blink_is_none(tmp_path, monkeypatch):
    _engine(monkeypatch, {"missing_content": {"spans": [[8.1, 8.133], [8.2, 8.3], [11.13, 11.15], [20.4, 24.5]]}}, picture="worst.jpg")
    found = turns.left_empty(tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "out", 25.0)
    assert found["empty"] == [[8.1, 8.3], [20.4, 24.5]] and Path(found["sheet"]).name == "beside-the-example.jpg"


def _film(path: Path, cuts: list[float], seconds: float = 8.0) -> Path:
    grounds = [(240, 235, 230), (30, 40, 30), (200, 90, 40), (40, 60, 220)]
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30, (270, 480))
    for n in range(round(seconds * 30)):
        out.write(np.full((480, 270, 3), grounds[sum(n / 30 >= at for at in cuts)], np.uint8))
    out.release()
    return path


def test_a_remake_whose_cuts_come_late_is_told_so_and_gets_no_score(tmp_path):
    example = _film(tmp_path / "example.mp4", [2, 4, 6])
    same, late = (video_measure.compare_videos_parity(_film(tmp_path / f"{name}.mp4", cuts), example) for name, cuts in (("same", [2, 4, 6]), ("late", [3, 5, 7])))
    assert same["ok"] and not video_measure.parity_notes(same)
    assert not late["ok"] and [one["at_s"] for one in late["cuts_parity"]["missed"]] == [2, 4, 6] and late["cuts_parity"]["extra_s"] == [3, 5, 7]
    assert "The example cuts at 2.00 s and this film does not: the nearest is at 3.00 s." in video_measure.parity_notes(late)
    assert not {"score_10", "ssim_grid"} & (set(same) | set(late))


def test_a_cut_that_comes_two_frames_early_is_named(tmp_path):
    example = _film(tmp_path / "example.mp4", [2, 4, 6])
    near = video_measure.compare_videos_parity(_film(tmp_path / "near.mp4", [2, 3.9, 6]), example)
    assert near["ok"] and near["cuts_parity"]["off"] == [{"at_s": 4.0, "came_s": 3.9}]
    assert video_measure.parity_notes(near) == ["One cut comes at 3.90 s and not at 4.00 s. Keep that only when the sound of this film lands there."]


def test_a_shorter_remake_may_keep_the_proportions(tmp_path):
    example = _film(tmp_path / "example.mp4", [2, 4, 6])
    half = video_measure.compare_videos_parity(_film(tmp_path / "half.mp4", [1, 2, 3], 4.0), example)
    assert half["ok"] and half["cuts_parity"]["stretched_by"] == 0.5


def test_one_cut_answers_for_one_cut_only():
    assert video_measure._cuts_beside([2.0, 2.2], [2.1], 0.35) == ([2.2], [], [(2.0, 2.1)])
    assert video_measure._cuts_beside([2.0, 2.4], [1.7, 2.1], 0.35)[:2] == ([], [])   # the nearest partner of the first would leave the second alone


def test_empty_moments_are_a_place_to_look_at():
    note, = video_measure.parity_notes({"cuts_parity": {"missed": []}, "empty": [[0.6, 1.17], [1.8, 3.6]]})
    assert "0.60 to 1.17, 1.80 to 3.60 s" in note and "a part of the picture" in note and "missing, late or too small" in note and "wall" in note
    assert "late" not in video_measure.parity_notes({"empty": [[20.2, 25.0]]})[0]


def test_a_move_is_measured_and_a_wrong_box_is_refused(tmp_path, monkeypatch, only_keys):
    only_keys({})
    ws, _, _, _, args = _study(tmp_path, monkeypatch)
    before, asked = video_lab.measure_video_telemetry, {}
    monkeypatch.setattr(video_lab, "measure_video_telemetry", lambda path, **options: asked.update(options) or before(path, **options))
    args["payload"]["move"] = {"box": [0, 0.2, 1, 0.3], "from_s": 0.5, "to_s": 1.7}
    assert tools.call(ws, "account", args)["ok"] and asked["move"] == args["payload"]["move"]
    for wrong in ({"box": [0, 0.2, 1, 0.9], "from_s": 0, "to_s": 1}, {"box": [0, 0, 1, 1], "from_s": 2, "to_s": 1}, {"box": [0, 0, 1, 1]}, None):
        args["payload"]["move"] = wrong
        no = tools.call(ws, "account", args)
        assert not no["ok"] and no["errors"][0]["field"] == "payload.move"


def test_the_move_of_one_thing_has_its_start_and_its_ease(tmp_path, monkeypatch):
    _engine(monkeypatch, {"windows": []})
    out = cv2.VideoWriter(str(tmp_path / "move.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 30, (540, 960))
    for n in range(90):
        t = min(max((n / 30 - 0.5) / 0.6, 0), 1) - 1
        y = round(760 - 460 * (t * t * (2.70158 * t + 1.70158) + 1))
        frame = np.full((960, 540, 3), (30, 40, 30), np.uint8)
        cv2.rectangle(frame, (170, y), (370, y + 140), (80, 220, 250), -1)
        out.write(frame)
    out.release()
    told = video_lab.measure_video_telemetry(tmp_path / "move.mp4", transcribe=False, move={"box": [0.2, 0.2, 0.6, 0.8], "from_s": 0.2, "to_s": 1.6})["move"]
    move = next(one for one in told["moves"] if one["prop"] == "y")
    assert move["ease"].startswith("back.out") and abs(move["start_s"] - 0.5) < 0.1 and abs(move["duration_s"] - 0.6) < 0.1


@pytest.mark.parametrize("script, jumps", [
    ("el.textContent = String(Math.round(o.v));", True),
    ("const label = `0:${String(s).padStart(2, '0')}`; g.fillText(label, 10, 10);", True),
    ("el.textContent = n.toLocaleString('en-US');", True),
    ("g.fillText(Math.floor(n) + '%', 10, 10);", True),
    ("let n = Math.round(t); el.textContent = n;", True),
    ("const n = Math.floor(t);\ng.fillText(n + ' s', 10, 10);", True),
    ("const x = Math.round(t * 10); el.style.left = x + 'px'; el.textContent = 'Half price';", False),
    ("OpenClipsTimeline.digits(g, n.toLocaleString('en-US'), 10, 10); g.fillText('x', 0, 0);", False),
    ("el.style.filter = `blur(${v.toFixed(1)}px)`; el.textContent = 'Half price';", False),
    ("const hex = Math.round(v).toString(16).padStart(2, '0'); el.textContent = 'Half price';", False)])
def test_a_number_that_counts_needs_even_digits(script, jumps):
    page = "<div id='root' style='background:#111'></div><script>%s</script>"
    codes = [one["code"] for one in seam_gate.lint_html_scene(page % script)["issues"]]
    assert ("seam_number_jumps" in codes) is jumps
    assert "seam_number_jumps" not in [one["code"] for one in seam_gate.lint_html_scene("<style>b{font-variant-numeric:tabular-nums}</style>" + page % script)["issues"]]


def _ending(monkeypatch, *parts: tuple[float, float]):
    """The last six seconds of a film as (seconds, level) of a tone."""
    rate, sound = 8000, []
    for seconds, level in parts:
        sound.append(level * np.sin(2 * np.pi * 220 * np.arange(round(seconds * rate)) / rate))
    pcm = (np.concatenate(sound) * 32767).astype("<i2").tobytes()
    monkeypatch.setattr(audio, "_run_ffmpeg", lambda args, **kw: subprocess.CompletedProcess(args, 0, pcm, b""))


def test_music_that_stops_dead_is_told_from_music_that_ends(tmp_path, monkeypatch):
    _ending(monkeypatch, (5.2, 0.2), (0.8, 0.0))
    assert audio.how_it_ends(tmp_path / "a.mp4", 24.5) == {"silent_s": 0.8, "before_db": -17.0, "dead": True}
    _ending(monkeypatch, (4.0, 0.2), *((0.1, 0.2 * 0.7 ** n) for n in range(12)), (0.8, 0.0))
    assert not audio.how_it_ends(tmp_path / "a.mp4", 24.5)["dead"]
    _ending(monkeypatch, (4.0, 0.2), *((0.05, 0.2 * (1 - n / 20)) for n in range(20)), (1.0, 0.0))   # an even fade of one second, then silence
    assert not audio.how_it_ends(tmp_path / "a.mp4", 24.5)["dead"]
    _ending(monkeypatch, (6.0, 0.0))
    assert audio.how_it_ends(tmp_path / "a.mp4", 24.5) is None


@pytest.mark.parametrize("mix, told", [({"has_music": True}, True), ({"has_music": False, "has_voice": True}, False)])
def test_only_music_is_asked_to_end_well(tmp_path, monkeypatch, mix, told):
    ws = corekit.stage(tmp_path / "ws")
    film = ws.path("runs", "r_end", "out", "film.mp4")
    film.parent.mkdir(parents=True)
    _film(film, [2, 4, 6])
    monkeypatch.setattr(audio, "how_it_ends", lambda path, film_s: {"silent_s": 0.8, "before_db": -17.0, "dead": True})
    _, _, warnings, _ = video_verify.measure_output(ws, "r_end", {"id": "film", "file": "out/film.mp4", "size": "instagram/reel", "audio_mix": mix})
    assert any("stops dead 0.8 s before the picture ends" in one for one in warnings) is told
