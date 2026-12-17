"""Offline tests for ADR-0014 Phase 1: Semantic Anchors, Dual Text, DP Fuzzy Aligner, and Timeline Reflow."""
from __future__ import annotations

import pytest

from core import anchors, frames, plans, timeline
from core.answer import Refused
from tests import corekit


def _asr(words: list[tuple[str, float, float]]) -> list[dict]:
    return [{"word": w, "start": s, "end": e} for w, s, e in words]


# --- 1. Script parser tests ---------------------------------------------------------------------


def test_parse_script_selections_moments_dual_text_roles_and_breaks():
    raw = (
        "<HOST> Welcome to || @{intro} <2012 | twenty twelve> *launch* @{/intro} "
        "@{~reveal!} <API | ej-pi-aj> <|silent-note> "
        "<GUEST> <New York|> is @{city} huge. @{/city~}"
    )
    parsed = anchors.parse_script(raw)
    assert parsed["ok"] is True
    assert parsed["has_markup"] is True
    assert parsed["roles"] == ["HOST", "GUEST"]
    # Spoken text strips markup, stars, role tags, cue breaks, and uses right-hand spoken dual text
    assert parsed["spoken_text"] == "Welcome to twenty twelve launch ej-pi-aj silent-note New York is huge."
    # Display units keep dual display text, omit `<|silent-note>`, preserve emphasis, roles & cue breaks
    disp = [(u["text"], u["emphasis"], u["role"], u["cue_break"]) for u in parsed["display_units"]]
    assert disp == [
        ("Welcome", False, "HOST", False),
        ("to", False, "HOST", False),
        ("2012", False, "HOST", True),
        ("launch", True, "HOST", False),
        ("API", False, "HOST", False),
        ("New York", False, "GUEST", True),
        ("is", False, "GUEST", False),
        ("huge.", False, "GUEST", False),
    ]
    assert parsed["selections"]["intro"] == {
        "start_idx": 2, "end_idx": 5, "start_affinity": "next", "end_affinity": "prev",
    }
    assert parsed["moments"]["reveal"] == {"idx": 5, "affinity": "prev"}
    assert parsed["selections"]["city"] == {
        "start_idx": 10, "end_idx": 11, "start_affinity": "next", "end_affinity": "next",
    }


def test_parse_script_reports_syntax_duplicate_unclosed_and_unmatched_errors():
    bad = "@{BAD_CAPS} hello @{dup} world @{dup} @{/ghost} <|>"
    parsed = anchors.parse_script(bad)
    assert parsed["ok"] is False
    kinds = {e["kind"] for e in parsed["errors"]}
    assert {"marker_syntax", "duplicate_anchor", "unmatched_close", "unclosed_selection", "empty_dual"} <= kinds


def test_strip_script_markup_produces_clean_tts_prose():
    raw = "<HOST> @{hook} Samo <1.600 € | hiljadu šesto eura> @{/hook} || @{cta!} klikni sada."
    assert anchors.strip_script_markup(raw) == "Samo hiljadu šesto eura klikni sada."


# --- 2. DP fuzzy aligner & boundary affinity tests ----------------------------------------------


def test_dp_align_handles_splits_merges_omissions_cyrillic_and_affinities():
    raw = (
        "@{first} OpenClips radi @{/first} "
        "@{~second} brzo i @{pop!} <2026 | dve hiljade dvadeset seste> @{/second}"
    )
    asr = _asr([
        ("Open", 0.0, 0.2),
        ("Clips", 0.22, 0.45),
        ("ради", 0.50, 0.85),       # Cyrillic ASR matching Latin script!
        ("brzo", 1.20, 1.50),       # 0.35 s pause between 0.85 and 1.20
        # "i" omitted by ASR!
        ("dve", 1.60, 1.80),
        ("hiljade", 1.82, 2.10),
        ("dvadeset", 2.12, 2.45),
        ("šeste", 2.47, 2.85),
    ])
    res = anchors.align_words(raw, asr, duration_s=3.0)
    assert res["matched"] is True
    assert [w["word"] for w in res["words"]] == ["OpenClips", "radi", "brzo", "i", "2026"]
    # "OpenClips" merges 0.0..0.45
    assert res["words"][0]["start"] == 0.0 and res["words"][0]["end"] == 0.45
    # "2026" spans the 4 spoken words 1.60..2.85
    assert res["words"][4]["start"] == 1.60 and res["words"][4]["end"] == 2.85
    # Pause ownership: `@{/first}` closes at 0.85 (prev end), `@{~second}` opens at 0.85 (prev end) so no gap!
    assert res["anchors"]["selections"]["first"] == {"start": 0.0, "end": 0.85}
    assert res["anchors"]["selections"]["second"] == {"start": 0.85, "end": 2.85}
    assert res["anchors"]["moments"]["pop"] == 1.60


