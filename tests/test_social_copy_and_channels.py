"""Offline unit and end-to-end tests for ADR-0015 Phase 1 social copy, 9 channels, and publish bundle."""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import host as host_adapter
from adapters.providers import google as google_provider
from core import data, draw, files, outputs, social_copy, tools
from core.workspace import Workspace


def _make_rgba_logo(
    rgba_fill: tuple[int, int, int, int],
    *,
    width: int = 240,
    height: int = 70,
) -> bytes:
    canvas = np.zeros((height, width, 4), dtype=np.uint8)
    bgra = (rgba_fill[2], rgba_fill[1], rgba_fill[0], rgba_fill[3])
    canvas[14:height - 14, 14:width - 14] = bgra
    ok, buf = cv2.imencode(".png", canvas)
    assert ok
    return buf.tobytes()


class _InlineHost(host_adapter.Local):
    """Test host that runs `draw.run` in-process instead of spawning a subprocess."""

    def __init__(self, folder: Path):
        super().__init__(folder)
        self.root_ws: Workspace | None = None

    def spawn(self, name: str) -> None:
        acct_id, raw_name = name.split(":", 1) if ":" in name else (None, name)
        run_id = draw.of(raw_name)
        if run_id and self.root_ws is not None:
            target = self.root_ws.for_account(acct_id) if acct_id else self.root_ws
            draw.run(target, run_id)


def _setup_account_board(tmp_path: Path, *, language: str = "en", dialect: str = ""):
    ws_dir = tmp_path / "ws"
    ihost = _InlineHost(ws_dir)
    ws = Workspace(ws_dir, ihost)
    ihost.root_ws = ws

    acct_args: dict = {"action": "create", "name": "Signal Labs", "language": language}
    if dialect:
        acct_args["dialect"] = dialect
    acct_out = tools.call(ws, "account", acct_args)
    assert acct_out["ok"], acct_out
    acct_id = acct_out["account"]
    scoped = ws.for_account(acct_id)

    fork_out = tools.call(
        ws,
        "style",
        {"action": "fork", "account": acct_id, "pack": "product-commercial", "name": "Signal Static"},
    )
    assert fork_out["ok"], fork_out
    board_id = fork_out["board"]["id"] if isinstance(fork_out["board"], dict) else fork_out["board"]

    inbox = scoped.path("inbox")
    inbox.mkdir(parents=True, exist_ok=True)
    logo_path = inbox / "logo.png"
    logo_path.write_bytes(_make_rgba_logo((245, 245, 245, 255)))

    kept = tools.call(
        ws,
        "cast",
        {
            "action": "keep",
            "account": acct_id,
            "board": board_id,
            "asset": "logo",
            "name": "Signal Mark",
            "what": "clean light brand wordmark logo",
            "file": str(logo_path),
            "rights": "mine",
        },
    )
    assert kept["ok"], kept
    return ws, scoped, acct_id, board_id


# --- 1. Declarative 9-channel catalog & alias resolution -----------------------------------------


def test_all_nine_channels_declared_and_x_alias_resolves():
    expected = {
        "bluesky",
        "facebook",
        "instagram",
        "linkedin",
        "pinterest",
        "threads",
        "tiktok",
        "x-twitter",
        "youtube",
    }
    declared = set(data.channels())
    assert declared == expected

    required_post_keys = {
        "max_chars",
        "recommended_chars",
        "fold_chars",
        "count_unit",
        "url_char_cost",
        "max_hashtags",
        "max_images",
        "supports_thread",
        "supports_first_comment",
        "split_url_recommended",
        "supports_pdf_carousel",
        "style_cues",
    }
    for slug in sorted(expected):
        ch = data.channel(slug)
        assert isinstance(ch, dict), slug
        assert ch["platform"] == slug
        assert ch["slug"] == slug
        assert isinstance(ch.get("sizes"), dict) and len(ch["sizes"]) >= 1
        post = ch.get("post")
        assert isinstance(post, dict), slug
        assert required_post_keys <= set(post.keys()), f"{slug} missing post keys"
        assert isinstance(post["style_cues"], list) and len(post["style_cues"]) >= 2

    # Aliases resolve declaratively
    x_doc = data.channel("x")
    assert x_doc is not None
    assert x_doc["platform"] == "x-twitter"
    assert x_doc["slug"] == "x-twitter"
    assert x_doc["post"]["url_char_cost"] == 23

    li_alias = data.channel("linkedin-page")
    assert li_alias is not None and li_alias["platform"] == "linkedin"
    assert li_alias["post"]["supports_pdf_carousel"] is True

    assert data.channel("does-not-exist") is None


