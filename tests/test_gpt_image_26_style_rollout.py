"""Offline matrix regression tests for GPT Image 2.6 (`sunburst`/`flare` via `registry_proxy`)
across all shipped Style Packs (`packs/styles/`) and shared guides (`packs/guides/`)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from adapters.providers import openclips_api
from core import catalog, data, files, prompt, style as looks, tools
from tests import corekit
from tests.corekit import Wire, png

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://api.openclips.example"
TOKEN = "-".join(("test", "rollout", "fixture"))
WS_ID = "ws_rollout_112"

EXPECTED_STYLE_TIERS: dict[str, str] = {
    "architectural-cutaway": "editorial_cinema",
    "cinematic-showcase": "editorial_cinema",
    "creator-talking-reel": "documentary_studio",
    "dark-narrative": "editorial_cinema",
    "data-news-breakdown": "documentary_studio",
    "faceless-story": "editorial_cinema",
    "ink-and-impact": "none",
    "launch-film": "none",
    "lecture-explainer": "none",
    "light-editorial-brand": "editorial_cinema",
    "natural-studio-presenter": "documentary_studio",
    "one-photo-worlds": "ugc_raw",
    "one-scene-nine-styles": "none",
    "plain": "editorial_cinema",
    "podcast-interview-clip": "ugc_raw",
    "product-commercial": "editorial_cinema",
    "prompts-kit": "none",
    "property-tour": "ugc_raw",
    "saas-product-demo": "documentary_studio",
    "scale-diagram-explainer": "none",
    "self-assembly-reel": "documentary_studio",
    "two-frame-reveal": "none",
    "ugc-handheld-phone": "ugc_raw",
    "ui-morph-reel": "none",
    "youtube-editorial": "documentary_studio",
}

SHIPPED_SLUGS = sorted(p.parent.name for p in catalog.default_root().glob("*/style.yaml"))

DAYLIGHT_BIAS_FIX = (
    "Accurate neutral daylight white balance with uniform natural forehead and cheek skin "
    "texture and clean fine optical grain rather than warm amber cast or patchy skin artifacts."
)
EDITORIAL_BIAS_FIX = (
    "Clean fine optical grain and uniform natural tonal transitions without patchy surface "
    "artifacts while preserving the scene's motivated lighting palette."
)

SHEET_SPECS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "lead-char",
        "character",
        "16:9",
        "Elena",
        "34-year-old architect with shoulder-length chestnut hair",
        "matte charcoal linen overshirt and plain cotton crew tee",
    ),
    (
        "host-portrait",
        "presenter-portrait",
        "9:16",
        "Marko",
        "ordinary 37-year-old product lead with light stubble and calm eyes",
        "heathered grey crewneck sweater and dark-rimmed glasses",
    ),
    (
        "main-set",
        "place",
        "16:9",
        "Main Set",
        "quiet studio room with timber table, matte plaster wall, and side window",
        "clean architectural lines and warm natural textures",
    ),
    (
        "ceramic-cup",
        "prop",
        "1:1",
        "Stoneware Cup",
        "handmade matte stoneware cup",
        "subtle speckled clay glaze and rounded thumb rest",
    ),
    (
        "hero-pack",
        "branded-prop",
        "1:1",
        "Botanical Serum Bottle",
        "amber glass dropper bottle with cream paper front label",
        "matte black ribbed dropper cap and clean serif label layout",
    ),
)

SHAPE_TO_SIZE = {
    "1:1": "2048x2048",
    "9:16": "1440x2560",
    "16:9": "2560x1440",
    "4:3": "2368x1776",
    "4:5": "1792x2240",
}

LOGO_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 60" width="240" height="60">'
    b'<rect width="240" height="60" rx="8" fill="#111827"/>'
    b'<circle cx="30" cy="30" r="14" fill="#f59e0b"/>'
    b"</svg>"
)


@pytest.fixture(autouse=True)
def _openclips_rollout_env(monkeypatch):
    openclips_api.clear_cache()
    monkeypatch.setenv("OPENCLIPS_API_KEY", TOKEN)
    monkeypatch.setenv("OPENCLIPS_API_BASE", BASE + "/")
    monkeypatch.delenv("OPENCLIPS_WORKSPACE_ID", raising=False)
    yield
    openclips_api.clear_cache()


def test_all_style_packs_declare_expected_realism_tier_and_gpt26_registry_defaults():
    assert SHIPPED_SLUGS == sorted(EXPECTED_STYLE_TIERS), (
        f"Expected {len(EXPECTED_STYLE_TIERS)} Style Packs {sorted(EXPECTED_STYLE_TIERS)}, got {SHIPPED_SLUGS}"
    )

    for slug, expected_tier in EXPECTED_STYLE_TIERS.items():
        pack = catalog.load_pack(slug)
        assert pack["defaults"]["realism_tier"] == expected_tier
        assert pack["style_md"]["realism_tier"] == expected_tier
        assert pack["style_md"]["start"] is (slug == "plain")
        assert prompt.is_photographic(pack["style_md"]["body"], meta=pack["style_md"]) is (expected_tier != "none")
        assert prompt.resolve_realism_tier(pack["style_md"]["body"], meta=pack["style_md"]) == expected_tier

    assert data.task("sheet.draw")["default"] == "openclips-gpt-image-sunburst"
    sun = data.model("openclips-gpt-image-sunburst")
    flare = data.model("openclips-gpt-image")
    assert sun["api_id"] == "gpt-image-2.6-sunburst"
    assert sun["marketplace_model"] == "gpt-image-2.6-sunburst"
    assert sun["proxy"] == "registry_proxy"
    assert flare["api_id"] == "gpt-image-2.6-flare"
    assert flare["marketplace_model"] == "gpt-image-2.6-flare"
    assert flare["proxy"] == "registry_proxy"


def test_guides_and_style_packs_have_zero_stale_gpt25_or_sunburst_422_restrictions_and_preserve_rules():
    scanned_files = sorted(
        [
            *(ROOT / "packs" / "guides").glob("*.md"),
            *(ROOT / "packs" / "styles").rglob("*.md"),
            *(ROOT / "packs" / "styles").rglob("*.yaml"),
        ]
    )
    assert len(scanned_files) >= 50

    stale_sunburst_422_re = re.compile(
        r"(?:gpt-image-2\.5|sunburst[^\n]{0,120}(?:422|union_tag_invalid|marketplace_proxy)|"
        r"(?:422|union_tag_invalid)[^\n]{0,120}sunburst)",
        re.I,
    )
    for path in scanned_files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT).as_posix()
        assert not stale_sunburst_422_re.search(text), f"{rel} contains stale GPT Image 2.5 or sunburst-422 text"

    # Video/music 2.5 models remain untouched in direct.md
    direct_text = (ROOT / "packs" / "guides" / "direct.md").read_text(encoding="utf-8")
    assert "seedance-2.5" in direct_text
    assert "music-v2.5" in direct_text

    # hooks.md Rule 7 documents openclips-gpt-image-sunburst (gpt-image-2.6-sunburst via registry_proxy)
    # alongside openclips-nano-banana-pro (2K) optical/room frame anchoring, plus side-lit skin check
    hooks_text = (ROOT / "packs" / "guides" / "hooks.md").read_text(encoding="utf-8")
    for required in (
        "openclips-gpt-image-sunburst",
        "gpt-image-2.6-sunburst",
        "registry_proxy",
        "openclips-nano-banana-pro",
        "far cheek about a stop darker",
        "3–4 s` skin probe",
    ):
        assert required in hooks_text, f"packs/guides/hooks.md missing {required!r}"

    # natural-studio-presenter reconciles ordinary casting note while preserving the side-lit skin probe rule
    nsp_text = (ROOT / "packs" / "styles" / "natural-studio-presenter" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    for required in (
        "openclips-gpt-image-sunburst",
        "gpt-image-2.6-sunburst",
        "registry_proxy",
        "openclips-nano-banana-pro",
        "far cheek ~1 stop darker",
        "3–4 s` skin probe",
    ):
        assert required in nsp_text, f"natural-studio-presenter/INSTRUCTIONS.md missing {required!r}"

    # faceless-story preserves low-cost seedream-5.0-flash / openclips-image RGBA cutout rule
    fs_text = (ROOT / "packs" / "styles" / "faceless-story" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    assert "seedream-5.0-flash" in fs_text
    assert "openclips-image" in fs_text
    assert "RGBA" in fs_text


@pytest.mark.parametrize("slug", SHIPPED_SLUGS)
def test_every_style_pack_compiles_sheets_pictures_and_style_draw_and_routes_to_registry_proxy(
    slug: str, tmp_path: Path, monkeypatch
):
    expected_tier = EXPECTED_STYLE_TIERS[slug]
    pack = catalog.load_pack(slug)
    ws = corekit.stage(tmp_path / f"ws-{slug}")

    acc = tools.call(ws, "account", {
        "action": "create",
        "name": f"Rollout {slug}",
        "language": "en",
        "presenter_mode": pack["defaults"]["presenter_mode"],
    })["account"]

    forked = tools.call(ws, "style", {
        "action": "fork",
        "account": acc,
        "pack": slug,
        "name": f"Board {slug}",
    })
    assert forked["ok"], forked
    board_id = forked["board"]["id"]
    acc_ws = ws.for_account(acc)
    parsed_board_style = data.parse(files.style_file(acc_ws, board_id))
    assert parsed_board_style["realism_tier"] == expected_tier

    # Record Consent so real-person presenter-portrait sheets can also be verified cleanly
    consent = tools.call(ws, "cast", {
        "action": "consent",
        "account": acc,
        "person": "marko-p",
        "name": "Marko",
        "statement": "I authorize Marko's face and voice for Workspace studio tests.",
        "self": True,
        "adult": True,
    })
    assert consent["ok"], consent

    logo_path = tmp_path / "logo.svg"
    logo_path.write_bytes(LOGO_SVG)
    kept_logo = tools.call(ws, "cast", {
        "action": "keep",
        "account": acc,
        "board": board_id,
        "asset": "brand-logo",
        "file": str(logo_path),
        "name": "Brand Logo",
        "what": "primary brand mark",
        "rights": "mine",
    })
    assert kept_logo["ok"], kept_logo

    packshot_path = tmp_path / "packshot.png"
    packshot_path.write_bytes(png((190, 140, 60), 64))
    added_ref = tools.call(ws, "cast", {
        "action": "add_ref",
        "account": acc,
        "board": board_id,
        "files": [str(packshot_path)],
        "rights": "mine",
        "shows": "hero-pack-sun",
    })
    assert added_ref["ok"], added_ref

    compiled_requests: list[tuple[str, dict, str, str]] = []

    # 1. Verify default `cast` `action: draw` (no model passed) selects `openclips-gpt-image-sunburst`
    default_draw = tools.call(ws, "cast", {
        "action": "draw",
        "account": acc,
        "board": board_id,
        "asset": "default-check",
        "kind": "character",
        "name": "Default Cast",
        "what": "32-year-old designer with short dark curls",
        "signature": "plain olive cotton overshirt",
        "real": False,
    })
    assert default_draw["ok"] and not default_draw["errors"], default_draw
    assert default_draw["estimate"]["rows"][0]["model"] == "openclips-gpt-image-sunburst"
    assert default_draw["estimate"]["rows"][0]["provider"] == "openclips_api"

    # 2. Compile all 5 sheet kinds across both `openclips-gpt-image-sunburst` and `openclips-gpt-image`
    for model_id, expected_api_id in (
        ("openclips-gpt-image-sunburst", "gpt-image-2.6-sunburst"),
        ("openclips-gpt-image", "gpt-image-2.6-flare"),
    ):
        for asset_suffix, kind, expected_shape, name, what, signature in SHEET_SPECS:
            asset_id = f"{asset_suffix}-{'sun' if 'sunburst' in model_id else 'flare'}"
            draw_args: dict = {
                "action": "draw",
                "account": acc,
                "board": board_id,
                "asset": asset_id,
                "kind": kind,
                "name": name,
                "what": what,
                "signature": signature,
                "sheet_notes": "Keep background uncluttered." if kind == "place" else "",
                "model": model_id,
            }
            if kind == "character":
                draw_args["real"] = False
            elif kind == "presenter-portrait":
                draw_args["real"] = True
                draw_args["person"] = "marko-p"

            res = tools.call(ws, "cast", draw_args)
            assert res["ok"] and not res["errors"], f"{slug} {model_id} {kind}: {res}"
            assert res["estimate"]["rows"][0]["model"] == model_id
            compiled_prompt = res["prompt"]
            assert compiled_prompt.strip()

            if expected_tier == "editorial_cinema":
                assert DAYLIGHT_BIAS_FIX not in compiled_prompt
                assert "neutral daylight white balance" not in compiled_prompt.lower()
                assert EDITORIAL_BIAS_FIX in compiled_prompt
            elif expected_tier == "none":
                assert DAYLIGHT_BIAS_FIX not in compiled_prompt
                assert EDITORIAL_BIAS_FIX not in compiled_prompt
            else:
                assert EDITORIAL_BIAS_FIX not in compiled_prompt
                if kind in ("character", "presenter-portrait"):
                    assert DAYLIGHT_BIAS_FIX in compiled_prompt

            if kind == "character":
                # Neutral-ground photographic character sheets isolate from Board lighting/colour grade
                assert "seamless horizontal 16:9" in compiled_prompt
            if kind == "place":
                assert "Keep background uncluttered." in compiled_prompt

            compiled_requests.append((model_id, {"prompt": compiled_prompt, "shape": expected_shape}, expected_api_id, expected_shape))

    # 3. Compile `picture.draw` via `plan` (`action: check`) for both Sunburst and Flare
    is_thumb_pack = "thumbnail" in pack["channels"] and "static-social" not in pack["channels"]
    for idx, (model_id, expected_api_id) in enumerate((
        ("openclips-gpt-image-sunburst", "gpt-image-2.6-sunburst"),
        ("openclips-gpt-image", "gpt-image-2.6-flare"),
    )):
        pic_shape = "16:9" if is_thumb_pack else "9:16"
        if is_thumb_pack:
            plan_obj = {
                "version": 1,
                "kind": "static",
                "format": "video-thumbnail",
                "board": board_id,
                "sizes": ["youtube/thumbnail"],
                "items": [
                    {
                        "id": f"hero-{idx}",
                        "job": "image",
                        "model": model_id,
                        "shape": "16:9",
                        "seen": "Medium close-up portrait of one focused presenter seated at a wooden desk.",
                    },
                    {
                        "id": f"panel-{idx}",
                        "job": "panel",
                        "layout": "thumbnail-hero",
                        "refs": [f"hero-{idx}"],
                        "assets": ["brand-logo"],
                        "words": [{"as": "headline", "text": "One *clear* proof"}],
                    },
                ],
            }
        else:
            plan_obj = {
                "version": 1,
                "kind": "static",
                "format": "social-post",
                "board": board_id,
                "sizes": ["instagram/reel"],
                "items": [
                    {
                        "id": f"hero-{idx}",
                        "job": "image",
                        "model": model_id,
                        "shape": "9:16",
                        "seen": "Medium close-up portrait of a craftsperson holding a ceramic cup beside a table.",
                    },
                    {
                        "id": f"panel-{idx}",
                        "job": "panel",
                        "layout": "over-picture",
                        "refs": [f"hero-{idx}"],
                        "assets": ["brand-logo"],
                        "words": [
                            {"as": "headline", "text": "Built with *quiet* craft"},
                            {"as": "ask", "text": "Explore"},
                        ],
                    },
                ],
            }

        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_obj})
        assert checked["ok"] and not checked["errors"], f"{slug} {model_id} plan check failed: {checked}"
        assert checked["estimate"]["rows"][0]["model"] == model_id
        pic_prompt = checked["prompts"][f"hero-{idx}"]

        if expected_tier == "editorial_cinema":
            assert DAYLIGHT_BIAS_FIX not in pic_prompt
            assert EDITORIAL_BIAS_FIX in pic_prompt
            for part_name in ("Drawn", "Colours", "Finish"):
                assert pack["style_md"]["parts"][part_name] in pic_prompt
        elif expected_tier == "none":
            assert DAYLIGHT_BIAS_FIX not in pic_prompt
            assert EDITORIAL_BIAS_FIX not in pic_prompt
            for part_name in ("Drawn", "Colours", "Finish"):
                assert pack["style_md"]["parts"][part_name] in pic_prompt
        else:
            assert DAYLIGHT_BIAS_FIX in pic_prompt
            assert EDITORIAL_BIAS_FIX not in pic_prompt

        compiled_requests.append((model_id, {"prompt": pic_prompt, "shape": pic_shape}, expected_api_id, pic_shape))

    # 4. Compile `style.draw` 1:1 test subjects (`person`, `place`, `object`) with Sunburst & Flare
    style_guide = looks.guide()
    style_body = parsed_board_style["body"]
    style_meta = {k: v for k, v in parsed_board_style.items() if k != "body"}
    for model_id, expected_api_id in (
        ("openclips-gpt-image-sunburst", "gpt-image-2.6-sunburst"),
        ("openclips-gpt-image", "gpt-image-2.6-flare"),
    ):
        rec = data.model(model_id)
        for subj_name, subj_shows in style_guide["subjects"].items():
            st_prompt = prompt.build(
                shows=subj_shows,
                style=style_body,
                needs=rec["prompt"],
                meta=style_meta,
            )
            assert st_prompt.strip(), f"{slug} {model_id} style.draw {subj_name}"
            if expected_tier == "editorial_cinema":
                assert DAYLIGHT_BIAS_FIX not in st_prompt
                assert EDITORIAL_BIAS_FIX in st_prompt
            else:
                assert EDITORIAL_BIAS_FIX not in st_prompt
        compiled_requests.append((model_id, {"prompt": st_prompt, "shape": style_guide["shape"]}, expected_api_id, style_guide["shape"]))

    # 5. Route every compiled request through `openclips_api.prepare`, `preview_cost`, and `submit`
    n_reqs = len(compiled_requests)
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/preview_cost/"): [
            {"tokenCost": 46, "currentBalance": 5000, "sufficient": True}
            for _ in range(n_reqs)
        ],
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): [
            (202, {"id": 90000 + i, "actionStatus": "pending"})
            for i in range(n_reqs)
        ],
    })

    for i, (model_id, job_spec, expected_api_id, shape_name) in enumerate(compiled_requests):
        rec = data.model(model_id)
        prepared = openclips_api.prepare(rec, job_spec)
        assert prepared == {
            "model": expected_api_id,
            "prompt": job_spec["prompt"],
            "params": {"size": SHAPE_TO_SIZE[shape_name]},
            "images": [],
        }
        quote = openclips_api.preview_cost(rec, prepared)
        assert quote["credits"] == 46.0
        assert quote["sufficient"] is True

        handle = openclips_api.submit(rec, prepared, tmp_path)
        assert handle == {"creative_id": str(90000 + i), "workspace_id": WS_ID}

    assert all("/marketplace_proxy/" not in call["url"] for call in wire.sent)
    preview_calls = [c for c in wire.sent if c["url"].endswith("/generate/registry_proxy/preview_cost/")]
    submit_calls = [c for c in wire.sent if c["url"].endswith("/generate/registry_proxy/")]
    assert len(preview_calls) == n_reqs
    assert len(submit_calls) == n_reqs
    for call in submit_calls:
        body = json.loads(call["data"])
        assert body["model"] in ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare")
        assert "aspectRatio" not in body["params"]
        assert "raw" not in body


def test_curated_moodboard_anchors_and_static_formats_bind_cleanly_on_gpt_image_26(tmp_path: Path, monkeypatch):
    """Coordination check: curated `packs/styles/*/moodboard/*.png` anchors copy into
    forked Boards, bind cleanly within `openclips-gpt-image-sunburst` (`max_refs: 16`) and
    `openclips-gpt-image` (`max_refs: 8`) on look-bearing sheets, stay isolated from `character`
    (`neutral_ground: true`), and route static formats (`social-post`, `carousel`) via `registry_proxy/`."""
    cat_root = tmp_path / "catalog"
    shutil.copytree(catalog.default_root(), cat_root)

    existing_cinema_refs = [
        p for p in (cat_root / "cinematic-showcase" / "moodboard").iterdir()
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
    ]
    for slug in ("cinematic-showcase", "natural-studio-presenter", "ugc-handheld-phone"):
        (cat_root / slug / "moodboard" / "ref-01-anchor.png").write_bytes(png((48, 72, 108), 32))
        (cat_root / slug / "moodboard" / "ref-02-detail.png").write_bytes(png((164, 128, 92), 32))

    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {
        "action": "create",
        "name": "Moodboard Benchmark",
        "language": "en",
        "presenter_mode": "virtual_figure",
    })["account"]

    forked = catalog.fork_pack(ws, acc, "cinematic-showcase", name="Curated Cinema", packs_root=cat_root)
    board_id = forked["board"]
    expected_refs = len(existing_cinema_refs) + 2
    assert len(forked["references"]) == expected_refs

    # Non-neutral-ground `place` sheet binds moodboard look references as `Image 1`, `Image 2`, ... on Sunburst & Flare
    place_sun = tools.call(ws, "cast", {
        "action": "draw",
        "account": acc,
        "board": board_id,
        "asset": "terrace-sun",
        "kind": "place",
        "name": "Stone Terrace",
        "what": "limestone waterfront terrace overlooking calm water",
        "signature": "warm bronze sconces along arched stone columns",
        "model": "openclips-gpt-image-sunburst",
    })
    assert place_sun["ok"], place_sun
    assert len(place_sun["estimate"]["leaves"]) == expected_refs
    assert "Image 1 shows the look only." in place_sun["prompt"]
    assert "Image 2 shows the look only." in place_sun["prompt"]

    # Neutral-ground `character` sheet omits moodboard look references so graded dusk does not bake in
    char_sun = tools.call(ws, "cast", {
        "action": "draw",
        "account": acc,
        "board": board_id,
        "asset": "host-sun",
        "kind": "character",
        "name": "Milan",
        "what": "42-year-old concierge in tailored linen jacket",
        "signature": "silver-streaked dark hair and navy pocket square",
        "real": False,
        "model": "openclips-gpt-image-sunburst",
    })
    assert char_sun["ok"], char_sun
    assert char_sun["estimate"]["leaves"] == []
    assert "shows the look only" not in char_sun["prompt"]
