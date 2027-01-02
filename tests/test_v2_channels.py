"""Slice 2.1 verification: full social & video channel size records, kit HTML layouts
(`carousel-slide`, `quote-card`, `thumbnail-hero`), and core formats (`social-carousel`,
`social-story`, `video-thumbnail`, `short-edit`).

Every test runs completely locally with zero paid calls using `corekit.easel`, `corekit.stage`,
and `corekit.press`."""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest

import validate
from core import data, files, frames, guide, media, tools
from tests import corekit
from tests.corekit import ROOT

YES = "yes, make it"

# Extend corekit.SHAPES with 4:5 (for IG portrait feed/carousel) and 9:16 + 1080p (for vertical short-edit clips).
CHANNEL_REGISTRY = (
    corekit.SHAPES
    .replace(
        'sizes: {"1:1": 1024x1024, "9:16": 576x1024, "16:9": 1024x576}',
        'sizes: {"1:1": 1024x1024, "4:5": 896x1120, "9:16": 576x1024, "16:9": 1024x576}',
    )
    .replace("usd_per_second: {480p: 0.1, 720p: 0.25}", "usd_per_second: {480p: 0.1, 720p: 0.25, 1080p: 0.5}")
    .replace("resolutions: [480p, 720p]", "resolutions: [480p, 720p, 1080p]")
    .replace('shapes: ["16:9", "1:1"]', 'shapes: ["16:9", "1:1", "9:16"]')
)