# --- 2. core.social_copy length, hashtags, errors, and craft warnings ----------------------------


def test_effective_length_chars_graphemes_and_x_url_cost():
    # Plain char counting
    assert social_copy.effective_length("Hello world", count_unit="chars", url_char_cost=0) == 11

    # Bluesky grapheme cluster counting: ZWJ family emoji, regional flag, skin tone, combining mark
    family_zwj = "👨\u200d👩\u200d👧\u200d👦"
    flag_me = "🇲🇪"
    thumbs_med = "👍🏽"
    combining_e = "e\u0301"
    sample = f"Hi {family_zwj}{flag_me}{thumbs_med}{combining_e}!"
    assert len(sample) > 8
    assert social_copy.effective_length(sample, count_unit="graphemes") == 8

    # X url_char_cost=23: long URL counts as 23 chars; trailing sentence punctuation stays outside URL span
    long_url = "https://example.com/research/2026/very-long-slug-for-social-copy-report?utm_source=x"
    x_text = f"Read: {long_url}."
    assert len(long_url) > 60
    assert social_copy.effective_length(x_text, count_unit="chars", url_char_cost=23) == len("Read: ") + 23 + 1


def test_extract_hashtags_ignores_hex_codes_urls_and_deduplicates():
    text = (
        "Palette accent #ffffff and #1A2B3C80 with #ProductDesign, #productdesign, "
        "#B2B_Growth, #1234, and https://example.com/docs#anchor-tag."
    )
    tags = social_copy.extract_hashtags(text, extra_tags=["#ffffff", "LaunchDay", "#b2b_growth"])
    assert tags == ["#ProductDesign", "#B2B_Growth", "#LaunchDay"]


def test_check_post_plan_hard_errors():
    plan = {
        "items": [
            {"id": "p1", "job": "panel"},
            {"id": "p2", "job": "panel"},
            {"id": "p3", "job": "panel"},
            {"id": "p4", "job": "panel"},
            {"id": "p5", "job": "panel"},
        ],
        "post": {
            "variants": [
                # Over max_chars on X (280) + over max_images (4)
                {
                    "channel": "x",
                    "text": "a" * 285,
                    "media_refs": ["p1", "p2", "p3", "p4", "p5"],
                },
                # Thread on non-thread channel (LinkedIn)
                {
                    "channel": "linkedin",
                    "text": "Opening post",
                    "thread": ["Second chained post"],
                },
                # Over alt_text_max on Pinterest (500)
                {
                    "channel": "pinterest",
                    "text": "Clean oak desk setup for home studio.",
                    "media_refs": ["p1"],
                    "alt_text": {"p1": "x" * 505},
                },
                # Unknown channel
                {
                    "channel": "nonexistent-social",
                    "text": "Hello from nowhere.",
                },
            ],
        },
    }
    errs, _warns, previews = social_copy.check_post_plan(plan, language="en")
    codes = {e["code"] for e in errs}
    assert "social_copy_max_chars_exceeded" in codes
    assert "social_copy_too_many_images" in codes
    assert "social_copy_thread_unsupported" in codes
    assert "social_copy_alt_text_too_long" in codes
    assert "social_copy_unknown_channel" in codes
    assert len(previews) == 4
    assert previews[0]["canonical_channel"] == "x-twitter"
    assert previews[0]["effective_chars"] == 285


