"""Tests for Ticket #94: Creative Director planning gate, declarative `production_grammar`,
four non-blocking pre-spend craft diagnostics, and Draft (480p) -> Human Verdict -> Master (1080p)
content-addressed promotion through the nine-tool dispatch surface (`core.tools.call`)."""
from __future__ import annotations

import copy
import json
import math
import shutil
import struct
import sys
import wave
from io import BytesIO
from pathlib import Path

import pytest
import yaml

from adapters import face, video_engine
from core import accounts, catalog, data, files, tools
from core import mcp as core_mcp
from core.answer import Refused
from tests import corekit
from tests.corekit import mp4, png


def _wav_bytes(seconds: float = 2.0, rate: int = 48000) -> bytes:
    buf = BytesIO()
    frames = max(1, int(seconds * rate))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        sample = struct.pack("<hh", 1200, 1200)
        wf.writeframes(sample * frames)
    return buf.getvalue()


class ProductionEasel(corekit.Easel):
    """Offline fake provider extending `corekit.Easel` with `music` composition and 480p/1080p video."""

    def __init__(self):
        super().__init__()
        self.music_wav = _wav_bytes(2.0)

    def prepare(self, record: dict, job: dict) -> dict:
        if "music" in (record.get("does") or ()):
            return {
                "model": record["api_id"],
                "prompt": job["prompt"],
                "music_seconds": float(job["seconds"]),
            }
        return super().prepare(record, job)

    def cost(self, record: dict, request: dict, usage: dict | None = None) -> dict:
        if "music_seconds" in request:
            return {
                "usd": round(float(record["usd_per_second"]) * float(request["music_seconds"]), 4),
                "basis": "list",
                "read": str(record["price_read"]),
            }
        return super().cost(record, request, usage)

    def submit(self, record: dict, request: dict, folder: Path) -> dict:
        handle = super().submit(record, request, folder)
        if "music_seconds" in request:
            return {**handle, "music": True}
        if "duration" in request:
            return {**handle, "resolution": request["resolution"]}
        return handle

    def collect(self, record: dict, handle: dict, dest: Path) -> dict:
        if handle.get("music"):
            self.fetched.append(handle)
            dest.write_bytes(self.music_wav)
            return {"state": "done"}
        if handle.get("clip"):
            res = handle.get("resolution", "480p")
            w, h = (1080, 1920) if res == "1080p" else (480, 854)
            self.clip = mp4(seconds=10.0, width=w, height=h)
        return super().collect(record, handle, dest)


PROMOTION_REGISTRY = """
providers:
  easel: {keys: [EASEL_API_KEY]}
tasks:
  sheet.draw: {purpose: Draw the sheet of one asset., kind: image, default: easel-1}
  style.learn: {purpose: Read the look., kind: text, default: quill-1}
  style.draw: {purpose: Draw the test pictures of a style., kind: image, default: easel-1}
  picture.draw: {purpose: Draw one picture of a run., kind: image, default: easel-1}
  clip.make: {purpose: Make one clip of a run., kind: video, default: loom-1}
  music.compose: {purpose: Compose one music bed., kind: music, default: synth-1}
models:
  easel-1:
    provider: easel
    api_id: easel-one-2026
    usd_per_image: 0.05
    price_read: 2026-11-30
    does: [image]
    takes: {text: {}, pictures: {max: 4}}
    makes: {sizes: {"1:1": 1024x1024, "9:16": 576x1024, "16:9": 1024x576}, format: png}
    prompt: {always: ["No burned-in text."], names: {picture: "Image {n}"}}
  quill-1:
    provider: easel
    api_id: quill-one-2026
    usd_per_image: 0.01
    price_read: 2026-11-30
    does: [text]
    takes: {text: {}, pictures: {max: 8}}
    makes: {format: json}
  synth-1:
    provider: easel
    api_id: synth-one-2026
    usd_per_second: 0.02
    price_read: 2026-11-30
    does: [music]
    takes: {text: {}}
    makes: {min_seconds: 3, max_seconds: 120, format: wav}
  loom-1:
    provider: easel
    api_id: loom-one-2026
    usd_per_second: {480p: 0.15, 720p: 0.25, 1080p: 0.50}
    price_read: 2026-11-30
    does: [video]
    prompt_max_chars: 4500
    takes:
      text: {}
      pictures: {max: 4}
      faces: any
      first_frame: {pictures: false, as_reference_with_pictures: true, faces: any}
    makes:
      seconds: [2, 4, 5, 6, 8, 10, 12, 15]
      resolutions: [480p, 720p, 1080p]
      shapes: ["9:16", "16:9", "1:1"]
      format: mp4
    prompt: {names: {picture: "Image {n}"}}
"""