NEW_SIZES = {
    "instagram/reel": ((1080, 1920), "9:16", "tall", [146, 270, 934, 1250], 22),
    "instagram/story": ((1080, 1920), "9:16", "tall", [90, 250, 990, 1620], 22),
    "instagram/post-portrait": ((1080, 1350), "4:5", "tall", [86, 86, 994, 1264], 22),
    "instagram/post-square": ((1080, 1080), "1:1", "square", [86, 86, 994, 994], 22),
    "youtube/thumbnail": ((1280, 720), "16:9", "wide", [64, 43, 1152, 677], 96),
    "youtube/shorts": ((1080, 1920), "9:16", "tall", [90, 260, 910, 1460], 22),
    "tiktok/video": ((1080, 1920), "9:16", "tall", [90, 220, 910, 1440], 22),
    "tiktok/photo": ((1080, 1920), "9:16", "tall", [90, 220, 910, 1440], 22),
}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A workspace with one board, an exact brand logo, the channel-capable easel, and Press."""
    easel = corekit.easel(monkeypatch, tmp_path / "registry", CHANNEL_REGISTRY)
    press = corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Studio Roastery"})["board"]["id"]
    kept = tools.call(
        ws,
        "cast",
        {
            "action": "keep",
            "board": board,
            "asset": "logo",
            "file": corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO),
            "name": "Roastery mark",
            "what": "clean red geometric mark",
            "rights": "mine",
        },
    )
    assert kept["ok"], kept["errors"]
    return SimpleNamespace(ws=ws, board=board, easel=easel, press=press, tmp=tmp_path)


def _check(s, plan: dict) -> dict:
    return tools.call(s.ws, "plan", {"action": "check", "plan": plan})


def _generate_if_needed(s, checked: dict) -> str:
    run = checked["run"]["id"]
    if checked["estimate"]["to_pay_usd"] > 0:
        paid = tools.call(
            s.ws,
            "generate",
            {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": YES}},
        )
        assert paid["ok"], paid["errors"]
        corekit.work(s.ws)
        settled = tools.call(s.ws, "generate", {"run": run})
        assert settled["ok"], settled["errors"]
    return run


def _build_and_verify(s, plan: dict) -> tuple[str, dict, dict]:
    checked = _check(s, plan)
    assert checked["ok"], checked["errors"]
    run = _generate_if_needed(s, checked)
    built = tools.call(s.ws, "render", {"action": "build", "run": run})
    assert built["ok"], built["errors"]
    verified = tools.call(s.ws, "render", {"action": "verify", "run": run})
    assert verified["ok"], verified["errors"]
    return run, built, verified


# --- 1. Channel size records ------------------------------------------------------------------------


def test_all_channel_sizes_load_and_pass_validator():
    assert validate.check_sizes(ROOT) == []
    assert validate.check_core(ROOT) == [], "no new size, layout or format name collides with core/"
    loaded = set(data.sizes())
    assert set(NEW_SIZES) <= loaded

    for name, (px, shape, stands, safe, min_cap) in NEW_SIZES.items():
        record = frames.size(name)
        assert record is not None and record["name"] == name
        assert tuple(record["px"]) == px
        w, h = px
        g = math.gcd(w, h)
        assert record["shape"] == shape == f"{w // g}:{h // g}"
        assert frames.stands(w, h) == stands
        assert record["safe"] == safe
        assert record["min_cap"] == min_cap
        assert len(record["evidence"]) > 80 and "2026" in record["evidence"]


def test_new_vertical_size_safe_boxes_do_not_overlap_their_covered_chrome():
    for name in ("instagram/story", "youtube/shorts", "tiktok/video", "tiktok/photo"):
        record = frames.size(name)
        assert record.get("covered"), f"{name} must declare platform chrome overlays"
        sl, st, sr, sb = record["safe"]
        for cov in record["covered"]:
            cl, ct, cr, cb = cov["box"]
            overlaps = sl < cr and cl < sr and st < cb and ct < sb
            assert not overlaps, f"{name} safe box {record['safe']} overlaps covered {cov}"


# --- 2. Kit layouts ---------------------------------------------------------------------------------


def test_all_new_layouts_load_and_pass_gate():
    assert validate.check_layouts(ROOT) == []
    assert {"carousel-slide", "over-picture", "quote-card", "thumbnail-hero"} <= set(data.layouts())

    cs = data.layout("carousel-slide")
    assert frames.grids(cs) == ["tall", "wide", "square"]
    assert cs["slots"]["picture"].get("required") is False
    assert cs["slots"]["headline"]["required"] is True
    assert set(cs["slots"]) == {"picture", "kicker", "headline", "body", "logo"}

    qc = data.layout("quote-card")
    assert frames.grids(qc) == ["tall", "wide", "square"]
    assert qc["slots"]["picture"].get("required") is False
    assert qc["slots"]["quote"]["required"] is True
    assert qc["slots"]["quote"]["face"] == "carry"
    assert set(qc["slots"]) == {"picture", "quote", "attribution", "logo"}

    th = data.layout("thumbnail-hero")
    assert frames.grids(th) == ["wide"]
    assert th["slots"]["picture"]["required"] is True
    assert th["slots"]["headline"]["required"] is True
    assert set(th["slots"]) == {"picture", "kicker", "headline", "logo"}


def test_thumbnail_hero_refuses_non_wide_sizes_and_missing_picture(studio):
    bad_size = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": studio.board,
        "sizes": ["instagram/story"],
        "items": [
            {"id": "hero", "job": "image", "shape": "9:16", "seen": "A steaming espresso cup."},
            {
                "id": "t1",
                "job": "panel",
                "layout": "thumbnail-hero",
                "refs": ["hero"],
                "words": [{"as": "headline", "text": "Too *tall*"}],
            },
        ],
    }
    out_size = _check(studio, bad_size)
    assert not out_size["ok"]
    assert any(e["class"] == "layout" and e["field"] == "sizes[0]" for e in out_size["errors"])

    no_pic = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": studio.board,
        "sizes": ["youtube/thumbnail"],
        "items": [
            {
                "id": "t1",
                "job": "panel",
                "layout": "thumbnail-hero",
                "words": [{"as": "headline", "text": "No *photo*"}],
            }
        ],
    }
    out_pic = _check(studio, no_pic)
    assert not out_pic["ok"]
    assert any(e["class"] == "layout" and e["field"] == "items[0].refs" for e in out_pic["errors"])


# --- 3. Core format packs & rules -------------------------------------------------------------------


def test_all_new_formats_pass_validator_and_start_guide_fits_limit():
    assert validate.check_formats(ROOT) == []
    formats = set(data.formats())
    assert {"social-carousel", "social-story", "video-thumbnail", "short-edit"} <= formats

    assert data.format("social-carousel")["panels"] == [2, 10]
    assert data.format("social-carousel")["words"] == {"max": 3}
    assert data.format("social-story")["panels"] == [1, 5]
    assert data.format("social-story")["words"] == {"max": 2}
    assert data.format("video-thumbnail")["panels"] == [1, 3]
    assert data.format("video-thumbnail")["words"] == {"max": 2}
    assert data.format("short-edit")["kind"] == "video"
    assert data.format("short-edit")["videos"] == [0, 8]

    start = guide.start()
    assert len(start) < 4096
    for fmt in ("social-carousel", "social-story", "video-thumbnail", "short-edit"):
        assert f"`{fmt}`" in start


def test_format_panel_and_word_bounds_are_enforced(studio):
    # social-carousel requires at least 2 panels
    too_few = {
        "version": 1,
        "kind": "static",
        "format": "social-carousel",
        "board": studio.board,
        "sizes": ["instagram/post-square"],
        "items": [
            {
                "id": "s1",
                "job": "panel",
                "layout": "carousel-slide",
                "words": [{"as": "headline", "text": "Only one"}],
            }
        ],
    }
    res_few = _check(studio, too_few)
    assert not res_few["ok"] and any(e["class"] == "format" for e in res_few["errors"])

    # social-story allows at most 2 word slots -> 3 lines on carousel-slide is rejected by format rule
    too_many_words = {
        "version": 1,
        "kind": "static",
        "format": "social-story",
        "board": studio.board,
        "sizes": ["instagram/story"],
        "items": [
            {
                "id": "s1",
                "job": "panel",
                "layout": "carousel-slide",
                "words": [
                    {"as": "kicker", "text": "Step 1"},
                    {"as": "headline", "text": "Too many lines"},
                    {"as": "body", "text": "Story caps at two."},
                ],
            }
        ],
    }
    res_words = _check(studio, too_many_words)
    assert not res_words["ok"] and any(
        e["class"] == "format" and e["field"] == "items[0].words" for e in res_words["errors"]
    )

    # video-thumbnail caps at 3 panels -> 4 panels rejected
    too_many_thumbs = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": studio.board,
        "sizes": ["youtube/thumbnail"],
        "items": [
            {"id": "img", "job": "image", "shape": "16:9", "seen": "An espresso machine."},
            *[
                {
                    "id": f"t{i}",
                    "job": "panel",
                    "layout": "thumbnail-hero",
                    "refs": ["img"],
                    "words": [{"as": "headline", "text": f"Concept *{i}*"}],
                }
                for i in range(1, 5)
            ],
        ],
    }
    res_thumbs = _check(studio, too_many_thumbs)
    assert not res_thumbs["ok"] and any(e["class"] == "format" for e in res_thumbs["errors"])


# --- 4. End-to-end plan check -> build -> verify across all channels --------------------------------


def test_ig_4_5_and_1_1_multi_slide_social_carousel_end_to_end(studio):
    """Multi-slide carousel across IG 4:5 portrait and IG 1:1 square mixing photo + typographic + quote slides."""
    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-carousel",
        "board": studio.board,
        "sizes": ["instagram/post-portrait", "instagram/post-square"],
        "items": [
            {
                "id": "cover-4x5",
                "job": "image",
                "shape": "4:5",
                "seen": "A ceramic cup of espresso on dark walnut timber.",
            },
            {
                "id": "cover-1x1",
                "job": "image",
                "shape": "1:1",
                "seen": "A ceramic cup of espresso on dark walnut timber.",
            },
            {
                "id": "slide-1",
                "job": "panel",
                "layout": "carousel-slide",
                "refs": ["cover-4x5", "cover-1x1"],
                "assets": ["logo"],
                "words": [
                    {"as": "kicker", "text": "01 / 03"},
                    {"as": "headline", "text": "Better *morning* pour"},
                    {"as": "body", "text": "Three tiny habits."},
                ],
            },
            {
                "id": "slide-2",
                "job": "panel",
                "layout": "carousel-slide",
                "assets": ["logo"],
                "words": [
                    {"as": "kicker", "text": "02 / 03"},
                    {"as": "headline", "text": "Weigh *every* dose"},
                    {"as": "body", "text": "Consistency beats guesswork."},
                ],
            },
            {
                "id": "slide-3",
                "job": "panel",
                "layout": "quote-card",
                "assets": ["logo"],
                "words": [
                    {"as": "quote", "text": "Great coffee is *simple*."},
                    {"as": "attribution", "text": "Studio Roastery"},
                ],
            },
        ],
    }

    checked = _check(studio, plan)
    assert checked["ok"], checked["errors"]
    # Room instructions from carousel-slide must appear in both cover prompts.
    assert data.layout("carousel-slide")["room"]["tall"][0] in checked["prompts"]["cover-4x5"]
    assert data.layout("carousel-slide")["room"]["square"][0] in checked["prompts"]["cover-1x1"]

    run, built, verified = _build_and_verify(studio, plan)
    assert len(built["built"]) == 6
    assert verified["status"] == "ready", [r for r in verified["rows"] if r["status"] == "fail"]
    assert all(r["status"] == "ok" for r in verified["rows"])

    outputs = json.loads((studio.ws.root / "runs" / run / "run.json").read_text())["outputs"]
    by_size = {out["size"]: (out["width"], out["height"]) for out in outputs}
    assert by_size == {"instagram/post-portrait": (1080, 1350), "instagram/post-square": (1080, 1080)}
    # Typographic slides (slide-2, slide-3) have picture=None and still verify cleanly.
    pic_by_panel = {out["panel"]: out["picture"] for out in outputs}
    assert pic_by_panel["slide-1"] is not None
    assert pic_by_panel["slide-2"] is None and pic_by_panel["slide-3"] is None
    # Mobile 390 px previews were written for every output.
    previews = [entry for entry in verified["look"] if "390 px" in entry["what"]]
    assert len(previews) == 6
    assert all(media.size((studio.ws.root / entry["file"]).read_bytes())[0] == 390 for entry in previews)


def test_ig_story_social_story_with_over_picture_and_quote_card_end_to_end(studio):
    """IG Story sequence pairing an over-picture visual beat and a pictureless serif quote-card."""
    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-story",
        "board": studio.board,
        "sizes": ["instagram/story"],
        "items": [
            {
                "id": "story-bg",
                "job": "image",
                "shape": "9:16",
                "seen": "Barista pouring steamed milk into a stoneware cup.",
            },
            {
                "id": "st-1",
                "job": "panel",
                "layout": "over-picture",
                "refs": ["story-bg"],
                "assets": ["logo"],
                "words": [{"as": "headline", "text": "Fresh *roast*"}, {"as": "ask", "text": "Tap in"}],
            },
            {
                "id": "st-2",
                "job": "panel",
                "layout": "quote-card",
                "assets": ["logo"],
                "words": [
                    {"as": "quote", "text": "Slow mornings make *sharp* days."},
                    {"as": "attribution", "text": "Studio Roastery"},
                ],
            },
        ],
    }

    run, built, verified = _build_and_verify(studio, plan)
    assert built["built"] == ["st-1-instagram-story", "st-2-instagram-story"]
    assert verified["status"] == "ready", [r for r in verified["rows"] if r["status"] == "fail"]
    for out_id in built["built"]:
        blob = (studio.ws.root / "runs" / run / "out" / f"{out_id}.png").read_bytes()
        assert media.size(blob) == (1080, 1920)
    # Confirm quote-card loaded the italic serif (`carry`) and display face cleanly.
    quote_page = studio.press.pages[-1]
    assert quote_page["data"]["slots"]["picture"]["file"] is None
    assert quote_page["data"]["slots"]["quote"]["text"] == "Slow mornings make *sharp* days."
    assert len(quote_page["data"]["faces"]) == 2


def test_tiktok_photo_carousel_end_to_end(studio):
    """TikTok Photo Mode 9:16 multi-slide carousel clears top, right, and bottom TikTok chrome."""
    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-carousel",
        "board": studio.board,
        "sizes": ["tiktok/photo"],
        "items": [
            {"id": "tt-1-bg", "job": "image", "shape": "9:16", "seen": "Whole coffee beans falling onto linen."},
            {
                "id": "tt-1",
                "job": "panel",
                "layout": "carousel-slide",
                "refs": ["tt-1-bg"],
                "assets": ["logo"],
                "words": [
                    {"as": "kicker", "text": "Part 1"},
                    {"as": "headline", "text": "Stop *burning* beans"},
                    {"as": "body", "text": "Watch water temp."},
                ],
            },
            {
                "id": "tt-2",
                "job": "panel",
                "layout": "carousel-slide",
                "assets": ["logo"],
                "words": [
                    {"as": "kicker", "text": "Part 2"},
                    {"as": "headline", "text": "Rest *thirty* seconds"},
                    {"as": "body", "text": "Bloom unlocks sweetness."},
                ],
            },
        ],
    }

    run, built, verified = _build_and_verify(studio, plan)
    assert built["built"] == ["tt-1-tiktok-photo", "tt-2-tiktok-photo"]
    assert verified["status"] == "ready", [r for r in verified["rows"] if r["status"] == "fail"]
    for out_id in built["built"]:
        blob = (studio.ws.root / "runs" / run / "out" / f"{out_id}.png").read_bytes()
        assert media.size(blob) == (1080, 1920)
    # Safe box tokens on TikTok Photo page match [90, 220, 910, 1440] -> w=820, h=1220.
    html = studio.press.pages[0]["html"]
    assert "--safe-l: 90px;" in html and "--safe-t: 220px;" in html
    assert "--safe-w: 820px;" in html and "--safe-h: 1220px;" in html


def test_youtube_video_thumbnail_with_thumbnail_hero_end_to_end(studio):
    """YouTube 16:9 A/B thumbnail run using `video-thumbnail` + `thumbnail-hero` + `render` (`action: both`)."""
    plan = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": studio.board,
        "sizes": ["youtube/thumbnail"],
        "items": [
            {"id": "hero-a", "job": "image", "shape": "16:9", "seen": "Barista smiling while holding a portafilter."},
            {"id": "hero-b", "job": "image", "shape": "16:9", "seen": "Macro shot of tiger-striped espresso crema."},
            {
                "id": "thumb-a",
                "job": "panel",
                "layout": "thumbnail-hero",
                "refs": ["hero-a"],
                "assets": ["logo"],
                "words": [{"as": "kicker", "text": "Tested"}, {"as": "headline", "text": "One *dial* fix"}],
            },
            {
                "id": "thumb-b",
                "job": "panel",
                "layout": "thumbnail-hero",
                "refs": ["hero-b"],
                "assets": ["logo"],
                "words": [{"as": "headline", "text": "Zero *bitter* shots"}],
            },
        ],
    }

    checked = _check(studio, plan)
    assert checked["ok"], checked["errors"]
    assert data.layout("thumbnail-hero")["room"]["wide"][0] in checked["prompts"]["hero-a"]
    run = _generate_if_needed(studio, checked)

    # Exercise the v2 `render` (`action: both`) path in one call.
    both = tools.call(studio.ws, "render", {"action": "both", "run": run})
    assert both["ok"], both["errors"]
    assert both["status"] == "ready", [r for r in both["rows"] if r["status"] == "fail"]
    assert both["built"] == ["thumb-a-youtube-thumbnail", "thumb-b-youtube-thumbnail"]
    for out_id in both["built"]:
        blob = (studio.ws.root / "runs" / run / "out" / f"{out_id}.png").read_bytes()
        assert media.size(blob) == (1280, 720)
    # YouTube thumbnail previews at both 168 px and 120 px must be produced.
    seen_widths = sorted(
        media.size((studio.ws.root / entry["file"]).read_bytes())[0]
        for entry in both["look"]
        if "as wide as people see it" in entry["what"]
    )
    assert seen_widths == [120, 120, 168, 168]


# --- 5. Short-form video format (`short-edit`) ------------------------------------------------------


def test_short_edit_guide_and_plan_check_across_reels_tiktok_and_shorts(studio):
    """`short-edit` guide renders cleanly and validates vertical 1080p multi-clip + 0-clip plans."""
    g = tools.call(
        studio.ws,
        "plan",
        {"action": "guide", "topic": "format", "format": "short-edit", "board": studio.board},
    )
    assert g["ok"], g["errors"]
    assert "0 to 8 clips" in g["text"]
    assert "instagram/reel" in g["text"] and "tiktok/video" in g["text"] and "youtube/shorts" in g["text"]

    # Multi-clip 9:16 1080p plan targeting all three vertical platforms at once (all 1080x1920).
    vertical_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": studio.board,
        "sizes": ["instagram/reel", "tiktok/video", "youtube/shorts"],
        "items": [
            {
                "id": "clip-1",
                "job": "video",
                "seconds": 6,
                "shape": "9:16",
                "resolution": "1080p",
                "shots": [
                    {"seconds": 2, "seen": "Close-up of espresso hitting a clear glass.", "camera": "fast push in"},
                    {"seconds": 4, "seen": "Golden crema swirls to the rim.", "camera": "macro orbit"},
                ],
            },
            {
                "id": "clip-2",
                "job": "video",
                "seconds": 4,
                "shape": "9:16",
                "resolution": "1080p",
                "shots": [
                    {"seconds": 4, "seen": "A hand slides the glass across the counter.", "camera": "slow pull back"}
                ],
            },
        ],
    }
    checked = _check(studio, vertical_plan)
    assert checked["ok"], checked["errors"]
    assert [row["item"] for row in checked["estimate"]["rows"]] == ["clip-1", "clip-2"]
    assert checked["estimate"]["to_pay_usd"] == pytest.approx(5.0)

    # 0-video plan (footage-only / still-only edit) is explicitly allowed by `videos: [0, 8]`.
    zero_clip_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": studio.board,
        "sizes": ["instagram/reel", "tiktok/video", "youtube/shorts"],
        "items": [
            {"id": "hook-still", "job": "image", "shape": "9:16", "seen": "Bold espresso pour frame for edit intro."}
        ],
    }
    checked_zero = _check(studio, zero_clip_plan)
    assert checked_zero["ok"], checked_zero["errors"]

    # 9 video clips exceeds `videos: [0, 8]` and is refused with a format error.
    nine_clips = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": studio.board,
        "sizes": ["tiktok/video"],
        "items": [
            {
                "id": f"c{i}",
                "job": "video",
                "seconds": 4,
                "shape": "9:16",
                "resolution": "1080p",
                "shots": [{"seconds": 4, "seen": f"Beat {i} in the café."}],
            }
            for i in range(1, 10)
        ],
    }
    checked_nine = _check(studio, nine_clips)
    assert not checked_nine["ok"]
    assert any(e["class"] == "format" and "0 to 8 clip(s)" in e["rule"] for e in checked_nine["errors"])
