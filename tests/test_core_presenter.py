"""A presenter who says an episode in parts (#46). Each part is cut to its words and the cuts are
joined into one picture and one voice; the chapters run on that joined track, the presenter may
fill the frame or leave it, a beat may mount a scene file, and the last chapter's page raises the
end sheet. Only the real join starts ffmpeg; no test reaches a provider or a renderer."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import wave

import pytest

from adapters import video_engine
from core import chapters, frames, presenter
from core.answer import Refused
from tests.test_v2_longform import _setup_youtube_account

RUN = "r_pres0001"
SCENE = ('<template><div id="root" data-composition-id="how-ui" data-width="1920" data-height="1080">'
         '<img src="media/shot.png" alt="" /></div></template>')
PARTS = {   # id: (seconds, the words said, the transcript)
    "p1": (6.0, "Send one link.", [("Send", 0.40, 0.62), ("one", 0.66, 0.80), ("link.", 0.84, 1.10), ("Send", 1.60, 1.80)]),
    "p2": (6.0, "The Director does the rest.", [("The", 0.30, 0.42), ("Direct", 0.46, 0.70), ("or", 0.70, 0.82),
                                                 ("does", 0.86, 1.02), ("the", 1.06, 1.14), ("rest.", 1.18, 1.50)]),
    "p3": (4.0, "Try it today.", [("Try", 0.20, 0.40), ("it", 0.44, 0.52), ("today.", 0.56, 3.90)]),
}


def words(pid: str) -> list[dict]:
    return [{"word": w, "start": s, "end": e} for w, s, e in PARTS[pid][2]]


@pytest.mark.parametrize("heard, says, seconds, cut", [
    (words("p1"), "Send one link.", 6.0, (0.32, 1.32)),   # the retake of its end is left out
    (words("p2"), "The Director does the rest.", 6.0, (0.22, 1.72)),   # a word heard in two pieces counts once
    (words("p3"), "Try it today.", 4.0, (0.12, 4.0)),   # never past the end of the clip
    (words("p2"), None, 6.0, (0.22, 1.72)),   # with no line, after the last word heard
    ([], "Send one link.", 6.0, (0.0, 6.0)),   # with no words, the whole clip
])
def test_a_part_is_cut_just_before_its_first_word_and_just_after_its_line(heard, says, seconds, cut):
    assert presenter.cut(heard, says, seconds) == cut


def test_the_words_heard_are_spelled_as_the_line_when_the_take_says_it():
    said = presenter.spelled(words("p2"), "The Director does the rest.")
    assert [w["word"] for w in said] == ["The", "Director", "does", "the", "rest."]   # one word again, as the captions show it
    assert (said[1]["start"], said[1]["end"]) == (0.46, 0.82)
    assert [w["word"] for w in presenter.spelled(words("p1"), "Send one link.")] == ["Send", "one", "link.", "Send"]   # the retake as heard
    assert presenter.spelled(words("p2"), "The Directors do the rest.") == words("p2")   # a take that strays keeps its words
    assert presenter.spelled(words("p2"), None) == words("p2")


@pytest.mark.parametrize("heard, says, shown", [
    ([("And", 0.1, 0.2), ("know-how", 0.3, 0.7), ("I", 0.8, 0.9), ("mean", 0.9, 1.1)], "And know how, I mean:",
     [("And", 0.1, 0.2), ("know how,", 0.3, 0.7), ("I", 0.8, 0.9), ("mean:", 0.9, 1.1)]),   # two words run together, as the line has them
    ([("light", 0.1, 0.4), ("color", 0.5, 0.9), ("camera", 1.0, 1.4)], "light, colour, camera.",
     [("light,", 0.1, 0.4), ("color,", 0.5, 0.9), ("camera.", 1.0, 1.4)]),   # a word spelled otherwise keeps its spelling and the line's stop
    ([("light", 0.1, 0.4), ("color", 0.5, 0.9)], "light, colour.", [("light,", 0.1, 0.4), ("color.", 0.5, 0.9)]),   # also as the last word
])
def test_a_take_that_says_its_line_is_shown_with_the_lines_stops(heard, says, shown):
    said = presenter.spelled([{"word": w, "start": s, "end": e} for w, s, e in heard], says)
    assert [(w["word"], w["start"], w["end"]) for w in said] == shown


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_takes_are_cut_on_whole_frames_so_the_picture_and_the_voice_stay_together(tmp_path):
    takes = []
    for i, (size, rate) in enumerate([("320x180", 30), ("640x360", 25), ("320x180", 30)]):   # each like the first one
        take = tmp_path / f"take{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(take)],
                       check=True, capture_output=True, stdin=subprocess.DEVNULL)
        takes.append((take, 0.51, 1.49 + i / 100))

    made = video_engine.join_takes(takes, tmp_path / "edit" / "joined.mp4", tmp_path / "edit" / "joined.wav")

    assert made["cuts"] == [(0.5, 1.5), (0.5, 1.5), (0.5, 1.5333333333333334)], "widened to the frames of 30 per second"
    picture = video_engine.probe_video(tmp_path / "edit" / "joined.mp4")
    assert (picture["width"], picture["height"], picture["fps"], picture["has_audio"]) == (320, 180, 30.0, False)
    assert picture["duration_s"] == made["duration_s"] == 3.033, "91 frames"
    with wave.open(str(tmp_path / "edit" / "joined.wav")) as voice:
        assert (voice.getframerate(), voice.getnchannels(), voice.getnframes()) == (48000, 1, 91 * 1600), "to the sample"


def staged(tmp_path, *, transcripts=("p1", "p2", "p3")) -> tuple:
    """An account, a run whose three parts and their transcripts are made, and the plan that names them."""
    ws, acc, board = _setup_youtube_account(tmp_path)
    raw = ws.path("runs", RUN, "raw")
    raw.mkdir(parents=True)
    rows = {}
    for n, (pid, (seconds, _, _)) in enumerate(PARTS.items(), 1):
        (raw / f"{pid}.mp4").write_bytes(f"clip {pid}".encode())
        rows[pid] = {"job": "video", "file": f"raw/{pid}.mp4", "seconds": seconds, "sha256": f"{n}" * 64}
        if pid in transcripts:
            (raw / f"{pid}.json").write_text(json.dumps({"words": words(pid)}))
            rows[f"r{n}"] = {"job": "speech", "file": f"raw/{pid}.json"}
    (raw / "shot.png").write_bytes(b"a picture")
    (raw / "broll.mp4").write_bytes(b"footage")
    (raw / "logo.png").write_bytes(b"a logo")
    ws.path("runs", RUN, "scenes").mkdir()
    ws.path("runs", RUN, "scenes", "how-ui.html").write_text(SCENE)
    plan = {
        "version": 1, "kind": "video", "format": "long-episode", "board": board, "sizes": ["youtube/video-1080p"],
        "items": [*({"id": pid, "job": "video", "seconds": int(s), "says": line} for pid, (s, line, _) in PARTS.items()),
                  *({"id": f"r{n}", "job": "speech", "ref": pid} for n, pid in enumerate(PARTS, 1))],
        "edit": {
            "presenter": {"parts": list(PARTS), "layout": "avatar-right"},
            "captions_enabled": True,
            "chapters": [
                {"id": "hook", "title": "One link", "parts": ["p1"], "opener": False,
                 "beats": [{"id": "late", "device": "title", "start": 0.2, "end": 1.6, "headline": "One link"}]},
                {"id": "how", "title": "How it works", "parts": ["p2", "p3"], "opener": False,
                 "framing": [{"start": 0.0, "end": 1.4, "presenter": "full"}],
                 "visuals": [{"id": "broll", "source": "raw/broll.mp4", "kind": "video", "start": 4.0, "end": 5.0,
                              "in_s": 2.5, "framing": "split"}],
                 "beats": [{"id": "how-ui", "device": "scene", "scene": "scenes/how-ui.html", "media": ["raw/shot.png"],
                            "start": 1.5, "end": 4.0}]},
            ],
            "end_card": {"sheet": True, "headline": "Make your first film", "cta": "Start free", "url": "openclips.ai", "logo_file": "raw/logo.png"},
        },
    }
    return ws, acc, plan, rows


@pytest.fixture
def joins(monkeypatch) -> list:
    """Each join of takes, as (file, start, end) of each take; the joined files are made up."""
    calls = []

    def join(takes, out_mp4, out_wav):
        calls.append([(path.name, start, end) for path, start, end in takes])
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(b"the joined picture")
        out_wav.write_bytes(b"the joined voice")
        return {"cuts": [(start, end) for _, start, end in takes]}   # as if each cut fell on a whole frame
    monkeypatch.setattr(video_engine, "join_takes", join)
    return calls


def test_the_parts_are_joined_once_and_the_chapters_start_where_their_parts_start(tmp_path, joins):
    ws, _, plan, rows = staged(tmp_path)

    out, warnings, written = presenter.prepare(ws, RUN, plan, rows)

    assert joins == [[("p1.mp4", 0.32, 1.32), ("p2.mp4", 0.22, 1.72), ("p3.mp4", 0.12, 4.0)]] and warnings == []
    edit = f"runs/{RUN}/edit"
    assert written == [f"{edit}/presenter.mp4", f"{edit}/presenter.wav", f"{edit}/presenter.json"]
    record = ws.read_json(ws.path(edit, "presenter.json"))
    assert record["seconds"] == 6.38
    assert [(p["id"], p["start"], p["end"]) for p in record["parts"]] == [("p1", 0.0, 1.0), ("p2", 1.0, 2.5), ("p3", 2.5, 6.38)]
    assert [(w["word"], w["start"]) for w in record["words"]][:4] == [("Send", 0.08), ("one", 0.34), ("link.", 0.52), ("The", 1.08)]
    assert "Send" not in [w["word"] for w in record["words"]][3:], "the retake after the line is cut away"

    assert out["edit"]["presenter"] == {"layout": "avatar-right", "source": f"{edit}/presenter.mp4", "sha256": record["picture_sha256"]}
    assert out["edit"]["audio"] == {"voice_file": f"{edit}/presenter.wav", "speech_file": f"{edit}/presenter.json"}
    hook, how = out["edit"]["chapters"]
    assert (hook["presenter"]["offset_s"], hook["talk_s"]) == (0.0, 1.0)
    assert (how["presenter"]["offset_s"], how["talk_s"]) == (1.0, 5.38)
    assert plan["edit"]["presenter"]["parts"] == list(PARTS), "the plan given is left as it was"

    assert presenter.prepare(ws, RUN, plan, rows)[2] == [] and len(joins) == 1, "the same parts are not joined twice"
    rows["p2"] = {**rows["p2"], "sha256": "f" * 64}
    assert presenter.prepare(ws, RUN, plan, rows)[2] == written and len(joins) == 2, "a part made again is joined again"


def test_three_chapters_and_six_presenter_parts_compile_with_exact_lengths_and_offsets(tmp_path, joins):
    """Acceptance criterion 1 (#46): 3 chapters across 6 presenter parts compile so each chapter
    lasts as long as its cut parts and its presenter offset equals its start in the joined track."""
    ws, acc, board = _setup_youtube_account(tmp_path)
    raw = ws.path("runs", RUN, "raw")
    raw.mkdir(parents=True)
    six = [
        ("p1", 6.0, "First line.", [("First", 0.50, 1.20), ("line.", 1.30, 5.20)]),          # cut (0.42, 5.42) -> 5.0 s
        ("p2", 6.0, "Second line.", [("Second", 0.30, 1.00), ("line.", 1.10, 5.50)]),        # cut (0.22, 5.72) -> 5.5 s
        ("p3", 8.0, "Third line.", [("Third", 0.40, 2.00), ("line.", 2.20, 6.10)]),          # cut (0.32, 6.32) -> 6.0 s
        ("p4", 8.0, "Fourth line.", [("Fourth", 0.50, 2.00), ("line.", 2.10, 6.70)]),        # cut (0.42, 6.92) -> 6.5 s
        ("p5", 8.0, "Fifth line.", [("Fifth", 0.20, 2.00), ("line.", 2.20, 7.00)]),          # cut (0.12, 7.22) -> 7.1 s
        ("p6", 6.0, "Sixth line.", [("Sixth", 0.30, 1.50), ("line.", 1.60, 4.70)]),          # cut (0.22, 4.92) -> 4.7 s
    ]
    rows = {}
    for idx, (pid, sec, _, wlist) in enumerate(six, 1):
        (raw / f"{pid}.mp4").write_bytes(f"clip {pid}".encode())
        rows[pid] = {"job": "video", "file": f"raw/{pid}.mp4", "seconds": sec, "sha256": f"{idx}" * 64}
        (raw / f"{pid}.json").write_text(json.dumps({"words": [{"word": w, "start": s, "end": e} for w, s, e in wlist]}))
        rows[f"r{idx}"] = {"job": "speech", "file": f"raw/{pid}.json"}

    plan = {
        "version": 1, "kind": "video", "format": "long-episode", "board": board, "sizes": ["youtube/video-1080p"],
        "items": [
            *({"id": pid, "job": "video", "seconds": int(sec), "says": line} for pid, sec, line, _ in six),
            *({"id": f"r{idx}", "job": "speech", "ref": pid} for idx, (pid, *_) in enumerate(six, 1)),
        ],
        "edit": {
            "presenter": {"parts": [p[0] for p in six], "layout": "avatar-right"},
            "chapters": [
                {"id": "intro", "title": "Intro", "parts": ["p1", "p2"], "opener": False},
                {"id": "walkthrough", "title": "Walkthrough", "parts": ["p3", "p4"], "opener": False},
                {"id": "wrap", "title": "Wrap up", "parts": ["p5", "p6"], "opener": False},
            ],
            "end_card": {"headline": "Start now", "cta": "Try free", "url": "openclips.ai", "duration_s": 4.0},
        },
    }

    prepared, warnings, _ = presenter.prepare(ws, RUN, plan, rows)
    assert warnings == []
    ep = chapters.compile_episode(ws, RUN, plan=prepared, manifest_rows={}, account=acc, size_record=frames.size("youtube/video-1080p"))

    ch1, ch2, ch3 = ep["chapters"]
    assert [(c["start_s"], c["duration_s"]) for c in ep["chapters"]] == [(0.0, 10.5), (10.5, 12.5), (23.0, 15.8)]
    assert ch1["timeline"]["presenter"].get("offset_s", 0.0) == 0.0
    assert ch2["timeline"]["presenter"]["offset_s"] == 10.5
    assert ch3["timeline"]["presenter"]["offset_s"] == 23.0
    assert ch1["timeline"]["tracks"]["end_card"]["enabled"] is False
    assert ch2["timeline"]["tracks"]["end_card"]["enabled"] is False
    assert ch3["timeline"]["tracks"]["end_card"]["enabled"] is True and ch3["timeline"]["tracks"]["end_card"]["start"] == 11.8


def test_full_span_over_15s_or_over_60_percent_emits_pacing_warnings(tmp_path, joins):
    """Acceptance criterion 4 (#46): a `full` span counts in the pacing audit and warns over 15 s or 60%."""
    ws, acc, board = _setup_youtube_account(tmp_path)
    raw = ws.path("runs", RUN, "raw")
    raw.mkdir(parents=True)
    (raw / "p1.mp4").write_bytes(b"clip1")
    (raw / "p2.mp4").write_bytes(b"clip2")
    (raw / "p1.json").write_text(json.dumps({"words": [{"word": "Long", "start": 0.08, "end": 19.78}]}))
    (raw / "p2.json").write_text(json.dumps({"words": [{"word": "Short", "start": 0.08, "end": 9.78}]}))
    rows = {
        "p1": {"job": "video", "file": "raw/p1.mp4", "seconds": 20.0, "sha256": "1" * 64},
        "p2": {"job": "video", "file": "raw/p2.mp4", "seconds": 10.0, "sha256": "2" * 64},
        "r1": {"job": "speech", "file": "raw/p1.json"},
        "r2": {"job": "speech", "file": "raw/p2.json"},
    }
    plan = {
        "version": 1, "kind": "video", "format": "long-episode", "board": board, "sizes": ["youtube/video-1080p"],
        "items": [
            {"id": "p1", "job": "video", "seconds": 20, "says": "Long"},
            {"id": "p2", "job": "video", "seconds": 10, "says": "Short"},
            {"id": "r1", "job": "speech", "ref": "p1"},
            {"id": "r2", "job": "speech", "ref": "p2"},
        ],
        "edit": {
            "presenter": {"parts": ["p1", "p2"], "layout": "avatar-right"},
            "chapters": [
                {"id": "ch1", "title": "One", "parts": ["p1"], "opener": False,
                 "framing": [{"start": 0.0, "end": 19.0, "presenter": "full"}]},
                {"id": "ch2", "title": "Two", "parts": ["p2"], "opener": False},
            ],
        },
    }
    prepared = presenter.prepare(ws, RUN, plan, rows)[0]
    ep = chapters.compile_episode(ws, RUN, plan=prepared, manifest_rows={}, account=acc, size_record=frames.size("youtube/video-1080p"))
    audit = ep["pacing_audit"]
    assert audit["max_full_run_s"] == 19.0
    assert audit["full_share"] == round(19.0 / 30.0, 4)
    assert any("15.0s ceiling" in w for w in audit["warnings"])
    assert any("60% ceiling" in w for w in audit["warnings"])


def test_a_part_with_no_transcript_is_joined_whole_and_said_so(tmp_path, joins):
    ws, _, plan, rows = staged(tmp_path, transcripts=("p1", "p2"))

    _, warnings, _ = presenter.prepare(ws, RUN, plan, rows)

    assert joins[0][2] == ("p3.mp4", 0.0, 4.0)
    assert warnings == ["`p3` has no transcript, so it is joined whole: add a `speech` item with `ref: p3` to cut it to its words."]


@pytest.mark.parametrize("change, field", [
    (lambda plan, rows: rows.pop("p2"), "edit.presenter.parts"),   # a part that is not made yet
    (lambda plan, rows: plan["edit"]["chapters"][0].update(parts=["p2"]), "edit.chapters"),   # out of order
    (lambda plan, rows: plan["edit"]["chapters"][1].pop("parts"), "edit.chapters"),   # a chapter with no parts
])
def test_parts_that_are_not_made_or_chapters_that_do_not_follow_them_are_refused(tmp_path, joins, change, field):
    ws, _, plan, rows = staged(tmp_path)
    change(plan, rows)

    with pytest.raises(Refused) as refused:
        presenter.prepare(ws, RUN, plan, rows)

    assert [e["field"] for e in refused.value.errors] == [field] and joins == []


def episode(ws, acc, plan) -> dict:
    return chapters.compile_episode(ws, RUN, plan=plan, manifest_rows={}, account=acc, size_record=frames.size("youtube/video-1080p"))


def test_the_episode_runs_on_the_presenter_track(tmp_path, joins):
    ws, acc, plan, rows = staged(tmp_path)
    plan = presenter.prepare(ws, RUN, plan, rows)[0]

    ep = episode(ws, acc, plan)

    hook, how = ep["chapters"]
    assert [(c["start_s"], c["duration_s"]) for c in ep["chapters"]] == [(0.0, 1.0), (1.0, 9.38)], "the talk, then the end card"
    assert how["timeline"]["tracks"]["end_card"]["start"] == 5.38
    assert {k: how["timeline"]["presenter"][k] for k in ("source", "offset_s", "framing")} == {
        "source": f"runs/{RUN}/edit/presenter.mp4", "offset_s": 1.0, "framing": [{"start": 0.0, "end": 1.4, "presenter": "full"}]}
    assert "offset_s" not in hook["timeline"]["presenter"], "the first chapter starts at the start of the track"
    assert how["timeline"]["tracks"]["captions"][0]["start"] == 0.08, "the words of the track, from the chapter's start"
    assert ep["pacing_audit"]["full_share"] == round(1.4 / 6.38, 4), "the presenter filling the frame counts as full"
    assert ["`late` ends at 1.60 s, after the talk ends at 1.00 s: it is cut there"] == [
        w for w in hook["timeline"]["diagnostics"]["shape_hold_warnings"] if "after the talk" in w]


@pytest.mark.parametrize("framing", [
    [{"start": 0, "end": 2, "presenter": "small"}],
    [{"start": 2, "end": 1, "presenter": "full"}],
    [{"start": 0, "end": 2, "presenter": "full"}, {"start": 1, "end": 3, "presenter": "off"}],
])
def test_framing_spans_name_full_or_off_and_run_forward_without_overlap(tmp_path, joins, framing):
    ws, acc, plan, rows = staged(tmp_path)
    plan = presenter.prepare(ws, RUN, plan, rows)[0]
    plan["edit"]["chapters"][1]["framing"] = framing

    with pytest.raises(Refused) as refused:
        episode(ws, acc, plan)

    assert refused.value.errors[0]["class"] == "shape" and refused.value.errors[0]["field"].startswith("framing[")


def test_a_scene_beat_mounts_its_file_and_a_changed_scene_is_a_changed_chapter(tmp_path, joins):
    ws, acc, plan, rows = staged(tmp_path)
    plan = presenter.prepare(ws, RUN, plan, rows)[0]
    before = episode(ws, acc, plan)

    beat = next(b for b in before["chapters"][1]["timeline"]["tracks"]["beats"] if b["id"] == "how-ui")
    assert beat["needs_html"] is True and beat["scene"] == f"runs/{RUN}/scenes/how-ui.html"
    assert [m["file"] for m in beat["media"]] == [f"runs/{RUN}/raw/shot.png"] and len(beat["scene_sha256"]) == 64

    ws.path("runs", RUN, "scenes", "how-ui.html").write_text(SCENE.replace("shot.png", "shot.png?v2"))
    after = episode(ws, acc, plan)
    assert after["chapters"][0]["digest"] == before["chapters"][0]["digest"]
    assert after["chapters"][1]["digest"] != before["chapters"][1]["digest"]


@pytest.mark.parametrize("scene, kind", [("missing", "file"), ("no-id", "shape")])
def test_a_scene_file_must_be_there_and_carry_its_beat_id(tmp_path, joins, scene, kind):
    ws, acc, plan, rows = staged(tmp_path)
    plan = presenter.prepare(ws, RUN, plan, rows)[0]
    if scene == "missing":
        ws.path("runs", RUN, "scenes", "how-ui.html").unlink()
    else:
        ws.path("runs", RUN, "scenes", "how-ui.html").write_text(SCENE.replace('"how-ui"', '"other"'))

    with pytest.raises(Refused) as refused:
        episode(ws, acc, plan)

    assert [(e["class"], e["field"]) for e in refused.value.errors] == [(kind, "beats[how-ui].scene")]


def test_the_page_plays_the_track_from_the_chapter_start_mounts_the_scene_and_raises_the_end_sheet(tmp_path, joins):
    ws, acc, plan, rows = staged(tmp_path)
    hook, how = episode(ws, acc, presenter.prepare(ws, RUN, plan, rows)[0])["chapters"]
    pages = {}
    for ch in (hook, how):
        comp = tmp_path / f"comp-{ch['id']}"
        pages[ch["id"]] = (video_engine._build_hyperframes_html({**ch["timeline"], "_media_root": str(ws.root)}, comp_dir=comp), comp)

    page, comp = pages["how"]
    assert ('<video id="presenter-video" class="avatar-media" src="media/avatar-presenter.mp4" muted playsinline '
            'data-start="0" data-duration="6.0300" data-media-start="1.0000"></video>') in page, "on until the end sheet covers it"
    assert ('<div id="how-ui" class="scene-host" data-composition-id="how-ui" data-composition-src="scenes/how-ui.html" '
            'data-start="1.5000" data-duration="2.5000" data-width="1920" data-height="1080"></div>') in page
    assert (comp / "scenes" / "how-ui.html").read_text() == SCENE and (comp / "media" / "shot.png").is_file()
    assert ('<video id="vis-0" class="vis-media" src="media/m00-broll.mp4" muted playsinline data-start="4.0000" '
            'data-duration="1.0000" data-media-start="2.5000"></video>') in page
    assert '[{"start": 0.0, "end": 1.4, "presenter": "full"}].forEach' in page
    assert '<section id="end-card" class="end-sheet" data-t0="5.3800" data-t1="9.3800"' in page
    assert '<img class="end-logo" src="media/end-logo.png" alt="" />' in page and (comp / "media" / "end-logo.png").is_file()

    page, _ = pages["hook"]
    assert 'data-duration="1.0000" data-media-start="0.0000"' in page and 'id="end-card"' not in page
    assert "[].forEach" in page, "a chapter with no framing keeps the presenter in the card"


def test_a_chapter_given_no_parts_keeps_its_own_plan(tmp_path, joins):
    ws, _, plan, rows = staged(tmp_path)
    plain = copy.deepcopy(plan)
    del plain["edit"]["presenter"]["parts"]

    assert presenter.prepare(ws, RUN, plain, rows) == (plain, [], []) and joins == []


def test_a_render_ends_at_the_timeline_length_in_whole_frames(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(video_engine, "_run_ffmpeg", lambda args, timeout=0: calls.append(args))

    video_engine._encode_final(tmp_path / "picture.mp4", None, tmp_path / "out.mp4", {"canvas": {"fps": 30}, "duration_s": 9.434})

    assert calls[0][calls[0].index("-frames:v") + 1] == "283", "HyperFrames draws 284 frames for 9.434 s: one too many"
