"""Tests for Phase 1 Slice 1.3: Global Style Pack Catalog, Fork Engine, Agent-Native Patching, Drafting, and Sync."""
from __future__ import annotations

import copy
import re
import shutil
import struct
import zlib
from pathlib import Path

import pytest
import yaml

from adapters import host
from core import accounts, catalog, data, files, frames, prompt, status, style as style_mod
from core.answer import Refused
from core.workspace import Workspace

SEED_SLUGS = [
    "creator-talking-reel",
    "faceless-story",
    "natural-studio-presenter",
    "plain",
    "saas-product-demo",
    "ugc-handheld-phone",
    "youtube-editorial",
]

SHIPPED_SLUGS = sorted(p.parent.name for p in catalog.default_root().glob("*/style.yaml"))

PLAYBOOK_SECTIONS = (
    "## Audience & Goal",
    "## Hook & Structure",
    "## Visual & Composition",
    "## Editing & Pacing",
    "## Guardrails",
)


def _tiny_png(rgb: tuple[int, int, int] = (32, 96, 240)) -> bytes:
    """Create a minimal valid 1x1 PNG image (passes core.media.whole)."""
    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00" + bytes(rgb)
    idat = zlib.compress(raw_scanline)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _make_ws(root: Path) -> Workspace:
    return Workspace(root, host.Local(root))


class TestShippedSeedPacks:
    def test_list_packs_returns_compact_progressive_index_for_all_packs(self):
        index = catalog.list_packs()
        assert [row["slug"] for row in index] == SHIPPED_SLUGS
        assert set(SEED_SLUGS).issubset(set(SHIPPED_SLUGS))
        for row in index:
            assert catalog.SEMVER_RE.fullmatch(row["version"])
            assert row["title"]
            assert row["summary"]
            assert row["channels"]
            assert row["aspect"] in ("9:16", "16:9")
            assert row["presenter_mode"] in accounts.PRESENTER_MODES
            assert row["feel"]
            assert row["accent"].startswith("#") and len(row["accent"]) == 7
            assert row["ink"].startswith("#") and len(row["ink"]) == 7
            assert row["paper"].startswith("#") and len(row["paper"]) == 7
            assert len(row["sha256"]) == 64
            # Progressive disclosure: index omits verbose markdown bodies
            assert "instructions" not in row
            assert "style_md" not in row

    @pytest.mark.parametrize("slug", SHIPPED_SLUGS)
    def test_each_seed_pack_loads_and_passes_all_validations(self, slug):
        pack = catalog.load_pack(slug)
        assert pack["slug"] == slug
        assert catalog.SEMVER_RE.fullmatch(pack["version"])
        assert pack["style_md"]["start"] is (slug == "plain")
        assert style_mod.check(pack["style_md"]["body"], needs=prompt.LOOK) == []
        assert pack["manner"]["version"] == 1
        assert pack["manner"]["pacing"]["shot_seconds_min"] <= pack["manner"]["pacing"]["shot_seconds_max"]
        for heading in PLAYBOOK_SECTIONS:
            assert heading in pack["instructions"], f"{slug}/INSTRUCTIONS.md missing {heading}"
        assert (catalog.default_root() / slug / "moodboard" / "README.md").is_file()

    def test_documented_catalog_matches_the_available_packs(self):
        root = catalog.default_root().parent.parent
        rows = (root / "packs/README.md").read_text(encoding="utf-8").splitlines()
        table = next(row for row in rows if row.startswith("| `packs/styles/<slug>/`"))
        listed = re.findall(r"`([a-z0-9-]+)`", table.split("|")[-2])
        assert sorted(listed) == SHIPPED_SLUGS
        for lang in ("README.md", "README.zh-CN.md"):
            readme = (root / lang).read_text(encoding="utf-8")
            assert f"style%20packs-{len(SHIPPED_SLUGS)}-" in readme
        gallery = (root / "README.md").read_text(encoding="utf-8").split("## Style Pack Gallery")[1].split("\n---")[0]
        assert sorted(re.findall(r"`([a-z][a-z0-9-]+)`", gallery)) == SHIPPED_SLUGS

    def test_demonstration_palettes_are_distinct_and_legible_on_their_own_surface(self):
        from core.timeline import _contrast

        slugs = ["prompts-kit", "ink-and-impact", "two-frame-reveal", "one-photo-worlds", "one-scene-nine-styles"]
        packs = [catalog.load_pack(slug) for slug in slugs]
        for key in ("accent", "ink", "paper"):
            assert len({pack["look"][key].lower() for pack in packs}) == len(packs)
        for pack in packs:
            slug, look = pack["slug"], pack["look"]
            ground = look["paper"] if look["surface"] == "light" else look["ink"]
            assert _contrast(look["ink"], look["paper"]) >= 4.5, slug
            assert _contrast(look["accent"], ground) >= 4.5, slug
            bp = pack["recipe_blueprint"]
            polarity = bp.get("visual_look", {}).get("surface_polarity")
            if polarity in {"light", "dark"}:
                assert polarity == look["surface"], slug

    def test_one_photo_short_cut_keeps_all_three_reveals_and_the_replay(self, tmp_path):
        from core import tools

        ws = _make_ws(tmp_path / "ws")
        account = accounts.create(ws, name="Mountain guide")[0]["id"]
        fork = tools.call(ws, "style", {"account": account, "action": "fork", "pack": "one-photo-worlds"})
        for length in (25, 30, 35):
            route = tools.call(ws, "plan", {
                "action": "route", "account": account, "board": fork["board"]["id"],
                "plan": {"mode": "local", "seconds": length},
            })
            assert route["ok"] and route["video_only_usd"] == 0
            targets = route["script_targets"]
            beats = targets["beats"]
            assert [b["role"] for b in beats[:3]] == ["hook", "escalation", "proof"]
            assert [b["role"] for b in beats[-3:]] == ["payoff", "mechanism", "cta"]
            assert len(beats) == 16 and beats[-1]["end"] == length
            assert sum(b["target_words"] for b in beats) == round(178.2 * length / 60)

    @pytest.mark.parametrize("slug", ["two-frame-reveal", "one-photo-worlds", "prompts-kit"])
    def test_story_beats_teach_the_craft_and_leave_spend_to_guardrails(self, slug):
        pack = catalog.load_pack(slug)
        story, guardrails = pack["instructions"].split("## Guardrails")
        assert all(term in guardrails for term in ("Route A", "Route B", "Estimate"))
        bp = pack["recipe_blueprint"]
        creative = [story, bp["steal_for_brand"]["reusable_skeleton"]]
        creative.extend(b["visual"] for b in bp["blueprint"]["beat_map"])
        creative.extend(s["label"] for s in bp["swappable_slots"])
        for line in creative:
            assert not re.search(r"\b(paid|chargeable|costs?|credits?|OpenClips)\b", line, re.I), line

    @pytest.mark.parametrize("slug, words, seconds, turns", [
        ("prompts-kit", 64, 28.68, 17),
        ("one-photo-worlds", 193, 64.967, 16),
        ("two-frame-reveal", 61, 22.533, 9),
    ])
    def test_fork_keeps_edit_timing_separate_from_measured_cuts(self, tmp_path, slug, words, seconds, turns):
        from core import tools

        ws = _make_ws(tmp_path / "ws")
        account = accounts.create(ws, name="New subject")[0]["id"]
        fork = tools.call(ws, "style", {"account": account, "action": "fork", "pack": slug})
        assert fork["ok"] and not fork["references"]
        board = fork["board"]["id"]
        view = tools.call(ws, "style", {"account": account, "action": "show", "board": board})
        targets = view["script_targets"]
        assert targets["duration_s"] == seconds
        assert targets["target_words"] == words
        assert len(targets["beats"]) == turns
        bp = catalog.load_pack(slug)["recipe_blueprint"]
        assert bp["accepted_count"] == 0
        assert len(bp["audio_dna"]["relative_levels_db"]) == 8
        assert [(b["role"], b["start"], b["end"]) for b in targets["beats"]] == [
            (b["role"], b["t0_s"], b["t1_s"]) for b in bp["blueprint"]["beat_map"]
        ]
        assert all(0 <= slot["t_start"] < slot["t_end"] <= seconds for slot in bp["swappable_slots"])

    def test_wordless_action_retimes_its_turns_without_inventing_dialogue(self, tmp_path):
        from core import tools

        ws = _make_ws(tmp_path / "ws")
        account = accounts.create(ws, name="Another action")[0]["id"]
        slug = "ink-and-impact"
        pack = catalog.load_pack(slug)
        bp = pack["recipe_blueprint"]
        assert bp["accepted_count"] == 0
        assert bp["evidence"]["automatic_cuts"]["cut_count"] != len(bp["blueprint"]["beat_map"])
        assert len(bp["audio_dna"]["relative_levels_db"]) == 8
        fork = tools.call(ws, "style", {"account": account, "action": "fork", "pack": slug})
        assert fork["ok"] and not fork["references"]
        args = {"account": account, "board": fork["board"]["id"]}
        view = tools.call(ws, "style", {"action": "show", **args})
        targets = view["script_targets"]
        assert not view["manner"]["captions"]["enabled"]
        assert targets["duration_s"] == 28 and "target_wpm" not in targets
        assert [(b["role"], b["start"], b["end"]) for b in targets["beats"]] == [
            (b["role"], b["t0_s"], b["t1_s"]) for b in bp["blueprint"]["beat_map"]
        ]
        route = tools.call(ws, "plan", {
            "action": "route", **args, "plan": {"mode": "local", "seconds": 14},
        })
        assert route["ok"] and route["video_only_usd"] == 0
        short = route["script_targets"]
        assert "target_words" not in short
        assert [beat["end"] for beat in short["beats"]] == [b["end"] / 2 for b in targets["beats"]]

    def test_only_plain_is_start_style(self):
        starts = [slug for slug in SHIPPED_SLUGS if catalog.load_pack(slug)["style_md"]["start"]]
        assert starts == ["plain"]
        assert data.start_style() == "plain"

    def test_missing_or_unsafe_slug_is_refused_with_allowed_list(self):
        with pytest.raises(Refused) as exc_info:
            catalog.load_pack("does-not-exist")
        err = exc_info.value.errors[0]
        assert err["class"] == "reference"
        assert err["allowed"] == SHIPPED_SLUGS

        with pytest.raises(Refused):
            catalog.load_pack("../plain")

    def test_pack_digest_is_deterministic_and_ignores_dotfiles(self, tmp_path):
        src = catalog.default_root() / "plain"
        copy_dir = tmp_path / "plain"
        shutil.copytree(src, copy_dir)

        d1 = catalog.pack_digest(copy_dir)
        d2 = catalog.pack_digest(copy_dir)
        assert d1 == d2 and len(d1) == 64

        (copy_dir / ".DS_Store").write_bytes(b"junk")
        assert catalog.pack_digest(copy_dir) == d1

        (copy_dir / "INSTRUCTIONS.md").write_text("# Updated\n", encoding="utf-8")
        assert catalog.pack_digest(copy_dir) != d1


