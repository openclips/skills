"""Offline unit & integration tests for Wave 1C (P1 Research & Idea Bank Intelligence Engine).

Covers:
- Organic viral scoring (6h floor, channel median, weighted ln(o)*ln(b), SQLite snapshot rise_per_day,
  creator_pct, vs_pace, vs_topic, emerging creators, hashtag-stripped must_match, EN + BHS language filtering)
- Competitor ad Union-Find clustering (copy fingerprint & landing path), ad_score math, EN+BHS offer tags
- Search demand 5-week smoothing, peak windows >= 1.15, start_by_week wraparound, EN+BHS buyer queries
- VOC 9-bucket classification (exact verbatim preservation, `?` questions, top phrases)
- Transcript segmentation (<4s hook <=25w, last 5s CTA, WPM, 6 phases, content atoms)
- Sequential FIT -> SAFETY -> TIMING trend-jacking gate & Counterfactual/STEPPS/Replicability teardown
- Idea Bank (>=38/50 hard gate, batch share warnings, 3+ identical taste reasons -> hygienic ACCOUNT.md proposal)
- Research Money Gate ($0 free, explicit digest approval, auto_approve_under, budget_ceiling class=='budget')
- Mocked pure-I/O adapters (`yt_free` <lang>-orig json3, `yt_api`, `scrapecreators` JIT OpenAPI, Apify spend cap, `brand_crawl`)
"""
from __future__ import annotations

from datetime import date, timedelta
import json
import math
import socket
import sqlite3
from urllib.parse import parse_qs, urlparse

import pytest

from adapters import env as adapter_env, network
from adapters.research import brand_crawl, sources
from core import accounts, memory, research
from core.answer import Refused
from tests import corekit


def _public_dns(ip: str = "93.184.216.34"):
    def _fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443))]
    return _fake_getaddrinfo


def _make_account(tmp_path, *, auto_approve_under: float = 0.0, budget_ceiling: float | None = None):
    ws = corekit.workspace(tmp_path / "ws")
    rec, _ = accounts.create(
        ws,
        name="Test Brand",
        language="en",
        auto_approve_under=auto_approve_under,
        budget_ceiling=budget_ceiling,
    )
    return ws, rec["id"]


# --- 1. Organic Viral Scoring & Longitudinal Snapshots -------------------------------------------

class TestOrganicScoring:
    def test_six_hour_floor_outlier_bands_weighted_and_emerging(self):
        items = [
            # Channel A: 5 posts, median views = 1000
            {"platform": "yt", "id": "a1", "title": "Coffee tips 1", "channel": "BrewLab", "views": 800, "age_days": 5.0, "followers": 20000},
            {"platform": "yt", "id": "a2", "title": "Coffee tips 2", "channel": "BrewLab", "views": 1000, "age_days": 4.0, "followers": 20000},
            {"platform": "yt", "id": "a3", "title": "Coffee tips 3", "channel": "BrewLab", "views": 1200, "age_days": 3.0, "followers": 20000},
            {"platform": "yt", "id": "a4", "title": "Coffee tips 4", "channel": "BrewLab", "views": 2000, "age_days": 2.0, "followers": 20000},
            {"platform": "yt", "id": "a5", "title": "Coffee breakout", "channel": "BrewLab", "views": 12000, "age_days": 0.05, "followers": 20000},
            # Channel B: tiny 50-view channel with 20x hit (1000 views)
            {"platform": "yt", "id": "b1", "title": "Tiny hit", "channel": "MicroCafe", "views": 1000, "channel_median": 50, "age_days": 2.0, "followers": 500},
            # Channel C: large 100k channel with 5x hit (500k views) -> higher weighted than 20x on 50 views!
            {"platform": "yt", "id": "c1", "title": "Big channel hit", "channel": "MegaCoffee", "views": 500000, "channel_median": 100000, "age_days": 2.0, "followers": 300000},
        ]
        scored = research.score_organic_items(items)
        by_id = {r["item_id"]: r for r in scored}

        # 6h floor: age_days=0.05 < 0.25 -> early=True and per_day = 12000 / 0.25 = 48000
        a5 = by_id["a5"]
        assert a5["early"] is True
        assert a5["per_day"] == pytest.approx(12000 / 0.25)
        assert a5["baseline"] == pytest.approx(1200.0)  # median of [800, 1000, 1200, 2000, 12000] = 1200
        assert a5["vs_channel"] == pytest.approx(10.0)
        assert a5["outlier_band"] == "viral"
        assert a5["creator_pct"] == 100.0
        assert by_id["a1"]["creator_pct"] == 0.0
        assert a5["emerging"] is True  # followers 20k <= 50k and outlier >= 3.0

        # Bands: rising (>=1.5), normal (<1.5), strong (>=3.0)
        assert by_id["a4"]["outlier_band"] == "rising"  # 2000/1200 = 1.667
        assert by_id["a2"]["outlier_band"] == "normal"
        assert by_id["c1"]["outlier_band"] == "strong"  # 5.0x
        assert by_id["c1"]["emerging"] is False  # followers 300k > 50k
        assert by_id["c1"]["early"] is False

        # Exact weighted formula: ln(o) * ln(baseline)
        expected_c1 = round(math.log(5.0) * math.log(100000.0), 4)
        expected_b1 = round(math.log(20.0) * math.log(50.0), 4)
        assert by_id["c1"]["weighted"] == expected_c1
        assert by_id["b1"]["weighted"] == expected_b1
        assert by_id["c1"]["weighted"] > by_id["b1"]["weighted"]

        # vs_pace and vs_topic populated and positive
        assert a5["vs_pace"] > 0
        assert a5["vs_topic"] > 0

    def test_must_match_strips_hashtags_and_filters_bhs_and_en(self):
        items = [
            {"platform": "yt", "id": "m1", "title": "Morning vlog #espresso #coffee", "channel": "DailyLife", "views": 5000, "age_days": 2.0},
            {"platform": "yt", "id": "m2", "title": "Best espresso grinder for your kitchen", "channel": "HomeBarista", "views": 9000, "age_days": 2.0},
            {"platform": "yt", "id": "m3", "title": "Zašto je cijena espresso kafe porasla i gdje kupiti najbolji aparat", "channel": "KafaCG", "views": 8000, "age_days": 2.0},
            {"platform": "yt", "id": "m4", "title": "Зашто је овај espresso рецепт најбољи за јутро", "channel": "КафаСРБ", "views": 7000, "age_days": 2.0},
            {"platform": "yt", "id": "m5", "title": "Warum diese espresso Maschine der beste Test ist", "channel": "KaffeeDE", "views": 6000, "age_days": 2.0},
        ]

        matched = research.score_organic_items(items, must_match=["espresso"])
        ids = {r["item_id"] for r in matched}
        assert "m1" not in ids  # hashtag-only #espresso was stripped
        assert {"m2", "m3", "m4", "m5"} == ids

        bhs_only = research.score_organic_items(items, must_match=["espresso"], language="bhs")
        assert {r["item_id"] for r in bhs_only} == {"m3", "m4"}

        en_only = research.score_organic_items(items, must_match=["espresso"], language="en")
        assert {r["item_id"] for r in en_only} == {"m2"}

    def test_longitudinal_rise_per_day_across_sqlite_snapshots(self, tmp_path):
        ws, acc_id = _make_account(tmp_path)

        # Snapshot 1 at T0
        res1 = research.ingest_scout_data(ws, acc_id, {
            "items": [{
                "platform": "yt",
                "id": "v100",
                "title": "Why this workflow saves 4 hours every week",
                "channel": "OpsLab",
                "views": 1000,
                "channel_median": 500,
                "age_days": 1.0,
                "captured_at": "2026-11-01T00:00:00Z",
            }],
        })
        assert res1["items"][0]["rise_per_day"] is None

        # Snapshot 2 only 30 minutes later (< 1.0h threshold) -> still None
        res_too_soon = research.ingest_scout_data(ws, acc_id, {
            "items": [{
                "platform": "yt",
                "id": "v100",
                "title": "Why this workflow saves 4 hours every week",
                "channel": "OpsLab",
                "views": 1200,
                "channel_median": 500,
                "age_days": 1.02,
                "captured_at": "2026-11-01T00:30:00Z",
            }],
        })
        assert res_too_soon["items"][0]["rise_per_day"] is None

        # Snapshot 3 at T0 + 12.5h (12h after Snapshot 2) -> (4200 - 1200) / 0.5d = 6000.0/day
        res3 = research.ingest_scout_data(ws, acc_id, {
            "items": [{
                "platform": "yt",
                "id": "v100",
                "title": "Why this workflow saves 4 hours every week",
                "channel": "OpsLab",
                "views": 4200,
                "channel_median": 500,
                "age_days": 1.52,
                "captured_at": "2026-11-01T12:30:00Z",
            }],
        })
        assert res3["items"][0]["rise_per_day"] == pytest.approx(6000.0)

        queried = research.query_scout_data(ws, acc_id, kind="items", min_outlier=5.0)
        assert queried["count"] == 1
        assert queried["rows"][0]["rise_per_day"] == pytest.approx(6000.0)