def test_dp_align_bhs_currency_and_numbers():
    raw = "@{price} Samo 1.600 € plus PDV. @{/price}"
    asr = _asr([
        ("Samo", 0.1, 0.4),
        ("1600", 0.45, 0.9),
        ("eura", 0.92, 1.2),
        ("plus", 1.25, 1.5),
        ("PDV", 1.55, 1.9),
    ])
    res = anchors.align_words(raw, asr)
    assert res["matched"] is True
    assert [w["word"] for w in res["words"]] == ["Samo", "1.600 €", "plus", "PDV."]
    assert res["anchors"]["selections"]["price"] == {"start": 0.1, "end": 1.9}


# --- 3. Timeline compilation, SFX/visual/beat resolution, tight_cut remap, and plan check -------


def test_compile_timeline_resolves_visual_beat_sfx_anchors_roles_and_tight_cut(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    board = "b_0a1b2c3d"
    run_id = "r_0a1b2c3d"
    clip_rel = f"runs/{run_id}/raw/clip.mp4"
    sfx_rel = f"runs/{run_id}/raw/pop.wav"
    ws.path(clip_rel).parent.mkdir(parents=True, exist_ok=True)
    ws.path(clip_rel).write_bytes(b"mp4-placeholder")
    ws.path(sfx_rel).write_bytes(b"wav-placeholder")

    script = (
        "<HOST> @{hook} Tri pravila @{/hook} || "
        "<GUEST> @{proof} @{ding!} Prvo je <100% | sto posto> jasno. @{/proof}"
    )
    words = _asr([
        ("Tri", 0.0, 0.3),
        ("pravila", 0.35, 0.8),
        ("Prvo", 1.8, 2.1),    # 1.0 s pause before "Prvo"
        ("je", 2.15, 2.3),
        ("sto", 2.35, 2.6),
        ("posto", 2.65, 3.0),
        ("jasno", 3.05, 3.5),
    ])
    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["1080x1920"],
        "items": [{"id": "clip1", "job": "video", "shape": "9:16", "seconds": 5, "shots": [{"seconds": 5, "seen": "host"}]}],
        "edit": {
            "script": script,
            "words": words,
            "visuals": [
                {"id": "v_hook", "kind": "video", "source": clip_rel, "during_selection": "hook", "pad_end_s": 0.1},
                {"id": "v_proof", "kind": "video", "source": clip_rel, "during_selection": "proof"},
            ],
            "beats": [
                {"id": "b_ding", "device": "stat", "at_moment": "ding", "duration_s": 1.2, "value": "100%", "label": "Jasno"},
            ],
            "audio": {
                "sfx": [{"file": sfx_rel, "at_moment": "ding", "offset_s": -0.05}],
            },
        },
    }
    tl = timeline.compile_timeline(
        ws, run_id, plan=plan, manifest_rows={}, size_record=frames.size("1080x1920"),
    )
    assert tl["anchors"]["selections"]["hook"] == {"start": 0.0, "end": 0.8}
    assert tl["anchors"]["selections"]["proof"] == {"start": 1.8, "end": 3.5}
    assert tl["anchors"]["moments"]["ding"] == 1.8

    vis = {v["id"]: v for v in tl["tracks"]["visuals"]}
    assert vis["v_hook"]["start"] == 0.0 and vis["v_hook"]["end"] == 0.9
    assert vis["v_hook"]["anchor"] == "selection:hook"
    assert vis["v_proof"]["start"] == 1.8 and vis["v_proof"]["end"] == 3.5

    beat = tl["tracks"]["beats"][0]
    assert beat["start"] == 1.8 and beat["end"] == 3.0 and beat["anchor"] == "moment:ding"

    sfx = tl["tracks"]["audio"]["sfx"][0]
    assert sfx["at"] == 1.75 and sfx["anchor"] == "moment:ding"

    # Multi-speaker roles and explicit `||` cue splits propagated to captions
    caps = tl["tracks"]["captions"]
    assert caps[0]["role"] == "HOST" and caps[0]["text"] == "Tri pravila"
    assert any(c.get("role") == "GUEST" and "100%" in c["text"] for c in caps)

    # Remap across tight_cut removing the 0.8..1.8 pause (leaving 0.0..0.85 and 1.75..3.5)
    cuts = [
        {"src_in": 0.0, "src_out": 0.85, "at": 0.0},
        {"src_in": 1.75, "src_out": 3.5, "at": 0.85},
    ]
    remapped = timeline.remap_timeline_by_cuts(tl, cuts, trimmed_s=2.6, original_s=3.5)
    assert remapped["anchors"]["moments"]["ding"] == 0.9
    assert remapped["anchors"]["selections"]["proof"] == {"start": 0.9, "end": 2.6}
    assert remapped["tracks"]["beats"][0]["start"] == 0.9
    assert remapped["tracks"]["audio"]["sfx"][0]["at"] == 0.85


