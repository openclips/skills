"""Offline unit and 9-tool integration tests for Track D (#115):
- Gate people/skin/hair/lip realism cues to shots involving a person/Cast figure, and
  support `mood: true` / `omit_drawn: true` shots omitting place-framing `Drawn` sentences.
- Isolate neutral-ground Cast turnaround sheets (`prop`, `branded-prop`, `neutral_ground`)
  from Style set/paper-sweep/colour-block leakage while keeping lens, light, and material cues.
- Scale-aware `Drawn` line selection (`[ms, selfie]` vs `[cu, macro, hands]`) in
  `core/prompt.py` and `packs/styles/ugc-handheld-phone/style.md`.
- Plain unbranded background appliances in `packs/sheets/place.md` and graceful
  non-blocking `prompt.check_unexpected_lettering` helper.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from core import accounts, catalog, data, files, prompt, style as style_mod, tools
from tests import corekit
from tests.corekit import png


def _approve_cast_asset(ws, board_id: str, asset_id: str, *, kind: str, name: str, what: str, signature: str) -> None:
    asset_dir = ws.path("boards", board_id, "assets", asset_id)
    asset_dir.mkdir(parents=True, exist_ok=True)
    img_bytes = png((140, 130, 120), 64)
    (asset_dir / "default-r1-a.png").write_bytes(img_bytes)
    rel_file = f"boards/{board_id}/assets/{asset_id}/default-r1-a.png"
    job_id = "j_" + hashlib.sha256(f"{board_id}:{asset_id}".encode()).hexdigest()[:8]
    ws.write_json(
        ws.path("boards", board_id, "jobs", f"{job_id}.json"),
        {
            "version": 1,
            "id": job_id,
            "scope": f"boards/{board_id}",
            "item": asset_id,
            "take": "r1-a",
            "kind": "image",
            "key": hashlib.sha256(job_id.encode()).hexdigest(),
            "approval": {"estimate": "seed0000", "said": "seed"},
            "provider": "openclips_api",
            "model": "openclips-gpt-image-sunburst",
            "state": "done",
            "held_usd": 0.575,
            "usd": 0.575,
            "basis": "list",
            "prompt": "seed test sheet",
            "request": {"model": "gpt-image-2.6-sunburst"},
            "leaves": [],
            "makes": f"boards/{board_id}/assets/{asset_id}/default-r1-a",
            "handle": {"creative_id": "cr_seed"},
            "files": [{"file": rel_file, "sha256": hashlib.sha256(img_bytes).hexdigest()}],
            "error": None,
            "at": {"reserved": "2026-12-06T00:00:00Z", "done": "2026-12-06T00:00:01Z"},
        },
    )
    asset_doc = {
        "version": files.ASSET_VERSION,
        "id": asset_id,
        "kind": kind,
        "name": name,
        "what": what,
        "signature": signature,
        **({"real": False} if kind == "character" else {}),
        "takes": [{"id": "default-r1-a", "of": files.VARIANT, "round": 1, "job": job_id}],
        "by": "local",
        "at": "2026-12-06T00:00:00Z",
    }
    ws.write_json(asset_dir / "asset.json", asset_doc)
    shown = tools.call(ws, "style", {"action": "show", "board": board_id})
    assert shown["ok"], shown.get("errors")
    item = next(it for it in shown["items"] if it["id"] == asset_id)
    dec = tools.call(ws, "style", {
        "action": "decide",
        "board": board_id,
        "item": asset_id,
        "decision": "approve",
        "seen": item["candidates"][0]["seen"],
        "said": "approved for prompt isolation tests",
    })
    assert dec["ok"], dec.get("errors")


# ---------------------------------------------------------------------------
# 1. Gate people realism cues & support `mood: true` / `omit_drawn: true`
# ---------------------------------------------------------------------------


class TestImp008PeopleRealismGatingAndMoodShots:
    @pytest.mark.parametrize(
        "non_human_shows",
        [
            "Open turquoise bay water ripples gently under evening light.",
            "Sunlight drifts across limestone quay steps above calm harbour water.",
            "A matte stoneware mug sits on an oak tabletop beside rising steam.",
            "Cold condensation beads on a frosted glass bottle at eye level.",
            "Hands pour electrolyte powder into a tall glass of ice water.",
        ],
    )
    def test_non_human_shots_receive_zero_people_skin_hair_or_lip_realism_cues(self, non_human_shows: str):
        img_needs = data.model("openclips-image-pro")["prompt"]
        vid_needs = data.model("openclips-video")["prompt"]
        style = (
            "## Drawn\nCandid 35mm location photography with honest depth.\n\n"
            "## Colours\nBalanced natural colours and warm stone.\n\n"
            "## Finish\nMotivated side daylight with clean optical falloff.\n\n"
            "## Avoid\nBaked-in text, logos, watermarks.\n"
        )

        img_out = prompt.build(
            shows=non_human_shows,
            style=style,
            needs=img_needs,
            meta={"medium": "photography", "realism_tier": "ugc_raw"},
        )
        clip_shows = prompt.clip(
            [{"seconds": 4, "seen": non_human_shows, "camera": "locked tripod"}],
            [],
            needs=vid_needs,
            has_people=True,  # even if caller passes True without a person/asset, non-human shot stays clean
        )
        vid_out = prompt.build(
            shows=clip_shows,
            style=style,
            needs=vid_needs,
            meta={"medium": "photography", "realism_tier": "ugc_raw"},
        )

        banned_people_cues = (
            "enlarged pores",
            "skin pores",
            "visible natural pores",
            "peach fuzz",
            "vellus hair",
            "chapped",
            "limbal ring",
            "eyebrows",
            "flyaway hairs",
            "organic hair strands",
            "opening breath",
            "facial muscle",
            "medium close-up",
        )
        for compiled in (img_out.lower(), vid_out.lower()):
            for cue in banned_people_cues:
                assert cue not in compiled, f"Non-human shot {non_human_shows!r} leaked {cue!r}:\n{compiled}"

    def test_shots_with_person_or_human_cast_sheet_keep_realism_cues(self):
        img_needs = data.model("openclips-image-pro")["prompt"]
        style = (
            "## Drawn\nCandid 35mm documentary photography.\n\n"
            "## Colours\nBalanced natural colours.\n\n"
            "## Finish\nWindow daylight from camera-left.\n"
        )

        # Named presenter in prose
        by_prose = prompt.build(
            shows="A presenter speaks directly into the camera beside a sunlit window.",
            style=style,
            needs=img_needs,
            meta={"medium": "photography", "realism_tier": "ugc_raw"},
        )
        assert "enlarged pores" in by_prose.lower()
        assert "peach fuzz" in by_prose.lower()

        # Bound human Cast sheet even when `shows` uses terse blocking
        by_sheet = prompt.build(
            shows="Standing calmly beside the stone archway.",
            style=style,
            needs=img_needs,
            pictures=[{"role": "sheet", "name": "Elena", "people": True, "shows": "shows Elena across three neutral-grey views"}],
            meta={"medium": "photography", "realism_tier": "documentary_studio"},
        )
        assert "visible natural pores" in by_sheet.lower()

    def test_mood_and_omit_drawn_drop_place_framing_drawn_sentences_while_keeping_colours_finish_and_avoid(self, tmp_path: Path):
        pack = catalog.load_pack("cinematic-showcase")
        style_body = pack["style_md"]["body"]
        style_meta = {k: v for k, v in pack["style_md"].items() if k != "body"}
        vid_needs = data.model("openclips-kling")["prompt"]

        # 1. Direct `mood=True` and `omit_drawn=True` on `prompt.build`
        for kwargs in ({"mood": True}, {"omit_drawn": True}):
            built = prompt.build(
                shows="Open coastal bay water shimmers gently in twilight breeze.",
                style=style_body,
                needs=vid_needs,
                meta=style_meta,
                **kwargs,
            )
            assert "Horizons stay level and architectural verticals true" not in built
            assert "Wide frames use leading lines" not in built
            assert pack["style_md"]["parts"]["Colours"] in built
            assert pack["style_md"]["parts"]["Finish"] in built
            assert "Exclude:" in built
            assert "cinema-camera live-action motion" not in built.lower(), "water mood shot omits human gait/proportions cue"

        # 2. Shot-level `mood: True` / `omit_drawn: True` propagated through `prompt.clip` -> `prompt.build`
        for shot_flag in ({"mood": True}, {"omit_drawn": True}):
            clip_text = prompt.clip(
                [{"seconds": 5, "seen": "Open bay water ripples softly.", "camera": "slow drift", **shot_flag}],
                [],
                needs=vid_needs,
                audio_mode="native",
            )
            assert "mood" not in clip_text.lower() and "omit_drawn" not in clip_text.lower()
            compiled = prompt.build(shows=clip_text, style=style_body, needs=vid_needs, meta=style_meta)
            assert "Horizons stay level" not in compiled
            assert pack["style_md"]["parts"]["Colours"] in compiled
            assert pack["style_md"]["parts"]["Finish"] in compiled
            assert "Exclude:" in compiled

        # 3. 9-tool `plan(check)` water mood clip (`scale: "mood"`, no assets) omits Drawn & people cues
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Harbor Resort", "language": "en", "presenter_mode": "footage_only",
        })["account"]
        board_id = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "cinematic-showcase"})["board"]["id"]
        checked = tools.call(ws, "plan", {
            "action": "check",
            "account": acc,
            "plan": {
                "version": 1,
                "kind": "video",
                "format": "short-edit",
                "board": board_id,
                "sizes": ["instagram/reel"],
                "items": [
                    {
                        "id": "water-mood",
                        "job": "video",
                        "model": "openclips-kling",
                        "shape": "9:16",
                        "seconds": 5,
                        "resolution": "1080p",
                        "audio_mode": "native",
                        "shots": [{"seconds": 5, "scale": "mood", "seen": "Open bay water ripples gently at blue hour."}],
                    },
                ],
            },
        })
        assert checked["ok"], checked["errors"]
        water_prompt = checked["prompts"]["water-mood"]
        assert "Horizons stay level" not in water_prompt
        assert pack["style_md"]["parts"]["Colours"] in water_prompt
        assert pack["style_md"]["parts"]["Finish"] in water_prompt
        assert "Exclude:" in water_prompt
        for leaked in ("pores", "lips", "human proportions", "gait"):
            assert leaked not in water_prompt.lower()


# ---------------------------------------------------------------------------
# 2. Neutral-ground sheet isolation from Style set/colour leakage
# ---------------------------------------------------------------------------


class TestImp029NeutralGroundPropSheetIsolation:
    def test_prop_and_branded_prop_sheets_on_product_commercial_omit_colour_blocked_paper_set(self, tmp_path: Path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Kova Goods", "language": "en", "presenter_mode": "footage_only",
        })["account"]
        board_id = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "product-commercial"})["board"]["id"]

        for asset_id, kind, name, what, sig in (
            ("kova-kettle", "prop", "Matte Black Gooseneck Kettle", "matte black electric pour-over kettle", "slender curved gooseneck spout and counterbalance handle"),
            ("brand-kettle", "branded-prop", "Kova Pour-Over Pro", "matte black electric pour-over kettle with base dial", "precision gooseneck spout and subtle base screen"),
        ):
            res = tools.call(ws, "cast", {
                "action": "draw",
                "account": acc,
                "board": board_id,
                "asset": asset_id,
                "kind": kind,
                "name": name,
                "what": what,
                "signature": sig,
            })
            assert res["ok"], res["errors"]
            p = res["prompt"]
            low = p.lower()

            # Neutral light-grey turnaround ground stands uncontested
            assert "one plain neutral light-grey ground" in low

            # Style colour-blocked paper sweeps, matte blocks, and hands are stripped out
            for leaked in (
                "seamless paper sweeps",
                "overlapping coloured sheets",
                "matte block",
                "form the set",
                "two saturated solid paper colours",
                "echoing the subject's colour",
                "across the paper",
                "paper fibre",
                "warm grey grounds",
                "real hands enter",
                "natural hand texture",
            ):
                assert leaked not in low, f"{kind} prompt leaked {leaked!r}:\n{p}"

            # Optical lens, 5500K side key light, and glass/metal material cues stay intact
            assert "5500 kelvin" in low
            assert "glass refraction" in low and "brushed metal" in low
            assert "Exclude:" in p

    def test_explicit_neutral_ground_flag_isolates_even_custom_non_camera_set_styles(self):
        custom_set_style = (
            "## Drawn\nSeamless paper sweeps and rust-and-blue colour-blocked blocks form the studio set.\n\n"
            "## Colours\nRust terracotta paper sweep against dusty blue backdrop sheets.\n\n"
            "## Finish\nCrisp side studio light at 5500K.\n\n"
            "## Avoid\nWatermarks, extra stickers.\n"
        )
        out = prompt.build(
            shows="Five-view turnaround on a plain neutral light-grey ground.",
            style=custom_set_style,
            needs={"avoid": "Exclude: {avoid}"},
            neutral_ground=True,
        )
        assert "plain neutral light-grey ground" in out
        assert "rust" not in out.lower()
        assert "dusty blue" not in out.lower()
        assert "paper sweeps" not in out.lower()
        assert "Exclude: Watermarks, extra stickers." in out


# ---------------------------------------------------------------------------
# 3. Scale-aware `Drawn` line selection (`ugc-handheld-phone`)
# ---------------------------------------------------------------------------


class TestImp049ScaleAwareDrawnSelection:
    def test_ugc_handheld_phone_style_pack_validates_cleanly_with_zero_warnings(self):
        pack = catalog.load_pack("ugc-handheld-phone")
        body = pack["style_md"]["body"]
        assert style_mod.check(body, needs=prompt.LOOK) == []
        assert style_mod.names(body) == []

    @pytest.mark.parametrize("close_scale", ["cu", "macro", "hands"])
    def test_ugc_handheld_phone_hands_and_closeup_shots_omit_selfie_face_framing(self, tmp_path: Path, close_scale: str):
        ws = corekit.stage(tmp_path / f"ws-{close_scale}")
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Electrolyte Co", "language": "en", "presenter_mode": "virtual_figure",
        })["account"]
        board_id = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
        acc_ws = ws.for_account(acc)

        _approve_cast_asset(
            acc_ws, board_id, "creator", kind="character", name="Nina",
            what="29-year-old runner in a heather grey zip hoodie", signature="ponytail and silver watch",
        )
        _approve_cast_asset(
            acc_ws, board_id, "sachet", kind="branded-prop", name="Electrolyte Stick",
            what="matte citrus electrolyte drink packet", signature="bold white sans label",
        )

        checked = tools.call(ws, "plan", {
            "action": "check",
            "account": acc,
            "plan": {
                "version": 1,
                "kind": "video",
                "format": "short-edit",
                "board": board_id,
                "sizes": ["instagram/reel"],
                "items": [
                    {
                        "id": "kf-mix",
                        "job": "image",
                        "shape": "9:16",
                        "assets": ["sachet"],
                        "takes": 2,
                        "pick": True,
                        "seen": "Real hands tear open Electrolyte Stick and pour powder into a tall glass of water on a kitchen counter.",
                    },
                    {
                        "id": "take-mix",
                        "job": "video",
                        "model": "openclips-video",
                        "shape": "9:16",
                        "seconds": 5,
                        "resolution": "1080p",
                        "frame": "kf-mix",
                        "assets": ["creator", "sachet"],  # even with creator bound, explicit close/hands scale suppresses selfie framing
                        "audio_mode": "native",
                        "shots": [
                            {
                                "seconds": 5,
                                "scale": close_scale,
                                "seen": "Hands stir the fizzing glass of water beside Electrolyte Stick on the counter.",
                                "camera": "handheld high angle",
                            },
                        ],
                    },
                    {
                        "id": "take-selfie",
                        "job": "video",
                        "model": "openclips-video",
                        "shape": "9:16",
                        "seconds": 5,
                        "resolution": "1080p",
                        "assets": ["creator", "sachet"],
                        "says": "One packet in cold water and I am ready to run.",
                        "shots": [
                            {
                                "seconds": 5,
                                "scale": "ms",
                                "seen": "Nina holds Electrolyte Stick up to the camera in her bright kitchen.",
                                "camera": "handheld arm's length",
                            },
                        ],
                    },
                ],
            },
        })
        assert checked["ok"], checked["errors"]
        ugc_parts = catalog.load_pack("ugc-handheld-phone")["style_md"]["parts"]

        for item_id in ("kf-mix", "take-mix"):
            p = checked["prompts"][item_id]
            low = p.lower()
            assert "front camera" not in low, f"{item_id} leaked selfie front-camera line:\n{p}"
            assert "chest-up" not in low, f"{item_id} leaked chest-up selfie framing:\n{p}"
            assert "two fifths of the frame width" not in low
            assert "eyes a third of the way down" not in low
            assert "[ms" not in low and "[cu" not in low, "scale tag brackets must never leak into prompt"
            assert "seen from slightly above, an object sits close and centred" in low
            assert ugc_parts["Colours"] in p
            assert ugc_parts["Finish"] in p

        # Meanwhile, the `ms` selfie take DOES include the selfie framing line and omits the overhead hands-only line
        selfie_p = checked["prompts"]["take-selfie"]
        assert "front camera" in selfie_p.lower()
        assert "chest-up" in selfie_p.lower()
        assert "seen from slightly above, an object sits close and centred" not in selfie_p.lower()
        assert "[ms" not in selfie_p.lower() and "[cu" not in selfie_p.lower()
        assert ugc_parts["Colours"] in selfie_p
        assert ugc_parts["Finish"] in selfie_p

    def test_untagged_selfie_style_with_close_scale_and_no_person_strips_selfie_sentence(self):
        untagged_style = (
            "## Drawn\nCandid vertical phone footage. A person faces the front camera at arm's length, "
            "chest-up, eyes a third of the way down. Everyday home surfaces stay sharp.\n\n"
            "## Colours\nWarm neutral daylight tones.\n\n"
            "## Finish\n24mm smartphone lens in soft window light.\n"
        )
        out = prompt.build(
            shows="Close-up of hands opening a matte tin on a wooden counter.",
            style=untagged_style,
            needs={},
            scale="cu",
        )
        assert "Candid vertical phone footage." in out
        assert "Everyday home surfaces stay sharp." in out
        assert "front camera" not in out.lower()
        assert "chest-up" not in out.lower()
        assert "Warm neutral daylight tones." in out
        assert "24mm smartphone lens in soft window light." in out


# ---------------------------------------------------------------------------
# 4. Unbranded appliance rule in `place.md` & `check_unexpected_lettering`
# ---------------------------------------------------------------------------


class TestImp051UnbrandedAppliancesAndLetteringCheck:
    def test_place_sheet_enforces_plain_unbranded_appliances_without_logos_or_embossed_lettering(self, tmp_path: Path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Home Kitchen", "language": "en"})["account"]
        board_id = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]

        res = tools.call(ws, "cast", {
            "action": "draw",
            "account": acc,
            "board": board_id,
            "asset": "morning-kitchen",
            "kind": "place",
            "name": "Morning Kitchen",
            "what": "sunlit home kitchen with pale stone counter, kettle, and ceramic mugs",
            "signature": "side window over stainless sink and open oak shelf",
        })
        assert res["ok"], res["errors"]
        low = res["prompt"].lower()
        assert "kettle" in low and "plain and unbranded" in low
        assert "zero brand logos" in low or "no brand logo" in low
        assert "embossed" in low
        assert "front camera" not in low, "nobody place sheet must not inherit selfie line"

    def test_check_unexpected_lettering_detects_third_party_marks_and_respects_allowed_words(self, tmp_path: Path):
        kf = tmp_path / "kf-selfie-r1-a.png"
        kf.write_bytes(png((200, 195, 185), 32))

        # 1. Detects unexpected appliance mark ("ACME") while ignoring allowed product label ("KOVA", "Citrus Salt")
        warnings = prompt.check_unexpected_lettering(
            kf,
            allowed_words=("KOVA", "Citrus Salt", "1000mg"),
            ocr_fn=lambda p: ["KOVA", "CITRUS", "SALT", "1000mg", "ACME"],
        )
        assert len(warnings) == 1
        assert "ACME" in warnings[0]
        assert "kf-selfie-r1-a.png" in warnings[0]
        assert "KOVA" not in warnings[0]

        # 2. Clean when OCR finds only allowed product words and 1-char optical noise
        clean = prompt.check_unexpected_lettering(
            kf,
            allowed_words=("KOVA", "Citrus Salt"),
            ocr_fn=lambda p: "KOVA Citrus Salt I 1",
        )
        assert clean == []

        # 3. Works via monkeypatched default `_ocr_read_text` seam
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(prompt, "_ocr_read_text", lambda p: "ACME MixerCo")
            w2 = prompt.check_unexpected_lettering(kf)
            assert len(w2) == 1
            assert "ACME" in w2[0] and "MixerCo" in w2[0]

    def test_check_unexpected_lettering_gracefully_no_ops_when_ocr_unavailable_or_raises(self, tmp_path: Path, monkeypatch):
        kf = tmp_path / "kf.png"
        kf.write_bytes(png((120, 120, 120), 16))

        # Missing OCR backend -> None -> []
        monkeypatch.setattr(prompt, "_ocr_read_text", lambda p: None)
        assert prompt.check_unexpected_lettering(kf) == []

        # Missing image file -> [] without crash
        assert prompt.check_unexpected_lettering(tmp_path / "missing.png") == []

        # Raising OCR backend -> [] without crash
        def _boom(_path: Path):
            raise RuntimeError("OCR runtime unavailable")

        assert prompt.check_unexpected_lettering(kf, ocr_fn=_boom) == []
