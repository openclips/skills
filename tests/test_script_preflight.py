"""The free plan check compares original spoken drafts to a Board or explicit observations."""
from __future__ import annotations

import json

import pytest

from core import files, hooks, tools
from tests import corekit


def _brief():
    return {
        "hook_mechanism": "question",
        "payoff_beat": "The handle points to a tiny scratch.",
        "script_beats": [
            {"start": 0, "end": 1.5, "role": "hook", "text": "Which cup is mine?",
             "visual": "Two nearly identical cups turn.", "opens": "scratch"},
            {"start": 1.5, "end": 3, "role": "proof", "text": "Turn the blue handle.",
             "visual": "A finger rolls one cup sideways."},
            {"start": 3, "end": 5, "role": "payoff", "text": "There. My little scratch.",
             "visual": "The chip catches the light.", "closes": "scratch"},
        ],
    }


def _check(tmp_path, brief, *, edit=None, items=(), board_doc=None):
    ws = corekit.stage(tmp_path / "work")
    if board_doc is not None:
        ws.write_json(ws.path("boards", "b", "reference_blueprint.json"), board_doc)
    report = {}
    warnings = hooks.check_plan_hooks(
        ws, {"kind": "video", "brief": brief, "edit": edit or {}}, {"id": "b"},
        list(enumerate(items)), {}, script_report=report,
    )
    json.dumps(report, allow_nan=False)
    return report, "\n".join(warnings)


def test_showcase_has_a_time_range_and_reveals_do_not_close_a_question(tmp_path):
    rows = [{"start": i, "end": i + 1, "role": role, "text": f"Look {i}.", "visual": f"Look {i} appears."}
            for i, role in enumerate(["hook", "item", "reveal", "item", "reveal", "cta"])]
    rows[0]["opens"] = "what sells the cup"
    report, warnings = _check(tmp_path, {"script_beats": rows})
    assert report["payoff_s"] is None
    assert report["review_windows"] == [{"code": "script_showcase_run", "start": 1, "end": 5, "beats": 4}]
    assert "Review 1–5s" in warnings and "[script_early_ask]" in warnings and "[script_loop_open]" in warnings


def test_an_answer_in_a_comparison_is_a_valid_reveal(tmp_path):
    brief = _brief()
    brief["script_beats"][-1]["role"] = "reveal"
    report, warnings = _check(tmp_path, brief)
    assert report["review_windows"] == [] and report["payoff_s"] == 3
    assert "script_loop_open" not in warnings


def test_exact_repeated_direction_counts_on_screen_and_ends_at_last_beat(tmp_path):
    brief = _brief()
    for row, visual in zip(brief["script_beats"], ["The cup turns.", "THE CUP turns", " The   cup turns! "]):
        row["visual"] = visual
    report, warnings = _check(tmp_path, brief)
    assert "continuous action" in warnings
    assert report["review_windows"] == [{"code": "script_repeated_visual", "start": 0, "end": 5, "beats": 3}]


def test_irregular_or_missing_visuals_do_not_make_a_false_repeat(tmp_path):
    brief = _brief()
    for row in brief["script_beats"]:
        row["visual"] = None
    report, warnings = _check(tmp_path, brief)
    assert report["review_windows"] == [] and "script_visual_missing" in warnings


def test_ask_after_unrelated_reveal_needs_the_actual_answer(tmp_path):
    brief = _brief()
    rows = brief["script_beats"]
    rows[1]["role"] = "reveal"
    rows.append({"start": 5, "end": 7, "role": "cta", "text": "Save it.", "visual": "Handle against glaze."})
    report, warnings = _check(tmp_path, brief)
    assert "script_early_ask" not in warnings and report["payoff_s"] == 3
    rows[2].pop("closes")
    _, warnings = _check(tmp_path / "unanswered", brief)
    assert "script_early_ask" in warnings


def test_plan_check_surfaces_report_without_creating_a_run_or_spending(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Pottery"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
    holder = ws.for_account(account)
    # The same Board name outside the active Account must never supply targets.
    ws.write_json(ws.path("boards", board, "reference_blueprint.json"), {"target_wpm": 400})
    holder.write_json(holder.path("boards", board, "reference_blueprint.json"), {
        "blueprint": {"hook_mechanic": "question", "hook_window_s": 1.5, "spoken_wpm_estimate": 144,
                      "beat_map": [{"role": "hook", "t0_s": 0, "t1_s": 3},
                                   {"role": "proof", "t0_s": 3, "t1_s": 6},
                                   {"role": "payoff", "t0_s": 6, "t1_s": 10}]},
    })
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["1280x720"], "brief": _brief(),
        "items": [{"id": "cup", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p",
                   "shots": [{"seconds": 5, "seen": "Turn the cup to reveal the scratch."}]}],
        "edit": {"script": "Which cup is mine? Turn the blue handle. There. My little scratch."},
    }
    args = {"action": "check", "account": account, "plan": plan}
    dry = tools.call(ws, "plan", {**args, "dry_run": True})
    assert dry["ok"] and dry["dry_run"], dry
    assert files.run_ids(holder) == [] and not ws.host.waiting
    report = dry["script_preflight"]
    assert report["words"] == 12 and report["payoff_s"] == 3
    assert report["planned_wpm"] == report["target_wpm"] == 144
    assert report["target_word_range"] == [11, 13]
    assert report["comparisons"] == {
        "pace": True, "beat_cadence": True, "hook_window": True, "declared_mechanism": True, "copy": False,
    }
    assert report["warning_codes"] == []
    assert "viewer retention" in report["not_checked"]
    checked = tools.call(ws, "plan", args)
    assert checked["ok"] and checked["script_preflight"] == report and not ws.host.waiting


