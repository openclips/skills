"""The check of a plan, and what each of its paid items asks of a model.

A plan says what will be made, as data: a head (the kind of output, the format, the board, the
sizes) and items. It holds no price, no path and no prompt text. The check answers with every
error of a round at once, and each error names its class, the field to edit, the rule, the value
it got and the fix, so that a weak client repairs the plan without reading prose.

| Class | What is wrong | Round |
|---|---|---|
| `shape` | A missing or unknown field, a wrong type, a repeated id or size | 1 |
| `reference` | A format, a board, an asset, an item or a model that does not exist | 1 |
| `order` | An item names an item that the order of the kinds of job forbids | 1 |
| `format` | A rule of the plan's format, or of its kind of output: no clip in a static one, a clip's own size | 2; a clip in a static output 1 |
| `layout` | A rule of a panel's layout: its slots, how long a line may be, how a frame stands, its faces | 2 |
| `font` | A letter that the font of its slot does not cover | 2 |
| `model` | The model cannot do it: a shape, a length, a quality, the number of bound pictures, a first frame, an exact file | 2 |
| `missing` | No edit of the plan repairs it: an asset or a style that no person approved | 2 |
| `machine` | This machine cannot draw it: the engine, or the file of a font, is not on it | `machine` |

The second round is checked only on a plan that passes the first: a rule of a format or a model
says nothing true about a plan whose parts cannot be found. Whether this machine can draw the
plan is asked apart (`machine`), by the call that checks a plan and by the one that builds it:
it starts the engine once, and a view of a run does not.
"""
from __future__ import annotations

from pathlib import Path
import difflib
import hashlib
import json
import math
import re
from typing import NamedTuple

import yaml

from adapters import audio as audio_adapter, pictures as pictures_adapter, renderer, video_engine
from core import (anchors, cast, catalog, data, files, fonts, frames, hooks, jobs, joins, media, outputs, prompt, seam_gate, shape,
                  social_copy, speech_time, static_compose, status, style as looks, talk, timeline, video_verify, voices)
from core.answer import Refused, fault
from core.workspace import Workspace

DRAW = "picture.draw"    # the task of the registry that draws one picture of a run
FILM = "clip.make"       # the task of the registry that makes one clip of a run
PRESENTER = "presenter.speak"  # the task of the registry that makes an audio-driven Presenter Take
VOICE = "voice.speak"    # the task of the registry that speaks one voice track of a run
MUSIC = "music.compose"  # the task of the registry that composes one music bed of a run
SFX = "audio.sfx"        # the task of the registry that generates targeted sound effects or foley
SPEECH = "speech.read"   # the task of the registry that transcribes audio into word timestamps
AUDIO_JOBS = ("voice", "music", "sfx", "speech")
PAID = {"image": DRAW, "video": FILM, "presenter": PRESENTER, "voice": VOICE, "music": MUSIC, "sfx": SFX, "speech": SPEECH}   # each kind of job that this version pays for, with its task
ORDER = "the kinds of job are made in the order " + ", ".join(files.JOBS)
WAITS = "waits"   # the state of a style whose newest round waits for the person's decision
THING = ("is a photograph of the one thing that this picture is about. Keep its exact silhouette, proportions, colours, material, wear and "
         "whatever is printed on it unchanged. The ground, the light and any person of that photograph are not part of the new picture")
PHOTO_SIDE = 720   # the shortest side, in pixels, of a photo that a clip starts on: a smaller one comes out soft


def _shows_a_photo(item: dict) -> bool:
    return item["job"] == "image" and str(item.get("mode") or "photo") == "photo" and _is_photo_path(item.get("source_image"))


def _is_photo_path(raw) -> bool:
    """Whether a field value is a workspace-relative photo path rather than a plan item id."""
    return isinstance(raw, str) and re.fullmatch(files.PHOTO, raw) is not None


def photo(item: dict) -> bool:
    """Whether a clip starts on a photo of the account's own (a path) rather than on a still of the plan (an id)."""
    return _is_photo_path(item.get("frame"))


def end_photo(item: dict) -> bool:
    """Whether a clip ends on a photo of the account's own (a path) rather than on a still of the plan (an id)."""
    return _is_photo_path(item.get("end_frame"))


def _photo_faults(ws: Workspace, i: int, item: dict, *, field: str = "frame", check_ratio: bool = True,
                  raw_value: str | None = None, min_side: int = PHOTO_SIDE) -> list[dict]:
    """Check a complete local picture against the frame's minimum size and the item's shape."""
    at = f"items[{i}].{field}"
    name = raw_value if raw_value is not None else item[field]
    try:
        path = ws.path(name)
    except ValueError:
        path = None
    blob = path.read_bytes() if path is not None and path.is_file() else b""
    size = media.size(blob) if media.whole(blob) else None
    if size is None:
        return [_at(fault("reference", at, f"`{field}` names a whole photo in the account's folder: JPEG, PNG or WebP", name,
                          "Put the photo in the account's folder, such as `inbox/`, and give its path from there."), item=item["id"])]
    width, height = size
    side_rule = (
        f"a photo that a clip starts on is at least {min_side} px on its short side"
        if field == "frame"
        else f"a photo bound to `{field}` is at least {min_side} px on its short side"
    )
    if min(width, height) < min_side:
        return [_at(fault("model", at, side_rule,
                          f"{width}x{height}", "Use a larger photo: a smaller one comes out soft."), item=item["id"])]
    if check_ratio:
        ratio = re.fullmatch(r"([1-9][0-9]?):([1-9][0-9]?)", str(item.get("shape")))
        wide, high = (int(n) for n in ratio.groups()) if ratio else (width, height)   # a shape of the wrong form is a fault of round 1
        shape_rule = (
            "a clip keeps the shape of the photo that it starts on"
            if field == "frame"
            else f"a clip keeps the shape of the photo bound to `{field}`"
        )
        if abs(width / height - wide / high) > 0.01 * wide / high:
            return [_at(fault("model", at, shape_rule, f"{width}x{height}",
                              f"Crop the photo to {item['shape']} first, keeping the part that the clip shows.",
                              allowed=[item["shape"]]), item=item["id"])]
    return []


def _undecided_style(shown: dict, board: dict) -> list[dict]:
    """The error of a plan on a board whose style no person approved yet, with the step that asks them."""
    style = waiting(shown) or next(item for item in shown["items"] if item["id"] == files.STYLE)
    if style["state"] in ("approved", WAITS):
        return []
    return [_at(fault("missing", "board", "a plan stands on a board whose style a person approved", board["id"],
                      "Show the board with `board_show`, and let the person decide on its style."),
                step={"tool": "board_show", "args": {"board": board["id"]}})]


def check(ws: Workspace, plan, *, run_id: str | None = None, preview: bool = False) -> dict:
    """Check one plan against the board, the format and the models as they are now. With `preview` a
    style that waits for its approval is no error, and `undecided` holds it: the person can see the
    price beside the style, and nothing can be paid on a preview.

    The answer holds `errors` and `warnings`, the plan's `digest`, and for a plan that passes:
    `seen` (the fingerprint of each thing of the board that the plan stands on) and `paid` (each
    item that a model makes, with its model, its prompt and its bound pictures). `pending` names
    the round of the style that waits for the person's decision, when the plan stands on it."""
    out = {"errors": _shape(plan), "warnings": [], "digest": files.digest(plan), "seen": {}, "paid": [], "pending": None}
    if not isinstance(plan, dict):
        return out
    items = _items(plan)
    found, board, form = _references(ws, plan, items)
    out["errors"] += found + _order(items)
    if out["errors"]:
        if board and not preview:   # said together with the faults of the plan, so that it is not one more refusal later
            out["errors"] += _undecided_style(status.view(ws, board["id"]), board)
        return out
    shown = status.view(ws, board["id"])
    if (waits := waiting(shown)):
        out["pending"] = {"board": board["id"], "item": files.STYLE, "round": waits["round"], "seen": waits["seen"]}
    out["errors"] += _format(plan, form, items)
    out["errors"] += _edit_audio(ws, plan, board)
    out["warnings"] += _unread_audio(plan)
    out["errors"] += _edit_trims(ws, plan, items)
    out["errors"] += _edit_motion_blur(plan)
    out["errors"] += _edit_joins(plan)
    out["errors"] += _edit_visual_sources(ws, plan, items, run_id)
    anchor_errs, anchor_warns = _edit_anchors(plan)
    out["errors"] += anchor_errs
    out["warnings"] += anchor_warns
    errors, more, out["seen"], out["paid"] = _models(ws, plan, board, shown, items, form, preview)
    if preview and (undecided := _undecided_style(shown, board)):
        out["undecided"] = undecided
    out["errors"] += errors
    out["warnings"] += more
    reuse_errs, reuse_warns = _resolve_plan_reuse(ws, plan, items, out["paid"])
    out["errors"] += reuse_errs
    out["warnings"] += reuse_warns
    errors, more, placed = _panels(ws, plan, board, shown, items, form)
    out["errors"] += errors
    out["warnings"] += more
    out["seen"] = {**out["seen"], **placed}
    post_lang = _plan_language(ws, plan)
    post_dialect = _dialect_for({}, plan, _account_record(ws), post_lang) or ""
    post_errs, post_warns, post_previews = social_copy.check_post_plan(
        plan,
        language=post_lang,
        dialect=post_dialect,
    )
    out["errors"] += post_errs
    out["warnings"] += post_warns
    if post_previews:
        out["post_preview"] = post_previews
    named = {ref for _, item in items
             for ref in [*item.get("refs", ()),
                         *([item["frame"]] if "frame" in item else []),
                         *([item["end_frame"]] if "end_frame" in item else []),
                         *([item["source_image"]] if "source_image" in item else []),
                         *([item["paste"]["from"]] if isinstance(item.get("paste"), dict) and "from" in item["paste"] else []),
                         *([item["paste"]["onto"]] if isinstance(item.get("paste"), dict) and "onto" in item["paste"] else []),
                         *([item["ref"]] if "ref" in item else []),
                         *([item["audio_ref"]] if "audio_ref" in item else []),
                         *([item["reference_video"]] if "reference_video" in item else [])]}
    out["warnings"] += [f"No panel shows {paid['item']}: it is paid for, and no output holds it. Name it in the `refs` of a panel."
                        for paid in out["paid"]
                        if paid["item"] not in named and paid["kind"] not in AUDIO_JOBS
                        and not (plan["kind"] == "video" and paid["kind"] in ("video", "presenter"))]
    manner = _board_manner(ws, board)
    out["errors"] += _video_cost_guard(ws, plan, board, manner, out["paid"])
    out["warnings"] += timeline.check_aspect_alignment(ws, board["id"], plan)
    out["warnings"] += _planned_caption_cut_warnings(ws, plan, board, items, manner)
    script_report = {}
    out["warnings"] += hooks.check_plan_hooks(ws, plan, board, items, manner, script_report=script_report)
    if script_report:
        out["script_preflight"] = script_report
    out["warnings"] += _diagnostics(ws, plan, board, items, out["paid"], form=form, manner=manner)
    # Warn if clips generate native audio / speech on a Board whose Manner defaults `native_audio: mute`
    if plan.get("kind") == "video" and isinstance(plan.get("edit"), dict):
        sound_cfg = manner.get("sound") if isinstance(manner.get("sound"), dict) else {}
        board_native = sound_cfg.get("native_audio", manner.get("native_audio"))
        board_mutes = (
            board_native is False
            or (isinstance(board_native, str) and board_native.strip().lower() in ("mute", "muted", "off", "false", "none"))
        )
        edit_audio = plan["edit"].get("audio") if isinstance(plan["edit"].get("audio"), dict) else {}
        edit_native = edit_audio.get("native_audio")
        edit_enables = (
            edit_native is True
            or (isinstance(edit_native, dict) and edit_native.get("enabled") is True)
        )
        native_defaults = {p["item"] for p in out["paid"] if (p.get("job") or {}).get("audio_mode") == "native"}
        native_clips = [
            it["id"]
            for _, it in items
            if it.get("job") == "video" and (it["id"] in native_defaults or it.get("says") or it.get("audio_mode") in ("native", "speech"))
        ]
        if board_mutes and native_clips and not edit_enables:
            out["warnings"].append(
                f"Board Manner defaults `native_audio: mute`, so assembly will silently strip generated audio from "
                f"{', '.join(native_clips)}. Set `edit.audio.native_audio: {{\"enabled\": true}}` to preserve clip audio."
            )
    if run_id and not out["errors"]:
        out["warnings"] += run_check_warnings(ws, run_id, plan, existing=out["warnings"])
    return out


# A transcript is billed by the length that its clip or voice turns out to have, and the yes comes
# before that length is known. So it is priced for the longest it may be: a 10 s clip arrives as
# 10.04 s and costs two started blocks of ten, not one, and a calm voice reads slowly. The person
# then approves the most that it can cost, and the wave after the clips stays inside that yes.
CLIP_OVERRUN_S = 0.5
SLOW_READ_CHARS_S = 10.0


def warning(code: str, message: str, **details) -> dict:
    """One structured non-blocking diagnostic warning returned by `plan check` in `warnings`."""
    return {"code": code, **details, "message": message}


def _prompt_budget_warnings(paid: list[dict]) -> list[dict]:
    """Emit structured `prompt_budget_exceeded` warnings whenever a compiled prompt exceeds its
    target model's declarative `prompt_max_chars` budget."""
    found: list[dict] = []
    for entry in paid:
        record = data.model(entry["model"]) or {}
        limit = files.prompt_max_chars(record)
        if limit is None:
            continue
        text = (entry.get("job") or {}).get("prompt")
        if not isinstance(text, str):
            continue
        chars = len(text)
        if chars > limit:
            found.append(warning(
                "prompt_budget_exceeded",
                (
                    f"Compiled prompt for `{entry['item']}` is {chars} chars, exceeding "
                    f"`{entry['model']}`'s `prompt_max_chars` limit of {limit}. "
                    "Tighten shot descriptions, joins, or split into shorter takes before spending."
                ),
                item=entry["item"],
                model=entry["model"],
                chars=chars,
                max_chars=limit,
            ))
    return found


_STILL_VISUAL_KINDS = frozenset({"image", "still", "photo", "picture"})
_VIDEO_VISUAL_KINDS = frozenset({"video", "clip", "presenter"})
_STILL_EXTS = video_engine.STILL_EXTS
_VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
_SCREENSAVER_MIN_RUN = 4
_SCREENSAVER_MIN_SECONDS = 4.5


def _safe_yaml_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _board_manner(ws: Workspace, board: dict) -> dict:
    try:
        return timeline.load_manner(ws, board["id"])
    except Refused:
        return {}


def _board_style_head(ws: Workspace, board: dict) -> dict:
    style_path = files.style_file(ws, board["id"])
    if not style_path.is_file():
        return {}
    try:
        parsed = data.parse(style_path)
    except (OSError, UnicodeDecodeError, AttributeError, TypeError, ValueError, yaml.YAMLError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def board_production_grammar(ws: Workspace, board: dict, manner: dict) -> str | None:
    """Resolve optional declarative `production_grammar` from board Manner or Style metadata."""
    return _board_production_grammar(ws, board, manner)


def _board_production_grammar(ws: Workspace, board: dict, manner: dict) -> str | None:
    """Resolve optional declarative `production_grammar` from board Manner or Style metadata."""
    raw = manner.get("production_grammar")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower()

    head = _board_style_head(ws, board)
    head_defaults = head.get("defaults") if isinstance(head.get("defaults"), dict) else {}
    for candidate in (head.get("production_grammar"), head_defaults.get("production_grammar")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip().lower()

    candidates = [ws.path("boards", board["id"], "style.yaml")]
    slug = str((head.get("derived_from") or {}).get("pack") or board.get("style") or "").strip()
    if slug and not files.style_file(ws, board["id"]).is_file():
        pack_dir = data.packs_dir() / "styles" / slug
        candidates.append(pack_dir / "style.yaml")
        shipped_md = pack_dir / "style.md"
        if shipped_md.is_file():
            try:
                shipped_head = data.parse(shipped_md)
            except (OSError, UnicodeDecodeError, AttributeError, TypeError, ValueError, yaml.YAMLError):
                shipped_head = {}
            if isinstance(shipped_head.get("production_grammar"), str) and shipped_head["production_grammar"].strip():
                return shipped_head["production_grammar"].strip().lower()
        shipped_manner = _safe_yaml_dict(pack_dir / "manner.yaml")
        if isinstance(shipped_manner.get("production_grammar"), str) and shipped_manner["production_grammar"].strip():
            return shipped_manner["production_grammar"].strip().lower()

    for path in candidates:
        raw_yaml = _safe_yaml_dict(path)
        defaults = raw_yaml.get("defaults") if isinstance(raw_yaml.get("defaults"), dict) else {}
        for candidate in (raw_yaml.get("production_grammar"), defaults.get("production_grammar")):
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip().lower()
    return None


def _board_end_frame(ws: Workspace, board: dict) -> str:
    """Resolve active board Style's declarative `look.end_frame` (`sheet`, `minimal_overlay`, or `fade_black`)."""
    head = _board_style_head(ws, board)
    gfx = head.get("graphics") if isinstance(head.get("graphics"), dict) else {}
    look_head = head.get("look") if isinstance(head.get("look"), dict) else {}
    for candidate in (gfx.get("end_frame"), look_head.get("end_frame"), head.get("end_frame")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip().lower()

    candidates = [ws.path("boards", board["id"], "style.yaml")]
    slug = str((head.get("derived_from") or {}).get("pack") or board.get("style") or "").strip()
    if slug and not files.style_file(ws, board["id"]).is_file():
        candidates.append(data.packs_dir() / "styles" / slug / "style.yaml")
    for path in candidates:
        raw_yaml = _safe_yaml_dict(path)
        look = raw_yaml.get("look") if isinstance(raw_yaml.get("look"), dict) else {}
        if isinstance(look.get("end_frame"), str) and look["end_frame"].strip():
            return look["end_frame"].strip().lower()
    return "sheet"


def _visual_media_kind(seg: dict, items_by_id: dict[str, dict]) -> str | None:
    """Classify one visual segment as `still` or `video` from its kind, referenced item, or source extension."""
    raw_kind = seg.get("kind")
    if isinstance(raw_kind, str) and raw_kind.strip():
        low = raw_kind.strip().lower()
        if low in _STILL_VISUAL_KINDS:
            return "still"
        if low in _VIDEO_VISUAL_KINDS:
            return "video"
    for ref_key in ("item", "id"):
        ref_id = seg.get(ref_key)
        if isinstance(ref_id, str) and ref_id in items_by_id:
            job = items_by_id[ref_id].get("job")
            if job == "image":
                return "still"
            if job in ("video", "presenter"):
                return "video"
    src = seg.get("source")
    if isinstance(src, str) and src.strip():
        suffix = Path(src.strip()).suffix.lower()
        if suffix in _STILL_EXTS:
            return "still"
        if suffix in _VIDEO_EXTS:
            return "video"
    return None


def _slideshow_mismatch_warnings(
    ws: Workspace,
    plan: dict,
    board: dict,
    items: list[tuple[int, dict]],
    manner: dict,
) -> list[dict]:
    """Warn when a `cinematic_film` video plan stacks >= 3 stills with 0 video visuals."""
    if plan.get("kind") != "video":
        return []
    grammar = _board_production_grammar(ws, board, manner)
    if grammar != "cinematic_film":
        return []

    items_by_id = {item["id"]: item for _, item in items}
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    visuals: list[dict] = []
    if isinstance(edit.get("visuals"), list):
        visuals.extend(seg for seg in edit["visuals"] if isinstance(seg, dict))
    if isinstance(edit.get("chapters"), list):
        for ch in edit["chapters"]:
            if isinstance(ch, dict) and isinstance(ch.get("visuals"), list):
                visuals.extend(seg for seg in ch["visuals"] if isinstance(seg, dict))

    still_count = 0
    video_count = 0
    if visuals:
        for seg in visuals:
            kind = _visual_media_kind(seg, items_by_id)
            if kind == "still":
                still_count += 1
            elif kind == "video":
                video_count += 1
    else:
        first_frame_ids = {
            item.get("frame")
            for _, item in items
            if item["job"] == "video" and isinstance(item.get("frame"), str)
        }
        for _, item in items:
            if item["job"] == "image" and item["id"] not in first_frame_ids:
                still_count += 1
            elif item["job"] in ("video", "presenter"):
                video_count += 1

    if still_count >= 3 and video_count == 0:
        return [warning(
            "slideshow_mismatch",
            (
                f"Plan schedules {still_count} still visual(s) and 0 video clips on a Board with "
                "`production_grammar: cinematic_film`, which will read as a slideshow. Supply real video "
                "footage or generate multi-shot video takes anchored by picked keyframes and Cast sheets."
            ),
            production_grammar=grammar,
            stills=still_count,
            videos=video_count,
        )]
    return []


def _local_video(plan) -> bool:
    """A timed scene or widget is a real output even when there is nothing to generate."""
    if not isinstance(plan, dict) or plan.get("kind") != "video":
        return False
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return False
    beats = edit.get("beats")
    if isinstance(beats, list) and any(isinstance(b, dict) and isinstance(b.get("html"), str)
                                       and b["html"].strip().lower().endswith(".html") for b in beats):
        return True
    for section, keys in (("beats", ("scene", "widget")), ("visuals", ("source",))):
        rows = edit.get(section)
        if isinstance(rows, list) and any(
            isinstance(row, dict) and any(isinstance(row.get(k), str) and row[k].strip() for k in keys)
            for row in rows
        ):
            return True
    presenter = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
    trims = edit["trims"] if isinstance(edit.get("trims"), list) else []
    recordings = [presenter.get("source"), presenter.get("file"),
                  *(t.get("source") for t in trims if isinstance(t, dict))]
    return any(isinstance(source, str) and source.strip() for source in recordings)


def _video_cost_guard(ws: Workspace, plan: dict, board: dict, manner: dict, paid: list[dict]) -> list[dict]:
    """Keep code-only Boards and motion-graphics References off the paid clip route."""
    if plan.get("kind") != "video":
        return []
    brief = plan.get("brief") or {}
    mode = brief.get("clone_mode")
    code = _board_production_grammar(ws, board, manner) == "code_animation"
    local = code or mode == "motion_graphics_clone" or brief.get("faceless") is True
    generated = [row["item"] for row in paid if row["kind"] in ("video", "presenter")
                 and not row.get("reused")]
    reason = brief.get("live_action_reason")
    if local and generated and not (isinstance(reason, str) and reason.strip()):
        return [fault(
            "routing", "items", "This motion-graphics edit schedules paid video.",
            generated,
            "Build the motion locally with edit.beats[].widget or .scene and items: []. "
            "For a quote on a separate shot, call plan route with mode animation, seconds and resolution, "
            "without a board or items. For a hybrid film, explain which physical performance requires "
            "generation in brief.live_action_reason.",
        )]
    if not plan.get("items") and _local_video(plan):
        edit = plan["edit"]
        try:
            beats = timeline._compile_beats(edit)
        except Refused as err:
            return err.errors
        except (ValueError, TypeError, OverflowError):
            return [fault("shape", "edit.beats", "Beat times must be finite numbers.", None,
                          "Use numeric start and end in seconds.")]
        for beat in beats:
            if not all(math.isfinite(beat[k]) for k in ("start", "end")) or beat["end"] <= beat["start"]:
                return [fault("shape", "edit.beats", "A beat must have positive duration.", beat["id"],
                              "Set an end after the start.")]
    return []


def _monotonous_screensaver_warnings(items: list[tuple[int, dict]]) -> list[dict]:
    """Warn when >= 4 consecutive single-shot video items run >= 4.5 s each without short inserts or scale contrast."""
    videos = [item for _, item in items if item["job"] == "video"]
    if len(videos) < _SCREENSAVER_MIN_RUN:
        return []

    slow_runs: list[list[tuple[str, str | None]]] = []
    current: list[tuple[str, str | None]] = []
    for item in videos:
        if item.get("end_frame"):
            # Keyframe-locked First+Last Frame transition clips animate an explicit state transformation.
            if len(current) >= _SCREENSAVER_MIN_RUN:
                slow_runs.append(current)
            current = []
            continue
        shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        if len(shots) == 1 and isinstance(shots[0], dict):
            raw_dur = shots[0].get("seconds", item.get("seconds", 0))
            dur = float(raw_dur) if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) else 0.0
            if dur >= _SCREENSAVER_MIN_SECONDS:
                raw_scale = shots[0].get("scale")
                scale = raw_scale.strip().lower() if isinstance(raw_scale, str) and raw_scale.strip() else None
                current.append((item["id"], scale))
                continue
        if len(current) >= _SCREENSAVER_MIN_RUN:
            slow_runs.append(current)
        current = []
    if len(current) >= _SCREENSAVER_MIN_RUN:
        slow_runs.append(current)

    found: list[dict] = []
    for run in slow_runs:
        start = 0
        active_scale: str | None = None
        last_scale_idx = -1
        for idx, (_, sc) in enumerate(run):
            if sc is None:
                continue
            if active_scale is None:
                active_scale = sc
                last_scale_idx = idx
            elif sc == active_scale:
                last_scale_idx = idx
            else:
                if idx - start >= _SCREENSAVER_MIN_RUN:
                    run_ids = [item_id for item_id, _ in run[start:idx]]
                    found.append(_screensaver_warning(run_ids))
                    start = idx
                else:
                    start = last_scale_idx + 1
                active_scale = sc
                last_scale_idx = idx
        if len(run) - start >= _SCREENSAVER_MIN_RUN:
            run_ids = [item_id for item_id, _ in run[start:]]
            found.append(_screensaver_warning(run_ids))
    return found


def _screensaver_warning(run_ids: list[str]) -> dict:
    return warning(
        "monotonous_screensaver",
        (
            f"{len(run_ids)} consecutive single-shot video items ({', '.join(f'`{i}`' for i in run_ids)}) "
            "run >= 4.5 s each without a short tactile insert (<= 2.5 s) or framing `scale` change. "
            "Combine shots into multi-shot takes or vary framing scales (e.g. ews/ws/ms/cu/macro) and shot rhythm."
        ),
        items=run_ids,
        count=len(run_ids),
    )


def _sound_without_its_clip(item: dict, model: str, where: str) -> dict | None:
    """The fault of an `sfx` item that names a clip for a model that reads words only. The clip would stay here, and
    the sound would be made from the words alone and paid all the same."""
    if item["job"] != "sfx" or not item.get("ref") or "video" in ((data.model(model) or {}).get("takes") or {}):
        return None
    seeing = [name for name, row in (data.registry().get("models") or {}).items()
              if "sfx" in (row.get("does") or ()) and "video" in (row.get("takes") or {})]
    return _at(fault(
        "reference", f"{where}.ref", "a sound that follows a clip needs a model that is sent the clip", item["ref"],
        f"`{model}` reads words only and would never see `{item['ref']}`. Remove `{where}.ref`, say in `prompt` what is heard and when, "
        "and set `seconds`." + (f" Or name `{where}.model`: {' or '.join(f'`{name}`' for name in seeing)}, which needs its provider's own key." if seeing else ""),
    ), item=item["id"], source=f"registry: {model}")


def sounds_without_their_clips(plan: dict, paid: list[dict]) -> list[dict]:
    """The faults of the sounds that are still to be paid and would be made without the clip that they name."""
    models = {row["item"]: row["model"] for row in paid if row["kind"] == "sfx" and not row.get("reused")}
    return [one for i, item in _items(plan) if item["id"] in models
            and (one := _sound_without_its_clip(item, models[item["id"]], f"items[{i}]"))]


def _sfx_policy_conflict_warnings(plan: dict, manner: dict) -> list[dict]:
    """Warn when `edit.audio.sfx` (or chapter `audio.sfx`) is non-empty under `none` or `diegetic_only` policy."""
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    policy = str((manner.get("sound") or {}).get("sfx_policy") or "kit_allowed").strip().lower()
    if policy not in timeline.KIT_SFX_FORBIDDEN_POLICIES:
        return []

    blocks: list[tuple[dict, str]] = []
    if isinstance(edit.get("audio"), dict):
        blocks.append((edit["audio"], "edit.audio"))
    if isinstance(edit.get("chapters"), list):
        for idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("audio"), dict):
                blocks.append((ch["audio"], f"edit.chapters[{idx}].audio"))

    found: list[dict] = []
    for audio, prefix in blocks:
        raw_sfx = audio.get("sfx")
        if isinstance(raw_sfx, list) and raw_sfx:
            count = len(raw_sfx)
            found.append(warning(
                "sfx_policy_conflict",
                (
                    f"`{prefix}.sfx` lists {count} SFX entr{'y' if count == 1 else 'ies'}, conflicting with "
                    f"the active Board Manner's `sound.sfx_policy: {policy}`. Remove stock SFX and rely on "
                    "preserved native clip audio, or update the Board Manner."
                ),
                field=f"{prefix}.sfx",
                sfx_policy=policy,
                count=count,
            ))
    return found


def _end_cards(plan: dict) -> list[tuple[dict, str]]:
    """Each closing card that a plan turns on, with the field that holds it."""
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    cards: list[tuple[dict, str]] = []
    if isinstance(edit.get("end_card"), dict):
        cards.append((edit["end_card"], "edit.end_card"))
    if isinstance(edit.get("chapters"), list):
        for idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("end_card"), dict):
                cards.append((ch["end_card"], f"edit.chapters[{idx}].end_card"))
    return [(card, field) for card, field in cards if card.get("enabled") is not False]