def _install_production_easel(monkeypatch, reg_dir: Path) -> ProductionEasel:
    from adapters import env as adapter_env

    reg_dir.mkdir(parents=True, exist_ok=True)
    (reg_dir / "models.yaml").write_text(PROMOTION_REGISTRY, encoding="utf-8")
    monkeypatch.setattr(data, "REGISTRY", reg_dir / "models.yaml")
    if isinstance(adapter_env._file, dict):
        monkeypatch.setattr(adapter_env, "_file", {**adapter_env._file, "EASEL_API_KEY": "test-key"})
    provider = ProductionEasel()
    monkeypatch.setitem(sys.modules, "adapters.providers.easel", provider)
    return provider


def _install_fake_video_engine(monkeypatch) -> list[dict]:
    renders: list[dict] = []

    def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
        w, h = int(tl["canvas"]["width"]), int(tl["canvas"]["height"])
        dur = float(tl.get("duration_s") or 10.0)
        blob = mp4(dur, w, h)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(blob)
        rec = {
            "engine": "effectcraft",
            "version": video_engine.EFFECTCRAFT_VERSION,
            "reason": "test",
            "fallback": False,
            "file": str(out_mp4),
            "bytes": len(blob),
            "duration_s": dur,
            "width": w,
            "height": h,
            "fps": float(tl["canvas"]["fps"]),
        }
        renders.append({"timeline": tl, "out": rec})
        return rec

    def fake_measure(path: Path, *, black_threshold: float = 0.98) -> dict:
        return {
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
            "duration_s": 10.0,
            "has_audio": True,
            "integrated_lufs": -14.0,
            "black_gaps": [],
            "bytes": path.stat().st_size,
        }

    def fake_strips(video_path: Path, cut_times: list[float], out_dir: Path, **_kwargs) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        out: list[Path] = []
        for idx, t in enumerate(cut_times):
            p = out_dir / f"cut-{idx:02d}-{t:.2f}s.png"
            p.write_bytes(png((30, 50, 90), 16))
            out.append(p)
        return out

    monkeypatch.setattr(video_engine, "render_timeline", fake_render)
    monkeypatch.setattr(video_engine, "measure_video", fake_measure)
    monkeypatch.setattr(video_engine, "cut_review_strips", fake_strips)
    monkeypatch.setattr(face, "available", lambda: False)
    return renders


def _codes(warnings: list) -> list[str]:
    return [w["code"] for w in warnings if isinstance(w, dict) and "code" in w]


def _by_code(warnings: list, code: str) -> list[dict]:
    return [w for w in warnings if isinstance(w, dict) and w.get("code") == code]


# --- 1. Creative Director guide auto-injection & topic: direct ---------------------------------


class TestCreativeDirectorGuideInjection:
    @pytest.mark.parametrize("fmt", ["short-edit", "long-episode", "silent-clip"])
    def test_video_format_guide_auto_injects_creative_director_framework(self, tmp_path, fmt):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Harbour Films", "language": "en"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]

        for call_args in (
            {"action": "guide", "topic": "format", "format": fmt, "account": acc, "board": board},
            {"action": "guide", "topic": "format", "format": fmt},
        ):
            out = tools.call(ws, "plan", call_args)
            assert out["ok"], out
            text = out["text"]
            assert "DIRECT" in text
            # Core Creative Director pillars present
            low = text.lower()
            assert "interest" in low
            assert "brand fit" in low
            assert "development" in low
            assert "completion" in low
            assert "480p" in low and "1080p" in low
            assert "slideshow" in low

    def test_static_format_omits_creative_director_video_gate_and_custom_video_format_gets_it(
        self, tmp_path, monkeypatch
    ):
        ws = corekit.stage(tmp_path / "ws")
        # Static format -> no video DIRECT gate
        static_out = tools.call(ws, "plan", {"action": "guide", "topic": "format", "format": "social-post"})
        assert static_out["ok"], static_out
        assert "DIRECT    " not in static_out["text"]

        # Data-driven proof: synthetic made-up video format `flipbook` automatically receives DIRECT gate
        packs_dir = tmp_path / "packs"
        corekit.made_up_packs(monkeypatch, packs_dir)
        corekit.easel(monkeypatch, tmp_path / "reg")
        ws2 = corekit.stage(tmp_path / "ws2")
        vid_out = tools.call(ws2, "plan", {"action": "guide", "topic": "format", "format": corekit.FILM})
        assert vid_out["ok"], vid_out
        assert "DIRECT    " in vid_out["text"]

        pin_out = tools.call(ws2, "plan", {"action": "guide", "topic": "format", "format": corekit.FORMAT})
        assert pin_out["ok"], pin_out
        assert "DIRECT    " not in pin_out["text"]

    def test_direct_topic_guide_works_and_keeps_nine_tool_contract(self, tmp_path):
        defs = core_mcp.tool_definitions()
        assert len(defs) == 9
        assert len(json.dumps(defs)) < 10_000

        ws = corekit.stage(tmp_path / "ws")
        out = tools.call(ws, "plan", {"action": "guide", "topic": "direct"})
        assert out["ok"], out
        low = out["text"].lower()
        assert "brand fit" in low
        assert "480p" in low and "1080p" in low


