"""Unit tests for Phase 3, Slice 3.1: YouTube Long-Form 16:9 Multi-Chapter Pipeline.

Covers:
- `packs/sizes/youtube.yaml` (`youtube/video-1080p`, `youtube/video-4k`)
- `packs/formats/long-episode.md` loading, guide rendering, and `core.plans.check`
- `core/chapters.py` (`compile_episode`, `format_chapter_timestamps`, `audit_longform_pacing`,
  `save_episode`, `read_episode`)
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

import validate
from adapters import host
from core import accounts, catalog, chapters, data, frames, plans, tools
from core.answer import Refused
from core.workspace import Workspace
from tests import corekit
from tests.corekit import ROOT


def _make_ws(root: Path) -> Workspace:
    return Workspace(root, host.Local(root))


def _setup_youtube_account(tmp_path: Path, slug: str = "youtube-editorial"):
    ws = _make_ws(tmp_path / "ws")
    acc, _ = accounts.create(
        ws,
        name="Longform Channel",
        language="en",
        presenter_mode="real_person",
        voice={"strategy": "native"},
    )
    forked = catalog.fork_pack(ws, acc["id"], slug)
    acc_ws = ws.for_account(acc["id"])
    return acc_ws, acc, forked["board"]


# --- 1. YouTube 16:9 landscape size records -----------------------------------------------------


class TestYouTubeLandscapeSizes:
    def test_video_1080p_and_4k_sizes_load_and_pass_validator(self):
        assert validate.check_sizes(ROOT) == []

        hd = frames.size("youtube/video-1080p")
        assert hd is not None and hd["name"] == "youtube/video-1080p"
        assert hd["px"] == [1920, 1080]
        assert hd["shape"] == "16:9"
        assert hd["safe"] == [96, 54, 1824, 972]
        assert hd["seen_at"] == [640, 360]
        assert hd["min_cap"] == 32
        assert len(hd["covered"]) == 2
        assert hd["covered"][0]["box"] == [0, 990, 1920, 1080]
        assert hd["covered"][1]["box"] == [1660, 0, 1920, 110]
        assert hd["safe"][3] < hd["covered"][0]["box"][1], "safe box clears bottom scrub bar"
        assert len(hd["evidence"]) > 80 and "2026" in hd["evidence"]

        uhd = frames.size("youtube/video-4k")
        assert uhd is not None and uhd["name"] == "youtube/video-4k"
        assert uhd["px"] == [3840, 2160]
        assert uhd["shape"] == "16:9"
        assert uhd["safe"] == [192, 108, 3648, 1944]
        assert uhd["seen_at"] == [640, 360]
        assert uhd["min_cap"] == 64
        assert len(uhd["covered"]) == 2
        assert uhd["covered"][0]["box"] == [0, 1980, 3840, 2160]
        assert uhd["covered"][1]["box"] == [3320, 0, 3840, 220]
        assert uhd["safe"][3] < uhd["covered"][0]["box"][1], "4K safe box clears bottom scrub bar"
        assert len(uhd["evidence"]) > 80 and "2026" in uhd["evidence"]

        # Existing entries stay intact
        assert frames.size("youtube/thumbnail")["px"] == [1280, 720]
        assert frames.size("youtube/shorts")["px"] == [1080, 1920]


# --- 2. long-episode format pack & plan check ---------------------------------------------------


class TestLongEpisodeFormat:
    def test_format_pack_loads_and_passes_gate(self):
        assert validate.check_formats(ROOT) == []
        fmt = data.format("long-episode")
        assert fmt is not None
        assert fmt["format"] == "long-episode"
        assert fmt["kind"] == "video"
        assert fmt["videos"] == [0, 30]
        assert fmt["parts"] == ["hook", "chapters", "pacing", "visuals", "screens", "captions", "sound", "look", "ending"]
        assert "still_max_s: 7.0" in fmt["evidence"]
        assert "packs/edits/" not in fmt["evidence"]
        assert "youtube/video-1080p" in fmt["body"]
        assert "youtube/video-4k" in fmt["body"]

    def test_plan_check_accepts_16_9_multi_chapter_long_episode(self, tmp_path, monkeypatch):
        corekit.easel(monkeypatch, tmp_path / "registry", corekit.SHAPES)
        corekit.press(monkeypatch)
        ws = corekit.stage(tmp_path / "ws")
        board = tools.call(ws, "style", {"action": "new", "name": "Editorial Studio"})["board"]["id"]

        plan = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board,
            "sizes": ["youtube/video-1080p"],
            "items": [
                {
                    "id": "ch1-hook",
                    "job": "video",
                    "seconds": 6,
                    "shape": "16:9",
                    "resolution": "720p",
                    "shots": [{"seconds": 6, "seen": "Presenter opens the studio walkthrough.", "camera": "slow push in"}],
                },
                {
                    "id": "ch2-screen",
                    "job": "video",
                    "seconds": 6,
                    "shape": "16:9",
                    "resolution": "720p",
                    "shots": [{"seconds": 6, "seen": "Hands navigate the dashboard on a wide monitor.", "camera": "static"}],
                },
                {
                    "id": "ch3-outro",
                    "job": "video",
                    "seconds": 6,
                    "shape": "16:9",
                    "resolution": "720p",
                    "shots": [{"seconds": 6, "seen": "Presenter summarizes key takeaways.", "camera": "slow pull back"}],
                },
            ],
            "edit": {
                "chapters": [
                    {"id": "intro", "title": "The core bottleneck", "opener": {"device": "title", "duration_s": 2.5}, "item_ids": ["ch1-hook"]},
                    {
                        "id": "walkthrough",
                        "title": "Interactive UI walkthrough",
                        "opener": {"device": "title", "duration_s": 2.5},
                        "item_ids": ["ch2-screen"],
                        "beats": [{"id": "ui-1", "device": "screen", "placement": "room", "start": 2.5, "end": 6.0, "headline": "Live metrics"}],
                    },
                    {"id": "conclusion", "title": "Next steps", "opener": {"device": "title", "duration_s": 2.5}, "item_ids": ["ch3-outro"]},
                ],
                "end_card": {"headline": "TRY THE WORKFLOW", "cta": "START FREE", "url": "https://example.com"},
            },
        }

        checked = plans.check(ws, plan)
        assert checked["errors"] == [], checked["errors"]
        assert len(checked["paid"]) == 3

        # 4K target size also validates cleanly on 16:9 edited video plans
        checked_4k = plans.check(ws, {**plan, "sizes": ["youtube/video-4k"]})
        assert checked_4k["errors"] == [], checked_4k["errors"]


# --- 3. Multi-chapter episode compiler & digest caching -----------------------------------------


def _three_chapter_plan(board_id: str) -> dict:
    return {
        "version": 1,
        "kind": "video",
        "format": "long-episode",
        "board": board_id,
        "sizes": ["youtube/video-1080p"],
        "items": [],
        "edit": {
            "audio": {
                "voice_file": "raw/voice.wav",
                "music_file": "raw/bed.mp3",
            },
            "chapters": [
                {
                    "id": "hook",
                    "title": "Why builds slow down",
                    "opener": {"device": "title", "duration_s": 2.5},
                    "visuals": [
                        {"id": "h-a", "source": "raw/h-a.mp4", "kind": "video", "start": 0.0, "end": 6.0, "framing": "full"},
                        {"id": "h-b", "source": "raw/h-b.mp4", "kind": "video", "start": 6.0, "end": 12.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "h-stat", "device": "stat", "placement": "room", "start": 6.0, "end": 12.0, "headline": "THREE KEY METRICS"},
                    ],
                },
                {
                    "id": "walkthrough",
                    "title": "Interactive dashboard demo",
                    "opener": {"device": "title", "duration_s": 2.5},
                    "visuals": [
                        {"id": "w-a", "source": "raw/w-a.mp4", "kind": "video", "start": 0.0, "end": 6.0, "framing": "split"},
                        {"id": "w-b", "source": "raw/w-b.mp4", "kind": "video", "start": 6.0, "end": 12.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "w-ui-1", "device": "screen", "placement": "room", "start": 2.5, "end": 7.5, "headline": "LIVE PIPELINE VIEW"},
                        {"id": "w-ui-2", "device": "screen", "placement": "room", "start": 7.5, "end": 12.0, "headline": "CACHE HIT RATE"},
                    ],
                },
                {
                    "id": "conclusion",
                    "title": "Summary and next steps",
                    "opener": {"device": "title", "duration_s": 2.5},
                    "visuals": [
                        {"id": "c-a", "source": "raw/c-a.mp4", "kind": "video", "start": 0.0, "end": 6.0, "framing": "full"},
                        {"id": "c-b", "source": "raw/c-b.mp4", "kind": "video", "start": 6.0, "end": 12.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "c-list", "device": "list", "placement": "room", "start": 6.0, "end": 12.0, "headline": "ROLLOUT CHECKLIST"},
                    ],
                },
            ],
            "end_card": {
                "headline": "SHIP FASTER TODAY",
                "cta": "SUBSCRIBE",
                "bullets": ["MULTI CHAPTER", "API READY"],
                "url": "https://example.com",
            },
        },
    }


class TestCompileEpisode:
    def test_compiles_three_chapter_16_9_episode_with_final_end_card_only(self, tmp_path):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        run_id = "r_ep000001"
        plan = _three_chapter_plan(board_id)

        ep = chapters.compile_episode(
            acc_ws,
            run_id,
            plan=plan,
            manifest_rows={},
            account=acc,
            size_record=size_rec,
        )

        assert ep["version"] == chapters.EPISODE_VERSION
        assert ep["run_id"] == run_id
        assert ep["board_id"] == board_id
        assert ep["format"] == "long-episode"
        assert ep["size"] == "youtube/video-1080p"
        assert ep["canvas"]["width"] == 1920 and ep["canvas"]["height"] == 1080
        assert ep["needs_html"] is True
        assert ep["master_lufs"] == -14.0
        assert len(ep["digest"]) == 64

        assert len(ep["chapters"]) == 3
        ch1, ch2, ch3 = ep["chapters"]

        assert [c["id"] for c in ep["chapters"]] == ["hook", "walkthrough", "conclusion"]
        assert [c["index"] for c in ep["chapters"]] == [1, 2, 3]
        assert [c["part_file"] for c in ep["chapters"]] == [
            "chapters/01-hook.mp4",
            "chapters/02-walkthrough.mp4",
            "chapters/03-conclusion.mp4",
        ]
        assert [c["opener_device"] for c in ep["chapters"]] == ["title", "title", "title"]

        # Opener beat prepended at 0.0..2.5 on each chapter
        for ch in ep["chapters"]:
            first_beat = ch["timeline"]["tracks"]["beats"][0]
            assert first_beat["id"] == f"opener-{ch['id']}"
            assert first_beat["device"] == "title"
            assert first_beat["start"] == 0.0 and first_beat["end"] == 2.5

        # End card ONLY on the final chapter
        assert ch1["timeline"]["tracks"]["end_card"]["enabled"] is False
        assert ch2["timeline"]["tracks"]["end_card"]["enabled"] is False
        assert ch3["timeline"]["tracks"]["end_card"]["enabled"] is True
        assert ch3["timeline"]["tracks"]["end_card"]["headline"] == "Ship faster today"

        # Cumulative offsets: 12s + 12s + (12s talk + 4s end_card = 16s) = 40.0s
        assert (ch1["start_s"], ch1["end_s"], ch1["duration_s"]) == (0.0, 12.0, 12.0)
        assert (ch2["start_s"], ch2["end_s"], ch2["duration_s"]) == (12.0, 24.0, 12.0)
        assert (ch3["start_s"], ch3["end_s"], ch3["duration_s"]) == (24.0, 40.0, 16.0)
        assert ep["total_duration_s"] == 40.0

        # Screen chapter marks beat needs_html
        screen_beats = [b for b in ch2["timeline"]["tracks"]["beats"] if b["device"] == "screen"]
        assert len(screen_beats) == 2 and all(b["needs_html"] is True for b in screen_beats)

        # Timestamps & pacing audit both clean
        assert ep["timestamps"]["warnings"] == []
        assert ep["timestamps"]["lines"] == [
            "00:00 Why builds slow down",
            "00:12 Interactive dashboard demo",
            "00:24 Summary and next steps",
        ]
        assert ep["pacing_audit"]["ok"] is True
        assert ep["pacing_audit"]["warnings"] == []
        assert ep["pacing_audit"]["opener_devices"] == ["title"]
        assert ep["pacing_audit"]["full_share"] == pytest.approx(12.0 / 36.0, abs=1e-4)

    def test_per_chapter_digest_isolation_on_single_chapter_edit(self, tmp_path):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        plan1 = _three_chapter_plan(board_id)

        ep1 = chapters.compile_episode(acc_ws, "r_cache001", plan=plan1, manifest_rows={}, account=acc, size_record=size_rec)
        ep1_repeat = chapters.compile_episode(
            acc_ws, "r_cache001", plan=copy.deepcopy(plan1), manifest_rows={}, account=acc, size_record=size_rec
        )
        assert ep1["digest"] == ep1_repeat["digest"]
        assert [c["digest"] for c in ep1["chapters"]] == [c["digest"] for c in ep1_repeat["chapters"]]

        # Mutate ONLY chapter 2's beat headline
        plan2 = copy.deepcopy(plan1)
        plan2["edit"]["chapters"][1]["beats"][0]["headline"] = "UPDATED LIVE METRICS"
        ep2 = chapters.compile_episode(acc_ws, "r_cache001", plan=plan2, manifest_rows={}, account=acc, size_record=size_rec)

        assert ep2["chapters"][0]["digest"] == ep1["chapters"][0]["digest"], "chapter 1 stays cached"
        assert ep2["chapters"][1]["digest"] != ep1["chapters"][1]["digest"], "chapter 2 digest invalidates"
        assert ep2["chapters"][2]["digest"] == ep1["chapters"][2]["digest"], "chapter 3 stays cached"
        assert ep2["digest"] != ep1["digest"], "episode digest updates when chapter 2 changes"

    def test_opener_false_omits_opener_beat(self, tmp_path):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        plan = _three_chapter_plan(board_id)
        plan["edit"]["chapters"][0]["opener"] = False

        ep = chapters.compile_episode(acc_ws, "r_cold0001", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert ep["chapters"][0]["opener_device"] is None
        assert not any(b["id"].startswith("opener-") for b in ep["chapters"][0]["timeline"]["tracks"]["beats"])
        # Chapters 2 and 3 still share consistent "title" opener -> no inconsistency warning
        assert ep["pacing_audit"]["opener_devices"] == ["title"]
        assert ep["pacing_audit"]["ok"] is True

    def test_compiles_chapters_from_plan_item_ids_and_manifest_rows(self, tmp_path):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        plan = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board_id,
            "sizes": ["youtube/video-1080p"],
            "items": [
                {"id": "clip-a", "job": "video", "seconds": 10, "shape": "16:9", "resolution": "720p", "shots": [{"seconds": 10, "seen": "Intro"}]},
                {"id": "clip-b", "job": "video", "seconds": 10, "shape": "16:9", "resolution": "720p", "shots": [{"seconds": 10, "seen": "Demo"}]},
                {"id": "clip-c", "job": "video", "seconds": 10, "shape": "16:9", "resolution": "720p", "shots": [{"seconds": 10, "seen": "Outro"}]},
            ],
            "edit": {
                "chapters": [
                    {"id": "intro", "title": "Intro", "item_ids": ["clip-a"]},
                    {"id": "demo", "title": "Demo", "item_ids": ["clip-b"]},
                    {"id": "outro", "title": "Outro", "item_ids": ["clip-c"]},
                ],
            },
        }
        manifest_rows = {
            "clip-a": {"job": "video", "file": "raw/clip-a.mp4", "seconds": 10.0},
            "clip-b": {"job": "video", "file": "raw/clip-b.mp4", "seconds": 10.0},
            "clip-c": {"job": "video", "file": "raw/clip-c.mp4", "seconds": 10.0},
            "voice": {"job": "voice", "file": "raw/voice.wav"},
        }
        ep = chapters.compile_episode(acc_ws, "r_items001", plan=plan, manifest_rows=manifest_rows, account=acc, size_record=size_rec)
        assert [c["duration_s"] for c in ep["chapters"]] == [10.0, 10.0, 10.0]
        assert ep["chapters"][0]["timeline"]["tracks"]["visuals"][0]["source"] == "runs/r_items001/raw/clip-a.mp4"
        assert ep["chapters"][1]["timeline"]["tracks"]["visuals"][0]["source"] == "runs/r_items001/raw/clip-b.mp4"
        assert ep["chapters"][2]["timeline"]["tracks"]["audio"]["voice_file"] == "runs/r_items001/raw/voice.wav"

        # Unknown item_id is refused cleanly
        bad_plan = copy.deepcopy(plan)
        bad_plan["edit"]["chapters"][1]["item_ids"] = ["does-not-exist"]
        with pytest.raises(Refused) as exc_info:
            chapters.compile_episode(acc_ws, "r_items002", plan=bad_plan, manifest_rows=manifest_rows, account=acc, size_record=size_rec)
        assert exc_info.value.errors[0]["class"] == "reference"

    @pytest.mark.parametrize(
        "bad_chapters",
        [
            [],
            "not-a-list",
            [{"id": "intro", "title": "A"}, {"id": "intro", "title": "Duplicate"}],
            [{"id": "../escape", "title": "Traversal"}],
            [{"id": "sub/path", "title": "Slash"}],
            [{"id": "Has Space", "title": "Spaces"}],
            [{"id": "", "title": "Empty"}],
        ],
    )
    def test_refuses_missing_duplicate_or_unsafe_chapter_ids(self, tmp_path, bad_chapters):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        plan = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board_id,
            "sizes": ["youtube/video-1080p"],
            "items": [],
            "edit": {"chapters": bad_chapters},
        }
        with pytest.raises(Refused) as exc_info:
            chapters.compile_episode(acc_ws, "r_bad00001", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert all(err["class"] == "shape" for err in exc_info.value.errors)


# --- 4. Timestamp formatting --------------------------------------------------------------------


class TestFormatChapterTimestamps:
    def test_formats_mm_ss_sorted_and_clean(self):
        out = chapters.format_chapter_timestamps([
            {"id": "part-2", "title": "Live walkthrough", "start_s": 75.0, "duration_s": 45.0},
            {"id": "intro", "title": "Hook & overview", "start_s": 0.0, "duration_s": 75.0},
            {"id": "wrap", "title": "Key takeaways", "start_s": 120.0, "duration_s": 30.0},
        ])
        assert out["warnings"] == []
        assert out["lines"] == [
            "00:00 Hook & overview",
            "01:15 Live walkthrough",
            "02:00 Key takeaways",
        ]
        assert out["text"] == "00:00 Hook & overview\n01:15 Live walkthrough\n02:00 Key takeaways"

    def test_warns_on_fewer_than_three_short_chapter_and_nonzero_start(self):
        out = chapters.format_chapter_timestamps([
            {"id": "intro", "title": "Late start", "start_s": 4.5, "duration_s": 6.0},
            {"id": "outro", "title": "Wrap", "start_s": 10.5, "duration_s": 20.0},
        ])
        assert out["lines"][0] == "00:00 Late start"
        assert any("at least 3" in w for w in out["warnings"])
        assert any("0.0s" in w for w in out["warnings"])
        assert any("10.0s" in w for w in out["warnings"])

        empty = chapters.format_chapter_timestamps([])
        assert empty["text"] == "" and empty["lines"] == [] and len(empty["warnings"]) == 1

    def test_formats_hour_plus_episodes_with_h_mm_ss(self):
        out = chapters.format_chapter_timestamps([
            {"id": "ch1", "title": "Foundations", "start_s": 0.0, "duration_s": 1800.0},
            {"id": "ch2", "title": "Architecture", "start_s": 1800.0, "duration_s": 1925.0},
            {"id": "ch3", "title": "Production rollout", "start_s": 3725.0, "duration_s": 600.0},
        ])
        assert out["warnings"] == []
        assert out["lines"] == [
            "0:00:00 Foundations",
            "0:30:00 Architecture",
            "1:02:05 Production rollout",
        ]


# --- 5. Long-form pacing audit ------------------------------------------------------------------


class TestAuditLongformPacing:
    def test_passes_cleanly_when_all_rules_hold(self):
        clean_chapters = [
            {
                "id": "ch1",
                "opener_device": "title",
                "duration_s": 12.0,
                "visuals": [
                    {"id": "v1", "framing": "full", "start": 0.0, "end": 6.0},
                    {"id": "v2", "framing": "split", "start": 6.0, "end": 12.0},
                ],
                "beats": [{"id": "b1", "start": 6.0, "end": 12.0}],
            },
            {
                "id": "ch2",
                "opener_device": "title",
                "duration_s": 12.0,
                "visuals": [
                    {"id": "v3", "framing": "split", "start": 0.0, "end": 12.0},
                ],
                "beats": [
                    {"id": "b2", "start": 0.0, "end": 6.0},
                    {"id": "b3", "start": 6.0, "end": 12.0},
                ],
            },
        ]
        audit = chapters.audit_longform_pacing(clean_chapters)
        assert audit["ok"] is True
        assert audit["warnings"] == []
        assert audit["full_share"] == 0.25
        assert audit["max_full_run_s"] == 6.0
        assert audit["max_static_span_s"] == 6.0
        assert audit["opener_devices"] == ["title"]

    def test_flags_full_speaker_run_over_15s(self):
        long_full = [
            {
                "id": "ch1",
                "opener_device": "title",
                "duration_s": 18.0,
                "visuals": [
                    {"id": "v1", "framing": "full", "start": 0.0, "end": 6.0},
                    {"id": "v2", "framing": "full", "start": 6.0, "end": 12.0},
                    {"id": "v3", "framing": "full", "start": 12.0, "end": 18.0},
                ],
                "beats": [],
            },
            {
                "id": "ch2",
                "opener_device": "title",
                "duration_s": 24.0,
                "visuals": [
                    {"id": "v4", "framing": "split", "start": 0.0, "end": 8.0},
                    {"id": "v5", "framing": "split", "start": 8.0, "end": 16.0},
                    {"id": "v6", "framing": "split", "start": 16.0, "end": 24.0},
                ],
                "beats": [],
            },
        ]
        audit = chapters.audit_longform_pacing(long_full)
        assert audit["ok"] is False
        assert audit["max_full_run_s"] == 18.0
        assert audit["full_share"] < 0.60
        assert any("15.0s" in w and "full-speaker run" in w for w in audit["warnings"])

    def test_flags_full_speaker_share_over_60_percent(self):
        heavy_full = [
            {
                "id": "ch1",
                "opener_device": "title",
                "duration_s": 10.0,
                "visuals": [
                    {"id": "v1", "framing": "full", "start": 0.0, "end": 7.0},
                    {"id": "v2", "framing": "split", "start": 7.0, "end": 10.0},
                ],
                "beats": [],
            },
            {
                "id": "ch2",
                "opener_device": "title",
                "duration_s": 10.0,
                "visuals": [
                    {"id": "v3", "framing": "full", "start": 0.0, "end": 7.0},
                    {"id": "v4", "framing": "split", "start": 7.0, "end": 10.0},
                ],
                "beats": [],
            },
        ]
        audit = chapters.audit_longform_pacing(heavy_full)
        assert audit["ok"] is False
        assert audit["full_share"] == 0.7
        assert audit["max_full_run_s"] == 7.0
        assert any("60%" in w and "Full-speaker share" in w for w in audit["warnings"])

    def test_flags_static_visual_span_over_8s_without_beat_transition(self):
        static_ch = [
            {
                "id": "ch1",
                "opener_device": "title",
                "duration_s": 12.0,
                "visuals": [{"id": "still-1", "framing": "split", "start": 0.0, "end": 12.0}],
                "beats": [],
            }
        ]
        audit = chapters.audit_longform_pacing(static_ch)
        assert audit["ok"] is False
        assert audit["max_static_span_s"] == 12.0
        assert any("re-energize" in w and "still-1" in w for w in audit["warnings"])

    def test_flags_mixed_chapter_opener_devices(self):
        mixed = [
            {
                "id": "ch1",
                "opener_device": "title",
                "duration_s": 10.0,
                "visuals": [{"id": "v1", "framing": "split", "start": 0.0, "end": 5.0}, {"id": "v2", "framing": "split", "start": 5.0, "end": 10.0}],
                "beats": [],
            },
            {
                "id": "ch2",
                "opener_device": "stat",
                "duration_s": 10.0,
                "visuals": [{"id": "v3", "framing": "split", "start": 0.0, "end": 5.0}, {"id": "v4", "framing": "split", "start": 5.0, "end": 10.0}],
                "beats": [],
            },
        ]
        audit = chapters.audit_longform_pacing(mixed)
        assert audit["ok"] is False
        assert audit["opener_devices"] == ["title", "stat"]
        assert any("Inconsistent chapter opener" in w for w in audit["warnings"])


# --- 6. Persistence & workspace confinement -----------------------------------------------------


class TestSaveAndReadEpisode:
    def test_save_and_read_episode_roundtrip_and_confinement(self, tmp_path):
        acc_ws, acc, board_id = _setup_youtube_account(tmp_path)
        size_rec = frames.size("youtube/video-1080p")
        assert size_rec is not None
        run_id = "r_save0001"
        assert chapters.read_episode(acc_ws, run_id) is None

        ep = chapters.compile_episode(
            acc_ws,
            run_id,
            plan=_three_chapter_plan(board_id),
            manifest_rows={},
            account=acc,
            size_record=size_rec,
        )
        ep_path, txt_path = chapters.save_episode(acc_ws, run_id, ep)

        assert ep_path == acc_ws.path("runs", run_id, "episode.json")
        assert txt_path == acc_ws.path("runs", run_id, "chapters.txt")
        assert ep_path.is_file() and txt_path.is_file()

        txt = acc_ws.read_text(txt_path)
        assert txt.strip() == ep["timestamps"]["text"]
        assert txt.startswith("00:00 ")

        loaded = chapters.read_episode(acc_ws, run_id)
        assert loaded == ep
        assert loaded["digest"] == ep["digest"]

        # Reject mismatched run_id, bad version, or path traversal
        with pytest.raises(ValueError):
            chapters.save_episode(acc_ws, "r_other999", ep)
        with pytest.raises(ValueError):
            chapters.save_episode(acc_ws, run_id, {**ep, "version": 99})
        with pytest.raises(ValueError):
            chapters.episode_file(acc_ws, "../../outside")
        with pytest.raises(ValueError):
            chapters.chapters_txt_file(acc_ws, "../outside")

        # Corrupt JSON refused cleanly on read
        acc_ws.write(chapters.episode_file(acc_ws, run_id), "{broken-json")
        with pytest.raises(Refused):
            chapters.read_episode(acc_ws, run_id)


def _episode_on_moments(tmp_path, second: dict):
    """Two chapters of 4 s under one voice. Its script marks `turn` in the second chapter, at 6 s."""
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Moments"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "prompts-kit"})["board"]["id"]
    ws = ws.for_account(account)
    said = "one two three four five six seven eight".split()
    ws.write_json(ws.path("inbox", "words.json"), {"words": [{"word": w, "start": float(n), "end": n + .8} for n, w in enumerate(said)]})
    shown = lambda name, start, end: {"id": name, "start": start, "end": end, "widget": "glass-title", "widget_vars": {"headline": name}}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "items": [], "sizes": ["instagram/reel"],
            "edit": {"script": "one @{start!} two three four five six @{turn!} seven eight", "audio": {"speech_file": "inbox/words.json"},
                     "chapters": [{"id": "a", "title": "A", "beats": [shown("a1", 0, 4)]},
                                  {"id": "b", "title": "B", "beats": [shown("b1", 0, 2), shown("b2", 2, 4)], **second}]}}
    made = chapters.compile_episode(ws, "r_moments001", plan=plan, manifest_rows={}, size_record=frames.size("1080x1920"))
    first, last = made["chapters"]
    return first["duration_s"], last["timeline"]["tracks"], made


def test_a_moment_of_the_episode_is_counted_from_the_start_of_its_chapter(tmp_path):
    starts, tracks, made = _episode_on_moments(tmp_path, {
        "joins": [{"kind": "page", "at_moment": "turn"}],
        "audio": {"sfx": [{"kind": "data-pop-1", "hit_moment": "turn"}]}})
    cue, = tracks["audio"]["sfx"]
    assert tracks["joins"][0]["at"] == pytest.approx(6.0 - starts, abs=.3)
    assert cue["hit_at"] == tracks["joins"][0]["at"]
    assert made["audio"]["sfx"][0]["hit_at"] == pytest.approx(6.0, abs=.3)      # and lands on the word in the episode


@pytest.mark.parametrize("second", [{"joins": [{"kind": "page", "at_moment": "start"}]},
                                    {"audio": {"sfx": [{"kind": "data-pop-1", "hit_moment": "start"}]}}])
def test_a_moment_that_another_chapter_speaks_is_refused(tmp_path, second):
    with pytest.raises(Refused) as refused:
        _episode_on_moments(tmp_path, second)
    assert "start" in str(refused.value.errors)