def test_timing_and_structure_diagnostics_point_to_revisions(tmp_path):
    brief = _brief()
    first, middle, last = brief["script_beats"]
    first.update(end=2.1, visual="B-roll")
    middle.update(start=2.1, role="cta", text="It’s completely free.")
    last.update(role="proof", closes="other")
    brief["reference_blueprint"] = {
        "hook_mechanism": "contrarian", "target_wpm": 240, "hook_window_s": 1.5,
        "beat_map": [{"role": "hook", "t1_s": 1.5}, {"role": "proof", "t1_s": 3},
                     {"role": "payoff", "t1_s": 5}],
    }
    report, text = _check(tmp_path, brief)
    assert {
        "script_unsupported_promise", "script_hook_mechanism", "script_visual_missing", "script_early_ask",
        "script_loop_unknown", "script_loop_open", "script_payoff_missing", "script_hook_late",
        "script_beat_role", "script_beat_cadence", "script_reference_pace",
    } <= set(report["warning_codes"])
    assert "brief.script_beats[0].visual" in text and "18–22 words" in text and "near 1.5s" in text


def test_visual_cuts_are_not_speech_measurements(tmp_path):
    report, text = _check(tmp_path, _brief(), board_doc={
        "status": "measured_only", "primary_reference": {"duration_s": 5},
        "blueprint": {"spoken_wpm_estimate": 0, "avg_cut_interval_s": 0.4, "cut_times_s": [1, 2, 3],
                      "beat_map": [{"role": "shot", "t0_s": 0, "t1_s": 1},
                                   {"role": "shot", "t0_s": 1, "t1_s": 2}]},
    })
    assert report["target_wpm"] is None and report["target_word_range"] is None
    assert not any(report["comparisons"].values()) and not text


def test_joined_original_lines_copy_check_and_markup_are_consistent(tmp_path):
    brief = _brief()
    brief.update(reference_transcript="I rolled a green apple down the hill.", reference_blueprint={"duration_s": 4})
    report, text = _check(tmp_path, brief, items=[
        {"job": "voice", "text": "<HOST> I rolled @{color!} a"},
        {"job": "voice", "text": "<green|green> apple. || Quick!"},
    ])
    assert report["words"] == 6 and report["target_wpm"] == 120 and report["comparisons"]["copy"]
    assert "reference_copy_overlap" in text and "i rolled a green apple" in text
    assert "script_text_mismatch" in text


def test_annotated_edit_and_caption_claims_are_checked_even_without_voice_items(tmp_path):
    brief = _brief()
    brief.update(reference_transcript="Hide the tiny bell behind it.", verified_facts=["We packed 73 boxes."])
    report, text = _check(tmp_path, brief, edit={
        "script": "<HOST> Hide the @{secret!} tiny bell. <2|two more>.",
        "captions": [{"text": "Completely free. 73% faster."}],
    })
    assert report["words"] == 6 and report["word_source"] == "edit.script"
    assert "script_unsupported_promise" in text and "unsourced_numeric_claim" in text
    assert "reference_copy_overlap" in text and "secret" not in text


def test_dual_text_counts_speech_and_also_checks_the_displayed_number(tmp_path):
    line = "Pay <73%|seventy three percent> less."
    report, text = _check(tmp_path, _brief(), edit={"script": line}, items=[{"job": "voice", "text": line}])
    assert report["words"] == 5
    assert text.count("unsourced_numeric_claim") == 1 and "73%" in text


@pytest.mark.parametrize(("claim", "facts", "supported"), [
    ("73%", "The survey covered 173% of goal.", False),
    ("73%", "Anecdote about 73 people.", False),
    ("73%", "73 million units.", False),
    ("73%", "Trial conversion 73 percent.", True),
    ("7,3 posto", "Trial conversion 7.3%.", True),
    ("3×", "Verified 3x output.", True),
    ("€17", "USD $17.", False),
    ("€17", "Price 17 €.", True),
])
def test_numbers_need_matching_units(claim, facts, supported):
    codes = {f["code"] for f in hooks.lint_video_hook(claim, verified_facts=facts)}
    assert ("unsourced_numeric_claim" not in codes) == supported


@pytest.mark.parametrize("bad", [None, {}, False, {"start": True, "end": 1}, {"start": 1, "end": 1},
                                 {"start": 1, "end": float("inf")}, {"start": 1, "end": 3}])