# --- 2. Competitor Ads Clustering, Scoring & Offer Tags ------------------------------------------

class TestCompetitorAds:
    def test_union_find_transitive_clustering_score_math_and_bhs_en_offers(self, tmp_path):
        ads = [
            # Ad 1 & Ad 2 share normalized 25-word copy fingerprint
            {
                "ad_id": "ad1",
                "advertiser": "Solis Skin",
                "source": "meta",
                "body": "Stop wasting money on harsh cleansers. Try our gentle botanical serum risk-free with 25% off and free shipping today only!",
                "cta": "Book a demo",
                "landing_url": "https://solisskin.example/offer-a?utm_source=fb",
                "days_active": 120,
                "active": True,
                "reach": 50000,
            },
            {
                "ad_id": "ad2",
                "advertiser": "Solis Skin",
                "source": "meta",
                "body": "Stop wasting money on harsh cleansers! Try our gentle botanical serum risk-free with 25% off and free shipping today only.",
                "cta": "Take the quiz",
                "landing_url": "https://solisskin.example/winter-bundle?utm_campaign=v2",
                "days_active": 30,
                "active": False,
                "days_since_stopped": 7,
                "reach": 20000,
            },
            # Ad 3 has different copy, but shares landing_domain + landing_path with Ad 2 -> transitive cluster of 3!
            {
                "ad_id": "ad3",
                "advertiser": "Solis Skin",
                "source": "meta",
                "body": "Bundle pack of 3 rated 4.9 stars by 12,000+ customers. Starting at $29/mo with free trial and money-back guarantee.",
                "cta": "Shop bundle",
                "landing_url": "https://www.solisskin.example/winter-bundle/?utm_campaign=v3",
                "days_active": 10,
                "active": False,
                "days_since_stopped": 30,
                "reach": 10000,
            },
            # Ad 4: separate BHS advertiser testing BHS offer tags
            {
                "ad_id": "ad4",
                "advertiser": "Bora Care",
                "source": "meta",
                "body": "20% popusta samo danas! Besplatna dostava, garancija povrata novca, već od 19 EUR. Uradi kviz i zakaži besplatne konsultacije. Preko 5000+ zadovoljnih kupaca, paket ponuda i 7 dana besplatno.",
                "cta": "Zakaži poziv",
                "landing_url": "https://boracare.example/akcija",
                "days_active": 45,
                "active": True,
                "reach": 30000,
            },
        ]

        res = research.score_competitor_ads(ads)
        by_id = {a["ad_id"]: a for a in res["ads"]}

        # Transitive Union-Find: ad1, ad2, ad3 share one cluster of size 3; ad4 is separate cluster of size 1
        assert by_id["ad1"]["cluster_id"] == by_id["ad2"]["cluster_id"] == by_id["ad3"]["cluster_id"]
        assert by_id["ad4"]["cluster_id"] != by_id["ad1"]["cluster_id"]
        assert by_id["ad1"]["variants"] == 3
        assert by_id["ad4"]["variants"] == 1
        assert len(res["clusters"]) == 2
        assert sorted(c["size"] for c in res["clusters"]) == [1, 3]

        # Exact score formula check on ad1:
        # L = ln(1+120)/ln(121) = 1.0
        # V = ln(3)/ln(10)
        # A = 1.0 (active)
        # R = 1.0 (highest reach among 4 ads: 3/3 = 1.0)
        exp_score1 = round(100.0 * min(1.0, 0.5 * 1.0 + 0.3 * (math.log(3) / math.log(10)) + 0.2 * 1.0 + 0.15 * 1.0), 1)
        assert by_id["ad1"]["ad_score"] == exp_score1

        # Verify capping at 100.0 when variants >= 10
        capped = research.score_competitor_ads([{
            "ad_id": "cap1", "advertiser": "BigCo", "body": "20% off", "days_active": 120,
            "variants": 10, "active": True, "reach": 100000,
        }])
        assert capped["ads"][0]["ad_score"] == 100.0

        # Exact score check on ad2:
        # L = ln(31)/ln(121), V = ln(3)/ln(10), A = 0.5 (stopped 7d <= 14d), R = 1/3 (20000 beats 10000 out of 3 others)
        exp_L2 = math.log(31) / math.log(121)
        exp_V2 = math.log(3) / math.log(10)
        exp_R2 = 1.0 / 3.0
        exp_score2 = round(100.0 * min(1.0, 0.5 * exp_L2 + 0.3 * exp_V2 + 0.2 * 0.5 + 0.15 * exp_R2), 1)
        assert by_id["ad2"]["ad_score"] == exp_score2
        assert by_id["ad3"]["components"]["A"] == 0.0  # stopped 30d > 14d

        # All 10 required offer tags extracted across EN & BHS copy!
        all_en_tags = set(by_id["ad1"]["offer_tags"]) | set(by_id["ad2"]["offer_tags"]) | set(by_id["ad3"]["offer_tags"])
        expected_10 = {
            "discount_pct", "free_trial", "free_shipping", "limited_time", "money_back",
            "bundle", "quiz_funnel", "booking_demo", "social_proof_number", "price_anchor",
        }
        assert expected_10.issubset(all_en_tags)

        bhs_tags = set(by_id["ad4"]["offer_tags"])
        assert expected_10.issubset(bhs_tags)

        # Free rescore via ingest & query roundtrip
        ws, acc_id = _make_account(tmp_path)
        research.ingest_scout_data(ws, acc_id, {"ads": ads})
        stored_ads = research.query_scout_data(ws, acc_id, kind="ads")
        assert stored_ads["count"] == 4
        assert stored_ads["rows"][0]["ad_id"] == "ad1"


# --- 3. Search Demand Seasonality ----------------------------------------------------------------

class TestDemandCurve:
    def test_smoothing_two_peaks_start_by_wraparound_and_en_bhs_buyer_queries(self):
        start = date(2024, 1, 1)
        weekly = []
        for wk in range(104):
            d = start + timedelta(weeks=wk)
            iso_w = min(52, d.isocalendar()[1])
            # Two distinct peaks: week ~3 (early Jan -> tests wraparound start_by_week!) and week ~26 (summer)
            val = 30.0
            if iso_w in (1, 2, 3, 4, 5):
                val = 90.0
            elif iso_w in (24, 25, 26, 27, 28):
                val = 75.0
            # +25% YoY growth in second year
            if wk >= 52:
                val *= 1.25
            weekly.append({"date": d.isoformat(), "value": round(val, 2)})

        rising = [
            "best ski jacket price",
            "winter coat near me",
            "kolika je cijena jakne za skijanje",
            "gdje kupiti najbolji kaput popust",
            "funny snow cat video",
            "weather tomorrow",
        ]
        res = research.analyze_demand_curve("winter jacket", weekly, rising_queries=rising, lead_weeks=4)

        assert res["weeks"] == 104
        assert len(res["smoothed_series"]) == 104
        assert len(res["seasonal_index"]) == 52
        assert len(res["peaks"]) == 2
        assert all(p["index"] >= 1.15 for p in res["peaks"])

        # Top peak around week 3 -> rise_week around 1 or 52 -> start_by_week wraps cleanly into 1..52
        assert 1 <= res["start_by_week"] <= 52
        top_peak = res["peaks"][0]
        expected_start_by = ((top_peak["rise_week"] - 1 - 4) % 52) + 1
        assert top_peak["start_by_week"] == expected_start_by

        assert res["vs_last_year"] == pytest.approx(25.0, abs=1.0)
        assert res["trend_2y"] == pytest.approx(25.0, abs=1.0)

        buyer_texts = {q["query"] for q in res["buyer_queries"]}
        assert "best ski jacket price" in buyer_texts
        assert "winter coat near me" in buyer_texts
        assert "kolika je cijena jakne za skijanje" in buyer_texts
        assert "gdje kupiti najbolji kaput popust" in buyer_texts
        assert "funny snow cat video" not in buyer_texts


# --- 4. VOC 9-Bucket Classification & Transcript Segmentation ------------------------------------