# --- 2. Declarative production_grammar schema --------------------------------------------------


class TestProductionGrammarSchema:
    @pytest.mark.parametrize(
        "grammar",
        [
            "cinematic_film",
            "editorial_brand",
            "ugc_authentic",
            "explainer_reel",
            "explainer_ui",
            "talking_clip",
            "longform_presenter",
        ],
    )
    def test_production_grammar_in_draft_load_fork_and_manner_patch(self, tmp_path, grammar):
        drafts_root = tmp_path / "drafts"
        slug = f"pg-{grammar.replace('_', '-')}"
        pack = catalog.draft_pack(
            drafts_root,
            slug=slug,
            title=f"Grammar {grammar}",
            summary="Pack declaring production grammar.",
            drawn="Wide cinema framing across a calm limestone courtyard.",
            colours="Deep twilight navy, warm limestone cream, and muted brass.",
            finish="Motivated twilight lanterns and crisp natural shadow rolloff.",
            production_grammar=grammar,
        )
        assert pack["defaults"]["production_grammar"] == grammar
        assert pack["style_md"]["production_grammar"] == grammar

        reloaded = catalog.load_pack(slug, packs_root=drafts_root)
        assert reloaded["defaults"]["production_grammar"] == grammar
        assert reloaded["style_md"]["production_grammar"] == grammar

        # Also accept top-level production_grammar in style.yaml
        meta_path = drafts_root / slug / "style.yaml"
        raw_meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        raw_meta["production_grammar"] = grammar
        meta_path.write_text(yaml.safe_dump(raw_meta, sort_keys=False), encoding="utf-8")
        reloaded_top = catalog.load_pack(slug, packs_root=drafts_root)
        assert reloaded_top["style_yaml"]["production_grammar"] == grammar

        # Fork preserves production_grammar into board style.md
        ws = corekit.stage(tmp_path / f"ws-{slug}")
        acc, _ = accounts.create(ws, name="Grammar Account")
        forked = catalog.fork_pack(ws, acc["id"], slug, packs_root=drafts_root)
        acc_ws = ws.for_account(acc["id"])
        board_style = data.parse(files.style_file(acc_ws, forked["board"]))
        assert board_style["production_grammar"] == grammar

        # Manner patch accepts production_grammar directly
        patched = catalog.patch_board(
            ws,
            acc["id"],
            forked["board"],
            manner_patch={"production_grammar": grammar},
            reason="declare manner production grammar",
        )
        assert "manner" in patched["changed"]
        manner_doc = yaml.safe_load(catalog.manner_file(acc_ws, forked["board"]).read_text(encoding="utf-8"))
        assert manner_doc["production_grammar"] == grammar

    def test_invalid_production_grammar_refused_atomically(self, tmp_path):
        cat_root = tmp_path / "catalog"
        shutil.copytree(catalog.default_root(), cat_root)
        meta_path = cat_root / "plain" / "style.yaml"
        raw_meta = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
        raw_meta["defaults"]["production_grammar"] = "slideshow_promo"
        meta_path.write_text(yaml.safe_dump(raw_meta, sort_keys=False), encoding="utf-8")
        with pytest.raises(Refused):
            catalog.load_pack("plain", packs_root=cat_root)

        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Invalid Grammar")
        board = catalog.fork_pack(ws, acc["id"], "plain")["board"]
        acc_ws = ws.for_account(acc["id"])
        before = catalog.manner_file(acc_ws, board).read_text(encoding="utf-8")
        with pytest.raises(Refused):
            catalog.patch_board(ws, acc["id"], board, manner_patch={"production_grammar": "not_a_grammar"})
        assert catalog.manner_file(acc_ws, board).read_text(encoding="utf-8") == before


# --- 3. Four Non-Blocking Pre-Spend Craft Diagnostics ------------------------------------------