def test_invalid_or_overlapping_beats_are_advisory_and_not_compared(tmp_path, bad):
    brief = _brief()
    brief["script_beats"][1] = bad
    report, text = _check(tmp_path, brief)
    assert "script_beat_timing" in text and report["planned_wpm"] is None
    assert not report["comparisons"]["beat_cadence"]


def test_duplicate_openers_and_insufficient_observations(tmp_path):
    brief = _brief()
    brief.update(reference_blueprint={"beat_map": [{"t1_s": 6}]},
                 staged_openers=[{"spoken": "Which cup?", "visual": "Turn the cup."},
                                 {"spoken": "Which cup!", "visual": "Lift the pot."},
                                 {"spoken": "Where's mine?", "visual": "Turn the cup!"}])
    report, text = _check(tmp_path, brief)
    assert text.count("brief_staged_opener_duplicate") == 2
    assert "script_beat_count" in text and not report["comparisons"]["beat_cadence"]
    assert _check(tmp_path, {}) == ({}, "")


def _timed_board(tmp_path):
    ws = corekit.stage(tmp_path / "work")
    a = tools.call(ws, "account", {"action": "create", "name": "Example", "language": "en"})["account"]
    b = tools.call(ws, "style", {"action": "fork", "pack": "plain", "account": a})["board"]["id"]
    return ws, {"account": a, "board": b}


def test_reusable_board_separates_editorial_turns_from_measured_shots(tmp_path, only_keys):
    only_keys({})
    ws, ctx = _timed_board(tmp_path)
    script = {"target_wpm": 144, "hook_mechanism": "question",
              "beats": [{"role": "hook", "end": 3}, {"role": "proof", "end": 6}, {"role": "payoff", "end": 10}]}
    patch = tools.call(ws, "style", {**ctx, "action": "patch", "manner_patch": {"script": script}})
    assert patch["ok"], patch
    view = tools.call(ws, "style", {**ctx, "action": "show"})
    assert view["manner"]["script"] == script
    assert view["script_targets"]["target_words"] == 24
    assert not view.get("reference_blueprint")
    brief = _brief()
    words = " ".join(b["text"] for b in brief["script_beats"])
    draft = {"seconds": 5, "mode": "performance", "portrait": "mug.png", "script": words, "brief": brief}
    route = tools.call(ws, "plan", {**ctx, "action": "route", "plan": draft})
    assert route["ok"], route
    assert route["script_targets"] == {
        "duration_s": 5, "target_wpm": 144, "target_words": 12, "hook_mechanism": "question",
        "beats": [{"start": 0, "end": 1.5, "role": "hook", "target_words": 4},
                  {"start": 1.5, "end": 3, "role": "proof", "target_words": 3},
                  {"start": 3, "end": 5, "role": "payoff", "target_words": 5}]}
    assert "script_duration_s" not in brief
    assert route["plan"]["brief"]["script_duration_s"] == 5
    for seconds in (2, 5, 12, 19, 41, 53, 60):
        r = tools.call(ws, "plan", {**ctx, "action": "route", "plan": {"seconds": seconds, "mode": "local"}})
        assert r["mode"] == "local" and r["video_only_usd"] == 0
        targets = r["script_targets"]
        assert targets["beats"][-1]["end"] == seconds
        assert sum(b["target_words"] for b in targets["beats"]) == targets["target_words"]
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": ctx["board"], "brief": brief,
            "items": [], "sizes": ["instagram/reel"], "edit": {"script": words, "beats": [
                {"widget": "kinetic-type-swap", "widget_vars": {"words": ["One", "Two"]}, "start": 0, "end": 5}]}}
    check = tools.call(ws, "plan", {"action": "check", "account": ctx["account"], "plan": plan, "dry_run": True})
    assert check["ok"], check["errors"]
    assert check["estimate"]["rows"] == [] and check["estimate"]["leaves"] == []
    report = check["script_preflight"]
    assert report["comparisons"]["beat_cadence"] and report["target_wpm"] == 144
    assert report["hook_window_s"] == 1.5 and report["planned_wpm"] == 144
    assert not any(code.startswith("script_") for code in report["warning_codes"])
    assert not files.run_ids(ws.for_account(ctx["account"])) and not ws.host.waiting


@pytest.mark.parametrize("bad", [
    {"beats": [{"role": "shot", "end": 2}]},
    {"beats": [{"role": "hook", "end": 2, "text": "Do not store this line."}]},
    {"beats": [{"role": "hook", "end": 2}, {"role": "proof", "end": 2}]},
    {"beats": [{"role": "hook", "end": 2}], "hook_mechanism": "mystery"},
    {"beats": [{"role": "hook", "end": 2}], "target_wpm": False},
    {"beats": [{"role": "hook", "end": 2}], "target_wpm": -7},
])
def test_invalid_script_targets_cannot_change_a_board(tmp_path, bad):
    ws, ctx = _timed_board(tmp_path)
    before = tools.call(ws, "style", {**ctx, "action": "show"})["manner"]
    patch = tools.call(ws, "style", {**ctx, "action": "patch", "manner_patch": {"script": bad}})
    assert not patch["ok"]
    assert tools.call(ws, "style", {**ctx, "action": "show"})["manner"] == before