class TestVocAndTranscript:
    def test_voc_nine_buckets_verbatim_preservation_and_top_phrases(self):
        raw_comments = [
            "Where can I buy this? How much is shipping?",
            "Honestly this is a game changer, love this so much!",
            "Too expensive and looks like a scam honestly",
            "I struggle with dry skin every winter, so annoying",
            "Please make a travel size! Wish you had a mini version",
            "Switched from CeraVe instead of paying double",
            "Terrible quality, worst purchase, total trash",
            "Gdje kupiti ovo, kolika je cijena? Bukvalno kida ali brate preskupo!!",
            "Gdje kupiti ovo i da li ima dostava za Podgoricu?",
            "Bilo bi super da napravite veće pakovanje",
        ]
        res = research.classify_voc_comments(raw_comments)

        assert res["total"] == len(raw_comments)
        # All 9 buckets exist and populated
        expected_buckets = {
            "questions", "objections", "pains", "buying_intent",
            "product_requests", "praise", "alternatives", "sentiment_negative", "verbatim_language",
        }
        assert set(res["bucket_counts"].keys()) == expected_buckets
        for b in expected_buckets:
            assert res["bucket_counts"][b] >= 1, f"expected bucket `{b}` to match"

        # Exact verbatim slang preserved character-for-character
        slang_verbatim = "Gdje kupiti ovo, kolika je cijena? Bukvalno kida ali brate preskupo!!"
        assert any(it["verbatim"] == slang_verbatim for it in res["items"])
        assert slang_verbatim in res["questions"]
        assert len(res["questions"]) == 3

        # Repeated phrase "Gdje kupiti ovo" surfaced in top_phrases
        phrases_low = [p["phrase"].lower() for p in res["top_phrases"]]
        assert any("gdje kupiti" in p for p in phrases_low)

    def test_transcript_segmentation_timed_and_plain(self):
        segments = [
            {"start": 0.0, "duration": 2.5, "text": "Stop wasting hours editing captions by hand."},
            {"start": 2.5, "duration": 1.4, "text": "Here is the faster way."},
            {"start": 5.0, "duration": 5.0, "text": "Most creators spend half their week tweaking fonts manually."},
            {"start": 10.0, "duration": 5.0, "text": "The real secret is locking your typography once in a board."},
            {"start": 15.0, "duration": 5.0, "text": "We tested 40 videos and cut render turnaround by 73%."},
            {"start": 20.0, "duration": 5.0, "text": "So now every reel ships on brand in ten minutes."},
            {"start": 26.0, "duration": 4.0, "text": "Comment BOARD below to grab the checklist."},
        ]
        res = research.segment_transcript("", segments=segments, duration_s=30.0)

        assert "Stop wasting hours" in res["hook_text"]
        assert "Here is the faster way." in res["hook_text"]
        assert len(res["hook_text"].split()) <= 25
        assert "Comment BOARD below" in res["cta_text"]
        assert res["wpm"] == pytest.approx(round(res["word_count"] / 30.0 * 60.0, 1))
        assert set(res["phases"].keys()) == {"hook", "setup", "claim", "evidence", "payoff", "cta"}
        assert res["phases"]["hook"] == res["hook_text"]
        assert res["phases"]["cta"] == res["cta_text"]
        assert "73%" in res["phases"]["evidence"]
        assert len(res["content_atoms"]) >= 2

        # Fallback without timed segments enforces <= 25 words on hook
        long_first = " ".join(f"word{i}" for i in range(40)) + ". Final takeaway here. Follow for more."
        res_plain = research.segment_transcript(long_first)
        assert len(res_plain["hook_text"].split()) == 25
        assert res_plain["cta_text"] == "Follow for more."


# --- 5. Trend-Jacking Sequential Gate & Counterfactual Teardown ----------------------------------

class TestTrendGateAndTeardown:
    def test_strict_sequential_fit_safety_timing_order(self):
        # 1. Fails FIT -> stops at fit, NEVER evaluates safety or timing even when stage is emerging!
        r_fit = research.evaluate_trend_gate({"fit": False, "topic": "tragedy", "stage": "emerging"})
        assert r_fit["decision"] == "skip"
        assert r_fit["blocked_at"] == "fit"
        assert r_fit["gates_evaluated"] == ["fit"]

        # 2. Passes FIT, fails SAFETY (hard-no topic) -> stops at safety, NEVER evaluates timing!
        r_safe = research.evaluate_trend_gate({"fit": True, "topics": ["medical_misinfo"], "stage": "emerging"})
        assert r_safe["decision"] == "skip"
        assert r_safe["blocked_at"] == "safety"
        assert r_safe["gates_evaluated"] == ["fit", "safety"]

        # 3. Passes FIT + SAFETY, TIMING = emerging / rising -> go
        for stage in ("emerging", "rising"):
            r_go = research.evaluate_trend_gate({"fit": True, "topic": "product_design", "stage": stage})
            assert r_go["decision"] == "go"
            assert r_go["passed"] is True
            assert r_go["gates_evaluated"] == ["fit", "safety", "timing"]

        # 4. Peak -> watch; saturated / dead -> skip
        r_watch = research.evaluate_trend_gate({"fit": True, "topic": "ai_workflows", "stage": "peak"})
        assert r_watch["decision"] == "watch"
        for stage in ("saturated", "dead"):
            r_late = research.evaluate_trend_gate({"fit": True, "topic": "ai_workflows", "stage": stage})
            assert r_late["decision"] == "skip"
            assert r_late["blocked_at"] == "timing"

    def test_counterfactual_teardown_and_low_confidence_screen(self):
        strong = research.evaluate_teardown({
            "drivers": [
                {"element": "3-second visual proof before talking", "classification": "DRIVER", "counterfactual_reason": "Without visual proof up front, retention drops below 40%."},
                {"element": "Tight cut cadence", "classification": "SUPPORTING", "counterfactual_reason": "Reinforces pace but cannot save a weak opening claim."},
                {"element": "Blue shirt", "classification": "INCIDENTAL", "counterfactual_reason": "Changing shirt colour does not alter viewer behavior."},
            ],
            "share_triggers": ["practical_value", "social_currency", "relatability"],
            "sample_size": 14,
            "replicability": {
                "account_size_bias": False,
                "luck_one_off": False,
                "one_time_moment": False,
                "survivorship_bias": False,
            },
        })
        assert strong["valid"] is True
        assert strong["low_confidence"] is False
        assert strong["confidence"] == "high"
        assert strong["replicable"] is True

        # Low sample size (<10) flags low confidence
        small_n = research.evaluate_teardown({
            "drivers": [
                {"element": "Shock hook", "classification": "DRIVER", "counterfactual_reason": "Hook drives initial stop rate."},
            ],
            "share_triggers": ["high_arousal_emotion"],
            "sample_size": 4,
            "replicability": {"account_size_bias": True},
        })
        assert small_n["valid"] is True
        assert small_n["low_confidence"] is True
        assert small_n["confidence"] == "low"
        assert small_n["replicable"] is False
        assert any("sample_size_min_10" in w for w in small_n["warnings"])

        # Invalid classification & unknown trigger fail validation
        bad = research.evaluate_teardown({
            "drivers": [{"element": "Hook", "classification": "MAGIC", "counterfactual_reason": ""}],
            "share_triggers": ["unknown_trigger"],
            "sample_size": 12,
        })
        assert bad["valid"] is False
        assert len(bad["errors"]) >= 3


# --- 6. Idea Bank & Taste > Virality Auto-Rule Proposal ------------------------------------------

class TestIdeaBank:
    def test_hard_reject_under_38_accept_above_and_taste_rule_proposal(self, tmp_path):
        ws, acc_id = _make_account(tmp_path)

        # 37/50 MUST be hard-rejected
        with pytest.raises(Refused) as exc_info:
            research.create_ideas(ws, acc_id, [{
                "title": "Weak generic tip",
                "hook": "Here is a tip",
                "reach": "core",
                "goal": "views",
                "source_refs": ["yt:a1"],
                "scores": {"hook": 7, "clarity": 8, "proof": 7, "callout": 7, "fit": 8},  # 37/50
            }])
        assert exc_info.value.errors[0]["class"] == "quality"
        assert research.list_ideas(ws, acc_id) == []

        # Batch of 4 ideas >= 38/50 with low fresh_market & experiment shares triggers warnings
        res = research.create_ideas(ws, acc_id, [
            {
                "title": f"Strong grounded angle {i}",
                "hook": f"Why 73% of buyers miss this check #{i}",
                "reach": "core" if i % 2 == 0 else "near",
                "goal": "leads" if i < 2 else "trust",
                "source_refs": [f"yt:v{i}"],
                "fresh_market": i == 0,   # 25% < 50% -> warning
                "is_experiment": False,   # 0% < 20% -> warning
                "scores": {"hook": 8, "clarity": 8, "proof": 8, "callout": 7, "fit": 8},  # 39/50
            }
            for i in range(4)
        ])
        assert res["count"] == 4
        assert len(res["warnings"]) >= 2

        leads_ideas = research.list_ideas(ws, acc_id, goal="leads")
        assert len(leads_ideas) == 2

        # Rate 3 ideas with identical normalized reason -> triggers Taste > Virality proposal on #3!
        ids = [r["id"] for r in res["created"]]
        r1 = research.rate_idea(ws, acc_id, idea_id=ids[0], decision="reject", reason="Too clickbaity for our brand")
        assert r1["status"] == "rejected"
        assert r1["taste_rule_proposal"] is None

        r2 = research.rate_idea(ws, acc_id, idea_id=ids[1], decision="reject", reason="too clickbaity for our brand!")
        assert r2["taste_rule_proposal"] is None

        r3 = research.rate_idea(ws, acc_id, idea_id=ids[2], decision="reject", reason="  Too   clickbaity for our brand. ")
        prop = r3["taste_rule_proposal"]
        assert prop is not None
        assert prop["triggered"] is True
        assert prop["principle"] == "Taste > Virality"
        assert prop["occurrences"] == 3

        # Verify proposal passes memory hygiene and applies cleanly to ACCOUNT.md!
        patch_args = prop["memory_patch"]["args"]
        memory.check_hygiene(patch_args["content"])
        applied = memory.update_memory(
            ws,
            scope="account",
            account_id=acc_id,
            mode=patch_args["mode"],
            content=patch_args["content"],
            reason=patch_args["reason"],
        )
        assert "Taste > Virality" in applied["text"]
        assert "Too clickbaity" in applied["text"]