def _end_card_left_out_warnings(ws: Workspace, plan: dict, board: dict) -> list[dict]:
    """Name each line of a closing card that its mode does not draw. A price or a delivery term that
    is in the plan and not in the film is found by the viewer, or by nobody."""
    found: list[dict] = []
    for card, field in _end_cards(plan):
        named = card["mode"].strip() if isinstance(card.get("mode"), str) else ""
        if named in timeline.catalog.END_FRAME_MODES:
            mode = named
        elif card.get("sheet") is not None:
            mode = "sheet" if card["sheet"] else "minimal_overlay"
        else:
            mode = _board_end_frame(ws, board)
        lines = timeline.end_card_left_out(card, mode)
        if not lines:
            continue
        quoted = "; ".join(f'"{line}"' for line in lines)
        fix = (
            f"A sheet draws up to {timeline.END_CARD_POINTS} points: shorten the list, or write the ask in `cta`."
            if mode == "sheet" else
            f"Set `mode: \"sheet\"` to show the offer (headline, `cta`, up to {timeline.END_CARD_POINTS} `bullets` and `url`), "
            "say these lines earlier in the film, or take them out of the card."
        )
        found.append(warning(
            "end_card_lines_left_out",
            f"`{field}` ({mode}) does not draw {quoted}, so the film would close without {'it' if len(lines) == 1 else 'them'}. {fix}",
            field=field,
            end_frame=mode,
            lines=lines,
        ))
    return found


def _end_card_style_conflict_warnings(ws: Workspace, plan: dict, board: dict) -> list[dict]:
    """Warn when `edit.end_card.sheet` is explicitly True while the Board Style declares `minimal_overlay`.
    A card that carries an offer only a sheet can draw has its reason to be one."""
    cards = [(card, field) for card, field in _end_cards(plan) if not timeline.end_card_points(card)]
    if not cards:
        return []

    board_end_frame = _board_end_frame(ws, board)
    if board_end_frame == "sheet":
        return []

    found: list[dict] = []
    for end_card, prefix in cards:
        if end_card.get("sheet") is True or end_card.get("mode") == "sheet":
            field = f"{prefix}.sheet" if end_card.get("sheet") is True else f"{prefix}.mode"
            found.append(warning(
                "end_card_style_conflict",
                (
                    f"`{field}` requests a rising end-card sheet, conflicting with the active Board Style's "
                    f"`look.end_frame: {board_end_frame}`. Omit `sheet` (or set `mode: \"{board_end_frame}\"`) "
                    "to honour the Board's closing grammar."
                ),
                field=field,
                end_frame=board_end_frame,
            ))
    return found


def _wipe_join_warnings(items: list[tuple[int, dict]]) -> list[dict]:
    """Warn when a join's anchor says "wipe" or "split frame": a video model draws those words as a
    screen wipe or two pictures side by side, even where the style avoids split frames."""
    found: list[dict] = []
    for i, item in items:
        joins = item.get("joins") if item["job"] == "video" and isinstance(item.get("joins"), list) else []
        for j, join in enumerate(joins):
            anchor = join.get("anchor") if isinstance(join, dict) else None
            if isinstance(anchor, str) and prompt.WIPE_RE.search(anchor):
                found.append(warning(
                    "wipe_join_wording",
                    (
                        f"The join after shot {join.get('after_shot')} of `{item['id']}` says \"{anchor}\": a video model "
                        "draws \"wipe\" or \"split frame\" as a screen wipe or two pictures side by side. Name the "
                        "physical object that the camera passes (such as \"dark timber doorway column\"), and let "
                        "the join's `kind` carry the move."
                    ),
                    item=item["id"],
                    field=f"items[{i}].joins[{j}].anchor",
                    anchor=anchor,
                ))
    return found


_STATE_CHANGE_RE = re.compile(
    r"\b(?:bent|smashed|broken|cracked|unmade|rumpled|burnt|burned|flooded|shattered|torn|spilled|damaged|splintered|collapsed)\b",
    re.I,
)
_SHORT_SHOT_MAX_S = 4.5
_SHORT_VISUAL_MAX_S = 5.0


def _account_record(ws: Workspace) -> dict | None:
    """Read the active Account record when scoped to an Account, or None."""
    if not ws.account_id:
        return None
    try:
        doc = ws.top.read_json(ws.top.path("accounts", ws.account_id, "account.json"))
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _plan_language(ws: Workspace, plan: dict, item: dict | None = None) -> str:
    """Resolve the normalized primary language tag for an item, plan, or active Account."""
    acct = _account_record(ws)
    raw = (item.get("language") if isinstance(item, dict) else None) or plan.get("language") or (acct or {}).get("language")
    norm = str(raw or "").strip().lower()
    return norm.split("-")[0].split("_")[0] if norm else ""


