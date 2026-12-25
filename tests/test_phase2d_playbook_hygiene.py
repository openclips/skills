"""Offline regression tests for Playbook consolidation, `direct.md` parity,
and hero block clearance."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from core import catalog

ROOT = Path(__file__).resolve().parent.parent

NON_PLAIN_SLUGS = sorted(
    p.parent.name for p in catalog.default_root().glob("*/style.yaml") if p.parent.name != "plain"
)

RETIRED_V1_TOOLS = (
    "board_add",
    "board_draw",
    "board_keep",
    "board_show",
    "board_learn",
    "board_decide",
    "plan_check",
    "generate_start",
    "edit_build",
    "edit_verify",
    "person_add",
    "verify_run",
    "verdict_record",
)


@pytest.mark.parametrize("slug", NON_PLAIN_SLUGS)
def test_non_plain_playbooks_are_concise_reference_direct_md_and_have_zero_v1_tools(slug: str):
    path = ROOT / "packs" / "styles" / slug / "INSTRUCTIONS.md"
    raw = path.read_bytes()
    text = raw.decode("utf-8")

    assert len(raw) <= 18_000, f"{slug}/INSTRUCTIONS.md is {len(raw)} bytes (must be <= 18000)"
    assert "direct.md" in text, f"{slug}/INSTRUCTIONS.md must point to packs/guides/direct.md"

    for retired in RETIRED_V1_TOOLS:
        assert not re.search(rf"\b{re.escape(retired)}\b", text), (
            f"{slug}/INSTRUCTIONS.md contains retired v1 tool name `{retired}`"
        )


DRAWN_SLUGS = ("data-news-breakdown", "faceless-story", "launch-film", "lecture-explainer", "one-scene-nine-styles",
               "prompts-kit", "saas-product-demo", "scale-diagram-explainer", "ui-morph-reel")


@pytest.mark.parametrize("slug", DRAWN_SLUGS)
def test_a_drawn_style_says_when_to_blur_and_where_a_sound_lands(slug: str):
    text = (ROOT / "packs" / "styles" / slug / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    assert "`edit.motion_blur`" in text and "`hit_at`" in text


def test_direct_guide_documents_phase1_capabilities_and_has_zero_v1_tools():
    path = ROOT / "packs" / "guides" / "direct.md"
    text = path.read_text(encoding="utf-8")
    low = text.lower()

    for token in (
        "branded-prop",
        "rights: publisher",
        "sheet_notes",
        "tight_cut",
        "edit.trims",
        "spelled()",
        "dialect",
        "spoken_languages",
        "tools/critic.py",
        "--mode speech",
        "--mode sound",
    ):
        assert token in low, f"packs/guides/direct.md missing Phase 1 capability `{token}`"

    for retired in RETIRED_V1_TOOLS:
        assert not re.search(rf"\b{re.escape(retired)}\b", text), (
            f"packs/guides/direct.md contains retired v1 tool name `{retired}`"
        )


def test_product_commercial_documents_52_pct_hero_block_and_push_in_rule():
    text = (ROOT / "packs" / "styles" / "product-commercial" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    low = text.lower()

    assert "<= 52%" in text, "product-commercial/INSTRUCTIONS.md must specify the <= 52% hero block rule"
    assert "<= 58%" not in text, "product-commercial/INSTRUCTIONS.md still contains superseded <= 58% rule"
    assert "push-in" in low and "caption" in low, (
        "product-commercial/INSTRUCTIONS.md must keep captions off push-in hero shots"
    )