# --- 7. Money Gate for Paid Scout Fetches --------------------------------------------------------

class TestScoutMoneyGate:
    def test_free_explicit_auto_approve_and_budget_ceiling(self, tmp_path):
        # Account 1: strict default (auto_approve_under=0, budget_ceiling=0.30)
        ws, acc1 = _make_account(tmp_path, auto_approve_under=0.0, budget_ceiling=0.30)

        # Free source passes with approve=None
        est_free = research.estimate_scout_fetch(ws, acc1, {"source": "yt_free", "count": 50})
        assert est_free["total_usd"] == 0.0
        ok_free = research.check_scout_approval(ws, acc1, est_free, approve=None)
        assert ok_free["approved"] is True
        assert ok_free["how"] == "free"

        # Paid source within budget ($0.20 <= $0.30): requires explicit approval digest + said
        est_paid = research.estimate_scout_fetch(ws, acc1, {"source": "apify_ads", "count": 20})
        assert est_paid["total_usd"] == pytest.approx(0.20)
        assert est_paid["requires_approval"] is True

        with pytest.raises(Refused) as missing_app:
            research.check_scout_approval(ws, acc1, est_paid, approve=None)
        assert missing_app.value.errors[0]["class"] == "approval"

        with pytest.raises(Refused) as wrong_dig:
            research.check_scout_approval(ws, acc1, est_paid, approve={"estimate": "deadbeef", "said": "yes"})
        assert wrong_dig.value.errors[0]["class"] == "approval"

        with pytest.raises(Refused) as empty_said:
            research.check_scout_approval(ws, acc1, est_paid, approve={"estimate": est_paid["digest"], "said": "   "})
        assert empty_said.value.errors[0]["class"] == "approval"

        ok_exp = research.check_scout_approval(ws, acc1, est_paid, approve={"estimate": est_paid["digest"], "said": "go ahead"})
        assert ok_exp["approved"] is True
        assert ok_exp["how"] == "explicit"

        # Paid source over budget_ceiling ($0.50 > $0.30): MUST fail with class == 'budget' even with approval!
        est_over = research.estimate_scout_fetch(ws, acc1, {"source": "apify_ads", "count": 50})
        assert est_over["exceeds_budget"] is True
        with pytest.raises(Refused) as over_err:
            research.check_scout_approval(ws, acc1, est_over, approve={"estimate": est_over["digest"], "said": "yes"})
        assert over_err.value.errors[0]["class"] == "budget"

        # Account 2: auto_approve_under=0.25 -> $0.10 auto-approves without explicit approval
        rec2, _ = accounts.create(ws, name="Auto Acc", auto_approve_under=0.25, budget_ceiling=1.0)
        acc2 = rec2["id"]
        est_small = research.estimate_scout_fetch(ws, acc2, {"source": "apify_tiktok", "count": 20})
        assert est_small["total_usd"] == pytest.approx(0.10)
        assert est_small["eligible_auto_approve"] is True
        ok_auto = research.check_scout_approval(ws, acc2, est_small, approve=None)
        assert ok_auto["approved"] is True
        assert ok_auto["how"] == "auto_approve_under"


# --- 8. Mocked Pure-I/O Adapters (Zero Live Sockets) ---------------------------------------------

