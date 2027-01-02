"""Global Style Pack Catalog, Fork Engine, Agent-Native Patching, Drafting, and Sync.

Implements ADR-0002 (isolated snapshot fork with lineage tracking), ADR-0005 (git-backed
1-folder global Style Pack catalog with atomic sync), and ADR-0008 (agent-native direct
Board adaptation with strict validation and zero extra LLM keys).

A Style Pack lives as one self-contained folder under `packs/styles/<slug>/`:
- `style.yaml`      — SemVer, slug, title, summary, compatible channels, look tokens, defaults
- `style.md`        — Visual prompt sections (`Drawn`, `Colours`, `Finish`, optional `Avoid`)
- `manner.yaml`     — Editing manner: pacing, captions, transitions, sound, hooks
- `INSTRUCTIONS.md` — Creative playbook (procedural guidance)
- `moodboard/`      — Optional curated reference images copied on fork
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import statistics
from pathlib import Path

import yaml

from core import accounts, data, files, media, prompt, shape, style as style_mod, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

LINEAGE_VERSION = 1
MANNER_VERSION = 1
MANIFEST_VERSION = 1

STYLE_YAML = "style.yaml"
STYLE_MD = "style.md"
MANNER_YAML = "manner.yaml"
INSTRUCTIONS_MD = "INSTRUCTIONS.md"
RECIPE_BLUEPRINT_JSON = "reference_blueprint.json"
LINEAGE_JSON = "lineage.json"
MOODBOARD_DIR = "moodboard"
MOODBOARD_README = "README.md"

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
IGNORED_NAMES = {".DS_Store", "__pycache__"}

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ASPECT_RE = re.compile(r"^[1-9][0-9]?:[1-9][0-9]?$")
CHANNEL_ASPECTS = {"long-horizontal": "16:9", "short-vertical": "9:16"}     # the shape of a film for each video channel

_NON_EMPTY_STR = {"type": "string", "minLength": 1}
_HEX_SCHEMA = {"type": "string", "pattern": r"#[0-9a-fA-F]{6}", "form": "a 6-digit hex colour such as #2f62f5"}
END_FRAME_MODES = (
    "sheet",
    "minimal_overlay",
    "fade_black",
    "kinetic_poster_close",
    "minimal_subject_aware",
    "depth_reveal_close",
    "clean_action_pill",
)
DEFAULT_END_FRAME = "sheet"
END_CARD_PLACEMENTS = ("auto", "top", "bottom", "upper_band")
SPLIT_Y_MIN = 0.30
SPLIT_Y_MAX = 0.70

_SHADE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "colour": _HEX_SCHEMA,
        "color": _HEX_SCHEMA,
        "opacity": {"type": "number", "minimum": 0.0, "maximum": 100.0},
    },
}
_END_FRAME_OBJ_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "mode": {"type": "string", "enum": list(END_FRAME_MODES)},
        "shade": _SHADE_SCHEMA,
        "placement": {"type": "string", "enum": list(END_CARD_PLACEMENTS)},
        "logo_px": {"type": "integer", "minimum": 24, "maximum": 480},
    },
}
SFX_POLICIES = ("kit_allowed", "minimal", "diegetic_only", "none")
DEFAULT_SFX_POLICY = "kit_allowed"
NATIVE_AUDIO_POLICIES = ("preserve", "mute")
DEFAULT_NATIVE_AUDIO_POLICY = "mute"
PRODUCTION_GRAMMARS = (
    "cinematic_film",
    "editorial_brand",
    "ugc_authentic",
    "explainer_reel",
    "explainer_ui",
    "talking_clip",
    "longform_presenter",
    "code_animation",
)

STYLE_META_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "slug", "title", "summary", "channels", "look", "defaults"],
    "properties": {
        "version": {"type": "string", "pattern": SEMVER_RE.pattern, "form": "a SemVer string such as 1.0.0"},
        "slug": {"type": "string", "pattern": SLUG_RE.pattern, "form": "a kebab-case slug"},
        "title": _NON_EMPTY_STR,
        "summary": _NON_EMPTY_STR,
        "channels": {"type": "array", "minItems": 1, "items": _NON_EMPTY_STR},
        "production_grammar": {"type": "string", "enum": list(PRODUCTION_GRAMMARS)},
        "look": {
            "type": "object",
            "additionalProperties": False,
            "required": ["accent", "ink", "paper", "feel", "captions", "panel"],
            "properties": {
                "accent": _HEX_SCHEMA,
                "ink": _HEX_SCHEMA,
                "paper": _HEX_SCHEMA,
                "feel": _NON_EMPTY_STR,
                "surface": {"type": "string", "enum": ["light", "dark"]},
                "end_frame": {},
                "end_frame_shade": _SHADE_SCHEMA,
                "split_y": {"type": "number", "minimum": SPLIT_Y_MIN, "maximum": SPLIT_Y_MAX},
                "ground_luma": {"type": "number", "minimum": 0, "maximum": 255},
                "captions": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["words", "ground", "stress", "font", "weight"],
                    "properties": {
                        "words": {"type": "integer", "minimum": 1, "maximum": 12},
                        "ground": {"type": "string", "enum": ["box", "outline", "none"]},
                        "stress": {"type": "string", "enum": ["chip", "accent", "none"]},
                        "motion": {"type": "string", "enum": ["editorial", "kinetic", "calm"]},
                        "font": _NON_EMPTY_STR,
                        "weight": {"type": "integer", "minimum": 100, "maximum": 900},
                        "scrim": _SHADE_SCHEMA,
                        "stress_colour": _HEX_SCHEMA,
                    },
                },
                "panel": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["corner"],
                    "properties": {
                        "corner": {"type": "integer", "minimum": 0, "maximum": 128},
                    },
                },
            },
        },
        "defaults": {
            "type": "object",
            "additionalProperties": False,
            "required": ["aspect", "presenter_mode"],
            "properties": {
                "aspect": {"type": "string", "pattern": ASPECT_RE.pattern, "form": "a ratio such as 9:16 or 16:9"},
                "presenter_mode": {"type": "string", "enum": list(accounts.PRESENTER_MODES)},
                "realism_tier": {"type": "string", "enum": list(prompt.REALISM_TIERS)},
                "production_grammar": {"type": "string", "enum": list(PRODUCTION_GRAMMARS)},
                "presenter_layout": {"type": "string", "enum": ["avatar-right", "full-overlay", "behind-head", "full"]},
                "split_y": {"type": "number", "minimum": SPLIT_Y_MIN, "maximum": SPLIT_Y_MAX},
            },
        },
    },
}

MANNER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "pacing", "captions", "transitions", "sound", "hooks"],
    "properties": {
        "version": {"type": "integer", "enum": [MANNER_VERSION]},
        "production_grammar": {"type": "string", "enum": list(PRODUCTION_GRAMMARS)},
        "split_y": {"type": "number", "minimum": SPLIT_Y_MIN, "maximum": SPLIT_Y_MAX},
        "direction": {"type": "object"},
        "script": {
            "type": "object", "additionalProperties": False, "required": ["beats"],
            "properties": {
                "target_wpm": {"type": "number", "minimum": 1, "maximum": 600},
                "hook_mechanism": _NON_EMPTY_STR,
                "beats": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["role", "end"],
                    "properties": {
                        "role": _NON_EMPTY_STR,
                        "end": {"type": "number", "minimum": 0.01, "maximum": 86400},
                    },
                }},
            },
        },
        "pacing": {
            "type": "object",
            "additionalProperties": False,
            "required": ["cuts_per_minute", "shot_seconds_min", "shot_seconds_max", "pause_max_s"],
            "properties": {
                "cuts_per_minute": {"type": "number", "minimum": 1, "maximum": 120},
                "shot_seconds_min": {"type": "number", "minimum": 0.2, "maximum": 60},
                "shot_seconds_max": {"type": "number", "minimum": 0.5, "maximum": 120},
                "pause_max_s": {"type": "number", "minimum": 0.0, "maximum": 5.0},
                "pause_at_cut_s": {"type": "number", "minimum": 0.0, "maximum": 5.0},
            },
        },
        "captions": {
            "type": "object",
            "additionalProperties": False,
            "required": ["enabled", "words_per_block", "style", "position"],
            "properties": {
                "enabled": {"type": "boolean"},
                "words_per_block": {"type": "integer", "minimum": 1, "maximum": 12},
                "style": _NON_EMPTY_STR,
                "position": _NON_EMPTY_STR,
                "center_y": {"type": "number", "minimum": 0, "maximum": 1},
            },
        },
        "transitions": {
            "type": "object",
            "additionalProperties": False,
            "required": ["default", "cover_rush_s", "cover_settle_s"],
            "properties": {
                "default": _NON_EMPTY_STR,
                "cover_rush_s": {"type": "number", "minimum": 0.0, "maximum": 10.0},
                "cover_settle_s": {"type": "number", "minimum": 0.0, "maximum": 10.0},
            },
        },
        "sound": {
            "type": "object",
            "additionalProperties": False,
            "required": ["music_energy", "duck_db", "master_lufs"],
            "properties": {
                "music_energy": {"type": "string", "enum": ["none", "low", "medium", "high"]},
                "duck_db": {"type": "number", "minimum": -48, "maximum": 0},
                "master_lufs": {"type": "number", "minimum": -30, "maximum": -6},
                "sfx_policy": {"type": "string", "enum": list(SFX_POLICIES)},
                "native_audio": {"type": "string", "enum": list(NATIVE_AUDIO_POLICIES)},
            },
        },
        "hooks": {
            "type": "object",
            "additionalProperties": False,
            "required": ["max_words", "preferred_kinds"],
            "properties": {
                "max_words": {"type": "integer", "minimum": 1, "maximum": 30},
                "preferred_kinds": {"type": "array", "minItems": 1, "items": _NON_EMPTY_STR},
            },
        },
    },
}

LOOK_PATCH_KEYS = (
    "accent", "ink", "paper", "theme", "colours", "feel", "surface",
    "end_frame", "end_frame_shade", "captions", "panel", "split_y", "ground_luma", "font",
)
_PART_BY_LOWER = {part.lower(): part for part in style_mod.PARTS}


# --- paths and low-level helpers ----------------------------------------------------------------


def default_root() -> Path:
    """Default platform catalog directory holding global Style Packs."""
    return data.packs_dir() / "styles"


def _root(packs_root: Path | None) -> Path:
    return Path(packs_root).resolve() if packs_root is not None else default_root().resolve()


def lineage_file(acc_ws: Workspace, board_id: str) -> Path:
    return acc_ws.path("boards", board_id, LINEAGE_JSON)


def manner_file(acc_ws: Workspace, board_id: str) -> Path:
    return acc_ws.path("boards", board_id, MANNER_YAML)


def instructions_file(acc_ws: Workspace, board_id: str) -> Path:
    return acc_ws.path("boards", board_id, INSTRUCTIONS_MD)


def measured_reference(acc_ws: Workspace, board_id: str) -> dict | None:
    """Only offline, subject-free measurements can be used as direct transfer hints."""
    path = acc_ws.path("boards", board_id, RECIPE_BLUEPRINT_JSON)
    if not path.is_file():
        return None
    try:
        doc = acc_ws.read_json(path)
    except ValueError:
        return None
    if (isinstance(doc, dict) and doc.get("status") == "measured_only"
            and isinstance(doc.get("primary_reference"), dict) and doc["primary_reference"].get("sha256")
            and isinstance(doc.get("blueprint"), dict)):
        return doc
    return None


def add_reference_measurement(previous: dict | None, measured: dict) -> dict:
    """Retain the first shot timeline and combine distinct References by content.

    A suggested Manner is opt-in through style learn. Never average shot
    timestamps, infer human acceptance, or change the approved Board here.
    """
    bp, framing, caption = measured["blueprint"], measured["framing"], measured["caption_band"]
    row = {
        "sha256": measured["primary_reference"]["sha256"],
        "cuts_per_min": bp["cuts_per_min"], "median_shot_s": bp["median_shot_s"],
        "split_y": framing.get("split_y"), "face_side": framing.get("face_side"),
        "caption_y": (round((caption["y_top_pct"] + caption["y_bottom_pct"]) / 200, 4)
                      if caption.get("method") == "recurring_contrast" else None),
    }
    samples = {r["sha256"]: r for r in (previous or {}).get("measurements", [])}
    # Preserve region observations on per-source rows across later whole-frame scans.
    prior = samples.get(row["sha256"], {})
    if changes := measured.get("cue_changes") or prior.get("cue_changes"):
        row["cue_changes"] = changes
        measured = {**measured, "cue_changes": changes}
    samples[row["sha256"]] = row
    rows = list(samples.values())
    primary = previous if previous and previous["primary_reference"]["sha256"] != row["sha256"] else measured
    patch: dict = {}
    rates = [r["cuts_per_min"] for r in rows]
    if all(isinstance(rate, (float, int)) and 1 <= rate <= 120 for rate in rates):
        patch["pacing"] = {"cuts_per_minute": round(statistics.median(rates), 2)}
    splits = [r["split_y"] for r in rows]
    if (all(isinstance(y, (float, int)) and SPLIT_Y_MIN <= y <= SPLIT_Y_MAX for y in splits)
            and max(splits) - min(splits) <= 0.04 and len({r["face_side"] for r in rows}) == 1):
        patch["split_y"] = round(statistics.median(splits), 4)
    centers = [r.get("caption_y") for r in rows]
    if (all(isinstance(y, (float, int)) and 0 <= y <= 1 for y in centers)
            and max(centers) - min(centers) <= 0.04):
        patch["captions"] = {"center_y": round(statistics.median(centers), 4)}
    return {**primary, "measurements": rows, "manner_patch": patch}


def _dump_yaml(obj: dict) -> str:
    return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True)


def _format_style_md(head: dict, body: str) -> str:
    return "---\n" + _dump_yaml(head) + "---\n" + body.strip() + "\n"


def _deep_merge(base: dict, patch: dict) -> dict:
    """Recursively merge mapping `patch` into a copy of `base`."""
    merged = copy.deepcopy(base)
    for key, val in patch.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def _normalize_hex(value, field: str) -> str:
    if not isinstance(value, str) or not HEX_RE.fullmatch(value):
        raise Refused(
            fault(
                "shape",
                field,
                f"`{field}` is a 6-digit hex colour such as #2f62f5",
                value,
                f"Provide `{field}` as `#rrggbb`.",
            )
        )
    return value.lower()


def validate_manner(doc, where: str = MANNER_YAML) -> dict:
    if not isinstance(doc, dict):
        raise Refused(fault("shape", where, f"{where} is a YAML mapping", type(doc).__name__, f"Write {where} as key-value pairs."))
    if (errors := shape.faults(doc, MANNER_SCHEMA, what=where)):
        raise Refused(*errors)
    script = doc.get("script")
    if script:
        # Structure only. No episode copy, arbitrary labels, names or transcript.
        rules = data.hook_rules()
        roles = rules.get("script", {}).get("compare_roles", [])
        if "hook_mechanism" in script and script["hook_mechanism"] not in rules["hook_mechanisms"]:
            raise Refused(fault("shape", "script.hook_mechanism", "Unknown hook mechanism.",
                                script["hook_mechanism"], "Choose from " + ", ".join(rules["hook_mechanisms"])))
        last = 0
        for i, beat in enumerate(script["beats"]):
            if beat["role"] not in roles or beat["end"] <= last:
                raise Refused(fault("shape", f"script.beats[{i}]", "Use a story role and increasing end time.",
                                    beat, "Give cumulative seconds. Roles include " + ", ".join(roles)))
            last = beat["end"]
    pacing = doc["pacing"]
    if pacing["shot_seconds_min"] > pacing["shot_seconds_max"]:
        raise Refused(
            fault(
                "shape",
                "pacing.shot_seconds_min",
                "shot_seconds_min does not exceed shot_seconds_max",
                pacing["shot_seconds_min"],
                "Set `pacing.shot_seconds_min` <= `pacing.shot_seconds_max`.",
            )
        )
    normalized = copy.deepcopy(doc)
    normalized["sound"].setdefault("sfx_policy", DEFAULT_SFX_POLICY)
    return normalized


def _normalize_shade(raw: dict, field: str) -> dict:
    """Normalize a `{colour|color, opacity}` scrim/shade override dict."""
    out: dict = {}
    raw_col = raw.get("colour") if raw.get("colour") is not None else raw.get("color")
    if raw_col is not None:
        out["colour"] = _normalize_hex(raw_col, f"{field}.colour")
    if raw.get("opacity") is not None:
        out["opacity"] = round(float(raw["opacity"]), 4)
    return out


def _validate_end_frame_look(raw, field: str = "look.end_frame") -> str | dict:
    """Validate `look.end_frame` as either a mode string or `{mode?, shade?, placement?, logo_px?}`."""
    if isinstance(raw, str):
        if raw not in END_FRAME_MODES:
            raise Refused(
                fault(
                    "shape",
                    field,
                    f"`{field}` is one of the allowed values",
                    raw,
                    f"Set `{field}` to one of: {', '.join(END_FRAME_MODES)}.",
                    allowed=list(END_FRAME_MODES),
                )
            )
        return raw
    if isinstance(raw, dict):
        if (errors := shape.faults(raw, _END_FRAME_OBJ_SCHEMA, field=field, what=field)):
            raise Refused(*errors)
        out = copy.deepcopy(raw)
        out.setdefault("mode", DEFAULT_END_FRAME)
        if isinstance(out.get("shade"), dict):
            out["shade"] = _normalize_shade(out["shade"], f"{field}.shade")
        return out
    raise Refused(
        fault(
            "shape",
            field,
            f"`{field}` is a closing mode name or object with mode/shade/placement/logo_px",
            raw,
            f"Set `{field}` to one of: {', '.join(END_FRAME_MODES)} or an object with `mode` and `shade`.",
            allowed=list(END_FRAME_MODES),
        )
    )


def _validate_style_meta(doc, slug: str, where: str = STYLE_YAML) -> dict:
    if not isinstance(doc, dict):
        raise Refused(fault("shape", where, f"{where} is a YAML mapping", type(doc).__name__, f"Write {where} as key-value pairs."))
    if (errors := shape.faults(doc, STYLE_META_SCHEMA, what=where)):
        raise Refused(*errors)
    if doc["slug"] != slug:
        raise Refused(
            fault(
                "shape",
                "slug",
                "style.yaml slug matches its folder name",
                doc["slug"],
                f"Set `slug` in {where} to `{slug}`.",
            )
        )
    normalized = copy.deepcopy(doc)
    for key in ("accent", "ink", "paper"):
        normalized["look"][key] = _normalize_hex(normalized["look"][key], f"look.{key}")
    if "end_frame" in normalized["look"]:
        normalized["look"]["end_frame"] = _validate_end_frame_look(normalized["look"]["end_frame"], "look.end_frame")
    else:
        normalized["look"]["end_frame"] = DEFAULT_END_FRAME
    if isinstance(normalized["look"].get("end_frame_shade"), dict):
        normalized["look"]["end_frame_shade"] = _normalize_shade(normalized["look"]["end_frame_shade"], "look.end_frame_shade")
    if isinstance((normalized["look"].get("captions") or {}).get("scrim"), dict):
        normalized["look"]["captions"]["scrim"] = _normalize_shade(normalized["look"]["captions"]["scrim"], "look.captions.scrim")
    return normalized


def _pack_files(pack_dir: Path) -> list[tuple[str, Path]]:
    """Sorted list of `(relative_posix, path)` for all real files confined inside `pack_dir`."""
    resolved_root = pack_dir.resolve()
    found: list[tuple[str, Path]] = []
    for current, dirs, filenames in os.walk(resolved_root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_NAMES and not d.startswith("."))
        cur_path = Path(current)
        for fname in sorted(filenames):
            if fname in IGNORED_NAMES or fname.startswith("."):
                continue
            fpath = cur_path / fname
            resolved_file = fpath.resolve()
            try:
                resolved_file.relative_to(resolved_root)
            except ValueError:
                raise Refused(
                    fault(
                        "file",
                        fname,
                        "every file in a style pack stays confined inside the pack directory",
                        fname,
                        "Remove symlinks pointing outside the style pack folder.",
                    )
                ) from None
            if resolved_file.is_file():
                rel = fpath.relative_to(resolved_root).as_posix()
                found.append((rel, resolved_file))
    found.sort(key=lambda pair: pair[0])
    return found


def _moodboard_images(pack_dir: Path) -> list[str]:
    """Relative POSIX paths of real moodboard image files under `moodboard/`."""
    mb_dir = pack_dir / MOODBOARD_DIR
    if not mb_dir.is_dir():
        return []
    out: list[str] = []
    for rel, _ in _pack_files(pack_dir):
        if rel.startswith(f"{MOODBOARD_DIR}/") and Path(rel).suffix.lower() in IMAGE_EXTS:
            out.append(rel)
    return out


def _available_slugs(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    slugs = []
    for child in sorted(root.iterdir()):
        if child.is_dir() and SLUG_RE.fullmatch(child.name):
            if (child / STYLE_YAML).is_file() and (child / STYLE_MD).is_file():
                slugs.append(child.name)
    return slugs


def _compose_parts(parts: dict[str, str]) -> str:
    """Format style parts in canonical order, preserving explicitly provided keys."""
    ordered = [part for part in style_mod.PARTS if part in parts]
    extra = [key for key in parts if key not in style_mod.PARTS]
    return "\n\n".join(f"## {name}\n{parts[name]}" for name in [*ordered, *extra])


def _default_look() -> dict:
    """Derive starter look tokens dynamically from platform kit data."""
    kit_page = data.page(data.STILL)
    kit_look = kit_page["look"]
    default_font = kit_page["type"]["display"]
    return {
        "accent": kit_look["accent"].lower(),
        "ink": kit_look["ink"].lower(),
        "paper": kit_look["paper"].lower(),
        "feel": "clean focused modern",
        "end_frame": DEFAULT_END_FRAME,
        "captions": {
            "words": 3,
            "ground": "box",
            "stress": "chip",
            "font": default_font,
            "weight": 760,
        },
        "panel": {"corner": 24},
    }


def _default_manner() -> dict:
    return {
        "version": MANNER_VERSION,
        "pacing": {
            "cuts_per_minute": 18,
            "shot_seconds_min": 1.8,
            "shot_seconds_max": 4.5,
            "pause_max_s": 0.25,
        },
        "captions": {
            "enabled": True,
            "words_per_block": 3,
            "style": "boxed-chip",
            "position": "lower-safe",
        },
        "transitions": {
            "default": "hard-cut",
            "cover_rush_s": 0.8,
            "cover_settle_s": 2.0,
        },
        "sound": {
            "music_energy": "medium",
            "duck_db": -16,
            "master_lufs": -14,
            "sfx_policy": DEFAULT_SFX_POLICY,
        },
        "hooks": {
            "max_words": 10,
            "preferred_kinds": ["curiosity-gap", "bold-claim", "visual-proof"],
        },
    }


def _default_instructions(title: str, summary: str) -> str:
    return (
        f"# {title} Playbook\n\n"
        f"## Audience & Goal\n{summary}\n\n"
        "## Hook & Structure\n"
        "- Open with a clear focal subject and strong opening question or claim.\n"
        "- Build through concrete visual beats and end with a concise closing takeaway.\n\n"
        "## Visual & Composition\n"
        "- Keep visual framing consistent with the board style and inside platform safe zones.\n"
        "- Maintain stable lighting and coherent environments across consecutive shots.\n\n"
        "## Editing & Pacing\n"
        "- Match cut cadence, caption blocks, and audio ducking to `manner.yaml`.\n\n"
        "## Guardrails\n"
        "- Keep text legible on mobile screens and never break safe-area boundaries.\n"
    )


def _default_moodboard_readme(slug: str) -> str:
    return (
        f"# {slug} Moodboard References\n\n"
        "Add `.png`, `.jpg`, or `.webp` visual anchor frames to this folder.\n"
        "All image files stored here are copied into a forked board's `references/` directory.\n"
    )


# --- 1. pack_digest -----------------------------------------------------------------------------


def pack_digest(pack_dir: Path) -> str:
    """Deterministic SHA-256 hex digest covering every file path and byte inside a Style Pack."""
    target = Path(pack_dir)
    if not target.is_dir():
        raise Refused(
            fault(
                "reference",
                "pack_dir",
                "pack_dir is an existing style pack directory",
                str(pack_dir),
                "Provide the path to a valid style pack folder.",
            )
        )
    hasher = hashlib.sha256()
    for rel, path in _pack_files(target):
        raw = path.read_bytes()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(str(len(raw)).encode("ascii"))
        hasher.update(b"\x00")
        hasher.update(raw)
        hasher.update(b"\x00")
    return hasher.hexdigest()


# --- 2. load_pack & 3. list_packs ---------------------------------------------------------------


def load_pack(slug: str, packs_root: Path | None = None) -> dict:
    """Load and validate one Style Pack from `packs_root` (or the default catalog).

    Validates `style.yaml`, `style.md`, `manner.yaml`, `INSTRUCTIONS.md`, moodboard image list,
    and computes the deterministic `sha256` digest. Raises `Refused` with `allowed` if missing.
    """
    root = _root(packs_root)
    available = _available_slugs(root)
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug) or slug not in available:
        fix = (
            f"Use one of: {', '.join(available)}."
            if available
            else "Add or sync at least one valid style pack to the catalog first."
        )
        raise Refused(
            fault(
                "reference",
                "slug",
                "slug names a valid style pack in the catalog",
                slug,
                fix,
                allowed=available,
            )
        )
    pack_dir = (root / slug).resolve()

    # 1. style.yaml
    style_yaml_path = pack_dir / STYLE_YAML
    try:
        raw_meta = yaml.safe_load(style_yaml_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise Refused(
            fault("shape", STYLE_YAML, "style.yaml is valid UTF-8 YAML", str(exc), f"Repair {slug}/{STYLE_YAML}.")
        ) from None
    meta = _validate_style_meta(raw_meta, slug, where=f"{slug}/{STYLE_YAML}")

    # 2. style.md
    style_md_path = pack_dir / STYLE_MD
    try:
        style_doc = data.parse(style_md_path)
    except (OSError, UnicodeDecodeError, AttributeError, TypeError, ValueError, yaml.YAMLError):
        raise Refused(
            fault(
                "shape",
                STYLE_MD,
                "style.md has YAML frontmatter between --- lines and a body",
                f"{slug}/{STYLE_MD}",
                f"Repair frontmatter and sections in {slug}/{STYLE_MD}.",
            )
        ) from None
    if style_doc.get("style") != slug:
        raise Refused(
            fault(
                "shape",
                f"{STYLE_MD}.style",
                "style.md frontmatter `style` matches its folder slug",
                style_doc.get("style"),
                f"Set `style: {slug}` in {slug}/{STYLE_MD}.",
            )
        )
    for req_key in ("title", "evidence"):
        if not str(style_doc.get(req_key) or "").strip():
            raise Refused(
                fault(
                    "shape",
                    f"{STYLE_MD}.{req_key}",
                    f"style.md frontmatter holds non-empty `{req_key}`",
                    style_doc.get(req_key),
                    f"Add `{req_key}` to {slug}/{STYLE_MD}.",
                )
            )
    raw_tier = style_doc.get("realism_tier")
    if raw_tier is not None and (not isinstance(raw_tier, str) or raw_tier not in prompt.REALISM_TIERS):
        raise Refused(
            fault(
                "shape",
                f"{STYLE_MD}.realism_tier",
                f"style.md frontmatter `realism_tier` is one of: {', '.join(prompt.REALISM_TIERS)}",
                raw_tier,
                f"Set `realism_tier` in {slug}/{STYLE_MD} to one of: {', '.join(prompt.REALISM_TIERS)}.",
                allowed=list(prompt.REALISM_TIERS),
            )
        )
    raw_grammar = style_doc.get("production_grammar")
    if raw_grammar is not None and (not isinstance(raw_grammar, str) or raw_grammar not in PRODUCTION_GRAMMARS):
        raise Refused(
            fault(
                "shape",
                f"{STYLE_MD}.production_grammar",
                f"style.md frontmatter `production_grammar` is one of: {', '.join(PRODUCTION_GRAMMARS)}",
                raw_grammar,
                f"Set `production_grammar` in {slug}/{STYLE_MD} to one of: {', '.join(PRODUCTION_GRAMMARS)}.",
                allowed=list(PRODUCTION_GRAMMARS),
            )
        )
    if (word_errors := style_mod.check(style_doc["body"], needs=prompt.LOOK)):
        raise Refused(*word_errors)

    # 3. manner.yaml
    manner_path = pack_dir / MANNER_YAML
    if not manner_path.is_file():
        raise Refused(
            fault("file", MANNER_YAML, "a style pack includes manner.yaml", None, f"Add {slug}/{MANNER_YAML}.")
        )
    try:
        raw_manner = yaml.safe_load(manner_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise Refused(
            fault("shape", MANNER_YAML, "manner.yaml is valid UTF-8 YAML", str(exc), f"Repair {slug}/{MANNER_YAML}.")
        ) from None
    manner_doc = validate_manner(raw_manner, where=f"{slug}/{MANNER_YAML}")

    # 4. INSTRUCTIONS.md
    instr_path = pack_dir / INSTRUCTIONS_MD
    if not instr_path.is_file():
        raise Refused(
            fault("file", INSTRUCTIONS_MD, "a style pack includes INSTRUCTIONS.md", None, f"Add {slug}/{INSTRUCTIONS_MD}.")
        )
    try:
        instructions_text = instr_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(
            fault("file", INSTRUCTIONS_MD, "INSTRUCTIONS.md is valid UTF-8 text", str(exc), f"Repair {slug}/{INSTRUCTIONS_MD}.")
        ) from None
    if not instructions_text.strip():
        raise Refused(
            fault("shape", INSTRUCTIONS_MD, "INSTRUCTIONS.md is not empty", "", f"Write playbook guidance in {slug}/{INSTRUCTIONS_MD}.")
        )

    moodboard = _moodboard_images(pack_dir)
    digest = pack_digest(pack_dir)
    recipe_bp: dict | None = None
    recipe_path = pack_dir / RECIPE_BLUEPRINT_JSON
    if recipe_path.is_file():
        try:
            loaded_bp = json.loads(recipe_path.read_text(encoding="utf-8"))
            if isinstance(loaded_bp, dict):
                recipe_bp = loaded_bp
        except (OSError, ValueError):
            recipe_bp = None

    resolved_grammar = (
        raw_grammar
        or meta.get("production_grammar")
        or meta["defaults"].get("production_grammar")
        or manner_doc.get("production_grammar")
        or ""
    )

    return {
        "slug": slug,
        "version": meta["version"],
        "title": meta["title"],
        "summary": meta["summary"],
        "channels": list(meta["channels"]),
        "look": meta["look"],
        "defaults": meta["defaults"],
        "style_yaml": meta,
        "style_md": {
            "title": str(style_doc.get("title", meta["title"])),
            "evidence": str(style_doc.get("evidence", "")),
            "start": bool(style_doc.get("start") is True),
            "medium": str(style_doc.get("medium") or ""),
            "realism_tier": str(raw_tier or meta["defaults"].get("realism_tier") or ""),
            "production_grammar": str(resolved_grammar),
            "body": style_doc["body"],
            "parts": prompt.parts(style_doc["body"]),
        },
        "manner": manner_doc,
        "instructions": instructions_text,
        **({"recipe_blueprint": recipe_bp} if recipe_bp is not None else {}),
        "moodboard": moodboard,
        "sha256": digest,
    }


def list_packs(packs_root: Path | None = None) -> list[dict]:
    """Return a compact progressive-disclosure index of every valid Style Pack in the catalog."""
    root = _root(packs_root)
    out: list[dict] = []
    for slug in _available_slugs(root):
        pack = load_pack(slug, packs_root=root)
        out.append({
            "slug": pack["slug"],
            "version": pack["version"],
            "title": pack["title"],
            "summary": pack["summary"],
            "channels": list(pack["channels"]),
            "aspect": pack["defaults"]["aspect"],
            "presenter_mode": pack["defaults"]["presenter_mode"],
            "feel": pack["look"]["feel"],
            "accent": pack["look"]["accent"],
            "ink": pack["look"]["ink"],
            "paper": pack["look"]["paper"],
            "moodboard_count": len(pack["moodboard"]),
            "sha256": pack["sha256"],
        })
    return out


# --- 4. fork_pack -------------------------------------------------------------------------------


def fork_pack(
    ws: Workspace,
    account_id: str,
    slug: str,
    *,
    name: str | None = None,
    packs_root: Path | None = None,
) -> dict:
    """Fork a global Style Pack into an isolated Board owned by `account_id` (ADR-0002).

    Copies style.md, style/look.json, manner.yaml, INSTRUCTIONS.md, moodboard images into
    `references/`, writes schema-valid `board.json` and `lineage.json`, and sets
    `default_board` on the Account if none is assigned yet.
    """
    top = ws.top
    acc = accounts.get(top, account_id)
    root = _root(packs_root)
    pack = load_pack(slug, packs_root=root)
    pack_dir = (root / slug).resolve()

    board_name = (name if name is not None else pack["title"]).strip()
    if not board_name:
        raise Refused(fault("shape", "name", "board name is not empty", name, "Provide a non-empty board name."))

    acc_ws = top.for_account(account_id)
    board_id = acc_ws.mint("boards", "b")
    at, by = workspace.now(), top.who()["user"]
    written: list[Path] = []

    with acc_ws.lease(f"boards/{board_id}"):
        # 1. Copy any real moodboard images into boards/<board_id>/references/
        references_rows: list[dict] = []
        style_pictures: list[str] = []
        look_from: list[dict] = []
        used_names: set[str] = set()
        seen_shas: set[str] = set()

        for rel in pack["moodboard"]:
            src = (pack_dir / rel).resolve()
            blob = src.read_bytes()
            sha = hashlib.sha256(blob).hexdigest()
            if sha in seen_shas:
                continue
            seen_shas.add(sha)

            detected = media.whole(blob)
            ext = media.PICTURES[detected] if detected else src.suffix.lower().lstrip(".")
            stem = re.sub(r"[^a-zA-Z0-9._-]", "_", src.stem) or sha[:8]
            candidate = f"{stem}.{ext}"
            if candidate in used_names:
                candidate = f"{stem}-{sha[:8]}.{ext}"
            used_names.add(candidate)

            rel_in_board = f"references/{candidate}"
            dest_path = acc_ws.write(acc_ws.path("boards", board_id, rel_in_board), blob)
            written.append(dest_path)
            style_pictures.append(rel_in_board)
            look_from.append({"file": acc_ws.rel(dest_path), "sha256": sha})
            references_rows.append({
                "id": f"r-{sha[:8]}",
                "kind": "picture",
                "shows": files.LOOK_REFERENCE,
                "file": rel_in_board,
                "sha256": sha,
                "source": f"catalog: {slug}/{rel}",
                "rights": "licensed",
                "by": by,
                "at": at,
            })

        # 2. Write style.md
        look_cfg = pack["look"]
        tier = pack["style_md"].get("realism_tier") or pack["defaults"].get("realism_tier")
        grammar = (
            pack["style_md"].get("production_grammar")
            or pack["style_yaml"].get("production_grammar")
            or pack["defaults"].get("production_grammar")
        )
        style_head = {
            "version": files.STYLE_VERSION,
            "title": pack["style_md"]["title"],
            **({"medium": pack["style_md"]["medium"]} if pack["style_md"].get("medium") else {}),
            **({"realism_tier": tier} if tier else {}),
            **({"production_grammar": grammar} if grammar else {}),
            "pictures": style_pictures,
            "graphics": {
                "accent": look_cfg["accent"],
                "ink": look_cfg["ink"],
                "paper": look_cfg["paper"],
                "feel": look_cfg["feel"],
                **({"surface": look_cfg["surface"]} if look_cfg.get("surface") else {}),
                "end_frame": copy.deepcopy(look_cfg.get("end_frame", DEFAULT_END_FRAME)),
                **({"end_frame_shade": copy.deepcopy(look_cfg["end_frame_shade"])} if look_cfg.get("end_frame_shade") else {}),
                **(
                    {"split_y": round(float(look_cfg["split_y"] if look_cfg.get("split_y") is not None else pack["defaults"]["split_y"]), 4)}
                    if (look_cfg.get("split_y") is not None or pack["defaults"].get("split_y") is not None)
                    else {}
                ),
                **({"ground_luma": round(float(look_cfg["ground_luma"]), 2)} if look_cfg.get("ground_luma") is not None else {}),
                "captions": copy.deepcopy(look_cfg["captions"]),
                "panel": copy.deepcopy(look_cfg["panel"]),
            },
            "derived_from": {
                "pack": slug,
                "version": pack["version"],
                "sha256": pack["sha256"],
            },
        }
        written.append(acc_ws.write(files.style_file(acc_ws, board_id), _format_style_md(style_head, pack["style_md"]["body"])))

        # 3. Write style/look.json (strictly matching core/files.py LOOK schema)
        colours = list(dict.fromkeys([look_cfg["accent"], look_cfg["ink"], look_cfg["paper"]]))
        look_doc = {
            "version": files.LOOK_VERSION,
            "accent": look_cfg["accent"],
            "ink": look_cfg["ink"],
            "paper": look_cfg["paper"],
            "colours": colours,
            "from": look_from,
            "round": 0,
        }
        written.append(files.save_look(acc_ws, board_id, look_doc))

        # 4. Write manner.yaml and INSTRUCTIONS.md
        written.append(acc_ws.write(manner_file(acc_ws, board_id), _dump_yaml(pack["manner"])))
        written.append(acc_ws.write(instructions_file(acc_ws, board_id), pack["instructions"]))

        # 5. Compute fingerprint of the forked style.md (+ copied pictures) and write valid board.json
        base_style_name = data.start_style()
        current_style = style_mod.of(acc_ws, {"id": board_id, "style": base_style_name})
        style_seen = current_style["seen"]
        board_rec = {
            "version": files.BOARD_VERSION,
            "id": board_id,
            "name": board_name,
            "style": base_style_name,
            "references": references_rows,
            "decisions": [{
                "item": files.STYLE,
                "decision": "approve",
                "seen": style_seen,
                "said": f"forked from catalog pack {slug}@{pack['version']}",
                "how": "fork",
                "by": by,
                "at": at,
            }],
            "by": by,
            "at": at,
        }
        written.append(files.save_board(acc_ws, board_rec))

        # 6. Write lineage.json
        lineage = {
            "version": LINEAGE_VERSION,
            "derived_from": {
                "pack": slug,
                "version": pack["version"],
                "sha256": pack["sha256"],
            },
            "forked_at": at,
            "customized": [],
        }
        written.append(acc_ws.write_json(lineage_file(acc_ws, board_id), lineage))

    default_board_set = False
    if not acc.get("default_board"):
        accounts.update(top, account_id, default_board=board_id)
        default_board_set = True

    return {
        "account": account_id,
        "board": board_id,
        "name": board_name,
        "style_seen": style_seen,
        "derived_from": lineage["derived_from"],
        "lineage": lineage,
        "references": references_rows,
        "default_board_set": default_board_set,
        "files": [top.rel(p) for p in written],
    }


# --- 5. patch_board -----------------------------------------------------------------------------


def patch_board(
    ws: Workspace,
    account_id: str,
    board_id: str,
    *,
    style_parts: dict[str, str] | None = None,
    manner_patch: dict | None = None,
    look_patch: dict | None = None,
    instructions: str | None = None,
    approve: bool = False,
    reason: str = "",
) -> dict:
    """Agent-native direct adaptation of a Board's style, manner, look, or instructions (ADR-0008).

    Validates all supplied patches before mutating any file:
    - `style_parts`: validated through `core.style.check`
    - `manner_patch`: deep-merged into `manner.yaml` and validated against `MANNER_SCHEMA`
    - `look_patch`: validates `#rrggbb` hexes and updates `style/look.json` (and `style.md` graphics)
    - `instructions`: replaces `INSTRUCTIONS.md` with non-empty text
    - `approve`: when True, appends an approval decision on the updated style fingerprint;
      when False, leaves `board.json` decisions intact so style edits remain trackable as stale.
    """
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    files.board(acc_ws, board_id)

    if style_parts is None and manner_patch is None and look_patch is None and instructions is None:
        raise Refused(
            fault(
                "shape",
                "patch",
                "at least one of style_parts, manner_patch, look_patch, or instructions is given",
                None,
                "Provide one or more patch arguments to update the board.",
            )
        )

    with acc_ws.lease(f"boards/{board_id}"):
        board = files.board(acc_ws, board_id)
        at, by = workspace.now(), top.who()["user"]

        # Read existing files needed for validation
        s_path = files.style_file(acc_ws, board_id)
        if s_path.is_file():
            existing_style_doc = data.parse(s_path)
            existing_style_head = {k: v for k, v in existing_style_doc.items() if k != "body"}
            existing_style_body = existing_style_doc["body"]
        else:
            shipped = data.style(board["style"]) or {}
            replacing_start = style_parts is not None and board["style"] == data.start_style()
            existing_style_head = {
                "version": files.STYLE_VERSION,
                "title": str(board["name"]) if replacing_start else str(shipped.get("title", board["name"])),
                **({"medium": shipped["medium"]} if shipped.get("medium") and not replacing_start else {}),
                **({"realism_tier": shipped["realism_tier"]} if shipped.get("realism_tier") else {}),
                **({"production_grammar": shipped["production_grammar"]} if shipped.get("production_grammar") else {}),
                "pictures": [],
            }
            existing_style_body = str(shipped.get("body", ""))

        new_style_head = copy.deepcopy(existing_style_head)
        if style_parts is not None and board["style"] == data.start_style():
            shipped_start = data.style(board["style"]) or {}
            if new_style_head.get("title") == shipped_start.get("title"):
                new_style_head["title"] = str(board["name"])
            if not s_path.is_file() and new_style_head.get("medium") == shipped_start.get("medium"):
                new_style_head.pop("medium", None)
        new_style_body = existing_style_body
        write_style_md = False
        changed_parts: list[str] = []

        # --- Validate style_parts ---
        if style_parts is not None:
            if not isinstance(style_parts, dict) or not style_parts:
                raise Refused(
                    fault(
                        "shape",
                        "style_parts",
                        "style_parts is a non-empty mapping of style section names to text",
                        style_parts,
                        f"Provide keys from: {', '.join(style_mod.PARTS)}.",
                        allowed=list(style_mod.PARTS),
                    )
                )
            merged_parts = prompt.parts(existing_style_body)
            for raw_key, raw_val in style_parts.items():
                if not isinstance(raw_key, str) or not isinstance(raw_val, str):
                    raise Refused(
                        fault(
                            "shape",
                            f"style_parts.{raw_key}",
                            "each style part key and value is a string",
                            raw_val,
                            "Supply text strings for every style section.",
                        )
                    )
                canonical = _PART_BY_LOWER.get(raw_key.strip().lower(), raw_key.strip())
                if canonical not in style_mod.PARTS:
                    raise Refused(
                        fault(
                            "shape",
                            f"style_parts.{raw_key}",
                            "a style has only its fixed parts",
                            raw_key,
                            f"Use one of: {', '.join(style_mod.PARTS)}.",
                            allowed=list(style_mod.PARTS),
                        )
                    )
                merged_parts[canonical] = raw_val.strip()

            composed = _compose_parts(merged_parts)
            if (errors := style_mod.check(composed, needs=prompt.LOOK)):
                raise Refused(*errors)
            new_style_body = composed
            write_style_md = True
            changed_parts.append("style")

        # --- Validate manner_patch ---
        new_manner: dict | None = None
        if manner_patch is not None:
            if not isinstance(manner_patch, dict) or not manner_patch:
                raise Refused(
                    fault(
                        "shape",
                        "manner_patch",
                        "manner_patch is a non-empty mapping",
                        manner_patch,
                        "Provide nested manner keys to merge into manner.yaml.",
                    )
                )
            m_path = manner_file(acc_ws, board_id)
            if m_path.is_file():
                try:
                    existing_manner = yaml.safe_load(m_path.read_text(encoding="utf-8")) or {}
                except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
                    raise Refused(
                        fault("shape", MANNER_YAML, "manner.yaml is valid YAML", str(exc), "Repair manner.yaml before patching.")
                    ) from None
            else:
                existing_manner = _default_manner()
            merged_manner = _deep_merge(existing_manner, manner_patch)
            captions = manner_patch.get("captions")
            if isinstance(captions, dict) and "position" in captions and "center_y" not in captions:
                merged_manner["captions"].pop("center_y", None)
            new_manner = validate_manner(merged_manner, where=MANNER_YAML)
            changed_parts.append("manner")

        # --- Validate look_patch ---
        new_look: dict | None = None
        if look_patch is not None:
            if not isinstance(look_patch, dict) or not look_patch:
                raise Refused(
                    fault(
                        "shape",
                        "look_patch",
                        "look_patch is a non-empty mapping",
                        look_patch,
                        f"Provide keys from: {', '.join(LOOK_PATCH_KEYS)}.",
                        allowed=list(LOOK_PATCH_KEYS),
                    )
                )
            unknown_keys = [k for k in look_patch if k not in LOOK_PATCH_KEYS]
            if unknown_keys:
                raise Refused(
                    fault(
                        "shape",
                        f"look_patch.{unknown_keys[0]}",
                        "look_patch uses only allowed look keys",
                        unknown_keys[0],
                        f"Use keys from: {', '.join(LOOK_PATCH_KEYS)}.",
                        allowed=list(LOOK_PATCH_KEYS),
                    )
                )
            l_path = files.look_file(acc_ws, board_id)
            if l_path.is_file():
                try:
                    existing_look = acc_ws.read_json(l_path)
                except ValueError:
                    existing_look = None
            else:
                existing_look = None
            if not isinstance(existing_look, dict) or shape.faults(existing_look, files.LOOK):
                kit_look = data.page(data.STILL)["look"]
                existing_look = {
                    "version": files.LOOK_VERSION,
                    "accent": kit_look["accent"].lower(),
                    "ink": kit_look["ink"].lower(),
                    "paper": kit_look["paper"].lower(),
                    "colours": [kit_look["accent"].lower(), kit_look["ink"].lower(), kit_look["paper"].lower()],
                    "from": [],
                    "round": 0,
                }
            updated_look = copy.deepcopy(existing_look)
            for key in ("accent", "ink", "paper"):
                if key in look_patch:
                    updated_look[key] = _normalize_hex(look_patch[key], f"look_patch.{key}")
            if "theme" in look_patch:
                raw_theme = str(look_patch["theme"] or "").strip().lower()
                if raw_theme not in ("dark", "light"):
                    raise Refused(fault("shape", "look_patch.theme", "`look_patch.theme` must be `dark` or `light`",
                                        look_patch["theme"], "Set `look_patch.theme` to `dark` or `light`.", allowed=["dark", "light"]))
                updated_look["theme"] = raw_theme
            if "font" in look_patch:
                if look_patch["font"] not in data.fonts():
                    raise Refused(fault("reference", "look_patch.font", "a font of the shelf", look_patch["font"], f"Use one of: {', '.join(data.fonts())}.", allowed=data.fonts()))
                updated_look["font"] = look_patch["font"]
            if "colours" in look_patch:
                raw_colours = look_patch["colours"]
                if not isinstance(raw_colours, list) or not raw_colours:
                    raise Refused(
                        fault(
                            "shape",
                            "look_patch.colours",
                            "look_patch.colours is a non-empty list of #rrggbb hexes",
                            raw_colours,
                            "Provide a list of 6-digit hex colours.",
                        )
                    )
                updated_look["colours"] = [
                    _normalize_hex(c, f"look_patch.colours[{idx}]") for idx, c in enumerate(raw_colours)
                ]
            else:
                extras = [c for c in updated_look.get("colours", []) if c not in (updated_look["accent"], updated_look["ink"], updated_look["paper"])]
                updated_look["colours"] = list(dict.fromkeys([updated_look["accent"], updated_look["ink"], updated_look["paper"], *extras]))
            if (look_errors := shape.faults(updated_look, files.LOOK, what="look.json")):
                raise Refused(*look_errors)

            # Mirror extended look tokens (feel, captions, panel) + hex colours into style.md frontmatter
            graphics = dict(new_style_head.get("graphics") or {})
            for key in ("accent", "ink", "paper"):
                graphics[key] = updated_look[key]
            if "font" in look_patch and graphics.get("captions"):
                graphics["captions"] = {**graphics["captions"], "font": look_patch["font"]}
            if "feel" in look_patch:
                if not isinstance(look_patch["feel"], str) or not look_patch["feel"].strip():
                    raise Refused(fault("shape", "look_patch.feel", "feel is a non-empty string", look_patch["feel"], "Give a short mood phrase."))
                graphics["feel"] = look_patch["feel"].strip()
            if "surface" in look_patch:
                sf_schema = STYLE_META_SCHEMA["properties"]["look"]["properties"]["surface"]
                if (sf_errors := shape.faults(look_patch["surface"], sf_schema, field="look_patch.surface", what="look_patch.surface")):
                    raise Refused(*sf_errors)
                graphics["surface"] = look_patch["surface"]
            if "end_frame" in look_patch:
                raw_ef = look_patch["end_frame"]
                if isinstance(raw_ef, dict):
                    existing_ef = graphics.get("end_frame")
                    base_ef = copy.deepcopy(existing_ef) if isinstance(existing_ef, dict) else (
                        {"mode": existing_ef} if isinstance(existing_ef, str) and existing_ef in END_FRAME_MODES else {}
                    )
                    merged_ef = _deep_merge(base_ef, raw_ef)
                    graphics["end_frame"] = _validate_end_frame_look(merged_ef, "look_patch.end_frame")
                else:
                    graphics["end_frame"] = _validate_end_frame_look(raw_ef, "look_patch.end_frame")
            if "end_frame_shade" in look_patch:
                if (efs_errors := shape.faults(look_patch["end_frame_shade"], _SHADE_SCHEMA, field="look_patch.end_frame_shade", what="look_patch.end_frame_shade")):
                    raise Refused(*efs_errors)
                graphics["end_frame_shade"] = _normalize_shade(look_patch["end_frame_shade"], "look_patch.end_frame_shade")
            if "split_y" in look_patch:
                sy_schema = STYLE_META_SCHEMA["properties"]["look"]["properties"]["split_y"]
                if (sy_errors := shape.faults(look_patch["split_y"], sy_schema, field="look_patch.split_y", what="look_patch.split_y")):
                    raise Refused(*sy_errors)
                graphics["split_y"] = round(float(look_patch["split_y"]), 4)
            if "ground_luma" in look_patch:
                gl_schema = STYLE_META_SCHEMA["properties"]["look"]["properties"]["ground_luma"]
                if (gl_errors := shape.faults(look_patch["ground_luma"], gl_schema, field="look_patch.ground_luma", what="look_patch.ground_luma")):
                    raise Refused(*gl_errors)
                graphics["ground_luma"] = round(float(look_patch["ground_luma"]), 2)
            if "captions" in look_patch:
                merged_cap = _deep_merge(graphics.get("captions") or _default_look()["captions"], look_patch["captions"])
                cap_schema = STYLE_META_SCHEMA["properties"]["look"]["properties"]["captions"]
                if (cap_errors := shape.faults(merged_cap, cap_schema, field="look_patch.captions", what="look_patch.captions")):
                    raise Refused(*cap_errors)
                if isinstance(merged_cap.get("scrim"), dict):
                    merged_cap["scrim"] = _normalize_shade(merged_cap["scrim"], "look_patch.captions.scrim")
                graphics["captions"] = merged_cap
            if "panel" in look_patch:
                merged_panel = _deep_merge(graphics.get("panel") or _default_look()["panel"], look_patch["panel"])
                panel_schema = STYLE_META_SCHEMA["properties"]["look"]["properties"]["panel"]
                if (panel_errors := shape.faults(merged_panel, panel_schema, field="look_patch.panel", what="look_patch.panel")):
                    raise Refused(*panel_errors)
                graphics["panel"] = merged_panel
            new_style_head["graphics"] = graphics
            if s_path.is_file() or write_style_md or any(k in look_patch for k in ("feel", "surface", "end_frame", "end_frame_shade", "captions", "panel", "split_y", "ground_luma")):
                write_style_md = True
            new_look = updated_look
            changed_parts.append("look")

        # --- Validate instructions ---
        new_instructions: str | None = None
        if instructions is not None:
            if not isinstance(instructions, str) or not instructions.strip():
                raise Refused(
                    fault("shape", "instructions", "instructions is non-empty text", instructions, "Provide updated playbook text.")
                )
            new_instructions = instructions if instructions.endswith("\n") else instructions + "\n"
            changed_parts.append("instructions")

        # --- All checks passed: commit files atomically ---
        written: list[Path] = []
        if write_style_md:
            written.append(acc_ws.write(s_path, _format_style_md(new_style_head, new_style_body)))
        if new_manner is not None:
            written.append(acc_ws.write(manner_file(acc_ws, board_id), _dump_yaml(new_manner)))
        if new_look is not None:
            written.append(files.save_look(acc_ws, board_id, new_look))
        if new_instructions is not None:
            written.append(acc_ws.write(instructions_file(acc_ws, board_id), new_instructions))

        current_style = style_mod.of(acc_ws, board)
        style_seen = current_style["seen"]
        if approve:
            board["decisions"].append({
                "item": files.STYLE,
                "decision": "approve",
                "seen": style_seen,
                "said": reason.strip() or "approved direct board patch",
                "how": "patch",
                "by": by,
                "at": at,
            })
            written.append(files.save_board(acc_ws, board))

        approvals = [d for d in board["decisions"] if not (d["item"] == files.STYLE and d["decision"] == "redo" and "file" in d)]
        style_state = files.state(approvals, files.STYLE, style_seen)

        # Update lineage.json
        lin_path = lineage_file(acc_ws, board_id)
        if lin_path.is_file():
            try:
                lineage = acc_ws.read_json(lin_path)
            except ValueError:
                lineage = {"version": LINEAGE_VERSION, "derived_from": None, "forked_at": None, "customized": []}
        else:
            lineage = {"version": LINEAGE_VERSION, "derived_from": None, "forked_at": None, "customized": []}

        customized = list(lineage.get("customized") or [])
        for part in changed_parts:
            if part not in customized:
                customized.append(part)
        lineage["customized"] = customized
        patches = list(lineage.get("patches") or [])
        entry = {"at": at, "by": by, "parts": list(changed_parts)}
        if reason.strip():
            entry["reason"] = reason.strip()
        patches.append(entry)
        lineage["patches"] = patches
        written.append(acc_ws.write_json(lin_path, lineage))

    return {
        "account": account_id,
        "board": board_id,
        "changed": changed_parts,
        "style_seen": style_seen,
        "style_state": style_state,
        "customized": list(lineage["customized"]),
        "lineage": lineage,
        "files": [top.rel(p) for p in written],
    }


# --- 6. check_upstream --------------------------------------------------------------------------


def check_upstream(
    ws: Workspace,
    account_id: str,
    board_id: str,
    packs_root: Path | None = None,
) -> dict:
    """Compare a forked Board's `lineage.json` against the upstream global Style Pack without mutating the Board."""
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    files.board(acc_ws, board_id)

    lin_path = lineage_file(acc_ws, board_id)
    if not lin_path.is_file():
        return {
            "status": "detached",
            "account": account_id,
            "board": board_id,
            "derived_from": None,
            "upstream": None,
            "customized": [],
        }
    try:
        lineage = acc_ws.read_json(lin_path)
    except ValueError:
        return {
            "status": "detached",
            "account": account_id,
            "board": board_id,
            "derived_from": None,
            "upstream": None,
            "customized": [],
        }

    derived = lineage.get("derived_from") if isinstance(lineage, dict) else None
    customized = list(lineage.get("customized") or []) if isinstance(lineage, dict) else []
    if not isinstance(derived, dict) or not derived.get("pack"):
        return {
            "status": "detached",
            "account": account_id,
            "board": board_id,
            "derived_from": None,
            "upstream": None,
            "customized": customized,
        }

    pack_slug = str(derived["pack"])
    try:
        upstream = load_pack(pack_slug, packs_root=packs_root)
    except Refused:
        return {
            "status": "detached",
            "account": account_id,
            "board": board_id,
            "derived_from": derived,
            "upstream": None,
            "customized": customized,
        }

    same = upstream["sha256"] == derived.get("sha256") and upstream["version"] == derived.get("version")
    return {
        "status": "up_to_date" if same else "update_available",
        "account": account_id,
        "board": board_id,
        "derived_from": derived,
        "upstream": {
            "pack": upstream["slug"],
            "version": upstream["version"],
            "sha256": upstream["sha256"],
        },
        "customized": customized,
    }


