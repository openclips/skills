"""Track C (#114) tests: P2 Plan-Check & Video Engine Craft ().

Covers:
1. `heygen-avatar-6` / `openclips-avatar-6` observed fps & geometry in `config/models.yaml`,
   `compile_timeline` default `canvas.fps` from measured presenter take fps when `edit.fps` is unset,
   and non-blocking `fps_warnings` / `presenter_fps_mismatch` warnings when `edit.fps` disagrees.
2. Non-blocking warnings in `timeline["diagnostics"]["caption_warnings"]` and `plan check`
   when `edit.captions` is provided alongside `speech` or `edit.words`, plus explicit `group` / `block`
   phrase grouping on `edit.words` without borrowing `emphasis_group`.
3. Pre-render `video_verify.caption_cut_warnings` in `plan check` against planned joins
   (`edit.visuals` starts > 0 and planned `end_card` / end-sheet start) with zero false positives.
4. Mixed-type `*keyword*` bare editorial captions honoring Style `look.captions.weight`
   (Bold >= 650, SemiBold >= 550, Medium >= 450) and full readable lead size in both engines.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from adapters import host, video_engine
from core import accounts, catalog, data, files, frames, jobs, plans, timeline, tools
from core.workspace import Workspace
from tests import corekit


def _make_ws(root: Path) -> Workspace:
    return Workspace(root, host.Local(root))


def _setup_board(
    tmp_path: Path,
    slug: str = "creator-talking-reel",
    presenter_mode: str = "virtual_figure",
) -> tuple[Workspace, dict, str]:
    ws = corekit.stage(tmp_path / "ws")
    acc, _ = accounts.create(ws, name="Track C Brand", language="en", presenter_mode=presenter_mode)
    forked = catalog.fork_pack(ws, acc["id"], slug)
    return ws.for_account(acc["id"]), acc, forked["board"]


def _approve_portrait_cast(acc_ws: Workspace, board_id: str, asset_id: str = "host-port") -> None:
    top_ws = acc_ws.top
    img_path = tmp_path_img = acc_ws.path("inbox", f"{asset_id}.png")
    tmp_path_img.parent.mkdir(parents=True, exist_ok=True)
    tmp_path_img.write_bytes(corekit.png((180, 145, 125), 32))
    kept = tools.call(top_ws, "cast", {
        "action": "add_ref",
        "account": acc_ws.account_id,
        "board": board_id,
        "files": [str(img_path)],
        "rights": "mine",
        "shows": asset_id,
    })
    assert kept["ok"], kept
    # Seed an approved presenter-portrait Cast sheet so `presenter` items pass `plan check` offline
    cand_rel = f"boards/{board_id}/assets/{asset_id}/r1-a.png"
    cand_abs = acc_ws.path(cand_rel)
    cand_abs.parent.mkdir(parents=True, exist_ok=True)
    cand_abs.write_bytes(corekit.png((180, 145, 125), 32))
    job_id = "j_ca570001"
    acc_ws.write_json(acc_ws.path("boards", board_id, "jobs", f"{job_id}.json"), {
        "version": 1,
        "id": job_id,
        "scope": f"boards/{board_id}",
        "item": asset_id,
        "take": "r1-a",
        "kind": "image",
        "key": "k" * 64,
        "approval": {"said": "yes"},
        "provider": "openclips_api",
        "model": "openclips-gpt-image-sunburst",
        "state": "done",
        "held_usd": 0.575,
        "usd": 0.575,
        "basis": "list",
        "prompt": "portrait",
        "request": {},
        "leaves": [],
        "makes": cand_rel,
        "handle": {"id": "h1"},
        "files": [{"file": cand_rel, "sha256": files.sha256(cand_abs)}],
        "error": None,
        "at": {"reserved": "2026-12-06T00:00:00Z", "done": "2026-12-06T00:00:01Z"},
    })
    files.save_asset(acc_ws, board_id, {
        "version": files.ASSET_VERSION,
        "id": asset_id,
        "kind": "presenter-portrait",
        "name": "Dana",
        "what": "founder in a dark knit sweater",
        "signature": "glasses and calm smile",
        "takes": [{"id": "r1-a", "of": "default", "round": 1, "job": job_id}],
        "by": "tester",
        "at": "2026-12-06T00:00:00Z",
    })
    shown = tools.call(top_ws, "style", {"action": "show", "account": acc_ws.account_id, "board": board_id})
    assert shown["ok"], shown
    asset_view = next(it for it in shown["items"] if it["id"] == asset_id)
    dec = tools.call(top_ws, "style", {
        "action": "decide",
        "account": acc_ws.account_id,
        "board": board_id,
        "item": asset_id,
        "decision": "approve",
        "seen": asset_view["candidates"][0]["seen"],
        "said": "Approved portrait",
    })
    assert dec["ok"], dec


# ------------------------------------------------------------------------------------------------
# 1. Presenter FPS Default & Mismatch Warning
# ------------------------------------------------------------------------------------------------


class TestImp023PresenterFpsDefaultAndMismatchWarning:
    def test_models_yaml_records_avatar_6_observed_fps_and_geometry_without_breaking_shapes(self):
        for model_id in ("heygen-avatar-6", "heygen-avatar-6-turbo", "openclips-avatar-6"):
            rec = data.model(model_id)
            assert rec is not None
            makes = rec["makes"]
            assert makes["fps"] == 25
            assert makes["observed_sizes"]["1080p"]["9:16"] == "1072x1920"
            assert set(makes["shapes"]) == {"16:9", "9:16", "1:1", "4:5"}
            for shp in ("16:9", "9:16", "1:1", "4:5"):
                errs = jobs.faults({
                    "model": model_id,
                    "kind": "presenter",
                    "job": {"resolution": "1080p", "seconds": 10.0, "shape": shp, "pictures": [{}]},
                    "faces": True,
                })
                assert errs == [], f"{model_id} rejected shape {shp}: {errs}"

    def test_compile_timeline_defaults_to_measured_presenter_fps_and_warns_on_mismatch(self, tmp_path, monkeypatch):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        size_rec = frames.size("instagram/reel")
        run_id = "r_imp023tl"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        take_path = raw_dir / "host.mp4"
        take_path.write_bytes(b"fake-avatar-mp4")

        base_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [{"id": "host", "job": "presenter", "asset": "host-port", "audio_source": "inbox/vo.wav"}],
            "edit": {"presenter": {"item": "host"}},
        }

        # 1. No presenter fps known -> preserves DEFAULT_FPS (30)
        tl_no_fps = timeline.compile_timeline(acc_ws, run_id, plan=base_plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert tl_no_fps["canvas"]["fps"] == 30
        assert tl_no_fps["diagnostics"]["fps_warnings"] == []

        # 2. Manifest row carries `fps: 25` and `edit.fps` is unset -> defaults canvas.fps to 25
        rows_25 = {"host": {"id": "t1", "item": "host", "job": "presenter", "file": "raw/host.mp4", "seconds": 8.0, "fps": 25}}
        tl_row_25 = timeline.compile_timeline(acc_ws, run_id, plan=base_plan, manifest_rows=rows_25, account=acc, size_record=size_rec)
        assert tl_row_25["canvas"]["fps"] == 25
        assert tl_row_25["diagnostics"]["fps_warnings"] == []

        # 3. Probed presenter file on disk measures 25 fps when row has no `fps` key -> defaults canvas.fps to 25
        monkeypatch.setattr(
            video_engine,
            "probe_video",
            lambda p: {"width": 1072, "height": 1920, "fps": 25.0, "duration_s": 8.0, "has_audio": True, "codec": "h264", "bytes": 100},
        )
        rows_probed = {"host": {"id": "t1", "item": "host", "job": "presenter", "file": "raw/host.mp4", "seconds": 8.0}}
        tl_probed_25 = timeline.compile_timeline(acc_ws, run_id, plan=base_plan, manifest_rows=rows_probed, account=acc, size_record=size_rec)
        assert tl_probed_25["canvas"]["fps"] == 25
        assert tl_probed_25["diagnostics"]["fps_warnings"] == []

        # 4. Explicit `edit.fps: 25` matches presenter -> 25 fps, zero warnings
        plan_match = {**base_plan, "edit": {**base_plan["edit"], "fps": 25}}
        tl_match = timeline.compile_timeline(acc_ws, run_id, plan=plan_match, manifest_rows=rows_probed, account=acc, size_record=size_rec)
        assert tl_match["canvas"]["fps"] == 25
        assert tl_match["diagnostics"]["fps_warnings"] == []

        # 5. Explicit `edit.fps: 30` against 25 fps presenter -> honors 30 fps AND emits non-blocking fps_warnings
        plan_mismatch = {**base_plan, "edit": {**base_plan["edit"], "fps": 30}}
        tl_mismatch = timeline.compile_timeline(acc_ws, run_id, plan=plan_mismatch, manifest_rows=rows_probed, account=acc, size_record=size_rec)
        assert tl_mismatch["canvas"]["fps"] == 30
        assert len(tl_mismatch["diagnostics"]["fps_warnings"]) == 1
        assert "30 fps" in tl_mismatch["diagnostics"]["fps_warnings"][0]
        assert "25 fps" in tl_mismatch["diagnostics"]["fps_warnings"][0]
        assert "repeat" in tl_mismatch["diagnostics"]["fps_warnings"][0]

    def test_plan_check_warns_on_presenter_fps_mismatch_pre_spend_and_with_run(self, tmp_path, monkeypatch):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        _approve_portrait_cast(acc_ws, board_id, "host-port")
        vo_path = acc_ws.path("inbox", "vo.wav")
        vo_path.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00")

        plan_unset = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Three lessons on retention that changed everything.", "language": "en"},
                {"id": "host", "job": "presenter", "asset": "host-port", "audio_ref": "vo"},
            ],
            "edit": {"presenter": {"item": "host"}},
        }
        chk_ok = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_unset})
        assert chk_ok["ok"], chk_ok["errors"]
        assert not [w for w in chk_ok["warnings"] if isinstance(w, dict) and w.get("code") == "presenter_fps_mismatch"]

        # Explicit edit.fps: 30 against heygen-avatar-6 (declares makes.fps: 25) -> pre-spend warning
        plan_30 = {**plan_unset, "edit": {"presenter": {"item": "host"}, "fps": 30}}
        chk_warn = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_30})
        assert chk_warn["ok"], chk_warn["errors"]
        fps_warns = [w for w in chk_warn["warnings"] if isinstance(w, dict) and w.get("code") == "presenter_fps_mismatch"]
        assert len(fps_warns) == 1
        assert fps_warns[0]["film_fps"] == 30 and fps_warns[0]["presenter_fps"] == 25

        # Re-checking with --run when manifest also holds the presenter row emits the warning once (no duplicate)
        run_id = chk_warn["run"]["id"]
        raw_mp4 = acc_ws.path("runs", run_id, "raw", "host-r1-a.mp4")
        raw_mp4.parent.mkdir(parents=True, exist_ok=True)
        raw_mp4.write_bytes(corekit.mp4(6.0, 1072, 1920))
        monkeypatch.setattr(
            video_engine,
            "probe_video",
            lambda p: {"width": 1072, "height": 1920, "fps": 25.0, "duration_s": 6.0, "has_audio": True, "codec": "h264", "bytes": 120},
        )
        files.save_manifest(acc_ws, run_id, {
            "version": files.MANIFEST_VERSION,
            "rows": [{
                "id": "host-r1-a",
                "item": "host",
                "job": "presenter",
                "source": "generated",
                "file": "raw/host-r1-a.mp4",
                "sha256": files.sha256(raw_mp4),
                "bytes": raw_mp4.stat().st_size,
                "width": 1072,
                "height": 1920,
                "seconds": 6.0,
                "model": "heygen-avatar-6",
                "usd": 0.6,
                "record": "jobs/j_00000001.json",
                "from": {"item": "a" * 64, "style": "s1", "assets": {}, "rows": []},
                "at": "2026-12-06T00:00:00Z",
            }],
        })
        rechk = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "run": run_id, "plan": plan_30})
        assert rechk["ok"], rechk["errors"]
        rechk_fps_warns = [w for w in rechk["warnings"] if isinstance(w, dict) and w.get("code") == "presenter_fps_mismatch"]
        assert len(rechk_fps_warns) == 1


# ------------------------------------------------------------------------------------------------
# 2. `edit.captions` vs `speech` Warning & Explicit `group` / `block` Phrase Grouping
# ------------------------------------------------------------------------------------------------


class TestImp024CaptionsVsSpeechWarningAndPhraseGrouping:
    def test_warns_when_edit_captions_set_alongside_speech_row_in_timeline_and_plan_check(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path, presenter_mode="footage_only")
        size_rec = frames.size("instagram/reel")
        run_id = "r_imp024sp"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        asr_path = raw_dir / "asr.json"
        asr_path.write_text(json.dumps({
            "words": [
                {"word": "Speech", "start": 0.2, "end": 0.6},
                {"word": "words", "start": 0.6, "end": 1.1},
                {"word": "win.", "start": 1.1, "end": 1.5},
            ]
        }), encoding="utf-8")

        plan_both = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Speech words win.", "language": "en"},
                {"id": "asr", "job": "speech", "ref": "vo", "language": "en"},
                {"id": "c1", "job": "image", "shape": "9:16", "seen": "Clean studio desk."},
            ],
            "edit": {
                "visuals": [{"id": "c1", "duration_s": 4.0}],
                "captions": [{"text": "Hand caption ignored", "start": 0.2, "end": 2.0}],
            },
        }

        # 1. Timeline compilation emits `caption_warnings` while hydrated speech words win
        tl = timeline.compile_timeline(
            acc_ws,
            run_id,
            plan=plan_both,
            manifest_rows={
                "asr": {"id": "asr-r1-a", "item": "asr", "job": "speech", "file": "raw/asr.json"},
                "c1": {"id": "c1-r1-a", "item": "c1", "job": "image", "file": "raw/c1.png"},
            },
            account=acc,
            size_record=size_rec,
        )
        assert [c["text"] for c in tl["tracks"]["captions"]] == ["Speech words win."]
        assert len(tl["diagnostics"]["caption_warnings"]) == 1
        assert "edit.captions" in tl["diagnostics"]["caption_warnings"][0]
        assert "edit.words" in tl["diagnostics"]["caption_warnings"][0]

        # 2. Pre-spend `plan check` warns when `speech` item + `edit.captions` coexist
        chk = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_both})
        assert chk["ok"], chk["errors"]
        sp_warns = [w for w in chk["warnings"] if isinstance(w, dict) and w.get("code") == "captions_overridden_by_speech"]
        assert len(sp_warns) == 1

        # 3. Run-aware `plan check --run` warns even if `speech` item was removed from `items` while manifest keeps `speech` row
        chk_run_id = chk["run"]["id"]
        run_asr = acc_ws.path("runs", chk_run_id, "raw", "asr-r1-a.json")
        run_asr.parent.mkdir(parents=True, exist_ok=True)
        run_asr.write_text(asr_path.read_text(encoding="utf-8"), encoding="utf-8")
        files.save_manifest(acc_ws, chk_run_id, {
            "version": files.MANIFEST_VERSION,
            "rows": [{
                "id": "asr-r1-a",
                "item": "asr",
                "job": "speech",
                "source": "generated",
                "file": "raw/asr-r1-a.json",
                "sha256": files.sha256(run_asr),
                "bytes": run_asr.stat().st_size,
                "width": None,
                "height": None,
                "model": "scribe-v2",
                "usd": 0.01,
                "record": "jobs/j_00000002.json",
                "from": {"item": "b" * 64, "style": "s1", "assets": {}, "rows": []},
                "at": "2026-12-06T00:00:00Z",
            }],
        })
        plan_no_speech_item = {
            **plan_both,
            "items": [{"id": "c1", "job": "image", "shape": "9:16", "seen": "Clean studio desk."}],
        }
        rechk = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "run": chk_run_id, "plan": plan_no_speech_item})
        assert rechk["ok"], rechk["errors"]
        rechk_warns = [w for w in rechk["warnings"] if isinstance(w, dict) and w.get("code") == "captions_overridden_by_speech"]
        assert len(rechk_warns) == 1

    def test_explicit_group_and_block_group_phrases_without_marking_emphasis(self):
        # 1. `group` keeps a 3-word phrase intact without borrowing `emphasis_group` or marking unstressed words
        words_grouped = [
            {"word": "Most", "start": 0.0, "end": 0.2},
            {"word": "teams", "start": 0.2, "end": 0.4},
            {"word": "waste", "start": 0.4, "end": 0.65, "group": "phrase-1"},
            {"word": "*paid*", "start": 0.65, "end": 0.9, "group": "phrase-1"},
            {"word": "spend", "start": 0.9, "end": 1.2, "group": "phrase-1"},
            {"word": "daily.", "start": 1.25, "end": 1.6},
        ]
        cues = timeline.chunk_captions(words_grouped, max_words=3, max_chars=24)
        assert [c["text"] for c in cues] == ["Most teams", "waste paid spend", "daily."]
        # Only `*paid*` carries emphasis=True; `waste` and `spend` stay unstressed!
        assert [bool(w.get("emphasis")) for w in cues[1]["words"]] == [False, True, False]

        # 2. `block` alias partitions contiguous words into exact caption blocks even under higher max_words
        words_blocked = [
            {"word": "Stop", "start": 0.0, "end": 0.3, "block": 1},
            {"word": "guessing", "start": 0.3, "end": 0.65, "block": 1},
            {"word": "Start", "start": 0.7, "end": 1.0, "block": 2},
            {"word": "*measuring*", "start": 1.0, "end": 1.45, "block": 2},
        ]
        blocked_cues = timeline.chunk_captions(words_blocked, max_words=5, max_chars=40)
        assert [c["text"] for c in blocked_cues] == ["Stop guessing", "Start measuring"]
        assert [bool(w.get("emphasis")) for w in blocked_cues[0]["words"]] == [False, False]
        assert [bool(w.get("emphasis")) for w in blocked_cues[1]["words"]] == [False, True]

        # 3. Legacy `emphasis_group` remains 100% backward-compatible
        legacy = [
            {"word": "One", "start": 0.0, "end": 0.2},
            {"word": "two", "start": 0.2, "end": 0.4},
            {"word": "keep", "start": 0.4, "end": 0.6, "emphasis_group": "eg1"},
            {"word": "together", "start": 0.6, "end": 0.9, "emphasis_group": "eg1"},
        ]
        assert [c["text"] for c in timeline.chunk_captions(legacy, max_words=3, max_chars=24)] == [
            "One two",
            "keep together",
        ]


# ------------------------------------------------------------------------------------------------
# 3. Pre-Render `caption_cut_warnings` in `plan check`
# ------------------------------------------------------------------------------------------------


class TestImp025PreRenderCaptionCutWarnings:
    def test_plan_check_flags_captions_and_words_crossing_visual_joins_or_end_sheet_start(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path, slug="creator-talking-reel", presenter_mode="footage_only")

        # 1. Hand captions crossing join at 3.0 s and ending 0.08 s before rising end-sheet at 8.0 s
        plan_bad_caps = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Studio desk."}],
            "edit": {
                "visuals": [
                    {"id": "v1", "duration_s": 3.0},
                    {"id": "v2", "duration_s": 5.0},
                ],
                "captions": [
                    {"text": "First hook crosses cut", "start": 1.2, "end": 3.25},
                    {"text": "Crowds the end sheet", "start": 6.5, "end": 7.92},
                ],
                "end_card": {
                    "sheet": True,
                    "headline": "Subscribe for weekly teardowns",
                    "url": "growth.example",
                },
            },
        }
        chk_bad = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_bad_caps})
        assert chk_bad["ok"], chk_bad["errors"]
        cut_warns = [w for w in chk_bad["warnings"] if isinstance(w, str) and w.startswith("Caption ")]
        assert len(cut_warns) == 2
        assert "runs across the cut at 3.00 s" in cut_warns[0]
        assert "move it to 0.75-2.80 s" in cut_warns[0]
        assert "ends 0.08 s before the cut at 8.00 s" in cut_warns[1]
        assert "move it to 6.38-7.80 s" in cut_warns[1]

        # 2. Timed `edit.words` crossing the 4.0 s visual join is also caught pre-render
        plan_bad_words = {
            **plan_bad_caps,
            "edit": {
                "visuals": [
                    {"id": "v1", "duration_s": 4.0},
                    {"id": "v2", "duration_s": 4.0},
                ],
                "words": [
                    {"word": "Right", "start": 3.7, "end": 3.95},
                    {"word": "across", "start": 3.95, "end": 4.25},
                    {"word": "cut.", "start": 4.25, "end": 4.55},
                ],
            },
        }
        chk_words = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_bad_words})
        assert chk_words["ok"], chk_words["errors"]
        word_cut_warns = [w for w in chk_words["warnings"] if isinstance(w, str) and w.startswith("Caption ")]
        assert len(word_cut_warns) == 1
        assert "runs across the cut at 4.00 s" in word_cut_warns[0]

        # 3. Cleanly cleared captions (>= 0.2 s from joins and end-sheet) -> zero caption-cut warnings
        plan_clean = {
            **plan_bad_caps,
            "edit": {
                **plan_bad_caps["edit"],
                "captions": [
                    {"text": "First hook stays clear", "start": 0.5, "end": 2.75},
                    {"text": "Clears the end sheet", "start": 5.5, "end": 7.75},
                ],
            },
        }
        chk_clean = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": plan_clean})
        assert chk_clean["ok"], chk_clean["errors"]
        assert not [w for w in chk_clean["warnings"] if isinstance(w, str) and w.startswith("Caption ")]

    def test_zero_false_positives_on_single_visual_or_captionless_plans(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path, slug="product-commercial", presenter_mode="footage_only")
        single_vis_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Kettle on matte plinth."}],
            "edit": {
                "visuals": [{"id": "v1", "duration_s": 8.0}],
                "captions": [{"text": "Pour with *control*", "start": 0.5, "end": 3.0}],
                "end_card": {"mode": "minimal_overlay", "headline": "Brew better", "url": "kova.example"},
            },
        }
        chk = tools.call(acc_ws.top, "plan", {"action": "check", "account": acc["id"], "plan": single_vis_plan})
        assert chk["ok"], chk["errors"]
        assert not [w for w in chk["warnings"] if isinstance(w, str) and w.startswith("Caption ")]


# ------------------------------------------------------------------------------------------------
# 4. Mixed-Type `*keyword*` Lead-Word Weight & Readable Size
# ------------------------------------------------------------------------------------------------


class TestImp032MixedTypeLeadWordWeightAndSize:
    def test_mixed_type_editorial_captions_honor_look_weight_and_caption_size_in_both_engines(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path, slug="product-commercial", presenter_mode="footage_only")
        catalog.patch_board(
            acc_ws.top,
            acc["id"],
            board_id,
            look_patch={"captions": {"ground": "none", "stress": "accent", "weight": 760}},
            reason="Match Bold 760 caption weight at 64 px",
        )
        size_rec = frames.size("instagram/reel")
        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [{"id": "c1", "job": "image", "shape": "9:16", "seen": "Matte black kettle on block."}],
            "edit": {
                "visuals": [{"id": "c1", "source": "inbox/kettle.png", "kind": "image", "start": 0.0, "end": 6.0}],
                "captions": [
                    {"text": "Pour with control", "start": 0.4, "end": 2.4},
                    {"text": "Hold *exact* heat", "start": 2.8, "end": 5.0},
                ],
            },
        }
        kettle = acc_ws.path("inbox", "kettle.png")
        kettle.parent.mkdir(parents=True, exist_ok=True)
        kettle.write_bytes(corekit.png((40, 42, 48), 32))

        tl = timeline.compile_timeline(acc_ws, "r_imp032a", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert [c["weight"] for c in tl["tracks"]["captions"]] == [760, 760]
        assert [c["font_px"] for c in tl["tracks"]["captions"]] == [64, 64]

        # 1. EffectCraft: mixed-type lead words honor Bold (weight 760 >= 650) at full 64.0 px (not 52 px Regular!)
        ec_cmds = video_engine.build_effectcraft_commands({**tl, "_media_root": str(acc_ws.root)})
        texts = {c["params"]["name"]: c["params"] for c in ec_cmds if c["command"] == "layer.newText"}
        cap_plain = texts["cap0"]
        cap_mixed = texts["cap1"]
        assert cap_plain["size"] == 64.0
        assert cap_mixed["font"] == "Inter"
        assert cap_mixed["style"] == "Bold"
        assert cap_mixed["size"] == 64.0

        kw_sets = [c["params"] for c in ec_cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "cap1"]
        assert len(kw_sets) == 1
        assert kw_sets[0]["style"] == "SemiBold Italic"
        assert kw_sets[0]["size"] == pytest.approx(round(64.0 * video_engine.KEY_SCALE, 1))

        # Measurement twins for the keyword underline match lead weight and size
        assert texts["cap1.upto"]["style"] == "Bold" and texts["cap1.upto"]["size"] == 64.0
        assert texts["cap1.halo"]["style"] == "Bold" and texts["cap1.halo"]["size"] == 64.0

        # 2. HyperFrames: emits `--lead-weight:760;--lead-size:100%` and defaults CSS fallback to Bold (700)
        hf_html = video_engine._build_hyperframes_html({**tl, "_media_root": str(acc_ws.root)})
        assert "--lead-weight:760;--lead-size:100%" in hf_html
        assert "font-weight: var(--lead-weight, 700);" in hf_html
        assert f"font-size: var(--lead-size, calc(100% / {video_engine.KEY_SCALE}));" in hf_html

    @pytest.mark.parametrize("weight_num,expected_style,expected_hf_weight", [
        (600, "SemiBold", 600),
        (680, "Bold", 700),
        (500, "Medium", 500),
    ])
    def test_lead_weight_tiers_across_semibold_bold_and_medium(self, weight_num, expected_style, expected_hf_weight):
        tl = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30},
            "duration_s": 4.0,
            "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
            "tracks": {
                "visuals": [],
                "beats": [],
                "audio": {},
                "end_card": {"enabled": False},
                "captions": [{
                    "start": 0.4,
                    "end": 2.6,
                    "text": "Crafted for *daily* ritual",
                    "ground": "none",
                    "stress": "accent",
                    "font_px": 60,
                    "weight": weight_num,
                    "words": [{"text": "Crafted"}, {"text": "for"}, {"text": "daily", "stress": True}, {"text": "ritual"}],
                }],
            },
        }
        cmds = video_engine.build_effectcraft_commands(tl)
        cap = next(c["params"] for c in cmds if c["command"] == "layer.newText" and c["params"]["name"] == "cap0")
        assert cap["style"] == expected_style
        assert cap["size"] == 60.0

        doc = video_engine._build_hyperframes_html(tl)
        assert f"--lead-weight:{expected_hf_weight};--lead-size:100%" in doc
