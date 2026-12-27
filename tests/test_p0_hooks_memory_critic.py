"""Offline tests for Wave 1A (P0):
1. Declarative `packs/guides/hook_rules.yaml` & Level-0 `core/hooks.py` pre-spend hook/brief/dialect linter
2. `core/files.py` optional `plan.brief` schema & `core/plans.py` integration
3. `core/guide.py` `hooks`/`static` topics, static guide auto-injection, & `reference_blueprint.json` summary
4. `core/render_ops.py` local `reference_mp4` + `blueprint` resolution into `critic_adapter.critique_render(...)`
5. `core/memory.py` BHS OpenClips reflection & production `memory.index_run()` wiring in `render.py` / `verdict.py`
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from adapters import critic as critic_adapter, host as host_adapter
from core import accounts, data, files, guide, hooks, memory, plans, render_ops, tools, video_verify
from core.workspace import Workspace
from tests import corekit
from tests.corekit import png


def _setup_account_board(
    tmp_path: Path,
    *,
    language: str = "en",
    dialect: str = "",
    pack: str = "plain",
) -> tuple[Workspace, str, str]:
    ws = corekit.stage(tmp_path / "ws")
    create_args: dict = {"action": "create", "name": "Test Brand", "language": language}
    if dialect:
        create_args["dialect"] = dialect
    acc = tools.call(ws, "account", create_args)["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": pack})["board"]["id"]
    return ws, acc, board


def _video_plan(
    board_id: str,
    *,
    voice_text: str = "Most coffee burns before the first drop lands.",
    language: str | None = None,
    edit: dict | None = None,
    brief: dict | None = None,
    extra_items: list[dict] | None = None,
) -> dict:
    items: list[dict] = []
    if voice_text:
        items.append({"id": "vo", "job": "voice", "text": voice_text})
    items.append({
        "id": "c1",
        "job": "video",
        "seconds": 5,
        "shape": "9:16",
        "resolution": "720p",
        "shots": [
            {"seconds": 3, "seen": "Close macro of dark espresso pour over warm stone."},
            {"seconds": 2, "seen": "Steam rising beside a matte ceramic cup on dark slate."},
        ],
    })
    if extra_items:
        items.extend(extra_items)
    plan: dict = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "sizes": ["720x1280"],
        "items": items,
    }
    if language:
        plan["language"] = language
    if edit is not None:
        plan["edit"] = edit
    if brief is not None:
        plan["brief"] = brief
    return plan


# --- 1. Declarative hook_rules.yaml --------------------------------------------------------------


class TestHookRulesCatalog:
    def test_hook_rules_yaml_loads_and_is_complete(self):
        rules = data.hook_rules()
        assert rules["version"] == 1
        assert rules["goals"] == ["views", "follows", "trust", "leads"]
        assert rules["awareness_stages"] == [
            "unaware",
            "problem_aware",
            "solution_aware",
            "product_aware",
            "most_aware",
        ]
        assert rules["formulas"] == ["PAS", "BAB", "AIDA", "paradox-payoff", "problem-proof-payoff"]
        assert len(rules["hook_mechanisms"]) == 11
        assert set(rules["hook_mechanisms"]) == {
            "curiosity_gap",
            "contrarian",
            "stakes_cost",
            "specificity_numbers",
            "identity_callout",
            "in_media_res",
            "mistake_negativity",
            "transformation",
            "question",
            "timeliness_fomo",
            "authority_proof",
        }
        assert len(rules["share_triggers"]) == 7
        assert set(rules["share_triggers"]) == {
            "identity",
            "high_arousal_emotion",
            "social_currency",
            "practical_value",
            "relatability",
            "triggers",
            "story",
        }
        assert rules["rubric_axes"] == ["gap", "specificity", "truth", "fit", "voice", "pull"]
        assert rules["hard_gates"] == ["truth", "pull"]
        assert rules["hard_gate_min"] == 1
        assert rules["copy_test"]["min_overlap_words"] == 4
        assert rules["frame0"]["max_on_screen_words"] == 6
        assert rules["frame0"]["max_spoken_hook_words"] == 16
        assert rules["frame0"]["max_overlap_ratio"] == pytest.approx(0.70)
        assert "hey everyone" in rules["banned_openers"]["en"]
        assert "ćao svima" in rules["banned_openers"]["bhs"]
        assert "little did they know" in rules["banned_ai_phrases"]["en"]
        assert "otključajte moć" in rules["banned_ai_phrases"]["bhs"]
        assert rules["continuity_required_fields"] == ["initial_state", "dominant_action", "completed_end_state"]

        pat = re.compile(rules["unsourced_stat_pattern"], re.IGNORECASE | re.UNICODE)
        for sample in ("73% of users", "42 percent", "80 posto", "15 odsto", "3x faster", "4× speed", "2.5 million", "12 miliona"):
            assert pat.search(sample), f"expected stat pattern to match {sample!r}"


# --- 2. Core hooks linter & plan check integration -----------------------------------------------


class TestHooksLinterAndPlanCheck:
    def test_copy_overlap_4_word_guard_with_normalization(self):
        ref = "In 1958, the Navy built a machine that literally learned by doing."
        # 4+ consecutive words copied with different case & punctuation -> flagged
        copied = "Wait — THE NAVY BUILT A MACHINE in a tiny lab."
        overlaps = hooks.check_copy_overlap(copied, ref, min_words=4)
        assert overlaps == ["the navy built a machine"]

        # Only 3 consecutive words overlap -> clean
        safe = "Researchers built a machine from scratch in Zurich."
        assert hooks.check_copy_overlap(safe, ref, min_words=4) == []

        # Wired into lint_video_hook with severity="error"
        findings = hooks.lint_video_hook(copied, reference_transcript=ref)
        codes = {f["code"]: f for f in findings}
        assert "reference_copy_overlap" in codes
        assert codes["reference_copy_overlap"]["severity"] == "error"

    def test_evaluate_hook_rubric_hard_gates_and_missing_axes(self):
        passing = hooks.evaluate_hook_rubric(
            {"gap": 2, "specificity": 2, "truth": 2, "fit": 1, "voice": 2, "pull": 1}
        )
        assert passing == {"passed": True, "total": 10, "max": 12, "failed_gates": [], "missing_axes": []}

        fail_truth = hooks.evaluate_hook_rubric(
            {"gap": 2, "specificity": 2, "truth": 0, "fit": 2, "voice": 2, "pull": 2}
        )
        assert fail_truth["passed"] is False
        assert fail_truth["failed_gates"] == ["truth"]
        assert fail_truth["total"] == 10

        fail_pull = hooks.evaluate_hook_rubric(
            {"gap": 2, "specificity": 1, "truth": 2, "fit": 2, "voice": 1, "pull": 0}
        )
        assert fail_pull["passed"] is False
        assert fail_pull["failed_gates"] == ["pull"]

        incomplete = hooks.evaluate_hook_rubric({"truth": 2, "pull": 2})
        assert incomplete["passed"] is False
        assert set(incomplete["missing_axes"]) == {"gap", "specificity", "fit", "voice"}
        assert incomplete["failed_gates"] == []

        non_finite = hooks.evaluate_hook_rubric({
            "gap": float("nan"),
            "specificity": float("inf"),
            "truth": float("-inf"),
            "fit": 2,
            "voice": 2,
            "pull": 2,
        })
        assert non_finite["passed"] is False
        assert set(non_finite["missing_axes"]) == {"gap", "specificity", "truth"}
        assert non_finite["failed_gates"] == ["truth"]

    def test_lint_video_hook_en_and_bhs_openers_slop_frame0_facts_and_ijekavian(self):
        # EN banned opener + AI slop + long Frame-0 + verbatim duplicate + unsourced stat + word limit + kind mismatch
        bad_en = hooks.lint_video_hook(
            "Hey everyone, today we're going to delve into why 73% of teams waste their render budget!",
            on_screen_text="Hey everyone today we're going to delve",
            max_words=8,
            preferred_kinds=["contrarian-question", "numbered-promise"],
            hook_kind="generic-story",
            verified_facts="Our studio runs on 48kHz audio.",
        )
        bad_codes = {f["code"] for f in bad_en}
        assert {
            "hook_word_limit",
            "hook_kind_mismatch",
            "hook_banned_opener",
            "hook_ai_slop",
            "frame0_text_long",
            "frame0_verbatim_duplicate",
            "unsourced_numeric_claim",
        }.issubset(bad_codes)

        # Grounding 73% in verified_facts clears unsourced_numeric_claim, and complementary Frame-0 clears duplication
        clean_en = hooks.lint_video_hook(
            "73% of builds stall on one hidden step.",
            on_screen_text="1 HIDDEN BOTTLENECK",
            max_words=10,
            preferred_kinds=["contrarian-question", "numbered-promise"],
            hook_kind="numbered-promise",
            verified_facts="Internal benchmark showed 73 percent of builds stall before caching.",
        )
        assert clean_en == []

        # BHS banned opener + BHS AI slop + ijekavian leak
        bad_bhs = hooks.lint_video_hook(
            "Ćao svima, otključajte moć za novo rešenje i uštedite vreme!",
            on_screen_text="Bolja cena odmah",
            language="sr",
            dialect="ijekavian",
        )
        bhs_codes = {f["code"] for f in bad_bhs}
        assert {"hook_banned_opener", "hook_ai_slop", "hook_bhs_ijekavian_leak"}.issubset(bhs_codes)
        leak_entry = next(f for f in bad_bhs if f["code"] == "hook_bhs_ijekavian_leak")
        found_leaks = {l["found"] for l in leak_entry["leaks"]}
        assert {"rešenje", "vreme", "cena"}.issubset(found_leaks)

        # Same BHS copy under ekavian dialect produces zero ijekavian leak warning
        ekav_res = hooks.lint_video_hook(
            "Novo rešenje štedi vreme svaki dan.",
            on_screen_text="Niža cena",
            language="sr",
            dialect="ekavian",
        )
        assert not any(f["code"] == "hook_bhs_ijekavian_leak" for f in ekav_res)

    def test_plan_check_enforces_manner_hooks_brief_validation_and_full_plan_ijekavian(self, tmp_path):
        ws, acc, board = _setup_account_board(
            tmp_path, language="sr", dialect="ijekavian", pack="creator-talking-reel"
        )
        # creator-talking-reel manner.yaml declares hooks.max_words=8 & preferred_kinds=[contrarian-question, ...]
        bad_plan = _video_plan(
            board,
            voice_text="Danas ćemo pričati o tome zašto devet od deset timova gubi dragocjeno vrijeme na pogrešan proces.",
            language="sr",
            edit={
                "beats": [
                    {"start": 0.0, "end": 2.5, "on_screen_text": "Jedan dva tri četiri pet šest sedam"},
                    {"start": 2.5, "end": 5.0, "headline": "Ovo rešenje štedi vreme i donosi uspeh"},
                ],
                "captions": [{"start": 0.0, "end": 2.0, "text": "Ovde je nova cena"}],
            },
            brief={
                "goal": "viral_magic",
                "awareness_stage": "super_cold",
                "formula": "UNKNOWN",
                "hook_mechanism": "made_up_hook",
                "hook_kind": "ambient-fade",
                "share_trigger": "mystery_trigger",
                "hook_rubric": {"gap": 2, "specificity": 2, "truth": 0, "fit": 2, "voice": 2, "pull": 2},
                "staged_openers": [{"visual": "Close-up of timer"}],
                "continuity": [{"initial_state": "Empty table", "dominant_action": "Hand sets cup down"}],
            },
        )
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
        assert checked["ok"] is True, checked
        str_warns = [w for w in checked["warnings"] if isinstance(w, str)]
        joined = "\n".join(str_warns)
        for expected_tag in (
            "hook_word_limit",
            "hook_kind_mismatch",
            "hook_banned_opener",
            "frame0_text_long",
            "brief_goal_invalid",
            "brief_awareness_stage_invalid",
            "brief_formula_invalid",
            "brief_hook_mechanism_invalid",
            "brief_share_trigger_invalid",
            "brief_hook_rubric_gate_failed",
            "brief_staged_openers_few",
            "brief_staged_opener_fields",
            "brief_payoff_beat_missing",
            "brief_continuity_missing_fields",
            "hook_bhs_ijekavian_leak",
        ):
            assert expected_tag in joined, f"missing {expected_tag} in:\n{joined}"
        # Verify full-plan sweep caught ekavian words in later edit.beats & captions too
        assert "rešenje" in joined and "ovde" in joined and "cena" in joined

        # Now check a completely clean video plan with full valid brief
        clean_plan = _video_plan(
            board,
            voice_text="Tri sekunde odlučuju hoće li gledalac ostati.",
            language="sr",
            edit={
                "beats": [
                    {"start": 0.0, "end": 2.5, "on_screen_text": "PRAVILO 3 SEKUNDE"},
                    {"start": 2.5, "end": 5.0, "headline": "Ovo rješenje štedi vrijeme i donosi uspjeh"},
                ],
            },
            brief={
                "topic": "Pravilo prve tri sekunde",
                "goal": "views",
                "awareness_stage": "problem_aware",
                "formula": "paradox-payoff",
                "hook_mechanism": "curiosity_gap",
                "hook_kind": "numbered-promise",
                "share_trigger": "practical_value",
                "hook_rubric": {"gap": 2, "specificity": 2, "truth": 2, "fit": 2, "voice": 2, "pull": 2},
                "staged_openers": [
                    {"visual": "Timer clicks to 0:03", "spoken": "Tri sekunde odlučuju sve."},
                    {"visual": "Red line cuts timeline", "spoken": "Većina videa izgubi pažnju odmah."},
                    {"visual": "Split screen compare", "spoken": "Pogledaj razliku u prvoj sekundi."},
                ],
                "payoff_beat": "Prvi kadar bez pozdrava podiže zadržavanje odmah.",
                "continuity": [
                    {
                        "initial_state": "Presenter leans toward lens with stopwatch",
                        "dominant_action": "Presses stopwatch start at 00:03",
                        "completed_end_state": "Timer displays 00:03 with crisp graphic reveal",
                    }
                ],
            },
        )
        clean_res = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": clean_plan})
        assert clean_res["ok"] is True, clean_res
        hook_warns = [w for w in clean_res["warnings"] if isinstance(w, str) and w.startswith("[")]
        assert hook_warns == [], f"unexpected hook/brief warnings: {hook_warns}"

    def test_brief_plural_share_triggers_account_md_grounding_and_full_plan_sweep(self, tmp_path):
        ws, acc, board = _setup_account_board(tmp_path, language="en", pack="creator-talking-reel")
        # Ground 73% and 4.5x in ACCOUNT.md memory
        patched = tools.call(ws, "account", {
            "action": "memory_patch",
            "account": acc,
            "scope": "account",
            "mode": "append",
            "content": "- Verified lab data: 73% of espresso boilers drift and lose 4.5x crema stability.",
            "reason": "verified facts",
        })
        assert patched["ok"] is True

        # 1. Plural `share_triggers` valid + stats grounded in ACCOUNT.md produce zero false positives
        grounded_plan = _video_plan(
            board,
            voice_text="73% of home boilers drift before shot two.",
            edit={
                "beats": [
                    {"start": 0.0, "end": 2.5, "on_screen_text": "BOILER DRIFT TEST"},
                    {"start": 2.5, "end": 5.0, "headline": "Crema drops 4.5x when pressure spikes"},
                ],
            },
            brief={
                "goal": "views",
                "formula": "paradox-payoff",
                "hook_mechanism": "specificity_numbers",
                "hook_kind": "numbered-promise",
                "share_triggers": ["practical_value", "identity"],
                "hook_rubric": {"gap": 2, "specificity": 2, "truth": 2, "fit": 2, "voice": 2, "pull": 2},
                "staged_openers": [
                    {"visual": "Gauge spikes", "spoken": "73% of boilers drift early."},
                    {"visual": "Split crema", "spoken": "Watch pressure break extraction."},
                    {"visual": "Thermometer snap", "spoken": "One valve fixes bitter shots."},
                ],
                "payoff_beat": "PID regulation locks brew temperature within 0.5C.",
                "continuity": [{
                    "initial_state": "Gauge sits at 93C",
                    "dominant_action": "Barista pulls espresso lever",
                    "completed_end_state": "Steady golden crema fills cup",
                }],
            },
        )
        res_ok = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": grounded_plan})
        assert res_ok["ok"] is True, res_ok
        hook_warns = [w for w in res_ok["warnings"] if isinstance(w, str) and w.startswith("[")]
        assert hook_warns == [], f"expected zero hook warnings when grounded in ACCOUNT.md: {hook_warns}"

        # 2. Full-plan sweep catches AI slop, 4-word copy overlap, unsourced stats across later voice/video/beats/captions,
        #    invalid plural `share_triggers`, AND long/duplicate `beat0_screen` even when `brief.frame0_text` is clean!
        ref_line = "In 1958 the Navy built a machine that learned by doing."
        dirty_plan = _video_plan(
            board,
            voice_text="Cold metal ruins your morning cup fast.",
            extra_items=[
                {"id": "vo2", "job": "voice", "text": "Let us delve into why this game-changer works."},
                {
                    "id": "c2",
                    "job": "video",
                    "seconds": 5,
                    "shape": "9:16",
                    "resolution": "720p",
                    "says": "Remember how the Navy built a machine in secret.",
                    "shots": [{"seconds": 5, "seen": "Presenter holding portafilter in studio."}],
                },
            ],
            edit={
                "beats": [
                    {"start": 0.0, "end": 2.0, "on_screen_text": "One two three four five six seven eight"},
                    {"start": 2.0, "end": 5.0, "headline": "Unlock the power of 89% faster extraction"},
                ],
                "captions": [
                    {"start": 0.0, "end": 2.0, "text": "Clean opening caption."},
                    {"start": 2.0, "end": 5.0, "text": "Over 89% and 64 percent fail without preheat."},
                ],
            },
            brief={
                "goal": "views",
                "formula": "paradox-payoff",
                "hook_mechanism": "curiosity_gap",
                "hook_kind": "numbered-promise",
                "frame0_text": "CLEAN HOOK",
                "share_triggers": ["practical_value", "invalid_trigger_xyz"],
                "reference_transcript": ref_line,
                "payoff_beat": "Preheat the portafilter for 15 seconds.",
            },
        )
        res_dirty = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": dirty_plan})
        assert res_dirty["ok"] is True, res_dirty
        warns = [w for w in res_dirty["warnings"] if isinstance(w, str)]
        joined = "\n".join(warns)
        assert "[brief_share_trigger_invalid]" in joined and "invalid_trigger_xyz" in joined
        assert "[frame0_text_long]" in joined
        assert "[hook_ai_slop]" in joined and "delve" in joined and "unlock the power of" in joined.lower()
        assert "[reference_copy_overlap]" in joined and "the navy built a machine" in joined
        assert "[unsourced_numeric_claim]" in joined and "89%" in joined and "64 percent" in joined
        # Deduplication: `89%` reported once (in beat 1), NOT duplicated in caption 1
        assert sum(1 for w in warns if "[unsourced_numeric_claim]" in w and "89%" in w) == 1


# --- 3. Guide topics, static guide auto-injection & reference blueprint summary ------------------


class TestGuideTopicsAndBlueprint:
    def test_hooks_and_static_topics_work_and_static_format_auto_injects_static_guide(self, tmp_path):
        assert "hooks" in guide.TOPICS
        assert "static" in guide.TOPICS

        ws = corekit.stage(tmp_path / "ws")
        g_hooks = guide.guide(ws, {"topic": "hooks"})
        assert g_hooks["ok"] is True
        assert g_hooks["parts"] == 1
        assert "Frame-0" in g_hooks["text"]
        assert "awareness_stage" in g_hooks["text"]

        g_static = guide.guide(ws, {"topic": "static"})
        assert g_static["ok"] is True
        assert "Logo Axis Discipline" in g_static["text"]

        # Static format auto-injects STATIC guide body; video format omits it; both expose `awareness_stage` in BRIEF
        static_fmt = tools.call(ws, "plan", {"action": "guide", "topic": "format", "format": "social-post"})
        assert static_fmt["ok"] is True
        assert "STATIC    " in static_fmt["text"]
        assert "Logo Axis Discipline" in static_fmt["text"]
        assert "Rival Substitution Test" in static_fmt["text"]
        assert "`awareness_stage` (unaware|problem_aware|solution_aware|product_aware|most_aware)" in static_fmt["text"]

        video_fmt = tools.call(ws, "plan", {"action": "guide", "topic": "format", "format": "short-edit"})
        assert video_fmt["ok"] is True
        assert "STATIC    " not in video_fmt["text"]
        assert "`awareness_stage` (unaware|problem_aware|solution_aware|product_aware|most_aware)" in video_fmt["text"]

    def test_guide_exposes_reference_blueprint_summary_from_board_and_library(self, tmp_path, monkeypatch):
        ws, acc, board = _setup_account_board(tmp_path, pack="creator-talking-reel")
        acc_ws = ws.for_account(acc)

        # (a) Library style_research blueprint via isolated data_root
        fake_root = tmp_path / "data_root"
        research_dir = fake_root / "_library" / "style_research" / "creator-talking-reel"
        research_dir.mkdir(parents=True)
        (research_dir / "reference_blueprint.json").write_text(
            json.dumps({
                "version": 1,
                "slug": "creator-talking-reel",
                "accepted_count": 2,
                "blueprint": {
                    "spoken_wpm_estimate": 195,
                    "hook_window_s": 2.4,
                    "hook_mechanic": "stopwatch_countdown_interrupt",
                    "beat_map": [
                        {"t0_s": 0.0, "t1_s": 2.4},
                        {"t0_s": 2.4, "t1_s": 5.4},
                    ],
                },
                "audio_dna": {
                    "integrated_lufs": -14.2,
                    "voice_to_bgm_db": 18.5,
                    "bpm": 116,
                    "archetype": "voice_plus_subtle_pulse",
                },
            }),
            encoding="utf-8",
        )
        monkeypatch.setattr(data, "data_root", lambda: fake_root)

        out_lib = tools.call(
            ws,
            "plan",
            {"action": "guide", "account": acc, "board": board, "topic": "format", "format": "short-edit"},
        )
        assert out_lib["ok"] is True
        assert "BLUEPRINT " in out_lib["text"]
        assert "accepted=2" in out_lib["text"]
        assert "target WPM 195" in out_lib["text"]
        assert "avg cut 2.7s" in out_lib["text"]
        assert "hook 2.4s (stopwatch_countdown_interrupt)" in out_lib["text"]
        assert "Audio DNA: -14.2 LUFS" in out_lib["text"]

        # (b) Board-local reference_blueprint.json overrides library copy
        board_bp = acc_ws.path("boards", board, "reference_blueprint.json")
        board_bp.write_text(
            json.dumps({
                "slug": "board-override-style",
                "accepted_count": 1,
                "target_wpm": 172,
                "avg_cut_interval_s": 1.9,
                "hook_window_s": 1.8,
                "hook_style": "macro_product_snap",
            }),
            encoding="utf-8",
        )
        out_board = tools.call(
            ws,
            "plan",
            {"action": "guide", "account": acc, "board": board, "topic": "format", "format": "short-edit"},
        )
        assert out_board["ok"] is True
        assert "board-override-style" in out_board["text"]
        assert "target WPM 172" in out_board["text"]
        assert "avg cut 1.9s" in out_board["text"]
        assert "macro_product_snap" in out_board["text"]


# --- 4. Render critic reference_mp4 & blueprint parity -------------------------------------------


class TestRenderOpsCriticReferenceParity:
    def _stage_video_run(self, tmp_path: Path, *, pack: str = "cinematic-showcase") -> tuple[Workspace, Workspace, str, str, str]:
        ws, acc, board = _setup_account_board(tmp_path, pack=pack)
        scoped = ws.for_account(acc)
        run_id = "r_aabbccdd"
        plan = _video_plan(board)
        files.save_plan(scoped, run_id, plan)
        out_mp4 = scoped.path("runs", run_id, "out", "film-720x1280.mp4")
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        out_sha = files.sha256(out_mp4)
        files.save_run(scoped, {
            "version": files.RUN_VERSION,
            "id": run_id,
            "estimate": {"digest": "e1", "plan": "0" * 64, "board": {}, "total_usd": 0.0, "to_pay_usd": 0.0, "rows": [], "leaves": []},
            "takes": [],
            "video_outputs": [{
                "id": "film-720x1280",
                "size": "720x1280",
                "file": "out/film-720x1280.mp4",
                "sha256": out_sha,
                "bytes": out_mp4.stat().st_size,
                "width": 720,
                "height": 1280,
                "duration_s": 5.0,
                "fps": 30,
                "engine": "hyperframes",
                "version": "1.0",
                "reason": "test",
                "fallback": False,
                "timeline": "edit/timeline.json",
                "from": "0" * 64,
                "at": "2026-12-07T00:00:00Z",
            }],
            "outputs": [],
            "by": "local",
            "at": "2026-12-07T00:00:00Z",
        })
        files.save_manifest(scoped, run_id, {"version": 1, "rows": []})
        return ws, scoped, acc, board, run_id

    def test_verify_passes_reference_mp4_and_blueprint_to_critique_render(self, tmp_path, monkeypatch):
        ws, scoped, acc, board, run_id = self._stage_video_run(tmp_path, pack="cinematic-showcase")

        # Point data_root to isolated temp dir with style_research blueprint + local reference MP4
        fake_root = tmp_path / "fake_root"
        research_dir = fake_root / "_library" / "style_research" / "cinematic-showcase"
        videos_dir = research_dir / "videos"
        videos_dir.mkdir(parents=True)
        ref_file = videos_dir / "01_primary_ref.mp4"
        ref_file.write_bytes(b"\x00\x00\x00\x18ftypmp42ref")
        bp_payload = {
            "version": 1,
            "slug": "cinematic-showcase",
            "accepted_count": 1,
            "primary_reference": {"id": "ref1", "local_video": "_library/style_research/cinematic-showcase/videos/01_primary_ref.mp4"},
            "blueprint": {"spoken_wpm_estimate": 148, "hook_window_s": 2.0},
        }
        (research_dir / "reference_blueprint.json").write_text(json.dumps(bp_payload), encoding="utf-8")
        monkeypatch.setattr(data, "data_root", lambda: fake_root)

        captured: list[dict] = []
        monkeypatch.setattr(
            video_verify,
            "measure_output",
            lambda *_a, **_kw: ([{"check": "size", "output": "film-720x1280", "status": "ok", "got": [720, 1280], "limit": [720, 1280], "fix": ""}], [], [], []),
        )
        monkeypatch.setattr(
            critic_adapter,
            "critique_render",
            lambda vid_p, **kw: captured.append({"vid": vid_p, **kw}) or {"verdict": "pass", "overall_score": 8.9, "cost_usd": 0.01},
        )

        out = render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
        assert out["ok"] is True
        assert len(captured) == 1
        assert captured[0]["reference_mp4"] == ref_file
        assert captured[0]["blueprint"] == bp_payload
        assert captured[0]["style_slug"] == "cinematic-showcase"

        # Board-local blueprint with `accepted[0].video_path` takes precedence
        board_ref = scoped.path("boards", board, "ref_local.mp4")
        board_ref.write_bytes(b"\x00\x00\x00\x18ftypmp42local")
        board_bp = {"slug": "local-board-ref", "accepted": [{"video_path": "ref_local.mp4"}]}
        scoped.path("boards", board, "reference_blueprint.json").write_text(json.dumps(board_bp), encoding="utf-8")

        captured.clear()
        render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
        assert captured[0]["reference_mp4"] == board_ref
        assert captured[0]["blueprint"] == board_bp

    def test_verify_passes_none_gracefully_when_no_blueprint_present(self, tmp_path, monkeypatch):
        _, scoped, _, _, run_id = self._stage_video_run(tmp_path, pack="plain")
        monkeypatch.setattr(data, "data_root", lambda: tmp_path / "empty_root")
        captured: list[dict] = []
        monkeypatch.setattr(
            video_verify,
            "measure_output",
            lambda *_a, **_kw: ([{"check": "size", "output": "film-720x1280", "status": "ok", "got": [720, 1280], "limit": [720, 1280], "fix": ""}], [], [], []),
        )
        monkeypatch.setattr(
            critic_adapter,
            "critique_render",
            lambda vid_p, **kw: captured.append(kw) or {"verdict": "pass", "overall_score": 8.5, "cost_usd": 0.0},
        )

        out = render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
        assert out["ok"] is True
        assert captured[0]["reference_mp4"] is None
        assert captured[0]["blueprint"] is None

    def test_resolve_reference_assets_blocks_absolute_paths_traversal_and_escaping_symlinks(self, tmp_path, monkeypatch):
        _, scoped, _, board, _ = self._stage_video_run(tmp_path, pack="cinematic-showcase")
        outside_mp4 = tmp_path / "secret_outside.mp4"
        outside_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42secret")

        board_dir = scoped.path("boards", board)
        bp_file = board_dir / "reference_blueprint.json"

        # 1. Board blueprint with absolute path -> rejected
        bp_file.write_text(json.dumps({"primary_reference": {"video_path": str(outside_mp4)}}), encoding="utf-8")
        ref_mp4, bp = render_ops._resolve_reference_assets(scoped, board, "cinematic-showcase")
        assert bp is not None
        assert ref_mp4 is None

        # 2. Board blueprint with relative `..` traversal -> rejected
        bp_file.write_text(json.dumps({"primary_reference": {"video_path": "../../../../../secret_outside.mp4"}}), encoding="utf-8")
        ref_mp4, _ = render_ops._resolve_reference_assets(scoped, board, "cinematic-showcase")
        assert ref_mp4 is None

        # 3. Board blueprint with escaping symlink inside board folder -> rejected (both explicit & fallback *.mp4 glob)
        escape_link = board_dir / "escape.mp4"
        escape_link.symlink_to(outside_mp4)
        bp_file.write_text(json.dumps({"primary_reference": {"video_path": "escape.mp4"}}), encoding="utf-8")
        ref_mp4, _ = render_ops._resolve_reference_assets(scoped, board, "cinematic-showcase")
        assert ref_mp4 is None
        escape_link.unlink()
        bp_file.unlink()

        # 4. Library blueprint with `..` traversal escaping data_root -> rejected
        fake_root = tmp_path / "fake_root"
        lib_dir = fake_root / "_library" / "style_research" / "cinematic-showcase"
        lib_dir.mkdir(parents=True)
        (lib_dir / "reference_blueprint.json").write_text(
            json.dumps({"primary_reference": {"local_video": "../../../../secret_outside.mp4"}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(data, "data_root", lambda: fake_root)
        ref_mp4, bp = render_ops._resolve_reference_assets(scoped, board, "cinematic-showcase")
        assert bp is not None
        assert ref_mp4 is None


# --- 5. BHS OpenClips Reflection & Production memory.index_run() ---------------------------------


class TestBHSOpenClipsReflectionAndRunIndexing:
    def test_bhs_reflection_diacritics_ekavian_and_ijekavian_classify_all_categories(self, tmp_path):
        ws, acc, board = _setup_account_board(tmp_path, language="sr", dialect="ijekavian", pack="plain")
        memory.patch_playbook(
            ws, acc, board, mode="append_section", section="Hooks", new_text="- Postojeće pravilo za kuku."
        )

        # Rejected verdict in BHS covering all 5 categories with diacritics + ijekavian + ekavian
        verdict = {
            "status": "rejected",
            "said": "Nikad ne stavljaj prenatrpano na kraju. Kuka na početku mora odmah da uhvati pažnju.",
            "ratings": [
                {"part": "izgled", "rating": "bad", "said": "Izbjegavaj jeftino i prenatrpano, pozadina je pretamna"},
                {"part": "montaža", "rating": "bad", "said": "Rezovi su prespori, montaža treba brži ritam"},
                {"part": "titlovi", "rating": "bad", "said": "Slova su sitna, čitljivost loša, uvijek u 2 reda"},
                {"part": "zvuk", "rating": "bad", "said": "Muzika je preglasna, glas naratora je pretih"},
                {"part": "uvod", "rating": "bad", "said": "Početak i kuka su slabi"},
            ],
        }
        ref = memory.propose_reflection(ws, acc, verdict=verdict, board_id=board)
        assert ref["requires_confirmation"] is True
        assert len(ref["tier1_memory"]["candidates"]) >= 5

        by_cat = {p["category"]: p for p in ref["tier2_patches"]}
        assert set(by_cat) >= {"visual_look", "pacing", "captions", "sound", "structure"}
        assert by_cat["visual_look"]["target"] == "style.md"
        assert by_cat["visual_look"]["section"] == "Avoid"
        assert by_cat["pacing"]["target"] == "manner.yaml"
        assert by_cat["pacing"]["section"] == "pacing"
        assert by_cat["captions"]["target"] == "manner.yaml"
        assert by_cat["captions"]["section"] == "captions"
        assert by_cat["sound"]["target"] == "manner.yaml"
        assert by_cat["sound"]["section"] == "sound"
        assert by_cat["structure"]["target"] == "INSTRUCTIONS.md"
        assert by_cat["structure"]["section"] == "Hooks"

        # Colours sub-section via BHS "boje" and Outro sub-section via BHS "završetak"
        ref2 = memory.propose_reflection(
            ws,
            acc,
            verdict={
                "status": "rejected",
                "said": "Boje su loše na zavrsetku.",
                "ratings": [
                    {"part": "boje", "rating": "bad", "said": "svuda ista boja na ekranu"},
                    {"part": "kraj", "rating": "bad", "said": "završetak bez jasnog poziva"},
                ],
            },
            board_id=board,
        )
        sections = {(p["category"], p["section"]) for p in ref2["tier2_patches"]}
        assert ("visual_look", "Colours") in sections
        assert ("structure", "Outro") in sections

        # Accepted verdict with BHS preference triggers extracts Tier 1 candidate; trivial BHS accept does not
        accepted_pref = memory.propose_reflection(
            ws,
            acc,
            verdict={
                "status": "accepted",
                "said": "Super, uvijek stavi naslov u 2 reda i bez muzike u uvodu.",
                "ratings": [],
            },
            board_id=board,
        )
        assert len(accepted_pref["tier1_memory"]["candidates"]) == 1
        assert accepted_pref["tier1_memory"]["candidates"][0]["kind"] == "preference"

        accepted_plain = memory.propose_reflection(
            ws,
            acc,
            verdict={"status": "accepted", "said": "Odlično izgleda.", "ratings": []},
            board_id=board,
        )
        assert accepted_plain["tier1_memory"]["candidates"] == []

    def test_render_and_verdict_index_runs_for_topic_and_hook_recall(self, tmp_path, monkeypatch):
        corekit.press(monkeypatch)
        ws, acc, board = _setup_account_board(tmp_path, language="en", pack="creator-talking-reel")
        scoped = ws.for_account(acc)

        # Build a static run with brief metadata via plan check + direct mocked asset
        plan_obj = {
            "version": 1,
            "kind": "static",
            "format": "plain-picture",
            "board": board,
            "sizes": ["1080x1080"],
            "brief": {
                "topic": "Espresso temperature stability",
                "goal": "trust",
                "formula": "paradox-payoff",
                "hook_mechanism": "contrarian",
                "share_trigger": "practical_value",
            },
            "items": [
                {
                    "id": "bg",
                    "job": "image",
                    "shape": "1:1",
                    "seen": "Clean studio espresso shot.",
                    "composition": {"headline": "Why 93C beats boiling water"},
                },
                {"id": "p1", "job": "panel", "refs": ["bg"]},
            ],
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_obj})
        assert checked["ok"] is True, checked
        run_id = checked["run"]["id"]

        # Seed a generated raw PNG + manifest row so render can build offline without provider network
        raw_rel = "raw/bg-r1-a.png"
        raw_path = scoped.path("runs", run_id, raw_rel)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        blob = png((30, 40, 50), 1080)
        raw_path.write_bytes(blob)
        plan_item = plan_obj["items"][0]
        from core import status as board_status
        seen_style = board_status.view(scoped, board)["items"][0]["seen"]
        row_from = {"item": files.digest(plan_item), "style": seen_style, "assets": {}, "rows": []}
        files.save_manifest(scoped, run_id, {
            "version": files.MANIFEST_VERSION,
            "rows": [{
                "id": "bg-r1-a",
                "item": "bg",
                "job": "image",
                "source": "generated",
                "file": raw_rel,
                "sha256": files.sha256(raw_path),
                "bytes": len(blob),
                "width": 1080,
                "height": 1080,
                "model": data.task("picture.draw")["default"],
                "usd": 0.0,
                "record": "jobs/j_seed.json",
                "from": row_from,
                "at": "2026-12-07T00:00:00Z",
            }],
        })

        # 1. `render` (`action: both`) indexes the run automatically into FTS5
        rendered = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert rendered["ok"] is True, rendered

        recalled_topic = tools.call(
            ws, "account", {"action": "recall", "account": acc, "kind": "run", "query": "Espresso contrarian"}
        )
        assert recalled_topic["ok"] is True
        assert len(recalled_topic["episodes"]) == 1
        ep = recalled_topic["episodes"][0]
        assert ep["kind"] == "run"
        assert ep["run_id"] == run_id
        assert "style=creator-talking-reel" in ep["summary"]
        assert "style=plain" not in ep["summary"]
        assert "Espresso temperature stability" in ep["summary"]
        assert "hook_mechanism=contrarian" in ep["summary"]
        assert "goal=trust" in ep["summary"]
        assert "Why 93C beats boiling water" in ep["summary"]

        # 2. Recording a verdict on an already-indexed run does NOT create a duplicate `run` episode
        out_rec = files.run(scoped, run_id)["outputs"][0]
        out_id = out_rec["id"]
        seen_sha = out_rec["sha256"]
        verd = tools.call(ws, "verdict", {
            "account": acc, "run": run_id, "output": out_id, "seen": seen_sha,
            "status": "accepted", "said": "Clean composition.",
        })
        assert verd["ok"] is True
        all_runs = tools.call(ws, "account", {"action": "recall", "account": acc, "kind": "run", "query": ""})
        assert len([e for e in all_runs["episodes"] if e["run_id"] == run_id]) == 1

        # 3. Recording a verdict on a second run that bypassed `render` STILL indexes its `run` summary!
        plan2 = {
            **plan_obj,
            "brief": {
                "topic": "Cold brew acidity myth",
                "goal": "leads",
                "hook_mechanism": "curiosity_gap",
            },
            "items": [
                {
                    "id": "bg",
                    "job": "image",
                    "shape": "1:1",
                    "seen": "Iced glass on marble counter.",
                    "composition": {"headline": "Cold brew is not lower acid"},
                },
                {"id": "p1", "job": "panel", "refs": ["bg"]},
            ],
        }
        run2_id = "r_22223333"
        files.save_plan(scoped, run2_id, plan2)
        out2_file = scoped.path("runs", run2_id, "out", "p1-1080x1080.png")
        out2_file.parent.mkdir(parents=True, exist_ok=True)
        out2_bytes = png((60, 70, 80), 32)
        out2_file.write_bytes(out2_bytes)
        out2_sha = files.sha256(out2_file)
        files.save_run(scoped, {
            "version": files.RUN_VERSION,
            "id": run2_id,
            "estimate": {"digest": "e2", "plan": "0" * 64, "board": {}, "total_usd": 0.0, "to_pay_usd": 0.0, "rows": [], "leaves": []},
            "takes": [],
            "outputs": [{
                "id": "p1-1080x1080",
                "panel": "p1",
                "size": "1080x1080",
                "file": "out/p1-1080x1080.png",
                "sha256": out2_sha,
                "bytes": len(out2_bytes),
                "width": 32,
                "height": 32,
                "engine": "native",
                "version": "2.0",
                "fonts": [],
                "layout": None,
                "picture": None,
                "logo": None,
                "measure": {"file": "out/p1-1080x1080.png", "sha256": out2_sha, "slots": {}},
                "from": "0" * 64,
                "at": "2026-12-07T00:00:00Z",
            }],
            "by": "local",
            "at": "2026-12-07T00:00:00Z",
        })
        verd2 = tools.call(ws, "verdict", {
            "account": acc, "run": run2_id, "output": "p1-1080x1080", "seen": out2_sha,
            "status": "accepted", "said": "Sharp headline.",
        })
        assert verd2["ok"] is True, verd2

        recalled_run2 = tools.call(
            ws, "account", {"action": "recall", "account": acc, "kind": "run", "query": "curiosity_gap Cold brew"}
        )
        assert recalled_run2["ok"] is True
        assert len(recalled_run2["episodes"]) == 1
        assert recalled_run2["episodes"][0]["run_id"] == run2_id
        assert "style=creator-talking-reel" in recalled_run2["episodes"][0]["summary"]
        assert "style=plain" not in recalled_run2["episodes"][0]["summary"]
        assert "Cold brew is not lower acid" in recalled_run2["episodes"][0]["summary"]
        assert "goal=leads" in recalled_run2["episodes"][0]["summary"]