def _spoken_language_model_warnings(ws: Workspace, plan: dict, items: list[tuple[int, dict]], paid: list[dict]) -> list[dict]:
    """Warn when a spoken `video` item picks a model whose declarative `makes.spoken_languages`
    excludes the Board/Account spoken language (rule 8a; zero hardcoded model names)."""
    by_id = {item["id"]: item for _, item in items}
    found: list[dict] = []
    for entry in paid:
        if entry.get("kind") != "video":
            continue
        item = by_id.get(entry["item"]) or {}
        if not (item.get("says") or str(item.get("audio_mode") or "").strip().lower() == "speech"):
            continue
        lang = _plan_language(ws, plan, item)
        if not lang:
            continue
        rec = data.model(entry["model"]) or {}
        supported = [str(x).strip().lower() for x in ((rec.get("makes") or {}).get("spoken_languages") or ())]
        if not supported or "*" in supported or lang in supported:
            continue
        alternatives = [
            m for m in data.models("video")
            if m != entry["model"]
            and ((data.model(m) or {}).get("makes") or {}).get("sound")
            and (
                "*" in [str(x).lower() for x in (((data.model(m) or {}).get("makes") or {}).get("spoken_languages") or ())]
                or lang in [str(x).lower() for x in (((data.model(m) or {}).get("makes") or {}).get("spoken_languages") or ())]
            )
        ]
        alt_hint = f" Switch `model` to one of: {', '.join(alternatives)}." if alternatives else ""
        found.append(warning(
            "spoken_language_model_mismatch",
            (
                f"Spoken video item `{entry['item']}` uses `{entry['model']}` for language `{lang}`, "
                f"but `{entry['model']}` declares `spoken_languages: {supported}`.{alt_hint}"
            ),
            item=entry["item"],
            model=entry["model"],
            language=lang,
            supported_languages=supported,
            recommended_models=alternatives,
        ))
    return found


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _reference_pace_warnings(ws: Workspace, plan: dict, board: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Warn before money when a film is cut much slower than the **Reference** that its Board was measured on.
    It counts the shots that the viewer sees: each shot of a clip, and each segment and scene of the edit."""
    if plan.get("kind") != "video" or not isinstance(plan.get("edit"), dict) or plan["edit"].get("chapters"):
        return []
    blueprint = (catalog.measured_reference(ws, board["id"]) or {}).get("blueprint")
    rate = blueprint.get("cuts_per_min") if isinstance(blueprint, dict) else None
    if not _number(rate) or rate <= 0:
        return []
    edit, clips = plan["edit"], {item["id"]: item for _, item in items if item["job"] == "video"}
    seconds, shots, used = 0.0, 0, set()
    for seg in edit.get("visuals") or ():
        if not isinstance(seg, dict):
            continue
        clip = clips.get(str(seg.get("item") or seg.get("id") or ""))
        length = float(clip["seconds"]) if clip and _number(clip.get("seconds")) else 0.0
        start = float(seg["start"]) if _number(seg.get("start")) else 0.0
        begins = float(seg["in_s"]) if _number(seg.get("in_s")) else 0.0
        span = float(seg["end"]) - start if _number(seg.get("end")) else \
            next((float(seg[key]) for key in ("duration_s", "seconds") if _number(seg.get(key))), None)
        if span is None:
            span = (float(seg["out_s"]) if _number(seg.get("out_s")) else length) - begins
        span = max(0.0, span)
        # A segment shows the part of the clip's shots that it covers, and one shot at least.
        shots += max(1, round((len(clip.get("shots") or ()) or 1) * min(1.0, span / length))) if clip and length else 1
        seconds += span
        used.add(str(seg.get("item") or seg.get("id") or ""))
    if not used:
        seconds = sum(float(clip["seconds"]) for clip in clips.values() if _number(clip.get("seconds")))
        shots = sum(len(clip.get("shots") or ()) or 1 for clip in clips.values())
    shots += sum(1 for beat in edit.get("beats") or () if isinstance(beat, dict) and (beat.get("scene") or beat.get("widget")))
    if seconds < 5.0 or not shots:
        return []
    want = round(float(rate) * seconds / 60.0) + 1
    if shots >= SLOWER_THAN_REFERENCE * want:
        return []
    return [warning("reference_pace_mismatch",
                    f"The Reference of this Board shows about {want} shots in {seconds:.0f} s, and this plan {shots}. Add cuts that cost "
                    "nothing: take pauses out of a take, crop in for a line, lay the Account's own pictures over the voice, or give a "
                    "clip more `shots`. Do not buy one clip for each cut. Tell the person when the slower pace is meant.",
                    shots=shots, reference_shots=want)]


SLOWER_THAN_REFERENCE = 0.6   # under this share of the shots of its Reference, a film does not feel like it any more


def _loose_takes_warnings(ws: Workspace, plan: dict, board: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Warn when somebody speaks to the viewer in two or more clips that share no picture of where they are.
    Each clip is made by itself, so the room, the light and the skin come out differently in each."""
    if plan.get("kind") != "video":
        return []
    takes = [item for _, item in items if item["job"] == "video" and item.get("says") and item.get("to_camera") is not False]
    if len(takes) < 2:
        return []

    def anchors_of(item: dict) -> set[str]:
        held = {f"frame:{item['frame']}"} if item.get("frame") else set()
        for name in item.get("assets") or ():
            if isinstance(name, str) and name.startswith("environment:"):   # a room of the Library
                held.add(name)
            asset = files.asset(ws, board["id"], name) if isinstance(name, str) and re.fullmatch(files.ASSET_ID, name) else None
            if asset and (data.sheet(asset.get("kind") or "") or {}).get("nobody"):   # a picture of a place, with nobody in it
                held.add(f"asset:{name}")
        return held
    shared = set.intersection(*(anchors_of(item) for item in takes))
    if shared:
        return []
    named = ", ".join(f"`{item['id']}`" for item in takes)
    return [warning("takes_share_no_setting",
                    f"{named} are spoken to the viewer and share no picture of the setting, so the room and the light can change between "
                    "them. Start them on one picked `frame`, or bind one sheet of the empty room in the `assets` of each. When the setting is meant "
                    "to change, leave it.")]


def _short_pace_warnings(plan: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Warn when a non-chaptered short video plan holds non-speaking shots > 4.5 s or visual segments > 5.0 s."""
    if plan.get("kind") != "video":
        return []
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    if edit.get("chapters") or plan.get("chapters"):
        return []
    found: list[dict] = []
    by_id = {item["id"]: item for _, item in items}
    visuals = edit.get("visuals") if isinstance(edit.get("visuals"), list) else []
    visual_speed_by_id: dict[str, float] = {}
    for seg in visuals:
        if isinstance(seg, dict):
            sp = seg.get("speed")
            if isinstance(sp, (int, float)) and not isinstance(sp, bool) and float(sp) > 0.0:
                ref_key = str(seg.get("item") or seg.get("id") or "")
                if ref_key:
                    visual_speed_by_id[ref_key] = float(sp)
    for _, item in items:
        if item["job"] != "video" or item.get("says"):
            continue
        shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        eff_speed = visual_speed_by_id.get(item["id"], 1.0)
        for s_idx, shot in enumerate(shots, 1):
            if not isinstance(shot, dict):
                continue
            dur = shot.get("seconds")
            if isinstance(dur, (int, float)) and not isinstance(dur, bool):
                eff_dur = float(dur) / eff_speed
                if item.get("end_frame") and eff_dur <= _SHORT_VISUAL_MAX_S:
                    continue
                if eff_dur > _SHORT_SHOT_MAX_S:
                    found.append(warning(
                        "slow_shot_pace",
                        (
                            f"Shot {s_idx} of `{item['id']}` holds for {eff_dur:.1f} s"
                            f"{f' ({float(dur):.1f} s at {eff_speed:g}x speed)' if abs(eff_speed - 1.0) > 1e-4 else ''}"
                            f" (> {_SHORT_SHOT_MAX_S:.1f} s) "
                            "in a short-form video plan. Split long holds into brisker multi-scale cuts with clear kinetic action."
                        ),
                        item=item["id"],
                        shot=s_idx,
                        seconds=float(dur),
                    ))
    for seg in visuals:
        if not isinstance(seg, dict):
            continue
        ref_item = by_id.get(str(seg.get("item") or seg.get("id") or "")) or {}
        if ref_item.get("says") or ref_item.get("job") == "presenter":
            continue
        if isinstance(ref_item.get("shots"), list) and len(ref_item["shots"]) >= 2:
            # Multi-shot video item: internal shot durations are already checked above.
            continue
        if "start" in seg and "end" in seg:
            dur_v = float(seg["end"]) - float(seg["start"])
        else:
            raw_d = seg.get("duration_s", seg.get("seconds", 0.0))
            if not raw_d and isinstance(seg.get("out_s"), (int, float)):
                in_v = float(seg.get("in_s") or 0.0)
                sp_v = float(seg.get("speed") or 1.0)
                hold_v = float(seg.get("hold_s") or 0.0)
                raw_d = max(0.0, float(seg["out_s"]) - in_v) / max(0.25, sp_v) + hold_v
            dur_v = float(raw_d) if isinstance(raw_d, (int, float)) and not isinstance(raw_d, bool) else 0.0
        if dur_v > _SHORT_VISUAL_MAX_S:
            found.append(warning(
                "slow_shot_pace",
                (
                    f"Visual segment `{seg.get('id') or seg.get('item')}` runs {dur_v:.1f} s (> {_SHORT_VISUAL_MAX_S:.1f} s) "
                    "on a short-form edit. Break long segments with a cutaway or scale shift."
                ),
                segment=str(seg.get("id") or seg.get("item") or ""),
                seconds=round(dur_v, 2),
            ))
    return found


def _cast_sheet_video_warnings(ws: Workspace, board: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Warn on multi-cell object-sheet + keyframe conflicts and state-change verbs with intact setting sheets."""
    found: list[dict] = []
    for _, item in items:
        if item["job"] != "video":
            continue
        has_frame = isinstance(item.get("frame"), str)
        shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        shots_text = " ".join(str(s.get("seen") or "") for s in shots if isinstance(s, dict))
        has_state_change = bool(_STATE_CHANGE_RE.search(shots_text))
        for name in item.get("assets") or ():
            asset = files.asset(ws, board["id"], name)
            if not asset or asset.get("kind") == files.EXACT:
                continue
            sheet = data.sheet(asset["kind"]) or {}
            is_setting = bool(sheet.get("nobody"))
            is_people = bool(sheet.get("people"))
            if has_frame and not is_setting and not is_people:
                found.append(warning(
                    "object_sheet_with_keyframe",
                    (
                        f"Video item `{item['id']}` binds multi-cell Cast sheet `{name}` alongside opening `frame` `{item['frame']}`. "
                        "When the picked keyframe already shows the object on set, attaching a neutral-ground sheet can pull grey studio cells into the shot."
                    ),
                    item=item["id"],
                    asset=name,
                    frame=item["frame"],
                ))
            if is_setting and has_state_change:
                found.append(warning(
                    "state_change_setting_sheet",
                    (
                        f"Video item `{item['id']}` describes a physical state change while attaching intact setting sheet `{name}`. "
                        "Consider anchoring damaged/altered shots with a dedicated keyframe alone."
                    ),
                    item=item["id"],
                    asset=name,
                ))
    return found


def _positive_fps_val(raw) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return round(val, 3) if val > 0.0 else None


def _probe_ws_fps(ws: Workspace, rel_path: str | None) -> float | None:
    if not isinstance(rel_path, str) or not rel_path.strip() or _unsafe_rel_path(rel_path):
        return None
    try:
        target = ws.path(rel_path.strip())
    except ValueError:
        return None
    if not target.is_file():
        return None
    try:
        info = video_engine.probe_video(target)
    except Exception:
        return None
    return _positive_fps_val((info or {}).get("fps")) if isinstance(info, dict) else None


def _presenter_fps_warnings(
    ws: Workspace,
    plan: dict,
    items: list[tuple[int, dict]],
    paid: list[dict],
) -> list[dict]:
    """Warn in `plan check` when `edit.fps` is explicitly set and differs from the presenter take/model fps."""
    if plan.get("kind") != "video":
        return []
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    raw_fps = edit.get("fps") if edit.get("fps") is not None else plan.get("fps")
    film_fps_f = _positive_fps_val(raw_fps)
    if film_fps_f is None:
        return []
    film_fps = int(round(film_fps_f))

    pres_fps: float | None = None
    pres_label: str | None = None
    raw_pres = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
    pres_fps = _positive_fps_val(raw_pres.get("fps"))
    raw_src = raw_pres.get("source") or raw_pres.get("file") or edit.get("avatar_file") or edit.get("avatar")
    if pres_fps is not None:
        pres_label = str(raw_src or raw_pres.get("item") or "presenter")
    elif isinstance(raw_src, str) and raw_src.strip():
        pres_fps = _probe_ws_fps(ws, raw_src)
        if pres_fps is not None:
            pres_label = raw_src.strip()

    if pres_fps is None and isinstance(edit.get("visuals"), list):
        for seg in edit["visuals"]:
            if not isinstance(seg, dict) or str(seg.get("kind") or "").strip().lower() != "presenter":
                continue
            pres_fps = _positive_fps_val(seg.get("fps")) or _probe_ws_fps(ws, seg.get("source"))
            if pres_fps is not None:
                pres_label = str(seg.get("source") or seg.get("id") or "presenter")
                break

    if pres_fps is None:
        paid_by_item = {entry["item"]: entry["model"] for entry in paid if entry.get("kind") == "presenter"}
        for _, item in items:
            if item.get("job") != "presenter":
                continue
            model_name = (
                paid_by_item.get(item["id"])
                or item.get("model")
                or ((plan.get("models") or {}).get("presenter") if isinstance(plan.get("models"), dict) else None)
                or data.default_model(PRESENTER)
            )
            rec = data.model(str(model_name)) if model_name else None
            decl_fps = _positive_fps_val(((rec or {}).get("makes") or {}).get("fps"))
            if decl_fps is not None:
                pres_fps = decl_fps
                pres_label = item["id"]
                break

    if pres_fps is None or abs(float(film_fps) - float(pres_fps)) < 0.5:
        return []
    rec_fps = max(1, int(round(pres_fps)))
    return [warning(
        "presenter_fps_mismatch",
        (
            f"Film `edit.fps` is set to {film_fps} fps while presenter `{pres_label or 'presenter'}` is {pres_fps:g} fps: "
            f"rendering at {film_fps} fps will repeat or drop frames on the talking head. "
            f"Omit `edit.fps` or set `edit.fps: {rec_fps}` to match the presenter take."
        ),
        film_fps=film_fps,
        presenter_fps=pres_fps,
        presenter=pres_label or "presenter",
    )]


def _captions_speech_conflict_warnings(
    plan: dict,
    items: list[tuple[int, dict]],
    manner: dict,
) -> list[dict]:
    """Warn when `edit.captions` is provided alongside `speech` or `edit.words`."""
    if plan.get("kind") != "video":
        return []
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    cap_manner = manner.get("captions") if isinstance(manner.get("captions"), dict) else {}
    cap_enabled = (
        bool(edit.get("captions_enabled"))
        if "captions_enabled" in edit
        else (bool(plan.get("captions_enabled")) if "captions_enabled" in plan else bool(cap_manner.get("enabled", True)))
    )
    if not cap_enabled:
        return []
    has_hand_captions = isinstance(edit.get("captions"), list) and any(
        isinstance(c, dict) and str(c.get("text") or "").strip() for c in edit["captions"]
    )
    if not has_hand_captions:
        return []
    if isinstance(edit.get("words"), list) and edit["words"]:
        return [warning(
            "captions_overridden_by_words",
            (
                "Both `edit.words` and `edit.captions` are provided: `edit.words` takes precedence and "
                "hand-written `edit.captions` cues are ignored."
            ),
            field="edit.captions",
        )]
    speech_items = [item["id"] for _, item in items if item.get("job") == "speech"]
    raw_audio = edit.get("audio") if isinstance(edit.get("audio"), dict) else {}
    speech_file = raw_audio.get("speech_file")
    speech_disabled = isinstance(speech_file, str) and speech_file == ""
    if not speech_disabled and (speech_items or speech_file):
        src_name = speech_items[0] if speech_items else str(speech_file)
        return [warning(
            "captions_overridden_by_speech",
            (
                f"Plan sets `edit.captions` alongside speech transcript `{src_name}`: hydrated speech words "
                "take precedence over `edit.captions` when compiling the timeline. Remove `edit.captions` or "
                "target `edit.words` (using `group` / `block` for phrase grouping)."
            ),
            field="edit.captions",
            speech=src_name,
        )]
    return []


def _planned_caption_cut_warnings(
    ws: Workspace,
    plan: dict,
    board: dict,
    items: list[tuple[int, dict]],
    manner: dict,
) -> list[str]:
    """Run `video_verify.caption_cut_warnings` pre-render against planned visual joins and end-sheet starts."""
    if plan.get("kind") != "video":
        return []
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []

    cap_manner = manner.get("captions") if isinstance(manner.get("captions"), dict) else {}
    pacing = manner.get("pacing") if isinstance(manner.get("pacing"), dict) else {}
    default_still_s = round(
        (float(pacing.get("shot_seconds_min", 1.8)) + float(pacing.get("shot_seconds_max", 4.5))) / 2.0,
        3,
    )
    first_size = (
        frames.size(plan["sizes"][0])
        if isinstance(plan.get("sizes"), list) and plan["sizes"] and isinstance(plan["sizes"][0], str)
        else None
    )
    canvas_w, canvas_h = (
        (int(first_size["px"][0]), int(first_size["px"][1]))
        if first_size and isinstance(first_size.get("px"), list) and len(first_size["px"]) == 2
        else (1080, 1920)
    )
    items_by_id = {it["id"]: it for _, it in items}
    board_ef = _board_end_frame(ws, board)

    def _check_block(block: dict, label: str, *, allow_item_fallback: bool) -> list[str]:
        enabled = (
            bool(block.get("captions_enabled"))
            if "captions_enabled" in block
            else (
                bool(edit.get("captions_enabled"))
                if "captions_enabled" in edit
                else (
                    bool(plan.get("captions_enabled"))
                    if "captions_enabled" in plan
                    else bool(cap_manner.get("enabled", True))
                )
            )
        )
        if not enabled:
            return []

        if isinstance(block.get("words"), list) and block["words"]:
            max_words = int(cap_manner.get("words_per_block") or cap_manner.get("max_words") or 3)
            max_chars = int(
                block.get("caption_max_chars")
                or edit.get("caption_max_chars")
                or plan.get("caption_max_chars")
                or (20 if canvas_w < canvas_h else 34)
            )
            cues = timeline.chunk_captions(block["words"], max_words=max_words, max_chars=max_chars)
        elif isinstance(block.get("captions"), list) and block["captions"]:
            cues = []
            for cue in block["captions"]:
                if not isinstance(cue, dict) or not str(cue.get("text") or "").strip():
                    continue
                s = round(max(0.0, float(cue.get("start", 0.0))), 3)
                e = round(max(s, float(cue.get("end", s + 0.35))), 3)
                raw_txt = str(cue["text"]).strip()
                txt = timeline._inline_stress(raw_txt, [])[0] if "*" in raw_txt else raw_txt
                cues.append({"text": txt, "start": s, "end": e})
            for idx_c in range(len(cues) - 1):
                if cues[idx_c]["end"] > cues[idx_c + 1]["start"]:
                    cues[idx_c]["end"] = cues[idx_c + 1]["start"]
        else:
            return []
        if not cues:
            return []

        vis_spans: list[tuple[float, float]] = []
        if isinstance(block.get("visuals"), list) and block["visuals"]:
            cursor = 0.0
            for seg in block["visuals"]:
                if not isinstance(seg, dict):
                    continue
                has_s = isinstance(seg.get("start"), (int, float)) and not isinstance(seg.get("start"), bool)
                start = round(float(seg["start"]), 3) if has_s else round(cursor, 3)
                if isinstance(seg.get("end"), (int, float)) and not isinstance(seg.get("end"), bool):
                    end = round(max(start, float(seg["end"])), 3)
                else:
                    dur_val = seg.get("duration_s", seg.get("seconds"))
                    if dur_val is None:
                        ref_id = str(seg.get("item") or seg.get("id") or "")
                        dur_val = (items_by_id.get(ref_id) or {}).get("seconds", default_still_s)
                    end = round(start + max(0.1, float(dur_val)), 3)
                cursor = max(cursor, end)
                vis_spans.append((start, end))
        elif allow_item_fallback:
            first_frame_ids = {
                it.get("frame")
                for _, it in items
                if it.get("job") == "video" and isinstance(it.get("frame"), str)
            }
            cursor = 0.0
            for _, it in items:
                if it.get("job") not in ("video", "image") or (it.get("job") == "image" and it.get("id") in first_frame_ids):
                    continue
                raw_s = it.get("seconds") or it.get("duration_s")
                if not (isinstance(raw_s, (int, float)) and not isinstance(raw_s, bool) and float(raw_s) > 0):
                    continue
                dur_s = round(max(0.1, float(raw_s)), 3)
                vis_spans.append((round(cursor, 3), round(cursor + dur_s, 3)))
                cursor = round(cursor + dur_s, 3)

        raw_talk_s = block.get("talk_s") if block.get("talk_s") is not None else (plan.get("talk_s") if allow_item_fallback else None)
        if isinstance(raw_talk_s, (int, float)) and not isinstance(raw_talk_s, bool) and float(raw_talk_s) > 0:
            anchored_talk_end: float | None = round(float(raw_talk_s), 3)
        else:
            beat_ends: list[float] = []
            for b in (block.get("beats") or ()) if isinstance(block.get("beats"), list) else ():
                if isinstance(b, dict):
                    bs = float(b.get("start", 0.0))
                    be = float(b["end"]) if isinstance(b.get("end"), (int, float)) and not isinstance(b.get("end"), bool) else bs + float(b.get("duration_s", 2.0))
                    beat_ends.append(round(be, 3))
            media_ends = [e for _, e in vis_spans] + beat_ends
            anchored_talk_end = round(max(media_ends), 3) if media_ends else None

        raw_ec = block.get("end_card") if isinstance(block.get("end_card"), dict) else None
        extends_film = False
        ec_dur = 0.0
        ec_anchor: float | None = None
        if raw_ec is not None and raw_ec.get("enabled") is not False:
            if isinstance(raw_ec.get("mode"), str) and raw_ec["mode"].strip() in timeline.catalog.END_FRAME_MODES:
                ec_mode = raw_ec["mode"].strip()
            elif "sheet" in raw_ec and raw_ec["sheet"] is not None:
                ec_mode = "sheet" if bool(raw_ec["sheet"]) else "minimal_overlay"
            else:
                ec_mode = board_ef
            ec_dur = round(max(0.5, float(raw_ec.get("duration_s", timeline.DEFAULT_END_CARD_S))), 3)
            extends_film = ec_mode in ("sheet", "fade_black", "kinetic_poster_close")
            if isinstance(raw_ec.get("start"), (int, float)) and not isinstance(raw_ec.get("start"), bool) and float(raw_ec["start"]) > 0:
                ec_anchor = round(float(raw_ec["start"]), 3)
            else:
                ec_anchor = anchored_talk_end

        max_cue_end = max(c["end"] for c in cues)
        talk_end_s = round(max([max_cue_end] + ([anchored_talk_end] if anchored_talk_end is not None else [])), 3)
        if ec_anchor is not None and raw_ec is not None and raw_ec.get("enabled") is not False:
            if extends_film:
                ec_start = ec_anchor
                film_s = round(max(talk_end_s, ec_start + ec_dur), 3)
                end_frame_s: float | None = ec_start
            else:
                ec_start = round(max(0.0, ec_anchor - ec_dur), 3)
                film_s = talk_end_s
                end_frame_s = ec_start if 0.0 < ec_start < film_s else None
        else:
            ec_start = None
            film_s = talk_end_s
            end_frame_s = None

        raw_cuts: set[float] = {round(s, 3) for s, _ in vis_spans if 0.0 < s < film_s}
        if extends_film and ec_start is not None and 0.0 < ec_start < film_s:
            raw_cuts.add(round(ec_start, 3))
        # include scene/stage beat transitions and framing moves
        for b in (block.get("beats") or ()) if isinstance(block.get("beats"), list) else ():
            if not isinstance(b, dict):
                continue
            placement = str(b.get("placement") or b.get("region") or b.get("zone") or "room").strip().lower()
            device = str(b.get("device") or "text").strip().lower()
            is_vis_beat = bool(
                b.get("scene")
                or b.get("needs_html")
                or device in timeline.HTML_DEVICES
                or placement in (timeline.STAGE_PLACEMENTS | timeline.COVER_PLACEMENTS)
            )
            if not is_vis_beat:
                continue
            bs = round(max(0.0, float(b.get("start", 0.0))), 3)
            be = (
                round(max(bs, float(b["end"])), 3)
                if isinstance(b.get("end"), (int, float)) and not isinstance(b.get("end"), bool)
                else round(bs + float(b.get("duration_s", 2.0)), 3)
            )
            if 0.0 < bs < film_s:
                raw_cuts.add(bs)
            if 0.0 < be < film_s:
                raw_cuts.add(be)
        raw_fr = block.get("framing")
        for sp in (raw_fr if isinstance(raw_fr, list) else ([raw_fr] if isinstance(raw_fr, dict) else [])):
            if not isinstance(sp, dict):
                continue
            for edge in (sp.get("start"), sp.get("end")):
                if isinstance(edge, (int, float)) and not isinstance(edge, bool) and 0.0 < float(edge) < film_s:
                    raw_cuts.add(round(float(edge), 3))
        cuts: list[float] = []
        for t in sorted(raw_cuts):
            if not cuts or (t - cuts[-1]) >= 0.3:
                cuts.append(t)
        if not cuts:
            return []
        return video_verify.caption_cut_warnings(label, cues, cuts, film_s, end_frame_s)

    warnings_out = _check_block(edit, "plan", allow_item_fallback=not bool(edit.get("chapters")))
    if isinstance(edit.get("chapters"), list):
        for idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict):
                ch_label = f"chapter `{ch.get('id') or idx + 1}`"
                warnings_out.extend(_check_block(ch, ch_label, allow_item_fallback=False))
    return warnings_out


def _dialect_for(item: dict | None, plan: dict | None, acct: dict | None, spoken_lang: str | None) -> str | None:
    """The dialect that goes with one item's words, which are in `spoken_lang`.

    The item's own `dialect` wins, and an empty one turns the dialect off. Otherwise the
    Account's dialect is inherited only when the words are in a language of the Account's own
    family (`prompt.LANGUAGE_FAMILIES`): an English line of a Montenegrin Account has none.
    """
    spoken = spoken_lang or (plan or {}).get("language")
    if isinstance(item, dict) and "dialect" in item:
        return prompt.dialect_for(acct, spoken, item["dialect"], has_explicit=True)
    return prompt.dialect_for(acct, spoken)


def _static_copy_warnings(ws: Workspace, plan: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Pre-spend Copy & CTA Craft and BHS ijekavian dialect warnings for AI-native static items."""
    if plan.get("kind") != "static":
        return []
    acct = _account_record(ws)
    lang = str(plan.get("language") or (acct or {}).get("language") or "en")
    dialect = _dialect_for({}, plan, acct, lang) or ""
    out: list[dict] = []
    for _, item in items:
        if item.get("job") != "image":
            continue
        comp = item.get("composition")
        if isinstance(comp, dict) and comp:
            out += static_compose.lint_copy(comp, language=lang, dialect=dialect, item_id=item.get("id", ""))
    return out


def _visual_speed_warnings(plan: dict) -> list[dict]:
    """Validate `edit.visuals[].speed` (supported in 0.25..4.0 via FFmpeg retiming) and warn only on invalid values."""
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    entries: list[tuple[dict, str]] = []
    if isinstance(edit.get("visuals"), list):
        for idx, seg in enumerate(edit["visuals"]):
            if isinstance(seg, dict):
                entries.append((seg, f"edit.visuals[{idx}]"))
    if isinstance(edit.get("chapters"), list):
        for c_idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("visuals"), list):
                for idx, seg in enumerate(ch["visuals"]):
                    if isinstance(seg, dict):
                        entries.append((seg, f"edit.chapters[{c_idx}].visuals[{idx}]"))
    out: list[dict] = []
    for seg, field_path in entries:
        if "speed" in seg:
            val = seg.get("speed")
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not (0.25 <= float(val) <= 4.0):
                out.append(warning(
                    "invalid_visual_speed",
                    (
                        f"`{field_path}.speed` ({val!r}) is outside the supported 0.25..4.0 retiming range "
                        "and will be clamped during render."
                    ),
                    field=f"{field_path}.speed",
                    value=val,
                ))
    return out


def _video_opening_closing_warnings(
    ws: Workspace,
    plan: dict,
    board: dict,
    form: dict | None,
    manner: dict,
) -> list[dict]:
    """Warn when a non-longform video format with a hook part omits opening hook text or an end card."""
    if plan.get("kind") != "video" or (form or {}).get("longform"):
        return []
    parts = (form or {}).get("parts") or ()
    if "hook" not in parts:
        return []
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    if edit.get("chapters") or plan.get("chapters"):
        return []

    found: list[dict] = []
    grammar = _board_production_grammar(ws, board, manner)
    raw_beats = edit.get("beats") if isinstance(edit.get("beats"), list) else (
        plan.get("beats") if isinstance(plan.get("beats"), list) else []
    )
    has_opening_beat = any(
        isinstance(b, dict) and float(b.get("start") or 0.0) <= 0.5
        for b in raw_beats
    )
    brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    has_frame0 = bool(str(brief.get("frame0_text") or "").strip())
    auto_hook_off = edit.get("auto_hook") is False or plan.get("auto_hook") is False
    if grammar != "cinematic_film" and not has_opening_beat and not has_frame0 and not auto_hook_off:
        found.append(warning(
            "missing_hook_beat",
            (
                "Short-form video plan has no opening hook text (`edit.beats` at `start: 0` or `brief.frame0_text` "
                "to auto-generate a Frame-0 hook). Add an opening beat with `placement: \"top\"` or set "
                "`edit.auto_hook: false` to skip intentionally."
            ),
            field="edit.beats",
        ))

    raw_end_card = edit.get("end_card") if "end_card" in edit else plan.get("end_card")
    if raw_end_card is None:
        found.append(warning(
            "missing_end_card",
            (
                "Short-form video plan has no closing `edit.end_card`. Add `edit.end_card` (e.g. `{\"headline\": \"...\", "
                "\"url\": \"...\"}` — a kept board `logo` attaches automatically) or set "
                "`edit.end_card: {\"enabled\": false}` to skip intentionally."
            ),
            field="edit.end_card",
        ))
    return found


_RES_SHORT_RE = re.compile(r"^(\d+)[pP]$")


def _resolution_short_px(raw: object) -> int | None:
    if not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    m = _RES_SHORT_RE.match(s)
    if m:
        return int(m.group(1))
    if s == "2k":
        return 1080
    if s == "4k":
        return 2160
    return None


def _low_resolution_upscale_warnings(plan: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Warn when a `<720p` video item is slated to upscale onto a `>=1080p` delivery canvas."""
    if plan.get("kind") != "video":
        return []
    max_target_short = 0
    for size_name in plan.get("sizes") or ():
        rec = frames.size(size_name) if isinstance(size_name, str) else None
        if rec and isinstance(rec.get("px"), list) and len(rec["px"]) == 2:
            short = min(int(rec["px"][0]), int(rec["px"][1]))
            if short > max_target_short:
                max_target_short = short
    if max_target_short < 1080:
        return []

    found: list[dict] = []
    for _, item in items:
        if item.get("job") != "video":
            continue
        res_raw = item.get("resolution")
        clip_short = _resolution_short_px(res_raw)
        if clip_short is None or clip_short >= 720:
            continue
        scale = round(max_target_short / clip_short, 2)
        found.append(warning(
            "low_resolution_upscale",
            (
                f"Video item `{item['id']}` uses `resolution: \"{res_raw}\"` ({clip_short}p) on a "
                f"{max_target_short}p delivery canvas ({scale:.2f}x upscale), which makes footage and "
                "on-screen text look soft. Use `720p` (standard) or `1080p` (master) for publishable renders; "
                "reserve `480p` strictly for opt-in rough motion drafts (or match `sizes` to the draft pixels)."
            ),
            item=item["id"],
            resolution=str(res_raw),
            clip_short_px=clip_short,
            canvas_short_px=max_target_short,
            upscale_factor=scale,
        ))
    return found


def _diagnostics(
    ws: Workspace,
    plan: dict,
    board: dict,
    items: list[tuple[int, dict]],
    paid: list[dict],
    *,
    form: dict | None = None,
    manner: dict | None = None,
) -> list[dict]:
    """Non-blocking structured pre-spend plan diagnostics across craft & prompt-budget checks."""
    manner = manner if manner is not None else _board_manner(ws, board)
    return [
        *_prompt_budget_warnings(paid),
        *_static_copy_warnings(ws, plan, items),
        *_slideshow_mismatch_warnings(ws, plan, board, items, manner),
        *_monotonous_screensaver_warnings(items),
        *_sfx_policy_conflict_warnings(plan, manner),
        *_end_card_style_conflict_warnings(ws, plan, board),
        *_end_card_left_out_warnings(ws, plan, board),
        *_wipe_join_warnings(items),
        *_spoken_language_model_warnings(ws, plan, items, paid),
        *_short_pace_warnings(plan, items),
        *_reference_pace_warnings(ws, plan, board, items),
        *_loose_takes_warnings(ws, plan, board, items),
        *_video_opening_closing_warnings(ws, plan, board, form, manner),
        *_low_resolution_upscale_warnings(plan, items),
        *_cast_sheet_video_warnings(ws, board, items),
        *_presenter_fps_warnings(ws, plan, items, paid),
        *_captions_speech_conflict_warnings(plan, items, manner),
        *_visual_speed_warnings(plan),
        *_scene_reveal_warnings(ws, plan),
        *_seam_gate_warnings(ws, plan, board, manner),
        *_voice_duration_warnings(ws, plan, items, form),
        *_clip_words_warnings(ws, plan, board, items, paid),
    ]


# The production grammars of a Board whose medium is drawn in code on purpose: motion graphics,
# and a product's own interface rebuilt from a real screen. The Taste warnings about drawn
# pictures are for every other Board, where a drawing stands in for footage that was not there.
DRAWN_GRAMMARS = ("code_animation", "explainer_ui")


def _drawn_on_purpose(ws: Workspace, plan: dict, board: dict | None, manner: dict | None) -> bool:
    """Whether this film is drawn in code by choice: its Board's grammar says so, or its brief does."""
    brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    if brief.get("clone_mode") == "motion_graphics_clone":
        return True
    if not isinstance(board, dict):
        return False
    try:
        return _board_production_grammar(ws, board, manner if isinstance(manner, dict) else {}) in DRAWN_GRAMMARS
    except (Refused, OSError, ValueError, KeyError, TypeError):
        return False


def drawn_on_purpose(ws: Workspace, plan: dict) -> bool:
    """Whether a plan's film is drawn in code by choice, read from its Board and its brief."""
    try:
        board = files.board(ws, plan["board"])
    except (Refused, KeyError, TypeError):
        return _drawn_on_purpose(ws, plan if isinstance(plan, dict) else {}, None, None)
    return _drawn_on_purpose(ws, plan, board, _board_manner(ws, board))


def _seam_gate_warnings(ws: Workspace, plan: dict, board: dict | None = None, manner: dict | None = None) -> list[dict]:
    """Run deterministic `$0` Seam-Gate and Taste lint checks on `plan.edit` beats/visuals/HTML scenes before spend."""
    if not isinstance(plan, dict) or plan.get("kind") != "video":
        return []
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    voiced = any(isinstance(item, dict) and (item.get("job") in ("voice", "speech") or item.get("says")) for item in plan.get("items") or ())
    report = seam_gate.lint_timeline_seams(
        edit, ws=ws,
        placeholder_widgets=data.placeholder_video_widgets(),
        allow_illustration=_drawn_on_purpose(ws, plan, board, manner),
        voiced=voiced,
    )
    out: list[dict] = []
    for issue in [*(report.get("issues") or ()), *seam_gate.chapter_reading_issues(edit.get("chapters"), ws=ws, voiced=voiced)]:
        out.append(warning(
            str(issue["code"]),
            f"{issue['message']} {issue['fix']}",
            severity=issue.get("severity", "warning"),
            scene_id=issue.get("scene_id"),
        ))
    return out


_DEFAULT_ESTIMATED_WPM = 150.0
_VOICE_DURATION_TOL_FRAC = 0.15


def _account_measured_wpm(ws: Workspace) -> float:
    """Estimate Account speaking pace from prior measured `speech` transcripts, defaulting to 150 WPM."""
    runs_dir = ws.path("runs")
    if not runs_dir.is_dir():
        return _DEFAULT_ESTIMATED_WPM
    samples: list[float] = []
    try:
        for run_dir in sorted(runs_dir.iterdir()):
            mpath = run_dir / "manifest.json"
            if not mpath.is_file():
                continue
            doc = ws.read_json(mpath)
            for row in (doc.get("rows") or ()) if isinstance(doc, dict) else ():
                if not isinstance(row, dict) or row.get("job") != "speech" or not isinstance(row.get("file"), str):
                    continue
                spath = run_dir / row["file"]
                if not spath.is_file():
                    continue
                sdoc = ws.read_json(spath)
                pace = sdoc.get("pace") if isinstance(sdoc, dict) else None
                wpm = pace.get("wpm") if isinstance(pace, dict) else None
                if isinstance(wpm, (int, float)) and 95.0 <= float(wpm) <= 230.0:
                    samples.append(float(wpm))
    except (OSError, ValueError):
        pass
    if not samples:
        return _DEFAULT_ESTIMATED_WPM
    samples.sort()
    return round(samples[len(samples) // 2], 1)


def _voice_duration_warnings(
    ws: Workspace,
    plan: dict,
    items: list[tuple[int, dict]],
    form: dict | None = None,
) -> list[dict]:
    """Estimate spoken voice length from word count (~150 WPM or Account history) before spend."""
    if not isinstance(plan, dict) or plan.get("kind") != "video":
        return []
    voice_items = [
        it for _, it in items
        if it.get("job") == "voice" and str(it.get("text") or it.get("says") or "").strip()
    ]
    if not voice_items:
        return []
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    target_s: float | None = None
    for cand in (
        edit.get("talk_s"),
        plan.get("talk_s"),
        plan.get("target_duration_s"),
        plan.get("seconds"),
        (form or {}).get("target_seconds"),
        (form or {}).get("seconds"),
    ):
        if isinstance(cand, (int, float)) and not isinstance(cand, bool) and float(cand) > 0:
            target_s = float(cand)
            break
    if target_s is None:
        return []

    base_wpm = _account_measured_wpm(ws)
    total_est_s = 0.0
    total_words = 0
    for it in voice_items:
        words = len(re.findall(r"\b[\w'-]+\b", str(it.get("text") or it.get("says") or "")))
        speed = float(it.get("speed") or 1.0)
        eff_wpm = max(80.0, base_wpm * max(0.5, min(2.0, speed)))
        total_words += words
        total_est_s += (words / eff_wpm) * 60.0
    total_est_s = round(total_est_s, 1)
    lo = round(target_s * (1.0 - _VOICE_DURATION_TOL_FRAC), 1)
    hi = round(target_s * (1.0 + _VOICE_DURATION_TOL_FRAC), 1)
    if lo <= total_est_s <= hi:
        return []
    direction = "short" if total_est_s < lo else "long"
    return [warning(
        "voice_duration_mismatch",
        (
            f"Voice script ({total_words} words) estimates ~{total_est_s:.1f} s at {base_wpm:g} WPM, "
            f"which is too {direction} for the {target_s:.1f} s target (expected {lo:.1f}–{hi:.1f} s, +/-15%). "
            "Adjust script length before paying for voice/speech takes."
        ),
        words=total_words,
        estimated_s=total_est_s,
        target_s=round(target_s, 1),
        wpm=base_wpm,
    )]


def _clip_words_warnings(ws: Workspace, plan: dict, board: dict | None, items: list[tuple[int, dict]], paid: list[dict]) -> list[dict]:
    """A spoken clip whose words do not fit its seconds, before it is paid: a model rushes them, drops the last ones, or fills
    the silence with words of its own. A clip that follows a recording takes its time from there."""
    makes = {one["item"]: (one["model"], ((data.model(one["model"]) or {}).get("makes") or {}).get("seconds") or ()) for one in paid if one["kind"] == "video"}
    found: list[dict] = []
    for i, item in items:
        if item["job"] != "video" or not item.get("says") or item.get("audio_source") or not _number(item.get("seconds")):
            continue
        model, lengths = makes.get(item["id"], ("", ()))
        names = [asset["name"] for name in item.get("speakers") or item.get("assets") or () if board and (asset := files.asset(ws, board["id"], name))]
        off = speech_time.fit(item["says"], _plan_language(ws, plan, item) or "en", float(item["seconds"]), lengths, names)
        if off is None or off["too"] == "short" and len(item["shots"]) > 1:   # in a clip of several shots some are there to be seen
            continue
        said = f"`{item['id']}` says {off['words']} word(s), which take about {off['takes_s']:g} s, and the clip is {item['seconds']:g} s long."
        if off["too"] == "long":
            more = (f" Even said fast they need {off['least_s']:g} s, so the end is cut off or rushed. Say it in about {off['fits_words']} words, or " +
                    (f"set `seconds` to {off['length']}, the next length of {model} that holds them." if off["length"] else "split it into two clips at the end of a sentence."))
        else:
            more = f" The rest is silence that the model may fill with words of its own. Set `seconds` to {off['length']}, which costs less, or say up to about {off['fits_words']} words."
        found.append(warning(f"clip_words_too_{off['too']}", said + more, item=item["id"], field=f"items[{i}].says", words=off["words"], takes_s=off["takes_s"],
                             clip_s=item["seconds"], fits_words=off["fits_words"], **({"fits_seconds": off["length"]} if off["length"] else {})))
    return found


_CARD_GROW_LEAD_S = 0.6


def _scene_reveal_warnings(ws: Workspace, plan: dict) -> list[dict]:
    """Warn when a scene declares `data-last-reveal` landing < 1.5 s before a card-to-full move."""
    if not isinstance(plan, dict) or plan.get("kind") != "video":
        return []
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    blocks: list[tuple[str, dict]] = [("plan", edit)]
    if isinstance(edit.get("chapters"), list):
        for idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict):
                blocks.append((f"chapter `{ch.get('id') or idx + 1}`", ch))
    found: list[dict] = []
    for label, block in blocks:
        beats = block.get("beats") if isinstance(block.get("beats"), list) else []
        raw_fr = block.get("framing")
        spans = raw_fr if isinstance(raw_fr, list) else ([raw_fr] if isinstance(raw_fr, dict) else [])
        full_starts = sorted(
            float(sp["start"])
            for sp in spans
            if isinstance(sp, dict)
            and str(sp.get("presenter") or "").strip().lower() == "full"
            and isinstance(sp.get("start"), (int, float))
            and not isinstance(sp.get("start"), bool)
            and float(sp["start"]) > 0.0
        )
        if not beats or not full_starts:
            continue
        for b in beats:
            if not isinstance(b, dict) or not isinstance(b.get("scene"), str) or not b["scene"].strip():
                continue
            raw_scene = b["scene"].strip()
            p = Path(raw_scene)
            if p.is_absolute() or ".." in p.parts:
                continue
            scene_path = ws.path(raw_scene)
            if not scene_path.is_file():
                continue
            try:
                html_txt = scene_path.read_text(encoding="utf-8")
            except OSError:
                continue
            m = seam_gate.LAST_REVEAL_RE.search(html_txt)
            if not m:
                continue
            rel_reveal = float(m.group(1))
            bs = float(b.get("start", 0.0))
            be = float(b["end"]) if isinstance(b.get("end"), (int, float)) and not isinstance(b.get("end"), bool) else bs + float(b.get("duration_s", 2.0))
            reveal_at = bs + rel_reveal
            # Next full-frame transition after beat start (card starts growing 0.6 s before `full.start`)
            next_full = next((fs for fs in full_starts if fs >= bs and fs <= be + _CARD_GROW_LEAD_S + 1.0), None)
            if next_full is None:
                continue
            cover_at = max(bs, next_full - _CARD_GROW_LEAD_S)
            readable_s = round(cover_at - reveal_at, 2)
            if readable_s < seam_gate.LAST_REVEAL_READ_S:
                found.append(warning(
                    "scene_late_reveal",
                    (
                        f"Scene `{b.get('id') or raw_scene}` ({label}) reveals its last line at {reveal_at:.2f} s "
                        f"({rel_reveal:.2f} s into the beat), leaving only {max(0.0, readable_s):.2f} s before the "
                        f"card-to-full move starts covering the stage at {cover_at:.2f} s (minimum {seam_gate.LAST_REVEAL_READ_S:.1f} s). "
                        "Bring the reveal earlier or push the `presenter: full` span later."
                    ),
                    beat=str(b.get("id") or raw_scene),
                    reveal_at_s=round(reveal_at, 3),
                    full_start_s=round(next_full, 3),
                    readable_s=max(0.0, readable_s),
                ))
    return found


def speech_warnings(ws: Workspace, run_id: str, plan: dict, rows: dict[str, dict]) -> list[dict]:
    """What a person should know when a recording says something else than its script, on whose words pictures wait.
    `rows` are the takes of the plan as it is now, so that a line that was just rewritten does not count against its old take."""
    if plan.get("kind") != "video":
        return []
    return [warning(
        "recording_says_other_words",
        f"The recording of `{one['field']}` says other words than that line, so its marks have no second. Heard: {timeline._quoted(one['heard'])}. Expected: "
        f"{timeline._quoted(one['expected'])}. Listen to it, then write what is said, or make the take again.",
        field=one["field"], heard=one["heard"], expected=one["expected"],
    ) for one in timeline.says_otherwise(ws, run_id, plan, rows)]


def run_check_warnings(
    ws: Workspace,
    run_id: str,
    plan: dict,
    *,
    existing: list | None = None,
) -> list[dict]:
    """Run-aware non-blocking `plan check` diagnostics against `manifest.json`."""
    found = list(measured_shot_warnings(ws, run_id, plan))
    if not isinstance(plan, dict) or not run_id or plan.get("kind") != "video":
        return found
    try:
        manifest = files.manifest(ws, run_id)
    except (Refused, OSError, ValueError):
        return found
    raw_rows = [r for r in (manifest.get("rows") or ()) if isinstance(r, dict)]
    if not raw_rows:
        return found

    existing_codes = {w.get("code") for w in (existing or ()) if isinstance(w, dict)}
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}

    # 1. measured presenter take fps vs explicit edit.fps
    if "presenter_fps_mismatch" not in existing_codes:
        raw_fps = edit.get("fps") if edit.get("fps") is not None else plan.get("fps")
        film_fps_f = _positive_fps_val(raw_fps)
        if film_fps_f is not None:
            film_fps = int(round(film_fps_f))
            try:
                picks = files.run(ws, run_id).get("picks") or {}
            except (Refused, OSError, ValueError):
                picks = {}
            by_row_id = {r["id"]: r for r in raw_rows if isinstance(r.get("id"), str)}
            pres_rows = [r for r in raw_rows if r.get("job") == "presenter"]
            raw_pres = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
            pres_item = raw_pres.get("item") if isinstance(raw_pres.get("item"), str) else None
            chosen_row = None
            if pres_item and isinstance(picks.get(pres_item), dict) and picks[pres_item].get("row") in by_row_id:
                chosen_row = by_row_id[picks[pres_item]["row"]]
            elif pres_item:
                chosen_row = next((r for r in reversed(pres_rows) if r.get("item") == pres_item), None)
            if chosen_row is None and pres_rows:
                chosen_row = pres_rows[-1]
            if chosen_row is not None:
                pres_fps = _positive_fps_val(chosen_row.get("fps"))
                if pres_fps is None and isinstance(chosen_row.get("file"), str):
                    pres_fps = _probe_ws_fps(ws, f"runs/{run_id}/{chosen_row['file']}")
                if pres_fps is not None and abs(float(film_fps) - float(pres_fps)) >= 0.5:
                    rec_fps = max(1, int(round(pres_fps)))
                    pres_label = str(chosen_row.get("item") or chosen_row.get("id") or "presenter")
                    found.append(warning(
                        "presenter_fps_mismatch",
                        (
                            f"Film `edit.fps` is set to {film_fps} fps while presenter take `{pres_label}` measures "
                            f"{pres_fps:g} fps: rendering at {film_fps} fps will repeat or drop frames on the talking head. "
                            f"Omit `edit.fps` or set `edit.fps: {rec_fps}` to match the presenter take."
                        ),
                        film_fps=film_fps,
                        presenter_fps=pres_fps,
                        presenter=pres_label,
                    ))

    # 2. manifest `speech` row alongside `edit.captions`
    if "captions_overridden_by_speech" not in existing_codes and "captions_overridden_by_words" not in existing_codes:
        has_hand_captions = isinstance(edit.get("captions"), list) and any(
            isinstance(c, dict) and str(c.get("text") or "").strip() for c in edit["captions"]
        )
        has_explicit_words = isinstance(edit.get("words"), list) and bool(edit["words"])
        raw_audio_rc = edit.get("audio") if isinstance(edit.get("audio"), dict) else {}
        speech_disabled_rc = isinstance(raw_audio_rc.get("speech_file"), str) and raw_audio_rc.get("speech_file") == ""
        speech_row = next((r for r in raw_rows if r.get("job") == "speech"), None)
        if has_hand_captions and not has_explicit_words and not speech_disabled_rc and speech_row is not None:
            src_name = str(speech_row.get("item") or speech_row.get("id") or "speech")
            found.append(warning(
                "captions_overridden_by_speech",
                (
                    f"Run `{run_id}` has hydrated `speech` row `{src_name}` alongside `edit.captions`: "
                    "hydrated speech words take precedence over `edit.captions` when compiling the timeline. "
                    "Remove `edit.captions` or target `edit.words` (using `group` / `block` for phrase grouping)."
                ),
                field="edit.captions",
                speech=src_name,
            ))

    # 3. presenter take shorter than paired voice take (> 1 frame) or height mismatch with plan size
    items_by_id = {str(it.get("id")): it for it in (plan.get("items") or ()) if isinstance(it, dict) and it.get("id")}
    latest_by_item = {str(r.get("item")): r for r in raw_rows if r.get("item")}
    first_size_rec = (
        frames.size(plan["sizes"][0])
        if isinstance(plan.get("sizes"), list) and plan["sizes"] and isinstance(plan["sizes"][0], str)
        else None
    )
    want_px = (
        [int(first_size_rec["px"][0]), int(first_size_rec["px"][1])]
        if first_size_rec and isinstance(first_size_rec.get("px"), list) and len(first_size_rec["px"]) == 2
        else None
    )
    for p_item_id, prow in latest_by_item.items():
        if prow.get("job") != "presenter":
            continue
        p_item = items_by_id.get(p_item_id) or {}
        pres_s = prow.get("seconds")
        pres_fps = _positive_fps_val(prow.get("fps")) or 25.0
        frame_s = 1.0 / max(1.0, float(pres_fps))
        a_ref = p_item.get("audio_ref")
        vrow = latest_by_item.get(str(a_ref)) if isinstance(a_ref, str) else None
        if vrow is None:
            vrow = next((r for r in latest_by_item.values() if r.get("job") == "voice"), None)
        if (
            "presenter_shorter_than_voice" not in existing_codes
            and isinstance(pres_s, (int, float))
            and vrow is not None
            and isinstance(vrow.get("seconds"), (int, float))
            and float(vrow["seconds"]) - float(pres_s) > frame_s
        ):
            found.append(warning(
                "presenter_shorter_than_voice",
                (
                    f"Presenter take `{prow['id']}` measures {float(pres_s):.2f} s while voice `{vrow['id']}` "
                    f"measures {float(vrow['seconds']):.2f} s: trim chapter/edit `talk_s: {float(pres_s):.2f}` "
                    "so the presenter does not freeze on its last frame."
                ),
                presenter=str(prow["id"]),
                presenter_s=round(float(pres_s), 3),
                voice=str(vrow["id"]),
                voice_s=round(float(vrow["seconds"]), 3),
                recommended_talk_s=round(float(pres_s), 2),
            ))
        if (
            "presenter_size_mismatch" not in existing_codes
            and want_px
            and prow.get("width")
            and prow.get("height")
            and (int(prow["width"]) != want_px[0] or int(prow["height"]) != want_px[1])
        ):
            found.append(warning(
                "presenter_size_mismatch",
                (
                    f"Presenter take `{prow['id']}` is {int(prow['width'])}x{int(prow['height'])}, differing "
                    f"from plan size {want_px[0]}x{want_px[1]}."
                ),
                presenter=str(prow["id"]),
                got=[int(prow["width"]), int(prow["height"])],
                expected=want_px,
            ))

    return found


SHOT_CROSS_MARGIN_S = 0.15
SHOT_SHORTFALL_S = 0.5


def measured_shot_warnings(ws: Workspace, run_id: str, plan: dict) -> list[dict]:
    """Compare measured raw video shot spans in `manifest.json` against `plan`.

    Emits structured non-blocking warnings:
    - `measured_shot_shortfall`: when a planned shot in `item["shots"]` came back > 0.5 s shorter
      than planned in `shots_measured`.
    - `visual_crosses_measured_shot`: when an `edit.visuals` (or chapter `visuals`) segment
      `[in_s, in_s + duration_s]` crosses an internal measured cut boundary (> 0.15 s inside).
    """
    if not isinstance(plan, dict) or not run_id:
        return []
    try:
        manifest = files.manifest(ws, run_id)
    except (Refused, OSError, ValueError):
        return []
    raw_rows = manifest.get("rows") or []
    if not raw_rows:
        return []
    try:
        picks = files.run(ws, run_id).get("picks") or {}
    except (Refused, OSError, ValueError):
        picks = {}

    by_row_id = {row["id"]: row for row in raw_rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    rows_by_item: dict[str, dict] = {}
    for row in raw_rows:
        if isinstance(row, dict) and isinstance(row.get("item"), str):
            rows_by_item[row["item"]] = row
    for item_id, pick in picks.items():
        if isinstance(pick, dict) and pick.get("row") in by_row_id:
            rows_by_item[item_id] = by_row_id[pick["row"]]

    def _valid_spans(row: dict) -> list[list[float]]:
        raw = row.get("shots_measured")
        if not isinstance(raw, list):
            return []
        spans: list[list[float]] = []
        for pair in raw:
            if (
                isinstance(pair, list)
                and len(pair) == 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in pair)
                and float(pair[1]) > float(pair[0])
            ):
                spans.append([round(float(pair[0]), 3), round(float(pair[1]), 3)])
        return spans

    found: list[dict] = []

    for item in plan.get("items") or ():
        if not isinstance(item, dict) or item.get("job") != "video":
            continue
        item_id = item.get("id")
        if not isinstance(item_id, str) or item_id not in rows_by_item:
            continue
        spans = _valid_spans(rows_by_item[item_id])
        if not spans:
            continue
        planned_shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        for shot_idx, (planned, span) in enumerate(zip(planned_shots, spans), 1):
            if not isinstance(planned, dict):
                continue
            planned_raw = planned.get("seconds")
            if not isinstance(planned_raw, (int, float)) or isinstance(planned_raw, bool):
                continue
            planned_s = round(float(planned_raw), 3)
            measured_s = round(span[1] - span[0], 3)
            shortfall_s = round(planned_s - measured_s, 3)
            if shortfall_s > SHOT_SHORTFALL_S:
                ratio = (measured_s / planned_s) if planned_s > 0.0 else 0.0
                suggestions: list[dict] = [
                    {
                        "action": "trim_segment",
                        "in_s": round(span[0], 3),
                        "out_s": round(span[1], 3),
                        "duration_s": round(measured_s, 3),
                        "why": f"Match the edit segment to the actual {measured_s:.2f} s shot with zero frozen tail.",
                    }
                ]
                retime_hint = ""
                if 0.50 <= ratio < 0.98:
                    spd = round(ratio, 3)
                    suggestions.append({
                        "action": "retime",
                        "speed": spd,
                        "in_s": round(span[0], 3),
                        "out_s": round(span[1], 3),
                        "why": f"Gentle {1.0 / ratio:.2f}x slow-motion fills {planned_s:.2f} s smoothly without a frozen last frame.",
                    })
                    retime_hint = f", set `speed: {spd}` for gentle slow-motion,"
                suggestions.append({
                    "action": "regenerate",
                    "item": item_id,
                    "why": (
                        "Regenerate as a dedicated single-shot clip or put extra slack on the last shot."
                        if ratio < 0.65
                        else "Regenerate for full-speed motion."
                    ),
                })
                found.append(warning(
                    "measured_shot_shortfall",
                    (
                        f"Shot {shot_idx} of `{item_id}` was planned for {planned_s:.2f} s but measured "
                        f"{measured_s:.2f} s ({shortfall_s:.2f} s shorter, span {span[0]:.2f}-{span[1]:.2f} s). "
                        f"Trim the edit segment to `in_s: {span[0]:.2f}`, `duration_s: {measured_s:.2f}`"
                        f"{retime_hint} or regenerate `{item_id}`."
                    ),
                    item=item_id,
                    shot=shot_idx,
                    planned_s=planned_s,
                    measured_s=measured_s,
                    shortfall_s=shortfall_s,
                    span=span,
                    suggestions=suggestions,
                ))

    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    visual_entries: list[tuple[dict, str]] = []
    if isinstance(edit.get("visuals"), list):
        for idx, seg in enumerate(edit["visuals"]):
            if isinstance(seg, dict):
                visual_entries.append((seg, f"edit.visuals[{idx}]"))
    if isinstance(edit.get("chapters"), list):
        for c_idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("visuals"), list):
                for idx, seg in enumerate(ch["visuals"]):
                    if isinstance(seg, dict):
                        visual_entries.append((seg, f"edit.chapters[{c_idx}].visuals[{idx}]"))

    for seg, field_path in visual_entries:
        ref_id = (
            seg["item"]
            if isinstance(seg.get("item"), str)
            else (seg["id"] if isinstance(seg.get("id"), str) and seg["id"] in rows_by_item else None)
        )
        if not ref_id or ref_id not in rows_by_item:
            continue
        row = rows_by_item[ref_id]
        if row.get("job") != "video":
            continue
        spans = _valid_spans(row)
        if len(spans) < 2:
            continue
        internal_cuts = sorted({span[1] for span in spans[:-1]})

        raw_in = seg.get("in_s") if seg.get("in_s") is not None else seg.get("from_s")
        in_s = float(raw_in) if isinstance(raw_in, (int, float)) and not isinstance(raw_in, bool) else 0.0
        if isinstance(seg.get("out_s"), (int, float)) and not isinstance(seg.get("out_s"), bool):
            out_s = float(seg["out_s"])
        elif isinstance(seg.get("duration_s"), (int, float)) and not isinstance(seg.get("duration_s"), bool):
            out_s = in_s + float(seg["duration_s"])
        elif isinstance(seg.get("seconds"), (int, float)) and not isinstance(seg.get("seconds"), bool):
            out_s = in_s + float(seg["seconds"])
        elif (
            isinstance(seg.get("start"), (int, float))
            and isinstance(seg.get("end"), (int, float))
            and not isinstance(seg.get("start"), bool)
            and not isinstance(seg.get("end"), bool)
        ):
            out_s = in_s + max(0.0, float(seg["end"]) - float(seg["start"]))
        else:
            continue
        if out_s <= in_s:
            continue
        crossed = [c for c in internal_cuts if (in_s + SHOT_CROSS_MARGIN_S) < c < (out_s - SHOT_CROSS_MARGIN_S)]
        if crossed:
            seg_id = str(seg.get("id") or ref_id)
            found.append(warning(
                "visual_crosses_measured_shot",
                (
                    f"Visual `{seg_id}` ({field_path}) reads `{ref_id}` over [{in_s:.2f}, {out_s:.2f}] s, "
                    f"crossing measured shot cut(s) at {', '.join(f'{c:.2f} s' for c in crossed)} "
                    f"(measured spans: {spans}). Trim `in_s`/`duration_s` inside one measured shot span."
                ),
                segment=seg_id,
                item=ref_id,
                field=field_path,
                in_s=round(in_s, 3),
                out_s=round(out_s, 3),
                crossed_cuts=crossed,
                shots_measured=spans,
            ))

    return found


def waiting(shown: dict) -> dict | None:
    """The style that a board takes when the person approves the round that waits for their
    decision, as the board's view shows it: that round's words and its three test pictures, with
    the fingerprint that the decision names. None when no round waits for a decision.

    A plan may be checked against it, so that one stop asks the person both things at once: the
    look, and the price of the output in that look. Its estimate is the estimate after the
    approval, because the approved style is that round byte for byte. Nothing is paid on it until
    the person approved the style (`generate.start`)."""
    style = next(item for item in shown["items"] if item["id"] == files.STYLE)
    if style["waits"] != "decision":
        return None
    newest = style["rounds"][-1]
    return {**style, "state": WAITS, "round": newest["round"], "seen": newest["seen"], "words": newest["words"],
            "pictures": newest["kept"]}


def _at(error: dict, **more) -> dict:
    """An error with what the plan check adds to it: the item, the home of the rule, the step that repairs it."""
    return {**{k: v for k, v in error.items() if k != "fix"}, **more, "fix": error["fix"]}


# --- round 1: the shape, what is named, and the order ------------------------------------------------

def _no_items(plan: dict) -> dict:
    """The error of a video plan that makes nothing: what a $0.00 local film looks like, exactly."""
    example = {
        "version": files.PLAN_VERSION, "kind": "video",
        "format": plan.get("format") if isinstance(plan.get("format"), str) else "<format>",
        "board": plan.get("board") if isinstance(plan.get("board"), str) else "<board>",
        "sizes": plan.get("sizes") if isinstance(plan.get("sizes"), list) and plan.get("sizes") else ["<size>"],
        "items": [],
        "edit": {"beats": [{"id": "opening", "start": 0, "end": 3, "scene": "scenes/opening.html"}],
                 "visuals": [{"id": "shot-1", "source": "inbox/clip.mp4", "start": 3, "end": 8}]},
    }
    return fault(
        "shape", "items",
        "a video plan generates at least one item, or is a $0.00 local film: `items: []` with a timed "
        "`edit.beats[]` entry that has a Kit `widget` or a `scene` (the path of an `.html` file in the Workspace), "
        "an `edit.visuals[]` entry whose `source` is a media file in the Workspace, or a recording of somebody "
        "talking in `edit.presenter.source` or `edit.trims[].source`",
        plan.get("items"),
        "For a local film keep `items: []` and give `edit` one of those entries; one of them is enough. "
        f"The shape: {json.dumps(example, ensure_ascii=False)}. "
        "A script, captions or an end card alone make no film. To generate media instead, add an item with `id` and `job`.",
    )


def _shape(plan) -> list[dict]:
    """Every fault of the plan's shape: its head, then each item against the fields of its kind."""
    schema = files.PLAN
    if _local_video(plan) and plan.get("items") == []:
        props = schema["properties"]
        schema = {**schema, "properties": {**props, "items": {**props["items"], "minItems": 0}}}
    # Some clients use the short boolean form. Validate the equivalent
    # object without changing the caller's plan or its approval digest.
    if isinstance(plan, dict) and isinstance(plan.get("edit"), dict):
        edit = plan["edit"]
        audio = edit.get("audio")
        if isinstance(audio, dict) and isinstance(audio.get("native_audio"), bool):
            audio = {**audio, "native_audio": {"enabled": audio["native_audio"]}}
            plan = {**plan, "edit": {**edit, "audio": audio}}
    errors = shape.faults(plan, schema, what="a plan")
    if not isinstance(plan, dict):
        return errors
    if plan.get("kind") == "video" and not plan.get("items") and any(e.get("field") == "items" for e in errors):
        # A film with nothing to generate is allowed, but only in one shape. Say that shape
        # instead of "`items` holds at least 1", which reads as if a paid item were required.
        errors = [e for e in errors if e.get("field") != "items"] + [_no_items(plan)]
    known = list(files.ITEMS)
    seen: dict[str, int] = {}
    form = data.format(plan["format"]) if isinstance(plan.get("format"), str) else None
    stills = plan.get("kind") == "static" and (form or {}).get("kind", "static") == "static"   # a static output, by its kind and its format
    for i, item in enumerate(plan["items"] if isinstance(plan.get("items"), list) else ()):
        where = f"items[{i}]"
        if not isinstance(item, dict):
            continue   # the head's check has said that an item is an object
        if not isinstance(item.get("job"), str) or item["job"] not in known:
            errors.append(fault("shape", f"{where}.job", "an item says what kind of job makes it", item.get("job"),
                                f"Set `{where}.job` to one of: {', '.join(known)}.", allowed=known))
            continue
        if item["job"] == "video" and stills:
            errors.append(_still(i, item, plan["items"]))   # the fields of a clip would lead a repair away from a still
            continue
        errors += [_at(e, item=item.get("id")) for e in shape.faults(item, files.ITEMS[item["job"]], where, f"an item of the job `{item['job']}`")]
        if item.get("style") == files.WORDS_ONLY and _texts(item, "assets"):
            errors.append(_at(fault("shape", f"{where}.assets", "an item that takes the style in words only binds no picture, so it "
                                    "names no asset", item["assets"], f"Remove `{where}.assets`, or remove `{where}.style` so that the "
                                    "sheets and the style's pictures go with it."), item=item.get("id")))
        for field in ("assets", "refs"):
            names = [name for _, name in _texts(item, field)]
            errors += [_at(fault("shape", f"{where}.{field}[{j}]", f"`{field}` names each thing once", name,
                                 f"Remove the second `{name}` from `{where}.{field}`."), item=item.get("id"))
                       for j, name in enumerate(names) if name in names[:j]]
        shots = item.get("shots") if item["job"] == "video" and isinstance(item.get("shots"), list) else []
        lengths = [shot["seconds"] for shot in shots if isinstance(shot, dict) and isinstance(shot.get("seconds"), (int, float))
                   and not isinstance(shot.get("seconds"), bool)]
        if shots and len(lengths) == len(shots) and isinstance(item.get("seconds"), int) and abs(sum(lengths) - item["seconds"]) > 0.01:
            errors.append(_at(fault("shape", f"{where}.shots", "the shots of a clip fill its length, one after another",
                                    round(sum(lengths), 3), f"Make the `seconds` of the shots add up to {item['seconds']}, or set "
                                    f"`{where}.seconds` to their sum."), item=item.get("id")))
        if item["job"] == "video" and isinstance(item.get("joins"), list):
            seen_after: set[int] = set()
            n_shots = len(shots)
            for j, join in enumerate(item["joins"]):
                if not isinstance(join, dict):
                    continue
                after = join.get("after_shot")
                if not (isinstance(after, int) and not isinstance(after, bool)):
                    continue
                if n_shots < 2:
                    errors.append(_at(fault(
                        "shape", f"{where}.joins[{j}].after_shot",
                        "a clip needs at least 2 shots to declare inter-shot `joins`",
                        after,
                        f"Remove `{where}.joins`, or split `{where}.shots` into at least 2 shots.",
                    ), item=item.get("id")))
                elif after < 1 or after >= n_shots:
                    allowed_after = list(range(1, n_shots))
                    errors.append(_at(fault(
                        "shape", f"{where}.joins[{j}].after_shot",
                        f"`after_shot` names a transition after shot 1 to {n_shots - 1}",
                        after,
                        f"Set `{where}.joins[{j}].after_shot` to a whole number from 1 to {n_shots - 1}.",
                        allowed=allowed_after,
                    ), item=item.get("id")))
                elif after in seen_after:
                    errors.append(_at(fault(
                        "shape", f"{where}.joins[{j}].after_shot",
                        "`joins` declares at most one transition after each shot",
                        after,
                        f"Remove the duplicate join for `after_shot: {after}` in `{where}.joins`.",
                    ), item=item.get("id")))
                else:
                    seen_after.add(after)
        if item["job"] == "image":
            img_mode = str(item.get("mode") or "photo")
            if img_mode not in ("crop", "paste") and not (isinstance(item.get("seen"), str) and item["seen"].strip()):
                errors.append(_at(fault(
                    "shape", f"{where}.seen",
                    "an `image` item says what is in the frame in `seen` (unless `mode` is `crop` or `paste`)",
                    item.get("seen"),
                    f"Add a non-empty `{where}.seen` describing what is in the frame.",
                ), item=item.get("id")))
            if img_mode == "edit" and not item.get("source_image") and not item.get("paste"):
                errors.append(_at(fault(
                    "shape", f"{where}.source_image",
                    "an `image` item with `mode: edit` names `source_image` (or `paste`) to edit from",
                    None,
                    f"Set `{where}.source_image` to an earlier image item id or workspace photo path.",
                ), item=item.get("id")))
            if img_mode == "crop":
                if not item.get("source_image"):
                    errors.append(_at(fault(
                        "shape", f"{where}.source_image",
                        "an `image` item with `mode: crop` names `source_image` to zoom into",
                        None,
                        f"Set `{where}.source_image` to an earlier image item id or workspace photo path.",
                    ), item=item.get("id")))
                if not isinstance(item.get("crop"), dict):
                    errors.append(_at(fault(
                        "shape", f"{where}.crop",
                        "an `image` item with `mode: crop` declares `crop: {cx, top, width}`",
                        None,
                        f"Set `{where}.crop` with `cx`, `top`, and `width`.",
                    ), item=item.get("id")))
            if img_mode == "paste":
                paste_cfg = item.get("paste")
                if not isinstance(paste_cfg, dict):
                    errors.append(_at(fault(
                        "shape", f"{where}.paste",
                        "an `image` item with `mode: paste` declares `paste: {wide, close, from_crop|box}`",
                        None,
                        f"Set `{where}.paste` naming `wide`, `close`, and `from_crop` (or `box`).",
                    ), item=item.get("id")))
                elif not paste_cfg.get("from_crop") and not paste_cfg.get("box"):
                    errors.append(_at(fault(
                        "shape", f"{where}.paste",
                        "`paste` names either `from_crop` (earlier crop item id) or an explicit pixel `box`",
                        paste_cfg,
                        f"Set `{where}.paste.from_crop` to the matching crop item id, or pass `box: [x0, y0, x1, y1]`.",
                    ), item=item.get("id")))
        if item["job"] == "video" and item.get("end_frame") and not item.get("frame"):
            errors.append(_at(fault(
                "shape", f"{where}.end_frame",
                "`end_frame` requires an opening `frame` on the same video item",
                item.get("end_frame"),
                f"Set `{where}.frame` to the starting image item or workspace photo path.",
            ), item=item.get("id")))
        if item["job"] == "video" and item.get("says") and item.get("audio_mode") in ("native", "silent"):
            errors.append(_at(fault(
                "shape", f"{where}.audio_mode",
                "`says` cannot be combined with `audio_mode` set to `native` or `silent`",
                item["audio_mode"],
                f"Remove `{where}.says`, or set `{where}.audio_mode` to `speech` (or leave `audio_mode` out).",
                allowed=["speech"],
            ), item=item.get("id")))
        if item["job"] == "video" and item.get("speakers"):
            if not item.get("says") and item.get("audio_mode") != "speech":
                errors.append(_at(fault("shape", f"{where}.speakers", "`speakers` say words, and this clip has none", item["speakers"],
                                        f"Give the words in `{where}.says`, or remove `{where}.speakers`."), item=item.get("id")))
            if item.get("audio_source"):
                errors.append(_at(fault("shape", f"{where}.speakers", "a clip follows a recorded performance (`audio_source`) or speaks new words in a voice "
                                        "(`speakers`), and not both", item["speakers"],
                                        f"Remove `{where}.audio_source` to have the words of `says` in this voice, or `{where}.speakers` to follow the recording."),
                                  item=item.get("id")))
            if item.get("end_frame"):
                errors.append(_at(fault("shape", f"{where}.end_frame", "a clip that speaks in a Voice Sample lands on no given frame: the sample goes as a reference, "
                                        "and a model takes references or frames", item["end_frame"], f"Remove `{where}.end_frame` or `{where}.speakers`."), item=item.get("id")))
        if item["job"] == "voice" and "takes" in item and not item.get("describe"):
            errors.append(_at(fault("shape", f"{where}.takes", "only a voice from words (`describe`) is made more than once: a ready voice reads a line the same way", item["takes"],
                                    f"Remove `{where}.takes`, or say in `{where}.describe` how the voice sounds."), item=item.get("id")))
        if item["job"] == "speech":
            has_ref, has_source = isinstance(item.get("ref"), str), isinstance(item.get("source"), str)
            if has_ref == has_source:
                errors.append(_at(fault(
                    "shape", where,
                    "a `speech` item names either `ref` (an earlier item of this plan) or `source` (a file in the workspace), and not both",
                    {"ref": item.get("ref"), "source": item.get("source")},
                    f"Set either `{where}.ref` or `{where}.source` on `{item.get('id')}`.",
                ), item=item.get("id")))
        if item["job"] in ("video", "presenter") and isinstance(item.get("motion_guide"), dict):
            mg = item["motion_guide"]
            if mg.get("start_s") is not None and mg.get("end_s") is not None and float(mg["end_s"]) <= float(mg["start_s"]):
                errors.append(_at(fault(
                    "shape", f"{where}.motion_guide.end_s",
                    "`motion_guide.end_s` must exceed `motion_guide.start_s`",
                    mg.get("end_s"),
                    f"Set `{where}.motion_guide.end_s` strictly greater than `{where}.motion_guide.start_s`.",
                ), item=item.get("id")))
            if item["job"] == "video" and not item.get("frame") and not item.get("assets"):
                errors.append(_at(fault(
                    "consent", f"{where}.motion_guide",
                    "a `motion_guide` video item must anchor identity explicitly with an opening `frame` or approved Cast `assets` (zero-identity-cloning firewall)",
                    mg.get("source"),
                    f"Set `{where}.frame` (your brand keyframe/plate) or `{where}.assets` (approved Cast figure) so the reference video's third-party person is never cloned.",
                ), item=item.get("id")))
        if item["job"] == "presenter":
            has_aref, has_asrc = isinstance(item.get("audio_ref"), str), isinstance(item.get("audio_source"), str)
            if has_aref == has_asrc:
                errors.append(_at(fault(
                    "shape", where,
                    "a `presenter` item names either `audio_ref` (an earlier voice/video item) or `audio_source` (a workspace audio file), and not both",
                    {"audio_ref": item.get("audio_ref"), "audio_source": item.get("audio_source")},
                    f"Set either `{where}.audio_ref` or `{where}.audio_source` on `{item.get('id')}`.",
                ), item=item.get("id")))
            has_visual = any(isinstance(item.get(k), str) and item.get(k).strip() for k in ("asset", "frame", "reference_video"))
            if not has_visual:
                errors.append(_at(fault(
                    "shape", where,
                    "a `presenter` item names at least one visual identity source: `asset`, `frame`, or `reference_video`",
                    None,
                    f"Set `{where}.asset` (approved portrait Cast), `{where}.frame` (picked image item), or `{where}.reference_video`.",
                ), item=item.get("id")))
        if isinstance(item.get("id"), str):
            if item["id"] in seen:
                errors.append(_at(fault("shape", f"{where}.id", "each item has an id of its own", item["id"],
                                        f"Give `{where}` another id: `items[{seen[item['id']]}]` has this one."), item=item["id"]))
            seen.setdefault(item["id"], i)
    sizes = [name for name in plan["sizes"] if isinstance(name, str)] if isinstance(plan.get("sizes"), list) else []
    errors += [fault("shape", f"sizes[{k}]", "`sizes` names each size once: one size gives one finished file", name,
                     f"Remove the second `{name}` from `sizes`.") for k, name in enumerate(sizes) if name in sizes[:k]]
    for kind, name in (plan["models"] if isinstance(plan.get("models"), dict) else {}).items():
        if kind not in PAID:
            errors.append(fault("shape", f"models.{kind}", "`models` names a model for a kind of job that a model makes", kind,
                                f"Remove `models.{kind}`. The kinds are: {', '.join(PAID)}.", allowed=list(PAID)))
        elif not isinstance(name, str):
            errors.append(fault("shape", f"models.{kind}", f"`models.{kind}` is a text", name, f"Give `models.{kind}` the name of a model."))
    return errors


def _items(plan: dict) -> list[tuple[int, dict]]:
    """The items that the later checks can read: each with its place in the plan. An item whose
    id or kind has no shape is left to the shape's own errors."""
    listed = plan.get("items") if isinstance(plan.get("items"), list) else []
    return [(i, item) for i, item in enumerate(listed)
            if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("job"), str)
            and item["job"] in files.ITEMS]