def test_compile_timeline_raises_on_missing_anchor_reference(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": "b_0a1b2c3d",
        "sizes": ["1080x1920"],
        "items": [],
        "edit": {
            "script": "@{hook} Hello world @{/hook}",
            "beats": [{"id": "b1", "device": "title", "at_moment": "nonexistent", "headline": "Oops"}],
        },
    }
    with pytest.raises(Refused) as exc:
        timeline.compile_timeline(ws, "r_0a1b2c3d", plan=plan, manifest_rows={}, size_record=frames.size("1080x1920"))
    assert exc.value.errors[0]["class"] == "reference"


def test_plan_check_validates_anchors_warns_unused_and_strips_tts_prompt(tmp_path, monkeypatch):
    from core import tools
    corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    board_id = tools.call(ws, "style", {"action": "new", "name": "Demo"})["board"]["id"]
    plan_ok = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "sizes": ["1080x1920"],
        "items": [
            {
                "id": "vo",
                "job": "voice",
                "text": "<HOST> @{hook} Samo <2026 | dve hiljade dvadeset seste> @{/hook} @{unused_mom!} radi.",
            }
        ],
        "edit": {
            "beats": [{"id": "b1", "device": "title", "during_selection": "hook", "headline": "Test"}],
        },
    }
    checked = plans.check(ws, plan_ok)
    assert not checked["errors"]
    # Unused anchor emits structured warning (zero silent drop)
    assert any(isinstance(w, dict) and w.get("code") == "unused_semantic_anchor" and "unused_mom" in w.get("anchors", [])
               for w in checked["warnings"])
    # TTS prompt is cleanly stripped of markup
    vo_paid = next(p for p in checked["paid"] if p["item"] == "vo")
    assert vo_paid["job"]["prompt"] == "Samo dve hiljade dvadeset seste radi."

    # Missing anchor reference fails plan check cleanly
    plan_bad = {
        **plan_ok,
        "edit": {"beats": [{"id": "b1", "device": "title", "during_selection": "ghost", "headline": "Test"}]},
    }
    bad_checked = plans.check(ws, plan_bad)
    assert any(e["class"] == "reference" and "ghost" in e["rule"] for e in bad_checked["errors"])