class TestResearchAdapters:
    def test_yt_free_selects_orig_json3_over_ai_dub(self, monkeypatch):
        fake_info = {
            "id": "vid123",
            "title": "Kako izabrati aparat za kafu",
            "channel": "KafaLab",
            "channel_id": "UC123",
            "view_count": 25000,
            "like_count": 1200,
            "comment_count": 80,
            "channel_follower_count": 9000,
            "duration": 42,
            "language": "sr",
            "upload_date": "20261101",
            "automatic_captions": {
                "en": [{"ext": "json3", "url": "https://captions.example/dubbed-en.json3"}],
                "sr-orig": [
                    {"ext": "vtt", "url": "https://captions.example/sr-orig.vtt"},
                    {"ext": "json3", "url": "https://captions.example/sr-orig.json3"},
                ],
            },
            "comments": [
                {"author": "Marko", "text": "Gdje kupiti ovaj model?", "like_count": 14, "parent": "root"},
                {"author": "Reply", "text": "Sub-reply ignored", "like_count": 1, "parent": "c1"},
            ],
        }
        assert sources.select_orig_caption_url(fake_info) == "https://captions.example/sr-orig.json3"

        fetched_urls: list[str] = []

        def fake_call(method, url, **kwargs):
            fetched_urls.append(url)
            return {
                "events": [
                    {"tStartMs": 0, "dDurationMs": 2000, "segs": [{"utf8": "Nemoj kupiti pogrešan aparat."}]},
                    {"tStartMs": 38000, "dDurationMs": 3000, "segs": [{"utf8": "Piši KAFA u komentar."}]},
                ]
            }

        monkeypatch.setattr(socket, "getaddrinfo", _public_dns())
        monkeypatch.setattr(network, "call", fake_call)
        seen_cmd_args: list[list[str]] = []

        def fake_runner(args):
            seen_cmd_args.append(list(args))
            return fake_info

        res = sources.fetch_youtube_ytdlp({"url": "https://www.youtube.com/watch?v=vid123"}, runner=fake_runner)
        assert seen_cmd_args[0][-2:] == ["--", "https://www.youtube.com/watch?v=vid123"]
        assert res["cost_usd"] == 0.0
        assert fetched_urls == ["https://captions.example/sr-orig.json3"]
        assert len(res["items"]) == 1
        assert len(res["transcripts"]) == 1
        assert "Nemoj kupiti" in res["transcripts"][0]["text"]
        assert len(res["voc_comments"]) == 1
        assert res["voc_comments"][0]["verbatim"] == "Gdje kupiti ovaj model?"

    def test_scrapecreators_jit_openapi_and_api_fetch(self, monkeypatch):
        monkeypatch.setenv("SCRAPECREATORS_API_KEY", "fake-sc-key")
        calls: list[tuple[str, str, dict | None]] = []

        def fake_call(method, url, **kwargs):
            calls.append((method, url, kwargs.get("headers")))
            if url.endswith("/openapi.json"):
                return {"openapi": "3.1.0", "paths": {"/v1/tiktok/profile": {"get": {}}}}
            return {"profile": {"handle": "testbrand", "followers": 15000}}

        monkeypatch.setattr(network, "call", fake_call)
        res = sources.fetch_scrapecreators({
            "endpoint": "v1/tiktok/profile",
            "params": {"handle": "testbrand"},
            "inspect_schema": True,
            "count": 1,
        })
        assert calls[0][1] == "https://docs.scrapecreators.com/v1/tiktok/profile/openapi.json"
        assert calls[1][1] == "https://api.scrapecreators.com/v1/tiktok/profile?handle=testbrand"
        assert calls[1][2] == {"x-api-key": "fake-sc-key"}
        assert res["openapi_spec"]["openapi"] == "3.1.0"
        assert res["data"]["profile"]["handle"] == "testbrand"

    def test_apify_spend_cap_guard_and_mocked_run(self, monkeypatch):
        monkeypatch.setenv("APIFY_TOKEN", "fake-apify-token")
        monkeypatch.setenv("APIFY_MAX_USD_PER_RUN", "0.50")

        # 1. Exceeding hard env cap fails BEFORE network
        with pytest.raises(sources.SpendCapError):
            sources.fetch_apify("apify_ads", {"count": 10}, max_usd=1.00)

        # 2. Estimated batch cost ($1.00) exceeding max_usd ($0.50) fails BEFORE network
        with pytest.raises(sources.SpendCapError):
            sources.fetch_apify("apify_ads", {"count": 100}, max_usd=0.50)

        # 3. Valid run passes maxTotalChargeUsd query param and fetches dataset
        seen_urls: list[str] = []

        def fake_call(method, url, **kwargs):
            seen_urls.append(url)
            if "/runs?" in url:
                return {"data": {"id": "run_1", "status": "SUCCEEDED", "defaultDatasetId": "ds_1", "usageTotalUsd": 0.08}}
            if "/datasets/ds_1/items" in url:
                return [{"ad_id": "a1", "advertiser": "Rival", "body": "20% off today"}]
            raise AssertionError(f"unexpected URL: {url}")

        monkeypatch.setattr(network, "call", fake_call)
        res = sources.fetch_apify("apify_ads", {"count": 10}, max_usd=0.25)
        qs = parse_qs(urlparse(seen_urls[0]).query)
        assert qs["maxTotalChargeUsd"] == ["0.2500"]
        assert res["cost_usd"] == 0.08
        assert len(res["ads"]) == 1

    def test_brand_crawl_extracts_signals_and_blocks_ssrf(self, monkeypatch):
        home_html = """<!doctype html>
        <html>
          <head>
            <title>Solis Botanics — Natural Skincare</title>
            <meta name="description" content="Minimal botanical skincare formulated for sensitive skin.">
            <meta name="theme-color" content="#1e3a5f">
            <style>body { background: #FAF7F2; color: #1E3A5F; } .cta { background: #C85A32; }</style>
          </head>
          <body>
            <h1>Pure botanical rituals for sensitive skin</h1>
            <h2>Free shipping on orders over 50 EUR</h2>
            <p>Try our 7-day starter kit starting at 29 EUR with a 30-day money-back guarantee.</p>
            <a href="/pricing">Pricing</a>
            <a href="https://instagram.com/solisbotanics">Instagram</a>
            <a href="https://www.youtube.com/@solisbotanics">YouTube</a>
          </body>
        </html>"""
        pricing_html = """<!doctype html>
        <html>
          <head><title>Pricing</title></head>
          <body>
            <h1>Transparent Pricing</h1>
            <p>Besplatna dostava i 15% popusta za prvu narudžbu, već od 19 EUR mjesečno.</p>
          </body>
        </html>"""

        pages = {
            "https://solisbotanics.example": home_html,
            "https://solisbotanics.example/pricing": pricing_html,
        }

        def fake_request(method, url, *, headers=None, data=None, timeout=15):
            if url not in pages:
                raise AssertionError(f"unexpected crawl URL: {url}")
            return 200, {network.FINAL_URL: url, "Content-Type": "text/html"}, pages[url].encode("utf-8")

        monkeypatch.setattr(socket, "getaddrinfo", _public_dns())
        monkeypatch.setattr(network, "request", fake_request)
        crawled = brand_crawl.crawl_brand_site("https://solisbotanics.example", max_subpages=2)
        assert crawled["title"] == "Solis Botanics — Natural Skincare"
        assert "botanical skincare" in crawled["meta_description"]
        assert "Pure botanical rituals for sensitive skin" in crawled["headlines"]
        assert "Transparent Pricing" in crawled["headlines"]
        assert "#1E3A5F" in crawled["palette_hex"]
        assert "#C85A32" in crawled["palette_hex"]
        assert "instagram" in crawled["social_links"]
        assert "youtube" in crawled["social_links"]
        assert any("29 EUR" in s for s in crawled["offer_copy"])
        assert any("15% popusta" in s for s in crawled["offer_copy"])
        assert len(crawled["pages_crawled"]) == 2

        # SSRF protection blocks loopback & metadata IPs
        for bad_url in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data", "http://localhost:8000"):
            with pytest.raises(ValueError):
                brand_crawl.validate_crawl_url(bad_url)

    def test_yt_api_batch_stats_and_cost_estimates(self, monkeypatch):
        monkeypatch.setenv("YOUTUBE_API_KEY", "fake-yt-key")
        monkeypatch.delenv("APIFY_TOKEN", raising=False)

        est_free = sources.estimate_cost("yt_free", 25)
        assert est_free["paid"] is False and est_free["total_usd"] == 0.0
        est_apify = sources.estimate_cost("apify_ads", 20)
        assert est_apify["paid"] is True and est_apify["total_usd"] == pytest.approx(0.20)
        assert "APIFY_TOKEN" in est_apify["missing_env"]

        def fake_call(method, url, **kwargs):
            if "/youtube/v3/search" in url:
                return {"items": [{"id": {"videoId": "abc123"}}]}
            if "/youtube/v3/videos" in url:
                return {
                    "items": [{
                        "id": "abc123",
                        "snippet": {
                            "title": "Coffee dialing guide",
                            "description": "Dialing in espresso",
                            "channelTitle": "BrewStudio",
                            "channelId": "UC999",
                            "publishedAt": "2026-11-01T10:00:00Z",
                            "defaultAudioLanguage": "en",
                        },
                        "statistics": {"viewCount": "45000", "likeCount": "2100", "commentCount": "95"},
                    }]
                }
            raise AssertionError(f"unexpected URL: {url}")

        monkeypatch.setattr(network, "call", fake_call)
        res = sources.fetch_source("yt_api", {"query": "espresso dialing", "count": 5})
        assert res["source"] == "yt_api"
        assert res["cost_usd"] == 0.0
        assert len(res["items"]) == 1
        assert res["items"][0]["views"] == 45000
        assert res["items"][0]["item_key"] == "youtube:abc123"


# --- 9. Hardening Regressions (CRITICAL / MEDIUM / MINOR) ----------------------------------------