def _texts(item: dict, field: str) -> list[tuple[int, str]]:
    """The names that a field of an item lists, each with its place."""
    listed = item.get(field) if isinstance(item.get(field), list) else []
    return [(j, name) for j, name in enumerate(listed) if isinstance(name, str)]


def _references(ws: Workspace, plan: dict, items: list[tuple[int, dict]]) -> tuple[list[dict], dict | None, dict | None]:
    """Everything that the plan names and that does not exist. Also the board and the format, when they do."""
    errors, board, form = [], None, None
    if isinstance(plan.get("format"), str):
        form = data.format(plan["format"])
        if form is None:
            known = data.formats()
            errors.append(fault("reference", "format", "`format` is a format of the platform", plan["format"],
                                f"Set `format` to one of: {', '.join(known)}.", allowed=known))
    if isinstance(plan.get("board"), str):
        try:
            board = files.board(ws, plan["board"])
        except Refused as no:
            errors += no.errors
    for k, name in enumerate(plan["sizes"] if isinstance(plan.get("sizes"), list) else ()):
        if isinstance(name, str) and re.fullmatch(files.SIZE, name) and frames.size(name) is None:
            known = data.sizes()
            errors.append(_at(fault("reference", f"sizes[{k}]", "a size that a plan names has a record", name,
                                    f"Set `sizes[{k}]` to one of: {', '.join(known)}; or give the size in pixels, such as 1080x1350.",
                                    allowed=known), source="packs/sizes"))
    ids = [item["id"] for _, item in items]
    assets = files.asset_ids(ws, board["id"]) if board else []
    for i, item in items:
        if isinstance(item.get("layout"), str) and data.layout(item["layout"]) is None:
            known = data.layouts()
            errors.append(_at(fault("reference", f"items[{i}].layout", "`layout` is a layout of the kit", item["layout"],
                                    f"Set `items[{i}].layout` to one of: {', '.join(known)}.", allowed=known), item=item["id"]))
        for j, name in _texts(item, "assets") if board else ():
            if name not in assets:
                fix = f"Name one of: {', '.join(assets)}; or draw `{name}` first with `board_draw`." if assets else \
                    f"Draw `{name}` first with `board_draw`: the board has no asset yet."
                errors.append(_at(fault("reference", f"items[{i}].assets[{j}]", "an item names assets of the plan's board", name,
                                        fix, allowed=assets), item=item["id"]))
        for field, name in ([(f"speakers[{j}]", name) for j, name in _texts(item, "speakers")] + ([("speaker", item["speaker"])] if isinstance(item.get("speaker"), str) else [])) if board else ():
            if name not in assets:
                errors.append(_at(fault("reference", f"items[{i}].{field}", "a speaker is a Cast member of the plan's board", name,
                                        f"Name one of: {', '.join(assets)}." if assets else "Draw the member first with `cast` (`action: draw`).", allowed=assets), item=item["id"]))
        for j, name in _texts(item, "refs"):
            if name not in ids:
                errors.append(_at(fault("reference", f"items[{i}].refs[{j}]", "`refs` names items of this plan", name,
                                        f"Name one of: {', '.join(ids)}.", allowed=ids), item=item["id"]))
        takes = {}
        if photo(item) or end_photo(item):
            models = plan.get("models") if isinstance(plan.get("models"), dict) else {}
            model = item.get("model") or models.get("video") or data.default_model(FILM)
            takes = ((data.model(model) if isinstance(model, str) else None) or {}).get("takes") or {}
        if photo(item):
            minimum = (takes.get("first_frame") or {}).get("min_side", PHOTO_SIDE)
            errors += _photo_faults(ws, i, item, field="frame", min_side=minimum)
        elif isinstance(item.get("frame"), str):
            stills = [other["id"] for _, other in items if other["job"] == "image"]
            still = next((other for _, other in items if other["id"] == item["frame"]), None)
            plan_reuse_items = set((plan.get("reuse_from") or {}).get("items") or ()) if isinstance(plan.get("reuse_from"), dict) else set()
            still_reused = bool(still and (still.get("reuse_from") or item["frame"] in plan_reuse_items))
            still_auto_single = bool(
                still
                and str(still.get("mode") or "photo") in ("edit", "crop", "paste")
                and int(still.get("takes") or 1) == 1
            )
            if item["frame"] in stills and still.get("pick") is not True and not still_reused and not still_auto_single:
                errors.append(_at(fault("reference", f"items[{i}].frame", "a clip starts on the take of a still that a person picks",
                                        item["frame"], f"Add `pick: true` to the item `{item['frame']}`, and give it `takes` "
                                        "to choose from."), item=item["id"]))
            if item["frame"] in stills and isinstance(item.get("shape"), str) and still.get("shape") != item["shape"]:
                errors.append(_at(fault("reference", f"items[{i}].frame", "a clip keeps the shape of the still that it starts on",
                                        still.get("shape"), f"Give `{item['frame']}` the shape {item['shape']}, or give "
                                        f"`{item['id']}` the shape {still.get('shape')}.", allowed=[item["shape"]]), item=item["id"]))
            if item["frame"] not in stills:
                fix = f"Name one of: {', '.join(stills)}." if stills else \
                    "Add an `image` item that draws the still from the sheets, with `pick: true`, and name its id."
                errors.append(_at(fault("reference", f"items[{i}].frame", "`frame` names an image item of this plan", item["frame"],
                                        fix, allowed=stills), item=item["id"]))
        if end_photo(item):
            minimum = (takes.get("last_frame") or {}).get("min_side", PHOTO_SIDE)
            errors += _photo_faults(ws, i, item, field="end_frame", min_side=minimum)
        elif isinstance(item.get("end_frame"), str):
            stills = [other["id"] for _, other in items if other["job"] == "image"]
            still = next((other for _, other in items if other["id"] == item["end_frame"]), None)
            plan_reuse_items = set((plan.get("reuse_from") or {}).get("items") or ()) if isinstance(plan.get("reuse_from"), dict) else set()
            still_reused = bool(still and (still.get("reuse_from") or item["end_frame"] in plan_reuse_items))
            still_auto_single = bool(
                still
                and str(still.get("mode") or "photo") in ("edit", "crop", "paste")
                and int(still.get("takes") or 1) == 1
            )
            if item["end_frame"] in stills and still.get("pick") is not True and not still_reused and not still_auto_single:
                errors.append(_at(fault("reference", f"items[{i}].end_frame", "a clip lands on the take of a still that a person picks",
                                        item["end_frame"], f"Add `pick: true` to the item `{item['end_frame']}`, or use `mode: edit` with `takes: 1`."),
                                  item=item["id"]))
            if item["end_frame"] in stills and isinstance(item.get("shape"), str) and still.get("shape") != item["shape"]:
                errors.append(_at(fault("reference", f"items[{i}].end_frame", "a clip keeps the shape of the still that it lands on",
                                        still.get("shape"), f"Give `{item['end_frame']}` the shape {item['shape']}, or give "
                                        f"`{item['id']}` the shape {still.get('shape')}.", allowed=[item["shape"]]), item=item["id"]))
            if item["end_frame"] not in stills:
                fix = f"Name one of: {', '.join(stills)}." if stills else \
                    "Add an `image` item (or a workspace photo path) for `end_frame`."
                errors.append(_at(fault("reference", f"items[{i}].end_frame", "`end_frame` names an image item of this plan or a workspace photo",
                                        item["end_frame"], fix, allowed=stills), item=item["id"]))
        if item["job"] == "image" and isinstance(item.get("source_image"), str):
            if _is_photo_path(item["source_image"]):
                errors += _photo_faults(ws, i, item, field="source_image", check_ratio=False)
            else:
                stills = [other["id"] for _, other in items if other["job"] == "image" and other["id"] != item["id"]]
                if item["source_image"] not in stills:
                    fix = f"Name one of: {', '.join(stills)}." if stills else \
                        "Add an earlier `image` item or pass a workspace photo path such as `inbox/step0.jpg`."
                    errors.append(_at(fault("reference", f"items[{i}].source_image",
                                            "`source_image` names an earlier image item or a workspace photo",
                                            item["source_image"], fix, allowed=stills), item=item["id"]))
        if item["job"] == "image" and isinstance(item.get("paste"), dict):
            stills = [other["id"] for _, other in items if other["job"] == "image" and other["id"] != item["id"]]
            for pkey in ("wide", "close"):
                pval = item["paste"].get(pkey)
                if not isinstance(pval, str):
                    continue
                if _is_photo_path(pval):
                    errors += _photo_faults(ws, i, item, field=f"paste.{pkey}", check_ratio=False, raw_value=pval)
                elif pval not in stills:
                    errors.append(_at(fault("reference", f"items[{i}].paste.{pkey}",
                                            f"`paste.{pkey}` names an earlier image item or a workspace photo",
                                            pval, f"Name one of: {', '.join(stills)}." if stills else "Add an earlier image item or workspace photo.",
                                            allowed=stills), item=item["id"]))
            fcrop = item["paste"].get("from_crop")
            if isinstance(fcrop, str):
                crop_stills = [
                    other["id"] for _, other in items
                    if other["job"] == "image" and other["id"] != item["id"] and isinstance(other.get("crop"), dict)
                ]
                if fcrop not in crop_stills:
                    errors.append(_at(fault("reference", f"items[{i}].paste.from_crop",
                                            "`paste.from_crop` names an earlier image item with `crop`",
                                            fcrop, f"Name one of: {', '.join(crop_stills)}." if crop_stills else "Add an earlier `crop` item first.",
                                            allowed=crop_stills), item=item["id"]))
        if item["job"] == "speech" and isinstance(item.get("ref"), str):
            audio_sources = [other["id"] for _, other in items if other["job"] in ("voice", "video", "presenter")]
            if item["ref"] not in audio_sources:
                fix = f"Name one of: {', '.join(audio_sources)}." if audio_sources else \
                    "Add a `voice`, `video`, or `presenter` item to transcribe, or set `source` to an audio file in the workspace."
                errors.append(_at(fault("reference", f"items[{i}].ref", "`ref` names a `voice`, `video`, or `presenter` item of this plan",
                                        item["ref"], fix, allowed=audio_sources), item=item["id"]))
        if item["job"] == "sfx" and isinstance(item.get("ref"), str):
            video_sources = [other["id"] for _, other in items if other["job"] in ("video", "presenter")]
            if item["ref"] not in video_sources:
                fix = f"Name one of: {', '.join(video_sources)}." if video_sources else \
                    "Add a `video` or `presenter` item for video-synced foley, or omit `ref` for text-to-SFX."
                errors.append(_at(fault("reference", f"items[{i}].ref", "`ref` on an `sfx` item names a `video` or `presenter` item of this plan",
                                        item["ref"], fix, allowed=video_sources), item=item["id"]))
        if item["job"] == "presenter":
            if isinstance(item.get("asset"), str) and board and item["asset"] not in assets:
                fix = f"Name one of: {', '.join(assets)}; or draw `{item['asset']}` first with `cast` (`action: draw`)." if assets else \
                    f"Draw `{item['asset']}` first with `cast` (`action: draw`): the board has no Cast asset yet."
                errors.append(_at(fault("reference", f"items[{i}].asset", "a `presenter` item names an asset of the plan's board",
                                        item["asset"], fix, allowed=assets), item=item["id"]))
            if isinstance(item.get("audio_ref"), str):
                audio_sources = [other["id"] for _, other in items if other["job"] in ("voice", "video")]
                if item["audio_ref"] not in audio_sources:
                    fix = f"Name one of: {', '.join(audio_sources)}." if audio_sources else \
                        "Add a `voice` item to drive lip-sync, or set `audio_source` to an audio file in the workspace."
                    errors.append(_at(fault("reference", f"items[{i}].audio_ref", "`audio_ref` names a `voice` or `video` item of this plan",
                                            item["audio_ref"], fix, allowed=audio_sources), item=item["id"]))
            if isinstance(item.get("audio_source"), str):
                raw_asrc = item["audio_source"].strip()
                if not raw_asrc or raw_asrc.startswith(("/", "\\")) or "://" in raw_asrc or ".." in raw_asrc.split("/"):
                    errors.append(_at(fault("reference", f"items[{i}].audio_source", "`audio_source` stays confined inside the workspace",
                                            item["audio_source"], "Give a relative path inside the workspace."), item=item["id"]))
                else:
                    try:
                        resolved_a = ws.path(raw_asrc)
                    except ValueError:
                        resolved_a = None
                    if resolved_a is None or not resolved_a.is_file():
                        errors.append(_at(fault("reference", f"items[{i}].audio_source", "`audio_source` names an audio file in the workspace",
                                                item["audio_source"], "Put the audio file in the workspace and pass its relative path."),
                                          item=item["id"]))
            if isinstance(item.get("reference_video"), str):
                raw_vref = item["reference_video"].strip()
                video_ids = [other["id"] for _, other in items if other["job"] == "video"]
                if raw_vref not in video_ids:
                    if not raw_vref or raw_vref.startswith(("/", "\\")) or "://" in raw_vref or ".." in raw_vref.split("/"):
                        errors.append(_at(fault("reference", f"items[{i}].reference_video",
                                                "`reference_video` names an earlier `video` item or a workspace-relative video file",
                                                item["reference_video"], "Pass a `video` item id or a relative path inside the workspace."),
                                          item=item["id"]))
                    else:
                        try:
                            resolved_v = ws.path(raw_vref)
                        except ValueError:
                            resolved_v = None
                        if resolved_v is None or not resolved_v.is_file():
                            errors.append(_at(fault("reference", f"items[{i}].reference_video",
                                                    "`reference_video` names an earlier `video` item or an existing workspace video file",
                                                    item["reference_video"], "Put the video file in the workspace or name a `video` item id."),
                                              item=item["id"]))
        if item["job"] in ("video", "presenter") and isinstance(item.get("motion_guide"), dict):
            raw_msrc = str(item["motion_guide"].get("source") or "").strip()
            if not raw_msrc or raw_msrc.startswith(("/", "\\")) or "://" in raw_msrc or ".." in raw_msrc.split("/"):
                errors.append(_at(fault(
                    "reference", f"items[{i}].motion_guide.source",
                    "`motion_guide.source` stays confined inside the active workspace",
                    raw_msrc,
                    "Pass a workspace-relative video path (for example `boards/<board_id>/videos/primary_reference.mp4`).",
                ), item=item["id"]))
            else:
                try:
                    resolved_m = ws.path(raw_msrc)
                except ValueError:
                    resolved_m = None
                if resolved_m is None or not resolved_m.is_file():
                    errors.append(_at(fault(
                        "reference", f"items[{i}].motion_guide.source",
                        "`motion_guide.source` names an existing local video file in the workspace",
                        raw_msrc,
                        "Stage the reference clip inside the Board or Account folder first and pass its relative path.",
                    ), item=item["id"]))
        if item["job"] == "speech" and isinstance(item.get("source"), str):
            raw_src = item["source"].strip()
            if not raw_src or raw_src.startswith(("/", "\\")) or "://" in raw_src or ".." in raw_src.split("/"):
                errors.append(_at(fault("reference", f"items[{i}].source", "`source` stays confined inside the workspace",
                                        item["source"], "Give a relative path inside the workspace."), item=item["id"]))
            else:
                try:
                    resolved = ws.path(raw_src)
                except ValueError:
                    resolved = None
                if resolved is None or not resolved.is_file():
                    errors.append(_at(fault("reference", f"items[{i}].source", "`source` names an audio or video file in the workspace",
                                            item["source"], "Put the audio or video file in the workspace and pass its relative path."),
                                      item=item["id"]))
        if item["job"] == "voice" and isinstance(item.get("person"), str):
            person_id = item["person"]
            try:
                consent = files.person(ws, person_id)
            except Refused:
                consent = None
            if consent is None or consent.get("withdrawn") is not None or "voice" not in (consent.get("covers") or ()):
                errors.append(_at(fault("missing", f"items[{i}].person",
                                        "a cloned real-person voice requires active consent covering `voice`", person_id,
                                        f"Record consent for `{person_id}` covering `voice` with `cast` (`action: consent`)."),
                                  item=item["id"], step={"tool": "cast", "args": {"action": "consent", "person": person_id}}))
        if isinstance(item.get("model"), str):
            errors += [_at(e, item=item["id"]) for e in _known_model(item["model"], item["job"], f"items[{i}].model")]
        if isinstance(item.get("preset"), str) and data.static_preset(item["preset"]) is None:
            known_presets = data.static_presets()
            errors.append(_at(fault("reference", f"items[{i}].preset", "`preset` is a static preset of the catalog", item["preset"],
                                    f"Set `items[{i}].preset` to one of: {', '.join(known_presets[:12])}...", allowed=known_presets),
                              item=item["id"], source="packs/static/presets.yaml"))
        if isinstance(item.get("vertical"), str) and data.static_vertical(item["vertical"]) is None:
            known_verts = data.static_verticals()
            errors.append(_at(fault("reference", f"items[{i}].vertical", "`vertical` is a vertical brief of the catalog", item["vertical"],
                                    f"Set `items[{i}].vertical` to one of: {', '.join(known_verts[:12])}...", allowed=known_verts),
                              item=item["id"], source="packs/static/verticals.yaml"))
    for kind, name in (plan["models"] if isinstance(plan.get("models"), dict) else {}).items():
        if kind in PAID and isinstance(name, str):
            errors += _known_model(name, kind, f"models.{kind}")
    return errors, board, form