# --- 7. draft_pack ------------------------------------------------------------------------------


def draft_pack(
    dest_root: Path,
    *,
    slug: str,
    title: str,
    summary: str,
    drawn: str,
    colours: str,
    finish: str,
    avoid: str = "",
    channels: list[str] | None = None,
    look: dict | None = None,
    manner: dict | None = None,
    instructions: str = "",
    evidence: str = "Drafted from references",
    moodboard_files: list[Path] | None = None,
    overwrite: bool = False,
    realism_tier: str | None = None,
    production_grammar: str | None = None,
) -> dict:
    """Validate inputs and scaffold a complete, gate-valid 1-folder Style Pack in `dest_root / slug`."""
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise Refused(
            fault(
                "shape",
                "slug",
                "slug is kebab-case using lowercase letters, digits, and dashes",
                slug,
                "Choose a kebab-case slug such as `editorial-noir`.",
            )
        )
    clean_title = title.strip() if isinstance(title, str) else ""
    clean_summary = summary.strip() if isinstance(summary, str) else ""
    clean_evidence = evidence.strip() if isinstance(evidence, str) else ""
    if not clean_title:
        raise Refused(fault("shape", "title", "title is not empty", title, "Give the style pack a title."))
    if not clean_summary:
        raise Refused(fault("shape", "summary", "summary is not empty", summary, "Give the style pack a short summary."))
    if not clean_evidence:
        raise Refused(fault("shape", "evidence", "evidence is not empty", evidence, "Record where the style pack came from."))

    # Validate style.md body BEFORE touching disk
    parts: dict[str, str] = {
        "Drawn": drawn.strip() if isinstance(drawn, str) else "",
        "Colours": colours.strip() if isinstance(colours, str) else "",
        "Finish": finish.strip() if isinstance(finish, str) else "",
    }
    if isinstance(avoid, str) and avoid.strip():
        parts["Avoid"] = avoid.strip()
    elif avoid and not isinstance(avoid, str):
        raise Refused(fault("shape", "avoid", "avoid is a string", avoid, "Pass `avoid` as text or leave it empty."))

    style_body = _compose_parts(parts)
    if (style_errors := style_mod.check(style_body, needs=prompt.LOOK)):
        raise Refused(*style_errors)

    # Validate channels & defaults
    chan_list = list(channels) if channels is not None else ["short-vertical"]
    default_aspect = "16:9" if ("long-horizontal" in chan_list and "short-vertical" not in chan_list) else "9:16"
    merged_look = _deep_merge(_default_look(), look or {})
    defaults_meta: dict = {
        "aspect": default_aspect,
        "presenter_mode": accounts.PRESENTER_MODES[2],
    }
    if realism_tier is not None:
        defaults_meta["realism_tier"] = realism_tier
    if production_grammar is not None:
        defaults_meta["production_grammar"] = production_grammar
    meta = {
        "version": "1.0.0",
        "slug": slug,
        "title": clean_title,
        "summary": clean_summary,
        "channels": chan_list,
        "look": merged_look,
        "defaults": defaults_meta,
    }
    validated_meta = _validate_style_meta(meta, slug, where=STYLE_YAML)

    # Validate manner
    merged_manner = _deep_merge(_default_manner(), manner or {})
    validated_manner = validate_manner(merged_manner, where=MANNER_YAML)

    # Validate moodboard files before writing anything
    mb_sources: list[Path] = []
    for idx, src in enumerate(moodboard_files or ()):
        src_path = Path(src)
        if not src_path.is_file():
            raise Refused(
                fault(
                    "file",
                    f"moodboard_files[{idx}]",
                    "moodboard file exists",
                    str(src),
                    "Provide paths to existing image files.",
                )
            )
        if src_path.suffix.lower() not in IMAGE_EXTS:
            raise Refused(
                fault(
                    "file",
                    f"moodboard_files[{idx}]",
                    f"moodboard file has an image extension ({', '.join(IMAGE_EXTS)})",
                    src_path.name,
                    f"Use one of: {', '.join(IMAGE_EXTS)}.",
                    allowed=list(IMAGE_EXTS),
                )
            )
        mb_sources.append(src_path)

    root = Path(dest_root).resolve()
    pack_dir = root / slug
    if pack_dir.exists() and not overwrite:
        raise Refused(
            fault(
                "file",
                "slug",
                "target style pack directory does not already exist",
                slug,
                "Choose a new slug or pass `overwrite=True`.",
            )
        )

    # Stage atomically before moving into destination
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".{slug}.{workspace.token()}.tmp"
    backup = root / f".{slug}.{workspace.token()}.bak"
    try:
        (staging / MOODBOARD_DIR).mkdir(parents=True, exist_ok=True)
        (staging / STYLE_YAML).write_text(_dump_yaml(validated_meta), encoding="utf-8")
        style_md_head = {
            "style": slug,
            "title": clean_title,
            **({"realism_tier": realism_tier} if realism_tier is not None else {}),
            **({"production_grammar": production_grammar} if production_grammar is not None else {}),
            "evidence": clean_evidence,
        }
        (staging / STYLE_MD).write_text(_format_style_md(style_md_head, style_body), encoding="utf-8")
        (staging / MANNER_YAML).write_text(_dump_yaml(validated_manner), encoding="utf-8")
        instr_body = instructions.strip() if isinstance(instructions, str) and instructions.strip() else _default_instructions(clean_title, clean_summary)
        (staging / INSTRUCTIONS_MD).write_text(instr_body.rstrip("\n") + "\n", encoding="utf-8")
        (staging / MOODBOARD_DIR / MOODBOARD_README).write_text(_default_moodboard_readme(slug), encoding="utf-8")

        used_mb_names: set[str] = {MOODBOARD_README}
        for src_path in mb_sources:
            raw = src_path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            stem = re.sub(r"[^a-zA-Z0-9._-]", "_", src_path.stem) or sha[:8]
            ext = src_path.suffix.lower()
            target_name = f"{stem}{ext}"
            if target_name in used_mb_names:
                target_name = f"{stem}-{sha[:8]}{ext}"
            used_mb_names.add(target_name)
            (staging / MOODBOARD_DIR / target_name).write_bytes(raw)

        if pack_dir.exists():
            os.replace(pack_dir, backup)
        try:
            os.replace(staging, pack_dir)
        except Exception:
            if backup.exists() and not pack_dir.exists():
                os.replace(backup, pack_dir)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise

    return load_pack(slug, packs_root=root)