class TestResearchHardeningRegressions:
    def test_paid_scout_rejects_bad_count_pins_query_count_and_covers_full_digest(self, tmp_path):
        ws, acc_id = _make_account(tmp_path, auto_approve_under=0.0, budget_ceiling=0.50)

        # count=0, 0.5, -1, bool, NaN, inf MUST all fail on paid sources
        for bad_count in (0, 0.5, 1.5, -1, True, False, float("nan"), float("inf"), "10"):
            with pytest.raises(Refused) as exc_info:
                research.estimate_scout_fetch(ws, acc_id, {"source": "apify_tiktok", "count": bad_count})
            assert exc_info.value.errors[0]["class"] == "shape"

        # Invalid actor traversal rejected in normalize_scout_query / estimate_scout_fetch
        for bad_actor in ("../runs", "owner/actor", "foo..bar", "actor;id"):
            with pytest.raises(Refused) as exc_info:
                research.estimate_scout_fetch(ws, acc_id, {"source": "apify_tiktok", "count": 5, "actor": bad_actor})
            assert exc_info.value.errors[0]["class"] == "shape"

        # query.count=100 CANNOT override count=1, and input.maxItems=100 is clamped to count=1
        est_pinned = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok",
            "count": 1,
            "query": {"search": "espresso", "count": 100, "input": {"maxItems": 100}},
        })
        assert est_pinned["count"] == 1
        assert est_pinned["query_spec"]["count"] == 1
        assert est_pinned["query_spec"]["input"]["maxItems"] == 1
        assert est_pinned["total_usd"] == pytest.approx(0.005)

        # Changing ANY top-level query param, actor, or max_usd invalidates the digest!
        est_base = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok", "count": 10, "search": "espresso", "max_usd": 0.40,
        })
        est_diff_search = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok", "count": 10, "search": "matcha", "max_usd": 0.40,
        })
        est_diff_actor = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok", "count": 10, "search": "espresso", "actor": "alt~actor", "max_usd": 0.40,
        })
        est_diff_max = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok", "count": 10, "search": "espresso", "max_usd": 0.20,
        })
        assert len({est_base["digest"], est_diff_search["digest"], est_diff_actor["digest"], est_diff_max["digest"]}) == 4

        # max_usd=0.0 is NOT coerced to 0.50; budget check rejects paid estimate when max_usd < total_usd
        est_zero_cap = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_tiktok", "count": 10, "max_usd": 0.0,
        })
        assert est_zero_cap["effective_max_usd"] == 0.0
        assert est_zero_cap["max_usd"] == 0.0
        with pytest.raises(Refused) as cap_err:
            research.check_scout_approval(ws, acc_id, est_zero_cap, approve={"estimate": est_zero_cap["digest"], "said": "yes"})
        assert cap_err.value.errors[0]["class"] == "budget"

        # budget_ceiling == 0.0 blocks ANY paid source!
        rec_zero, _ = accounts.create(ws, name="Zero Budget", budget_ceiling=0.0)
        acc_zero = rec_zero["id"]
        est_blocked = research.estimate_scout_fetch(ws, acc_zero, {"source": "apify_tiktok", "count": 1})
        assert est_blocked["exceeds_budget"] is True
        assert est_blocked["effective_max_usd"] == 0.0
        with pytest.raises(Refused) as zero_err:
            research.check_scout_approval(ws, acc_zero, est_blocked, approve={"estimate": est_blocked["digest"], "said": "yes"})
        assert zero_err.value.errors[0]["class"] == "budget"

    def test_single_use_consume_blocks_replay_clamps_max_usd_and_migrates_old_db(self, tmp_path):
        ws, acc_id = _make_account(tmp_path, auto_approve_under=0.0, budget_ceiling=0.30)

        # Simulate legacy DB missing `status` and `consumed_at` columns on `scout_estimates`
        db_path = research.research_db_path(ws, acc_id)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE scout_estimates (
                    digest TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    total_usd REAL NOT NULL DEFAULT 0.0,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

        est = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_ads", "count": 10, "max_usd": 0.45, "query": {"search": "skincare"},
        })
        # effective_max_usd clamped to account budget_ceiling (0.30)
        assert est["effective_max_usd"] == pytest.approx(0.30)

        # An explicit approval pays the price in the estimate, also beside a higher ceiling, and consumes the digest atomically
        first = research.check_scout_approval(
            ws, acc_id, est,
            approve={"estimate": est["digest"], "said": "approved once (yes, do it)", "ceiling_usd": 0.20},
            consume=True,
        )
        assert first["approved"] is True
        assert first["clamped_max_usd"] == pytest.approx(0.10) == est["total_usd"]

        # Replaying the exact same estimate digest MUST be refused!
        with pytest.raises(Refused) as replay_err:
            research.check_scout_approval(
                ws, acc_id, est,
                approve={"estimate": est["digest"], "said": "approved once (yes, do it)"},
                consume=True,
            )
        assert replay_err.value.errors[0]["class"] == "approval"
        assert "already used" in replay_err.value.errors[0]["rule"]

        # Re-estimating same query mints a brand-new digest so old approval CANNOT replay,
        # while a fresh explicit human approval of the new digest succeeds cleanly!
        est_again = research.estimate_scout_fetch(ws, acc_id, {
            "source": "apify_ads", "count": 10, "max_usd": 0.45, "query": {"search": "skincare"},
        })
        assert est_again["digest"] != est["digest"]
        with pytest.raises(Refused) as replay_err2:
            research.check_scout_approval(
                ws, acc_id, est_again,
                approve={"estimate": est["digest"], "said": "replay old digest"},
                consume=True,
            )
        assert replay_err2.value.errors[0]["class"] == "approval"
        second = research.check_scout_approval(
            ws, acc_id, est_again,
            approve={"estimate": est_again["digest"], "said": "approved fresh run (yes, do it)"},
            consume=True,
        )
        assert second["approved"] is True

        # So does the Account's own threshold
        rec_auto, _ = accounts.create(ws, name="Auto Clamp", auto_approve_under=0.12, budget_ceiling=1.0)
        est_auto = research.estimate_scout_fetch(ws, rec_auto["id"], {"source": "apify_tiktok", "count": 10, "max_usd": 0.50})
        gate_auto = research.check_scout_approval(ws, rec_auto["id"], est_auto, approve=None, consume=True)
        assert gate_auto["how"] == "auto_approve_under"
        assert gate_auto["clamped_max_usd"] == pytest.approx(0.05) == est_auto["total_usd"]

    def test_rescore_stored_free_and_cross_batch_baselines_and_clusters(self, tmp_path):
        ws, acc_id = _make_account(tmp_path)

        # Batch 1: 4 normal posts for BrewLab + 1 competitor ad
        research.ingest_scout_data(ws, acc_id, {
            "items": [
                {"platform": "yt", "id": "b1", "title": "Brew 1", "channel": "BrewLab", "views": 900, "age_days": 5.0},
                {"platform": "yt", "id": "b2", "title": "Brew 2", "channel": "BrewLab", "views": 1000, "age_days": 4.0},
                {"platform": "yt", "id": "b3", "title": "Brew 3", "channel": "BrewLab", "views": 1100, "age_days": 3.0},
                {"platform": "yt", "id": "b4", "title": "Brew 4", "channel": "BrewLab", "views": 1200, "age_days": 2.0},
            ],
            "ads": [
                {
                    "ad_id": "cb_ad1",
                    "advertiser": "Solis Skin",
                    "source": "meta",
                    "body": "Gentle botanical serum with 25% off and free shipping today only",
                    "landing_url": "https://solisskin.example/bundle",
                    "days_active": 30,
                    "active": True,
                    "reach": 20000,
                },
            ],
        })

        # Batch 2: 1 breakout post for BrewLab + 1 matching ad sharing landing_url
        b2 = research.ingest_scout_data(ws, acc_id, {
            "items": [
                {"platform": "yt", "id": "b5", "title": "Brew Breakout", "channel": "BrewLab", "views": 11000, "age_days": 1.0},
            ],
            "ads": [
                {
                    "ad_id": "cb_ad2",
                    "advertiser": "Solis Skin",
                    "source": "meta",
                    "body": "Fresh angle driving to the same winter bundle landing page",
                    "landing_url": "https://www.solisskin.example/bundle/?utm=v2",
                    "days_active": 45,
                    "active": True,
                    "reach": 40000,
                },
            ],
        })
        # Cross-batch channel median: median([900, 1000, 1100, 1200, 11000]) == 1100 -> 10x viral!
        assert b2["items"][0]["baseline"] == pytest.approx(1100.0)
        assert b2["items"][0]["vs_channel"] == pytest.approx(10.0)
        assert b2["items"][0]["outlier_band"] == "viral"
        # Cross-batch Union-Find ad cluster spans Batch 1 & Batch 2 -> size 2!
        assert b2["ads"]["ads"][0]["variants"] == 2
        assert len(b2["ads"]["clusters"]) == 1
        assert b2["ads"]["clusters"][0]["size"] == 2

        # Free $0 rescore_stored reloads full history and updates SQLite
        rescored = research.rescore_stored(ws, acc_id, kind="all")
        assert rescored["cost_usd"] == 0.0
        assert rescored["rescored"]["items"] == 5
        assert rescored["rescored"]["ads"] == 2
        assert rescored["rescored"]["ad_clusters"] == 1
        queried_items = {r["item_id"]: r for r in research.query_scout_data(ws, acc_id, kind="items")["rows"]}
        assert queried_items["b5"]["outlier_band"] == "viral"
        assert queried_items["b1"]["baseline"] == pytest.approx(1100.0)
        queried_ads = {r["ad_id"]: r for r in research.query_scout_data(ws, acc_id, kind="ads")["rows"]}
        assert queried_ads["cb_ad1"]["cluster_id"] == queried_ads["cb_ad2"]["cluster_id"]
        assert queried_ads["cb_ad1"]["variants"] == 2

    def test_three_poll_sub_hour_snapshot_rise_per_day(self, tmp_path):
        ws, acc_id = _make_account(tmp_path)
        base_item = {"platform": "yt", "id": "rapid1", "title": "Rapid breakout", "channel": "SpeedLab", "channel_median": 500, "age_days": 0.5}

        # Poll 1 at 00:00 (1000 views)
        r1 = research.ingest_scout_data(ws, acc_id, {"items": [{**base_item, "views": 1000, "captured_at": "2026-11-01T00:00:00Z"}]})
        assert r1["items"][0]["rise_per_day"] is None

        # Poll 2 at 00:40 (1200 views, 40m < 1h) -> None
        r2 = research.ingest_scout_data(ws, acc_id, {"items": [{**base_item, "views": 1200, "captured_at": "2026-11-01T00:40:00Z"}]})
        assert r2["items"][0]["rise_per_day"] is None

        # Poll 3 at 01:10 (2400 views, 30m after poll 2, 70m after poll 1) -> compares against 00:00 cleanly!
        r3 = research.ingest_scout_data(ws, acc_id, {"items": [{**base_item, "views": 2400, "captured_at": "2026-11-01T01:10:00Z"}]})
        expected_rise = round((2400.0 - 1000.0) / ((70.0 / 60.0) / 24.0), 4)
        assert r3["items"][0]["rise_per_day"] == pytest.approx(expected_rise)

    def test_ytdlp_cli_injection_cap_url_ssrf_and_double_dash(self, monkeypatch):
        # Leading '-' flag injection, non-https, and non-YouTube hosts MUST raise ValueError
        for bad_url in (
            "--exec=touch /tmp/pwned",
            "-o /tmp/out",
            "http://www.youtube.com/watch?v=abc",
            "https://evil.example/watch?v=abc",
            "https://user:pass@www.youtube.com/watch?v=abc",
        ):
            with pytest.raises(ValueError):
                sources.fetch_youtube_ytdlp({"url": bad_url}, runner=lambda args: {})

        # Search query still passes `--` before ytsearch target
        seen: list[list[str]] = []
        sources.fetch_youtube_ytdlp(
            {"query": "espresso dialing", "count": 3, "comments": False, "transcript": False},
            runner=lambda args: seen.append(list(args)) or {"entries": []},
        )
        assert seen[0][-2:] == ["--", "ytsearch3:espresso dialing"]

        # SSRF in caption URL is blocked by network.validate_url(..., resolve_dns=True)
        evil_info = {
            "id": "v_ssrf",
            "title": "Test",
            "automatic_captions": {
                "en-orig": [{"ext": "json3", "url": "http://169.254.169.254/latest/meta-data"}],
            },
        }
        with pytest.raises(network.UnsafeURL):
            sources.fetch_youtube_ytdlp(
                {"url": "https://youtu.be/v_ssrf", "comments": False},
                runner=lambda args: evil_info,
            )

    def test_apify_actor_traversal_clamping_polling_deadline_and_normalization(self, monkeypatch):
        monkeypatch.setenv("APIFY_TOKEN", "fake-token")
        monkeypatch.setenv("APIFY_MAX_USD_PER_RUN", "0.50")

        # Actor traversal rejected before network
        for bad_actor in ("../datasets", "owner/actor", "foo..bar", "actor?x=1"):
            with pytest.raises(ValueError):
                sources.fetch_apify("apify_tiktok", {"count": 5, "actor": bad_actor}, max_usd=0.25)

        # maxItems is clamped to count AND tiktok/ig/ads/trends rows normalize cleanly
        posted_inputs: list[dict] = []

        def fake_call_tt(method, url, **kwargs):
            if "/runs?" in url:
                posted_inputs.append(kwargs.get("payload") or {})
                return {"data": {"id": "run_tt", "status": "SUCCEEDED", "defaultDatasetId": "ds_tt", "usageTotalUsd": 0.02}}
            if "/datasets/ds_tt/items" in url:
                return [{
                    "id": "777",
                    "playCount": 95000,
                    "diggCount": 4200,
                    "commentCount": 190,
                    "shareCount": 310,
                    "authorMeta": {"name": "kafacg", "fans": 12000},
                    "text": "Najbolji espresso kod kuće",
                    "webVideoUrl": "https://tiktok.com/@kafacg/video/777",
                    "createTimeISO": "2026-11-05T10:00:00Z",
                }]
            raise AssertionError(f"unexpected URL: {url}")

        monkeypatch.setattr(network, "call", fake_call_tt)
        tt_res = sources.fetch_apify("apify_tiktok", {"count": 5, "input": {"search": "kafa", "maxItems": 999}}, max_usd=0.25)
        assert posted_inputs[0]["maxItems"] == 5
        tt_item = tt_res["items"][0]
        assert tt_item["platform"] == "tiktok"
        assert tt_item["views"] == 95000
        assert tt_item["likes"] == 4200
        assert tt_item["comments"] == 190
        assert tt_item["shares"] == 310
        assert tt_item["channel"] == "kafacg"
        assert tt_item["followers"] == 12000
        assert tt_item["title"] == "Najbolji espresso kod kuće"
        assert tt_item["url"] == "https://tiktok.com/@kafacg/video/777"
        assert tt_item["published_at"] == "2026-11-05T10:00:00Z"

        # Normalize IG, Ads, and Trends rows via _normalize_apify_rows
        ig_norm = sources._normalize_apify_rows("apify_ig", [{
            "videoPlayCount": 40000, "likesCount": 1800, "commentsCount": 60,
            "ownerUsername": "barista_ig", "ownerFollowers": 8500, "caption": "Latte art trick",
            "url": "https://instagram.com/p/abc", "timestamp": "2026-11-06T08:00:00Z",
        }])["items"][0]
        assert ig_norm["platform"] == "instagram" and ig_norm["views"] == 40000 and ig_norm["channel"] == "barista_ig"
        assert ig_norm["followers"] == 8500 and ig_norm["title"] == "Latte art trick"

        ads_norm = sources._normalize_apify_rows("apify_ads", [{
            "adArchiveID": "9988", "pageName": "Solis Lab", "isActive": True, "startDate": "2026-10-01",
            "snapshot": {"body": {"text": "20% off today"}, "cta_text": "Shop now", "link_url": "https://solislab.example/offer"},
        }])["ads"][0]
        assert ads_norm["ad_id"] == "9988" and ads_norm["advertiser"] == "Solis Lab"
        assert ads_norm["copy"] == "20% off today" and ads_norm["cta"] == "Shop now"
        assert ads_norm["landing_url"] == "https://solislab.example/offer" and ads_norm["active"] is True
        assert ads_norm["started_at"] == "2026-10-01"

        tr_norm = sources._normalize_apify_rows("apify_trends", [{
            "searchTerm": "espresso grinder",
            "interestOverTime_timelineData": [{"time": "1704067200", "value": [80]}],
            "relatedQueries": {"rising": ["best espresso grinder price"]},
        }])["demand"][0]
        assert tr_norm["term"] == "espresso grinder"
        assert tr_norm["weekly_values"] == [{"date": "1704067200", "value": 80}]
        assert tr_norm["rising_queries"] == ["best espresso grinder price"]

        # Polling loop respects wall-clock deadline cap cleanly
        ticks = iter([100.0, 100.1, 125.0, 125.0])
        monkeypatch.setattr(sources.time, "monotonic", lambda: next(ticks, 200.0))
        monkeypatch.setattr(
            network,
            "call",
            lambda method, url, **kw: {"data": {"id": "run_slow", "status": "RUNNING"}},
        )
        with pytest.raises(RuntimeError, match="timed out"):
            sources.fetch_apify("apify_tiktok", {"count": 2}, max_usd=0.25, timeout=24.0)

    def test_brand_crawl_ssrf_cgnat_alt_ipv4_dns_and_redirects(self, monkeypatch):
        # Alternative IPv4 forms & CGNAT (100.64.0.1) MUST be blocked offline
        for bad_url in (
            "http://127.1/secret",
            "http://2130706433/secret",
            "http://0x7f000001/secret",
            "http://100.64.0.1/internal",
            "http://[::ffff:127.0.0.1]/admin",
            "http://[::ffff:100.64.0.1]/internal",
            "http://user:pass@example.com/",
        ):
            with pytest.raises(ValueError):
                brand_crawl.validate_crawl_url(bad_url, resolve_dns=False)

        # DNS-resolved private IP MUST be blocked
        monkeypatch.setattr(socket, "getaddrinfo", _public_dns("10.0.0.42"))
        with pytest.raises(ValueError, match="non-public IP"):
            brand_crawl.validate_crawl_url("https://rebind.example/", resolve_dns=True)

        # Redirect (302 Location) to metadata IP 169.254.169.254 MUST be blocked!
        monkeypatch.setattr(socket, "getaddrinfo", _public_dns("93.184.216.34"))

        def fake_redirect_to_metadata(method, url, *, headers=None, data=None, timeout=15):
            return 302, {"Location": "http://169.254.169.254/latest/meta-data", network.FINAL_URL: url}, b""

        monkeypatch.setattr(network, "request", fake_redirect_to_metadata)
        with pytest.raises(ValueError, match="non-public IP"):
            brand_crawl.crawl_brand_site("https://public.example")

        # Redirect loop (>5 hops) MUST fail
        hop_counter = {"n": 0}

        def fake_redirect_loop(method, url, *, headers=None, data=None, timeout=15):
            hop_counter["n"] += 1
            return 302, {"Location": f"https://public.example/hop-{hop_counter['n']}", network.FINAL_URL: url}, b""

        monkeypatch.setattr(network, "request", fake_redirect_loop)
        with pytest.raises(ValueError, match="too many redirects"):
            brand_crawl.crawl_brand_site("https://public.example")

        # Oversized body is capped cleanly at MAX_BODY_BYTES
        huge_body = b"<html><head><title>Big</title></head><body>" + (b"A" * (brand_crawl.MAX_BODY_BYTES + 1024)) + b"</body></html>"
        monkeypatch.setattr(
            network,
            "request",
            lambda method, url, *, headers=None, data=None, timeout=15: (200, {network.FINAL_URL: url}, huge_body),
        )
        raw_text = brand_crawl._http_get_text("https://public.example")
        assert len(raw_text) <= brand_crawl.MAX_BODY_BYTES

    def test_nfd_bhs_diacritics_and_unpunctuated_json3_content_atoms(self, tmp_path):
        # NFD-decomposed BHS diacritics (c + \u030c, s + \u030c) MUST detect BHS identically to NFC
        nfd_text = "Zas\u030cto je cijena kafe porasla i gdje kupiti s\u030coljicu za c\u030caj"
        assert "bhs" in research.detect_language(nfd_text)

        # NFD vs NFC feedback reasons normalize identically and trigger Taste > Virality at 3x!
        ws, acc_id = _make_account(tmp_path)
        res = research.create_ideas(ws, acc_id, [
            {
                "title": f"BHS idea {i}", "reach": "core", "goal": "views",
                "source_refs": [f"yt:{i}"],
                "scores": {"hook": 8, "clarity": 8, "proof": 8, "callout": 8, "fit": 8},
            }
            for i in range(3)
        ])
        ids = [r["id"] for r in res["created"]]
        research.rate_idea(ws, acc_id, idea_id=ids[0], decision="reject", reason="Previše klikbejta za naš brend")
        research.rate_idea(ws, acc_id, idea_id=ids[1], decision="reject", reason="Previs\u030ce klikbejta za nas\u030c brend")
        r3 = research.rate_idea(ws, acc_id, idea_id=ids[2], decision="reject", reason="PREVIS\u030cE klikbejta za nas\u030c brend!")
        assert r3["taste_rule_proposal"] is not None
        assert r3["taste_rule_proposal"]["occurrences"] == 3

        # Unpunctuated json3 timed transcript (>28 words with zero periods/question marks) MUST emit content_atoms!
        unpunctuated_segs = [
            {"start": 0.0, "duration": 3.0, "text": "stop wasting hours editing captions by hand every single week"},
            {"start": 3.5, "duration": 4.0, "text": "the real secret is locking your brand typography once inside a board"},
            {"start": 8.0, "duration": 4.0, "text": "we tested 40 videos and cut turnaround time by 73% across campaigns"},
            {"start": 12.5, "duration": 4.0, "text": "so now every single reel ships on brand in ten minutes flat"},
            {"start": 18.0, "duration": 3.5, "text": "comment board below to grab the free production checklist right now"},
        ]
        seg_res = research.segment_transcript("", segments=unpunctuated_segs, duration_s=22.0)
        assert len(seg_res["content_atoms"]) >= 2
        assert all(5 <= len(atom.split()) <= 28 for atom in seg_res["content_atoms"])

        # Bad non-numeric / NaN segment timestamps are safely skipped without crashing
        noisy = research.segment_transcript(
            "",
            segments=[
                {"start": "bad", "duration": 2.0, "text": "ignored"},
                {"start": float("nan"), "duration": 1.0, "text": "ignored nan"},
                {"start": 0.0, "duration": 3.0, "text": "Valid opening line with real proof 50% faster results"},
            ],
        )
        assert "Valid opening line" in noisy["full_text"]

    def test_ideas_duplicate_id_min_score_floor_and_input_hardening(self, tmp_path):
        ws, acc_id = _make_account(tmp_path)

        # min_score=0 CANNOT lower the 38/50 hard quality gate!
        with pytest.raises(Refused) as low_err:
            research.create_ideas(ws, acc_id, [{
                "title": "Bypass attempt",
                "reach": "core",
                "goal": "views",
                "source_refs": ["yt:1"],
                "scores": {"hook": 6, "clarity": 6, "proof": 6, "callout": 6, "fit": 6},  # 30/50
            }], min_score=0)
        assert low_err.value.errors[0]["class"] == "quality"

        # Non-int min_score raises Refused(shape)
        for bad_min in (True, "38", 38.5):
            with pytest.raises(Refused) as shape_err:
                research.create_ideas(ws, acc_id, [{
                    "title": "Valid", "reach": "core", "goal": "views",
                    "scores": {"hook": 8, "clarity": 8, "proof": 8, "callout": 8, "fit": 8},
                }], min_score=bad_min)
            assert shape_err.value.errors[0]["class"] == "shape"

        # Duplicate idea.id converts sqlite3.IntegrityError into Refused(reference)
        idea_ok = {
            "id": "idea_dup_01",
            "title": "Unique idea",
            "reach": "core",
            "goal": "leads",
            "source_refs": ["yt:1"],
            "scores": {"hook": 8, "clarity": 8, "proof": 8, "callout": 8, "fit": 8},
        }
        research.create_ideas(ws, acc_id, [idea_ok])
        with pytest.raises(Refused) as dup_err:
            research.create_ideas(ws, acc_id, [idea_ok])
        assert dup_err.value.errors[0]["class"] == "reference"

        # evaluate_trend_gate explicit fit_scale=10 rejects 1.0/10, and bad types don't crash
        r_scale10 = research.evaluate_trend_gate({"fit_score": 1.0, "fit_scale": 10, "stage": "emerging"})
        assert r_scale10["decision"] == "skip" and r_scale10["blocked_at"] == "fit"
        r_bad_type = research.evaluate_trend_gate({"fit_score": "not-a-num", "fit_scale": "bad", "stage": "emerging"})
        assert r_bad_type["decision"] == "skip" and r_bad_type["blocked_at"] == "fit"

        # evaluate_teardown handles non-int sample_size without TypeError
        td = research.evaluate_teardown({
            "drivers": [{"element": "Hook", "classification": "DRIVER", "counterfactual_reason": "Stops scroll."}],
            "share_triggers": ["practical_value"],
            "sample_size": "many",
        })
        assert td["valid"] is True and td["sample_size"] == 0 and td["low_confidence"] is True

        # analyze_demand_curve handles None / bad lead_weeks safely
        dem = research.analyze_demand_curve("coffee", [], lead_weeks=None)
        assert dem["lead_weeks"] == 4
        dem2 = research.analyze_demand_curve("coffee", [], lead_weeks="bad")
        assert dem2["lead_weeks"] == 4

        # Corrupted JSON in SQLite does not crash query_scout_data
        db_path = research.research_db_path(ws, acc_id)
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "INSERT INTO items (item_key, platform, item_id, title, raw_json, updated_at) "
                "VALUES ('yt:corrupt', 'yt', 'corrupt', 'Corrupt row', '{bad json', '2026-11-01T00:00:00Z')"
            )
            conn.commit()
        q = research.query_scout_data(ws, acc_id, kind="items")
        assert q["count"] == 1 and q["rows"][0]["raw"] == {}

    def test_network_no_redirect_max_bytes_cgnat_and_repeat_paid_run(self, tmp_path, monkeypatch):
        # 1. network.validate_url blocks CGNAT 100.64.0.1 consistently
        with pytest.raises(network.UnsafeURL):
            network.validate_url("https://100.64.0.1/internal", resolve_dns=False)

        # 2. network._read_stream stops strictly at max_bytes without over-reading
        class _ChunkedStream:
            def __init__(self):
                self.reads = 0

            def read(self, n=-1):
                self.reads += 1
                return b"X" * (n if n and n > 0 else 1024)

        stream = _ChunkedStream()
        buf = network._read_stream(stream, chunk_bytes=16, max_bytes=40)
        assert len(buf) == 40
        assert stream.reads == 3  # 16 + 16 + 8 -> stops immediately!

        # 3. brand_crawl._http_get_text passes follow_redirects=False and max_bytes=MAX_BODY_BYTES
        seen_kwargs: list[dict] = []
        monkeypatch.setattr(socket, "getaddrinfo", _public_dns("93.184.216.34"))

        def _capture_req(method, url, *, headers=None, data=None, timeout=15, follow_redirects=True, max_bytes=None):
            seen_kwargs.append({"follow_redirects": follow_redirects, "max_bytes": max_bytes})
            return 200, {network.FINAL_URL: url}, b"<html><title>OK</title></html>"

        monkeypatch.setattr(network, "request", _capture_req)
        brand_crawl._http_get_text("https://public.example")
        assert seen_kwargs == [{"follow_redirects": False, "max_bytes": brand_crawl.MAX_BODY_BYTES}]

        # 4. brand_crawl.crawl_brand_site clamps max_subpages & handles None safely via sources.fetch_source
        fetched_urls: list[str] = []
        home_with_links = (
            "<html><head><title>Brand</title></head><body>"
            + "".join(f'<a href="/about-{i}">About {i}</a>' for i in range(12))
            + "</body></html>"
        )
        res = sources.fetch_source(
            "brand_crawl",
            {"url": "https://public.example", "max_subpages": None, "timeout": None},
        )
        assert res["source"] == "brand_crawl"
        clamped = brand_crawl.crawl_brand_site(
            "https://public.example",
            max_subpages=9999,
            timeout=9999,
            fetcher=lambda u: fetched_urls.append(u) or home_with_links,
        )
        assert len(fetched_urls) <= 6  # homepage + max 5 clamped subpages
        assert clamped["title"] == "Brand"

        # 5. Repeat legitimate paid run gets a fresh digest after previous digest is consumed
        ws, acc_id = _make_account(tmp_path)
        payload = {"source": "apify_tiktok", "count": 5, "query": {"search": "espresso"}}
        est1 = research.estimate_scout_fetch(ws, acc_id, payload)
        gate1 = research.check_scout_approval(
            ws, acc_id, est1, {"estimate": est1["digest"], "said": "yes run 1 (yes, do it)"}, consume=True
        )
        assert gate1["approved"] is True
        # Replaying est1 directly fails
        with pytest.raises(Refused) as replay_err:
            research.check_scout_approval(
                ws, acc_id, est1, {"estimate": est1["digest"], "said": "replay"}, consume=True
            )
        assert replay_err.value.errors[0]["class"] == "approval"
        # Requesting a fresh estimate for tomorrow's run mints a new digest (un-replayable old digest!)
        est2 = research.estimate_scout_fetch(ws, acc_id, payload)
        assert est2["digest"] != est1["digest"]
        gate2 = research.check_scout_approval(
            ws, acc_id, est2, {"estimate": est2["digest"], "said": "yes run 2 (yes, do it)"}, consume=True
        )
        assert gate2["approved"] is True


