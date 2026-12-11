"""Offline unit tests for `tools/script_bench.py`."""
from __future__ import annotations

from tools import script_bench


def test_lint_script_passes_tight_viral_4_beat_script():
    script = (
        "In 1953, a 27-year-old bicycle mechanic walked into surgery and lost every tomorrow forever. "
        "Henry Molaison suffered brutal seizures, so a Hartford surgeon removed two thumb-sized chambers deep inside his brain. "
        "The seizures stopped. His memory vanished. "
        "Every thirty seconds, Henry's world wiped completely blank. "
        "He read the same magazine a hundred times, greeting his own doctor like a stranger every single morning. "
        "Then in 1957, psychologist Brenda Milner placed a mirror and a five-pointed star on his desk. "
        "She asked him to trace it watching only the reflection. "
        "Day one was chaos. Day two got sharper. By day three, Henry traced a flawless star. "
        "Yet he swore he had never seen that test before. "
        "His conscious vault was gone. His hidden hands remembered everything."
    )
    obj = {
        "title": "The 30-Second Prisoner",
        "script": script,
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res = script_bench.lint_script(obj)
    assert res["ok"] is True, res
    assert res["lint_score"] == 10.0
    assert 115 <= res["word_count"] <= 145
    assert res["short_punches"] >= 3


def test_lint_script_penalizes_ai_slop_and_bloated_opener():
    bad = {
        "title": "Bad",
        "script": (
            "Imagine how fascinating and incredible this amazing neuroscience journey really is when we delve deep "
            "into the tapestry of memory and explore what happened next will shock you in this video."
        ),
        "beats": [{"beat": 1}],
    }
    res = script_bench.lint_script(bad)
    assert res["ok"] is False
    assert "banned_opener" in res["issues"]
    assert res["banned_hits"]
    assert res["lint_score"] < 5.0


def test_aggregate_blind_scores_ranks_models_cleanly():
    candidates = {
        "neon": {"output": {"title": "N", "script": "In 1953..."}, "lint": {"lint_score": 10.0, "word_count": 130, "hook_words": 12, "issues": []}, "cost_usd": 0.01},
        "carbon": {"output": {"title": "C", "script": "In 1953..."}, "lint": {"lint_score": 8.0, "word_count": 125, "hook_words": 14, "issues": []}, "cost_usd": 0.002},
        "opus-5.5": {"output": {"title": "O", "script": "In 1953..."}, "lint": {"lint_score": 10.0, "word_count": 132, "hook_words": 11, "issues": []}, "cost_usd": 0.05},
        "sonnet-5.5": {"output": {"title": "S", "script": "In 1953..."}, "lint": {"lint_score": 9.0, "word_count": 128, "hook_words": 13, "issues": []}, "cost_usd": 0.01},
    }
    blind_map = {"A": "carbon", "B": "opus-5.5", "C": "neon", "D": "sonnet-5.5"}
    judges = [
        {
            "judge": "neon",
            "winner_label": "B",
            "verdict_rationale": "B hits hardest.",
            "scores": {
                "A": {"hook_stop_power": 7.0, "character_and_stakes": 7.0, "cutaway_visualizability": 7.0, "spoken_rhythm_and_cadence": 7.0, "twist_and_payoff": 7.0, "zero_ai_slop": 8.0, "overall": 7.1, "critique": "Solid."},
                "B": {"hook_stop_power": 9.4, "character_and_stakes": 9.2, "cutaway_visualizability": 9.3, "spoken_rhythm_and_cadence": 9.1, "twist_and_payoff": 9.5, "zero_ai_slop": 9.6, "overall": 9.35, "critique": "Electric."},
                "C": {"hook_stop_power": 8.5, "character_and_stakes": 8.2, "cutaway_visualizability": 8.4, "spoken_rhythm_and_cadence": 8.5, "twist_and_payoff": 8.6, "zero_ai_slop": 9.0, "overall": 8.5, "critique": "Strong."},
                "D": {"hook_stop_power": 8.0, "character_and_stakes": 8.0, "cutaway_visualizability": 8.0, "spoken_rhythm_and_cadence": 8.0, "twist_and_payoff": 8.0, "zero_ai_slop": 8.5, "overall": 8.1, "critique": "Clean."},
            },
        }
    ]
    board = script_bench.aggregate_blind_scores(candidates, judges, blind_map)
    assert board[0]["model"] == "opus-5.5"
    assert board[1]["model"] == "neon"
    md = script_bench.render_report_markdown({
        "brand": "Northwind",
        "judges": ["neon"],
        "blind_map": blind_map,
        "winner": board[0],
        "leaderboard": board,
        "judge_panels": judges,
        "candidates": candidates,
        "total_cost_usd": 0.072,
    })
    assert "Claude Opus 5.5" in md
    assert "WINNER" in md
