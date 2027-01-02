"""`edit-video-file` (ADR-0017): the ordinary jobs on a video file, on this computer and for nothing. The films are made here: each frame
carries its own number in its picture, and the sound is a noise that repeats nowhere, so a lost frame and a late sound both show."""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from adapters import audio, edit_clip, given, host, network
from core import agent_tools, data, local_work
from core.workspace import Workspace
from tests import corekit

SLUG = "edit-video-file"
NOTHING = {"parts": None, "size": None, "quality": None, "with": None, "format": None, "width": None}
BITS = 10
HLG = ("-c:v", "libx265", "-x265-params", "log-level=error:keyint=30:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc", "-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", "-tag:v", "hvc1")
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p")


ROOT = Path(__file__).resolve().parents[1]


def run(*words, stdin: bytes | None = None) -> bytes:
    how = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, capture_output=True, **how).stdout


def numbered(count: int, size: tuple[int, int]) -> bytes:
    """Frames in grey, each with its number as ten dark or light fields across the middle."""
    wide, high = size
    out = np.full((count, high, wide), 110, np.uint8)
    for n in range(count):
        for bit in range(BITS):
            out[n, high // 4:3 * high // 4, bit * wide // BITS:(bit + 1) * wide // BITS] = 200 if n >> bit & 1 else 40
    return out.tobytes()


def film(path: Path, count: int = 90, size: tuple[int, int] = (320, 180), rate: float = 30, *, codec=X264, sound: tuple = (), seed: int = 1, late: float = 0.0, more: tuple = ()) -> Path:
    noise = ("-f", "lavfi", "-i", f"anoisesrc=r=48000:color=pink:amplitude=0.4:seed={seed}:d={count / rate}")
    has = sound is not None
    run("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{size[0]}x{size[1]}", "-r", rate, "-i", "-", *(("-itsoffset", late) if late else ()), *(noise if has else ()), "-map", "0:v", *(("-map", "1:a", "-c:a", "aac", "-b:a", "192k") if has else ()),
        *codec, *more, *(sound or ()), path, stdin=numbered(count, size))
    return path


def numbers(path: Path) -> list[int]:
    """The number that each frame of a film shows, as people see the film."""
    facts = given.measured(path)
    wide, high = facts["width"], facts["height"]
    raw = np.frombuffer(run("-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "gray", "-"), np.uint8).reshape(-1, high, wide)
    middle = raw[:, high // 2]
    fields = np.stack([middle[:, int((bit + 0.5) * wide / BITS)] for bit in range(BITS)], 1)
    return [int(sum(1 << bit for bit in range(BITS) if row[bit] > 118)) for row in fields]


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("edits")
    out = {"plain": film(folder / "plain.mp4", 120, more=("-g", "30", "-bf", "0")), "b-frames": film(folder / "b-frames.mp4", 120, codec=("-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-g", "60")),
           "mute": film(folder / "mute.mp4", 60, (180, 320), sound=None), "fast": film(folder / "fast.mp4", 120, (320, 180), 60, seed=7),
           "late": film(folder / "late.mp4", 90, late=0.4), "upright": film(folder / "upright.mp4", 48, (180, 320), 24, seed=3)}
    hdr = film(folder / "hdr.mov", 90, codec=HLG, seed=5)
    out["phone"] = folder / "phone.mov"   # it lies on its side, as phones write it
    run("-display_rotation", "90", "-i", hdr, "-c", "copy", "-tag:v", "hvc1", out["phone"])
    out["uneven"] = folder / "uneven.mov"   # and at the rate that the light allows
    run("-i", out["plain"], "-vf", "select='lt(n,40)+not(mod(n,3))'", "-fps_mode", "passthrough", *X264, "-c:a", "copy", out["uneven"])
    out["web"] = folder / "web.webm"
    run("-i", out["plain"], "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "2M", "-c:a", "libopus", out["web"])
    return out


def edit(film_: Path, folder: Path, do: str, **options) -> dict:
    options = {**NOTHING, "do": do, **{name: value for name, value in options.items() if name != "ending"}}
    taken = edit_clip.take(str(film_), options, {})
    folder.mkdir(exist_ok=True)
    return edit_clip.finish(str(film_), str(folder), options, taken["gives"][0])


# --- cutting -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, parts, shows", [
    ("plain", "0.5-1.5", range(15, 45)), ("plain", "0:01.01-0:02", range(30, 60)), ("b-frames", "0.7-2.05", range(21, 62)),
    ("plain", "0-0.5, 3-end", [*range(15), *range(90, 120)]), ("plain", "2-2.5, 0-0.5", [*range(60, 75), *range(15)]), ("late", "0.2-1.2", range(6, 36)),
    ("web", "1-2", range(30, 60)), ("uneven", "0.5-2", [n for n in range(15, 60) if n < 40 or n % 3 == 0]),
])
def test_a_cut_has_every_frame_that_was_asked_for_and_the_sound_in_its_place(films, tmp_path, name, parts, shows):
    out = edit(films[name], tmp_path / "x", "trim", parts=parts)
    assert numbers(Path(out["path"])) == list(shows)
    assert out["measured"]["off"] is None or abs(out["measured"]["off"]) < 0.01
    assert out["measured"]["sound"] and "exact frame" in out["said"][1] or out["measured"]["copied"]


def test_a_part_that_begins_where_the_film_can_be_begun_at_is_copied_as_it_is(films, tmp_path):
    out = edit(films["plain"], tmp_path / "x", "trim", parts="1-2")
    assert out["measured"]["copied"] and numbers(Path(out["path"])) == list(range(30, 60)) and "original's own" in out["said"][1]
    assert not edit(films["plain"], tmp_path / "x", "trim", parts="1.1-2")["measured"]["copied"]


def test_what_is_said_after_the_picture_has_ended_stays(films, tmp_path):
    """The sound of this one goes on for 0.4 seconds."""
    for parts, seconds in (("2-end", 1.4), ("1-end, 0-1", 3.4)):
        out = edit(films["late"], tmp_path / "x", "trim", parts=parts)
        sound = edit_clip._facts(Path(out["path"]))["sound"]
        assert sound["ends"] == pytest.approx(seconds, abs=0.05) and abs(out["measured"]["off"]) < 0.01
    assert numbers(Path(out["path"])) == [*range(30, 90), *range(30)]


def test_a_copy_that_comes_out_wrong_is_thrown_away_and_the_cut_is_written_anew(films, tmp_path, monkeypatch):
    real, tries = edit_clip._proved, []

    def proved(out, *args, **more):
        tries.append(out)
        if len(tries) == 1:
            raise RuntimeError("one frame too many")
        return real(out, *args, **more)
    monkeypatch.setattr(edit_clip, "_proved", proved)
    out = edit(films["plain"], tmp_path / "x", "trim", parts="1-2")
    assert not out["measured"]["copied"] and numbers(Path(out["path"])) == list(range(30, 60))


def test_a_phone_film_stays_upright_and_keeps_its_high_dynamic_range_in_a_cut(films, tmp_path):
    out = edit(films["phone"], tmp_path / "x", "trim", parts="0.5-1.5")
    now = given.measured(Path(out["path"]))
    assert (now["width"], now["height"], now["frames"], now["hdr"]) == (180, 320, 30, True) and out["ending"] == "mov"
    assert "bt2020" in audio._run_ffprobe(["-v", "error", "-show_entries", "stream=color_space", "-of", "csv=p=0", out["path"]]).stdout


@pytest.mark.parametrize("said, film_, found", [
    ("0:05-0:12", 60, [(5, 12)]), ("5-12.5", 60, [(5, 12.5)]), ("1:02:03 - 1:02:04.5", 9999, [(3723, 3724.5)]), ("0:30-end", 60, [(30, 60)]), ("30-", 60, [(30, 60)]), ("-10", 60, [(0, 10)]),
    ("7.5s to 9s", 60, [(7.5, 9)]), ("0–5, 10–60.3", 60, [(0, 5), (10, 60)]),
])
def test_the_times_of_a_part_are_read_as_people_write_them(said, film_, found):
    assert edit_clip._parts(said, film_) == [pytest.approx(one) for one in found]


@pytest.mark.parametrize("said, why", [("5", "is not a part"), ("a-b", "is not a part"), ("9-5", "ends before it begins"), ("70-80", "ends after the video"), ("5-90", "ends after the video"), (",", "no part"), ("-", "is not a part")])
def test_a_part_that_cannot_be_is_refused_with_how_to_write_it(said, why):
    with pytest.raises(given.Unusable, match=why) as no:
        edit_clip._parts(said, 60.0)
    assert ('"0:05-0:12"' in no.value.fix or "Write 5-end" in no.value.fix) and no.value.field == "parts"


# --- making it smaller ---------------------------------------------------------------------------------------------------

def test_a_size_is_kept_and_what_it_costs_the_picture_is_said(films, tmp_path):
    big = tmp_path / "big.mp4"
    run("-f", "lavfi", "-i", "mandelbrot=size=1280x720:rate=30", "-i", films["plain"], "-map", "0:v", "-map", "1:a", "-t", "4", *X264, "-c:a", "copy", big)
    assert big.stat().st_size > 1_500_000
    out = edit(big, tmp_path / "x", "compress", size="600 KB")
    now = out["measured"]
    assert 300_000 < Path(out["path"]).stat().st_size <= 600_000 and now["frames"] == 120 and now["sound"] and abs(now["off"]) < 0.03
    assert now["width"] < 1280 and "smaller than the original's 1280 x 720" in " ".join(out["said"])
    with pytest.raises(given.Unusable, match="do not fit in 20 KB") as no:
        edit(big, tmp_path / "x", "compress", size="20 KB")
    assert "Name at least" in no.value.fix


def test_a_video_that_fits_already_and_one_that_is_packed_well_are_not_made_worse(films, tmp_path):
    with pytest.raises(given.Unusable, match="already, which is under 50 MB"):
        edit(films["plain"], tmp_path / "x", "compress", size="50 MB")
    small = tmp_path / "small.mp4"
    run("-i", films["plain"], "-c:v", "libx264", "-crf", "45", "-preset", "slow", "-c:a", "aac", "-b:a", "24k", small)
    with pytest.raises(given.Unusable, match="packed well already"):
        edit(small, tmp_path / "x", "compress", quality="high")


def test_high_dynamic_range_becomes_ordinary_color_in_a_smaller_file(films, tmp_path):
    out = edit(films["phone"], tmp_path / "x", "compress", size="60 KB")
    now = given.measured(Path(out["path"]))
    assert not now["hdr"] and now["height"] > now["width"] and "ordinary colors" in " ".join(out["said"])


@pytest.mark.parametrize("said, count", [("10 MB", 10_000_000), ("10mb", 10_000_000), ("1.5GB", 1_500_000_000), ("500 KB", 500_000), ("8MiB", 8 << 20), ("25M", 25_000_000)])
def test_a_size_is_read_as_people_write_it(said, count):
    assert edit_clip._bytes(said) == count


def test_a_size_that_is_none_is_refused():
    with pytest.raises(given.Unusable, match="is no size"):
        edit_clip._bytes("small")


# --- joining ---------------------------------------------------------------------------------------------------------------

def test_clips_of_every_kind_become_one_film_with_each_sound_in_its_place(films, tmp_path):
    out = edit(films["plain"], tmp_path / "x", "join", **{"with": [str(films[name]) for name in ("mute", "fast", "late", "phone")]})
    now, told = out["measured"], " ".join(out["said"])
    assert (now["width"], now["height"], now["fps"]) == (320, 180, 60.0) and abs(now["off"]) < 0.01
    assert now["starts"] == [0.0, 4.0, 6.0, 8.0, 11.4] and now["frames"] == round((4 + 2 + 2 + 3.4 + 3) * 60)   # the sound of the late one goes on for 0.4 s
    assert "mute.mp4, phone.mov have another shape" in told and "mute.mp4 has no sound, so it is silent there" in told and "High dynamic range" in told
    seen = numbers(Path(out["path"]))
    assert seen[:240:2] == list(range(120)) and seen[360:480] == list(range(120)), "no frame of a clip is lost, and none comes early"


def test_the_shape_and_the_size_of_joined_clips(films, tmp_path):
    odd = film(tmp_path / "odd.mp4", 24, (1088, 1920), 24)   # as some models draw 9:16
    large = film(tmp_path / "large.mp4", 24, (2160, 3840), 24)
    both = edit(odd, tmp_path / "x", "join", **{"with": [str(films["upright"])]})["measured"]
    assert (both["width"], both["height"]) == (1080, 1920) and edit(odd, tmp_path / "x", "join", **{"with": [str(odd)]})["measured"]["width"] == 1088
    out = edit(large, tmp_path / "x", "join", **{"with": [str(films["upright"])]})
    assert (out["measured"]["width"], out["measured"]["height"]) == (1080, 1920) and "brought down to 1080" in " ".join(out["said"])


def test_a_clip_that_is_much_quieter_is_named(films, tmp_path):
    soft = tmp_path / "soft.mp4"
    run("-i", films["fast"], "-c:v", "copy", "-af", "volume=-18dB", "-c:a", "aac", soft)
    assert "soft.mp4 is much quieter than plain.mp4" in edit(films["plain"], tmp_path / "x", "join", **{"with": [str(soft)]})["warnings"][0]


def test_clips_without_any_sound_get_none(films, tmp_path):
    out = edit(films["mute"], tmp_path / "x", "join", **{"with": [str(films["mute"])]})
    assert out["measured"]["sound"] is False and numbers(Path(out["path"])) == [*range(60), *range(60)]


# --- the sound, and a GIF ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["plain", "late", "phone"])
@pytest.mark.parametrize("ending", ["mp3", "wav", "m4a"])
def test_the_sound_comes_out_whole_and_begins_with_the_film(films, tmp_path, name, ending):
    out = edit(films[name], tmp_path / "x", "extract-audio", format=ending)
    ends = edit_clip._facts(films[name])["sound"]["ends"]
    assert out["path"].endswith(ending) and out["measured"]["seconds"] == pytest.approx(ends, abs=0.08) and abs(out["measured"]["off"]) < 0.03


def test_surround_sound_becomes_two_channels_that_are_not_cut_off_at_the_top(films, tmp_path):
    loud = tmp_path / "loud.mp4"
    run("-i", films["plain"], "-f", "lavfi", "-i", "anoisesrc=r=48000:color=pink:amplitude=0.9:d=4", "-filter_complex", "[1:a]pan=5.1|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "384k", loud)
    for do in ("extract-audio", "compress"):
        out = edit(loud, tmp_path / "x", do, **({"quality": "small"} if do == "compress" else {}))
        raw = np.frombuffer(run("-i", out["path"], "-map", "0:a", "-f", "f32le", "-"), np.float32)
        assert 0.2 < np.abs(raw).max() < 1.15 and (np.abs(raw) > 1).mean() < 0.0005, do


def test_taking_the_sound_away_leaves_every_byte_of_the_picture(films, tmp_path):
    for name in ("phone", "web", "plain"):
        out = edit(films[name], tmp_path / "x", "remove-audio")
        packets = [run("-i", path, "-map", "0:v:0", "-c", "copy", "-f", "data", "-") for path in (films[name], out["path"])]
        assert packets[0] == packets[1] and not out["measured"]["sound"] and out["ending"] == films[name].suffix[1:]
        assert given.measured(Path(out["path"]))["turned"] == given.measured(films[name])["turned"]


def test_a_gif_of_a_whole_film_needs_no_parts(films, tmp_path):
    out = edit(films["plain"], tmp_path / "x", "gif", width="120")
    assert out["measured"]["seconds"] == pytest.approx(4.0, abs=0.15) and out["path"].endswith(".gif")


def test_a_gif_has_the_length_of_its_part_and_fits_in_a_size(films, tmp_path):
    out = edit(films["plain"], tmp_path / "x", "gif", parts="1-3", width="200")
    assert out["measured"]["width"] == 200 and out["measured"]["seconds"] == pytest.approx(2.0, abs=0.1) and Path(out["path"]).read_bytes()[:3] == b"GIF"
    whole = Path(out["path"]).stat().st_size
    less = edit(films["plain"], tmp_path / "x", "gif", parts="1-3", width="200", size=f"{whole // 1500} KB")
    assert Path(less["path"]).stat().st_size <= whole // 1500 * 1000 and less["measured"]["seconds"] == pytest.approx(2.0, abs=0.15)


# --- what is refused, and what is never handed over ---------------------------------------------------------------------------

@pytest.mark.parametrize("name, do, options, why", [
    ("mute", "extract-audio", {}, "no sound"), ("mute", "remove-audio", {}, "no sound already"), ("plain", "trim", {}, "needs the parts"), ("plain", "join", {}, "needs the clips"),
    ("plain", "trim", {"parts": "0-end"}, "whole video"), ("plain", "trim", {"parts": "0-1", "size": "1 MB"}, "does not belong"), ("plain", "compress", {"size": "20 KB", "quality": "high"}, "not to both"),
    ("plain", "gif", {"width": "9"}, "from 64 to 1920"),
])
def test_a_wish_that_cannot_be_is_refused_with_what_to_do(films, tmp_path, name, do, options, why):
    with pytest.raises(given.Unusable, match=why) as no:
        edit(films[name], tmp_path / "x", do, **options)
    assert no.value.fix


def test_a_file_that_is_not_right_is_never_handed_over(films, tmp_path):
    facts = edit_clip._facts(films["plain"])
    fine = {"frames": 120, "seconds": 4.0, "sound": True}
    assert edit_clip._proved(films["plain"], facts, **fine)["frames"] == 120
    for wrong, said in (({"frames": 119}, "120 frames in place of 119"), ({"seconds": 4.5}, "4.00 s in place of 4.50"), ({"sound": False}, "sound where none belongs"), ({"side": 90}, "320 x 180 pixels in place of 160 x 90"),
                        ({"times": [n / 30 + (0.2 if n > 60 else 0) for n in range(120)]}, "from its place")):
        with pytest.raises(RuntimeError, match=said):
            edit_clip._proved(films["plain"], facts, **{**fine, **wrong})
    moved = tmp_path / "moved.mp4"
    run("-i", films["plain"], "-itsoffset", "0.12", "-i", films["plain"], "-map", "0:v", "-map", "1:a", "-c", "copy", moved)
    with pytest.raises(RuntimeError, match="the sound stands"):
        edit_clip._in_step(films["plain"], moved, [(0.0, 0.0, 4.0)])


# --- the command -------------------------------------------------------------------------------------------------------------

@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, films):
    only_keys({})
    monkeypatch.setattr(network, "request", lambda *a, **k: pytest.fail("a free tool opened the network"))
    ws, home = corekit.stage(tmp_path / "ws"), tmp_path / "home"
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    home.mkdir()
    (home / "clip.mp4").write_bytes(films["plain"].read_bytes())
    return lambda **args: agent_tools.call(ws, SLUG, {"input": str(home / "clip.mp4"), **args}, wait_s=60.0), home, ws


def test_the_command_gives_the_file_and_touches_no_other(desk, monkeypatch):
    call, home, ws = desk
    before = (home / "clip.mp4").read_bytes()
    monkeypatch.setattr(agent_tools._Use, "_bytes", lambda *_: pytest.fail("the whole film was read into memory"))
    out = call(do="trim", parts="1-2")
    assert out["state"] == "done" and agent_tools.code(out) == 0 and out["files"] == [str(home / "clip-cut.mp4")] and numbers(home / "clip-cut.mp4") == list(range(30, 60)), out
    assert "cost nothing, and no file left this computer" in out["did"] and (home / "clip.mp4").read_bytes() == before
    assert call(do="trim", parts="1-2")["files"] == [str(home / "clip-cut.mp4")] and call(do="trim", parts="1-3")["files"] == [str(home / "clip-cut-2.mp4")]
    (home / "clip-cut.mp4").write_bytes(b"mine")
    assert call(do="trim", parts="1-2")["files"] == [str(home / "clip-cut-3.mp4")] and (home / "clip-cut.mp4").read_bytes() == b"mine"
    assert not list(ws.root.rglob("made*")), "nothing of it stays in the Workspace"


@pytest.mark.parametrize("wanted", [["0-1", "1-2", "2-3", "0-2", "1-3"], ["0-2"] * 5])
def test_calls_for_one_film_at_the_same_time_all_get_their_file(tmp_path, films, wanted):
    """An agent cuts one film in several calls at once, each a process of its own. Each call clears only what it made, also when all ask for the same."""
    (tmp_path / "clip.mp4").write_bytes(films["plain"].read_bytes())
    calls = [subprocess.Popen([sys.executable, "-m", "core.cli", "--workspace", str(tmp_path / "ws"), "edit-video-file", "--input", str(tmp_path / "clip.mp4"), "--do", "trim", "--parts", parts,
                               "--output", str(tmp_path / f"part-{n}-{parts}.mp4")], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for n, parts in enumerate(wanted)]
    for n, (parts, one) in enumerate(zip(wanted, calls)):
        out, _ = one.communicate(timeout=120)
        assert one.returncode == 0, out[-1500:]
        a, b = (int(n) * 30 for n in parts.split("-"))
        assert numbers(tmp_path / f"part-{n}-{parts}.mp4") == list(range(a, b))


def test_no_call_clears_the_folder_while_another_reads_from_it(tmp_path):
    ws = Workspace(tmp_path, host.Local(tmp_path))
    here = ws.path("agent-tools/u_0123456789abcdef", local_work.FOLDER)
    here.mkdir(parents=True)
    (here / "a.todo.json").write_text("{}"), (here / "a.json").write_text("{}")
    clearing = threading.Thread(target=local_work.forget, args=(ws, "agent-tools/u_0123456789abcdef"))
    with local_work._kept(ws, "agent-tools/u_0123456789abcdef"):
        clearing.start()
        clearing.join(0.4)
        assert (here / "a.json").is_file()
    clearing.join(5)
    assert not here.exists()


def test_a_folder_that_stays_in_use_is_left_alone(tmp_path, monkeypatch):
    ws = Workspace(tmp_path, host.Local(tmp_path))
    here = ws.path("agent-tools/u_0123456789abcdef", local_work.FOLDER)
    here.mkdir(parents=True)
    (here / "a.todo.json").write_text("{}"), (here / "a.json").write_text("{}")
    lease = ws.host.lease
    monkeypatch.setattr(ws.host, "lease", lambda name, seconds, wait=None: None if name.endswith(f"/{local_work.FOLDER}") else lease(name, seconds, wait))
    local_work.forget(ws, "agent-tools/u_0123456789abcdef")
    assert (here / "a.json").is_file()


def test_a_call_whose_folder_was_cleared_does_its_work_once_more(tmp_path, monkeypatch):
    ws, scope, begun = Workspace(tmp_path, host.Local(tmp_path)), "agent-tools/u_0123456789abcdef", []

    def work(name):
        begun.append(name)
        if len(begun) == 1:   # another call of this use ends just now and clears everything
            shutil.rmtree(ws.path(scope, local_work.FOLDER))
        else:
            local_work.run(ws, scope, local_work.of(name)[1], lambda _: SimpleNamespace(take=lambda blob: {"n": len(blob)}))

    monkeypatch.setattr(ws.host, "spawn", work)
    module = SimpleNamespace(take=None)
    assert local_work.done(ws, scope, "trim", module, "take", [b"film"], time.monotonic() + 20) == {"n": 4} and len(begun) == 2


def test_the_name_that_is_asked_for_decides_the_file_and_the_original_is_never_replaced(desk):
    call, home, _ = desk
    out = call(do="extract-audio", format="wav", output=str(home / "voice.wav"))
    assert out["files"] == [str(home / "voice.wav")] and (home / "voice.wav").read_bytes()[:4] == b"RIFF"
    assert call(do="extract-audio", output=str(home / "same.m4a"))["files"] == [str(home / "same.m4a")] and call(do="remove-audio", output=str(home / "still.mov"))["state"] == "done"
    assert call(do="trim", parts="0-1", output=str(home / "part.mov"))["files"] == [str(home / "part.mov")] and given.measured(home / "part.mov")["frames"] == 30
    for name, field in (("clip.mp4", "output"), ("x.gif", "output")):
        no = call(do="trim", parts="0-1", output=str(home / name))
        assert agent_tools.code(no) == 1 and no["errors"][0]["field"] == field and "nothing was made" in no["did"]


def test_clips_to_join_are_named_with_commas_between(desk, films):
    call, home, _ = desk
    (home / "second.mp4").write_bytes(films["fast"].read_bytes())
    out = call(do="join", **{"with": f"{home / 'second.mp4'}, {home / 'clip.mp4'}"})
    assert out["state"] == "done" and out["measured"]["starts"] == [0.0, 4.0, 6.0]
    assert "is a file on this computer" in call(do="join", **{"with": "gone.mp4"})["errors"][0]["rule"]


def test_a_film_that_changed_since_is_another_film(desk, films):
    call, home, _ = desk
    first = call(do="extract-audio")
    (home / "clip.mp4").write_bytes(films["fast"].read_bytes())
    assert call(do="extract-audio")["measured"]["seconds"] < first["measured"]["seconds"]


def test_the_skill_says_that_it_is_free_and_which_tool_takes_the_other_jobs():
    tool = data.agent_tool(SLUG)
    assert agent_tools.is_free(tool) and agent_tools.paid_way(tool) is None and set(tool["options"][0]["allowed"]) == set(edit_clip.JOBS) == set(edit_clip.TAKES)
    assert any("resize-video-for-every-format" in one["use"] for one in tool["not_for"])
    names = {one["name"] for one in tool["options"]}
    assert set().union(*edit_clip.TAKES.values()) | {"do", "output"} == names


def test_ffmpeg_is_fetched_when_the_computer_has_none(desk, monkeypatch):
    call, _, _ = desk
    monkeypatch.setattr(audio, "resolve_media_binary", lambda name: None)
    monkeypatch.setattr(audio, "ensure_local_media_tools", lambda: {"ok": False, "error": "no build", "fix": "Install ffmpeg yourself."})
    out = call(do="extract-audio")
    assert agent_tools.code(out) == 1 and "needs ffmpeg" in out["errors"][0]["rule"] and out["errors"][0]["fix"] == "Install ffmpeg yourself."
    asked = []
    monkeypatch.setattr(audio, "ensure_local_media_tools", lambda: asked.append(1) or {"ok": True})
    assert call(do="extract-audio")["state"] == "done" and asked
