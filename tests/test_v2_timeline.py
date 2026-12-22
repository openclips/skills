"""Unit tests for Slice 2.3: Pure Level-0 Timeline Compiler & Manner Engine (`core/timeline.py`)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from adapters import host, video_engine
from core import accounts, catalog, data, files, frames, shape, timeline
from core.answer import Refused
from core.workspace import Workspace


def _make_ws(root: Path) -> Workspace:
    return Workspace(root, host.Local(root))


def _setup_forked_account(tmp_path: Path, slug: str = "creator-talking-reel", presenter_mode: str = "real_person"):
    ws = _make_ws(tmp_path / "ws")
    acc, _ = accounts.create(
        ws,
        name="Test Channel",
        language="en",
        presenter_mode=presenter_mode,
        voice={"strategy": "native"},
    )
    forked = catalog.fork_pack(ws, acc["id"], slug)
    acc_ws = ws.for_account(acc["id"])
    return acc_ws, acc, forked["board"]


class TestSentenceCaseLabel:
    def test_converts_all_caps_labels_to_sentence_case(self):
        assert timeline.sentence_case_label("PLAN STOLOVA") == "Plan stolova"
        assert timeline.sentence_case_label("TOTAL REVENUE") == "Total revenue"
        assert timeline.sentence_case_label("DAILY ORDERS SUMMARY") == "Daily orders summary"
        assert timeline.sentence_case_label("ČEVAPI SA LUKOM") == "Čevapi sa lukom"

    @pytest.mark.parametrize("code", ["ISO", "API", "USD", "QR", "AI", "B2B", "VIP", "TL9", "HTTP", "ISO-9001", "Q4"])
    def test_preserves_short_uppercase_codes_and_acronyms(self, code):
        assert timeline.sentence_case_label(code) == code

    def test_preserves_alphanumeric_codes_inside_all_caps_labels(self):
        assert timeline.sentence_case_label("ISO-9001 COMPLIANCE AUDIT") == "ISO-9001 compliance audit"
        assert timeline.sentence_case_label("B2B REVENUE DASHBOARD") == "B2B revenue dashboard"

    def test_leaves_mixed_case_and_empty_strings_unchanged(self):
        assert timeline.sentence_case_label("Plan stolova") == "Plan stolova"
        assert timeline.sentence_case_label("Total Revenue") == "Total Revenue"
        assert timeline.sentence_case_label("iOS App Store") == "iOS App Store"
        assert timeline.sentence_case_label("") == ""
        assert timeline.sentence_case_label("   ") == "   "


class TestLoadMannerAndGraphicsLook:
    def test_load_manner_returns_schema_valid_defaults_when_missing(self, tmp_path):
        ws = _make_ws(tmp_path / "ws")
        manner = timeline.load_manner(ws, "b_00000001")
        assert shape.faults(manner, catalog.MANNER_SCHEMA) == []
        assert manner["transitions"]["cover_rush_s"] == timeline.BLUR_RUSH_S
        assert manner["transitions"]["cover_settle_s"] == timeline.BLUR_SETTLE_S
        assert manner["sound"]["master_lufs"] == -14

    def test_load_manner_reads_forked_board_manner_yaml(self, tmp_path):
        expected = catalog.load_pack("creator-talking-reel")["manner"]
        acc_ws, _, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        manner = timeline.load_manner(acc_ws, board_id)
        assert manner["pacing"]["cuts_per_minute"] == expected["pacing"]["cuts_per_minute"]
        assert manner["captions"]["words_per_block"] == expected["captions"]["words_per_block"]
        assert manner["transitions"]["default"] == expected["transitions"]["default"]
        assert manner["sound"]["music_energy"] == expected["sound"]["music_energy"]

    def test_load_manner_refuses_invalid_manner_yaml(self, tmp_path):
        acc_ws, _, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        bad_manner = timeline.load_manner(acc_ws, board_id)
        bad_manner["pacing"]["shot_seconds_min"] = 10.0
        bad_manner["pacing"]["shot_seconds_max"] = 2.0
        acc_ws.write(catalog.manner_file(acc_ws, board_id), yaml.safe_dump(bad_manner))
        with pytest.raises(Refused):
            timeline.load_manner(acc_ws, board_id)

    def test_load_graphics_look_reads_look_json_and_computes_contrast_tokens(self, tmp_path):
        expected_look = catalog.load_pack("creator-talking-reel")["look"]
        acc_ws, _, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        look = timeline.load_graphics_look(acc_ws, board_id)
        colours = look["colours"]
        assert colours["accent"] == expected_look["accent"].lower()
        assert colours["ink"] == expected_look["ink"].lower()
        assert colours["paper"] == expected_look["paper"].lower()
        assert colours["on_accent"] in (colours["ink"], colours["paper"])
        assert colours["hi_dark"].startswith("#") and len(colours["hi_dark"]) == 7
        assert timeline._luminance(colours["hi_dark"]) >= 0.55
        assert look["captions"]["words"] == expected_look["captions"]["words"]
        assert look["panel"]["corner"] == expected_look["panel"]["corner"]
        assert look["warning"] is None

    def test_load_graphics_look_falls_back_cleanly_when_board_has_no_look(self, tmp_path):
        ws = _make_ws(tmp_path / "ws")
        look = timeline.load_graphics_look(ws, "b_00000099")
        kit_look = data.page(data.STILL)["look"]
        assert look["colours"]["accent"] == kit_look["accent"].lower()
        assert look["colours"]["ink"] == kit_look["ink"].lower()
        assert look["colours"]["paper"] == kit_look["paper"].lower()
        assert look["warning"] is not None


class TestChunkCaptions:
    def test_respects_max_words_and_produces_non_overlapping_cues(self):
        words = [
            {"word": "We", "start": 0.0, "end": 0.2},
            {"word": "cut", "start": 0.2, "end": 0.4},
            {"word": "wait", "start": 0.4, "end": 0.65},
            {"word": "times", "start": 0.65, "end": 0.9},
            {"word": "by", "start": 0.9, "end": 1.05},
            {"word": "sixty", "start": 1.05, "end": 1.35},
            {"word": "percent.", "start": 1.35, "end": 1.75},
        ]
        cues = timeline.chunk_captions(words, max_words=3, max_chars=24, min_dur_s=0.35)
        assert len(cues) == 3
        assert [c["text"] for c in cues] == ["We cut wait", "times by sixty", "percent."]
        for cue in cues:
            assert len(cue["words"]) <= 3
            assert cue["end"] >= cue["start"]
        for a, b in zip(cues, cues[1:]):
            assert a["end"] <= b["start"]

    def test_never_splits_marked_emphasis_phrases(self):
        words = [
            {"word": "This", "start": 0.0, "end": 0.2},
            {"word": "makes", "start": 0.2, "end": 0.4},
            {"word": "*every", "start": 0.4, "end": 0.65},
            {"word": "single", "start": 0.65, "end": 0.9},
            {"word": "cut*", "start": 0.9, "end": 1.15},
            {"word": "cleaner.", "start": 1.15, "end": 1.5},
        ]
        cues = timeline.chunk_captions(words, max_words=3, max_chars=24)
        texts = [c["text"] for c in cues]
        assert "every single cut" in texts
        emph_cue = next(c for c in cues if c["text"] == "every single cut")
        assert all(w.get("emphasis") is True for w in emph_cue["words"])
        for a, b in zip(cues, cues[1:]):
            assert a["end"] <= b["start"]

    def test_never_splits_boolean_emphasis_phrases_and_enforces_min_dur_without_overlap(self):
        words = [
            {"word": "Watch", "start": 0.0, "end": 0.1},
            {"word": "this", "start": 0.12, "end": 0.22},
            {"word": "zero", "start": 0.8, "end": 0.9, "emphasis": True},
            {"word": "latency", "start": 0.9, "end": 1.0, "emphasis": True},
        ]
        cues = timeline.chunk_captions(words, max_words=3, max_chars=24, min_dur_s=0.35)
        assert [c["text"] for c in cues] == ["Watch this", "zero latency"]
        assert round(cues[0]["end"] - cues[0]["start"], 3) >= 0.35
        assert round(cues[1]["end"] - cues[1]["start"], 3) >= 0.35
        assert cues[0]["end"] <= cues[1]["start"]

    def test_handles_emphasis_with_trailing_punctuation(self):
        words = [
            {"word": "Changed", "start": 0.0, "end": 0.3},
            {"word": "*everything", "start": 0.3, "end": 0.6},
            {"word": "today*.", "start": 0.6, "end": 0.9},
            {"word": "*Now*!", "start": 1.0, "end": 1.3},
        ]
        # At max_chars=24, "Changed everything today." (25 chars) overflows, so emphasis phrase stays intact in its own cue
        cues_tight = timeline.chunk_captions(words, max_words=3, max_chars=24)
        assert [c["text"] for c in cues_tight] == ["Changed", "everything today.", "Now!"]
        assert all(w.get("emphasis") is True for w in cues_tight[1]["words"])
        assert cues_tight[2]["words"][0]["emphasis"] is True

        # With room for 30 chars, all three fit in one cue and emphasis markers are cleanly stripped
        cues_wide = timeline.chunk_captions(words, max_words=3, max_chars=30)
        assert [c["text"] for c in cues_wide] == ["Changed everything today.", "Now!"]
        assert cues_wide[0]["words"][1]["emphasis"] is True
        assert cues_wide[0]["words"][2]["emphasis"] is True
        assert cues_wide[1]["words"][0]["emphasis"] is True

    def test_empty_input_returns_empty_list(self):
        assert timeline.chunk_captions([]) == []


class TestShapeHoldsAndEmptyStage:
    def test_shape_holds_flags_rapid_transitions_and_disallowed_shapes(self):
        rapid = [
            {"id": "s1", "framing": "full", "start": 0.0, "end": 2.0},
            {"id": "s2", "framing": "split", "start": 2.0, "end": 4.2},
            {"id": "s3", "framing": "full", "start": 4.2, "end": 10.0},
        ]
        warnings = timeline.check_shape_holds(rapid, min_hold_s=4.0)
        codes = [w["code"] for w in warnings]
        assert codes.count("short_shape_hold") == 2

        disallowed = [
            {"id": "s1", "framing": "round", "start": 0.0, "end": 5.0},
            {"id": "s2", "framing": "tiny", "start": 5.0, "end": 10.0},
        ]
        bad = timeline.check_shape_holds(disallowed)
        assert [w["code"] for w in bad] == ["disallowed_shape", "disallowed_shape"]
        assert [w["shape"] for w in bad] == ["round", "tiny"]

    def test_shape_holds_allows_steady_4s_plus_runs_across_cuts(self):
        steady = [
            {"id": "s1", "framing": "full", "start": 0.0, "end": 2.5},
            {"id": "s2", "framing": "full", "start": 2.5, "end": 5.0},
            {"id": "s3", "framing": "split", "start": 5.0, "end": 9.5},
        ]
        assert timeline.check_shape_holds(steady, min_hold_s=4.0) == []

    def test_empty_stage_detects_gaps_over_1s_and_suggests_echo_or_setting(self):
        segments = [{"id": "v1", "framing": "split", "start": 0.0, "end": 12.0}]
        beats = [
            {"id": "b1", "device": "stat", "placement": "room", "start": 0.0, "end": 2.5},
            # 2.0s gap (2.5 -> 4.5): adjacent to b1/b2 -> suggests echo
            {"id": "b2", "device": "list", "placement": "room", "start": 4.5, "end": 7.0},
            # 5.0s gap (7.0 -> 12.0): too long for echo -> suggests setting
        ]
        gaps = timeline.check_empty_stage(segments, beats, max_empty_s=1.0)
        assert len(gaps) == 2
        assert gaps[0]["start"] == 2.5 and gaps[0]["end"] == 4.5 and gaps[0]["duration_s"] == 2.0
        assert gaps[0]["suggestion"] == "echo"
        assert gaps[1]["start"] == 7.0 and gaps[1]["end"] == 12.0 and gaps[1]["duration_s"] == 5.0
        assert gaps[1]["suggestion"] == "setting"

    def test_empty_stage_ignores_short_gaps_and_full_frame_segments(self):
        segments = [
            {"id": "v1", "framing": "full", "start": 0.0, "end": 5.0},
            {"id": "v2", "framing": "split", "start": 5.0, "end": 10.0},
        ]
        beats = [
            {"id": "b1", "device": "stat", "placement": "room", "start": 5.0, "end": 7.2},
            {"id": "b2", "device": "list", "placement": "room", "start": 8.0, "end": 10.0},
        ]
        # 0.8s gap <= 1.0s allowed
        assert timeline.check_empty_stage(segments, beats, max_empty_s=1.0) == []


class TestCheckAspectAlignment:
    def test_warns_when_square_plan_runs_on_vertical_or_landscape_forked_board(self, tmp_path):
        ws_v, _, board_v = _setup_forked_account(tmp_path / "v", "creator-talking-reel")  # 9:16
        plan_square = {
            "board": board_v,
            "sizes": ["1080x1080"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "seen": "studio scene"}],
        }
        warnings_v = timeline.check_aspect_alignment(ws_v, board_v, plan_square)
        assert len(warnings_v) == 2
        assert any("9:16" in w and "1:1" in w for w in warnings_v)

        ws_w, _, board_w = _setup_forked_account(tmp_path / "w", "youtube-editorial")  # 16:9
        warnings_w = timeline.check_aspect_alignment(ws_w, board_w, {**plan_square, "board": board_w})
        assert len(warnings_w) == 2
        assert any("16:9" in w and "1:1" in w for w in warnings_w)

    def test_silent_when_aligned_or_non_forked_board(self, tmp_path):
        ws_v, _, board_v = _setup_forked_account(tmp_path / "v", "creator-talking-reel")  # 9:16
        aligned_plan = {
            "board": board_v,
            "sizes": ["instagram/reel"],
            "items": [{"id": "clip-1", "job": "video", "shape": "9:16", "seconds": 5}],
        }
        assert timeline.check_aspect_alignment(ws_v, board_v, aligned_plan) == []

        # A pack with channels of both shapes is made for both, and still not for a square.
        ws_b, _, board_b = _setup_forked_account(tmp_path / "b", "launch-film")  # 16:9 by default
        assert timeline.check_aspect_alignment(ws_b, board_b, {**aligned_plan, "board": board_b}) == []
        assert timeline.check_aspect_alignment(ws_b, board_b, {"board": board_b, "sizes": ["1080x1080"]})
        # But a wide clip in a film that is only upright gets cut, whatever the pack is made for.
        wide = {**aligned_plan, "board": board_b, "items": [{"id": "clip-1", "job": "video", "shape": "16:9", "seconds": 5}]}
        [said] = timeline.check_aspect_alignment(ws_b, board_b, wide)
        assert "clip-1" in said and "to `9:16`" in said

        # Non-forked board never raises and returns []
        empty_ws = _make_ws(tmp_path / "plain_ws")
        assert timeline.check_aspect_alignment(empty_ws, "b_deadbeef", aligned_plan) == []


class TestCompileAndPersistTimeline:
    def _base_plan(self, board_id: str, *, beats: list[dict], sizes: list[str] | None = None) -> dict:
        return {
            "version": 1,
            "kind": "video",
            "format": "reel",
            "board": board_id,
            "sizes": sizes or ["instagram/reel"],
            "items": [
                {"id": "clip-1", "job": "video", "shape": "9:16", "seconds": 5, "framing": "full",
                 "shots": [{"seconds": 5, "seen": "speaker opens", "camera": "push in"}]},
                {"id": "clip-2", "job": "video", "shape": "9:16", "seconds": 5, "framing": "split",
                 "shots": [{"seconds": 5, "seen": "speaker explains", "camera": "static"}]},
            ],
            "beats": beats,
            "words": [
                {"word": "Three", "start": 0.1, "end": 0.4},
                {"word": "numbers", "start": 0.4, "end": 0.8},
                {"word": "changed", "start": 0.8, "end": 1.2},
                {"word": "*everything", "start": 1.2, "end": 1.6},
                {"word": "today*.", "start": 1.6, "end": 2.0},
            ],
            "audio": {
                "sfx": [{"kind": "whoosh", "at": 4.9}],
            },
            "end_card": {
                "sheet": True,
                "headline": "TRY THE WORKFLOW",
                "cta": "START FREE",
                "bullets": ["FAST SETUP", "API READY"],
                "url": "https://example.com",
            },
        }

    def test_compile_vertical_effectcraft_compatible_timeline_and_determinism(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        run_id = "r_12345678"
        size_rec = frames.size("instagram/reel")
        assert size_rec is not None

        plan = self._base_plan(
            board_id,
            beats=[
                {
                    "id": "b1",
                    "device": "stat",
                    "placement": "room",
                    "start": 5.0,
                    "end": 10.0,
                    "headline": "TOTAL REVENUE",
                    "body": "API",
                    "items": ["PLAN STOLOVA", {"label": "ISO-9001 AUDIT", "value": "99%"}],
                }
            ],
        )
        manifest_rows = {
            "clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 5.0},
            "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 5.0},
            "voice-1": {"id": "m3", "item": "voice-1", "job": "voice", "file": "raw/voice.wav"},
            "music-1": {"id": "m4", "item": "music-1", "job": "music", "file": "raw/bed.mp3"},
        }

        tl1 = timeline.compile_timeline(acc_ws, run_id, plan=plan, manifest_rows=manifest_rows, account=acc, size_record=size_rec)
        tl2 = timeline.compile_timeline(acc_ws, run_id, plan=copy.deepcopy(plan), manifest_rows=manifest_rows, account=acc, size_record=size_rec)

        assert tl1["digest"] == tl2["digest"] and len(tl1["digest"]) == 64
        assert tl1["version"] == timeline.TIMELINE_VERSION
        assert tl1["run_id"] == run_id
        assert tl1["board_id"] == board_id
        assert tl1["needs_html"] is False
        assert tl1["grain"] is False

        # Canvas strictly from size_record
        assert tl1["canvas"]["width"] == 1080
        assert tl1["canvas"]["height"] == 1920
        assert tl1["canvas"]["safe"] == size_rec["safe"]
        assert tl1["canvas"]["fps"] == timeline.DEFAULT_FPS

        # Colours strictly from board look.json
        expected_look = catalog.load_pack("creator-talking-reel")["look"]
        assert tl1["colours"]["accent"] == expected_look["accent"].lower()
        assert tl1["colours"]["ink"] == expected_look["ink"].lower()
        assert tl1["colours"]["paper"] == expected_look["paper"].lower()
        assert tl1["colours"]["on_accent"] in (expected_look["ink"].lower(), expected_look["paper"].lower())
        assert timeline._luminance(tl1["colours"]["hi_dark"]) >= 0.55

        # Bundled shelf fonts resolved (never machine fonts)
        for role in ("display", "carry"):
            font_info = tl1["fonts"][role]
            assert font_info["font"] is not None
            assert font_info["file"] is not None
            assert font_info["sha256"] and len(font_info["sha256"]) == 64
            assert font_info["shelf_path"].startswith("fonts/")
            assert font_info["available"] is True

        # Presenter eye band + voice
        assert tl1["presenter"]["mode"] == "real_person"
        assert tl1["presenter"]["eye_band"] == [0.28, 0.37]
        assert tl1["presenter"]["voice"] == {"strategy": "native"}

        # Beats have sentence-case labels applied while preserving short codes
        beat = tl1["tracks"]["beats"][0]
        assert beat["headline"] == "Total revenue"
        assert beat["body"] == "API"
        assert beat["items"][0] == "Plan stolova"
        assert beat["items"][1]["label"] == "ISO-9001 audit"
        assert beat["needs_html"] is False

        # Captions obey >= 30px at 1080 and stay strictly inside safe box
        safe_l, safe_t, safe_r, safe_b = size_rec["safe"]
        assert len(tl1["tracks"]["captions"]) >= 2
        for cue in tl1["tracks"]["captions"]:
            assert cue["font_px"] >= 30
            bx0, by0, bx1, by1 = cue["position"]["box"]
            assert safe_l <= bx0 < bx1 <= safe_r
            assert safe_t <= by0 < by1 <= safe_b

        # Audio and end card
        audio = tl1["tracks"]["audio"]
        assert audio["voice_file"] == f"runs/{run_id}/raw/voice.wav"
        assert audio["music_file"] == f"runs/{run_id}/raw/bed.mp3"
        assert audio["target_lufs"] == -14.0
        assert audio["music_duck_db"] == -16.0

        end_card = tl1["tracks"]["end_card"]
        assert end_card["enabled"] is True
        assert end_card["push_s"] == timeline.DEFAULT_END_PUSH_S
        assert end_card["headline"] == "Try the workflow"
        assert end_card["cta"] == "Start free"
        assert end_card["bullets"] == ["Fast setup", "Api ready"]
        assert tl1["duration_s"] == 14.0

        # Clean diagnostics on an aligned, well-held, filled timeline
        diag = tl1["diagnostics"]
        assert diag["shape_hold_warnings"] == []
        assert diag["empty_stage_gaps"] == []
        assert diag["aspect_warnings"] == []
        assert diag["beat_count"] == 1
        assert 5.0 in diag["cut_times"]

    def test_needs_html_true_for_screen_beat_or_landscape_canvas(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "saas-product-demo")
        run_id = "r_aabbccdd"
        vertical = frames.size("instagram/reel")
        landscape = frames.size("1920x1080")
        assert vertical and landscape

        screen_plan = self._base_plan(
            board_id,
            beats=[{"id": "b1", "device": "screen", "placement": "room", "start": 5.0, "end": 10.0, "headline": "DASHBOARD"}],
        )
        tl_screen = timeline.compile_timeline(acc_ws, run_id, plan=screen_plan, manifest_rows={}, account=acc, size_record=vertical)
        assert tl_screen["needs_html"] is True
        assert tl_screen["tracks"]["beats"][0]["needs_html"] is True

        plain_beat_plan = self._base_plan(
            board_id,
            beats=[{"id": "b1", "device": "stat", "placement": "room", "start": 5.0, "end": 10.0, "headline": "GROWTH"}],
            sizes=["1920x1080"],
        )
        tl_wide = timeline.compile_timeline(acc_ws, run_id, plan=plain_beat_plan, manifest_rows={}, account=acc, size_record=landscape)
        assert tl_wide["needs_html"] is True
        assert tl_wide["tracks"]["beats"][0]["needs_html"] is False

    def test_a_take_used_twice_keeps_each_framing_scale_and_offset_through_to_the_engine(self, tmp_path):
        """a punch-in and a shifted split band on one take reach the engine as framing dicts, so one take
        gives medium, close-up and split framings with no derived file."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        plan = self._base_plan(board_id, beats=[])
        plan["edit"] = {"visuals": [
            {"id": "v1", "source": "raw/take.mp4", "start": 0.0, "end": 3.0, "framing": {"shape": "full", "scale": 1.1}},
            {"id": "v2", "source": "raw/desk.mp4", "start": 3.0, "end": 5.0, "framing": "full"},
            {"id": "v3", "source": "raw/take.mp4", "start": 5.0, "end": 9.0, "in_s": 5.0,
             "framing": {"shape": "split", "scale": 1.35, "offset_px": -212}},
        ]}

        tl = timeline.compile_timeline(acc_ws, "r_0000000a", plan=plan, manifest_rows={}, account=acc,
                                       size_record=frames.size("instagram/reel"))

        assert [v["framing"] for v in tl["tracks"]["visuals"]] == [
            {"shape": "full", "scale": 1.1, "offset_px": 0.0}, "full", {"shape": "split", "scale": 1.35, "offset_px": -212.0}]
        cmds = video_engine.build_effectcraft_commands(tl)
        sets = {(c["params"]["layer"], c["params"]["path"]): c["params"]["value"] for c in cmds if c["command"] == "prop.set"}
        assert sets[("clip00.take.mp4", "transform/scale")] == [110.0, 110.0]
        assert sets[("clip02.take.mp4", "transform/scale")] == [135.0, 135.0]
        assert sets[("clip02.take.mp4", "transform/position")] == [540.0, 748.0]
        assert [c["params"]["layer"] for c in cmds if c["command"] == "layer.addMask"] == ["clip02.take.mp4"]   # the split band

        plan["edit"]["visuals"][2]["framing"] = {"shape": "full", "scale": "cu"}
        with pytest.raises(Refused, match="framing `scale` is a number"):
            timeline.compile_timeline(acc_ws, "r_0000000b", plan=plan, manifest_rows={}, account=acc,
                                      size_record=frames.size("instagram/reel"))

    def test_caption_font_px_scales_with_canvas_and_clamps_tiny_requests(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        size_1080 = frames.size("1080x1920")
        size_4k = frames.size("2160x3840")
        assert size_1080 and size_4k

        plan = self._base_plan(board_id, beats=[], sizes=["1080x1920"])
        plan["caption_font_px"] = 10  # way too tiny!

        tl_1080 = timeline.compile_timeline(acc_ws, "r_00000001", plan=plan, manifest_rows={}, account=acc, size_record=size_1080)
        assert all(c["font_px"] >= 30 for c in tl_1080["tracks"]["captions"])

        plan_4k = {**plan, "sizes": ["2160x3840"]}
        tl_4k = timeline.compile_timeline(acc_ws, "r_00000002", plan=plan_4k, manifest_rows={}, account=acc, size_record=size_4k)
        assert all(c["font_px"] >= 60 for c in tl_4k["tracks"]["captions"])

    def test_captions_sit_on_the_seam_that_a_scene_draws(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        reel = frames.size("instagram/reel")
        plan = {**self._base_plan(board_id, beats=[]), "items": [self._base_plan(board_id, beats=[])["items"][0]]}   # no split of its own

        def heights(one: dict) -> list:
            return [c["position"]["y"] for c in timeline.compile_timeline(
                acc_ws, "r_00000001", plan=one, manifest_rows={}, account=acc, size_record=reel)["tracks"]["captions"]]

        assert heights({**plan, "seam": 0.375}) == [720, 720, 720]
        assert heights({**plan, "seam": [[0, 0.375], [1.0, 0.25]]}) == [720, 720, 480], "each on the seam in force at its start"
        assert heights(plan) == [1189, 1189, 1189], "without a seam the captions keep to the foot of the safe box"

    def test_captions_keep_speech_items_script_spelling(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        heard = [("On", 0.0, 0.2), ("Open", 0.2, 0.5), ("Clips", 0.5, 0.8), ("you", 0.9, 1.0), ("paste", 1.0, 1.3), ("it", 1.3, 1.5)]
        transcript = acc_ws.path("inbox/talk.json")
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(json.dumps({"words": [{"word": w, "start": s, "end": e} for w, s, e in heard]}))
        plan = {k: v for k, v in self._base_plan(board_id, beats=[]).items() if k != "words"}
        talk = {"id": "talk", "job": "speech", "source": "inbox/talk.wav"}

        def captions(item: dict) -> list[str]:
            one = {**plan, "items": [*plan["items"], item]}
            done = timeline.compile_timeline(acc_ws, "r_00000001", plan=one, manifest_rows={"talk": {"job": "speech", "file": "inbox/talk.json"}},
                                             account=acc, size_record=frames.size("instagram/reel"))
            return [c["text"] for c in done["tracks"]["captions"]]

        assert captions({**talk, "says": "On OpenClips, you paste it."}) == ["On OpenClips,", "you paste it."]
        assert captions(talk) == ["On Open Clips", "you paste it"], "without its script, as heard"

    def test_rejects_path_traversal_in_manifest_or_end_card(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        size_rec = frames.size("instagram/reel")
        assert size_rec is not None

        plan = self._base_plan(board_id, beats=[])
        with pytest.raises(Refused):
            timeline.compile_timeline(
                acc_ws,
                "r_bad00001",
                plan=plan,
                manifest_rows={"clip-1": {"job": "video", "file": "../../etc/passwd", "seconds": 5.0}},
                account=acc,
                size_record=size_rec,
            )

        bad_end = copy.deepcopy(plan)
        bad_end["end_card"]["logo_file"] = "/etc/hosts"
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_bad00002", plan=bad_end, manifest_rows={}, account=acc, size_record=size_rec)

    def test_save_and_read_timeline_roundtrip(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        run_id = "r_cafe0001"
        assert timeline.read_timeline(acc_ws, run_id) is None

        size_rec = frames.size("instagram/reel")
        assert size_rec is not None
        plan = self._base_plan(board_id, beats=[])
        compiled = timeline.compile_timeline(acc_ws, run_id, plan=plan, manifest_rows={}, account=acc, size_record=size_rec)

        saved_path = timeline.save_timeline(acc_ws, run_id, compiled)
        assert saved_path == acc_ws.path("runs", run_id, "timeline.json")
        assert saved_path.is_file()

        loaded = timeline.read_timeline(acc_ws, run_id)
        assert loaded == compiled
        assert loaded["digest"] == compiled["digest"]

        # Mismatched run_id or bad version rejected on save
        with pytest.raises(ValueError):
            timeline.save_timeline(acc_ws, "r_other999", compiled)
        with pytest.raises(ValueError):
            timeline.save_timeline(acc_ws, run_id, {**compiled, "version": 99})

        # Corrupt JSON refused cleanly on read
        acc_ws.write(timeline.timeline_file(acc_ws, run_id), "{not-valid-json")
        with pytest.raises(Refused):
            timeline.read_timeline(acc_ws, run_id)

    def test_cover_blur_timings_card_html_and_diagnostics_wiring(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        size_rec = frames.size("1080x1080")  # mismatches 9:16 forked board!
        assert size_rec is not None

        plan = {
            "version": 1,
            "kind": "video",
            "format": "reel",
            "board": board_id,
            "sizes": ["1080x1080"],
            "items": [
                {"id": "v1", "job": "video", "shape": "1:1", "seconds": 2, "framing": "full",
                 "shots": [{"seconds": 2, "seen": "opening"}]},
                {"id": "v2", "job": "video", "shape": "1:1", "seconds": 5, "framing": "split",
                 "shots": [{"seconds": 5, "seen": "detail"}]},
            ],
            "beats": [
                {"id": "b1", "device": "card", "placement": "full", "start": 2.0, "end": 4.0, "headline": "KEY FEATURE"},
            ],
        }
        tl = timeline.compile_timeline(acc_ws, "r_diag0001", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert tl["needs_html"] is True
        assert tl["tracks"]["beats"][0]["needs_html"] is True
        assert tl["tracks"]["visuals"][0]["transition_out"] == {"kind": "blur_rush", "duration_s": timeline.BLUR_RUSH_S}
        assert tl["tracks"]["visuals"][1]["transition_in"] == {"kind": "blur_settle", "duration_s": timeline.BLUR_SETTLE_S}
        assert len(tl["diagnostics"]["shape_hold_warnings"]) == 1  # v1 full held only 2s < 4s
        assert len(tl["diagnostics"]["empty_stage_gaps"]) == 1     # v2 split uncovered 4.0s -> 7.0s (3s > 1s)
        assert len(tl["diagnostics"]["aspect_warnings"]) >= 1      # 1:1 on 9:16 forked board

    def test_captions_disabled_by_manner_and_exact_logo_asset_on_end_card(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "youtube-editorial")  # captions.enabled: false
        logo_bytes = b"<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'></svg>"
        logo_path = acc_ws.write(acc_ws.path("boards", board_id, "assets", "brand-logo", "logo.svg"), logo_bytes)
        files.save_asset(acc_ws, board_id, {
            "version": files.ASSET_VERSION,
            "id": "brand-logo",
            "kind": files.EXACT,
            "name": "Brand logo",
            "what": "primary wordmark",
            "file": "logo.svg",
            "sha256": files.sha256(logo_path),
            "rights": "mine",
            "by": "tester",
            "at": "2026-11-26T00:00:00Z",
        })
        size_rec = frames.size("1920x1080")
        assert size_rec is not None
        plan = self._base_plan(board_id, beats=[], sizes=["1920x1080"])
        plan["end_card"]["logo_asset"] = "brand-logo"

        tl = timeline.compile_timeline(acc_ws, "r_yt000001", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert tl["tracks"]["captions"] == []  # disabled in youtube-editorial manner.yaml
        assert tl["tracks"]["end_card"]["logo_file"] == f"boards/{board_id}/assets/brand-logo/logo.svg"

    def test_an_end_frame_lies_over_the_last_shot_and_captions_carry_the_boards_ground(self, tmp_path):
        """`sheet: false`: the end frame ends the film over its last shot, with no time after the talk and no cut
        where it starts. Each caption carries what the Board puts behind its words (`ground`). The song can start
        some seconds in (`music_in_s`), so that its own fade ends under the frame."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        style_md = files.style_file(acc_ws, board_id)
        acc_ws.write(style_md, style_md.read_text().replace("ground: box", "ground: none").encode())
        plan = self._base_plan(board_id, beats=[])
        plan["end_card"] = {"sheet": False, "headline": "The address that becomes your home", "url": "harborbay.example", "duration_s": 4.0}
        plan["audio"]["music_in_s"] = 5.0
        rows = {"clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 5.0},
                "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 5.0}}

        tl = timeline.compile_timeline(acc_ws, "r_frame001", plan=plan, manifest_rows=rows, account=acc, size_record=frames.size("instagram/reel"))

        end = tl["tracks"]["end_card"]
        assert (end["sheet"], end["start"], tl["duration_s"]) == (False, 6.0, 10.0)
        assert tl["diagnostics"]["cut_times"] == [5.0]
        assert tl["tracks"]["captions"] and {c["ground"] for c in tl["tracks"]["captions"]} == {"none"}
        assert tl["tracks"]["audio"]["music_in_s"] == 5.0

    def test_upper_safe_captions_stand_at_the_top_of_the_safe_box(self, tmp_path):
        """A Board whose shots keep people in the lower band sets `position: upper-safe`: every caption stands just
        under the top of the size's safe box (the Reels box starts at 270 px)."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        manner = timeline.load_manner(acc_ws, board_id)
        manner["captions"]["position"] = "upper-safe"
        acc_ws.write(catalog.manner_file(acc_ws, board_id), yaml.safe_dump(manner))
        rows = {"clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 5.0},
                "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 5.0}}

        tl = timeline.compile_timeline(acc_ws, "r_upper001", plan=self._base_plan(board_id, beats=[]), manifest_rows=rows,
                                       account=acc, size_record=frames.size("instagram/reel"))

        assert tl["tracks"]["captions"] and {c["position"]["box"][1] for c in tl["tracks"]["captions"]} == {280}

    def test_compile_native_audio_and_per_visual_audio_fields_with_backward_compat(self, tmp_path):
        """Optional `edit.audio.native_audio` and per-visual J/L-cut/gain/mute fields compile cleanly into
        `timeline.json`, while omitting them leaves compiled audio/visuals untouched with identical digests."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        reel = frames.size("instagram/reel")
        assert reel is not None

        rows = {
            "clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 5.0},
            "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 6.0},
        }
        base_plan = {
            "version": 1,
            "kind": "video",
            "format": "reel",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "clip-1", "job": "video", "shape": "9:16", "seconds": 5, "shots": [{"seconds": 5, "seen": "harbour"}]},
                {"id": "clip-2", "job": "video", "shape": "9:16", "seconds": 6, "shots": [{"seconds": 6, "seen": "terrace"}]},
            ],
            "edit": {
                "visuals": [
                    {"id": "clip-1", "start": 0.0, "end": 4.0},
                    {"id": "clip-2", "start": 4.0, "end": 8.0, "in_s": 1.0},
                ],
                "audio": {},
            },
        }

        # 1. Backward compatibility when omitted: no native_audio or visual audio_* keys emitted
        tl_plain = timeline.compile_timeline(acc_ws, "r_nat00001", plan=base_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert "native_audio" not in tl_plain["tracks"]["audio"]
        for vis in tl_plain["tracks"]["visuals"]:
            for key in ("audio_gain_db", "audio_mute", "audio_pre_s", "audio_post_s"):
                assert key not in vis

        # 2. Full explicit native_audio + per-visual audio controls
        rich_plan = copy.deepcopy(base_plan)
        rich_plan["edit"]["audio"]["native_audio"] = {
            "enabled": True,
            "gain_db": -2.5,
            "crossfade_s": 0.05,
            "duck_under_voice_db": -12.0,
            "highpass_hz": 95.0,
        }
        rich_plan["edit"]["visuals"][0].update({"audio_gain_db": 3.0, "audio_post_s": 0.6})
        rich_plan["edit"]["visuals"][1].update({"audio_mute": False, "audio_pre_s": 0.4, "audio_gain_db": -4.5})

        tl_rich = timeline.compile_timeline(acc_ws, "r_nat00002", plan=rich_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_rich["tracks"]["audio"]["native_audio"] == {
            "enabled": True,
            "gain_db": -2.5,
            "crossfade_s": 0.05,
            "duck_under_voice_db": -12.0,
            "highpass_hz": 95.0,
        }
        v0, v1 = tl_rich["tracks"]["visuals"]
        assert v0["audio_gain_db"] == 3.0 and v0["audio_post_s"] == 0.6
        assert "audio_pre_s" not in v0 and "audio_mute" not in v0
        assert v1["audio_mute"] is False and v1["audio_pre_s"] == 0.4 and v1["audio_gain_db"] == -4.5
        assert v1["in_s"] == 1.0

        # 3. Partial native_audio block populates sensible defaults (crossfade_s=0.04, duck=-10.0, highpass=80.0)
        defaults_plan = copy.deepcopy(base_plan)
        defaults_plan["edit"]["audio"]["native_audio"] = {"enabled": True}
        tl_def = timeline.compile_timeline(acc_ws, "r_nat00003", plan=defaults_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_def["tracks"]["audio"]["native_audio"] == {
            "enabled": True,
            "gain_db": 0.0,
            "crossfade_s": 0.04,
            "duck_under_voice_db": -10.0,
            "highpass_hz": 80.0,
        }

        # 4. Invalid native_audio or visual audio field types raise Refused cleanly
        bad_native = copy.deepcopy(base_plan)
        bad_native["edit"]["audio"]["native_audio"] = {"enabled": True, "bogus": 1}
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_nat00004", plan=bad_native, manifest_rows=rows, account=acc, size_record=reel)

        bad_vis = copy.deepcopy(base_plan)
        bad_vis["edit"]["visuals"][0]["audio_pre_s"] = -0.5
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_nat00005", plan=bad_vis, manifest_rows=rows, account=acc, size_record=reel)

    def test_end_card_inherits_board_look_end_frame_and_honors_explicit_overrides(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "saas-product-demo")
        top_ws = acc_ws.top
        rows = {
            "clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 5.0},
            "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 5.0},
        }
        reel = frames.size("instagram/reel")

        # 1. Board defaults to look.end_frame="sheet" -> inherits rising sheet
        assert timeline.load_graphics_look(acc_ws, board_id)["end_frame"] == "sheet"
        plan_default = self._base_plan(board_id, beats=[])
        plan_default["end_card"].pop("sheet", None)
        tl_sheet = timeline.compile_timeline(acc_ws, "r_ef000001", plan=plan_default, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_sheet["tracks"]["end_card"]["mode"] == "sheet"
        assert tl_sheet["tracks"]["end_card"]["sheet"] is True
        assert tl_sheet["tracks"]["end_card"]["start"] == 10.0
        assert tl_sheet["duration_s"] == 14.0

        # 2. Patch Board look.end_frame="minimal_overlay" -> inherited automatically when plan omits sheet/mode
        catalog.patch_board(top_ws, acc["id"], board_id, look_patch={"end_frame": "minimal_overlay"})
        assert timeline.load_graphics_look(acc_ws, board_id)["end_frame"] == "minimal_overlay"
        tl_min = timeline.compile_timeline(acc_ws, "r_ef000002", plan=plan_default, manifest_rows=rows, account=acc, size_record=reel)
        end_min = tl_min["tracks"]["end_card"]
        assert end_min["mode"] == "minimal_overlay"
        assert end_min["sheet"] is False
        assert end_min["start"] == 6.0
        assert end_min["bullets"] == []
        assert end_min["cta"] == ""
        assert tl_min["duration_s"] == 10.0

        # 3. Explicit sheet: True overrides board's minimal_overlay back to rising sheet
        plan_override_sheet = copy.deepcopy(plan_default)
        plan_override_sheet["end_card"]["sheet"] = True
        tl_override = timeline.compile_timeline(acc_ws, "r_ef000003", plan=plan_override_sheet, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_override["tracks"]["end_card"]["mode"] == "sheet"
        assert tl_override["tracks"]["end_card"]["sheet"] is True
        assert tl_override["duration_s"] == 14.0

        # 4. Patch Board look.end_frame="fade_black" -> inherited with 0.6s fade extending after talk
        catalog.patch_board(top_ws, acc["id"], board_id, look_patch={"end_frame": "fade_black"})
        tl_fade = timeline.compile_timeline(acc_ws, "r_ef000004", plan=plan_default, manifest_rows=rows, account=acc, size_record=reel)
        end_fade = tl_fade["tracks"]["end_card"]
        assert end_fade["mode"] == "fade_black"
        assert end_fade["sheet"] is False
        assert end_fade["fade_s"] == 0.6
        assert end_fade["start"] == 10.0
        assert end_fade["bullets"] == []
        assert end_fade["cta"] == ""
        assert tl_fade["duration_s"] == 14.0

        # 5. Explicit sheet: False overrides board's fade_black to minimal_overlay (backward compatibility)
        plan_legacy_false = copy.deepcopy(plan_default)
        plan_legacy_false["end_card"]["sheet"] = False
        tl_legacy = timeline.compile_timeline(acc_ws, "r_ef000005", plan=plan_legacy_false, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_legacy["tracks"]["end_card"]["mode"] == "minimal_overlay"
        assert tl_legacy["tracks"]["end_card"]["sheet"] is False
        assert tl_legacy["duration_s"] == 10.0

        # 6. Explicit mode overrides board look, and invalid mode is refused
        plan_explicit_mode = copy.deepcopy(plan_default)
        plan_explicit_mode["end_card"]["mode"] = "minimal_overlay"
        tl_exp = timeline.compile_timeline(acc_ws, "r_ef000006", plan=plan_explicit_mode, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_exp["tracks"]["end_card"]["mode"] == "minimal_overlay"

        plan_bad_mode = copy.deepcopy(plan_default)
        plan_bad_mode["end_card"]["mode"] = "dissolve_star"
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_ef000007", plan=plan_bad_mode, manifest_rows=rows, account=acc, size_record=reel)

    @pytest.mark.parametrize("ground", ["box", "outline", "none"])
    @pytest.mark.parametrize("stress", ["chip", "accent", "none"])
    def test_captions_compile_board_ground_and_stress_modes(self, tmp_path, ground, stress):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        catalog.patch_board(
            acc_ws.top,
            acc["id"],
            board_id,
            look_patch={"captions": {"ground": ground, "stress": stress}},
        )
        tl = timeline.compile_timeline(
            acc_ws,
            "r_cap00001",
            plan=self._base_plan(board_id, beats=[]),
            manifest_rows={},
            account=acc,
            size_record=frames.size("instagram/reel"),
        )
        caps = tl["tracks"]["captions"]
        assert caps
        assert {c["ground"] for c in caps} == {ground}
        assert {c["stress"] for c in caps} == {stress}
        assert all("motion" not in c for c in caps)   # none set: the renderer picks by ground

    def test_a_boards_caption_motion_reaches_every_caption_and_an_unknown_one_is_refused(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        catalog.patch_board(acc_ws.top, acc["id"], board_id, look_patch={"captions": {"motion": "calm"}})

        tl = timeline.compile_timeline(acc_ws, "r_mot00001", plan=self._base_plan(board_id, beats=[]), manifest_rows={},
                                       account=acc, size_record=frames.size("instagram/reel"))

        assert tl["tracks"]["captions"] and {c["motion"] for c in tl["tracks"]["captions"]} == {"calm"}
        with pytest.raises(Refused):
            catalog.patch_board(acc_ws.top, acc["id"], board_id, look_patch={"captions": {"motion": "bouncy"}})

    def test_optional_edit_grade_compiles_cleanly_with_zero_grain_and_rejects_grain_keys(self, tmp_path):
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        reel = frames.size("instagram/reel")

        # Omitting edit.grade omits grade from timeline and keeps grain=False
        base = self._base_plan(board_id, beats=[])
        tl_plain = timeline.compile_timeline(acc_ws, "r_gr000001", plan=base, manifest_rows={}, account=acc, size_record=reel)
        assert "grade" not in tl_plain
        assert tl_plain["grain"] is False

        # Partial edit.grade fills defaults and compiles into timeline.json
        plan_graded = {
            **base,
            "edit": {"grade": {"contrast": 1.08, "warmth": 0.12}},
        }
        tl_graded = timeline.compile_timeline(acc_ws, "r_gr000002", plan=plan_graded, manifest_rows={}, account=acc, size_record=reel)
        assert tl_graded["grade"] == {"contrast": 1.08, "saturation": 1.0, "warmth": 0.12, "vignette": 20.0}
        assert tl_graded["grain"] is False

        # Rejects film-grain / noise keys or out-of-range values
        for bad_grade in (
            {"grain": 15},
            {"noise": 5},
            {"contrast": 5.0},
            {"saturation": -0.5},
            {"warmth": 2.5},
            {"vignette": 150},
            {"contrast": True},
        ):
            with pytest.raises(Refused):
                timeline.compile_timeline(
                    acc_ws,
                    "r_gr000003",
                    plan={**base, "edit": {"grade": bad_grade}},
                    manifest_rows={},
                    account=acc,
                    size_record=reel,
                )

    def test_nine_tool_dispatch_inherits_look_end_frame_captions_and_grade_into_render(self, tmp_path, monkeypatch):
        from adapters import video_engine
        from core import tools
        from tests import corekit

        ws = corekit.stage(tmp_path / "ws")
        acc_out = tools.call(ws, "account", {"action": "create", "name": "Cinema Brand", "language": "en", "presenter_mode": "footage_only"})
        assert acc_out["ok"]
        acc_id = acc_out["account"]

        fork_out = tools.call(ws, "style", {"action": "fork", "account": acc_id, "pack": "creator-talking-reel"})
        assert fork_out["ok"]
        board_id = fork_out["board"]["id"]

        patch_out = tools.call(ws, "style", {
            "action": "patch",
            "account": acc_id,
            "board": board_id,
            "look_patch": {
                "end_frame": "fade_black",
                "captions": {"ground": "outline", "stress": "accent"},
            },
            "reason": "Set fade_black end frame and outlined accent captions",
        })
        assert patch_out["ok"]

        acc_ws = ws.for_account(acc_id)
        clip_path = acc_ws.path("inbox/clip.mp4")
        clip_path.parent.mkdir(parents=True, exist_ok=True)
        clip_path.write_bytes(b"fake-video-bytes")

        plan_dict = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "clip-1", "job": "video", "shape": "9:16", "resolution": "720p", "seconds": 4,
                 "shots": [{"seconds": 4, "seen": "sunlit courtyard glide"}]},
            ],
            "edit": {
                "visuals": [{"id": "clip-1", "source": "inbox/clip.mp4", "kind": "video", "start": 0.0, "end": 4.0}],
                "words": [
                    {"word": "Calm", "start": 0.2, "end": 0.8},
                    {"word": "*harbour*", "start": 0.8, "end": 1.6},
                    {"word": "light", "start": 1.6, "end": 2.4},
                ],
                "end_card": {
                    "headline": "A quiet place by the sea",
                    "url": "example.com",
                    "duration_s": 3.0,
                },
                "grade": {
                    "contrast": 1.06,
                    "saturation": 0.96,
                    "warmth": 0.1,
                    "vignette": 18,
                },
            },
        }
        # The explicit inbox file replaces clip-1. No generated take belongs in this local edit.
        blocked = tools.call(ws, "plan", {"action": "check", "account": acc_id, "plan": plan_dict})
        assert not blocked["ok"] and blocked["errors"][0]["got"] == ["clip-1"]
        assert "estimate" not in blocked and "run" not in blocked
        plan_dict["items"] = []
        chk = tools.call(ws, "plan", {"action": "check", "account": acc_id, "plan": plan_dict})
        assert chk["ok"], chk["errors"]
        assert chk["estimate"]["rows"] == [] and chk["estimate"]["leaves"] == []
        run_id = chk["run"]["id"]

        captured_tls = []

        def fake_render_timeline(tl, work_dir, out_mp4, *, requested_engine="auto"):
            captured_tls.append(tl)
            Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)
            Path(out_mp4).write_bytes(b"0" * 1024)
            return {
                "engine": "effectcraft",
                "version": "0.25.1",
                "reason": "test",
                "fallback": False,
                "file": str(out_mp4),
                "bytes": 1024,
                "duration_s": tl["duration_s"],
                "width": tl["canvas"]["width"],
                "height": tl["canvas"]["height"],
                "fps": tl["canvas"]["fps"],
            }

        monkeypatch.setattr(video_engine, "render_timeline", fake_render_timeline)
        built = tools.call(ws, "render", {"action": "build", "account": acc_id, "run": run_id, "engine": "auto"})
        assert built["ok"], built["errors"]
        assert len(captured_tls) == 1

        tl = captured_tls[0]
        assert tl["grain"] is False
        assert tl["tracks"]["end_card"]["mode"] == "fade_black"
        assert tl["tracks"]["end_card"]["sheet"] is False
        assert tl["tracks"]["end_card"]["fade_s"] == 0.6
        assert tl["tracks"]["end_card"]["start"] == 4.0
        assert tl["duration_s"] == 7.0
        assert tl["tracks"]["captions"][0]["ground"] == "outline"
        assert tl["tracks"]["captions"][0]["stress"] == "accent"
        assert tl["grade"] == {"contrast": 1.06, "saturation": 0.96, "warmth": 0.1, "vignette": 18.0}

        # Feed the compiled timeline directly into both rendering engine builders to verify end-to-end parity
        ec_cmds = video_engine.build_effectcraft_commands(tl)
        hf_html = video_engine._build_hyperframes_html(tl)
        ec_names = {c["params"].get("name") for c in ec_cmds}
        assert "end.backdrop" in ec_names and "end.ground" not in ec_names
        assert 'id="end-fade" class="end-fade"' in hf_html
        assert 'class="cap outline"' in hf_html
        assert '<span class="cap-stress-accent">harbour</span>' in hf_html
        assert any(c["command"] == "effect.apply" and c["params"]["effect"] == "Color Grading" for c in ec_cmds)
        assert "contrast(1.060)" in hf_html and 'class="grade-vignette"' in hf_html
        # Zero noise/grain emission in either engine
        for c in ec_cmds:
            if c["command"] == "effect.apply":
                eff = str(c["params"]["effect"]).lower()
                assert "grain" not in eff and "noise" not in eff
        assert "feturbulence" not in hf_html.lower() and "film-grain" not in hf_html.lower()

    def test_compile_music_cues_mix_automation_and_manner_native_audio_inheritance(self, tmp_path):
        """Optional `edit.audio.music_cues`, `edit.audio.mix_automation`, and Manner `sound.native_audio`
        compile cleanly into `timeline.json` while keeping legacy single-track plans untouched."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "plain", presenter_mode="footage_only")
        top_ws = acc_ws.top
        reel = frames.size("instagram/reel")
        assert reel is not None

        rows = {
            "clip-1": {"id": "m1", "item": "clip-1", "job": "video", "file": "raw/clip-1.mp4", "seconds": 6.0},
            "clip-2": {"id": "m2", "item": "clip-2", "job": "video", "file": "raw/clip-2.mp4", "seconds": 6.0},
            "bed-1": {"id": "m3", "item": "bed-1", "job": "music", "file": "raw/bed-1.mp3", "seconds": 15.0},
        }
        base_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "clip-1", "job": "video", "shape": "9:16", "seconds": 6, "shots": [{"seconds": 6, "seen": "harbour"}]},
                {"id": "clip-2", "job": "video", "shape": "9:16", "seconds": 6, "shots": [{"seconds": 6, "seen": "terrace"}]},
                {"id": "bed-1", "job": "music", "prompt": "warm coastal piano", "seconds": 15},
            ],
            "edit": {
                "visuals": [
                    {"id": "clip-1", "start": 0.0, "end": 6.0},
                    {"id": "clip-2", "start": 6.0, "end": 12.0},
                ],
                "audio": {},
            },
        }

        # 1. Backward compatibility: omitting music_cues/mix_automation keeps legacy single music_file
        tl_legacy = timeline.compile_timeline(acc_ws, "r_mc000001", plan=base_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_legacy["tracks"]["audio"]["music_file"] == "runs/r_mc000001/raw/bed-1.mp3"
        assert "music_cues" not in tl_legacy["tracks"]["audio"]
        assert "mix_automation" not in tl_legacy["tracks"]["audio"]
        assert "native_audio" not in tl_legacy["tracks"]["audio"]

        # 2. Manner sound.native_audio: "preserve" is inherited when edit.audio.native_audio is omitted
        catalog.patch_board(top_ws, acc["id"], board_id, manner_patch={"sound": {"native_audio": "preserve"}})
        tl_inherited = timeline.compile_timeline(acc_ws, "r_mc000002", plan=base_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_inherited["tracks"]["audio"]["native_audio"] == {
            "enabled": True,
            "gain_db": 0.0,
            "crossfade_s": 0.04,
            "duck_under_voice_db": -10.0,
            "highpass_hz": 80.0,
        }

        # Explicit edit.audio.native_audio.enabled: false overrides Manner preserve
        override_plan = copy.deepcopy(base_plan)
        override_plan["edit"]["audio"]["native_audio"] = {"enabled": False}
        tl_override = timeline.compile_timeline(acc_ws, "r_mc000003", plan=override_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert tl_override["tracks"]["audio"]["native_audio"]["enabled"] is False

        # Manner sound.native_audio: "mute" keeps native_audio disabled when omitted
        catalog.patch_board(top_ws, acc["id"], board_id, manner_patch={"sound": {"native_audio": "mute"}})
        tl_muted = timeline.compile_timeline(acc_ws, "r_mc000004", plan=base_plan, manifest_rows=rows, account=acc, size_record=reel)
        assert "native_audio" not in tl_muted["tracks"]["audio"]

        # 3. Compile multi-cue music_cues (resolving both item ref and workspace path) and mix_automation
        cued_plan = copy.deepcopy(base_plan)
        cued_plan["edit"]["audio"] = {
            "music_cues": [
                {"file": "inbox/act2.wav", "from_s": 8.0, "at_s": 6.0, "duration_s": 6.0, "gain_db": 1.5, "fade_in_s": 0.8, "fade_out_s": 1.2},
                {"file": "bed-1", "from_s": 2.0, "at_s": 0.0, "duration_s": 6.5, "gain_db": -2.0, "fade_in_s": 0.4, "fade_out_s": 0.8},
            ],
            "mix_automation": [
                {"stem": "music", "start_s": 4.0, "end_s": 7.0, "attack_s": 0.4, "release_s": 0.5, "gain_db": -12.0, "reason": "harbour water reveal"},
                {"stem": "native", "start_s": 4.5, "end_s": 6.5, "attack_s": 0.2, "release_s": 0.3, "gain_db": 3.0, "reason": "lift foley"},
            ],
        }
        tl_cued = timeline.compile_timeline(acc_ws, "r_mc000005", plan=cued_plan, manifest_rows=rows, account=acc, size_record=reel)
        audio = tl_cued["tracks"]["audio"]
        assert audio["music_file"] is None
        assert len(audio["music_cues"]) == 2
        # Ordered deterministically by at_s, resolving item id `bed-1` to its manifest path
        assert audio["music_cues"][0] == {
            "file": "runs/r_mc000005/raw/bed-1.mp3",
            "from_s": 2.0,
            "at_s": 0.0,
            "duration_s": 6.5,
            "gain_db": -2.0,
            "fade_in_s": 0.4,
            "fade_out_s": 0.8,
        }
        assert audio["music_cues"][1]["file"].endswith("inbox/act2.wav")
        assert audio["music_cues"][1]["from_s"] == 8.0
        assert audio["music_cues"][1]["at_s"] == 6.0
        assert len(audio["mix_automation"]) == 2
        assert audio["mix_automation"][0] == {
            "stem": "music",
            "start_s": 4.0,
            "end_s": 7.0,
            "attack_s": 0.4,
            "release_s": 0.5,
            "gain_db": -12.0,
            "reason": "harbour water reveal",
        }

        # 4. Invalid music_cues or mix_automation raise Refused cleanly
        bad_auto = copy.deepcopy(base_plan)
        bad_auto["edit"]["audio"]["mix_automation"] = [{"stem": "music", "start_s": 5.0, "end_s": 3.0, "gain_db": -6.0}]
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_mc000006", plan=bad_auto, manifest_rows=rows, account=acc, size_record=reel)

        bad_cue = copy.deepcopy(base_plan)
        bad_cue["edit"]["audio"]["music_cues"] = [{"file": "../escape.wav", "at_s": 0.0}]
        with pytest.raises(Refused):
            timeline.compile_timeline(acc_ws, "r_mc000007", plan=bad_cue, manifest_rows=rows, account=acc, size_record=reel)

    def test_kind_only_sfx_resolves_from_kit_and_respects_manner_sfx_policy(self, tmp_path):
        """Kind-only SFX entries resolve deterministically from `kit/sounds/` under
        `kit_allowed`/`minimal`, fail on unknown Kit kind, and reject cleanly under `diegetic_only`/`none`."""
        acc_ws, acc, board_id = _setup_forked_account(tmp_path, "creator-talking-reel")
        top_ws = acc_ws.top
        reel = frames.size("instagram/reel")
        assert reel is not None

        base = self._base_plan(board_id, beats=[])
        base["audio"] = {
            "sfx": [
                {"kind": "whoosh", "at": 4.0},
                {"kind": "riser", "at": 7.5},
                {"kind": "whoosh-2", "at": 1.5},
            ],
        }

        # 1. Default kit_allowed and explicit minimal resolve deterministically from kit/sounds/
        for policy in ("kit_allowed", "minimal"):
            catalog.patch_board(top_ws, acc["id"], board_id, manner_patch={"sound": {"sfx_policy": policy}})
            tl = timeline.compile_timeline(acc_ws, "r_sfx00001", plan=base, manifest_rows={}, account=acc, size_record=reel)
            sfx = tl["tracks"]["audio"]["sfx"]
            assert [s["at"] for s in sfx] == [1.5, 4.0, 7.5]
            assert [s["kit_sound"] for s in sfx] == ["whoosh-2", "whoosh-1", "riser"]
            assert [s["file"] for s in sfx] == [
                "kit/sounds/whoosh-2.wav",
                "kit/sounds/whoosh-1.wav",
                "kit/sounds/riser.wav",
            ]
            assert all(len(s["sha256"]) == 64 for s in sfx)

        # Unknown Kit kind refused cleanly with allowed kinds list
        unknown_plan = copy.deepcopy(base)
        unknown_plan["audio"] = {"sfx": [{"kind": "spaceship_honk", "at": 2.0}]}
        with pytest.raises(Refused) as exc_unknown:
            timeline.compile_timeline(acc_ws, "r_sfx00002", plan=unknown_plan, manifest_rows={}, account=acc, size_record=reel)
        assert exc_unknown.value.errors[0]["class"] == "reference"
        assert "whoosh" in exc_unknown.value.errors[0]["allowed"]
        assert "riser" in exc_unknown.value.errors[0]["allowed"]

        # 2. diegetic_only and none reject kind-only SFX cleanly
        for strict_policy in ("diegetic_only", "none"):
            catalog.patch_board(top_ws, acc["id"], board_id, manner_patch={"sound": {"sfx_policy": strict_policy}})
            with pytest.raises(Refused) as exc_policy:
                timeline.compile_timeline(acc_ws, "r_sfx00003", plan=base, manifest_rows={}, account=acc, size_record=reel)
            assert exc_policy.value.errors[0]["class"] == "policy"
            assert strict_policy in exc_policy.value.errors[0]["rule"]

            # Explicit workspace file SFX still compiles cleanly under diegetic_only/none
            explicit_plan = copy.deepcopy(base)
            explicit_plan["audio"] = {"sfx": [{"file": "inbox/harbour-bell.wav", "at": 3.0}]}
            tl_exp = timeline.compile_timeline(acc_ws, "r_sfx00004", plan=explicit_plan, manifest_rows={}, account=acc, size_record=reel)
            assert tl_exp["tracks"]["audio"]["sfx"][0]["file"].endswith("inbox/harbour-bell.wav")
            assert "kit_sound" not in tl_exp["tracks"]["audio"]["sfx"][0]





def test_inline_keyword_marks_stress_their_words_and_a_caption_carries_its_motion():
    """`*keyword*` in a caption's text stresses the marked words: the text loses the marks and the cue's own words
    keep their fields. `motion` comes from the cue, else the plan's `caption_motion`, else the Board; with none set
    the cue carries none (the renderer picks by ground). An unknown motion is refused."""
    manner = {"captions": {"enabled": True, "words_per_block": 3, "position": "upper-safe", "style": "bare-serif-editorial"}}
    graphics = {"captions": {"ground": "none", "stress": "accent"}}
    plan = {"captions": [
        {"text": "An unspoiled *coastal* escape", "start": 0.3, "end": 2.8},
        {"text": "The address that *becomes your home*", "start": 3.0, "end": 5.0, "motion": "calm",
         "words": [{"text": "The", "start": 3.0}, {"text": "address"}, {"text": "that"}, {"text": "becomes"}, {"text": "your"}, {"text": "home"}]},
        {"text": "No marks here", "start": 5.0, "end": 6.0}]}
    size = {"width": 1080, "height": 1920, "safe": [96, 270, 984, 1500]}

    cues = timeline._compile_captions(plan, manner, graphics, **size)

    assert [c["text"] for c in cues] == ["An unspoiled coastal escape", "The address that becomes your home", "No marks here"]
    assert cues[0]["words"] == [{"text": "An"}, {"text": "unspoiled"}, {"text": "coastal", "stress": True}, {"text": "escape"}]
    assert [bool(w.get("stress")) for w in cues[1]["words"]] == [False, False, False, True, True, True]
    assert cues[1]["words"][0] == {"text": "The", "start": 3.0} and cues[2]["words"] == []
    assert [c.get("motion") for c in cues] == [None, "calm", None]
    assert [c["motion"] for c in timeline._compile_captions({**plan, "caption_motion": "kinetic"}, manner, graphics, **size)] == ["kinetic", "calm", "kinetic"]
    board = {"captions": {**graphics["captions"], "motion": "editorial"}}
    assert [c["motion"] for c in timeline._compile_captions(plan, manner, board, **size)] == ["editorial", "calm", "editorial"]
    for bad in ({**plan, "caption_motion": "bouncy"}, {"captions": [{"text": "Hi *there*", "start": 0.0, "end": 1.0, "motion": "wobble"}]}):
        with pytest.raises(Refused):
            timeline._compile_captions(bad, manner, graphics, **size)