def test_check_post_plan_craft_warnings_en_and_bhs_ijekavian():
    # LinkedIn: above recommended (>1200), long single-line fold hook (>210), split-URL without first_comment,
    # too many hashtags (>5), missing alt_text on p2, EN cliché, and hex leak.
    opening_240 = "Elevate your workflow today with verified operational metrics " + ("word " * 40)
    body_long = opening_240 + "\n\n" + ("Concrete team proof across six regions. " * 28)
    body_long += " https://example.com/bench #1 #a #b #c #d #e #f #abcdef"

    plan_en = {
        "items": [{"id": "p1", "job": "panel"}, {"id": "p2", "job": "panel"}],
        "post": {
            "variants": [
                {
                    "channel": "linkedin",
                    "text": body_long,
                    "media_refs": ["p1", "p2"],
                    "alt_text": {"p1": "Chart showing cycle time drop."},
                }
            ]
        },
    }
    errs_en, warns_en, previews_en = social_copy.check_post_plan(plan_en, language="en")
    assert errs_en == []
    warn_codes = {w["code"] for w in warns_en}
    assert "social_copy_above_recommended" in warn_codes
    assert "social_copy_fold_hook" in warn_codes
    assert "social_copy_split_url" in warn_codes
    assert "social_copy_too_many_hashtags" in warn_codes
    assert "social_copy_missing_alt_text" in warn_codes
    assert "social_copy_cliche" in warn_codes
    assert "social_copy_hex_leak" in warn_codes
    assert previews_en[0]["below_fold_truncated"] is True

    # BHS ekavian leak on ijekavian Account
    plan_bhs = {
        "items": [{"id": "p1", "job": "panel"}],
        "post": {
            "variants": [
                {
                    "channel": "instagram",
                    "text": "Novo rešenje za vaše vreme i nedeljni izveštaj tima.",
                    "alt_text": {"p1": "Pregled rezultata po sektorima."},
                }
            ]
        },
    }
    errs_bhs, warns_bhs, _ = social_copy.check_post_plan(plan_bhs, language="sr", dialect="ijekavian")
    assert errs_bhs == []
    assert any(w["code"] == "social_copy_bhs_ekavian_leak" for w in warns_bhs)


# --- 3. plan guide topic: social-copy ------------------------------------------------------------


def test_plan_guide_social_copy_returns_dynamic_channels_and_guide(tmp_path: Path):
    ws_dir = tmp_path / "gws"
    ws = Workspace(ws_dir, host_adapter.Local(ws_dir))
    out = tools.call(ws, "plan", {"action": "guide", "topic": "social-copy"})
    assert out["ok"], out
    text = out["text"]
    assert "CHANNELS" in text
    for slug in data.channels():
        assert f"`{slug}`" in text
    assert "first_comment" in text
    assert len(text) > 400

    # Also verify Step-2 detailed channel discovery helper
    detail = social_copy.channels_guide_block(["x", "linkedin"])
    assert "CHANNELS" in detail
    assert "`x-twitter`" in detail and "url_cost=23" in detail
    assert "`linkedin`" in detail and "pdf_carousel" in detail


# --- 4. End-to-end static run: plan check -> render build -> verify -> verdict -> tamper ---------