# --- 8. export_manifest & sync_catalog ----------------------------------------------------------


def export_manifest(packs_root: Path | None = None) -> dict:
    """Export a deterministic catalog manifest listing every valid Style Pack and its file digests."""
    root = _root(packs_root)
    entries: list[dict] = []
    for slug in _available_slugs(root):
        pack = load_pack(slug, packs_root=root)
        pack_dir = (root / slug).resolve()
        file_rows = [
            {"file": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
            for rel, path in _pack_files(pack_dir)
        ]
        entries.append({
            "slug": pack["slug"],
            "version": pack["version"],
            "title": pack["title"],
            "summary": pack["summary"],
            "channels": list(pack["channels"]),
            "sha256": pack["sha256"],
            "files": file_rows,
        })
    return {
        "version": MANIFEST_VERSION,
        "sha256": files.digest(entries),
        "packs": entries,
    }


def sync_catalog(source_root: Path, dest_root: Path) -> dict:
    """Atomically sync global Style Packs from `source_root` into `dest_root` by digest.

    Adds missing packs, updates changed packs atomically via staged swap, skips identical
    packs (idempotent), and never touches any tenant workspace or board.
    """
    src = Path(source_root).resolve()
    dst = Path(dest_root).resolve()
    if not src.is_dir():
        raise Refused(
            fault(
                "reference",
                "source_root",
                "source_root is an existing style pack catalog directory",
                str(source_root),
                "Provide a valid source catalog path.",
            )
        )

    slugs = _available_slugs(src)
    validated = [(slug, load_pack(slug, packs_root=src)) for slug in slugs]
    dst.mkdir(parents=True, exist_ok=True)

    added: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []

    if src == dst:
        return {
            "source": str(src),
            "dest": str(dst),
            "added": [],
            "updated": [],
            "unchanged": [slug for slug, _ in validated],
            "total": len(validated),
        }

    for slug, pack in validated:
        src_pack = src / slug
        dst_pack = dst / slug
        src_sha = pack["sha256"]

        existed = dst_pack.is_dir()
        if existed:
            try:
                if pack_digest(dst_pack) == src_sha:
                    unchanged.append(slug)
                    continue
            except Refused:
                pass

        staging = dst / f".{slug}.{workspace.token()}.tmp"
        backup = dst / f".{slug}.{workspace.token()}.bak"
        try:
            staging.mkdir(parents=True, exist_ok=True)
            for rel, src_file in _pack_files(src_pack):
                out_file = staging / rel
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file.write_bytes(src_file.read_bytes())

            if pack_digest(staging) != src_sha:
                raise RuntimeError(f"digest mismatch while staging style pack `{slug}`")

            if dst_pack.exists():
                os.replace(dst_pack, backup)
            try:
                os.replace(staging, dst_pack)
            except Exception:
                if backup.exists() and not dst_pack.exists():
                    os.replace(backup, dst_pack)
                raise
            if backup.exists():
                shutil.rmtree(backup)
        except Exception:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise

        if existed:
            updated.append(slug)
        else:
            added.append(slug)

    return {
        "source": str(src),
        "dest": str(dst),
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "total": len(added) + len(updated) + len(unchanged),
    }