class TestForkAndIsolation:
    def test_fork_pack_creates_isolated_board_copies_moodboard_and_sets_default(self, tmp_path):
        cat_root = tmp_path / "catalog"
        shutil.copytree(catalog.default_root(), cat_root)

        # Add a real PNG moodboard image to creator-talking-reel
        hero_bytes = _tiny_png((59, 130, 246))
        existing_mb = [
            p for p in (cat_root / "creator-talking-reel" / "moodboard").iterdir()
            if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
        ]
        (cat_root / "creator-talking-reel" / "moodboard" / "hero.png").write_bytes(hero_bytes)

        ws = _make_ws(tmp_path / "ws")
        acc1, _ = accounts.create(ws, name="Founder Reels", language="en", presenter_mode="real_person")
        acc2, _ = accounts.create(ws, name="Mystery Shorts", language="en", presenter_mode="faceless_narrator")

        res1 = catalog.fork_pack(ws, acc1["id"], "creator-talking-reel", name="Dark Stage v1", packs_root=cat_root)
        res2 = catalog.fork_pack(ws, acc2["id"], "faceless-story", packs_root=cat_root)

        b1, b2 = res1["board"], res2["board"]
        assert b1.startswith("b_") and b2.startswith("b_") and b1 != b2
        assert res1["default_board_set"] is True
        assert accounts.get(ws, acc1["id"])["default_board"] == b1
        assert accounts.get(ws, acc2["id"])["default_board"] == b2

        # Forking a second board into acc1 does NOT overwrite default_board
        res1_second = catalog.fork_pack(ws, acc1["id"], "saas-product-demo", packs_root=cat_root)
        assert res1_second["default_board_set"] is False
        assert accounts.get(ws, acc1["id"])["default_board"] == b1

        # Cross-account isolation
        assert sorted(accounts.board_ids(ws, acc1["id"])) == sorted([b1, res1_second["board"]])
        assert accounts.board_ids(ws, acc2["id"]) == [b2]

        # Validate forked board 1 against core/files.py, core/status.py, and core/frames.py
        ws1 = ws.for_account(acc1["id"])
        board1 = files.board(ws1, b1)
        assert board1["style"] == data.start_style()
        assert board1["name"] == "Dark Stage v1"
        assert len(board1["references"]) == len(existing_mb) + 1
        assert "references/hero.png" in [r["file"] for r in board1["references"]]
        assert (ws1.path("boards", b1, "references", "hero.png")).read_bytes() == hero_bytes

        shown1 = status.view(ws1, b1)
        assert shown1["board"]["state"] == "approved"
        assert shown1["items"][0]["state"] == "approved"
        assert shown1["items"][0]["seen"] == res1["style_seen"]

        ctr_pack = catalog.load_pack("creator-talking-reel", packs_root=cat_root)
        ctr_look = ctr_pack["look"]
        look_colours, look_warn = frames.look(ws1, b1)
        assert look_warn is None
        assert look_colours == {k: ctr_look[k] for k in ("accent", "ink", "paper")}

        # Check lineage.json
        lineage1 = ws1.read_json(catalog.lineage_file(ws1, b1))
        assert lineage1["version"] == 1
        assert lineage1["derived_from"]["pack"] == "creator-talking-reel"
        assert lineage1["derived_from"]["version"] == ctr_pack["version"]
        assert lineage1["customized"] == []

        # Upstream checks before mutation
        up1_before = catalog.check_upstream(ws, acc1["id"], b1, packs_root=cat_root)
        assert up1_before["status"] == "up_to_date"
        up2_before = catalog.check_upstream(ws, acc2["id"], b2, packs_root=cat_root)
        assert up2_before["status"] == "up_to_date"

        # Mutate upstream global Style Pack in cat_root -> forked board MUST stay 100% isolated!
        before_style_md = files.style_file(ws1, b1).read_text(encoding="utf-8")
        before_manner = catalog.manner_file(ws1, b1).read_text(encoding="utf-8")
        before_instr = catalog.instructions_file(ws1, b1).read_text(encoding="utf-8")
        before_lineage = catalog.lineage_file(ws1, b1).read_text(encoding="utf-8")

        upstream_meta_path = cat_root / "creator-talking-reel" / "style.yaml"
        upstream_meta = yaml.safe_load(upstream_meta_path.read_text(encoding="utf-8"))
        upstream_meta["version"] = "9.9.9"
        upstream_meta["look"]["accent"] = "#10b981"
        upstream_meta_path.write_text(yaml.safe_dump(upstream_meta, sort_keys=False), encoding="utf-8")

        # Forked board bytes are completely untouched
        assert files.style_file(ws1, b1).read_text(encoding="utf-8") == before_style_md
        assert catalog.manner_file(ws1, b1).read_text(encoding="utf-8") == before_manner
        assert catalog.instructions_file(ws1, b1).read_text(encoding="utf-8") == before_instr

        # check_upstream detects update without modifying board
        up1_after = catalog.check_upstream(ws, acc1["id"], b1, packs_root=cat_root)
        assert up1_after["status"] == "update_available"
        assert up1_after["derived_from"]["version"] == ctr_pack["version"]
        assert up1_after["upstream"]["version"] == "9.9.9"
        assert up1_after["derived_from"]["sha256"] != up1_after["upstream"]["sha256"]
        assert catalog.lineage_file(ws1, b1).read_text(encoding="utf-8") == before_lineage

        # Deleting upstream pack reports detached
        shutil.rmtree(cat_root / "creator-talking-reel")
        up1_detached = catalog.check_upstream(ws, acc1["id"], b1, packs_root=cat_root)
        assert up1_detached["status"] == "detached"
        assert up1_detached["upstream"] is None

    def test_fork_pack_refuses_unknown_account(self, tmp_path):
        ws = _make_ws(tmp_path / "ws")
        with pytest.raises(Refused):
            catalog.fork_pack(ws, "a_deadbeef", "plain")

    def test_check_upstream_detached_when_board_has_no_lineage_file(self, tmp_path):
        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Manual Brand")
        acc_ws = ws.for_account(acc["id"])
        bid = acc_ws.mint("boards", "b")
        files.save_board(acc_ws, {
            "version": files.BOARD_VERSION,
            "id": bid,
            "name": "Handmade Board",
            "style": data.start_style(),
            "references": [],
            "decisions": [],
            "by": "local",
            "at": "2026-11-26T00:00:00Z",
        })
        assert catalog.check_upstream(ws, acc["id"], bid)["status"] == "detached"