class TestPreSpendCraftDiagnostics:
    def _setup_board(self, tmp_path, monkeypatch, *, manner_patch=None, look_patch=None):
        _install_production_easel(monkeypatch, tmp_path / "reg")
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Coastal Villa", "language": "en"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
        if manner_patch or look_patch:
            patched = tools.call(ws, "style", {
                "action": "patch",
                "account": acc,
                "board": board,
                **({"manner_patch": manner_patch} if manner_patch else {}),
                **({"look_patch": look_patch} if look_patch else {}),
                "approve_style": True,
                "reason": "configure board craft metadata",
            })
            assert patched["ok"], patched
        return ws, acc, board

    def test_slideshow_mismatch_warns_non_blocking_under_cinematic_film_grammar(self, tmp_path, monkeypatch):
        ws, acc, board = self._setup_board(
            tmp_path, monkeypatch, manner_patch={"production_grammar": "cinematic_film"}
        )

        slideshow_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "s1", "job": "image", "shape": "9:16", "seen": "Limestone arch at dusk."},
                {"id": "s2", "job": "image", "shape": "9:16", "seen": "Marina pier with warm lanterns."},
                {"id": "s3", "job": "image", "shape": "9:16", "seen": "Olive terrace above calm bay."},
            ],
            "edit": {
                "visuals": [
                    {"id": "s1", "kind": "image", "duration_s": 4.0},
                    {"id": "s2", "kind": "image", "duration_s": 4.0},
                    {"id": "s3", "kind": "image", "duration_s": 4.0},
                ],
            },
        }
        out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": slideshow_plan})
        assert out["ok"], f"slideshow_mismatch must be non-blocking: {out['errors']}"
        warns = _by_code(out["warnings"], "slideshow_mismatch")
        assert len(warns) == 1
        assert warns[0]["stills"] == 3
        assert warns[0]["videos"] == 0
        assert warns[0]["production_grammar"] == "cinematic_film"

        # 2 stills -> below threshold -> no warning
        two_stills = copy.deepcopy(slideshow_plan)
        two_stills["edit"]["visuals"] = two_stills["edit"]["visuals"][:2]
        out_two = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": two_stills})
        assert out_two["ok"]
        assert "slideshow_mismatch" not in _codes(out_two["warnings"])

        # Adding 1 video visual clears slideshow_mismatch
        mixed = copy.deepcopy(slideshow_plan)
        # The plan names footage of the Account's own: the check refuses a visual whose file is missing.
        inbox = ws.for_account(acc).path("inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        for name in ("glide.mp4",):
            (inbox / name).write_bytes(corekit.mp4(8.0, 720, 1280))
        mixed["edit"]["visuals"].append({"id": "v1", "kind": "video", "source": "inbox/glide.mp4", "duration_s": 4.0})
        out_mixed = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": mixed})
        assert out_mixed["ok"]
        assert "slideshow_mismatch" not in _codes(out_mixed["warnings"])

        # Switching board grammar away from cinematic_film clears slideshow_mismatch
        tools.call(ws, "style", {
            "action": "patch", "account": acc, "board": board,
            "manner_patch": {"production_grammar": "explainer_reel"},
            "reason": "switch grammar",
        })
        out_other = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": slideshow_plan})
        assert out_other["ok"]
        assert "slideshow_mismatch" not in _codes(out_other["warnings"])

    def test_slideshow_mismatch_also_reads_production_grammar_from_forked_style_pack(self, tmp_path, monkeypatch):
        _install_production_easel(monkeypatch, tmp_path / "reg")
        drafts = tmp_path / "packs_draft"
        catalog.draft_pack(
            drafts,
            slug="harbour-cinema",
            title="Harbour Cinema",
            summary="Twilight architectural film.",
            drawn="Wide cinema framing across stone promenade.",
            colours="Twilight navy, warm limestone, amber lamps.",
            finish="Motivated blue-hour twilight with crisp stone texture.",
            production_grammar="cinematic_film",
        )
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Harbour Co"})["account"]
        board = catalog.fork_pack(ws, acc, "harbour-cinema", packs_root=drafts)["board"]

        # Visuals referencing image items without repeating `kind: "image"` on edit.visuals
        slideshow_plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "p1", "job": "image", "shape": "9:16", "seen": "Stone quay at dusk."},
                {"id": "p2", "job": "image", "shape": "9:16", "seen": "Lantern alley at twilight."},
                {"id": "p3", "job": "image", "shape": "9:16", "seen": "Quiet sea terrace."},
            ],
            "edit": {
                "visuals": [
                    {"id": "p1", "duration_s": 5.0},
                    {"id": "p2", "duration_s": 5.0},
                    {"id": "p3", "duration_s": 5.0},
                ],
            },
        }
        out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": slideshow_plan})
        assert out["ok"], out["errors"]
        assert "slideshow_mismatch" in _codes(out["warnings"])

    def test_monotonous_screensaver_warns_and_clears_on_scale_change_or_short_insert(self, tmp_path, monkeypatch):
        ws, acc, board = self._setup_board(tmp_path, monkeypatch)

        def make_clip(cid: str, seconds: int = 5, scale: str | None = None, shots: list | None = None) -> dict:
            shot = {"seconds": seconds, "seen": f"Calm harbour courtyard view {cid}.", "camera": "slow push in"}
            if scale is not None:
                shot["scale"] = scale
            return {
                "id": cid, "job": "video", "seconds": seconds, "shape": "9:16", "resolution": "480p",
                "shots": shots if shots is not None else [shot],
            }

        def plan_with(clips: list[dict]) -> dict:
            return {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["instagram/reel"],
                "items": clips,
                "edit": {"visuals": [{"id": c["id"], "kind": "video", "duration_s": float(c["seconds"])} for c in clips]},
            }

        # 1. 4 consecutive 5s single-shot video items without scale -> warns
        unscaled = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1"), make_clip("c2"), make_clip("c3"), make_clip("c4"),
        ])})
        assert unscaled["ok"], unscaled["errors"]
        warns = _by_code(unscaled["warnings"], "monotonous_screensaver")
        assert len(warns) == 1
        assert warns[0]["count"] == 4
        assert warns[0]["items"] == ["c1", "c2", "c3", "c4"]

        # 2. 4 consecutive 5s single-shot video items all locked to the SAME scale -> warns
        same_scale = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1", scale="ws"), make_clip("c2", scale="ws"),
            make_clip("c3", scale="ws"), make_clip("c4", scale="ws"),
        ])})
        assert same_scale["ok"], same_scale["errors"]
        assert "monotonous_screensaver" in _codes(same_scale["warnings"])

        # 3. Varying framing scale across the 4 clips -> clears
        varied_scale = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1", scale="ews"), make_clip("c2", scale="ws"),
            make_clip("c3", scale="ms"), make_clip("c4", scale="macro"),
        ])})
        assert varied_scale["ok"], varied_scale["errors"]
        assert "monotonous_screensaver" not in _codes(varied_scale["warnings"])

        # 4. Short <= 2.5s tactile insert breaking the consecutive run -> clears
        with_insert = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1"), make_clip("c2"), make_clip("insert1", seconds=2, scale="macro"),
            make_clip("c3"), make_clip("c4"),
        ])})
        assert with_insert["ok"], with_insert["errors"]
        assert "monotonous_screensaver" not in _codes(with_insert["warnings"])

        # 5. Multi-shot video take breaking the single-shot run -> clears
        multi_shot = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1"),
            make_clip("c2", seconds=6, shots=[
                {"seconds": 4, "scale": "ws", "seen": "Stone terrace opens toward sea."},
                {"seconds": 2, "scale": "macro", "seen": "Hand lifts brass lantern latch."},
            ]),
            make_clip("c3"),
            make_clip("c4"),
        ])})
        assert multi_shot["ok"], multi_shot["errors"]
        assert "monotonous_screensaver" not in _codes(multi_shot["warnings"])

        # 6. 5-clip run where clip 1 is ews and clips 2..5 stay locked on ws -> flags [c2, c3, c4, c5]
        trailing_same = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_with([
            make_clip("c1", scale="ews"),
            make_clip("c2", scale="ws"), make_clip("c3", scale="ws"),
            make_clip("c4", scale="ws"), make_clip("c5", scale="ws"),
        ])})
        assert trailing_same["ok"], trailing_same["errors"]
        trailing_warns = _by_code(trailing_same["warnings"], "monotonous_screensaver")
        assert len(trailing_warns) == 1
        assert trailing_warns[0]["items"] == ["c2", "c3", "c4", "c5"]

    @pytest.mark.parametrize("strict_policy", ["none", "diegetic_only"])
    def test_sfx_policy_conflict_warns_on_explicit_file_sfx_and_keeps_kind_only_hard_error(
        self, tmp_path, monkeypatch, strict_policy
    ):
        ws, acc, board = self._setup_board(
            tmp_path, monkeypatch, manner_patch={"sound": {"sfx_policy": strict_policy}}
        )
        base = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "c1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "480p",
                       "shots": [{"seconds": 4, "scale": "ws", "seen": "Water laps against limestone quay."},
                                 {"seconds": 2, "scale": "macro", "seen": "Rope tightens on brass cleat."}]}],
            "edit": {
                "visuals": [{"id": "c1", "kind": "video", "duration_s": 6.0}],
                "audio": {"sfx": [{"kind": "foley", "file": "inbox/whoosh.wav", "at": 2.0}]},
            },
        }
        # Explicit file SFX -> non-blocking warning (`ok: True` + `sfx_policy_conflict`)
        out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": base})
        assert out["ok"], f"explicit file SFX should stay non-blocking: {out['errors']}"
        warns = _by_code(out["warnings"], "sfx_policy_conflict")
        assert len(warns) == 1
        assert warns[0]["sfx_policy"] == strict_policy
        assert warns[0]["field"] == "edit.audio.sfx"
        assert warns[0]["count"] == 1

        # Kind-only SFX still triggers #93's hard policy error
        kind_only = copy.deepcopy(base)
        kind_only["edit"]["audio"]["sfx"] = [{"kind": "whoosh", "at": 2.0}]
        refused = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": kind_only})
        assert not refused["ok"]
        assert any(e["class"] == "policy" and "sfx" in e["field"] for e in refused["errors"])

        # Empty sfx list -> clean, no warning
        clean = copy.deepcopy(base)
        clean["edit"]["audio"]["sfx"] = []
        ok_clean = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": clean})
        assert ok_clean["ok"]
        assert "sfx_policy_conflict" not in _codes(ok_clean["warnings"])

    def test_end_card_style_conflict_warns_non_blocking_against_minimal_overlay(self, tmp_path, monkeypatch):
        ws, acc, board = self._setup_board(
            tmp_path, monkeypatch, look_patch={"end_frame": "minimal_overlay"}
        )
        plan_sheet = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "c1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "480p",
                       "shots": [{"seconds": 6, "scale": "ws", "seen": "Harbour promenade glowing at dusk."}]}],
            "edit": {
                "visuals": [{"id": "c1", "kind": "video", "duration_s": 6.0}],
                "end_card": {"sheet": True, "headline": "Arrival by the sea", "cta": "Explore", "url": "example.com"},
            },
        }
        out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_sheet})
        assert out["ok"], f"end_card_style_conflict must be non-blocking: {out['errors']}"
        warns = _by_code(out["warnings"], "end_card_style_conflict")
        assert len(warns) == 1
        assert warns[0]["field"] == "edit.end_card.sheet"
        assert warns[0]["end_frame"] == "minimal_overlay"

        # Omitting `sheet` (inheriting minimal_overlay) or setting `sheet: False` clears the warning
        for override in ({}, {"sheet": False}):
            clean = copy.deepcopy(plan_sheet)
            clean["edit"]["end_card"] = {"headline": "Arrival by the sea", "url": "example.com", **override}
            ok_clean = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": clean})
            assert ok_clean["ok"]
            assert "end_card_style_conflict" not in _codes(ok_clean["warnings"])

        # On a Board with look.end_frame == "sheet", `sheet: True` emits no conflict
        tools.call(ws, "style", {
            "action": "patch", "account": acc, "board": board,
            "look_patch": {"end_frame": "sheet"}, "approve_style": True, "reason": "reset end frame",
        })
        ok_sheet = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_sheet})
        assert ok_sheet["ok"]
        assert "end_card_style_conflict" not in _codes(ok_sheet["warnings"])