def test_end_to_end_linkedin_carousel_post_bundle_and_verdict_invalidation(tmp_path: Path, monkeypatch):
    ws, scoped, acct_id, board_id = _setup_account_board(tmp_path, language="en")

    # Copy deliberately exceeds LinkedIn's 210-char fold AND contains raw HTML/script tokens to verify escaping.
    linkedin_copy = (
        "We audited 140 quarterly launches & found one leak.\n\n"
        "Teams cut review loops in half once briefs stopped carrying <script>alert(\"xss\")</script> "
        "noise and every visual shipped beside its channel-native copy, alt text, and clean PDF deck.\n\n"
        "Swipe both slides to see the exact before/after numbers and process checklist. #Operations #B2B"
    )
    assert len(linkedin_copy) > 210

    carousel_plan = {
        "version": 1,
        "kind": "static",
        "format": "social-carousel",
        "board": board_id,
        "sizes": ["linkedin/carousel"],
        "items": [
            {"id": "slide-1", "job": "panel", "assets": ["logo"], "logo_placement": "top-right"},
            {"id": "slide-2", "job": "panel", "assets": ["logo"], "logo_placement": "top-right"},
        ],
        "post": {
            "source_url": "https://example.com/q4-launch-audit",
            "variants": [
                {
                    "channel": "linkedin",
                    "text": linkedin_copy,
                    "first_comment": "Full benchmark dataset: https://example.com/q4-launch-audit",
                    "media_refs": ["slide-1", "slide-2"],
                    "alt_text": {
                        "slide-1": "Slide 1 cover card showing Signal Labs wordmark on dark ground.",
                        "slide-2": "Slide 2 closing card summarizing the Q4 audit takeaway.",
                    },
                },
                {
                    "channel": "x",
                    "text": "140 launches audited: pairing copy + slides cut review cycles by 50%.",
                    "thread": [
                        "Every visual ships with strict char budgets and verified alt text: https://example.com/q4-launch-audit",
                    ],
                    "media_refs": ["slide-1", "slide-2"],
                    "alt_text": {
                        "slide-1": "Cover slide with Signal Labs mark.",
                        "slide-2": "Closing summary slide.",
                    },
                },
            ],
        },
    }

    # 1) plan check on invalid post variant STILL returns post_preview so agents see live char stats
    bad_plan = {
        **carousel_plan,
        "post": {
            "variants": [
                {"channel": "x", "text": "x" * 290},
            ],
        },
    }
    bad_chk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": bad_plan})
    assert not bad_chk["ok"]
    assert any(e.get("code") == "social_copy_max_chars_exceeded" for e in bad_chk["errors"])
    assert isinstance(bad_chk.get("post_preview"), list) and len(bad_chk["post_preview"]) == 1
    assert bad_chk["post_preview"][0]["effective_chars"] == 290

    # 2) plan check on valid carousel plan succeeds and exposes post_preview
    chk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": carousel_plan})
    assert chk["ok"], chk["errors"]
    assert isinstance(chk.get("post_preview"), list) and len(chk["post_preview"]) == 2
    assert chk["post_preview"][0]["canonical_channel"] == "linkedin"
    assert chk["post_preview"][0]["below_fold_truncated"] is True
    assert chk["post_preview"][1]["canonical_channel"] == "x-twitter"
    run_id = chk["run"]["id"] if isinstance(chk["run"], dict) else chk["run"]

    # 3) render build produces 2 PNGs, out/post.json, out/preview.html, and out/carousel.pdf
    built = tools.call(ws, "render", {"action": "build", "account": acct_id, "run": run_id})
    assert built["ok"], built
    run_dir = scoped.path("runs", run_id)
    out_dir = run_dir / "out"
    post_json_path = out_dir / "post.json"
    preview_html_path = out_dir / "preview.html"
    pdf_path = out_dir / "carousel.pdf"

    assert post_json_path.is_file()
    assert preview_html_path.is_file()
    assert pdf_path.is_file()

    # Verify out/post.json structure
    bundle_doc = json.loads(post_json_path.read_text(encoding="utf-8"))
    assert bundle_doc["version"] == 1
    assert bundle_doc["run_id"] == run_id
    assert bundle_doc["pdf"]["file"] == "out/carousel.pdf"
    assert bundle_doc["pdf"]["pages"] == 2
    assert [v["canonical_channel"] for v in bundle_doc["variants"]] == ["linkedin", "x-twitter"]
    assert len(bundle_doc["media"]) == 2

    # Verify out/preview.html security & rendering invariants
    preview_before_verify = preview_html_path.read_text(encoding="utf-8")
    assert 'http-equiv="Content-Security-Policy"' in preview_before_verify
    assert "default-src 'none'" in preview_before_verify
    assert "<script" not in preview_before_verify.lower()
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in preview_before_verify
    assert "fold-divider" in preview_before_verify
    assert "verify: pending" in preview_before_verify

    # Verify out/carousel.pdf is a valid 2-page PDF 1.4
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"/Count 2" in pdf_bytes

    pb_view = built["post_bundle"]
    assert pb_view["id"] == outputs.POST_BUNDLE_ID
    assert pb_view["state"] == "built"
    assert pb_view["approval_status"] == "draft"
    assert pb_view["pdf"].endswith("/out/carousel.pdf")
    combined_sha = pb_view["combined_sha256"]
    assert len(combined_sha) == 64

    # 4) render verify (with mocked static critic) checks post_copy alignment AND refreshes out/preview.html
    seen_prompts: list[str] = []

    def _fake_analyze(paths, *, system, prompt, schema, record=None, model="gemini-4-argon", max_tokens=4096, thinking="low"):
        seen_prompts.append(prompt)
        return {
            "answer": {
                "headline_seen": "",
                "subline_seen": "",
                "cta_seen": "",
                "domain_seen": "",
                "price_seen": "",
                "steps_seen": [],
                "all_text_seen": [],
                "logo_present": True,
                "logo_matches_reference": True,
                "added_logo": False,
                "duplicate_text": False,
                "garbled_or_misspelled_text": False,
                "missing_diacritics": False,
                "text_over_product": False,
                "anatomy_ok": True,
                "person_framing_ok": True,
                "logo_collision": False,
                "logo_over_person": False,
                "logo_aligned_with_layout": True,
                "product_present": True,
                "product_is_hero": True,
                "surface_text_clean": True,
                "ad_fills_frame": True,
                "other_brand_shown": False,
                "software_as_object": False,
                "invented_screen_text": False,
                "scene_matches_brand": True,
                "copy_aligned_with_post": False,
                "post_alignment_note": "Slide shows 45% while post claims 50%.",
                "craft_score": 88,
                "defects": [],
                "fix_suggestion": "",
            },
            "usage": {"in": 800, "out": 150},
            "usd": 0.005,
            "finish": "done",
        }

    monkeypatch.setattr(google_provider, "analyze_images", _fake_analyze)
    est_dig = tools.call(ws, "render", {"action": "verify", "account": acct_id, "run": run_id, "critic": True})["critic_estimate"]["digest"]
    ver = tools.call(ws, "render", {
        "action": "verify", "account": acct_id, "run": run_id, "critic": True,
        "approve": {"estimate": est_dig, "said": "yes"},
    })
    assert ver["ok"] and ver["status"] == "ready", ver
    assert len(seen_prompts) == 2
    assert all("ACCOMPANYING POST COPY:" in p for p in seen_prompts)
    assert all("140 quarterly launches" in p for p in seen_prompts)
    c_first = next(iter(ver["critic"]["outputs"].values()))
    assert c_first["copy_aligned_with_post"] is False
    assert "post_copy_mismatch" in c_first["soft_warnings"]

    preview_after_verify = preview_html_path.read_text(encoding="utf-8")
    assert "verify: ready" in preview_after_verify
    assert "verify: pending" not in preview_after_verify

    # 5) verdict on output="post-bundle" succeeds with combined_sha256 -> approval_status == "accepted"
    accepted = tools.call(
        ws,
        "verdict",
        {
            "account": acct_id,
            "run": run_id,
            "output": outputs.POST_BUNDLE_ID,
            "seen": combined_sha,
            "status": "accepted",
            "said": "Slides, PDF deck, and LinkedIn/X copy all look ready to publish.",
            "ratings": [{"part": "copy", "rating": "good"}],
        },
    )
    assert accepted["ok"], accepted
    ctx_ok = tools.call(ws, "context", {"account": acct_id, "run": run_id})
    assert ctx_ok["ok"]
    assert ctx_ok["post_bundle"]["state"] == "built"
    assert ctx_ok["post_bundle"]["approval_status"] == "accepted"

    # 5b) Real render-built run_dir flows cleanly through out-of-core tools/publish_bridge.py (--dry-run)
    from tools import publish_bridge
    gate_ok = publish_bridge.verify_publish_gate(run_dir)
    assert gate_ok["ok"] and gate_ok["mode"] == "post-bundle"
    pz_payload = publish_bridge.map_to_postiz(gate_ok["bundle"], run_dir=run_dir)
    by_ch = {p["channel"]: p for p in pz_payload["posts"]}
    assert "140 quarterly launches" in by_ch["linkedin"]["value"][0]["content"]
    assert by_ch["linkedin"]["comments"] == [{"content": "Full benchmark dataset: https://example.com/q4-launch-audit"}]
    assert by_ch["linkedin"]["settings"]["carousel_pdf"]["file"] == "out/carousel.pdf"
    assert len(by_ch["x-twitter"]["value"]) == 2
    assert "140 launches audited" in by_ch["x-twitter"]["value"][0]["content"]
    assert "strict char budgets" in by_ch["x-twitter"]["value"][1]["content"]

    # 6) Editing out/post.json invalidates approval to "needs_review" and refuses stale seen
    tampered = json.loads(post_json_path.read_text(encoding="utf-8"))
    tampered["variants"][0]["posts_and_comments"][0]["text"] += " (edited silently)"
    post_json_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    ctx_after_post_edit = tools.call(ws, "context", {"account": acct_id, "run": run_id})
    assert ctx_after_post_edit["post_bundle"]["state"] == "stale"
    assert ctx_after_post_edit["post_bundle"]["approval_status"] == "needs_review"

    refused_post = tools.call(
        ws,
        "verdict",
        {
            "account": acct_id,
            "run": run_id,
            "output": outputs.POST_BUNDLE_ID,
            "seen": combined_sha,
            "status": "accepted",
            "said": "Trying to reuse stale approval.",
        },
    )
    assert not refused_post["ok"]

    # 7) Updating ONLY plan.post via plan check + render build rebuilds post-bundle without short-circuiting
    updated_plan = {
        **carousel_plan,
        "post": {
            **carousel_plan["post"],
            "variants": [
                {
                    **carousel_plan["post"]["variants"][0],
                    "text": linkedin_copy + "\n\nUpdated with verified Q4 closing figures.",
                },
                carousel_plan["post"]["variants"][1],
            ],
        },
    }
    rechk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "run": run_id, "plan": updated_plan})
    assert rechk["ok"], rechk["errors"]
    rebuilt = tools.call(ws, "render", {"action": "build", "account": acct_id, "run": run_id})
    assert rebuilt["ok"], rebuilt
    assert outputs.POST_BUNDLE_ID in rebuilt["built"]
    assert rebuilt["post_bundle"]["state"] == "built"
    new_combined = rebuilt["post_bundle"]["combined_sha256"]
    assert new_combined != combined_sha

    reaccepted = tools.call(
        ws,
        "verdict",
        {
            "account": acct_id,
            "run": run_id,
            "output": outputs.POST_BUNDLE_ID,
            "seen": new_combined,
            "status": "accepted",
            "said": "Approved updated post copy.",
        },
    )
    assert reaccepted["ok"], reaccepted
    ctx_reok = tools.call(ws, "context", {"account": acct_id, "run": run_id})
    assert ctx_reok["post_bundle"]["approval_status"] == "accepted"

    # 8) Changing a rendered frame PNG invalidates post-bundle approval to "needs_review" and refuses stale seen
    slide1_png = out_dir / "slide-1-linkedin-carousel.png"
    assert slide1_png.is_file()
    slide1_png.write_bytes(slide1_png.read_bytes() + b"\x00")

    ctx_after_png_edit = tools.call(ws, "context", {"account": acct_id, "run": run_id})
    assert ctx_after_png_edit["post_bundle"]["state"] == "stale"
    assert ctx_after_png_edit["post_bundle"]["approval_status"] == "needs_review"

    refused_png = tools.call(
        ws,
        "verdict",
        {
            "account": acct_id,
            "run": run_id,
            "output": outputs.POST_BUNDLE_ID,
            "seen": new_combined,
            "status": "accepted",
            "said": "Trying to reuse approval after PNG changed.",
        },
    )
    assert not refused_png["ok"]


def test_plan_check_applies_account_ijekavian_dialect_to_post_copy(tmp_path: Path):
    ws, _scoped, acct_id, board_id = _setup_account_board(tmp_path, language="sr", dialect="ijekavian")
    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board_id,
        "sizes": ["instagram/post-portrait"],
        "items": [
            {"id": "p1", "job": "panel", "assets": ["logo"], "logo_placement": "top-right"},
        ],
        "post": {
            "variants": [
                {
                    "channel": "instagram",
                    "text": "Novo rešenje za vaše vreme.",
                    "alt_text": {"p1": "Vizual sa logotipom brenda."},
                }
            ]
        },
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": plan})
    assert chk["ok"], chk["errors"]
    assert any(
        isinstance(w, dict) and w.get("code") == "social_copy_bhs_ekavian_leak"
        for w in chk["warnings"]
    )