class TestPatchBoard:
    def test_patch_board_merges_manner_validates_style_and_look_and_tracks_lineage(self, tmp_path):
        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="SaaS Channel", presenter_mode="real_person")
        forked = catalog.fork_pack(ws, acc["id"], "saas-product-demo")
        bid = forked["board"]
        acc_ws = ws.for_account(acc["id"])

        # 1. Patch manner (deep merge) + look (hex normalization)
        p1 = catalog.patch_board(
            ws,
            acc["id"],
            bid,
            manner_patch={"pacing": {"cuts_per_minute": 22}, "sound": {"music_energy": "high"}},
            look_patch={"accent": "#10B981", "panel": {"corner": 20}},
            reason="Match brand emerald accent and brisker pacing",
        )
        assert p1["changed"] == ["manner", "look"]
        assert p1["style_state"] == "approved"
        assert p1["customized"] == ["manner", "look"]

        manner_doc = yaml.safe_load(catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8"))
        assert manner_doc["pacing"]["cuts_per_minute"] == 22
        assert manner_doc["pacing"]["pause_max_s"] == 0.22  # preserved by deep merge!
        assert manner_doc["sound"]["music_energy"] == "high"
        assert manner_doc["sound"]["master_lufs"] == -14  # preserved by deep merge!

        look_colours, warn = frames.look(acc_ws, bid)
        assert warn is None
        assert look_colours["accent"] == "#10b981"
        assert look_colours["ink"] == "#0b0f1a"

        # 2. Patch style_parts without explicit approve -> style becomes trackably stale
        p2 = catalog.patch_board(
            ws,
            acc["id"],
            bid,
            style_parts={"Colours": "Deep charcoal navy grounds, crisp porcelain surfaces, and vibrant emerald highlights."},
            reason="Shift palette words to emerald",
        )
        assert p2["changed"] == ["style"]
        assert p2["style_state"] == "stale"
        assert p2["style_seen"] != forked["style_seen"]
        assert status.view(acc_ws, bid)["items"][0]["state"] == "stale"
        assert p2["customized"] == ["manner", "look", "style"]

        # 3. Patch with approve=True records approval fingerprint cleanly
        p3 = catalog.patch_board(
            ws,
            acc["id"],
            bid,
            style_parts={"Finish": "Diffused studio lighting, crisp edges on hardware and cards, balanced calm midtones."},
            instructions="# Custom SaaS Playbook\n\n## Audience & Goal\nProduct updates.\n",
            approve=True,
            reason="Approved updated finish and playbook",
        )
        assert p3["style_state"] == "approved"
        assert status.view(acc_ws, bid)["items"][0]["state"] == "approved"
        assert p3["customized"] == ["manner", "look", "style", "instructions"]
        assert len(p3["lineage"]["patches"]) == 3

    @pytest.mark.parametrize("bad_kwargs", [
        {"style_parts": {"Colours": "Bright #ff00aa neon glow."}},
        {"style_parts": {"Drawn": "Crisp shot --ar 9:16"}},
        {"style_parts": {"Finish": "Match Image 1 closely."}},
        {"style_parts": {"Drawn": "Sharp studio portrait (contrast:1.4)."}},
        {"style_parts": {"UnknownPart": "Some words."}},
        {"style_parts": {"Colours": " ".join(["red"] * 35)}},
        {"look_patch": {"accent": "#fff"}},
        {"look_patch": {"ink": "black"}},
        {"look_patch": {"unknown": "#112233"}},
        {"manner_patch": {"pacing": {"shot_seconds_min": 10.0, "shot_seconds_max": 2.0}}},
        {"manner_patch": {"pacing": {"cuts_per_minute": float("nan")}}},
        {"instructions": "   "},
    ])
    def test_patch_board_refuses_invalid_payloads_atomically(self, tmp_path, bad_kwargs):
        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Strict Brand")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        bid = forked["board"]
        acc_ws = ws.for_account(acc["id"])

        before_style = files.style_file(acc_ws, bid).read_text(encoding="utf-8")
        before_manner = catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8")
        before_look = files.look_file(acc_ws, bid).read_text(encoding="utf-8")

        with pytest.raises(Refused):
            catalog.patch_board(ws, acc["id"], bid, **bad_kwargs)

        assert files.style_file(acc_ws, bid).read_text(encoding="utf-8") == before_style
        assert catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8") == before_manner
        assert files.look_file(acc_ws, bid).read_text(encoding="utf-8") == before_look


class TestDraftPack:
    def test_draft_pack_scaffolds_valid_pack_with_moodboard_and_can_be_forked(self, tmp_path):
        drafts_root = tmp_path / "drafts"
        sample_img = tmp_path / "sample.png"
        sample_img.write_bytes(_tiny_png((220, 80, 40)))

        pack = catalog.draft_pack(
            drafts_root,
            slug="warm-atelier",
            title="Warm Atelier Craft",
            summary="Tactile handmade craft cinematography in warm tungsten light.",
            drawn="Close documentary cinematography of hands working wood, clay, and linen on a sunlit workbench with five fingers.",
            colours="Warm walnut browns, raw linen cream, charcoal shadows, and burnt terracotta highlights.",
            finish="Soft directional window light, shallow cinema lens falloff, rich tactile surface texture, and gentle matte contrast.",
            avoid="Sterile fluorescent lighting, plastic glare, or harsh digital sharpening.",
            channels=["short-vertical", "static-social"],
            look={"accent": "#c2410c", "ink": "#1c1917", "paper": "#faf7f2", "feel": "warm tactile craft"},
            manner={"pacing": {"cuts_per_minute": 15}},
            moodboard_files=[sample_img],
        )

        assert pack["slug"] == "warm-atelier"
        assert pack["style_md"]["start"] is False
        assert pack["moodboard"] == ["moodboard/sample.png"]
        assert pack["look"]["accent"] == "#c2410c"
        assert pack["manner"]["pacing"]["cuts_per_minute"] == 15

        # Reload and fork into an Account board
        reloaded = catalog.load_pack("warm-atelier", packs_root=drafts_root)
        assert reloaded["sha256"] == pack["sha256"]

        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Craft Studio")
        forked = catalog.fork_pack(ws, acc["id"], "warm-atelier", packs_root=drafts_root)
        assert len(forked["references"]) == 1
        assert forked["derived_from"]["pack"] == "warm-atelier"

    @pytest.mark.parametrize("overrides", [
        {"slug": "Bad_Slug"},
        {"slug": "../escape"},
        {"drawn": "Painted frame with #ff0000 highlights."},
        {"colours": "Warm tones --ar 9:16"},
        {"finish": "Copied from Reference 1 directly."},
        {"avoid": "(blur:1.5) everywhere."},
        {"colours": " ".join(["blue"] * 40)},
        {"look": {"accent": "not-a-hex"}},
    ])
    def test_draft_pack_refuses_invalid_input_without_writing_files(self, tmp_path, overrides):
        drafts_root = tmp_path / "drafts"
        valid = dict(
            slug="clean-draft",
            title="Clean Draft",
            summary="A valid summary.",
            drawn="Crisp studio photography of real materials with natural hands.",
            colours="Deep slate, crisp white, and cobalt blue accents.",
            finish="Even soft key light and clean optical depth of field.",
        )
        valid.update(overrides)

        with pytest.raises(Refused):
            catalog.draft_pack(drafts_root, **valid)

        assert not (drafts_root / str(valid["slug"])).exists()


class TestManifestAndSync:
    def test_export_manifest_and_sync_catalog_idempotency_and_updates(self, tmp_path):
        src = tmp_path / "source-catalog"
        dst = tmp_path / "synced-catalog"
        shutil.copytree(catalog.default_root(), src)

        manifest = catalog.export_manifest(src)
        assert manifest["version"] == 1
        assert [p["slug"] for p in manifest["packs"]] == SHIPPED_SLUGS
        assert len(manifest["sha256"]) == 64
        for entry in manifest["packs"]:
            file_names = {f["file"] for f in entry["files"]}
            assert {"style.yaml", "style.md", "manner.yaml", "INSTRUCTIONS.md"}.issubset(file_names)

        # First sync adds all shipped packs
        r1 = catalog.sync_catalog(src, dst)
        assert r1["added"] == SHIPPED_SLUGS
        assert r1["updated"] == []
        assert r1["unchanged"] == []
        assert r1["total"] == len(SHIPPED_SLUGS)

        # Second sync is completely idempotent
        r2 = catalog.sync_catalog(src, dst)
        assert r2["added"] == []
        assert r2["updated"] == []
        assert r2["unchanged"] == SHIPPED_SLUGS

        # Create a workspace & forked board, then update 1 pack in src and re-sync:
        # sync must update only that pack and never touch any user workspace/board!
        ws = _make_ws(tmp_path / "tenant-ws")
        acc, _ = accounts.create(ws, name="Editorial YT")
        forked = catalog.fork_pack(ws, acc["id"], "youtube-editorial", packs_root=dst)
        acc_ws = ws.for_account(acc["id"])
        board_instr_before = catalog.instructions_file(acc_ws, forked["board"]).read_text(encoding="utf-8")

        src_instr = src / "youtube-editorial" / "INSTRUCTIONS.md"
        src_instr.write_text(src_instr.read_text(encoding="utf-8") + "\n- Updated guidance.\n", encoding="utf-8")

        r3 = catalog.sync_catalog(src, dst)
        assert r3["added"] == []
        assert r3["updated"] == ["youtube-editorial"]
        assert r3["unchanged"] == [s for s in SHIPPED_SLUGS if s != "youtube-editorial"]

        # Tenant board stays isolated; check_upstream detects the synced update
        assert catalog.instructions_file(acc_ws, forked["board"]).read_text(encoding="utf-8") == board_instr_before
        assert catalog.check_upstream(ws, acc["id"], forked["board"], packs_root=dst)["status"] == "update_available"

        # Self-sync is a safe no-op
        r_self = catalog.sync_catalog(dst, dst)
        assert r_self["added"] == [] and r_self["updated"] == [] and r_self["unchanged"] == SHIPPED_SLUGS

    def test_seed_style_md_positive_sections_contain_no_typography_or_ui_overlay_terms(self):
        """`style.md` feeds the image/video generator prompt directly, so Drawn/Colours/Finish
        must describe pure photographic/visual craft only (no text, headlines, captions, or UI
        overlays — those live in style.yaml, manner.yaml, and INSTRUCTIONS.md)."""
        banned = (
            "headline", "serif", "sans", "caption", "typography", "chapter", "callout",
            "interface panel", "ui panel", "software card", "cover card", "interface surface",
            "interface card", "hud", "dashboard", "watermark",
        )
        for slug in SHIPPED_SLUGS:
            pack = catalog.load_pack(slug)
            parts = pack["style_md"]["parts"]
            positive = " ".join(parts.get(k, "") for k in ("Drawn", "Colours", "Finish")).lower()
            for term in banned:
                assert term not in positive, f"{slug}/style.md leaks {term!r} into positive image prompt"
            avoid = parts.get("Avoid", "").lower()
            assert "text" in avoid or "words" in avoid, f"{slug}/style.md Avoid must forbid baked-in text"


class TestLookEndFrameSchema:
    @pytest.mark.parametrize("end_frame", ["sheet", "minimal_overlay", "fade_black"])
    def test_draft_load_and_fork_preserve_declarative_look_end_frame(self, tmp_path, end_frame):
        drafts_root = tmp_path / "drafts"
        slug = f"end-frame-{end_frame.replace('_', '-')}"
        pack = catalog.draft_pack(
            drafts_root,
            slug=slug,
            title=f"Pack {end_frame}",
            summary="Visual pack verifying declarative look.end_frame.",
            drawn="Editorial architectural photography of stone terraces and sea light.",
            colours="Warm limestone cream, deep midnight ink, and subtle brass accents.",
            finish="Clean optical lens falloff with calm golden twilight.",
            look={"accent": "#c9a25f", "ink": "#10141c", "paper": "#f7f5f0", "feel": "editorial calm", "end_frame": end_frame},
        )
        assert pack["look"]["end_frame"] == end_frame

        reloaded = catalog.load_pack(slug, packs_root=drafts_root)
        assert reloaded["look"]["end_frame"] == end_frame

        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Editorial Account")
        forked = catalog.fork_pack(ws, acc["id"], slug, packs_root=drafts_root)
        acc_ws = ws.for_account(acc["id"])
        style_doc = data.parse(files.style_file(acc_ws, forked["board"]))
        assert style_doc["graphics"]["end_frame"] == end_frame

    def test_look_end_frame_defaults_to_sheet_and_rejects_invalid_values(self, tmp_path):
        # Shipped packs without explicit look.end_frame default cleanly to "sheet"
        plain_pack = catalog.load_pack("plain")
        assert plain_pack["look"]["end_frame"] == "sheet"

        # Invalid look.end_frame refused in draft_pack
        with pytest.raises(Refused):
            catalog.draft_pack(
                tmp_path / "bad-drafts",
                slug="bad-end-frame",
                title="Bad End Frame",
                summary="Invalid end frame.",
                drawn="Editorial architectural photography of stone terraces and sea light.",
                colours="Warm limestone cream, deep midnight ink, and subtle brass accents.",
                finish="Clean optical lens falloff with calm golden twilight.",
                look={"end_frame": "star_wipe"},
            )

        # patch_board accepts valid look_patch.end_frame and refuses invalid values atomically
        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Patch Account")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        bid = forked["board"]
        acc_ws = ws.for_account(acc["id"])

        patched = catalog.patch_board(ws, acc["id"], bid, look_patch={"end_frame": "fade_black"}, reason="Use fade_black closing")
        assert "look" in patched["changed"]
        assert data.parse(files.style_file(acc_ws, bid))["graphics"]["end_frame"] == "fade_black"

        before_style = files.style_file(acc_ws, bid).read_text(encoding="utf-8")
        with pytest.raises(Refused):
            catalog.patch_board(ws, acc["id"], bid, look_patch={"end_frame": "unknown_mode"})
        assert files.style_file(acc_ws, bid).read_text(encoding="utf-8") == before_style


class TestRealismTierCatalogSupport:
    @pytest.mark.parametrize("tier", ["ugc_raw", "documentary_studio", "editorial_cinema", "none"])
    def test_load_and_fork_pack_support_realism_tier_in_style_yaml_defaults_and_frontmatter(self, tmp_path, tier):
        cat_root = tmp_path / "catalog"
        shutil.copytree(catalog.default_root(), cat_root)

        # Case A: declared only in style.yaml under defaults.realism_tier
        pack_a = cat_root / "plain"
        raw_md_a = (pack_a / "style.md").read_text(encoding="utf-8")
        cleaned_a = [ln for ln in raw_md_a.splitlines(keepends=True) if not ln.startswith("realism_tier:")]
        (pack_a / "style.md").write_text("".join(cleaned_a), encoding="utf-8")
        meta_a = yaml.safe_load((pack_a / "style.yaml").read_text(encoding="utf-8"))
        meta_a["defaults"]["realism_tier"] = tier
        (pack_a / "style.yaml").write_text(yaml.safe_dump(meta_a, sort_keys=False), encoding="utf-8")

        loaded_a = catalog.load_pack("plain", packs_root=cat_root)
        assert loaded_a["defaults"]["realism_tier"] == tier
        assert loaded_a["style_md"]["realism_tier"] == tier

        ws = _make_ws(tmp_path / f"ws-{tier}")
        acc, _ = accounts.create(ws, name=f"Brand {tier}")
        forked_a = catalog.fork_pack(ws, acc["id"], "plain", packs_root=cat_root)
        acc_ws = ws.for_account(acc["id"])
        board_style_a = data.parse(files.style_file(acc_ws, forked_a["board"]))
        assert board_style_a["realism_tier"] == tier

        # Case B: declared only in style.md frontmatter
        pack_b = cat_root / "cinematic-showcase"
        meta_b = yaml.safe_load((pack_b / "style.yaml").read_text(encoding="utf-8"))
        meta_b["defaults"].pop("realism_tier", None)
        (pack_b / "style.yaml").write_text(yaml.safe_dump(meta_b, sort_keys=False), encoding="utf-8")
        raw_md_b = (pack_b / "style.md").read_text(encoding="utf-8")
        cleaned_lines = [ln for ln in raw_md_b.splitlines(keepends=True) if not ln.startswith("realism_tier:")]
        (pack_b / "style.md").write_text(
            "".join(cleaned_lines).replace("medium: photography\n", f"medium: photography\nrealism_tier: {tier}\n", 1),
            encoding="utf-8",
        )
        loaded_b = catalog.load_pack("cinematic-showcase", packs_root=cat_root)
        assert loaded_b["style_md"]["realism_tier"] == tier
        forked_b = catalog.fork_pack(ws, acc["id"], "cinematic-showcase", packs_root=cat_root)
        board_style_b = data.parse(files.style_file(acc_ws, forked_b["board"]))
        assert board_style_b["realism_tier"] == tier

    def test_invalid_realism_tier_in_style_yaml_or_frontmatter_is_refused(self, tmp_path):
        cat_root = tmp_path / "catalog"
        shutil.copytree(catalog.default_root(), cat_root)

        meta_path = cat_root / "plain" / "style.yaml"
        meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        meta["defaults"]["realism_tier"] = "hyper_glossy"
        meta_path.write_text(yaml.safe_dump(meta, sort_keys=False), encoding="utf-8")
        with pytest.raises(Refused):
            catalog.load_pack("plain", packs_root=cat_root)

        cat_root2 = tmp_path / "catalog2"
        shutil.copytree(catalog.default_root(), cat_root2)
        md_path = cat_root2 / "plain" / "style.md"
        cleaned_lines = [ln for ln in md_path.read_text(encoding="utf-8").splitlines(keepends=True) if not ln.startswith("realism_tier:")]
        md_path.write_text(
            "".join(cleaned_lines).replace("medium: photography\n", "medium: photography\nrealism_tier: glossy\n", 1),
            encoding="utf-8",
        )
        with pytest.raises(Refused):
            catalog.load_pack("plain", packs_root=cat_root2)

    def test_draft_pack_persists_optional_realism_tier(self, tmp_path):
        drafts_root = tmp_path / "drafts"
        pack = catalog.draft_pack(
            drafts_root,
            slug="blue-hour-villa",
            title="Blue Hour Villa",
            summary="Quiet twilight hospitality cinematography.",
            drawn="Wide cinema framing from low eye level across limestone terraces.",
            colours="Deep twilight navy, warm sand, and soft amber lamp glow.",
            finish="Motivated blue-hour twilight answered by warm practical lanterns with crisp tactile stonework.",
            realism_tier="editorial_cinema",
        )
        assert pack["defaults"]["realism_tier"] == "editorial_cinema"
        assert pack["style_md"]["realism_tier"] == "editorial_cinema"


class TestMannerSoundPolicySchema:
    @pytest.mark.parametrize("sfx_policy", ["kit_allowed", "minimal", "diegetic_only", "none"])
    @pytest.mark.parametrize("native_audio", ["preserve", "mute"])
    def test_draft_load_and_fork_preserve_manner_sound_policy(self, tmp_path, sfx_policy, native_audio):
        drafts_root = tmp_path / "drafts"
        slug = f"sound-{sfx_policy.replace('_', '-')}-{native_audio}"
        pack = catalog.draft_pack(
            drafts_root,
            slug=slug,
            title=f"Sound {sfx_policy} {native_audio}",
            summary="Pack testing declarative Manner sound policy fields.",
            drawn="Wide architectural framing across stone harbour promenade.",
            colours="Deep twilight navy, warm limestone cream, and muted brass.",
            finish="Motivated twilight lanterns and crisp optical falloff.",
            manner={"sound": {"sfx_policy": sfx_policy, "native_audio": native_audio}},
        )
        assert pack["manner"]["sound"]["sfx_policy"] == sfx_policy
        assert pack["manner"]["sound"]["native_audio"] == native_audio

        reloaded = catalog.load_pack(slug, packs_root=drafts_root)
        assert reloaded["manner"]["sound"]["sfx_policy"] == sfx_policy
        assert reloaded["manner"]["sound"]["native_audio"] == native_audio

        ws = _make_ws(tmp_path / f"ws-{slug}")
        acc, _ = accounts.create(ws, name="Sound Policy Brand")
        forked = catalog.fork_pack(ws, acc["id"], slug, packs_root=drafts_root)
        acc_ws = ws.for_account(acc["id"])
        board_manner = yaml.safe_load(catalog.manner_file(acc_ws, forked["board"]).read_text(encoding="utf-8"))
        assert board_manner["sound"]["sfx_policy"] == sfx_policy
        assert board_manner["sound"]["native_audio"] == native_audio

    def test_sfx_policy_defaults_to_kit_allowed_and_invalid_sound_policy_refused(self, tmp_path):
        # Existing shipped packs omitting sound.sfx_policy default cleanly to kit_allowed
        plain_pack = catalog.load_pack("plain")
        assert plain_pack["manner"]["sound"]["sfx_policy"] == "kit_allowed"

        # Invalid sfx_policy or native_audio refused in draft_pack
        for bad_sound in ({"sfx_policy": "loud_whooshes"}, {"native_audio": "always"}):
            with pytest.raises(Refused):
                catalog.draft_pack(
                    tmp_path / "bad-sound",
                    slug="bad-sound-pack",
                    title="Bad Sound Pack",
                    summary="Invalid sound policy.",
                    drawn="Wide architectural framing across stone harbour promenade.",
                    colours="Deep twilight navy, warm limestone cream, and muted brass.",
                    finish="Motivated twilight lanterns and crisp optical falloff.",
                    manner={"sound": bad_sound},
                )

        # patch_board accepts valid sound policy patches and refuses invalid values atomically
        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Patch Sound Brand")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        bid = forked["board"]
        acc_ws = ws.for_account(acc["id"])

        patched = catalog.patch_board(
            ws,
            acc["id"],
            bid,
            manner_patch={"sound": {"sfx_policy": "diegetic_only", "native_audio": "preserve"}},
            reason="Preserve natural foley and block Kit SFX",
        )
        assert "manner" in patched["changed"]
        manner_doc = yaml.safe_load(catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8"))
        assert manner_doc["sound"]["sfx_policy"] == "diegetic_only"
        assert manner_doc["sound"]["native_audio"] == "preserve"

        before = catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8")
        for bad_sound in ({"sfx_policy": "stock_only"}, {"native_audio": "auto"}):
            with pytest.raises(Refused):
                catalog.patch_board(ws, acc["id"], bid, manner_patch={"sound": bad_sound})
        assert catalog.manner_file(acc_ws, bid).read_text(encoding="utf-8") == before


class TestCinematicShowcasePurificationE2E:
    """Ticket #95 flagship verification: `cinematic-showcase` declarative contract and E2E behavior via `core.tools.call`."""

    def test_cinematic_showcase_declares_purified_v2_grammar_and_dual_playbook_routes(self):
        pack = catalog.load_pack("cinematic-showcase")

        # Declarative grammar, realism tier, captions, end_frame, and sound policy
        assert pack["style_yaml"]["production_grammar"] == "cinematic_film"
        assert pack["defaults"]["production_grammar"] == "cinematic_film"
        assert pack["style_md"]["production_grammar"] == "cinematic_film"
        assert pack["manner"]["production_grammar"] == "cinematic_film"

        assert pack["defaults"]["realism_tier"] == "editorial_cinema"
        assert pack["style_md"]["realism_tier"] == "editorial_cinema"

        assert pack["look"]["captions"]["ground"] == "none"
        assert pack["look"]["captions"]["stress"] in ("none", "accent")
        assert pack["look"]["end_frame"] == "minimal_overlay"

        assert pack["manner"]["sound"]["sfx_policy"] == "diegetic_only"
        assert pack["manner"]["sound"]["native_audio"] == "preserve"

        # style.md positive craft has zero UGC/pore/window-daylight leakage
        style_body = pack["style_md"]["body"].lower()
        for banned in ("pores", "pore", "consumer-camera", "window daylight", "peach fuzz", "handheld"):
            assert banned not in style_body, f"cinematic-showcase/style.md leaked {banned!r}"

        # INSTRUCTIONS.md teaches dual Route A / Route B + honest resolution rules and eliminates legacy biases
        instr = pack["instructions"]
        for expected in (
            "Route A",
            "Route B",
            "720p",
            "1080p",
            "480p",
            "imageRole",
            "audio_mode",
            "minimal_overlay",
            "diegetic_only",
            "native_audio: preserve",
            "1.5–2.5 s",
            "audio_pre_s",
            "audio_post_s",
        ):
            assert expected in instr, f"cinematic-showcase/INSTRUCTIONS.md missing {expected!r}"
        assert "boxed-serif-accent" not in instr
        assert "itinerary-promise" not in instr
        assert "Use Kit SFX only" not in instr
        assert "End on the rising `end_card`" not in instr

    def test_cinematic_showcase_nine_tool_e2e_editorial_cinema_minimal_overlay_bare_captions_and_diegetic_audio(
        self, tmp_path, monkeypatch
    ):
        import json as _json
        import subprocess as _subprocess
        import numpy as _np
        from adapters import audio as audio_adapter, video_engine
        from core import timeline, tools
        from tests import corekit
        from tests.corekit import mp4, png

        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create",
            "name": "Harbor Residences",
            "language": "en",
            "presenter_mode": "footage_only",
            "voice": {"strategy": "none"},
            "auto_approve_under": 1.0,
        })["account"]

        forked = tools.call(ws, "style", {
            "action": "fork",
            "account": acc,
            "pack": "cinematic-showcase",
            "name": "Coastal Twilight",
        })
        assert forked["ok"], forked
        board_id = forked["board"]["id"]
        acc_ws = ws.for_account(acc)

        # Approve a place Cast sheet and a human character Cast sheet via the real v2 style(show)->style(decide) flow
        import hashlib as _hashlib

        for asset_id, kind, name, what, sig in (
            ("harbour", "place", "Harbour Promenade", "limestone waterfront promenade with warm bronze lanterns at blue hour", "arched stone arcade beside calm dark water"),
            ("host", "character", "Luka", "hospitality host in a tailored ivory linen suit and navy pocket square", "composed posture and neatly parted dark hair"),
        ):
            blob = png((40, 60, 90), 64)
            asset_dir = acc_ws.path("boards", board_id, "assets", asset_id)
            asset_dir.mkdir(parents=True, exist_ok=True)
            img_path = asset_dir / "default-r1-a.png"
            img_path.write_bytes(blob)
            rel_file = f"boards/{board_id}/assets/{asset_id}/default-r1-a.png"
            job_id = "j_" + _hashlib.sha256(f"{board_id}:{asset_id}".encode()).hexdigest()[:8]
            acc_ws.write_json(
                acc_ws.path("boards", board_id, "jobs", f"{job_id}.json"),
                {
                    "version": 1,
                    "id": job_id,
                    "scope": f"boards/{board_id}",
                    "item": asset_id,
                    "take": "r1-a",
                    "kind": "image",
                    "key": _hashlib.sha256(job_id.encode()).hexdigest(),
                    "approval": {"estimate": "seed0000", "said": "seed"},
                    "provider": "openclips_api",
                    "model": "openclips-image-pro",
                    "state": "done",
                    "held_usd": 0.2375,
                    "usd": 0.2375,
                    "basis": "list",
                    "prompt": f"seed {asset_id}",
                    "request": {"model": "seedream-5.0-pro"},
                    "leaves": [],
                    "makes": f"boards/{board_id}/assets/{asset_id}/default-r1-a",
                    "handle": {"creative_id": f"cr_{asset_id}"},
                    "files": [{"file": rel_file, "sha256": _hashlib.sha256(blob).hexdigest()}],
                    "error": None,
                    "at": {"reserved": "2026-11-30T00:00:00Z", "done": "2026-11-30T00:00:01Z"},
                },
            )
            asset_rec = {
                "version": files.ASSET_VERSION,
                "id": asset_id,
                "kind": kind,
                "name": name,
                "what": what,
                "signature": sig,
                "real": False,
                "takes": [{"id": "default-r1-a", "of": files.VARIANT, "round": 1, "job": job_id}],
                "by": "local",
                "at": "2026-11-30T00:00:00Z",
            }
            files.save_asset(acc_ws, board_id, asset_rec)
            shown = tools.call(ws, "style", {"action": "show", "account": acc, "board": board_id})
            assert shown["ok"], shown.get("errors")
            item_view = next(it for it in shown["items"] if it["id"] == asset_id)
            dec = tools.call(ws, "style", {
                "action": "decide",
                "account": acc,
                "board": board_id,
                "item": asset_id,
                "decision": "approve",
                "seen": item_view["candidates"][0]["seen"],
                "said": f"approved {asset_id}",
            })
            assert dec["ok"], dec.get("errors")

        # 1. Clean multi-shot Route B cinema plan checks cleanly with editorial_cinema prompt compilation
        cinema_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "open-kf",
                    "job": "image",
                    "model": "openclips-gpt-image",
                    "shape": "9:16",
                    "takes": 2,
                    "pick": True,
                    "assets": ["harbour", "host"],
                    "seen": "Wide twilight arrival along the limestone waterfront as Luka walks past warm glowing lanterns.",
                },
                {
                    "id": "take-1",
                    "job": "video",
                    "model": "openclips-video",
                    "shape": "9:16",
                    "seconds": 14,
                    "resolution": "480p",
                    "frame": "open-kf",
                    "assets": ["harbour", "host"],
                    "audio_mode": "native",
                    "shots": [
                        {
                            "seconds": 5,
                            "scale": "ews",
                            "seen": "Wide glide along the limestone waterfront toward warm lit arches while water gently laps the quay.",
                            "camera": "slow low stabilised forward glide",
                            "lighting": "blue-hour dusk sky answered by warm 2700 K bronze lanterns",
                            "sound": "soft coastal water lapping against stone steps and distant breeze",
                        },
                        {
                            "seconds": 2,
                            "scale": "macro",
                            "seen": "Close tactile insert of warm lantern reflection shimmering across rippled dark water.",
                            "camera": "gentle macro drift",
                            "lighting": "raking amber practical lamplight on water ripples",
                            "sound": "crisp close water lap against limestone edge",
                        },
                        {
                            "seconds": 7,
                            "scale": "ms",
                            "seen": "Luka steps smoothly across the lit stone arcade toward the open terrace horizon.",
                            "camera": "steady medium tracking follow",
                            "lighting": "warm interior arcade lamps meeting deep twilight sea air",
                            "sound": "unhurried footsteps on stone and evening harbour air",
                        },
                    ],
                    "joins": [
                        {"after_shot": 1, "kind": "motivated_cut", "anchor": "golden lantern reflection carrying into water ripples", "sound_bridge": "water lap leads 0.4 s early"},
                        {"after_shot": 2, "kind": "physical_occlusion", "anchor": "stone arch column wiping across frame into terrace", "sound_bridge": "footsteps enter smoothly under water fade"},
                    ],
                },
            ],
            "edit": {
                "captions": [
                    {"text": "Evening arrives quietly.", "start": 0.5, "end": 3.0},
                ],
                "end_card": {
                    "headline": "A quiet harbour to call home",
                    "url": "harbor.example",
                },
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": cinema_plan})
        assert checked["ok"], checked.get("errors")
        warning_codes = {w["code"] for w in checked.get("warnings") or () if isinstance(w, dict)}
        assert not (
            warning_codes
            & {"slideshow_mismatch", "monotonous_screensaver", "sfx_policy_conflict", "end_card_style_conflict", "prompt_budget_exceeded"}
        ), f"Unexpected craft warnings: {checked.get('warnings')}"

        # Verify editorial_cinema prompt compilation has ZERO UGC/pore/daylight leakage even with human Cast
        kf_prompt = checked["prompts"]["open-kf"].lower()
        assert "cinema-camera" in kf_prompt
        for leak in ("enlarged pores", "pores", "peach fuzz", "vellus", "consumer-camera", "neutral daylight white balance", "sensor noise"):
            assert leak not in kf_prompt, f"image prompt leaked {leak!r}"

        vid_prompt = checked["prompts"]["take-1"]
        vid_low = vid_prompt.lower()
        assert "Image 1" in vid_prompt and "Image 2" in vid_prompt
        assert "[0–5s]" in vid_prompt and "[5–7s]" in vid_prompt and "[7–14s]" in vid_prompt
        assert "Join 5s (motivated_cut):" in vid_prompt
        assert "Natural diegetic foley and location ambience" in vid_prompt
        assert "cinema-camera" in vid_low
        for leak in ("pores", "consumer-camera", "window daylight", "peach fuzz"):
            assert leak not in vid_low, f"video prompt leaked {leak!r}"

        # 2. sfx_policy: diegetic_only rejects kind-only stock Kit SFX via core.tools.call
        stock_sfx_plan = copy.deepcopy(cinema_plan)
        stock_sfx_plan["edit"]["audio"] = {"sfx": [{"kind": "whoosh", "at": 0.5}]}
        refused_sfx = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": stock_sfx_plan})
        assert not refused_sfx["ok"]
        assert any(e["class"] == "policy" and "sfx" in e["field"] for e in refused_sfx["errors"])

        # 3. Pre-spend diagnostics catch end_card_style_conflict and slideshow_mismatch on cinematic-showcase
        sheet_plan = copy.deepcopy(cinema_plan)
        sheet_plan["edit"]["end_card"]["sheet"] = True
        sheet_check = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": sheet_plan})
        assert sheet_check["ok"]
        assert any(isinstance(w, dict) and w.get("code") == "end_card_style_conflict" for w in sheet_check["warnings"])

        slideshow_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "s1", "job": "image", "shape": "9:16", "seen": "Terrace one."},
                {"id": "s2", "job": "image", "shape": "9:16", "seen": "Terrace two."},
                {"id": "s3", "job": "image", "shape": "9:16", "seen": "Terrace three."},
            ],
        }
        slide_check = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": slideshow_plan})
        assert slide_check["ok"]
        assert any(isinstance(w, dict) and w.get("code") == "slideshow_mismatch" for w in slide_check["warnings"])

        # 4. Route A render build through core.tools.call verifies minimal_overlay, bare captions, and native_audio inheritance
        inbox = acc_ws.path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        (inbox / "harbour_glide.mp4").write_bytes(mp4(8.0, 1080, 1920))

        renders: list[dict] = []
        probed: list[str] = []

        def fake_ffprobe(args, *, timeout=60):
            if "a:0" in args:   # its sound; the picture is asked for its size and its HDR too
                probed.append(Path(args[-1]).name)
            return _subprocess.CompletedProcess(
                args,
                0,
                stdout=_json.dumps({
                    "streams": [{"codec_type": "audio", "codec_name": "aac", "channels": 2, "sample_rate": "48000", "duration": "8.0"}],
                    "format": {"duration": "8.0"},
                }),
                stderr="",
            )

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                dur = float(args[args.index("-t") + 1]) if "-t" in args else 8.0
                n = max(1, int(round(dur * 48000)))
                pcm = _np.full((n, 2), 0.05, dtype=_np.float32)
                return _subprocess.CompletedProcess(args, 0, stdout=pcm.tobytes(), stderr=b"")
            af = args[args.index("-af") + 1] if "-af" in args else ""
            if "print_format=json" in af:
                payload = _json.dumps({"input_i": "-18.0", "input_tp": "-2.0", "input_lra": "4.5", "input_thresh": "-28.0", "target_offset": "0.0"})
                return _subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return _subprocess.CompletedProcess(args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 4.5 LU\n  Peak: -1.5 dBFS\n")
            import io as _io
            import wave as _wave
            buf = _io.BytesIO()
            with _wave.open(buf, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(b"\x00\x00" * 48000)
            Path(args[-1]).write_bytes(buf.getvalue())
            return _subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            renders.append(tl)
            blob = mp4(8.0, 1080, 1920)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft",
                "version": video_engine.EFFECTCRAFT_VERSION,
                "reason": "test",
                "fallback": False,
                "file": str(out_mp4),
                "bytes": len(blob),
                "duration_s": 8.0,
                "width": 1080,
                "height": 1920,
                "fps": 30.0,
            }

        monkeypatch.setattr(audio_adapter, "_run_ffprobe", fake_ffprobe)
        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)
        monkeypatch.setattr(video_engine, "render_timeline", fake_render)

        route_a_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [{"id": "still-1", "job": "image", "shape": "9:16", "seen": "Harbour dusk mood plate."}],
            "edit": {
                "visuals": [
                    {"id": "v1", "source": "inbox/harbour_glide.mp4", "kind": "video", "start": 0.0, "end": 8.0},
                ],
                "captions": [
                    {"text": "Twilight on the bay.", "start": 0.5, "end": 3.0},
                ],
                "end_card": {
                    "headline": "Quiet coastal living",
                    "url": "harbor.example",
                },
            },
        }
        route_a_check = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": route_a_plan})
        assert route_a_check["ok"], route_a_check.get("errors")
        run_id = route_a_check["run"]["id"]

        built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert built["ok"], built
        assert len(renders) == 1
        tl = renders[0]

        # Inherited minimal_overlay end frame (no rising sheet!)
        assert tl["tracks"]["end_card"]["enabled"] is True
        assert tl["tracks"]["end_card"]["mode"] == "minimal_overlay"
        assert tl["tracks"]["end_card"]["sheet"] is False

        # Inherited bare editorial captions (ground: none)
        assert len(tl["tracks"]["captions"]) == 1
        assert tl["tracks"]["captions"][0]["ground"] == "none"

        # Inherited native_audio: preserve
        assert tl["tracks"]["audio"]["native_audio"]["enabled"] is True
        assert probed == ["harbour_glide.mp4"]
        assert tl["grain"] is False