def _known_model(name: str, kind: str, field: str) -> list[dict]:
    if data.model(name) is not None:
        return []
    able = data.models(kind)
    return [_at(fault("reference", field, "a plan names a model of the registry", name,
                      f"Set `{field}` to one of: {', '.join(able)}, or leave it out.", allowed=able), source="registry")]


def _order(items: list[tuple[int, dict]]) -> list[dict]:
    """An item names only an item of an earlier kind, or one of its own kind above it. So no
    item waits for one that is made after it, and a circle cannot be written."""
    errors = []
    rank = {item["id"]: (files.JOBS.index(item["job"]), i) for i, item in reversed(items)}   # the first of a repeated id
    for i, item in items:
        mine = (files.JOBS.index(item["job"]), i)
        may = [name for name, (kind, at) in rank.items() if kind < mine[0] or (kind == mine[0] and at < i)]
        paste_cfg = item.get("paste") if isinstance(item.get("paste"), dict) else {}
        named = (_texts(item, "refs")
                 + ([("frame", item["frame"])] if isinstance(item.get("frame"), str) else [])
                 + ([("end_frame", item["end_frame"])] if isinstance(item.get("end_frame"), str) else [])
                 + ([("source_image", item["source_image"])] if isinstance(item.get("source_image"), str) else [])
                 + ([("paste.wide", paste_cfg["wide"])] if isinstance(paste_cfg.get("wide"), str) else [])
                 + ([("paste.close", paste_cfg["close"])] if isinstance(paste_cfg.get("close"), str) else [])
                 + ([("paste.from_crop", paste_cfg["from_crop"])] if isinstance(paste_cfg.get("from_crop"), str) else [])
                 + ([("ref", item["ref"])] if isinstance(item.get("ref"), str) else [])
                 + ([("audio_ref", item["audio_ref"])] if isinstance(item.get("audio_ref"), str) else [])
                 + ([("reference_video", item["reference_video"])] if isinstance(item.get("reference_video"), str) and item["reference_video"] in rank else []))
        for j, name in named:
            if name in rank and name not in may:
                kind = files.JOBS[rank[name][0]]
                how = f"Move `{name}` above `{item['id']}` in `items`, or remove it from `refs`." if kind == item["job"] and name != item["id"] \
                    else f"Remove `{name}` from `refs`: an item of the job `{item['job']}` cannot take " \
                         f"{'itself' if name == item['id'] else f'an item of the job `{kind}`, which is made after it'}."
                at = f"items[{i}].{j}" if isinstance(j, str) else f"items[{i}].refs[{j}]"
                errors.append(_at(fault("order", at, "an item names only an item of an earlier kind of job, or one "
                                        f"of its own kind above it; {ORDER}", name, how, allowed=may), item=item["id"]))
    return errors


# --- round 2: the format, the models, and what only a person can give --------------------------------