# --- 4. Draft (480p) -> Human Verdict -> Master (1080p) Promotion E2E --------------------------


class TestDraftToMasterPromotionE2E:
    def test_promoting_480p_draft_to_1080p_master_reuses_cast_keyframe_and_music(self, tmp_path, monkeypatch):
        provider = _install_production_easel(monkeypatch, tmp_path / "reg")
        renders = _install_fake_video_engine(monkeypatch)
        ws = corekit.stage(tmp_path / "ws")

        # 1. Create Account and configure a cinematic_film Board
        acc = tools.call(ws, "account", {
            "action": "create", "name": "Harbor Cove", "language": "en",
            "presenter_mode": "footage_only", "voice": {"strategy": "none"},
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
        patched = tools.call(ws, "style", {
            "action": "patch", "account": acc, "board": board,
            "manner_patch": {
                "production_grammar": "cinematic_film",
                "sound": {"sfx_policy": "diegetic_only", "native_audio": "preserve"},
            },
            "look_patch": {"end_frame": "minimal_overlay"},
            "approve_style": True,
            "reason": "Configure cinematic film grammar",
        })
        assert patched["ok"], patched

        # 2. Draw and approve one Place Cast sheet (1 paid call)
        cast_quote = tools.call(ws, "cast", {
            "action": "draw", "account": acc, "board": board,
            "asset": "courtyard", "kind": "place",
            "name": "Stone Courtyard", "what": "limestone harbour courtyard",
            "signature": "weathered arches, warm brass wall lanterns, dark coastal water beyond",
        })
        assert cast_quote["ok"], cast_quote
        cast_est = cast_quote["estimate"]["digest"]
        cast_draw = tools.call(ws, "cast", {
            "action": "draw", "account": acc, "board": board,
            "asset": "courtyard", "kind": "place",
            "name": "Stone Courtyard", "what": "limestone harbour courtyard",
            "signature": "weathered arches, warm brass wall lanterns, dark coastal water beyond",
            "approve": {"estimate": cast_est, "said": "Draw courtyard sheet (yes, do it)"},
        })
        assert cast_draw["ok"], cast_draw
        corekit.work(ws)
        shown_board = tools.call(ws, "style", {"action": "show", "account": acc, "board": board})
        courtyard_item = next(it for it in shown_board["items"] if it["id"] == "courtyard")
        approved_cast = tools.call(ws, "style", {
            "action": "decide", "account": acc, "board": board,
            "item": "courtyard", "decision": "approve",
            "seen": courtyard_item["seen"], "said": "Courtyard sheet approved",
        })
        assert approved_cast["ok"], approved_cast
        assert len(provider.sent) == 1  # Cast sheet only

        # 3. Verify video Format guide auto-injects Creative Director gate
        guided = tools.call(ws, "plan", {
            "action": "guide", "account": acc, "board": board, "topic": "format", "format": "short-edit",
        })
        assert guided["ok"] and "DIRECT    " in guided["text"]

        # 4. Pass 1: 480p Draft plan (picked keyframe + music + 10s multi-shot 480p video take)
        draft_plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "kf1", "job": "image", "shape": "9:16",
                    "assets": ["courtyard"], "takes": 2, "pick": True,
                    "seen": "Wide low view down Stone Courtyard toward twilight harbour.",
                },
                {
                    "id": "score", "job": "music",
                    "prompt": "Warm sparse cello and soft acoustic strings swelling gently at dusk",
                    "seconds": 10,
                },
                {
                    "id": "take1", "job": "video", "seconds": 10, "shape": "9:16", "resolution": "480p",
                    "frame": "kf1", "assets": ["courtyard"], "audio_mode": "native",
                    "shots": [
                        {"seconds": 4, "scale": "ews", "seen": "Low glide through Stone Courtyard as sea breeze ripples water.",
                         "camera": "slow push forward", "lighting": "blue-hour twilight and amber lanterns",
                         "sound": "soft waves against limestone"},
                        {"seconds": 2, "scale": "macro", "seen": "Brass lantern flame flickers over rough carved stone.",
                         "camera": "locked macro", "lighting": "warm 2700K practical flame",
                         "sound": "gentle rope creak"},
                        {"seconds": 4, "scale": "ms", "seen": "Wide sea terrace opens past Stone Courtyard arches.",
                         "camera": "smooth lateral reveal", "lighting": "golden dusk horizon",
                         "sound": "calm harbour breeze"},
                    ],
                    "joins": [
                        {"after_shot": 1, "kind": "motivated_cut", "anchor": "lantern glow pulls eye to macro flame",
                         "sound_bridge": "harbour water carries under cut"},
                        {"after_shot": 2, "kind": "match_cut", "anchor": "warm stone edge aligns with archway",
                         "sound_bridge": "breeze rises into open bay"},
                    ],
                },
            ],
            "edit": {
                "visuals": [{"id": "take1", "kind": "video", "duration_s": 10.0}],
                "audio": {"native_audio": {"enabled": True}},
                "end_card": {"headline": "Where evening slows down", "url": "harborcove.example"},
            },
        }
        draft_checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": draft_plan})
        assert draft_checked["ok"], draft_checked["errors"]
        assert _codes(draft_checked["warnings"]) == ["low_resolution_upscale"], (
            f"480p-on-1080p cinema draft should warn only on low_resolution_upscale: {draft_checked['warnings']}"
        )
        run_id = draft_checked["run"]["id"]

        # Wave 1: Generate 2 keyframe takes (kf1)
        g1 = tools.call(ws, "generate", {
            "account": acc, "run": run_id,
            "approve": {"estimate": draft_checked["estimate"]["digest"], "said": "Generate Draft keyframes (yes, do it)"},
        })
        assert g1["ok"] and len(g1["started"]) == 2
        corekit.work(ws)
        g1_rec = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g1_rec["ok"] and len(g1_rec["recorded"]) == 2

        # Pick keyframe kf1-r1-a
        picked = tools.call(ws, "generate", {
            "account": acc, "run": run_id,
            "pick": {"item": "kf1", "row": "kf1-r1-a", "said": "Best twilight composition"},
        })
        assert picked["ok"], picked
        post_pick_est = picked["estimate"]["digest"]

        # Wave 2: Generate music (`score`) and 480p video (`take1`) in parallel — optional music never blocks video!
        g2 = tools.call(ws, "generate", {
            "account": acc, "run": run_id,
            "approve": {"estimate": post_pick_est, "said": "Generate Draft music and 480p video (yes, do it)"},
        })
        assert g2["ok"] and len(g2["started"]) == 2
        assert {j["kind"] for j in g2["started"]} == {"music", "video"}
        corekit.work(ws)
        g2_rec = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g2_rec["ok"] and len(g2_rec["recorded"]) == 2

        # Render & verify 480p Draft, then record approving Human Verdict
        draft_render = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert draft_render["ok"] and draft_render["status"] == "ready"
        verdict_res = tools.call(ws, "verdict", {
            "account": acc, "run": run_id,
            "output": draft_render["next"]["args"]["output"],
            "seen": draft_render["next"]["args"]["seen"],
            "status": "accepted",
            "said": "480p Draft story, scale contrast, and pacing look great — promote to 1080p Master.",
            "ratings": [{"part": "pacing", "rating": "good"}],
        })
        assert verdict_res["ok"], verdict_res

        # Snapshot provider dispatches after Draft: 1 cast + 2 kf1 + 1 music + 1 video(480p) = 5
        assert len(provider.sent) == 5
        draft_video_req = provider.sent[-1]
        assert draft_video_req["resolution"] == "480p"
        draft_video_refs = draft_video_req["references"]
        assert len(draft_video_refs) == 2  # Image 1 = picked kf1-r1-a, Image 2 = Cast sheet courtyard

        # 5. Pass 2: Promote the SAME Run to 1080p Master (only video resolution changes!)
        master_plan = copy.deepcopy(draft_plan)
        master_plan["items"][2]["resolution"] = "1080p"
        master_checked = tools.call(ws, "plan", {
            "action": "check", "account": acc, "run": run_id, "plan": master_plan,
        })
        assert master_checked["ok"], master_checked["errors"]
        assert not _codes(master_checked["warnings"]), f"promoted 1080p master should clear all craft warnings: {master_checked['warnings']}"
        assert master_checked["run"]["id"] == run_id

        # Estimate must ONLY bill the upgraded 1080p video item (10s * $0.50 = $5.00)!
        rows_by_item: dict[str, list[dict]] = {}
        for row in master_checked["estimate"]["rows"]:
            rows_by_item.setdefault(row["item"], []).append(row)
        assert all(r["pays"] is False for r in rows_by_item["kf1"]), "picked keyframes must be reused without re-billing"
        assert all(r["pays"] is False for r in rows_by_item["score"]), "music bed must be reused without re-billing"
        assert [r["pays"] for r in rows_by_item["take1"]] == [True], "upgraded 1080p video take must be billed"
        assert math.isclose(master_checked["estimate"]["to_pay_usd"], 5.0, abs_tol=1e-4)

        # Dispatch Master generation: ONLY ONE new paid provider call (take1 at 1080p)!
        gen_master = tools.call(ws, "generate", {
            "account": acc, "run": run_id,
            "approve": {"estimate": master_checked["estimate"]["digest"], "said": "Promote approved Draft to 1080p Master (yes, do it)"},
        })
        assert gen_master["ok"], gen_master
        assert len(gen_master["started"]) == 1
        assert gen_master["started"][0]["item"] == "take1"
        assert gen_master["started"][0]["kind"] == "video"
        corekit.work(ws)
        rec_master = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert rec_master["ok"] and rec_master["recorded"] == ["take1-r2-a"]

        # Exactly 1 new provider call dispatched on promotion (5 -> 6), reusing Cast + keyframe + music!
        assert len(provider.sent) == 6
        master_video_req = provider.sent[-1]
        assert master_video_req["resolution"] == "1080p"
        assert master_video_req["references"] == draft_video_refs, (
            "1080p Master must reuse the exact same picked keyframe (Image 1) and Cast sheet (Image 2) SHA-256s"
        )

        # Render 1080p Master cleanly with upgraded take1-r2-a and cached score-r1-a
        master_render = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert master_render["ok"] and master_render["status"] == "ready"
        assert len(renders) == 2
        draft_tl, master_tl = renders[0]["timeline"], renders[1]["timeline"]
        assert draft_tl["tracks"]["visuals"][0]["source"].endswith("take1-r1-a.mp4")
        assert master_tl["tracks"]["visuals"][0]["source"].endswith("take1-r2-a.mp4")
        assert draft_tl["tracks"]["audio"]["music_file"].endswith("score-r1-a.wav")
        assert master_tl["tracks"]["audio"]["music_file"] == draft_tl["tracks"]["audio"]["music_file"]
        assert master_tl["tracks"]["end_card"]["mode"] == "minimal_overlay"
        assert master_tl["tracks"]["end_card"]["sheet"] is False