EXPECTED_UNIVERSAL_MATRIX: dict[str, dict[str, str]] = {
    "one-scene-nine-styles": {
        "production_grammar": "code_animation",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
    "ink-and-impact": {
        "production_grammar": "cinematic_film",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "diegetic_only",
        "native_audio": "preserve",
    },
    "one-photo-worlds": {
        "production_grammar": "explainer_ui",
        "realism_tier": "ugc_raw",
        "captions_ground": "box",
        "end_frame": "minimal_overlay",
        "sfx_policy": "kit_allowed",
        "native_audio": "preserve",
    },
    "prompts-kit": {
        "production_grammar": "code_animation",
        "realism_tier": "none",
        "captions_ground": "box",
        "end_frame": "clean_action_pill",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
    "two-frame-reveal": {
        "production_grammar": "explainer_ui",
        "realism_tier": "none",
        "captions_ground": "outline",
        "end_frame": "minimal_overlay",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "cinematic-showcase": {
        "production_grammar": "cinematic_film",
        "realism_tier": "editorial_cinema",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "diegetic_only",
        "native_audio": "preserve",
    },
    "product-commercial": {
        "production_grammar": "cinematic_film",
        "realism_tier": "editorial_cinema",
        "captions_ground": "none",
        "end_frame": "minimal_subject_aware",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "light-editorial-brand": {
        "production_grammar": "editorial_brand",
        "realism_tier": "editorial_cinema",
        "captions_ground": "none",
        "end_frame": "minimal_subject_aware",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "faceless-story": {
        "production_grammar": "code_animation",
        "realism_tier": "editorial_cinema",
        "captions_ground": "outline",
        "end_frame": "kinetic_poster_close",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "ugc-handheld-phone": {
        "production_grammar": "ugc_authentic",
        "realism_tier": "ugc_raw",
        "captions_ground": "box",
        "end_frame": "minimal_overlay",
        "sfx_policy": "none",
        "native_audio": "preserve",
    },
    "creator-talking-reel": {
        "production_grammar": "explainer_reel",
        "realism_tier": "documentary_studio",
        "captions_ground": "box",
        "end_frame": "clean_action_pill",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "saas-product-demo": {
        "production_grammar": "explainer_ui",
        "realism_tier": "documentary_studio",
        "captions_ground": "box",
        "end_frame": "sheet",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
    "data-news-breakdown": {
        "production_grammar": "explainer_ui",
        "realism_tier": "documentary_studio",
        "captions_ground": "box",
        "end_frame": "kinetic_poster_close",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "podcast-interview-clip": {
        "production_grammar": "talking_clip",
        "realism_tier": "ugc_raw",
        "captions_ground": "outline",
        "end_frame": "minimal_overlay",
        "sfx_policy": "none",
        "native_audio": "preserve",
    },
    "natural-studio-presenter": {
        "production_grammar": "longform_presenter",
        "realism_tier": "documentary_studio",
        "captions_ground": "box",
        "end_frame": "kinetic_poster_close",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "youtube-editorial": {
        "production_grammar": "longform_presenter",
        "realism_tier": "documentary_studio",
        "captions_ground": "box",
        "end_frame": "kinetic_poster_close",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "dark-narrative": {
        "production_grammar": "cinematic_film",
        "realism_tier": "editorial_cinema",
        "captions_ground": "none",
        "end_frame": "fade_black",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "architectural-cutaway": {
        "production_grammar": "editorial_brand",
        "realism_tier": "editorial_cinema",
        "captions_ground": "none",
        "end_frame": "minimal_subject_aware",
        "sfx_policy": "minimal",
        "native_audio": "preserve",
    },
    "self-assembly-reel": {
        "production_grammar": "cinematic_film",
        "realism_tier": "documentary_studio",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "lecture-explainer": {
        "production_grammar": "explainer_reel",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "minimal",
        "native_audio": "mute",
    },
    "scale-diagram-explainer": {
        "production_grammar": "code_animation",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
    "launch-film": {
        "production_grammar": "code_animation",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
    "property-tour": {
        "production_grammar": "ugc_authentic",
        "realism_tier": "ugc_raw",
        "captions_ground": "box",
        "end_frame": "minimal_overlay",
        "sfx_policy": "none",
        "native_audio": "mute",
    },
    "ui-morph-reel": {
        "production_grammar": "code_animation",
        "realism_tier": "none",
        "captions_ground": "none",
        "end_frame": "minimal_overlay",
        "sfx_policy": "kit_allowed",
        "native_audio": "mute",
    },
}

FOOTAGE_ORIENTED_SLUGS = (
    "cinematic-showcase",
    "product-commercial",
    "light-editorial-brand",
    "faceless-story",
    "ugc-handheld-phone",
    "podcast-interview-clip",
)


class TestCatalogProductionGrammarMatrix:
    """Ticket #96: Declarative production grammar, realism_tier, visual/sound policy matrix, and dual
    Route A / Route B Playbook contracts across all universal Style Packs plus `plain` baseline."""

    def test_universal_matrix_covers_every_shipped_non_plain_style_pack(self):
        universal_shipped = sorted(slug for slug in SHIPPED_SLUGS if slug != "plain")
        assert universal_shipped == sorted(EXPECTED_UNIVERSAL_MATRIX)
        assert len(universal_shipped) == 24

    def test_plain_baseline_keeps_start_true_and_declares_editorial_cinema_realism_tier(self):
        pack = catalog.load_pack("plain")
        assert pack["style_md"]["start"] is True
        assert data.start_style() == "plain"
        assert pack["style_md"]["realism_tier"] == "editorial_cinema"
        assert pack["defaults"]["realism_tier"] == "editorial_cinema"
        assert pack["look"]["end_frame"] == "sheet"
        assert pack["manner"]["sound"]["sfx_policy"] == "kit_allowed"

        raw_yaml = yaml.safe_load((catalog.default_root() / "plain" / "style.yaml").read_text(encoding="utf-8"))
        raw_md = data.parse(catalog.default_root() / "plain" / "style.md")
        assert raw_yaml["defaults"]["realism_tier"] == "editorial_cinema"
        assert raw_md["realism_tier"] == "editorial_cinema"
        assert raw_md["start"] is True

    @pytest.mark.parametrize("slug", sorted(EXPECTED_UNIVERSAL_MATRIX))
    def test_each_universal_style_pack_matches_declarative_matrix_and_valid_enums(self, slug):
        expected = EXPECTED_UNIVERSAL_MATRIX[slug]
        pack = catalog.load_pack(slug)
        pack_dir = catalog.default_root() / slug

        # Raw files must explicitly declare every matrix field (not merely rely on defaults)
        raw_style_yaml = yaml.safe_load((pack_dir / "style.yaml").read_text(encoding="utf-8"))
        raw_manner_yaml = yaml.safe_load((pack_dir / "manner.yaml").read_text(encoding="utf-8"))
        raw_style_md = data.parse(pack_dir / "style.md")

        grammar = expected["production_grammar"]
        tier = expected["realism_tier"]
        cap_ground = expected["captions_ground"]
        end_frame = expected["end_frame"]
        sfx_policy = expected["sfx_policy"]
        native_audio = expected["native_audio"]

        assert grammar in catalog.PRODUCTION_GRAMMARS
        assert tier in prompt.REALISM_TIERS
        assert cap_ground in ("box", "outline", "none")
        assert end_frame in catalog.END_FRAME_MODES
        assert sfx_policy in catalog.SFX_POLICIES
        assert native_audio in catalog.NATIVE_AUDIO_POLICIES

        # Exact match across style.yaml, style.md, manner.yaml, and loaded pack view
        assert raw_style_yaml.get("production_grammar") == grammar
        assert raw_style_yaml["defaults"].get("production_grammar") == grammar
        assert raw_style_md.get("production_grammar") == grammar
        assert raw_manner_yaml.get("production_grammar") == grammar
        assert pack["style_yaml"]["production_grammar"] == grammar
        assert pack["defaults"]["production_grammar"] == grammar
        assert pack["style_md"]["production_grammar"] == grammar
        assert pack["manner"]["production_grammar"] == grammar

        assert raw_style_yaml["defaults"].get("realism_tier") == tier
        assert raw_style_md.get("realism_tier") == tier
        assert pack["defaults"]["realism_tier"] == tier
        assert pack["style_md"]["realism_tier"] == tier

        assert raw_style_yaml["look"]["captions"]["ground"] == cap_ground
        assert pack["look"]["captions"]["ground"] == cap_ground
        assert raw_style_yaml["look"].get("end_frame") == end_frame
        assert pack["look"]["end_frame"] == end_frame

        assert raw_manner_yaml["sound"].get("sfx_policy") == sfx_policy
        assert raw_manner_yaml["sound"].get("native_audio") == native_audio
        assert pack["manner"]["sound"]["sfx_policy"] == sfx_policy
        assert pack["manner"]["sound"]["native_audio"] == native_audio
        assert pack["style_md"]["start"] is False

    @pytest.mark.parametrize("slug", sorted(EXPECTED_UNIVERSAL_MATRIX))
    def test_zero_contradictory_style_manner_or_playbook_settings(self, slug):
        import re as _re

        pack = catalog.load_pack(slug)
        cap = pack["look"]["captions"]
        manner_cap = pack["manner"]["captions"]
        manner_cap_style = manner_cap["style"].lower()
        end_frame = pack["look"]["end_frame"]
        sfx_policy = pack["manner"]["sound"]["sfx_policy"]
        tier = pack["defaults"]["realism_tier"]
        instr = pack["instructions"]
        low = instr.lower()

        # 1. Style/Manner caption alignment
        assert cap["words"] == manner_cap["words_per_block"], f"{slug}: caption word-count mismatch"
        if cap["ground"] == "none":
            assert cap["stress"] in ("none", "accent"), f"{slug}: ground=none must not use chip stress"
            assert "boxed" not in manner_cap_style and "outline" not in manner_cap_style
        elif cap["ground"] == "outline":
            assert "boxed" not in manner_cap_style and "bare" not in manner_cap_style
        elif cap["ground"] == "box":
            assert "bare" not in manner_cap_style and "outline" not in manner_cap_style

        # 2. editorial_cinema style.md body has zero UGC/pore/consumer-camera leakage
        if tier == "editorial_cinema":
            body_low = pack["style_md"]["body"].lower()
            for leaked in ("pores", "pore", "consumer-camera", "window daylight", "peach fuzz", "vellus", "handheld"):
                assert leaked not in body_low, f"{slug}/style.md (editorial_cinema) leaked {leaked!r}"

        # 3. Playbook never contradicts declared end_frame, sfx_policy, or captions.ground
        if end_frame != "sheet":
            for bad_pat in (r"end on the rising", r"rising `end_card`", r"rising end sheet", r"final sheet rising"):
                assert not _re.search(bad_pat, low), f"{slug}/INSTRUCTIONS.md contradicts end_frame={end_frame} ({bad_pat})"
        if sfx_policy in ("none", "diegetic_only"):
            for bad_pat in (r"use kit sfx", r"use kit sounds"):
                assert not _re.search(bad_pat, low), f"{slug}/INSTRUCTIONS.md contradicts sfx_policy={sfx_policy} ({bad_pat})"
        if cap["ground"] == "none":
            for bad_pat in (r"three-word boxed captions", r"four-word boxed captions", r"each block is boxed", r"with boxed captions"):
                assert not _re.search(bad_pat, low), f"{slug}/INSTRUCTIONS.md contradicts captions.ground=none ({bad_pat})"

        # 4. Canonical GLOSSARY vocabulary & retired veo-3.1 prohibition
        for avoided in (
            "edit profile", "pacing preset", "visual preset", "prompt hack",
            "avatar mode", "lipsync clip", "talking-head render", "skill kit",
        ):
            assert avoided not in low, f"{slug}/INSTRUCTIONS.md uses avoided Glossary term {avoided!r}"
        for line in instr.splitlines():
            if "veo-3.1" in line.lower():
                assert "never" in line.lower(), f"{slug}/INSTRUCTIONS.md mentions retired veo-3.1 outside prohibition"

    @pytest.mark.parametrize("slug", sorted(EXPECTED_UNIVERSAL_MATRIX))
    def test_universal_playbooks_document_dual_route_a_route_b_and_draft_to_master(self, slug):
        pack = catalog.load_pack(slug)
        instr = pack["instructions"]
        for required in ("Route A", "Route B", "480p", "1080p", "imageRole", "packs/guides/direct.md"):
            assert required in instr, f"{slug}/INSTRUCTIONS.md missing {required!r}"
        if slug in FOOTAGE_ORIENTED_SLUGS:
            assert "audio_pre_s" in instr and "audio_post_s" in instr, f"{slug}/INSTRUCTIONS.md missing J/L overlap fields"
            assert "native_audio: preserve" in instr, f"{slug}/INSTRUCTIONS.md missing native_audio: preserve"

    def test_forked_upgraded_style_packs_enforce_runtime_policies_and_compile_expected_timelines(self, tmp_path):
        from core import timeline, tools
        from tests import corekit

        ws = corekit.stage(tmp_path / "ws")

        # 1. `product-commercial`: cinematic_film + minimal_overlay + bare captions + minimal SFX + preserve native audio
        acc_pc = tools.call(ws, "account", {"action": "create", "name": "Tabletop Goods", "language": "en", "presenter_mode": "footage_only"})["account"]
        b_pc = tools.call(ws, "style", {"action": "fork", "account": acc_pc, "pack": "product-commercial"})["board"]["id"]
        slide_pc = tools.call(ws, "plan", {
            "action": "check",
            "account": acc_pc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": b_pc, "sizes": ["instagram/reel"],
                "items": [
                    {"id": "p1", "job": "image", "shape": "9:16", "seen": "Amber bottle on matte block."},
                    {"id": "p2", "job": "image", "shape": "9:16", "seen": "Cap texture macro."},
                    {"id": "p3", "job": "image", "shape": "9:16", "seen": "Hero sweep."},
                ],
                "edit": {"end_card": {"sheet": True, "headline": "Built for daily ritual", "url": "goods.example"}},
            },
        })
        assert slide_pc["ok"]
        pc_codes = {w["code"] for w in slide_pc["warnings"] if isinstance(w, dict)}
        assert {"slideshow_mismatch", "end_card_style_conflict"} <= pc_codes

        # 2. `ugc-handheld-phone` & `podcast-interview-clip`: sfx_policy=none refuses kind-only Kit SFX
        for slug in ("ugc-handheld-phone", "podcast-interview-clip"):
            acc_id = tools.call(ws, "account", {"action": "create", "name": f"Acct {slug}", "language": "en"})["account"]
            b_id = tools.call(ws, "style", {"action": "fork", "account": acc_id, "pack": slug})["board"]["id"]
            refused = tools.call(ws, "plan", {
                "action": "check",
                "account": acc_id,
                "plan": {
                    "version": 1, "kind": "video", "format": "short-edit", "board": b_id, "sizes": ["instagram/reel"],
                    "items": [{"id": "c1", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p",
                               "shots": [{"seconds": 5, "seen": "Hands open box on kitchen counter."}]}],
                    "edit": {"audio": {"sfx": [{"kind": "whoosh", "at": 1.0}]}},
                },
            })
            assert not refused["ok"]
            assert any(e["class"] == "policy" and "sfx" in e["field"] for e in refused["errors"])

        # 3. `faceless-story`: compiles fade_black end_frame, outline captions, and preserved native_audio
        acc_fs = tools.call(ws, "account", {"action": "create", "name": "Night Tales", "language": "en", "presenter_mode": "faceless_narrator"})["account"]
        b_fs = tools.call(ws, "style", {"action": "fork", "account": acc_fs, "pack": "faceless-story"})["board"]["id"]
        fs_ws = ws.for_account(acc_fs)
        tl_fs = timeline.compile_timeline(
            fs_ws,
            "r_fs00001",
            plan={
                "version": 1, "kind": "video", "format": "short-edit", "board": b_fs, "sizes": ["instagram/reel"],
                "items": [{"id": "c1", "job": "video", "shape": "9:16", "seconds": 6, "shots": [{"seconds": 6, "seen": "Misty alley lantern."}]}],
                "edit": {
                    "visuals": [{"id": "c1", "start": 0.0, "end": 6.0}],
                    "captions": [{"text": "In the dark", "start": 0.5, "end": 2.5}],
                    "end_card": {"headline": "The door stayed shut", "url": "tales.example"},
                },
            },
            manifest_rows={"c1": {"id": "m1", "item": "c1", "job": "video", "file": "raw/c1.mp4", "seconds": 6.0}},
            account=accounts.get(ws, acc_fs),
            size_record=frames.size("instagram/reel"),
        )
        assert tl_fs["tracks"]["end_card"]["mode"] == "kinetic_poster_close"
        assert tl_fs["tracks"]["captions"][0]["ground"] == "outline"
        assert tl_fs["tracks"]["audio"]["native_audio"]["enabled"] is True

        # 4. `saas-product-demo`: compiles sheet end_frame, boxed captions, Kit SFX allowed, native_audio muted
        acc_sd = tools.call(ws, "account", {"action": "create", "name": "Cloud Flow", "language": "en"})["account"]
        b_sd = tools.call(ws, "style", {"action": "fork", "account": acc_sd, "pack": "saas-product-demo"})["board"]["id"]
        sd_ws = ws.for_account(acc_sd)
        tl_sd = timeline.compile_timeline(
            sd_ws,
            "r_sd00001",
            plan={
                "version": 1, "kind": "video", "format": "short-edit", "board": b_sd, "sizes": ["instagram/reel"],
                "items": [{"id": "c1", "job": "video", "shape": "9:16", "seconds": 5, "shots": [{"seconds": 5, "seen": "Desk close-up."}]}],
                "edit": {
                    "visuals": [{"id": "c1", "start": 0.0, "end": 5.0}],
                    "captions": [{"text": "One click done", "start": 0.5, "end": 2.5}],
                    "audio": {"sfx": [{"kind": "click", "at": 1.2}]},
                    "end_card": {"headline": "Try free today", "cta": "Start now", "url": "flow.example"},
                },
            },
            manifest_rows={"c1": {"id": "m1", "item": "c1", "job": "video", "file": "raw/c1.mp4", "seconds": 5.0}},
            account=accounts.get(ws, acc_sd),
            size_record=frames.size("instagram/reel"),
        )
        assert tl_sd["tracks"]["end_card"]["mode"] == "sheet"
        assert tl_sd["tracks"]["captions"][0]["ground"] == "box"
        assert tl_sd["tracks"]["audio"]["sfx"][0]["kit_sound"] == "click-1"
        assert "native_audio" not in tl_sd["tracks"]["audio"]