def _format(plan: dict, form: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """The rules of the plan's format. A rule that the format's head does not hold is off."""
    name, source = plan["format"], f"packs/formats/{plan['format']}.md"
    errors = []
    if plan["kind"] != form["kind"]:
        errors.append(fault("format", "kind", f"the format {name} is a {form['kind']} output", plan["kind"],
                            f"Set `kind` to {form['kind']}, or choose a format of the kind {plan['kind']}.", allowed=[form["kind"]]))
    panels = [(i, item) for i, item in items if item["job"] == "panel"]
    if "panels" in form:
        low, high = form["panels"]
        if not low <= len(panels) <= high:
            span = f"{low}" if low == high else f"{low} to {high}"
            errors.append(fault("format", "items", f"a plan of the format {name} holds {span} panel(s)", len(panels),
                                f"Give the plan {span} item(s) of the job `panel`."))
    clips = [item for _, item in items if item["job"] == "video"]
    if "videos" in form:
        low, high = form["videos"]
        if not low <= len(clips) <= high:
            span = f"{low}" if low == high else f"{low} to {high}"
            errors.append(fault("format", "items", f"a plan of the format {name} holds {span} clip(s)", len(clips),
                                f"Give the plan {span} item(s) of the job `video`."))
    most = (form.get("words") or {}).get("max")
    for i, item in panels if most is not None else ():
        cap = most
        if cap > 0 and form.get("allow_layout_slots") and isinstance(item.get("layout"), str):
            lay = data.layout(item["layout"])
            if isinstance(lay, dict) and isinstance(lay.get("slots"), dict):
                layout_text_slots = sum(
                    1 for spec in lay["slots"].values() if isinstance(spec, dict) and spec.get("type") == "text"
                )
                cap = max(cap, layout_text_slots)
        if len(item.get("words") or ()) > cap:
            fix = f"Remove `words` from `{item['id']}`: this format sets no words." if cap == 0 else \
                f"Keep at most {cap} line(s) in `items[{i}].words`."
            errors.append(_at(fault("format", f"items[{i}].words", f"a panel of the format {name} holds at most {cap} line(s) of words",
                                    len(item["words"]), fix), item=item["id"]))
    return [_at(e, source=source) for e in errors] + [_at(e, source="the kinds of output") for e in _kinds(plan, items)]


DRAWN = ("an `image` or `video` item names only drawn assets of the board; an exact file, such as a logo, is never "
         "drawn: a panel places it byte for byte")
STILLS = "a static output is made of pictures: it holds no `video` item, and a panel shows only `image` items"
SIZED = "a size of a video output is the size of its clip: the clip's `shape` at the short side of its `resolution`"


def _still(i: int, item: dict, items: list) -> dict:
    """The error of a `video` item in a static output. It is given in the first round, in the
    place of the fields that a clip lacks: a client that added `seconds`, `resolution` and `shots`
    by those errors was refused again in the second round, and needed a third call."""
    shown = [panel.get("id") for panel in items if isinstance(panel, dict) and panel.get("job") == "panel"
             and isinstance(panel.get("refs"), list) and item.get("id") in panel["refs"]]
    on = f" The panel {', '.join(f'`{p}`' for p in shown)} then shows the still." if shown else ""
    name = item.get("id") if isinstance(item.get("id"), str) else f"items[{i}]"
    return _at(fault("format", f"items[{i}].job", STILLS, item["job"],
                     f"Make `{name}` a still: set `items[{i}].job` to `image`, keep its `shape`, write what the "
                     f"picture shows in `seen`, and leave out `seconds`, `resolution` and `shots`.{on} For a clip, "
                     "choose a format of the kind video.", allowed=["image"]), item=item.get("id"), source="the kinds of output")


def _kinds(plan: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """What the kind of output allows. A static output holds no clip: a panel that showed one was
    priced and paid for, and its movie file stood where the picture goes. The sizes of a video
    output are the size of its clip, which the model renders: no step makes another one."""
    errors = []
    if plan["kind"] == "static":
        for i, item in items:
            if item["job"] in (*AUDIO_JOBS, "presenter"):
                errors.append(_at(fault("format", f"items[{i}].job",
                                        "a static output holds no voice, music, sfx, presenter, or transcription items", item["job"],
                                        f"Remove `{item['id']}` from `items`, or choose a format of the kind video.",
                                        allowed=["image"]), item=item["id"]))
        return errors   # a clip in a static output is refused in round 1 (`_still`); in a format of clips, `kind` is the fault
    clips = [item for _, item in items if item["job"] == "video" and isinstance(item.get("shape"), str)
             and isinstance(item.get("resolution"), str)]
    if not clips:
        return errors
    edited = isinstance(plan.get("edit"), dict)
    own = {item["id"]: frames.clip_size(item["shape"], item["resolution"]) for item in clips}
    first = clips[0]
    for k, size_name in enumerate(plan["sizes"]):
        width, height = frames.size(size_name)["px"]
        if f"{width}x{height}" in own.values():
            continue
        if any(
            own_sz and abs(width - int(own_sz.split("x")[0])) <= 1 and abs(height - int(own_sz.split("x")[1])) <= 1
            for own_sz in own.values()
        ):
            continue   # tolerate 1 px odd/even rounding on long side (e.g. 480x853 vs 480x854)
        if edited and any(abs(width / height - frames.ratio(item["shape"])) < 0.02 for item in clips):
            continue   # edited video builds onto the target delivery canvas matching the clip's aspect ratio
        if any(own[item["id"]] is None and abs(width / height - frames.ratio(item["shape"])) < 0.01 for item in clips):
            continue   # a quality that does not name its pixels: the shape alone is held
        sized = own[first["id"]] or "the pixels of its shape"
        errors.append(fault("format", f"sizes[{k}]", SIZED, size_name,
                            f"Set `sizes[{k}]` to {sized}: the clip `{first['id']}` is {first['shape']} at {first['resolution']}. "
                            "Or change the clip's `shape` or `resolution`.", allowed=[size for size in own.values() if size]))
    return errors


def _unsafe_rel_path(raw: str) -> bool:
    cleaned = raw.strip()
    return (
        not cleaned
        or cleaned.startswith(("/", "\\"))
        or "://" in cleaned
        or "\x00" in cleaned
        or ".." in re.split(r"[/\\]", cleaned)
    )


def _edit_audio(ws: Workspace, plan: dict, board: dict) -> list[dict]:
    """Validate `edit.audio` extensions: kind-only SFX against board Manner `sfx_policy`,
    `music_cues` path safety, and `mix_automation` window bounds."""
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    blocks: list[tuple[dict, str, bool]] = []
    if isinstance(edit.get("audio"), dict):
        blocks.append((edit["audio"], "edit.audio", False))
    if isinstance(edit.get("chapters"), list):
        for idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("audio"), dict):
                blocks.append((ch["audio"], f"edit.chapters[{idx}].audio", True))

    relevant = [
        (audio, prefix, check_shapes)
        for audio, prefix, check_shapes in blocks
        if any(audio.get(k) is not None for k in ("sfx", "music_cues", "mix_automation"))
    ]
    if not relevant:
        return []

    errors: list[dict] = []
    sfx_policy: str | None = None
    if any(audio.get("sfx") is not None for audio, _, _ in relevant):
        try:
            manner = timeline.load_manner(ws, board["id"])
        except Refused as no:
            return list(no.errors)
        sfx_policy = str((manner.get("sound") or {}).get("sfx_policy") or "kit_allowed")

    for audio, prefix, check_shapes in relevant:
        if (raw_cues := audio.get("music_cues")) is not None:
            if check_shapes:
                cue_errs = shape.faults(raw_cues, {"type": "array", "items": files.MUSIC_CUE},
                                        field=f"{prefix}.music_cues", what=f"{prefix}.music_cues")
                errors += cue_errs
                if cue_errs:
                    raw_cues = None
            if isinstance(raw_cues, list):
                for j, cue in enumerate(raw_cues):
                    if isinstance(cue, dict) and isinstance(cue.get("file"), str) and _unsafe_rel_path(cue["file"]):
                        errors.append(fault(
                            "file", f"{prefix}.music_cues[{j}].file",
                            "a music cue `file` stays confined inside the workspace (or names a music item id)",
                            cue["file"],
                            "Use a workspace-relative audio path (no `..`, leading `/`, or URL) or a plan `music` item id.",
                        ))

        if (raw_auto := audio.get("mix_automation")) is not None:
            if check_shapes:
                auto_errs = shape.faults(raw_auto, {"type": "array", "items": files.MIX_AUTOMATION},
                                         field=f"{prefix}.mix_automation", what=f"{prefix}.mix_automation")
                errors += auto_errs
                if auto_errs:
                    raw_auto = None
            if isinstance(raw_auto, list):
                for j, win in enumerate(raw_auto):
                    if not isinstance(win, dict):
                        continue
                    s, e = win.get("start_s"), win.get("end_s")
                    if isinstance(s, (int, float)) and isinstance(e, (int, float)) and not isinstance(s, bool) and not isinstance(e, bool):
                        if float(e) <= float(s):
                            errors.append(fault(
                                "shape", f"{prefix}.mix_automation[{j}].end_s",
                                "`end_s` must be greater than `start_s`",
                                e,
                                f"Set `{prefix}.mix_automation[{j}].end_s` greater than {s}.",
                            ))

        if (raw_sfx := audio.get("sfx")) is not None:
            if check_shapes:
                sfx_errs = shape.faults(raw_sfx, {"type": "array", "items": files.SFX_ENTRY},
                                        field=f"{prefix}.sfx", what=f"{prefix}.sfx")
                errors += sfx_errs
                if sfx_errs:
                    raw_sfx = None
            if isinstance(raw_sfx, list):
                errors += timeline.validate_sfx_entries(raw_sfx, sfx_policy=sfx_policy or "kit_allowed", field_prefix=f"{prefix}.sfx")
                for j, entry in enumerate(raw_sfx):
                    if isinstance(entry, dict) and isinstance(entry.get("file"), str) and _unsafe_rel_path(entry["file"]):
                        errors.append(fault(
                            "file", f"{prefix}.sfx[{j}].file",
                            "an SFX `file` stays confined inside the workspace",
                            entry["file"],
                            "Use a workspace-relative audio path (no `..`, leading `/`, or URL).",
                        ))
    return errors


def _unread_audio(plan: dict) -> list[dict]:
    """The names in `edit.audio` that nothing reads: a typing error, or a setting that does not exist, would pass in silence."""
    said = []
    for block, where in _edit_blocks(plan):
        for name in block["audio"] if isinstance(block.get("audio"), dict) else ():
            if name in files.AUDIO_SETTINGS:
                continue
            near = difflib.get_close_matches(str(name), files.AUDIO_SETTINGS, n=1)
            said.append(warning(
                "audio_setting_unread",
                f"`{where}.audio.{name}` is not a setting, so it changes nothing. "
                + (f"`{near[0]}` is one: {files.AUDIO_SETTINGS[near[0]]}. " if near else "")
                + "These are read: " + "; ".join(f"`{key}` ({what})" for key, what in files.AUDIO_SETTINGS.items()) + ".",
                field=f"{where}.audio.{name}"))
    return said[:1] + [{**row, "message": row["message"].split(" These are read:")[0]} for row in said[1:]]


def _edit_blocks(plan: dict) -> list[tuple[dict, str]]:
    """The edit and each of its chapters, with the field that holds it."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    chapters = edit.get("chapters") if isinstance(edit.get("chapters"), list) else ()
    return [(edit, "edit"), *((ch, f"edit.chapters[{idx}]") for idx, ch in enumerate(chapters) if isinstance(ch, dict))]


def _edit_motion_blur(plan: dict) -> list[dict]:
    """`motion_blur` of the edit and of each chapter says how far the shutter opens."""
    errors: list[dict] = []
    for block, where in _edit_blocks(plan):
        try:
            timeline.motion_blur_degrees(block.get("motion_blur"), f"{where}.motion_blur")
        except Refused as refused:
            errors += refused.errors
    return errors


def _edit_joins(plan: dict) -> list[dict]:
    """Each entry of `joins`, in the edit and in each chapter, fits the record of a join in the Kit."""
    (edit, _), *chapters = blocks = _edit_blocks(plan)
    errors: list[dict] = []
    if edit.get("chapters") is not None and not isinstance(edit["chapters"], list):
        errors.append(fault("shape", "edit.chapters", "`chapters` is a list with one object for each chapter.", edit["chapters"],
                            "Write [{\"id\": ..., \"title\": ..., \"beats\": [...]}], or leave it out."))
    if chapters and edit.get("joins"):
        errors.append(fault("shape", "edit.joins", "A film in chapters keeps each join in the chapter whose cut it covers.", None,
                            "Move the entry to edit.chapters[n].joins, with `at` counted from the start of that chapter."))
    for block, where in blocks:
        timed = block.get("joins")
        if isinstance(timed, list):
            # The second of a moment is known once the voice is timed. Until then it stands after all others, clear of each.
            after = 10 + max((row["at"] for row in timed if isinstance(row, dict) and isinstance(row.get("at"), (int, float))), default=0)
            timed = [{**{k: v for k, v in row.items() if k != "at_moment"}, "at": after + 3 * n} if joins.waits(row) else row
                     for n, row in enumerate(timed)]
        try:
            joins.compile_joins(timed, field=f"{where}.joins")
        except Refused as refused:
            errors += refused.errors
    return errors


def _edit_trims(ws: Workspace, plan: dict, items: list[tuple[int, dict]]) -> list[dict]:
    """Validate declarative `edit.trims` keep-ranges (`out_s > in_s` and workspace-confined `source`)."""
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    errors: list[dict] = []
    if edit.get("words") is not None and not isinstance(edit["words"], list):
        errors.append(fault("shape", "edit.words", "`edit.words` is the list of words itself, each with `word`, `start` and `end`", edit["words"],
                            "Give the list, or name a file that holds `{\"words\": [...]}` in `edit.audio.speech_file`."))
    raw_trims = edit.get("trims")
    if not isinstance(raw_trims, list) or not raw_trims:
        return errors
    item_ids = {item["id"] for _, item in items}
    for j, entry in enumerate(raw_trims):
        if not isinstance(entry, dict):
            continue
        src = entry.get("source")
        if isinstance(src, str) and src not in item_ids and _unsafe_rel_path(src):
            errors.append(fault(
                "file", f"edit.trims[{j}].source",
                "a trim `source` stays confined inside the workspace (or names a plan item id)",
                src,
                "Use a workspace-relative media path (no `..`, leading `/`, or URL) or a plan item id.",
            ))
        in_s, out_s = entry.get("in_s"), entry.get("out_s")
        if (
            isinstance(in_s, (int, float)) and isinstance(out_s, (int, float))
            and not isinstance(in_s, bool) and not isinstance(out_s, bool)
            and float(out_s) <= float(in_s)
        ):
            errors.append(fault(
                "shape", f"edit.trims[{j}].out_s",
                "`out_s` must be greater than `in_s`",
                out_s,
                f"Set `edit.trims[{j}].out_s` greater than {in_s}.",
            ))
        elif isinstance(src, str) and src not in item_ids and isinstance(out_s, (int, float)) and not isinstance(out_s, bool):
            try:
                lasts = timeline._media_seconds(ws, src) if ws.path(src).is_file() else None
            except ValueError:
                lasts = None
            if lasts and float(out_s) > lasts + 0.5:
                errors.append(fault(
                    "shape", f"edit.trims[{j}].out_s", f"`{src}` lasts {lasts:.2f} s, and a range ends inside it", out_s,
                    f"Set `edit.trims[{j}].out_s` to at most {lasts:.2f}.",
                ))
    return errors


def _edit_visual_sources(ws: Workspace, plan: dict, items: list[tuple[int, dict]], run_id: str | None) -> list[dict]:
    """Each `edit.visuals[].source` that names a file names one that is in the Workspace.

    A source is a plan item id, a row of the Run's manifest, or a media path. A path is read from
    the Account folder or from the Run's own folder, as the timeline reads it. Checked here so
    that a missing clip is refused with the plan, before a build that would fail on it.
    """
    edit = plan.get("edit")
    if not isinstance(edit, dict):
        return []
    entries: list[tuple[dict, str]] = []
    if isinstance(edit.get("visuals"), list):
        entries += [(seg, f"edit.visuals[{i}]") for i, seg in enumerate(edit["visuals"]) if isinstance(seg, dict)]
    if isinstance(edit.get("chapters"), list):
        for c, chapter in enumerate(edit["chapters"]):
            if isinstance(chapter, dict) and isinstance(chapter.get("visuals"), list):
                entries += [(seg, f"edit.chapters[{c}].visuals[{i}]")
                            for i, seg in enumerate(chapter["visuals"]) if isinstance(seg, dict)]
    if isinstance(edit.get("trims"), list):   # an unsafe path there is for `_edit_trims` to refuse
        entries += [(t, f"edit.trims[{i}]") for i, t in enumerate(edit["trims"])
                    if isinstance(t, dict) and not _unsafe_rel_path(str(t.get("source") or ""))]
    if isinstance(edit.get("presenter"), dict):
        entries.append((edit["presenter"], "edit.presenter"))
    if not entries:
        return []
    known = {item["id"] for _, item in items}
    if run_id:
        run_folders = [run_id]
    else:   # no Run is named yet: a path inside any Run's folder is there
        runs_dir = ws.path("runs")
        run_folders = sorted(p.name for p in runs_dir.iterdir() if p.is_dir()) if runs_dir.is_dir() else []
    if run_id:
        try:   # a row of the Run's manifest is a source too, as the timeline binds it
            known |= {str(row["item"]) for row in files.manifest(ws, run_id).get("rows") or ()
                      if isinstance(row, dict) and row.get("item")}
        except (Refused, OSError, ValueError, TypeError):
            pass
    errors: list[dict] = []
    for seg, where in entries:
        src = seg.get("source")
        if not isinstance(src, str) or not src.strip() or src in known:
            continue
        cleaned = src.strip()
        if _unsafe_rel_path(cleaned):
            errors.append(fault(
                "file", f"{where}.source",
                "a visual `source` stays confined inside the workspace (or names a plan item id)", src,
                "Use a workspace-relative media path (no `..`, leading `/`, or URL) or a plan item id.",
            ))
            continue
        if ws.account_id and cleaned.startswith(f"accounts/{ws.account_id}/"):
            cleaned = cleaned[len(f"accounts/{ws.account_id}/"):]
        candidates = [("",)] if cleaned.startswith(("runs/", "boards/")) else [("",), *(("runs", rid) for rid in run_folders)]
        there = False
        for prefix in candidates:
            try:
                if ws.path(*(p for p in prefix if p), cleaned).is_file():
                    there = True
                    break
            except ValueError:
                continue
        if not there:
            errors.append(fault(
                "file", f"{where}.source",
                "a visual `source` names a media file that is in the Workspace, or a plan item id", src,
                "Put the footage or photo in the Account folder and give its path from there, such as "
                "`inbox/clip.mp4`, or name the plan item that makes it"
                + (f" ({', '.join(sorted(k for k in known if k))})." if any(known) else "."),
            ))
    return errors


def _edit_anchors(plan: dict) -> tuple[list[dict], list[dict]]:
    """Validate the Semantic Anchor markup of every spoken part (`edit.script`, or each item's `says` / `text`) and every
    `during_selection` / `at_moment` reference across `edit` visuals, beats, and SFX (ADR-0014)."""
    errors: list[dict] = []
    warnings: list[dict] = []
    scripts = talk.scripts(plan)
    refs = anchors.collect_anchor_refs(plan)

    for script in scripts:
        for err in script["parsed"]["errors"]:
            errors.append(fault(
                "shape", script["field"], err["message"], err["token"],
                f"Fix the semantic anchor or dual-text syntax in `{script['field']}`.",
            ))
    for name, first, again in talk.twice(scripts):
        errors.append(fault(
            "reference", again["field"], f"a mark has one name in the whole film, and `{name}` stands in `{first['field']}` and in `{again['field']}`",
            name, f"Give one of the two another name, such as `{name}-2`, and use that name where a picture or a sound waits for it.",
        ))

    if refs and not scripts:
        for ref in refs:
            errors.append(fault(
                "reference", ref["field"],
                f"`{ref['field']}` references {ref['kind']} `{ref['name']}`, but the plan has no script declaring semantic anchors",
                ref["name"],
                f"Add `edit.script` (or annotate the `says` or `text` of the item that speaks) declaring `@{{{ref['name']}}}`.",
            ))
        return errors, warnings

    defined_sels = {name for script in scripts for name in script["parsed"]["selections"]}
    defined_moms = {name for script in scripts for name in script["parsed"]["moments"]}
    unread = {name: part["field"] for part in talk.parts(plan) if part["script"] for name in talk.names(talk.read(part))} if talk.film_script(plan) else {}

    def where_to(name: str, mark: str) -> str:
        if name in unread:
            return (f"It stands in `{unread[name]}`, and `edit.script` is the script of the whole film, so no other line is read for marks. Put it in "
                    "`edit.script`, or leave `edit.script` out.")
        return f"{mark} in the line that says it (`edit.script`, or the `says` or `text` of an item), or pick a declared one."

    used_sels: set[str] = set()
    used_moms: set[str] = set()

    for ref in refs:
        if ref["kind"] == "selection":
            if ref["name"] in defined_sels:
                used_sels.add(ref["name"])
            else:
                errors.append(fault(
                    "reference", ref["field"],
                    f"selection `{ref['name']}` is not declared in the plan's script",
                    ref["name"],
                    where_to(ref["name"], f"Wrap the target words with `@{{{ref['name']}}} ... @{{/{ref['name']}}}`"),
                    allowed=sorted(defined_sels) if defined_sels else None,
                ))
        else:
            if ref["name"] in defined_moms:
                used_moms.add(ref["name"])
            else:
                errors.append(fault(
                    "reference", ref["field"],
                    f"moment `{ref['name']}` is not declared in the plan's script",
                    ref["name"],
                    where_to(ref["name"], f"Insert `@{{{ref['name']}!}}` at the target word"),
                    allowed=sorted(defined_moms) if defined_moms else None,
                ))

    parts = talk.parts(plan)
    for part in parts if len(parts) > 1 and not talk.film_script(plan) else ():
        waits = sorted((used_sels | used_moms) & set(talk.names(talk.read(part)))) if part["script"] else []
        if waits and not part["reads"]:
            warnings.append(warning(
                "marks_nobody_reads",
                f"`{part['id']}` has no transcript, so the seconds of {', '.join(f'`{name}`' for name in waits)} would only be guessed. Add a `speech` item "
                f"with `ref: {part['id']}`.",
                item=part["id"], anchors=waits,
            ))

    unused = sorted((defined_sels - used_sels) | (defined_moms - used_moms))
    if unused:
        warnings.append(warning(
            "unused_semantic_anchor",
            f"Declared semantic anchor(s) not referenced by any visual, beat, or SFX: {', '.join(unused)}. "
            "Bind them via `during_selection` / `at_moment` or remove unused markers.",
            anchors=unused,
        ))
    return errors, warnings


def _style_meta(ws: Workspace, board: dict, style: dict) -> dict:
    """Return style frontmatter metadata enriched with optional `defaults.realism_tier` from `style.yaml`."""
    meta = dict(style.get("meta") or {})
    if meta.get("realism_tier") or (isinstance(meta.get("defaults"), dict) and meta["defaults"].get("realism_tier")):
        return meta
    candidates = [ws.path("boards", board["id"], "style.yaml")]
    slug = str((meta.get("derived_from") or {}).get("pack") or board.get("style") or "").strip()
    if slug and not files.style_file(ws, board["id"]).is_file():
        candidates.append(data.packs_dir() / "styles" / slug / "style.yaml")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        defaults = raw.get("defaults") if isinstance(raw, dict) else None
        tier = defaults.get("realism_tier") if isinstance(defaults, dict) else None
        if tier:
            meta["realism_tier"] = tier
            break
    return meta


def _frame_shows_person(items: list[tuple[int, dict]], item: dict) -> bool:
    """Whether the still that a clip opens on is drawn with a person in it, by its own words."""
    still = next((other for _, other in items if other["id"] == item.get("frame")), None) or {}
    return prompt._shows_mentions_person(still.get("seen", ""))


def _models(ws: Workspace, plan: dict, board: dict, shown: dict, items: list[tuple[int, dict]], form: dict,
            preview: bool = False) -> tuple[list, list, dict, list]:
    """For each item that a model makes: the model that makes it, what it binds and its prompt.
    What the model cannot do is an error of the class `model`; what only a person can give, an
    approved style or an approved asset, is one of the class `missing`, with the step that repairs it.

    The sheets of the item's assets are bound first, in the order of the plan, and all of them
    must fit the model. The style's own pictures show the look and take the room that is left:
    a warning says when one stays behind."""
    errors, warnings, paid = [], [], []
    near_still: list[str] = []   # the clips that open on a still which goes as a reference, because a voice goes with it
    by_id = {item["id"]: item for item in shown["items"]}
    style = waiting(shown) or by_id[files.STYLE]
    if preview:   # what a preview prices is the style as it is now
        style = {**style, "state": "approved"}
    style_meta = _style_meta(ws, board, style)
    tier = prompt.resolve_realism_tier(style["words"], meta=style_meta)
    seen = {files.STYLE: style["seen"]}
    if not preview:
        errors += _undecided_style(shown, board)
    for i, item in items:
        if item["job"] not in PAID:
            continue
        where = f"items[{i}]"
        named = next((field for field, has in ((f"{where}.model", "model" in item), (f"models.{item['job']}", item["job"] in plan.get("models", {})))
                      if has), None)
        img_mode = str(item.get("mode") or "photo") if item["job"] == "image" else "photo"
        if item["job"] == "image" and img_mode in ("crop", "paste"):
            if style["state"] in ("approved", WAITS):
                d_extra: dict = {}
                if img_mode == "crop":
                    src_val = item["source_image"]
                    if _is_photo_path(src_val):
                        p_src = ws.path(src_val)
                        d_extra["source_file"] = {"file": ws.rel(p_src), "sha256": files.sha256(p_src)}
                    derived_spec = {
                        "kind": "crop",
                        "source_image": None if _is_photo_path(src_val) else src_val,
                        **({"source_file": d_extra["source_file"]} if "source_file" in d_extra else {}),
                        "crop": dict(item["crop"]),
                    }
                else:
                    p_cfg = dict(item["paste"])
                    w_val, c_val = p_cfg["wide"], p_cfg["close"]
                    derived_spec = {
                        "kind": "paste",
                        "wide": None if _is_photo_path(w_val) else w_val,
                        "close": None if _is_photo_path(c_val) else c_val,
                        **({"wide_file": {"file": ws.rel(ws.path(w_val)), "sha256": files.sha256(ws.path(w_val))}} if _is_photo_path(w_val) else {}),
                        **({"close_file": {"file": ws.rel(ws.path(c_val)), "sha256": files.sha256(ws.path(c_val))}} if _is_photo_path(c_val) else {}),
                        **({"from_crop": p_cfg["from_crop"]} if p_cfg.get("from_crop") else {}),
                        **({"box": list(p_cfg["box"])} if p_cfg.get("box") else {}),
                        "feather": float(p_cfg.get("feather", 0.03)),
                    }
                    d_extra = {k: derived_spec[k] for k in ("wide_file", "close_file") if k in derived_spec}
                paid.append({
                    "item": item["id"],
                    "kind": "image",
                    "model": f"deterministic-{img_mode}",
                    "digest": _item_digest({**item, **d_extra}),
                    "assets": {},
                    "takes": 1,
                    "pick": False,
                    "frame": None,
                    "derived": derived_spec,
                    "faces": False,
                    "frame_faces": False,
                    "untried": [],
                    "test": None,
                    "job": {"prompt": "", "shape": item["shape"], "pictures": []},
                })
            continue
        if item["job"] == "image" and img_mode in ("compose", "rerender"):
            reg_tasks = data.registry().get("tasks") or {}
            compose_task_name = static_compose.STATIC_COMPOSE_TASK if static_compose.STATIC_COMPOSE_TASK in reg_tasks else PAID["image"]
            default_model = data.default_model(
                compose_task_name,
                field="retry_default" if img_mode == "rerender" else "default",
            )
        else:
            default_model = data.default_model(voices.MAKE if item["job"] == "voice" and item.get("describe") else PAID[item["job"]])
        if item["job"] in ("voice", "video") and item.get("describe") and (
                no := voices.invented(ws, board["id"], item)):
            errors += [_at({**one, "field": f"{where}.{one['field']}"}, item=item["id"]) for one in no]
            continue
        read_by = (files.voice(ws, board["id"], item["speaker"]) or {}).get("model") if item.get("speaker") else None   # a voice is this voice on its own model
        model = item.get("model") or plan.get("models", {}).get(item["job"]) or (read_by if data.model(read_by or "") else None) or default_model
        if item["job"] == "voice" and item.get("describe"):
            model = item.get("model") or default_model   # what reads the film's voice-over has ready voices, and makes none up
            if not (rules := ((data.model(model) or {}).get("takes") or {}).get("described_voice")) or (
                    tongue := _plan_language(ws, plan, item) or "en") not in rules["languages"]:
                errors.append(_at(fault("model", f"{where}.model", "a model makes a voice up from words, in a language that it speaks", model if not rules else tongue,
                                        "Leave `model` out for the one that does it. " if not rules else
                                        f"It speaks {', '.join(rules['languages'])}. For another language `cast` (`action: keep`, `payload: {{voice: {{describe, line}}}}`) writes "
                                        "the plan of a short clip instead."), item=item["id"]))
                continue
        if item["job"] in AUDIO_JOBS:
            ready = style["state"] in ("approved", WAITS)
            if item.get("speaker") and not item.get("describe"):   # the voice that read the member's sample reads this too
                if (no := voices.reader_faults(ws, board, item)):
                    errors += [_at({**one, "field": f"{where}.{one['field']}"}, item=item["id"], asset=item["speaker"]) for one in no]
                    continue
                item = voices.reader(ws, board, item)
            job = _audio_job(ws, plan, items, item, model=model)
            if item["job"] != "speech" and not str(job.get("prompt") or "").strip():
                words_field = "text" if item["job"] == "voice" else "prompt"
                errors.append(_at(fault(
                    "shape", f"{where}.{words_field}", f"a `{item['job']}` item holds words to make its sound from",
                    item.get(words_field), f"Write `{where}.{words_field}`: blank text is never sent to a paid model.",
                ), item=item["id"]))
                continue
            no = jobs.faults({"model": model, "kind": item["job"], "job": job})
            if no:
                fields = {"model": named or f"{where}.model", "seconds": f"{where}.seconds"}
                errors += [_at({**jobs.bare(e), "field": fields.get(e["field"], where)},
                               item=item["id"], source=f"registry: {model}") for e in no]
                continue
            unheard = _sound_without_its_clip(item, model, where)
            if unheard:   # `plan check` refuses it. A Run that was approved before goes on, with a word about it
                warnings.append(warning("sfx_without_its_clip", unheard["fix"], field=unheard["field"], item=item["id"]))
            if ready:
                ref_field = (
                    {"video_ref": item["ref"]}
                    if item["job"] == "sfx" and item.get("ref")
                    else ({"ref": item["ref"]} if item.get("ref") else {})
                )
                paid.append({"item": item["id"], "kind": item["job"], "model": model, "digest": _item_digest(item),
                             "assets": {}, "takes": item.get("takes", 1), "pick": False, "frame": None,
                             **ref_field,
                             "faces": False, "frame_faces": False, "untried": [], "test": None, "job": job})
            continue
        if item["job"] == "presenter":
            p_errors, p_warns, p_paid = _presenter_model(ws, plan, board, by_id, style, items, i, item, form, model, named, seen)
            errors += p_errors
            warnings += p_warns
            if p_paid is not None:
                paid.append(p_paid)
            continue
        record = data.model(model) or {}
        if record.get("generation_status") == jobs.UNTESTED:
            warnings.append(warning(
                "untested_generation",
                f"Generation with {model} is untested. A cost preview cannot confirm a successful output or turnaround.",
                item=item["id"], model=model,
            ))
        needs = record.get("prompt") or {}
        # Keep the numeric plan shape for the delivery canvas. Only the provider's
        # request can ask it to choose the aspect of a text-only clip.
        direction = dict(item.get("direction") or {})
        request_shape = item["shape"]
        if item["job"] == "video" and "aspect" in direction:
            aspect = direction.pop("aspect")
            shapes = (record.get("makes") or {}).get("shapes") or ()
            if aspect != "auto" or aspect not in shapes or item.get("frame") or item.get("end_frame"):
                errors.append(_at(fault(
                    "model", f"{where}.direction.aspect",
                    "Automatic aspect requires a text-only clip and a model that supports it", aspect,
                    "Remove direction.aspect. Set shape to the delivery ratio and match any supplied frames.",
                ), item=item["id"]))
                continue
            request_shape = aspect
            warnings.append(warning(
                "automatic_video_aspect",
                f"The generated aspect can differ from {item['shape']}. Check framing before assembly.",
                item=item["id"], shape=item["shape"],
            ))
        if item["job"] == "video" and item.get("element_refs") and record and not files.most_pictures(record):
            errors.append(_at(fault(
                "model", f"{where}.element_refs", f"{model} takes no reference images", item["element_refs"],
                "Put the subject in a first frame or select a model that accepts reference images.",
            ), item=item["id"]))
            continue
        if item["job"] == "video" and (record.get("makes") or {}).get("sound_required"):
            if item.get("audio_mode") == "silent":
                errors.append(_at(fault(
                    "model", f"{where}.audio_mode", f"{model} always generates sound", "silent",
                    "Use native audio and mute the clip during assembly, or choose a model with optional audio.",
                ), item=item["id"]))
                continue
            if not item.get("audio_mode") and not item.get("says"):
                item = {**item, "audio_mode": "native"}
        assets, pictures, ready = [], [], style["state"] in ("approved", WAITS)
        is_compose = item["job"] == "image" and img_mode in ("compose", "rerender")
        comp_spec = item.get("composition") if isinstance(item.get("composition"), dict) else {}
        panel_uses_logo = is_compose and any(
            other["job"] == "panel" and item["id"] in other.get("refs", ()) and bool(other.get("assets"))
            for _, other in items
        )
        draw_logo = False
        logo_will_composite = panel_uses_logo
        logo_pics: list[dict] = []
        person_pics: list[dict] = []
        subject_pics: list[dict] = []
        has_exact_subject = False
        for j, name in enumerate(item.get("assets", ())):
            asset, held = files.asset(ws, board["id"], name), by_id[name]
            if held["kind"] == files.EXACT:
                exact_path = files.exact_file(ws, board["id"], asset)
                exact_blob = exact_path.read_bytes() if exact_path.is_file() else b""
                is_raster = bool(exact_blob) and media.picture(exact_blob[:16]) is not None
                if not is_raster:
                    ready = False
                    placed = " To show it, name it in the `assets` of a `panel`, which places it as it is." if plan["kind"] == "static" else ""
                    errors.append(_at(fault("model", f"{where}.assets[{j}]", DRAWN, name,
                                            f"Remove `{name}` from `{where}.assets`.{placed}"), item=item["id"], asset=name))
                    continue
                if held["state"] != "approved":
                    ready = False
                    errors.append(_at(_unapproved(board["id"], held, f"{where}.assets[{j}]"), item=item["id"], asset=name))
                    continue
                seen[name] = held["seen"]
                assets.append(asset)
                is_logo_asset = (
                    name.lower() == "logo"
                    or "logo" in name.lower()
                    or "logo" in str(asset.get("what") or "").lower()
                    or "wordmark" in str(asset.get("what") or "").lower()
                )
                if is_compose and is_logo_asset:
                    gate = pictures_adapter.inspect_logo(exact_blob)
                    want_draw = comp_spec.get("draw_logo", "auto")
                    if img_mode == "rerender" or panel_uses_logo or want_draw is False or (want_draw == "auto" and not gate.get("draw_logo_safe")):
                        logo_will_composite = True
                        draw_logo = False
                    else:
                        draw_logo = True
                        logo_will_composite = False
                        logo_pics.append({
                            "file": ws.rel(exact_path),
                            "sha256": files.sha256(exact_path),
                            "role": "logo",
                            "kind": "logo",
                            "name": asset["name"],
                            "people": False,
                            "shows": f"is the exact brand logo of {asset['name']}. Preserve every letterform and colour faithfully",
                        })
                else:
                    has_exact_subject = True
                    pic_entry = {
                        "file": ws.rel(exact_path),
                        "sha256": files.sha256(exact_path),
                        "role": "reference",
                        "kind": "product",
                        "name": asset["name"],
                        "people": False,
                        "shows": (
                            f"is an exact reference photograph of {asset['name']} ({asset['what']}). "
                            "Keep its exact silhouette, proportions, colours, printed label, and packaging unchanged"
                        ),
                    }
                    subject_pics.append(pic_entry)
                    pictures.append(pic_entry)
                if asset.get("rights") == "reference":
                    warnings.append(warning(
                        "reference_rights_unpublished",
                        (
                            f"Asset `{name}` on `{item['id']}` is kept with `rights: reference` (internal pilot/test use only). "
                            "Do not publish or deliver this output externally without `mine` or `licensed` rights."
                        ),
                        item=item["id"],
                        asset=name,
                    ))
                continue
            sheet = next((c for c in held["candidates"] if c["seen"] == held["seen"]), None)
            if held["state"] != "approved" or sheet is None:
                ready = False
                errors.append(_at(_unapproved(board["id"], held, f"{where}.assets[{j}]"), item=item["id"], asset=name))
                continue
            seen[name] = held["seen"]
            assets.append(asset)
            sheet_pic = {"file": sheet["file"], "sha256": files.sha256(ws.path(sheet["file"])),
                         "role": "sheet", "kind": "person" if cast.people(asset["kind"]) else "reference",
                         "name": asset["name"], "people": cast.people(asset["kind"]),
                         **({"cast": True} if item["job"] == "video" and cast.people(asset["kind"]) else {}),
                         "shows": data.sheet(asset["kind"])["bound"].format(name=asset["name"])}
            if cast.people(asset["kind"]):
                person_pics.append(sheet_pic)
            else:
                subject_pics.append(sheet_pic)
            pictures.append(sheet_pic)
        if is_compose:
            # Production reference ordering: [logo?], [person?], [product/property1..N]
            pictures = [*logo_pics, *person_pics, *subject_pics]
        element_refs = list(item.get("element_refs") or ())
        clip = item["job"] == "video"
        is_edit_img = item["job"] == "image" and img_mode == "edit"
        # A photo of the account's beside no `mode` is the thing that a new picture shows: it goes as a reference, and the scene is new.
        of_photo = _shows_a_photo(item)
        edit_src = item.get("source_image") if is_edit_img or of_photo else None
        edit_src_real = (is_edit_img or of_photo) and _is_photo_path(edit_src)
        has_frame = clip and "frame" in item
        # A clip that starts on a new picture of such a thing takes its look from that picture, as one that starts on a photo does.
        on_thing = has_frame and any(_shows_a_photo(other) for _, other in items if other["id"] == item["frame"])
        has_end_frame = clip and "end_frame" in item
        spoken_in: list[dict] = []   # the Voice Sample of each speaker
        if clip and item.get("speakers") and not item.get("describe"):   # a voice from words is made here, for this speaker
            spoken_in, no = voices.bind(ws, board, item, record, _plan_language(ws, plan, item))
            if no:
                errors += [_at({**one, "field": f"{where}.{one['field']}"}, item=item["id"]) for one in no]
                continue
        # A model takes frames or references with one request, so a still that goes with a voice is a reference too.
        frame_as_ref = has_frame and not has_end_frame and not _with_frame(model) and (
            bool(spoken_in) or bool(assets or element_refs) and _first_frame_as_ref(model))
        binds = (not has_frame or _with_frame(model) or frame_as_ref) and not has_end_frame
        if not binds:
            pictures = []   # the still that the clip starts on holds the assets
        elif frame_as_ref:
            pictures = [{**p, "role": "reference", "lock": True} for p in pictures]
        edit_src_slot = 1 if isinstance(edit_src, str) else 0
        pic_count = (len(pictures) + len(element_refs) + (1 if frame_as_ref else 0) + edit_src_slot) if binds else 0
        job = {"shape": item["shape"], "pictures": [{}] * pic_count}   # enough for the model's limits
        if clip:
            job.update({"seconds": item["seconds"], "resolution": item["resolution"],
                        **({"frame": {}} if has_frame and not frame_as_ref else {}),
                        **({"end_frame": {}} if has_end_frame else {})})
        framed = _frame_assets(ws, board, items, item) if has_frame else []
        end_framed = _frame_assets(ws, board, items, item, field="end_frame") if has_end_frame else []
        frame_faces = any(cast.people(asset["kind"]) for asset in framed)
        end_frame_faces = any(cast.people(asset["kind"]) for asset in end_framed)
        faces = binds and (any(cast.people(asset["kind"]) for asset in assets) or (frame_as_ref and frame_faces))
        first_frame_faces = False if frame_as_ref else frame_faces
        no = jobs.faults({"model": model, "kind": item["job"], "job": job, "faces": faces, "frame_faces": first_frame_faces,
                          "end_frame_faces": end_frame_faces, "speaks": clip and bool(item.get("says"))})
        if job["pictures"] and not no and not (needs.get("names") or {}).get("picture"):
            words = "Use a model that takes pictures, or name no asset in this item."
            no.append({**fault("model", "pictures", f"the record of {model} says how a prompt names a bound picture", None, words),
                       "need": "names", "own": words, "also": ""})
        if no:
            fields = {"shape": f"{where}.shape", "pictures": f"{where}.assets", "model": named or f"{where}.model",
                      "seconds": f"{where}.seconds", "resolution": f"{where}.resolution", "frame": f"{where}.frame",
                      "end_frame": f"{where}.end_frame", "says": f"{where}.says"}
            errors += [_at({**jobs.bare(e), "field": fields.get(e["field"], where),
                            "fix": _repair(e, Site(ws, board, items, item, where), form, model, assets, frame_as_ref=frame_as_ref)},
                           item=item["id"], source=f"registry: {model}") for e in no]
            continue
        untried = jobs.untried(data.model(model), {"faces": faces, "frame_faces": first_frame_faces, "end_frame_faces": end_frame_faces})
        least = shortest(data.model(model)) if clip else None
        # A clip that needs what nobody has tried: the short test of it comes first, unless this clip is that test.
        test = None if not (untried and least) else "this" if (item["seconds"], item["resolution"]) == (least["seconds"], least["resolution"]) \
            else "first"
        for what in (jobs.UNTRIED[field] for field in untried):
            warnings.append(f"Nobody has tried {what} on {model}: its record says `{jobs.UNTESTED}`. `{item['id']}` needs it, so the "
                            "provider may refuse it. " + (
                                "This clip is the short test of it: the shortest that the model makes, at its lowest quality. Its "
                                f"result goes into the model's record by the operator's command `{TEST_COMMAND}`." if test == "this" else
                                "A short clip of the same assets at the lowest quality shows it for less: make that first, and the "
                                "record of the model gets the result." + (" The run's `next` names it." if test else "")))
        if (data.model(model) or {}).get("account_id") == jobs.UNTESTED and not data.model(model).get("own_id"):
            warnings.append(f"`{item['id']}` goes to {model} under the model's public id: the host's own file names no id of this "
                            f"account for it, and the registry says of the public id `{data.model(model)['account_id']}`. The "
                            f"provider may refuse it for that alone. Name the account's own id in {data.HOST_FILE} of the host "
                            "(outside git), under `models`.")
        if spoken_in and has_frame:
            near_still.append(f"`{item['id']}`")
        if ready:
            words_only = item.get("style") == files.WORDS_ONLY
            real = clip and photo(item)
            end_real = clip and end_photo(item)
            is_static_plan = plan.get("kind") == "static"
            seen_has_person = (not clip) and prompt._shows_mentions_person(item.get("seen", ""))
            no_people_flag = (not clip) and bool(item.get("no_people"))
            authored = clip and prompt.authored_shots(needs, direction)
            skip_moodboard = (
                words_only or authored
                or real
                or has_end_frame
                or (bool(element_refs) and item.get("include_moodboard") is not True)
                or ((is_edit_img or of_photo) and item.get("include_moodboard") is not True)
                or (item.get("include_moodboard") is False)
                or (is_compose and item.get("include_moodboard") is not True)
                or (no_people_flag and item.get("include_moodboard") is not True)
                or (is_static_plan and not clip and has_exact_subject and not seen_has_person and item.get("include_moodboard") is not True)
            )
            reserved = len(pictures) + len(element_refs) + (1 if frame_as_ref else 0) + edit_src_slot
            room = max(0, files.most_pictures(data.model(model)) - reserved) if binds and not skip_moodboard else 0
            pictures += [{**picture, **({"role": "reference"} if frame_as_ref else {}),
                          **({"example": True} if clip else {}), "shows": looks.guide()["bound"]}
                         for picture in style["pictures"][:room]]
            if words_only:
                warnings.append(f"`{item['id']}` takes the board's style in words only (`{where}.style`): none of the style's "
                                f"{len(style['pictures'])} picture(s) is bound, and no file leaves the workspace with it. Its prompt "
                                "holds the style's parts unchanged.")
            elif binds and not skip_moodboard and len(style["pictures"]) > room:
                warnings.append(f"{len(style['pictures']) - room} of the style's {len(style['pictures'])} picture(s) do not go with "
                                f"`{item['id']}`: {model} binds {files.most_pictures(data.model(model))} with one request, and the "
                                "sheets of its assets come first. The words of the style go with it whole.")
            # The layout that shows the picture says where its subject stands and which part stays plain.
            # A clip that starts on a photo of the account's takes its look from the photo: the style's words
            # would paint the real place over, so the prompt says how the camera moves and keeps the rest.
            start_on = {"file": ws.rel(ws.path(item["frame"])), "sha256": files.sha256(ws.path(item["frame"]))} if real else None
            end_on = {"file": ws.rel(ws.path(item["end_frame"])), "sha256": files.sha256(ws.path(item["end_frame"]))} if end_real else None
            edit_src_on = {"file": ws.rel(ws.path(edit_src)), "sha256": files.sha256(ws.path(edit_src))} if edit_src_real else None
            edit_base_ref = {
                "role": "reference",
                "people": False,
                "shows": "is the base photograph to edit while keeping camera angle, framing, lighting, colours, and every unchanged surface identical",
            }
            if of_photo:
                pictures = [{**edit_src_on, "role": "reference", "people": False, "shows": THING}, *pictures]
            elif is_edit_img and edit_src_real and not item.get("crop"):
                pictures = [{**edit_src_on, **edit_base_ref}, *pictures]
            opening_ref = {"role": "reference", "opening_frame": True, "people": False, "shows": "",
                           **({"cast": True} if frame_faces or _frame_shows_person(items, item) else {})}
            if frame_as_ref and real:
                pictures = [{**start_on, **opening_ref}, *pictures]
            if is_edit_img and isinstance(edit_src, str) and (not edit_src_real or item.get("crop")):
                prompt_pictures = [edit_base_ref, *pictures]
            else:
                prompt_pictures = [opening_ref, *pictures] if frame_as_ref and not real else pictures
            acct = _account_record(ws)
            clip_lang = item.get("language") or plan.get("language") or ((acct or {}).get("language") if item.get("says") else None)
            speaks_words = bool(item.get("says") or str(item.get("audio_mode") or "").lower() == "speech")
            clip_dialect = _dialect_for(item, plan, acct, clip_lang) if speaks_words else None
            subjects = [*assets, *framed]
            if is_compose:
                colours, _ = frames.look(ws, board["id"])
                preset_doc = data.static_preset(item["preset"]) if item.get("preset") else None
                vertical_doc = data.static_vertical(item["vertical"]) if item.get("vertical") else None
                brand_name = str((acct or {}).get("name") or board.get("name") or "")
                c_lang = str(plan.get("language") or (acct or {}).get("language") or "en")
                c_dialect = _dialect_for({}, plan, acct, c_lang) or ""
                ref_roles = [
                    {
                        "role": str(p.get("role") or "reference"),
                        "kind": str(p.get("kind") or "reference"),
                        "label": str(p.get("name") or p.get("file") or "reference"),
                    }
                    for p in pictures
                ]
                has_people_compose = (not no_people_flag) and (
                    any(cast.people(a["kind"]) for a in assets) or seen_has_person
                )
                is_thumb = any(
                    any(int(w) <= 168 for w in (frames.size(sz) or {}).get("seen_at", ()))
                    for sz in plan.get("sizes", ())
                )
                ref_panel = next(
                    (
                        other for _, other in items
                        if other.get("job") == "panel" and item["id"] in (other.get("refs") or ())
                    ),
                    None,
                )
                panel_logo_pl = ref_panel.get("logo_placement") if isinstance(ref_panel, dict) else None
                safe_top_pct = 0.0
                safe_bottom_pct = 0.0
                for sz in plan.get("sizes", ()):
                    sz_doc = (frames.video_size if plan.get("kind") == "video" else frames.size)(sz)
                    if isinstance(sz_doc, dict) and isinstance(sz_doc.get("px"), list) and len(sz_doc["px"]) == 2:
                        sh = float(sz_doc["px"][1] or 0)
                        sbox = sz_doc.get("safe")
                        if sh > 0 and isinstance(sbox, list) and len(sbox) == 4:
                            safe_top_pct = max(safe_top_pct, (float(sbox[1]) / sh) * 100.0)
                            safe_bottom_pct = max(safe_bottom_pct, ((sh - float(sbox[3])) / sh) * 100.0)
                if img_mode == "rerender":
                    words = static_compose.build_quiet_rerender_brief(
                        item,
                        brand=brand_name,
                        colours=colours,
                        preset_doc=preset_doc,
                        ref_roles=ref_roles,
                        language=c_lang,
                        dialect=c_dialect,
                        panel_logo_placement=panel_logo_pl,
                        safe_top_pct=safe_top_pct,
                        safe_bottom_pct=safe_bottom_pct,
                    )
                else:
                    words = static_compose.build_compose_prompt(
                        item,
                        brand=brand_name,
                        colours=colours,
                        style_words=style["words"],
                        preset_doc=preset_doc,
                        vertical_doc=vertical_doc,
                        draw_logo=draw_logo,
                        logo_will_composite=logo_will_composite,
                        ref_roles=ref_roles,
                        has_people=has_people_compose,
                        language=c_lang,
                        dialect=c_dialect,
                        is_thumbnail=is_thumb,
                        panel_logo_placement=panel_logo_pl,
                        safe_top_pct=safe_top_pct,
                        safe_bottom_pct=safe_bottom_pct,
                    )
            else:
                manner_dir = (_board_manner(ws, board).get("direction") if isinstance(board, dict) else None)
                if clip and (direction or manner_dir):
                    _, dir_warns = prompt.resolve_direction_axes(
                        needs, item_direction=direction, manner_direction=manner_dir,
                    )
                    for dw in dir_warns:
                        warnings.append(f"`{item['id']}` ({dw['code']}): {dw['message']}")
                shows = (
                    prompt.clip(
                        item["shots"],
                        assets,
                        needs=needs,
                        continuous=item.get("continuous"),
                        has_people=faces or frame_faces,
                        says=anchors.strip_script_markup(item["says"]) if item.get("says") else None,
                        delivery=item.get("delivery"),
                        language=clip_lang,
                        dialect=clip_dialect,
                        photo=real,
                        has_end_frame=has_end_frame,
                        realism_tier=tier,
                        joins=item.get("joins"),
                        audio_mode=item.get("audio_mode"),
                        to_camera=item.get("to_camera"),
                        continuity_ref=item.get("continuity_ref"),
                        direction=direction,
                        manner_direction=manner_dir,
                        voices=[one["name"] for one in spoken_in],
                        describe=item.get("describe"),
                    )
                    if clip
                    else (
                        f"Edit the base photograph strictly as instructed while keeping exact camera position, lens perspective, lighting, colour balance, and every unchanged surface identical: {item['seen'].strip()}"
                        if is_edit_img
                        else prompt.scene(item["seen"], assets, frames.room(plan, item))
                    )
                )
                if clip and prompt.wide_talking_head_risk(item["shots"], has_people=faces or frame_faces):
                    warnings.append(
                        f"`{item['id']}` uses wide or full-body framing for a speaking person: wider shots reduce "
                        "facial detail budget and can make skin look plastic. Consider pulling in to medium close-up (chest-up)."
                    )
                # Skin and face cues only where a person may be: not when `no_people` is set or when
                # every asset in the item is a non-person thing/place and `seen` mentions no person.
                shot_scales = (
                    [s["scale"] for s in item["shots"] if isinstance(s, dict) and s.get("scale")]
                    if clip
                    else None
                )
                any_person_subject = any(cast.people(asset["kind"]) for asset in subjects)
                non_person_static = (not clip) and (
                    no_people_flag
                    or (is_edit_img and not seen_has_person)
                    or (is_static_plan and has_exact_subject and not any_person_subject and not seen_has_person)
                )
                people_flag = False if non_person_static else (not subjects or any_person_subject)
                words = prompt.build(
                    shows=shows,
                    style=style["words"],
                    needs=needs,
                    pictures=prompt_pictures,
                    meta=style_meta,
                    look=not (real or on_thing or has_end_frame or is_edit_img or of_photo or authored),
                    people=people_flag,
                    nobody=non_person_static,
                    realism_tier=tier,
                    scales=shot_scales,
                    single_frame=(not clip and any(p.get("role") == "sheet" for p in prompt_pictures)),
                )
            limit = files.prompt_max_chars(record)
            if record.get("strict_inputs") and not words.strip() and (
                not has_frame or ((record.get("takes") or {}).get("text") or {}).get("required")
            ):
                errors.append(_at(fault(
                    "model", f"{where}.shots", f"{model} requires a prompt for this clip", words,
                    "Describe the action in at least one shot.",
                ), item=item["id"]))
                continue
            if record.get("strict_inputs") and limit and len(words) > limit:
                errors.append(_at(fault(
                    "model", f"{where}.shots", f"{model} accepts up to {limit} characters in the compiled prompt",
                    len(words), "Shorten the shots or split the action into separate clips.",
                ), item=item["id"]))
                continue
            made = {
                "prompt": words,
                "shape": request_shape,
                "pictures": pictures,
                **({"element_refs": element_refs} if element_refs else {}),
            }
            if clip:   # the still that it starts on is the person's pick, which only the run knows; a photo is known now
                mg_video_obj, mg_meta, mg_errs, mg_warns = _bind_motion_guide(ws, item, model=model, where=where)
                errors += mg_errs
                warnings += mg_warns
                if mg_errs:
                    continue
                made.update({"seconds": item["seconds"], "resolution": item["resolution"],
                             **({"voices": [{"file": one["file"], "sha256": one["sha256"]} for one in spoken_in], "generate_audio": True} if spoken_in else {}),
                             **({"audio_mode": item["audio_mode"]} if item.get("audio_mode") else {}),
                             **({"frame": start_on} if has_frame and not frame_as_ref else {}),
                             **({"end_frame": end_on} if end_real else {}),
                             **({"video": mg_video_obj, "motion_guide": mg_meta} if mg_video_obj else {})})
            digest_obj = {k: v for k, v in item.items() if k != "reuse_from"}
            if clip and item.get("audio_source"):
                try:
                    ref = _performance_audio(ws, data.model(model), item)
                except ValueError as exc:
                    errors.append(_at(fault("model", f"{where}.audio_source", str(exc), item["audio_source"],
                                            "Supply an owned WAV or MP3 within the clip duration, or omit audio_source."),
                                      item=item["id"]))
                    continue
                made["audio"] = ref
                digest_obj["audio_source"] = ref
            if spoken_in:
                digest_obj["speakers"] = [{"id": name, "sha256": one["sha256"]} for name, one in zip(item["speakers"], spoken_in, strict=True)]
            if clip and isinstance(item.get("motion_guide"), dict) and made.get("video"):
                digest_obj["motion_guide"] = {**item["motion_guide"], "video": made["video"]}
            if real:
                digest_obj["frame"] = start_on
            if end_real:
                digest_obj["end_frame"] = end_on
            if edit_src_real:
                digest_obj["source_image"] = edit_src_on
            paid.append({"item": item["id"], "kind": item["job"], "model": model,
                         "digest": files.digest(digest_obj),   # another photo is another take
                         "assets": {asset["id"]: seen[asset["id"]] for asset in assets},
                         "takes": item.get("takes", 1), "pick": item.get("pick", False),
                         "frame": None if real else item.get("frame"),
                         **({"end_frame": None if end_real else item.get("end_frame")} if has_end_frame else {}),
                         **({"source_image": None if edit_src_real else edit_src} if is_edit_img and edit_src else {}),
                         **({"source_file": edit_src_on} if is_edit_img and edit_src_real and item.get("crop") else {}),
                         **({"crop": dict(item["crop"])} if is_edit_img and isinstance(item.get("crop"), dict) else {}),
                         **({"frame_as_ref": True} if frame_as_ref and not real else {}),
                         **({"compose_panel_decoupled": True} if is_compose else {}),
                         "faces": faces, "frame_faces": first_frame_faces, "end_frame_faces": end_frame_faces,
                         "untried": untried, "test": test, "job": made})
    if near_still:
        warnings.append(f"With a Voice Sample a still goes as a reference, so {', '.join(near_still)} open{'s' if len(near_still) == 1 else ''} close to the still and not exactly on it.")
    return errors, warnings, seen, paid


def _performance_audio(ws: Workspace, record: dict, item: dict) -> dict:
    """Bind only an Account-local, measured audio clip, never a Board study file."""
    rules = (record.get("takes") or {}).get("audio_reference")
    if not rules:
        raise ValueError(f"{record['name']} does not take a performance audio reference")
    if item.get("audio_mode") == "silent" or item.get("end_frame"):
        raise ValueError("A performance reference cannot be silent or combined with an end frame")
    raw = item["audio_source"]
    if raw.startswith(("/", "\\")) or ".." in raw.split("/") or "://" in raw:
        raise ValueError("The audio file stays inside the Account")
    src = ws.path(raw)
    if not src.is_file() or not src.resolve().is_relative_to(ws.root.resolve()):
        raise ValueError("The audio file must exist inside the Account")
    if src.resolve().relative_to(ws.root.resolve()).parts[0] in ("boards", "video_lab"):
        raise ValueError("Study references cannot be uploaded for a performance")
    if src.suffix.lower() not in (".wav", ".mp3"):
        raise ValueError("Performance audio must be WAV or MP3")
    measured = media.measure_audio(src.read_bytes())
    if not measured or not 0 < measured["seconds"] <= min(item["seconds"], rules["max_seconds"]) + 0.01:
        raise ValueError("Audio must be readable and no longer than the requested clip")
    return {"file": ws.rel(src), "sha256": files.sha256(src)}


def _bind_motion_guide(
    ws: Workspace,
    item: dict,
    *,
    model: str,
    where: str,
) -> tuple[dict | None, dict | None, list[dict], list[str]]:
    """Validate model capability and bind a workspace-confined `motion_guide` video onto a job."""
    mg = item.get("motion_guide")
    if not isinstance(mg, dict):
        return None, None, [], []
    errs: list[dict] = []
    warns: list[str] = []
    rec = data.model(model) or {}
    takes = rec.get("takes") if isinstance(rec.get("takes"), dict) else {}
    if not takes.get("motion_video"):
        capable = [
            m for m in data.models(item["job"])
            if ((data.model(m) or {}).get("takes") or {}).get("motion_video")
        ]
        hint = f"Switch `{where}.model` to one of: {', '.join(capable)}." if capable else "Remove `motion_guide` or select a motion-capable video/presenter model."
        errs.append(_at(fault(
            "model", f"{where}.motion_guide",
            f"model `{model}` supports `motion_guide` video conditioning (`takes.motion_video`)",
            model,
            hint,
            allowed=capable or None,
        ), item=item["id"], source=f"registry: {model}"))
        return None, None, errs, warns

    raw_src = str(mg.get("source") or "").strip()
    rel_v = ws.rel(ws.path(raw_src))
    v_path = ws.path(rel_v)
    video_obj = {"file": rel_v, "sha256": files.sha256(v_path)}
    if rec.get("credits_per_second_with_clip"):
        # This model bills the reference clip's own seconds, so the Estimate needs them: the
        # window that the guide names, else the measured length of the file.
        clip_s = None
        if mg.get("start_s") is not None and mg.get("end_s") is not None:
            clip_s = float(mg["end_s"]) - float(mg["start_s"])
        else:
            try:
                measured = media.measure(v_path.read_bytes())
            except (OSError, ValueError):
                measured = None
            if measured and measured.get("seconds"):
                clip_s = float(measured["seconds"]) - float(mg.get("start_s") or 0.0)
        if clip_s and clip_s > 0:
            video_obj["seconds"] = round(clip_s, 3)

    boxes = mg.get("mask_boxes") or []
    for box in boxes:
        if isinstance(box, (list, tuple)) and len(box) == 4:
            bw, bh = float(box[2]), float(box[3])
            if bw > 0.85 and bh > 0.25:
                warns.append(
                    f"`{item['id']}` `motion_guide.mask_boxes` includes a wide band ({bw * 100:.0f}%x{bh * 100:.0f}%): "
                    "keep masks tightly around burned-in text boxes so hand/body gestures stay intact."
                )

    meta = {
        "source": rel_v,
        **({"start_s": float(mg["start_s"])} if mg.get("start_s") is not None else {}),
        **({"end_s": float(mg["end_s"])} if mg.get("end_s") is not None else {}),
        **({"mask_boxes": [list(b) for b in boxes]} if boxes else {}),
        **({"clean_plate": bool(mg["clean_plate"])} if "clean_plate" in mg else {}),
        **({"playback_rate": float(mg["playback_rate"])} if mg.get("playback_rate") is not None else {}),
    }
    return video_obj, meta, errs, warns


REUSE_SAYS_NOTHING = ("id", "reuse_from", "takes", "pick", "model")   # fields of an item that do not change what its take says or shows


def _item_digest(item: dict) -> str:
    """The digest of what an item asks for. Where its take may be reused from is no part of that."""
    return files.digest({k: v for k, v in item.items() if k != "reuse_from"})


def _made_from_other_words(ws: Workspace, src_run: str, src_item: str, row: dict, item: dict, digest: str) -> str:
    """What differs between an item as it is now and as it was when this take of it was made, in words. Empty when nothing does."""
    was = (row.get("from") or {}).get("item")
    if was == digest:
        return ""
    try:
        old = next(i for i in files.plan(ws, src_run)["items"] if i.get("id") == src_item)
    except (Refused, OSError, ValueError, KeyError, StopIteration, AttributeError):
        old = None
    if old is not None and was in (files.digest(old), _item_digest(old)):
        other = sorted(k for k in {*old, *item} if k not in REUSE_SAYS_NOTHING and old.get(k) != item.get(k))
        return ", ".join(f"`{k}`" for k in other) + (" is" if len(other) == 1 else " are") + " another one now" if other else ""
    return "what it was made from (its words, its photo or its voice) is not the same now"


def _resolve_plan_reuse(
    ws: Workspace,
    plan: dict,
    items: list[tuple[int, dict]],
    paid: list[dict],
) -> tuple[list[dict], list[dict]]:
    """Validate and bind explicit cross-Run `reuse_from` declarations within the active Account (ADR-0014).

    Enforces strict ADR-0001 tenant isolation (source Run must live inside `ws`), kind compatibility,
    manifest existence, and on-disk SHA-256 verification before marking a paid entry as `$0` reused.
    """
    errors: list[dict] = []
    warnings: list[dict] = []
    by_item_id = {it["id"]: (idx, it) for idx, it in items}
    paid_by_id = {entry["item"]: entry for entry in paid}

    plan_reuse = plan.get("reuse_from") if isinstance(plan.get("reuse_from"), dict) else None
    plan_reuse_map: dict[str, dict] = {}
    if plan_reuse:
        src_run = str(plan_reuse.get("run") or "").strip()
        for j, target_id in enumerate(plan_reuse.get("items") or ()):
            if target_id not in by_item_id:
                errors.append(fault(
                    "reference", f"reuse_from.items[{j}]",
                    f"`reuse_from.items[{j}]` names a paid item of this plan",
                    target_id,
                    f"Name an item id from `items` ({', '.join(sorted(by_item_id))}).",
                    allowed=sorted(by_item_id),
                ))
            elif by_item_id[target_id][1]["job"] not in PAID:
                warnings.append(warning(
                    "reuse_non_paid_item",
                    f"`reuse_from.items` names `{target_id}` which is already a free non-paid item (`{by_item_id[target_id][1]['job']}`).",
                    item=target_id,
                ))
            else:
                plan_reuse_map[target_id] = {"run": src_run, "item": target_id}

    for idx, item in items:
        item_id = item["id"]
        spec = item.get("reuse_from") if isinstance(item.get("reuse_from"), dict) else plan_reuse_map.get(item_id)
        if not spec:
            continue
        where = f"items[{idx}].reuse_from" if isinstance(item.get("reuse_from"), dict) else "reuse_from"
        src_run = str(spec.get("run") or "").strip()
        src_item = str(spec.get("item") or item_id).strip()
        want_row = str(spec.get("row") or "").strip() or None
        want_sha = str(spec.get("sha256") or "").strip().lower() or None

        if not re.fullmatch(files.RUN_ID, src_run):
            errors.append(_at(fault(
                "reference", f"{where}.run",
                "a `reuse_from.run` is a valid run id in this Account",
                src_run,
                "Pass a valid run id (`r_xxxxxxxx`) belonging to the active Account.",
            ), item=item_id))
            continue

        run_path = files.run_file(ws, src_run)
        manifest_path = files.manifest_file(ws, src_run)
        if not run_path.is_file() or not manifest_path.is_file():
            errors.append(_at(fault(
                "reference", f"{where}.run",
                "a `reuse_from.run` exists with a manifest inside the active Account (cross-Account reuse is forbidden)",
                src_run,
                "Use a completed run id from the same Account, or remove `reuse_from` to generate fresh.",
            ), item=item_id))
            continue

        try:
            src_run_doc = files.run(ws, src_run)
            src_manifest = files.manifest(ws, src_run)
        except Refused as exc:
            errors.extend(_at(e, item=item_id) for e in exc.errors)
            continue

        src_rows = src_manifest.get("rows") or []
        chosen_row: dict | None = None
        if want_row:
            chosen_row = next((r for r in src_rows if isinstance(r, dict) and r.get("id") == want_row), None)
        else:
            picked_rec = (src_run_doc.get("picks") or {}).get(src_item)
            if isinstance(picked_rec, dict) and picked_rec.get("row"):
                chosen_row = next((r for r in src_rows if isinstance(r, dict) and r.get("id") == picked_rec["row"]), None)
            if chosen_row is None:
                matching = [r for r in src_rows if isinstance(r, dict) and r.get("item") == src_item]
                chosen_row = matching[-1] if matching else None

        if chosen_row is None:
            errors.append(_at(fault(
                "reference", where,
                f"source run `{src_run}` holds a manifest output for `{want_row or src_item}`",
                want_row or src_item,
                f"Check `{src_run}`'s manifest outputs or remove `reuse_from` on `{item_id}`.",
            ), item=item_id))
            continue

        if chosen_row.get("job") != item["job"]:
            errors.append(_at(fault(
                "shape", where,
                f"reused output kind (`{chosen_row.get('job')}`) matches item `{item_id}` job (`{item['job']}`)",
                chosen_row.get("job"),
                f"Reuse a `{item['job']}` output for `{item_id}` instead of `{chosen_row.get('job')}`.",
            ), item=item_id))
            continue

        rel_in_run = str(chosen_row.get("file") or "").strip()
        try:
            src_file_path = ws.path("runs", src_run, rel_in_run)
        except ValueError:
            src_file_path = None
        if src_file_path is None or not src_file_path.is_file():
            errors.append(_at(fault(
                "missing", where,
                f"reused file `{rel_in_run}` from `{src_run}` exists on disk",
                rel_in_run,
                f"Source file for `{chosen_row['id']}` is missing; remove `reuse_from` to regenerate `{item_id}`.",
            ), item=item_id))
            continue

        actual_sha = files.sha256(src_file_path)
        if actual_sha != chosen_row.get("sha256"):
            errors.append(_at(fault(
                "missing", where,
                f"reused file `{rel_in_run}` from `{src_run}` matches its manifest SHA-256 digest",
                actual_sha,
                f"The source file in `{src_run}` changed on disk after recording; regenerate `{item_id}` instead.",
            ), item=item_id))
            continue
        if want_sha and actual_sha != want_sha:
            errors.append(_at(fault(
                "reference", f"{where}.sha256",
                f"reused file SHA-256 matches requested digest `{want_sha}`",
                actual_sha,
                f"Pass `sha256: \"{actual_sha}\"` or omit `sha256` to bind the verified manifest digest.",
            ), item=item_id))
            continue

        if item_id in paid_by_id:
            meta_keys = ("shots_measured", "eye_audit", "safe_framing", "letterbox", "caption_face_collision", "music_analysis")
            paid_by_id[item_id]["reused"] = {
                "run": src_run,
                "item": src_item,
                "row": chosen_row["id"],
                "file": rel_in_run,
                "source_rel": f"runs/{src_run}/{rel_in_run}",
                "sha256": actual_sha,
                "bytes": int(chosen_row.get("bytes") or src_file_path.stat().st_size),
                "width": chosen_row.get("width"),
                "height": chosen_row.get("height"),
                **({"seconds": chosen_row["seconds"]} if chosen_row.get("seconds") is not None else {}),
                "model": chosen_row.get("model") or paid_by_id[item_id]["model"],
                "usd": float(chosen_row.get("usd") or 0.0),
                "meta": {k: chosen_row[k] for k in meta_keys if k in chosen_row},
                "made_from": (chosen_row.get("from") or {}).get("item"),
                **({"film": chosen_row["record"]} if str(chosen_row.get("record") or "").startswith("film:") else {}),
            }
            other = _made_from_other_words(ws, src_run, src_item, chosen_row, item, paid_by_id[item_id]["digest"])
            if other:
                said, more = _another_take(item_id, where, paid_by_id[item_id]["reused"], other)
                errors += said
                warnings += more

    # A take also stands on what it was made after: a transcript on its voice, a clip on its still.
    for idx, item in items:
        reused = (paid_by_id.get(item["id"]) or {}).get("reused")
        anew = [ref for field in ("ref", "audio_ref", "frame", "end_frame", "source_image", "reference_video")
                if (ref := item.get(field)) in paid_by_id and not paid_by_id[ref].get("reused") and not paid_by_id[ref].get("derived")] if reused else []
        if anew:
            said, more = _another_take(item["id"], "reuse_from", reused, f"{', '.join(f'`{ref}`' for ref in dict.fromkeys(anew))}, which it was made after, is made anew")
            errors += said
            warnings += more
    return errors, warnings


def _another_take(item_id: str, where: str, reused: dict, other: str) -> tuple[list[dict], list[dict]]:
    """A take that no longer belongs to its item: said to the person, and refused when it is our own film's, which speaks our words."""
    if reused.get("film"):
        return [_at(fault("reuse", where, f"the take of `{item_id}` is our own film's, and {other}. It would play our words or our picture in the person's film", reused["row"],
                          f"Take `{item_id}` out of `reuse_from`: it is then made anew, for an Estimate. Or change the film with `plan` (`action: variants`, `swap`), which does that by itself."),
                    item=item_id)], []
    return [], [warning("reuse_of_another_take", f"`{item_id}` reuses the take `{reused['row']}` of `{reused['run']}`, but {other}: the film plays the old take. "
                        f"Take `{item_id}` out of `reuse_from` to make it anew, or keep it when that is what you want.", item=item_id, run=reused["run"], row=reused["row"])]


def _presenter_model(
    ws: Workspace,
    plan: dict,
    board: dict,
    by_id: dict,
    style: dict,
    items: list[tuple[int, dict]],
    i: int,
    item: dict,
    form: dict,
    model: str,
    named: str | None,
    seen: dict,
) -> tuple[list[dict], list[str], dict | None]:
    """Validate and prepare one `presenter` (`Presenter Take`) item against the model registry."""
    where = f"items[{i}]"
    errors: list[dict] = []
    warnings: list[str] = []
    ready = style["state"] in ("approved", WAITS)
    record = data.model(model) or {}
    needs = record.get("prompt") or {}
    takes = record.get("takes") or {}
    if item.get("reference_video") and "video" not in takes:
        errors.append(_at(fault("model", f"{where}.reference_video",
                                f"{model} cannot take a video reference", item["reference_video"],
                                "Supply a portrait via frame or asset and a voice track."), item=item["id"]))
    expressiveness = takes.get("expressiveness")
    if expressiveness and item.get("expressiveness") and item["expressiveness"] not in expressiveness:
        errors.append(_at(fault("model", f"{where}.expressiveness",
                                f"{model} accepts only {expressiveness}", item["expressiveness"],
                                "Choose a supported value or omit expressiveness."), item=item["id"]))

    assets: list[dict] = []
    pictures: list[dict] = []
    if isinstance(item.get("asset"), str):
        asset_name = item["asset"]
        asset, held = files.asset(ws, board["id"], asset_name), by_id[asset_name]
        if held["kind"] == files.EXACT:
            ready = False
            errors.append(_at(fault("model", f"{where}.asset", DRAWN, asset_name,
                                    f"Use a drawn portrait Cast asset in `{where}.asset` instead of an exact file."),
                              item=item["id"], asset=asset_name))
        else:
            sheet_cand = next((c for c in held["candidates"] if c["seen"] == held["seen"]), None)
            if held["state"] != "approved" or sheet_cand is None:
                ready = False
                errors.append(_at(_unapproved(board["id"], held, f"{where}.asset"), item=item["id"], asset=asset_name))
            else:
                seen[asset_name] = held["seen"]
                assets.append(asset)
                sheet_doc = data.sheet(asset["kind"]) or {}
                if sheet_doc.get("multi_panel"):
                    warnings.append(
                        f"`{item['id']}` animates `{asset_name}` whose sheet kind `{asset['kind']}` is multi-panel. "
                        "Talking-head Presenter Takes look best when driven by a single-frame portrait Cast sheet or picked image `frame`."
                    )
                pictures.append({
                    "file": sheet_cand["file"],
                    "sha256": files.sha256(ws.path(sheet_cand["file"])),
                    "role": "reference",
                    "name": asset["name"],
                    "shows": sheet_doc.get("bound", "shows {name}").format(name=asset["name"]),
                })

    audio_ref_id = item.get("audio_ref")
    audio_file_obj = None
    est_s = item.get("seconds")
    if isinstance(item.get("audio_source"), str):
        rel_a = ws.rel(ws.path(item["audio_source"].strip()))
        a_path = ws.path(rel_a)
        # A supplied recording drives the entire take. A duration hint cannot trim it.
        rules = takes.get("audio") or {}
        limit = rules.get("bytes")
        if limit and a_path.stat().st_size > limit:
            errors.append(_at(fault("model", f"{where}.audio_source",
                                    f"{model} accepts audio up to {limit} bytes", rel_a,
                                    "Split the recording at a sentence boundary or compress the audio."),
                              item=item["id"]))
            return errors, warnings, None
        blob = a_path.read_bytes()
        measured = media.measure_audio(blob)
        formats = rules.get("formats")
        if formats and (not measured or measured["format"] not in formats
                        or a_path.suffix.lower() != "." + measured["format"]):
            errors.append(_at(fault("model", f"{where}.audio_source",
                                    f"{model} requires a readable recording with a matching extension", rel_a,
                                    f"Export the voice track as one of {', '.join(formats)}.", allowed=formats),
                              item=item["id"]))
            return errors, warnings, None
        if measured and measured["format"] == "mp3":
            # The first MP3 frame's bitrate cannot predict a variable-bitrate recording.
            est_s = audio_adapter.probe_duration(a_path)
        else:
            est_s = (measured or media.measure(blob) or {}).get("seconds")
        if not est_s:
            errors.append(_at(fault("file", f"{where}.audio_source",
                                    "The Presenter Take needs a measurable voice track", rel_a,
                                    "Check the recording and re-export it as WAV or verify MP3 duration with ffprobe."),
                              item=item["id"]))
            return errors, warnings, None
        audio_file_obj = {"file": rel_a, "sha256": hashlib.sha256(blob).hexdigest()}
    elif isinstance(audio_ref_id, str) and est_s is None:
        ref_item = next((other for _, other in items if other["id"] == audio_ref_id), None)
        if ref_item and ref_item["job"] == "video":
            est_s = float(ref_item.get("seconds") or 15.0)
        elif ref_item and ref_item["job"] == "voice":
            est_s = max(3.0, round(len(ref_item.get("text") or "") / 13.0, 1))
        else:
            est_s = 30.0
    est_s = float(est_s or 15.0)

    video_ref_id: str | None = None
    video_file_obj = None
    if isinstance(item.get("reference_video"), str):
        raw_v = item["reference_video"].strip()
        video_ids = {other["id"] for _, other in items if other["job"] == "video"}
        if raw_v in video_ids:
            video_ref_id = raw_v
        else:
            rel_v = ws.rel(ws.path(raw_v))
            video_file_obj = {"file": rel_v, "sha256": files.sha256(ws.path(rel_v))}

    is_longform = bool((form or {}).get("longform")) or est_s > 30.0
    default_presenter = data.default_model(PRESENTER)
    if is_longform and not record.get("longform_presenter"):
        warnings.append(
            f"`{item['id']}` explicitly uses `{model}` for a long-form talking-head take (honored as requested). "
            f"Note that `{default_presenter}` is the recommended default for long-form Presenter Takes."
        )

    resolution = item.get("resolution") or (record.get("params") or {}).get("resolution", "1080p")
    manner_dir_p = (_board_manner(ws, board).get("direction") if isinstance(board, dict) else None)
    if item.get("direction") or manner_dir_p:
        _, dir_warns_p = prompt.resolve_direction_axes(
            needs, item_direction=item.get("direction"), manner_direction=manner_dir_p,
        )
        for dw in dir_warns_p:
            warnings.append(f"`{item['id']}` ({dw['code']}): {dw['message']}")
    mp = prompt.motion_prompt(
        item.get("motion_prompt", ""),
        style=style["words"],
        needs=needs,
        assets=assets,
        meta=_style_meta(ws, board, style),
        direction_axes=item.get("direction"),
        manner_direction=manner_dir_p,
    )
    mg_video_p, mg_meta_p, mg_errs_p, mg_warns_p = _bind_motion_guide(ws, item, model=model, where=where)
    errors += mg_errs_p
    warnings += mg_warns_p
    if mg_video_p is not None and video_file_obj is None:
        video_file_obj = mg_video_p
    job: dict = {
        "prompt": mp,
        "resolution": resolution,
        "seconds": est_s,
        "pictures": pictures,
        "audio": audio_file_obj,
        **({"video": video_file_obj} if video_file_obj else {}),
        **({"motion_guide": mg_meta_p} if mg_meta_p else {}),
        **({"frame": None} if "frame" in item else {}),
        **({"shape": item["shape"]} if item.get("shape") else {}),
        **({"expressiveness": item["expressiveness"]} if item.get("expressiveness") else {}),
    }

    faces = bool(pictures) or ("frame" in item)
    no = jobs.faults({"model": model, "kind": "presenter", "job": job, "faces": faces})
    if no:
        fields = {
            "model": named or f"{where}.model",
            "resolution": f"{where}.resolution",
            "seconds": f"{where}.audio_source" if audio_file_obj else f"{where}.seconds",
            "shape": f"{where}.shape",
            "pictures": f"{where}.asset",
        }
        errors += [
            _at({**jobs.bare(e), "field": fields.get(e["field"], where)}, item=item["id"], source=f"registry: {model}")
            for e in no
        ]
        return errors, warnings, None

    if not ready or errors:
        return errors, warnings, None

    return errors, warnings, {
        "item": item["id"],
        "kind": "presenter",
        "model": model,
        "digest": _item_digest(item),
        "assets": {asset["id"]: seen[asset["id"]] for asset in assets},
        "takes": item.get("takes", 1),
        "pick": item.get("pick", False),
        "frame": item.get("frame"),
        **({"audio_ref": audio_ref_id} if audio_ref_id else {}),
        **({"video_ref": video_ref_id} if video_ref_id else {}),
        **({"tight_cut": True, "pause_max_s": float(item.get("pause_max_s") or 0.25)} if item.get("tight_cut") else {}),
        "faces": faces,
        "frame_faces": False,
        "untried": [],
        "test": None,
        "job": job,
    }


TEST_COMMAND = "tools/model_test.py record"   # the operator's command that writes a short test's result into the model's record


def _audio_job(ws: Workspace, plan: dict, items: list[tuple[int, dict]], item: dict, *, model: str | None = None) -> dict:
    """Build the provider-agnostic job dict for a `voice`, `music`, `sfx`, or `speech` plan item."""
    kind = item["job"]
    acct = _account_record(ws)
    if kind == "voice":
        lang = item.get("language") or plan.get("language") or (acct or {}).get("language") or "en"
        voice_id = item.get("voice_id") or ((acct or {}).get("voice") or {}).get("voice_id")
        # The dialect is its own field of the job, never words inside `delivery`: a model reads
        # `delivery` as the tone of the read, and each adapter decides what a dialect means to it.
        dialect = _dialect_for(item, plan, acct, lang)
        delivery = str(item.get("delivery") or "").strip()
        if item.get("describe"):   # nobody's voice: no ready one and no Account's one goes along
            return {"prompt": prompt.described_voice((data.model(model) or {}).get("prompt"), item["describe"], anchors.strip_script_markup(item["text"]), delivery),
                    "language": lang, "described": True, **({"speed": item["speed"]} if item.get("speed") is not None else {})}
        return {
            "prompt": anchors.strip_script_markup(item["text"]),
            "language": lang,
            **({"voice_id": voice_id} if voice_id else {}),
            **({"delivery": delivery} if delivery else {}),
            **({"dialect": dialect} if dialect else {}),
            **({"person": item["person"]} if item.get("person") else {}),
            **({"speed": item["speed"]} if item.get("speed") is not None else {}),
        }
    if kind == "music":
        return {
            "prompt": item["prompt"],
            "seconds": float(item["seconds"]),
            **({"energy": item["energy"]} if item.get("energy") else {}),
            **({"sections": item["sections"]} if item.get("sections") else {}),
        }
    if kind == "sfx":
        est_s = item.get("seconds")
        if est_s is None and isinstance(item.get("ref"), str):
            ref_item = next((other for _, other in items if other["id"] == item["ref"]), None)
            if ref_item and ref_item.get("seconds"):
                est_s = ref_item["seconds"]
                allowed_s = sorted(((data.model(model) or {}).get("makes") or {}).get("seconds") or ()) if model else []
                if allowed_s and est_s not in allowed_s:
                    est_s = min(allowed_s, key=lambda s: (s < est_s, abs(s - est_s)))
        if est_s is None:
            est_s = 5
        secs = int(est_s) if isinstance(est_s, (int, float)) and not isinstance(est_s, bool) and float(est_s).is_integer() else est_s
        return {
            "kind": "sfx",
            "prompt": item["prompt"],
            "seconds": secs,
        }
    audio_ref, est_s = None, item.get("seconds")
    if isinstance(item.get("source"), str):
        rel = ws.rel(ws.path(item["source"].strip()))
        src_path = ws.path(rel)
        audio_ref = {"file": rel, "sha256": files.sha256(src_path)}
        if est_s is None:
            blob = src_path.read_bytes()
            measured = media.measure_audio(blob) or media.measure(blob)
            est_s = measured["seconds"] if measured and measured.get("seconds") else 60.0
    elif isinstance(item.get("ref"), str) and est_s is None:
        ref_item = next((other for _, other in items if other["id"] == item["ref"]), None)
        if ref_item and ref_item["job"] == "video":
            est_s = float(ref_item.get("seconds") or 15.0) + CLIP_OVERRUN_S
        elif ref_item and ref_item["job"] == "voice":
            est_s = max(5.0, round(len(ref_item.get("text") or "") / SLOW_READ_CHARS_S, 1))
        else:
            est_s = 60.0
    lang = item.get("language") or plan.get("language") or (acct or {}).get("language")
    return {
        "prompt": f"transcribe {item.get('ref') or item.get('source')}",
        "audio": audio_ref,
        "seconds": float(est_s or 60.0),
        **({"language": lang} if lang else {}),
    }


def shortest(record: dict | None) -> dict | None:
    """The short test of a model that makes clips: the shortest clip that it makes, at its
    lowest quality, which is the first that its record lists. None for a model that makes none."""
    makes = (record or {}).get("makes") or {}
    if not makes.get("seconds") or not makes.get("resolutions"):
        return None
    return {"seconds": min(makes["seconds"]), "resolution": makes["resolutions"][0]}


def short(plan: dict, item_id: str, record: dict) -> dict:
    """The plan of the short test of one clip of a plan: the same plan with that clip cut to the
    shortest length at the lowest quality, in one shot that shows what its first shot shows, and
    with the size of that clip. Everything that the clip names stays, so the test binds what the
    clip binds."""
    least, items, size = shortest(record), [], None
    for item in plan["items"]:
        if item["id"] == item_id:
            trimmed = {k: v for k, v in item.items() if k != "joins"}
            item = {**trimmed, **least, "shots": [{**item["shots"][0], "seconds": least["seconds"]}]}
            size = frames.clip_size(item["shape"], least["resolution"])
        items.append(item)
    return {**plan, "sizes": [size] if size else plan["sizes"], "items": items}


class Site(NamedTuple):
    """Where an item stands: its workspace, its board, the items of its plan, and its field."""
    ws: Workspace
    board: dict
    items: list
    item: dict
    where: str


def _repair(error: dict, site: Site, form: dict, model: str, assets: list[dict], *, frame_as_ref: bool = False) -> str:
    """The fix of a model's fault as a step of this plan's own format. The registry's fix names
    what the request can change; some of it is no step of a plan: a figure is never drawn again
    from a plan, and a second clip is a step only of a format that holds two."""
    need, tail, item, where = error["need"], error["also"], site.item, site.where
    clip = item["job"] == "video"
    if need == "pictures" and frame_as_ref:
        most = files.most_pictures(data.model(model) or {})
        room = max(0, most - 1)
        if room == 0:
            return (f"The opening frame uses 1 picture slot, leaving no room for assets on {model}: "
                    f"remove `{where}.assets`, leave `{where}.frame` out, or use a model that takes more.{tail}")
        return (f"The opening frame uses 1 picture slot, leaving room for at most {room} asset(s): "
                f"name fewer assets in `{where}.assets`, leave `{where}.frame` out, or use a model that takes more.{tail}")
    if need == "seconds" and error.get("allowed"):
        own = f"Set `{where}.seconds` to one of the lengths that {model} makes ({jobs.lengths_said(error['allowed'])}), and let the shots fill it."
        if clip and (form.get("videos") or [1, 1])[1] > 1:
            own += " Or split the clip into two `video` items, each of a length that it makes."
        return own + tail
    if need == "faces":
        people = ", ".join(f"`{asset['id']}`" for asset in assets if cast.people(asset["kind"])) or "the figure"
        first = files.first_frame(data.model(model) or {})
        still = data.model(data.default_model(DRAW)) or {}   # the model that draws a still that names no `model`
        if clip and frame_as_ref and first is not None and first["faces"] in jobs.FACES:
            return (f"Remove `{where}.assets` so `{item['frame']}` runs as a first frame alone, or remove {people} from "
                    f"`{where}.assets`.{tail}")
        if clip and first is not None and first["faces"] in jobs.FACES and (still.get("takes") or {}).get("faces") in jobs.FACES:
            return (f"Start the clip on a still instead: add an `image` item that names {people} and says in `seen` what the "
                    "first frame shows, with `takes` 2 to 4 and `pick: true`, and set "
                    f"`{where}.frame` to its id. The still then holds the figure, and the clip binds no sheet.{tail}")
        other = f", or set `{where}.model` to one of: {', '.join(error['fits'])}" if error.get("fits") else ""
        return f"Remove {people} from `{where}.assets`{other}. No other step of a plan draws a figure."
    if need == "frame_faces":
        people = ", ".join(f"`{asset['id']}`" for asset in _frame_assets(site.ws, site.board, site.items, item)
                           if cast.people(asset["kind"])) or "the figure"
        return (f"Start the clip on a still with nobody in it: remove {people} from the `assets` of `{item.get('frame')}` "
                f"and from what its `seen` shows; or leave `{where}.frame` out.{tail}")
    return error["fix"]


def _with_frame(model: str) -> bool:
    """Whether a model takes reference pictures in the request that a first frame starts, by its record."""
    return bool((files.first_frame(data.model(model) or {}) or {}).get("pictures"))


def _first_frame_as_ref(model: str) -> bool:
    """Whether a model binds a clip's opening `frame` as reference `Image 1` alongside Cast sheets."""
    first = ((data.model(model) or {}).get("takes") or {}).get("first_frame")
    return isinstance(first, dict) and bool(first.get("as_reference_with_pictures"))


def _frame_assets(ws: Workspace, board: dict, items: list[tuple[int, dict]], item: dict, *, field: str = "frame") -> list[dict]:
    """The assets in the still that a clip starts or lands on: those that its image item names."""
    still = next((other for _, other in items if other["id"] == item.get(field)), {})
    return [asset for name in still.get("assets", ()) if (asset := files.asset(ws, board["id"], name))]


def _panels(ws: Workspace, plan: dict, board: dict, shown: dict, items: list[tuple[int, dict]], form: dict) -> tuple[list, list, dict]:
    """The rules of each panel's layout, read from the layout's own head: which slots it has,
    how long a line may be, and how a frame may stand. A panel that holds words or an exact file
    names the layout that places them; a panel with none is its picture alone. A letter that the
    font of its slot does not cover is refused here: a browser would set it in a font of the
    machine and say nothing. Also the fingerprint of each exact file that a panel places."""
    errors, warnings, seen = [], [], {}
    by_id, plan_items = {item["id"]: item for item in shown["items"]}, {item["id"]: item for _, item in items}
    picks = data.page(data.STILL)["type"]
    known = data.layouts()
    for i, item in items:
        if item["job"] != "panel":
            continue
        where, mine = f"items[{i}]", []
        layout = data.layout(item["layout"]) if "layout" in item else None
        if layout is None:
            wordless = (form.get("words") or {}).get("max") == 0   # the format's own rule has refused the words
            native_logo_ok = bool(item.get("logo_placement")) or any(
                plan_items.get(r, {}).get("mode") in ("compose", "rerender")
                for r in item.get("refs", ())
            )
            if (item.get("words") and not wordless) or (item.get("assets") and not native_logo_ok):
                mine.append(fault("layout", f"{where}.layout", "a panel that holds words or an exact file names the layout that places them",
                                  None, f"Set `{where}.layout` to one of: {', '.join(known)}.", allowed=known))
            elif item.get("assets") and native_logo_ok:
                if len(item["assets"]) > 1:
                    mine.append(fault("layout", f"{where}.assets", "a native layout-less panel composites at most 1 exact logo file",
                                      len(item["assets"]), f"Keep at most 1 logo asset id in `{where}.assets`."))
                for j, asset_id in enumerate(item.get("assets", ())):
                    held = by_id[asset_id]
                    if held["kind"] != files.EXACT:
                        mine.append(fault("layout", f"{where}.assets[{j}]", "a panel places only an exact file of the board, byte for byte", asset_id,
                                          f"Remove `{asset_id}` from `{where}.assets`: keep a logo file with `cast` (`action: keep`) first."))
                    elif held["state"] != "approved":
                        errors.append(_at(fault("missing", f"{where}.assets[{j}]", "a panel places only an exact file that is as the person kept it",
                                                asset_id, f"`{asset_id}` changed after it was kept. Show the board with `board_show`, and let "
                                                "the person decide on it again."),
                                          item=item["id"], asset=asset_id, step={"tool": "board_show", "args": {"board": board["id"]}}))
                    elif media.svg_text(files.exact_file(ws, board["id"], files.asset(ws, board["id"], asset_id)).read_bytes()):
                        errors.append(_at(fault("file", f"{where}.assets[{j}]", "a panel places no drawing that holds live text: its "
                                                "letters would be set in a font of the machine", asset_id,
                                                f"Keep a raster PNG or outlined SVG of `{asset_id}` and name that in `{where}.assets`."),
                                          item=item["id"], asset=asset_id))
                    else:
                        seen[asset_id] = held["seen"]
                        raw_exact = files.asset(ws, board["id"], asset_id)
                        if raw_exact and raw_exact.get("rights") == "reference":
                            warnings.append(warning(
                                "reference_rights_unpublished",
                                (
                                    f"Exact asset `{asset_id}` on panel `{item['id']}` carries `rights: reference` (internal pilot/test use only). "
                                    "Do not publish or deliver this output externally without `mine` or `licensed` rights."
                                ),
                                item=item["id"],
                                asset=asset_id,
                            ))
            errors += [_at(e, item=item["id"], source="the layouts of the kit") for e in mine]
            continue
        name, slots = item["layout"], layout["slots"]
        texts = frames.text_slots(layout)
        lacking = {slot.get("face") for slot in texts.values() if slot.get("face") not in picks}
        if lacking:   # a fault of the kit, which the gate refuses: a page with it cannot be drawn
            others = [other for other in known if other != name and not _lacks_face(data.layout(other), picks)]
            for face in sorted(lacking, key=str):
                slot_names = [slot_name for slot_name, slot in texts.items() if slot.get("face") == face]
                mine.append(fault("layout", f"{where}.layout", "each face that a slot of a layout names is a type token of the "
                                  f"kit's page: {', '.join(f'`{token}`' for token in picks)}", face,
                                  (f"Set `{where}.layout` to one of: {', '.join(others)}." if others else "No other layout of the kit "
                                   "can take this panel: the kit must be repaired first.")
                                  + f" The layout {name} names the face `{face}` in its slot {', '.join(f'`{s}`' for s in slot_names)}, "
                                  "which the page does not set; the gate refuses it.", allowed=others))
            errors += [_at(e, item=item["id"], source=f"the layout {name} of the kit") for e in mine]
            continue
        rows = item.get("words", [])
        for j, row in enumerate(rows):
            slot = texts.get(row["as"])
            if slot is None:
                mine.append(fault("layout", f"{where}.words[{j}].as", f"a line of words names a text slot of the layout {name}", row["as"],
                                  f"Set `{where}.words[{j}].as` to one of: {', '.join(texts)}.", allowed=list(texts)))
                continue
            if row["as"] in [other["as"] for other in rows[:j]]:
                mine.append(fault("layout", f"{where}.words[{j}].as", f"the layout {name} holds one line in each slot", row["as"],
                                  f"Remove the second line for `{row['as']}`."
                                  + (f" To keep some of its words, the one line of `{row['as']}` holds at most {slot['max']} "
                                     "characters in all." if "max" in slot else "")))
            if "max" in slot and frames.length(row["text"]) > slot["max"]:
                mine.append(fault("layout", f"{where}.words[{j}].text", f"the slot `{row['as']}` of the layout {name} holds "
                                  f"{frames.limit(slot)}", frames.length(row["text"]), f"Shorten the line to {slot['max']} characters or fewer."))
            for token, part in ((frames.CARRY, " ".join(frames.CARRIED.findall(row["text"]))), (slot.get("face"), frames.CARRIED.sub(" ", row["text"]))):
                font = data.font(picks.get(token, "")) if token else None
                if font and (lacking := fonts.lacks(font, part)):
                    mine.append(fault("font", f"{where}.words[{j}].text", f"every letter of a line is in the font that sets it: {font['family']}",
                                      "".join(lacking), f"Write the line without {' '.join(lacking)}: the font {font['family']} "
                                      "does not hold it, and no font of the machine is ever set for it."))
        for slot_name, slot in slots.items():
            if not slot.get("required"):
                continue
            field = {"text": "words", "picture": "refs", "logo": "assets"}[slot["type"]]
            has = any(row["as"] == slot_name for row in rows) if slot["type"] == "text" else bool(item.get(field))
            if not has:
                how = f"Add a line with `as` set to `{slot_name}` to `{where}.words`." if slot["type"] == "text" else \
                    f"Name the item that makes the picture in `{where}.refs`." if slot["type"] == "picture" else \
                    f"Name the exact file in `{where}.assets`."
                mine.append(fault("layout", f"{where}.{field}", f"the layout {name} needs its slot `{slot_name}` filled", None, how))
        places = [slot_name for slot_name, slot in slots.items() if slot["type"] == "logo"]
        if len(item.get("assets", ())) > len(places):
            mine.append(fault("layout", f"{where}.assets", f"the layout {name} places {len(places)} exact file(s)", len(item["assets"]),
                              f"Keep at most {len(places)} name(s) in `{where}.assets`."))
        for j, asset_id in enumerate(item.get("assets", ())):
            held = by_id[asset_id]
            if held["kind"] != files.EXACT:
                mine.append(fault("layout", f"{where}.assets[{j}]", "a panel places only an exact file of the board, byte for byte", asset_id,
                                  f"Remove `{asset_id}` from `{where}.assets`: a model draws it. Keep a file such as a logo with "
                                  "`board_keep`, and name that."))
            elif held["state"] != "approved":
                errors.append(_at(fault("missing", f"{where}.assets[{j}]", "a panel places only an exact file that is as the person kept it",
                                        asset_id, f"`{asset_id}` changed after it was kept. Show the board with `board_show`, and let "
                                        "the person decide on it again."),
                                  item=item["id"], asset=asset_id, step={"tool": "board_show", "args": {"board": board["id"]}}))
            elif media.svg_text(files.exact_file(ws, board["id"], files.asset(ws, board["id"], asset_id)).read_bytes()):
                # Legacy SVG kept with live text: refuse because its letters would fall back to a machine font
                errors.append(_at(fault("file", f"{where}.assets[{j}]", "a panel places no drawing that holds live text: its "
                                        "letters would be set in a font of the machine", asset_id,
                                        f"Turn the text of `{asset_id}` into outlines in the program that made it, keep that "
                                        f"file under another id with `board_keep`, and name it in `{where}.assets`. Or keep a "
                                        "PNG of it."), item=item["id"], asset=asset_id))
            else:
                seen[asset_id] = held["seen"]
                raw_exact = files.asset(ws, board["id"], asset_id)
                if raw_exact and raw_exact.get("rights") == "reference":
                    warnings.append(warning(
                        "reference_rights_unpublished",
                        (
                            f"Exact asset `{asset_id}` on panel `{item['id']}` carries `rights: reference` (internal pilot/test use only). "
                            "Do not publish or deliver this output externally without `mine` or `licensed` rights."
                        ),
                        item=item["id"],
                        asset=asset_id,
                    ))
        grids = frames.grids(layout)
        for k, size_name in enumerate(plan["sizes"]):
            record = frames.size(size_name)
            stands = frames.stands(*record["px"])
            if stands not in grids:
                mine.append(fault("layout", f"sizes[{k}]", f"the layout {name} has a grid for a frame that stands {' or '.join(grids)}",
                                  f"{size_name} ({stands})", f"Remove `{size_name}` from `sizes`, or give `{item['id']}` another layout."))
        errors += [_at(e, item=item["id"], source=f"the layout {name} of the kit") for e in mine]
    for frame in frames.of(plan) if not errors else ():
        if frame["cropped"]:
            warnings.append(f"`{frame['panel']['id']}` at {frame['size']['name']} shows `{frame['picture']}` "
                            f"({plan_items[frame['picture']]['shape']}) cut to {frame['size']['shape']}. A picture item of the "
                            f"shape {frame['size']['shape']} keeps the whole picture.")
    return errors, warnings, seen


def _lacks_face(layout: dict | None, picks: dict) -> bool:
    """Whether a layout names a face that the kit's page does not set."""
    return layout is None or any(slot.get("face") not in picks for slot in frames.text_slots(layout).values())


def engines_status() -> dict[str, dict]:
    """Read-only availability summary for every local rendering engine."""
    hf = renderer.ready()
    ec = video_engine.effectcraft_ready()
    primary_ready = bool(hf.get("ok"))
    ec_info = {**ec, "ready": bool(ec.get("ok")), "optional": True}
    if primary_ready and not ec_info["ready"]:
        ec_info["note"] = "Optional fallback engine; primary renderer is ready."
    return {
        hf["engine"]: {**hf, "ready": primary_ready},
        ec["engine"]: ec_info,
    }


def media_tools_status() -> dict[str, object]:
    """Read-only availability summary for local audio/video command-line tools."""
    return audio_adapter.tools_status()


def provider_key_errors(paid: list[dict]) -> list[dict]:
    """Check that every non-reused, non-derived paid item has its provider's API keys configured."""
    errors: list[dict] = []
    seen_missing: set[tuple[str, str]] = set()
    for entry in paid or ():
        if not isinstance(entry, dict) or entry.get("reused") or entry.get("derived"):
            continue
        model_name = str(entry.get("model") or "").strip()
        if not model_name:
            continue
        rec = data.model(model_name)
        if not isinstance(rec, dict):
            continue
        prov = str(rec.get("provider") or "").strip()
        if not prov:
            continue
        miss = data.provider_missing_keys(prov)
        if not miss:
            continue
        key = (entry.get("item") or "", prov)
        if key in seen_missing:
            continue
        seen_missing.add(key)
        kind = str(entry.get("kind") or "")
        ready_alts = [
            alt for alt in data.models(kind)
            if alt != model_name and data.provider_ready(str((data.model(alt) or {}).get("provider") or ""))
        ] if kind else []
        missing_txt = ", ".join(miss)
        primary = data.default_model(PAID[kind]) if kind in PAID else None
        alt_txt = f" Or switch `model` to a configured alternative: {', '.join(ready_alts)}." if ready_alts else ""
        if primary in ready_alts:
            fix = f"Remove this explicit model override to use `{primary}`." + alt_txt
        else:
            fix = f"Set {missing_txt} in the plugin configuration or use existing media for a local edit." + alt_txt
        errors.append(_at(
            fault(
                "machine",
                f"items.{entry['item']}.model" if entry.get("item") else "models",
                f"provider `{prov}` for `{model_name}` has its required credentials set ({missing_txt})",
                missing_txt,
                fix,
                allowed=ready_alts or None,
            ),
            item=entry.get("item"),
            provider=prov,
            missing_keys=miss,
            source=f"provider: {prov}",
        ))
    return errors


def _plan_needs_video_engine(plan: dict) -> bool:
    """Whether a video plan will go through `render build` (composited edit, chapters, or audio mix)."""
    if plan.get("kind") != "video":
        return False
    if isinstance(plan.get("edit"), dict) and plan["edit"]:
        return True
    if plan.get("chapters"):
        return True
    items = [it for it in (plan.get("items") or ()) if isinstance(it, dict)]
    if any(it.get("job") in AUDIO_JOBS for it in items):
        return True
    if sum(1 for it in items if it.get("job") in ("video", "presenter")) > 1:
        return True
    return False


def machine(ws: Workspace, plan: dict, *, paid: list[dict] | None = None, check_providers: bool = False) -> dict:
    """Whether this machine can run and draw a plan that passed its check: configured provider keys
    (when `check_providers=True`), a ready rendering engine at its fixed version, and a record on
    the font shelf for every font that sets a word of its panels. A missing one is an error with
    the fix, asked before anything is paid so no media is bought that cannot be finished."""
    errors: list[dict] = []
    warnings: list[str] = []
    if check_providers and paid:
        errors.extend(provider_key_errors(paid))

    if plan.get("kind") == "video":
        if not _plan_needs_video_engine(plan):
            return {"errors": errors, "warnings": warnings, "engine": None, "fonts": []}
        hf = renderer.ready()
        if hf["ok"]:
            return {
                "errors": errors,
                "warnings": warnings,
                "engine": {key: hf[key] for key in ("engine", "version", "ok")},
                "fonts": [],
            }
        ec = video_engine.effectcraft_ready()
        if ec["ok"]:
            return {
                "errors": errors,
                "warnings": warnings,
                "engine": {key: ec[key] for key in ("engine", "version", "ok")},
                "fonts": [],
            }
        errors.append(_at(
            fault(
                "machine",
                "engine",
                f"this machine has a video render engine: {hf['engine']} {hf['version']} (or {ec['engine']} {ec['version']})",
                hf["why"],
                hf["fix"],
            ),
            source="the renderer of the platform",
        ))
        return {
            "errors": errors,
            "warnings": warnings,
            "engine": {key: hf[key] for key in ("engine", "version", "ok")},
            "fonts": [],
        }

    panels = [item for item in plan["items"] if item["job"] == "panel"]
    if plan["kind"] != "static" or not panels:
        return {"errors": errors, "warnings": warnings, "engine": None, "fonts": []}
    needs_html = any(not outputs.is_native_panel(plan, item) for item in panels)
    if not needs_html:
        return {"errors": errors, "warnings": warnings, "engine": {"engine": "native", "version": "2.0", "ok": True}, "fonts": []}
    engine = renderer.ready()
    if not engine["ok"]:
        errors.append(_at(fault("machine", "engine", f"this machine has the engine that draws a static output: {engine['engine']} {engine['version']}",
                                engine["why"], engine["fix"]), source="the renderer of the platform"))
    kit = data.page(data.STILL)["type"]
    found = fonts.here(ws, [name for token, name in kit.items() if token in outputs.used(plan)])
    for font in found:
        if font["family"] is None:
            errors.append(_at(fault("machine", f"fonts.{font['font']}", "every font that the panels set has a record on the font shelf",
                                    font["font"], f"Write the record of {font['font']} beside its file in {data.kit_dir().name}/fonts/ with "
                                    "`tools/fonts.py`, from a font file whose licence lets us ship it; or set the page's type token "
                                    "to a font of the shelf. No font of the machine is ever set for it."),
                              source="the font shelf of the kit"))
        elif not font["here"]:
            warnings.append(f"The file of the font {font['family']} ({font['font']}) is not on this machine. `edit_build` downloads it "
                            f"once from {font['source']} and checks it against its record; if that fails, it sets the nearest font "
                            f"of the shelf, {font['nearest']}, and says so. To keep it as it is, put the file back at {font['file']}.")
    return {"errors": errors, "warnings": warnings, "engine": {key: engine[key] for key in ("engine", "version", "ok")}, "fonts": found}


def _unapproved(board_id: str, held: dict, field: str) -> dict:
    """The error of an asset that the plan names and that no person approved as it is now, with
    the one step that repairs it: no edit of the plan does."""
    name = held["id"]
    if held["state"] == "stale":
        step, how = "board_show", f"`{name}` changed after it was approved. Show the board with `board_show`, and let the person decide on it again."
    elif held["candidates"]:
        step, how = "board_show", f"`{name}` is drawn, and no person approved it. Show the board with `board_show`, and let the person decide on it."
    else:
        step, how = "board_draw", f"`{name}` has no picture yet. Draw it with `board_draw`, and let the person approve it on the board's page."
    args = {"board": board_id} | ({"asset": name} if step == "board_draw" else {})
    return _at(fault("missing", field, "a plan names only an asset whose sheet a person approved, as it is now", name, how),
               step={"tool": step, "args": args})
