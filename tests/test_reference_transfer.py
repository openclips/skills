"""Offline Reference → two new Runs through the public tool contract."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import face, video_lab, video_measure
from core import files, frames, timeline, tools
from tests import corekit


@pytest.mark.parametrize("shape", [(1920, 1080), (903, 1597), (720, 1280)])
def test_full_resolution_cut_signatures_match_area_averages(shape):
    gray = np.random.default_rng(88).integers(0, 256, shape, dtype=np.uint8)
    expected = cv2.resize(gray, (64, 36), interpolation=cv2.INTER_AREA).astype("f")
    error = np.abs(video_measure._to_signature(gray) - expected)
    assert error.max() <= 1 and error.mean() < 0.01


def test_title_changes_ignore_motion_elsewhere_and_one_frame_flashes(tmp_path, monkeypatch):
    class Capture:
        def __init__(self, _path):
            self.index = 0

        def isOpened(self):
            return True

        def get(self, key):
            return 25 if key == cv2.CAP_PROP_FPS else 40

        def read(self):
            i = self.index
            if i == 40:
                return False, None
            frame = np.full((120, 180, 3), (i * 67) % 255, dtype=np.uint8)
            frame[20:40] = 35 + i
            word = "A" if i < 12 else "B" if i < 27 else "C"
            cv2.putText(frame, word * 5, (31, 36), cv2.FONT_HERSHEY_SIMPLEX, .65, (239, 239, 239), 2)
            if i == 6:
                frame[:] = 255
            self.index += 1
            return True, frame

        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    region = [0, 1/6, 1, 1/6]
    src = tmp_path / "local.mp4"
    normal = video_measure.detect_classified_cuts(src)
    result = video_measure.detect_classified_cuts(src, cue_region=region)
    cues = result.pop("cue_changes")
    assert normal == result
    assert cues["events"] == [{"frame": 12, "t_s": .48}, {"frame": 27, "t_s": 1.08}]
    assert cues["count"] == 2 and not cues["truncated"]
    partial = video_measure.detect_classified_cuts(src, max_seconds=1, cue_region=region)["cue_changes"]
    assert partial["scanned_frames"] == 25 and partial["truncated"] and partial["count"] == 1
    with pytest.raises(ValueError, match="two pixels"):
        video_measure.detect_classified_cuts(src, cue_region=[.1, .1, .001, .001])


def test_cut_scan_reuses_only_whole_video_samples(tmp_path, monkeypatch):
    class Capture:
        def __init__(self, _path):
            self.index = 0

        def isOpened(self):
            return True

        def get(self, key):
            return 24 if key == cv2.CAP_PROP_FPS else 50

        def read(self):
            self.index += 1
            return self.index <= 50, np.full((36, 64), self.index - 1, dtype=np.uint8)

        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    samples = []
    full = video_measure.detect_classified_cuts(tmp_path / "test.mp4", samples=samples)
    assert full["frame_count"] == 50
    assert [frame[0, 0] for frame in samples] == list(range(0, 48, 2))
    partial = []
    video_measure.detect_classified_cuts(tmp_path / "test.mp4", max_seconds=1, samples=partial)
    assert partial == []


def test_recurring_caption_and_split_are_distinct_from_ui_text_and_appearances(monkeypatch):
    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "detect_face_box", lambda f: {"eye_y_ratio": 0.68, "h": 120})
    samples = []
    for i in range(12):
        f = np.full((800, 450, 3), 28, dtype=np.uint8)
        f[:360] = 220
        cv2.putText(f, "Menu", (120, 40 + 12 * i), 0, 1.1, (0, 0, 0), 2)
        cv2.putText(f, f"Test words {i}", (115, 470), 0, 0.85, (255, 255, 255), 2)
        samples.append(f)
    geometry, band = video_measure.measure_overlay_geometry(samples)
    assert geometry["split_y"] == 0.45 and geometry["face_side"] == "below"
    assert 54 <= band["y_top_pct"] <= 58 < band["y_bottom_pct"] <= 61
    assert band["switch_times_s"] == []
    monkeypatch.setattr(face, "available", lambda: False)
    geometry, band = video_measure.measure_overlay_geometry([np.zeros_like(f) for _ in samples])
    assert "split_y" not in geometry and band is None


def _study(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    assert tools.call(ws, "context", {})["ok"]
    account = tools.call(ws, "account", {"action": "create", "name": "Studio"})["account"]
    board = tools.call(ws, "style", {"action": "new", "account": account, "name": "Proof"})["board"]["id"]
    src = tmp_path / "third-party.mp4"
    src.write_bytes(b"a")

    def measure(path, **options):
        assert not options["transcribe"] and not options["allow_external_deep_audio"]
        first = Path(path).read_bytes() == b"a"
        return {
            "file": str(path), "filename": src.name, "duration_s": 12, "has_audio": True,
            "speech": {"provider": "skipped", "clean_transcript": "Never include these words."},
            "cuts_per_min": 15 if first else 5, "cut_count": 3 if first else 1,
            "scene_cuts": [1.125, 3, 8] if first else [4], "median_shot_s": 2.94 if first else 6,
            "camera_motion": {"mean_flow_px": 1.4, "sample_width_px": 240, "sample_interval_s": 0.5},
            "framing": {"split_y": 0.45 if first else 0.62, "face_side": "below", "mode": "split"},
            "caption_band": {"detected": True, "method": "recurring_contrast",
                             "y_top_pct": 50, "y_bottom_pct": 54} if first else {},
            "audio_dna": {"bpm": 95, "stems": {"private": str(path)}, "vocal_register": "guess"},
            "integrated_lufs": -16 if first else -14,
        }

    monkeypatch.setattr(video_lab, "measure_video_telemetry", measure)
    args = {"account": account, "action": "scout", "sub_action": "deconstruct",
            "payload": {"board": board, "source": str(src), "telemetry_only": True}}
    return ws, account, board, src, args


def test_optional_region_persists_on_its_own_reference_without_text(tmp_path, monkeypatch, only_keys):
    only_keys({})
    ws, account, board, src, args = _study(tmp_path, monkeypatch)
    original = video_lab.measure_video_telemetry
    region = [.04, .28, .9, .05]
    observed = {"region_xywh": region, "events": [{"frame": 27, "t_s": 1.08}],
                "count": 1, "scanned_frames": 300, "truncated": False}

    def measure(path, **options):
        out = original(path, **options)
        if options.get("cue_region"):
            assert options["cue_region"] == region
            out["cue_changes"] = observed
        return out

    monkeypatch.setattr(video_lab, "measure_video_telemetry", measure)
    args["payload"]["cue_region"] = region
    r = tools.call(ws, "account", args)
    assert r["ok"] and r["estimate"]["to_pay_usd"] == 0 and not r["estimate"]["leaves"]
    assert r["video_lab"]["reference_blueprint"]["cue_changes"] == observed
    args["payload"].pop("cue_region")
    assert tools.call(ws, "account", args)["ok"]
    src.write_bytes(b"b")
    assert tools.call(ws, "account", args)["ok"]
    doc = tools.call(ws, "style", {"account": account, "board": board, "action": "show"})["reference_blueprint"]
    assert doc["cue_changes"] == observed and doc["blueprint"]["cut_times_s"] == [1.125, 3, 8]
    assert doc["measurements"][0]["cue_changes"] == observed
    assert "cue_changes" not in doc["measurements"][1]
    _assert_media_free(doc)


@pytest.mark.parametrize("region", [None, True, "0,0,1,1", [0, 0, 1], [0, 0, 1, False],
                                    [0, 0, 1, 0], [0, .1, .1, .91], [0, -.1, .1, .2], [1, .1, .1, .5]])
def test_invalid_search_area_stops_before_scout(tmp_path, monkeypatch, region):
    ws, _, _, _, args = _study(tmp_path, monkeypatch)
    args["payload"]["cue_region"] = region
    r = tools.call(ws, "account", args)
    assert not r["ok"] and r["errors"][0]["field"] == "payload.cue_region"


def test_reference_drives_two_fresh_plans_and_offline_review_without_media(tmp_path, monkeypatch, only_keys):
    only_keys({})
    ws, account, board, src, args = _study(tmp_path, monkeypatch)
    result = tools.call(ws, "account", args)
    assert result["ok"] and result["estimate"]["to_pay_usd"] == 0 and not result["estimate"]["leaves"]
    assert result["next"]["tool"] == "style" and result["next"]["args"]["action"] == "learn"
    assert result["next"]["args"]["board"] == board
    assert result["next"]["args"]["manner_patch"] == result["video_lab"]["manner_patch"]
    assert "style_parts" in result["next"]["fill"]
    _assert_media_free(result["video_lab"]["reference_blueprint"])
    src.unlink()
    scope = {"account": account, "board": board}
    scoped = ws.for_account(account)
    assert not list(scoped.path("boards", board).rglob("*.mp4"))
    measured = tools.call(ws, "style", {**scope, "action": "show"})["reference_blueprint"]
    _assert_media_free(measured)
    assert measured["blueprint"]["avg_cut_interval_s"] == 3
    assert measured["blueprint"]["median_shot_s"] == 2.94
    assert measured["blueprint"]["beat_map"][-1]["t1_s"] == 12
    assert measured["manner_patch"] == result["video_lab"]["manner_patch"] == {
        "split_y": 0.45, "pacing": {"cuts_per_minute": 15}, "captions": {"center_y": 0.52}}
    learned = tools.call(ws, "style", {**scope, "action": "learn", "approve_style": True,
        "style_parts": {"drawn": "Steady portrait.", "colours": "Warm cream.", "finish": "Soft light."},
        "look_patch": {"feel": "Quiet confidence"}, "manner_patch": measured["manner_patch"]})
    assert learned["ok"], learned
    assert tools.call(ws, "style", {**scope, "action": "patch", "playbook_mode": "append_section",
                                  "section": "Series", "new_text": "Show a new action first."})["ok"]

    runs = []
    scoped.write(scoped.path("pics", "ours.png"), corekit.png(size=1400))
    for text in ("Sort the delivery list", "Shorten the morning queue"):
        fresh = corekit.stage(ws.root)
        guide = tools.call(fresh, "plan", {**scope, "action": "guide", "topic": "format", "format": "short-edit"})
        assert all(word in guide["text"] for word in ("measured only", "1.125", "Optical flow",
                   "Show a new action first.", "95 BPM estimated", "center_y: 0.52"))
        assert "third-party" not in guide["text"] and "target WPM 0" not in guide["text"]
        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
            "items": [{"job": "image", "id": "proof", "mode": "crop", "source_image": "pics/ours.png",
                       "shape": "9:16", "crop": {"cx": 0.5, "top": 0, "width": 0.5}}],
            "edit": {"visuals": [{"id": "proof", "duration_s": 4, "framing": "full"}],
                     "captions": [{"text": text, "start": 0, "end": 1.125}]},
        }
        check = tools.call(fresh, "plan", {"account": account, "action": "check", "plan": plan})
        assert check["ok"], check["errors"]
        assert not check["estimate"]["leaves"] and check["estimate"]["to_pay_usd"] == 0
        run = check["run"]["id"]
        runs.append(run)
        rows = {row["item"]: row for row in files.manifest(scoped, run)["rows"]}
        tl = timeline.compile_timeline(scoped, run, plan=files.plan(scoped, run),
                                       manifest_rows=rows, size_record=frames.size("instagram/reel"))
        assert tl["canvas"]["split_y"] == 0.45
        assert tl["tracks"]["captions"][0]["position"]["y"] == round(1920 * 0.52)
    assert len(set(runs)) == 2

    draft = tmp_path / "draft.mp4"
    draft.write_bytes(b"b")
    review = tools.call(ws, "account", {**args, "sub_action": "review",
                        "payload": {**args["payload"], "source": str(draft)}})["video_lab"]
    assert review["verdict"] == "MEASURED_ONLY" and review["reference_video"] is None
    assert review["reference_delta"]["cuts_per_min"]["difference"] == -10
    assert review["reference_delta"]["integrated_lufs"]["difference"] == 2
    assert review["reference_delta"]["y_top_pct"]["draft"] is None
    assert "wpm" not in review["reference_delta"]
    invalid = tools.call(ws, "style", {**scope, "action": "patch",
                                      "manner_patch": {"captions": {"center_y": 1.1}}})
    assert not invalid["ok"]
    reset = tools.call(ws, "style", {**scope, "action": "patch",
                                    "manner_patch": {"captions": {"position": "upper-safe"}}})
    assert reset["ok"] and "center_y" not in timeline.load_manner(scoped, board)["captions"]


def _assert_media_free(bp):
    assert bp["accepted_count"] == 0 and bp["status"] == "measured_only"
    assert not any(term in json.dumps(bp) for term in
                   ("local_video", "third-party", "Never include", "stems", "vocal_register", "hook_window_s"))


def test_series_deduplicates_references_preserves_primary_and_skips_conflicts(tmp_path, monkeypatch):
    ws, account, board, src, args = _study(tmp_path, monkeypatch)
    for contents, count in ((b"a", 1), (b"b", 2), (b"a", 2)):
        src.write_bytes(contents)
        result = tools.call(ws, "account", args)
        assert result["ok"] and result["video_lab"]["reference_count"] == count
    bp = tools.call(ws, "style", {"action": "show", "account": account, "board": board})["reference_blueprint"]
    assert bp["blueprint"]["cut_times_s"] == [1.125, 3, 8]
    assert bp["manner_patch"] == {"pacing": {"cuts_per_minute": 10}}
    other = tools.call(ws, "account", {"action": "create", "name": "Other"})["account"]
    refused = tools.call(ws, "account", {**args, "account": other})
    assert not refused["ok"] and refused["errors"][0]["class"] == "reference"
    assert not ws.for_account(other).path("video_lab").exists()


def test_study_preserves_curated_blueprint_and_truncated_tail(tmp_path, monkeypatch):
    ws, account, board, src, args = _study(tmp_path, monkeypatch)
    path = ws.for_account(account).path("boards", board, "reference_blueprint.json")
    path.write_text('{"status":"ready"}')
    result = tools.call(ws, "account", args)
    assert result["ok"] and result["warnings"] and path.read_text() == '{"status":"ready"}'
    short = video_lab._measured_blueprint({"duration_s": 20, "cut_count": 5, "scene_cuts": [2, 3]}, src)
    assert short["blueprint"]["cuts_truncated"] and short["blueprint"]["beat_map"][-1]["t1_s"] == 3


def test_measured_caption_center_respects_safe_box_and_explicit_moving_seam():
    def positions(**overrides):
        plan = {"captions": [{"text": text, "start": i, "end": i + 1} for i, text in enumerate(("A", "B"))]}
        cues = timeline._compile_captions(
            {**plan, **overrides}, {"captions": {"enabled": True, "center_y": 0.91}}, {},
            width=1080, height=1920, safe=[146, 270, 934, 1250])
        return [cue["position"] for cue in cues]

    assert all(p["box"][3] <= 1250 for p in positions())
    assert [p["y"] for p in positions(seam=[[0, 0.375], [1, 0.5]])] == [720, 960]


def test_reference_video_first_run_explains_where_to_put_the_clip(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    created = tools.call(ws, "account", {"action": "create", "name": "New studio"})
    new = dict(created["reference_video"]["first"])
    made = tools.call(ws, new.pop("tool"), new)
    assert made["ok"], made["errors"]
    hint = made["reference_video"]
    args = hint["args"]
    assert hint["tool"] == "account" and hint["fill"] == ["payload.source"]
    assert args["account"] == created["account"] and args["sub_action"] == "deconstruct"
    assert args["payload"] == {"board": made["board"]["id"], "telemetry_only": True, "deep_audio": True}
    bad = tools.call(ws, "style", {"action": "learn", "account": created["account"],
                     "board": made["board"]["id"], "style_parts": {"telemetry_only": True}})
    assert not bad["ok"] and "deconstruct" in bad["errors"][0]["fix"]


def _offline_mix(samples, tmp_path, monkeypatch):
    import wave

    def export(args, timeout):
        with wave.open(args[-1], "wb") as output:
            output.setparams((1, 2, 16000, 0, "NONE", ""))
            output.writeframes((np.clip(samples, -1, 1) * 32000).astype("<i2").tobytes())

    monkeypatch.setattr(video_lab.audio_adapter, "_run_ffmpeg", export)
    result = video_lab._extract_local_audio_dna(tmp_path / "sample.mp4", tmp_path / "analysis")
    assert result["enabled"] and result["estimated_usd"] == 0
    assert not list((tmp_path / "analysis").rglob("*.wav"))
    return result


@pytest.mark.parametrize("bpm", [61, 73.5, 101.4, 125, 162, 180])
def test_mixed_audio_estimates_supported_pulse_under_irregular_syllables(bpm, tmp_path, monkeypatch):
    sr = 16000
    t = np.arange(14 * sr) / sr
    rng = np.random.default_rng(91)
    syllables = np.interp(t, np.arange(0, 15, .091), rng.random(len(np.arange(0, 15, .091))))
    speech = .55 * syllables * np.sin(2 * np.pi * (201 * t + 12 * np.sin(4 * t)))
    phase = t % (60 / bpm)
    kick = .22 * np.exp(-24 * phase) * np.sin(2 * np.pi * 66 * phase)
    measured = _offline_mix(speech + kick, tmp_path, monkeypatch)
    assert measured["bpm"] == pytest.approx(bpm, abs=.5)
    assert len(measured["relative_levels_db"]) == 8


@pytest.mark.parametrize("kind", ["tone", "silence", "noise", "isolated", "irregular", "too short"])
def test_unsupported_tempo_does_not_become_a_board_target(kind, tmp_path, monkeypatch):
    sr = 16000
    t = np.arange(12 * sr) / sr
    rng = np.random.default_rng(219)
    samples = np.zeros_like(t)
    if kind == "tone":
        samples = .3 * np.sin(2 * np.pi * 145.1 * t)
    elif kind == "noise":
        samples = rng.normal(0, .07, size=len(t))
    elif kind == "isolated":
        samples[sr] = .9
    elif kind == "irregular":
        for pos in np.cumsum(rng.uniform(.22, .89, size=45)):
            j = int(sr * pos)
            if j + 800 < len(t):
                samples[j:j + 800] = .3 * np.sin(2 * np.pi * 73 * t[:800])
    elif kind == "too short":
        samples = rng.normal(0, .1, size=sr * 2)
    result = _offline_mix(samples, tmp_path, monkeypatch)
    assert result["bpm"] is None


def test_mix_contour_is_relative_bounded_and_reusable_without_the_track(tmp_path, monkeypatch):
    track = .07 * np.sin(2 * np.pi * 173 * np.arange(16000 * 8) / 16000)
    track[16000:32000] *= .5
    audio = _offline_mix(track, tmp_path, monkeypatch)
    video = tmp_path / "source.mp4"
    video.write_bytes(b"fixture")
    bp = video_lab._measured_blueprint({"duration_s": 8, "has_audio": True, "audio_dna": audio}, video)
    _assert_media_free(bp)
    ref = bp["audio_dna"]["relative_levels_db"]
    assert ref[0] - ref[1] == pytest.approx(6, abs=.1)
    draft = _offline_mix(track * 3, tmp_path, monkeypatch)
    delta = video_lab._compare_measurements({"audio_dna": draft}, bp)
    assert delta["relative_levels_db"]["mean_abs_delta_db"] < .1
    for shape in [[0] * 9, [float("nan")] * 8, ["filename"] * 8, [False] * 8, [700] * 8]:
        assert video_lab._level_shape({"relative_levels_db": shape}) is None


def test_video_handoff_gives_scoped_fields_and_never_requests_redundant_pictures(tmp_path, monkeypatch, only_keys):
    from core import catalog

    only_keys({})
    ws, account, board, source, args = _study(tmp_path, monkeypatch)
    study = tools.call(ws, "account", args)
    source.unlink()
    next_step = study["next"]
    assert all(k in next_step["why"] for k in ("look_patch", "ink", "paper", "accent", "plan.sizes"))
    fields = study["video_lab"]["style_fields"]
    assert fields["look_patch"] == list(catalog.LOOK_PATCH_KEYS)
    assert not {"aspect", "colors"}.intersection(fields["look_patch"])
    assert fields["style_parts"] == ["drawn", "colours", "finish", "avoid"]
    palette = {"ink": "#181818", "paper": "#F8F8F8", "accent": "#283848"}
    patch = dict(next_step["args"], style_parts={"drawn": "Center split.", "colours": "Soft white on ink.",
                                                "finish": "Fast and clean."}, approve_style=True)
    old = tools.call(ws, "style", {**patch, "look_patch": {"aspect": "9:16", "colors": palette}})
    assert not old["ok"] and not old["files"]
    assert old["errors"][0]["field"] == "look_patch.aspect"
    learned = tools.call(ws, "style", {**patch, "look_patch": palette})
    assert learned["ok"] and not ws.host.waiting
    fresh = corekit.stage(ws.root)
    shown = tools.call(fresh, "style", learned["next"]["args"])
    readings = [shown, tools.call(fresh, "context", {"account": account, "board": board})]
    # Reproduce a measured Board, then end a paged guide without passing the Board again.
    guide = tools.call(fresh, "plan", {"action": "guide", "account": account, "topic": "direct"})
    for _ in range(guide["parts"] - 1):
        guide = tools.call(fresh, "plan", guide["next"]["args"])
    for result in [*readings, guide]:
        assert result["ok"], result["errors"]
        step = result["next"]
        assert step["tool"] == "plan" and step["args"]["action"] == "guide"
        assert step["args"]["topic"] == "format" and step["args"]["board"] == board
        assert step["args"]["account"] == account and "files" not in step["fill"]
    scoped = fresh.for_account(account)
    assert not files.run_ids(scoped)
    planned = tools.call(fresh, "plan", {"account": account, "action": "check", "plan": {
        "version": 1, "kind": "video", "format": "short-edit", "sizes": ["instagram/reel"],
        "items": [], "board": board, "edit": {"beats": [{"widget": "kinetic-type-swap",
        "widget_vars": {"words": ["A", "B"]}, "start": 0, "end": 2}]}}})
    assert planned["ok"], planned["errors"]
    resumed = tools.call(fresh, "context", {"account": account, "include_catalog": False})
    assert resumed["next"]["tool"] == "render" and resumed["next"]["args"]["run"] == planned["run"]["id"]


def test_format_guide_uses_route_default_only_after_measuring_a_video(tmp_path, monkeypatch, only_keys):
    from core import data

    only_keys({})
    ws, account, board, source, study = _study(tmp_path, monkeypatch)
    args = {"action": "guide", "topic": "format", "account": account, "board": board}
    assert not tools.call(ws, "plan", args)["ok"]
    result = tools.call(ws, "account", study)
    assert result["ok"]
    source.unlink()
    fresh = corekit.stage(ws.root)
    fmt = data.registry()["short_video_routes"]["format"]
    implicit = tools.call(fresh, "plan", args)
    handoff = result["video_lab"]["format_guide"]
    assert handoff == {"tool": "plan", "args": {**args, "format": fmt}}
    assert "format_guide" in result["next"]["why"]
    explicit = tools.call(fresh, handoff["tool"], handoff["args"])
    assert implicit["ok"], implicit["errors"]
    assert implicit["text"] == explicit["text"] and "BLUEPRINT" in implicit["text"]
    assert implicit["parts"] == explicit["parts"] and implicit["parts"] > 1
    assert implicit["next"]["args"]["format"] == fmt and "format" not in args
    assert tools.call(fresh, "plan", implicit["next"]["args"])["ok"]
    other = tools.call(fresh, "plan", {**args, "format": "social-post"})
    assert other["ok"] and "social-post" in other["did"]
    assert not tools.call(fresh, "plan", {**args, "format": "unknown"})["ok"]
    assert not tools.call(fresh, "plan", {"action": "guide", "topic": "format", "account": account})["ok"]
    assert not files.run_ids(fresh.for_account(account)) and not ws.host.waiting
    assert "format_guide" not in tools.call(fresh, "style", {"action": "show", "account": account,
                                                             "board": board})["reference_blueprint"]


def test_unknown_plan_action_stops_instead_of_redirecting_to_that_action_on_another_tool(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "empty")
    account = tools.call(ws, "account", {"action": "create", "name": "Studio"})["account"]
    board = tools.call(ws, "style", {"action": "new", "account": account, "name": "Test"})["board"]["id"]
    # On an untouched Board the normal picture workflow still exists.
    ctx = {"account": account, "board": board}
    assert tools.call(ws, "style", dict(**ctx, action="show"))["next"]["args"]["action"] == "add_ref"
    for action in ("add_ref", "nonsense"):
        rejected = tools.call(ws, "plan", dict(**ctx, action=action))
        assert not rejected["ok"] and not rejected["files"]
        assert rejected["next"]["who"] == "none" and "args" not in rejected["next"]
        assert "Do not retry" in rejected["next"]["why"]
        assert rejected["errors"][0]["allowed"] == ["guide", "route", "check", "variants"]
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting


def test_single_take_reference_omits_empty_manner_patch_so_next_style_learn_succeeds(tmp_path, monkeypatch, only_keys):
    only_keys({})
    ws, account, board, _source, study = _study(tmp_path, monkeypatch)
    real_measure = video_lab.measure_video_telemetry

    def zero_cut_telemetry(*a, **kw):
        tel = real_measure(*a, **kw)
        tel["cuts_per_min"] = 0.0
        tel["cut_count"] = 0
        tel["scene_cuts"] = []
        tel["median_shot_s"] = 19.0
        tel["framing"] = {"samples": 12, "face_samples": 10, "median_eye_y_pct": 44.0}
        tel["caption_band"] = {"detected": False}
        return tel

    monkeypatch.setattr(video_lab, "measure_video_telemetry", zero_cut_telemetry)
    res = tools.call(ws, "account", study)
    assert res["ok"], res
    assert res["video_lab"]["manner_patch"] == {}
    assert "manner_patch" not in res["next"]["args"]
    assert "Keep manner_patch" not in res["next"]["why"]
    assert "dominant_hexes" in res["next"]["why"] and "look_patch" in res["next"]["why"]

    learned = tools.call(ws, "style", {
        **res["next"]["args"],
        "style_parts": {
            "drawn": "Handheld daylight medium close-up with natural background depth.",
            "colours": "Muted daylight neutrals and natural skin tones.",
            "finish": "Soft ambient daylight and unpolished candid framing.",
            "avoid": "Studio gloss and baked-in captions.",
        },
        "approve_style": True,
    })
    assert learned["ok"], learned
    shown = tools.call(ws, "style", {"action": "show", "account": account, "board": board})
    assert shown["ok"], shown
    style_item = next(it for it in shown["items"] if it["id"] == "style")
    assert style_item["title"] == shown["board"]["name"]
    assert style_item["title"] != "A plain documentary photograph"
    from core import data as core_data
    style_doc = core_data.parse(ws.for_account(account).path("boards", board, "style.md"))
    assert "medium" not in style_doc


def test_offline_deconstruct_failure_fix_omits_redundant_telemetry_only_hint(tmp_path, monkeypatch, only_keys):
    only_keys({})
    ws, account, board, _source, _study_args = _study(tmp_path, monkeypatch)
    monkeypatch.setattr(video_lab, "yt_dlp_available", lambda: True)
    monkeypatch.setattr(video_lab, "deconstruct_video", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("yt-dlp failed")))
    res = tools.call(ws, "account", {
        "account": account, "action": "scout", "sub_action": "deconstruct",
        "payload": {"board": board, "source": "https://example.com/not-a-video", "telemetry_only": True},
    })
    assert not res["ok"]
    assert "telemetry_only" not in res["errors"][0]["fix"]
    assert "local MP4" in res["errors"][0]["fix"]
