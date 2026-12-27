"""How a clip is measured before anything is done to it (`adapters/given.py`): by the times of its shown frames, and not
by what the file counts. The clips here are the ones on which counting goes wrong."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from adapters import given

PICTURE = ("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30")
SOUND = ("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000")
H264 = ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")


def run(*words) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, stdin=subprocess.DEVNULL, capture_output=True)


@pytest.fixture(scope="module")
def clips(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("clips")
    out = {name: folder / f"{name}.mp4" for name in ("plain", "trimmed", "late", "gap", "narrow", "narrow-turned", "deep", "large")}
    out["uneven"] = folder / "uneven.webm"
    run(*PICTURE, *SOUND, "-t", "6", "-g", "60", *H264, out["plain"])
    run("-ss", "1.7", "-i", out["plain"], "-c", "copy", out["trimmed"])
    run("-itsoffset", "0.5", *PICTURE, *SOUND, "-t", "4", *H264, out["late"])
    run(*PICTURE, *SOUND, "-t", "70", "-vf", "select='not(between(t,40,41))'", "-fps_mode", "passthrough", "-preset", "ultrafast", *H264, out["gap"])
    run(*PICTURE, *SOUND, "-t", "6", "-vf", "select='lt(n,60)+not(mod(n,4))'", "-fps_mode", "passthrough", "-c:v", "libvpx", "-deadline",
        "realtime", "-c:a", "libopus", out["uneven"])
    run("-f", "lavfi", "-i", "testsrc2=size=720x576:rate=25", "-t", "1", "-vf", "setsar=64/45", *H264, out["narrow"])
    run("-display_rotation", "90", "-i", out["narrow"], "-c", "copy", out["narrow-turned"])
    run(*PICTURE, "-t", "1", "-c:v", "libx265", "-x265-params", "log-level=error", "-pix_fmt", "yuv420p10le", out["deep"])
    run("-f", "lavfi", "-i", "color=gray:size=1280x720:rate=5", "-t", "1", *H264, out["large"])
    return out


def test_frames_that_a_cut_hides_are_not_counted(clips):
    seen = given.measured(clips["trimmed"])
    assert (seen["frames"], seen["seconds"], seen["fps"], seen["steady"]) == (129, 4.3, 30.0, True)   # the file holds 180


def test_an_uneven_clip_is_as_long_as_it_plays(clips):
    seen = given.measured(clips["uneven"])
    assert seen["frames"] == 90 and seen["seconds"] == pytest.approx(6.0, abs=0.15) and not seen["steady"]   # not 90 / 30


def test_a_late_picture_and_a_gap_are_not_steady(clips):
    late, gap = given.measured(clips["late"]), given.measured(clips["gap"])
    assert not late["steady"] and late["seconds"] == pytest.approx(3.5, abs=0.05)
    assert not gap["steady"] and gap["seconds"] == pytest.approx(70, abs=0.05)
    assert given.measured(clips["plain"])["steady"]


def test_pixels_that_are_not_square_are_measured_as_they_are_seen(clips):
    seen, turned = given.measured(clips["narrow"]), given.measured(clips["narrow-turned"])
    assert (seen["width"], seen["height"], seen["stored"]) == (1024, 576, {"width": 720, "height": 576})
    assert (turned["width"], turned["height"]) == (576, 1024)


def test_the_colours_of_a_clip_that_names_none_are_the_ones_a_player_takes(clips):
    assert given.measured(clips["plain"])["matrix"] == "smpte170m" and given.measured(clips["large"])["matrix"] == "bt709"
    assert given.measured(clips["deep"])["frames"] == 30
