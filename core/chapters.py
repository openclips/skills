"""Pure Level-0 Multi-Chapter Episode Compiler & Pacing Auditor (`core/chapters.py`).

Compiles a deterministic `episode.json` and `chapters.txt` timestamp list for a multi-chapter
landscape video from a checked plan, manifest rows, board look/manner files, and a size record.

This module is strictly Level 0 and data-driven:
- Only imports stdlib and Level-0 `core` modules (`core.files`, `core.timeline`, `core.answer`,
  `core.workspace`). Never opens sockets or starts child processes.
- Never hardcodes any provider, model, style, format, sheet, size, layout, or font name.
- Compiles each chapter through `core.timeline.compile_timeline` with isolated chapter inputs so
  each chapter carries a deterministic cache digest (`digest`): editing one chapter invalidates
  only that chapter's digest and the overall episode digest.
- Places `end_card` exclusively on the final chapter so intermediate chapter parts join cleanly.
- Audits compiled chapters against long-form pacing and retention ceilings:
  - Uninterrupted full-frame speaker run (`<= 15.0 s`).
  - Total full-frame speaker share (`<= 60%`).
  - Visual/still re-energize cadence (`<= 8.0 s` without a cut or beat transition).
  - Consistent chapter opener device across chapters.
"""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path

from core import anchors, files, talk, timeline
from core.answer import Refused, fault
from core.workspace import Workspace

# --- Constants ----------------------------------------------------------------------------------

EPISODE_VERSION = 1
EPISODE_FILENAME = "episode.json"
CHAPTERS_TXT_FILENAME = "chapters.txt"

DEFAULT_CHAPTER_OPENER_S = 2.5
DEFAULT_RE_ENERGIZE_MAX_S = 8.0
DEFAULT_FULL_MAX_S = 15.0
DEFAULT_FULL_SHARE_MAX = 0.60
MIN_CHAPTER_DURATION_S = 10.0

DEFAULT_OPENER_DEVICE = "title"
_CHAPTER_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_CHAPTER_ID_LEN = 48
_WHITESPACE_RE = re.compile(r"\s+")


# --- Internal helpers ---------------------------------------------------------------------------


def _format_hms(seconds: float, *, use_hours: bool) -> str:
    whole = int(math.floor(max(0.0, float(seconds)) + 1e-6))
    if use_hours:
        hours = whole // 3600
        mins = (whole % 3600) // 60
        secs = whole % 60
        return f"{hours}:{mins:02d}:{secs:02d}"
    mins = whole // 60
    secs = whole % 60
    return f"{mins:02d}:{secs:02d}"


def _clean_title(raw: object, fallback: str) -> str:
    if isinstance(raw, str):
        cleaned = _WHITESPACE_RE.sub(" ", raw).strip()
        if cleaned:
            return cleaned
    return fallback


def _extract_framing(segment: dict) -> str | None:
    raw = segment.get("framing")
    if isinstance(raw, dict):
        raw = raw.get("shape") or raw.get("mode")
    if raw is None:
        raw = segment.get("shape")
    if raw is None:
        return None
    text = str(raw).strip().lower()
    return text or None


def _chapter_tracks(chapter: dict) -> tuple[list[dict], list[dict], float]:
    """Return `(visuals, beats, talk_duration_s)` for either a compiled or lightweight chapter dict."""
    tl = chapter.get("timeline") if isinstance(chapter.get("timeline"), dict) else None
    tracks = tl.get("tracks") if (tl and isinstance(tl.get("tracks"), dict)) else {}

    visuals = tracks.get("visuals") if "visuals" in tracks else chapter.get("visuals")
    beats = tracks.get("beats") if "beats" in tracks else chapter.get("beats")
    presenter = (tl or {}).get("presenter") or {}
    full = [{"id": f"presenter-full-{i}", "start": s["start"], "end": s["end"], "framing": "full"}
            for i, s in enumerate(presenter.get("framing") or (), 1) if s["presenter"] == "full"]   # the presenter fills the frame
    visual_list = [v for v in (*(visuals or ()), *full) if isinstance(v, dict)]
    beat_list = [b for b in (beats or ()) if isinstance(b, dict)]

    talk_s: float | None = None
    if tl is not None:
        end_card = tracks.get("end_card") if isinstance(tracks.get("end_card"), dict) else {}
        end_mode = str(end_card.get("mode") or "").strip().lower()
        appended_end = end_mode in ("sheet", "fade_black", "kinetic_poster_close") or (not end_mode and end_card.get("sheet") is not False)
        if end_card.get("enabled") is True and appended_end and "start" in end_card:   # an overlay end frame lies over the talk
            talk_s = max(0.0, float(end_card["start"]))
        elif "duration_s" in tl:
            talk_s = max(0.0, float(tl["duration_s"]))
    elif "duration_s" in chapter and chapter["duration_s"] is not None:
        talk_s = max(0.0, float(chapter["duration_s"]))

    if talk_s is None or talk_s <= 0.0:
        vis_ends = [
            float(v["end"]) if "end" in v else float(v.get("start", 0.0)) + float(v.get("duration_s", 0.0))
            for v in visual_list
        ]
        talk_s = max(vis_ends, default=0.0)

    return visual_list, beat_list, talk_s


def _chapter_opener_device(chapter: dict) -> str | None:
    if "opener_device" in chapter:
        raw = chapter["opener_device"]
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
        return None
    raw = chapter.get("opener")
    if raw is False or raw is None:
        return None
    if raw is True:
        return DEFAULT_OPENER_DEVICE
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        return cleaned or None
    if isinstance(raw, dict):
        if raw.get("enabled") is False:
            return None
        cleaned = str(raw.get("device") or DEFAULT_OPENER_DEVICE).strip().lower()
        return cleaned or None
    return None


def _resolve_opener_beat(chapter: dict, *, chapter_id: str, title: str, default_opener) -> tuple[str | None, dict | None]:
    """Resolve optional chapter opener beat and its device name."""
    raw = chapter["opener"] if "opener" in chapter else default_opener
    if raw is False:
        return None, None
    if isinstance(raw, dict) and raw.get("enabled") is False:
        return None, None

    if raw is None or raw is True:
        device = DEFAULT_OPENER_DEVICE
        duration_s = DEFAULT_CHAPTER_OPENER_S
        placement = "cover"
        headline = title
        body = ""
    elif isinstance(raw, str):
        device = raw.strip().lower() or DEFAULT_OPENER_DEVICE
        duration_s = DEFAULT_CHAPTER_OPENER_S
        placement = "cover"
        headline = title
        body = ""
    elif isinstance(raw, dict):
        device = str(raw.get("device") or DEFAULT_OPENER_DEVICE).strip().lower()
        duration_s = round(max(0.1, float(raw.get("duration_s", DEFAULT_CHAPTER_OPENER_S))), 3)
        placement = str(raw.get("placement") or "cover").strip().lower()
        headline = str(raw.get("headline") or title)
        body = str(raw.get("body") or "")
    else:
        raise Refused(
            fault(
                "shape",
                f"edit.chapters.{chapter_id}.opener",
                "chapter `opener` is a boolean, a device name string, or an opener config object",
                raw,
                "Set `opener` to `false`, a device name such as `\"title\"`, or `{\"device\": \"title\", \"duration_s\": 2.5}`.",
            )
        )

    opener_beat = {
        "id": f"opener-{chapter_id}",
        "device": device,
        "placement": placement,
        "start": 0.0,
        "end": round(duration_s, 3),
        "headline": headline,
        "body": body,
    }
    return device, opener_beat


# --- 1. format_chapter_timestamps ---------------------------------------------------------------


def format_chapter_timestamps(chapters: list[dict]) -> dict:
    """Format sorted chapter markers as `MM:SS Title` (or `H:MM:SS Title` when total >= 3600s).

    Always starts the rendered marker list at `00:00` (or `0:00:00` for hour-plus episodes) and
    emits non-fatal warnings when chapter count < 3, the first chapter does not start at `0.0`,
    or any chapter lasts less than `MIN_CHAPTER_DURATION_S` (10.0 s).
    """
    entries: list[tuple[float, int, dict]] = []
    for idx, ch in enumerate(chapters or ()):
        if not isinstance(ch, dict):
            continue
        raw_start = float(ch.get("start_s", 0.0))
        entries.append((raw_start, idx, ch))

    entries.sort(key=lambda row: (row[0], row[1]))

    warnings: list[str] = []
    if len(entries) < 3:
        warnings.append(
            f"Episode has {len(entries)} chapter(s); at least 3 chapters are required for chapter markers."
        )

    if not entries:
        return {"text": "", "lines": [], "warnings": warnings}

    spans: list[tuple[str, str, float, float]] = []
    total_s = 0.0
    for pos, (raw_start, _, ch) in enumerate(entries, 1):
        cid = str(ch.get("id") or f"chapter-{pos:02d}")
        title = _clean_title(ch.get("title"), cid)
        start_s = max(0.0, raw_start)
        if ch.get("duration_s") is not None:
            dur_s = max(0.0, float(ch["duration_s"]))
        elif ch.get("end_s") is not None:
            dur_s = max(0.0, float(ch["end_s"]) - start_s)
        else:
            dur_s = 0.0
        total_s = max(total_s, start_s + dur_s, start_s)
        spans.append((cid, title, start_s, dur_s))

    use_hours = total_s >= 3600.0
    zero_stamp = _format_hms(0.0, use_hours=use_hours)

    first_id, _, first_start, _ = spans[0]
    if first_start > 1e-3:
        warnings.append(
            f"First chapter `{first_id}` starts at {first_start:.2f}s instead of 0.0s; "
            f"clamping first marker to {zero_stamp}."
        )

    lines: list[str] = []
    for pos, (cid, title, start_s, dur_s) in enumerate(spans):
        if dur_s + 1e-6 < MIN_CHAPTER_DURATION_S:
            warnings.append(
                f"Chapter `{cid}` ({title}) lasts {dur_s:.2f}s, under the "
                f"{MIN_CHAPTER_DURATION_S:.1f}s minimum chapter duration."
            )
        stamp = zero_stamp if pos == 0 else _format_hms(start_s, use_hours=use_hours)
        lines.append(f"{stamp} {title}")

    return {
        "text": "\n".join(lines),
        "lines": lines,
        "warnings": warnings,
    }


# --- 2. audit_longform_pacing -------------------------------------------------------------------


def audit_longform_pacing(
    chapters: list[dict],
    *,
    full_max_s: float = DEFAULT_FULL_MAX_S,
    full_share_max: float = DEFAULT_FULL_SHARE_MAX,
    re_energize_max_s: float = DEFAULT_RE_ENERGIZE_MAX_S,
) -> dict:
    """Audit compiled chapters against long-form pacing and retention ceilings.

    Checks four invariants:
    1. Uninterrupted full-speaker framing run <= `full_max_s` (15.0 s).
    2. Total full-speaker visual share <= `full_share_max` (0.60).
    3. Single visual/still segment without a cut or beat transition <= `re_energize_max_s` (8.0 s).
    4. Consistent chapter opener device across all chapters that define an opener.
    """
    warnings: list[str] = []
    full_visual_s = 0.0
    total_talk_s = 0.0
    max_full_run_s = 0.0
    max_static_span_s = 0.0
    opener_devices_raw: list[str] = []

    current_full_run_s = 0.0
    run_chapters: list[str] = []

    def _flush_full_run() -> None:
        nonlocal current_full_run_s, max_full_run_s, run_chapters
        if current_full_run_s > 0.0:
            rounded = round(current_full_run_s, 3)
            if rounded > max_full_run_s:
                max_full_run_s = rounded
            if rounded > full_max_s + 1e-6:
                scope = ", ".join(dict.fromkeys(run_chapters))
                warnings.append(
                    f"Contiguous full-speaker run lasts {rounded:.2f}s (in {scope}), "
                    f"exceeding the {full_max_s:.1f}s ceiling."
                )
        current_full_run_s = 0.0
        run_chapters = []

    for idx, ch in enumerate(chapters or (), 1):
        if not isinstance(ch, dict):
            continue
        cid = str(ch.get("id") or f"chapter-{idx:02d}")
        opener_dev = _chapter_opener_device(ch)
        if opener_dev:
            opener_devices_raw.append(opener_dev)
            # A chapter opener card breaks an uninterrupted full-speaker run across chapter joins.
            _flush_full_run()

        visuals, beats, talk_s = _chapter_tracks(ch)
        total_talk_s += talk_s

        # Collect beat transition times inside this chapter (beat entrances and exits).
        beat_edges: list[float] = []
        for beat in beats:
            b_start = max(0.0, float(beat.get("start", 0.0)))
            b_end = (
                max(b_start, float(beat["end"]))
                if "end" in beat
                else b_start + max(0.0, float(beat.get("duration_s", 0.0)))
            )
            beat_edges.append(b_start)
            beat_edges.append(b_end)

        ordered_visuals = sorted(visuals, key=lambda v: (float(v.get("start", 0.0)), str(v.get("id") or "")))
        prev_v_end: float | None = None

        for v_idx, vis in enumerate(ordered_visuals, 1):
            vid = str(vis.get("id") or f"vis-{v_idx:02d}")
            v_start = max(0.0, float(vis.get("start", 0.0)))
            if "end" in vis:
                v_end = max(v_start, float(vis["end"]))
            else:
                v_end = v_start + max(0.0, float(vis.get("duration_s", vis.get("seconds", 0.0))))
            v_dur = round(v_end - v_start, 3)
            if v_dur <= 0.0:
                continue

            # Rule 1 & 2: full-speaker runs and share
            framing = _extract_framing(vis)
            if framing == "full":
                if prev_v_end is not None and v_start > prev_v_end + 0.05:
                    _flush_full_run()
                full_visual_s += v_dur
                current_full_run_s += v_dur
                run_chapters.append(cid)
            else:
                _flush_full_run()
            prev_v_end = v_end

            # Rule 3: re-energize cadence inside each visual segment
            inner_events = sorted({t for t in beat_edges if v_start + 1e-6 < t < v_end - 1e-6})
            points = [v_start, *inner_events, v_end]
            seg_max_span = round(max(b - a for a, b in zip(points, points[1:])), 3)
            if seg_max_span > max_static_span_s:
                max_static_span_s = seg_max_span
            if seg_max_span > re_energize_max_s + 1e-6:
                warnings.append(
                    f"Visual `{vid}` in chapter `{cid}` runs {seg_max_span:.2f}s without a cut or beat "
                    f"transition, exceeding the {re_energize_max_s:.1f}s re-energize ceiling."
                )

        if not ordered_visuals:
            _flush_full_run()

    _flush_full_run()

    full_share = round(full_visual_s / total_talk_s, 4) if total_talk_s > 0.0 else 0.0
    if full_share > full_share_max + 1e-6:
        warnings.append(
            f"Full-speaker share is {full_share * 100:.1f}% ({full_visual_s:.2f}s / {total_talk_s:.2f}s), "
            f"exceeding the {full_share_max * 100:.0f}% ceiling."
        )

    opener_devices = list(dict.fromkeys(opener_devices_raw))
    if len(opener_devices) > 1:
        warnings.append(
            f"Inconsistent chapter opener devices across chapters: {', '.join(opener_devices)}. "
            "Use one consistent opener device for every chapter."
        )

    return {
        "ok": len(warnings) == 0,
        "full_share": full_share,
        "max_full_run_s": round(max_full_run_s, 3),
        "max_static_span_s": round(max_static_span_s, 3),
        "opener_devices": opener_devices,
        "warnings": warnings,
    }


# --- 3. compile_episode -------------------------------------------------------------------------


def _validate_chapters(raw_chapters) -> list[dict]:
    if not isinstance(raw_chapters, list) or not raw_chapters:
        raise Refused(
            fault(
                "shape",
                "edit.chapters",
                "an episode plan provides a non-empty `edit.chapters` list",
                raw_chapters,
                "Add at least one chapter object with `id` and `title` to `edit.chapters`.",
            )
        )

    errors = []
    seen_ids: dict[str, int] = {}
    for idx, ch in enumerate(raw_chapters):
        where = f"edit.chapters[{idx}]"
        if not isinstance(ch, dict):
            errors.append(
                fault("shape", where, "each chapter is an object", type(ch).__name__, f"Write `{where}` as an object.")
            )
            continue
        cid = ch.get("id")
        if (
            not isinstance(cid, str)
            or not cid
            or len(cid) > _MAX_CHAPTER_ID_LEN
            or not _CHAPTER_ID_RE.fullmatch(cid)
        ):
            errors.append(
                fault(
                    "shape",
                    f"{where}.id",
                    "each chapter `id` is a safe lowercase kebab-case slug (1 to 48 chars: a-z, 0-9, '-')",
                    cid,
                    f"Set `{where}.id` to a safe slug such as `intro` or `step-1`.",
                )
            )
        elif cid in seen_ids:
            errors.append(
                fault(
                    "shape",
                    f"{where}.id",
                    "each chapter has a unique `id`",
                    cid,
                    f"Rename `{where}.id`: `edit.chapters[{seen_ids[cid]}]` already uses `{cid}`.",
                )
            )
        else:
            seen_ids[cid] = idx

        if "title" in ch and ch["title"] is not None and not isinstance(ch["title"], str):
            errors.append(
                fault(
                    "shape",
                    f"{where}.title",
                    "chapter `title` is a string",
                    ch["title"],
                    f"Set `{where}.title` to a concise chapter heading string.",
                )
            )

    if errors:
        raise Refused(*errors)
    return raw_chapters


def _chapter_media_and_rows(
    ch: dict,
    *,
    chapter_idx: int,
    items_by_id: dict[str, dict],
    manifest_rows: dict[str, dict],
) -> tuple[list[dict] | None, list[dict], dict[str, dict]]:
    """Build chapter-scoped `(visuals, items, manifest_rows)` without leaking sibling chapters."""
    audio_rows = {
        k: v
        for k, v in manifest_rows.items()
        if isinstance(v, dict) and v.get("job") in ("voice", "music", "sfx", "speech")
    }
    pres_spec = ch.get("presenter") if isinstance(ch.get("presenter"), dict) else {}
    pres_item_ref = pres_spec.get("item") if isinstance(pres_spec.get("item"), str) else None
    extra_pres_rows = (
        {pres_item_ref: manifest_rows[pres_item_ref]}
        if pres_item_ref and pres_item_ref in manifest_rows
        else {}
    )

    if isinstance(ch.get("visuals"), list):
        visuals = copy.deepcopy(ch["visuals"])
        referenced_ids: set[str] = set()
        for seg in visuals:
            if isinstance(seg, dict):
                if isinstance(seg.get("id"), str):
                    referenced_ids.add(seg["id"])
                if isinstance(seg.get("item"), str):
                    referenced_ids.add(seg["item"])
        ch_items: list[dict] = []
        if isinstance(ch.get("item_ids"), list):
            for iid in ch["item_ids"]:
                if isinstance(iid, str) and iid in items_by_id:
                    ch_items.append(copy.deepcopy(items_by_id[iid]))
                    referenced_ids.add(iid)
        ch_rows = {
            **audio_rows,
            **extra_pres_rows,
            **{k: v for k, v in manifest_rows.items() if k in referenced_ids},
        }
        return visuals, ch_items, ch_rows

    if isinstance(ch.get("item_ids"), list):
        item_ids = ch["item_ids"]
        selected_items: list[dict] = []
        referenced_ids = set()
        manifest_only = False

        for j, iid in enumerate(item_ids):
            if not isinstance(iid, str) or (iid not in items_by_id and iid not in manifest_rows):
                raise Refused(
                    fault(
                        "reference",
                        f"edit.chapters[{chapter_idx}].item_ids[{j}]",
                        "each chapter `item_ids` entry names an item of the plan or manifest",
                        iid,
                        "Name an item id defined in `plan.items` or `manifest_rows`.",
                        allowed=sorted(set(items_by_id) | set(manifest_rows)),
                    )
                )
            referenced_ids.add(iid)
            if iid in items_by_id:
                item_copy = copy.deepcopy(items_by_id[iid])
                selected_items.append(item_copy)
                frame_ref = item_copy.get("frame")
                if isinstance(frame_ref, str) and frame_ref in items_by_id and frame_ref not in referenced_ids:
                    referenced_ids.add(frame_ref)
                    selected_items.append(copy.deepcopy(items_by_id[frame_ref]))
            else:
                manifest_only = True

        ch_rows = {
            **audio_rows,
            **extra_pres_rows,
            **{k: v for k, v in manifest_rows.items() if k in referenced_ids},
        }

        if manifest_only and selected_items:
            # Preserve exact ordering when mixing plan items and manifest-only rows.
            synth_visuals: list[dict] = []
            for iid in item_ids:
                if iid in items_by_id:
                    item = items_by_id[iid]
                    row = manifest_rows.get(iid) or {}
                    shots = item.get("shots") or ()
                    shot_sum = sum(float(s.get("seconds", 0.0)) for s in shots if isinstance(s, dict))
                    dur = row.get("seconds") or item.get("seconds") or shot_sum or 4.0
                    seg: dict = {"id": iid, "item": iid, "kind": item.get("job", "video"), "duration_s": dur}
                    if "framing" in item:
                        seg["framing"] = item["framing"]
                    synth_visuals.append(seg)
                else:
                    row = manifest_rows[iid]
                    synth_visuals.append({
                        "id": iid,
                        "item": iid,
                        "kind": row.get("job", "video"),
                        "duration_s": row.get("seconds", 4.0),
                    })
            return synth_visuals, selected_items, ch_rows

        return None, selected_items, ch_rows

    if isinstance(ch.get("items"), list):
        inline_items = copy.deepcopy(ch["items"])
        inline_ids = {it["id"] for it in inline_items if isinstance(it, dict) and isinstance(it.get("id"), str)}
        ch_rows = {**audio_rows, **{k: v for k, v in manifest_rows.items() if k in inline_ids}}
        return None, inline_items, ch_rows

    return None, [], audio_rows


def _merge_chapter_audio(base_audio: dict, ch_audio: dict) -> dict:
    """Inherit plan-level audio defaults (`voice_file`, `music_file`) while keeping `sfx` chapter-local."""
    merged = {k: copy.deepcopy(v) for k, v in base_audio.items() if k != "sfx"}
    merged.update(copy.deepcopy(ch_audio))
    return merged


def apply_presenter_safe_framing(
    chapter_tl: dict,
    manifest_rows: dict[str, dict],
    *,
    presenter_item: str | None = None,
    run_id: str | None = None,
) -> dict:
    """Propagate measured `safe_framing` from a presenter manifest row onto a compiled timeline.

    Scales `offset_px` proportionally when the target canvas height differs from the recorded raw take
    height, attaches `presenter.safe_framing`, and applies `scale`/`offset_px` to matching presenter
    visual segments that do not already specify explicit framing offsets.
    """
    if not isinstance(chapter_tl, dict) or not isinstance(manifest_rows, dict) or not manifest_rows:
        return chapter_tl
    pres = chapter_tl.get("presenter") if isinstance(chapter_tl.get("presenter"), dict) else {}
    pres_source = pres.get("source") if isinstance(pres.get("source"), str) else None

    matched_key: str | None = None
    matched_row: dict | None = None
    if presenter_item and isinstance(manifest_rows.get(presenter_item), dict):
        matched_key = presenter_item
        matched_row = manifest_rows[presenter_item]
    if matched_row is None and pres_source:
        prefix = f"runs/{run_id}/" if run_id else ""
        for key, row in manifest_rows.items():
            if not isinstance(row, dict) or not row.get("file"):
                continue
            rfile = str(row["file"])
            if pres_source == rfile or (prefix and pres_source == f"{prefix}{rfile}") or pres_source.endswith(f"/{rfile}"):
                matched_key = key
                matched_row = row
                break
    if matched_row is None:
        for key, row in manifest_rows.items():
            if isinstance(row, dict) and row.get("job") == "presenter" and isinstance(row.get("safe_framing"), dict):
                matched_key = key
                matched_row = row
                break

    if not isinstance(matched_row, dict) or not isinstance(matched_row.get("safe_framing"), dict):
        return chapter_tl

    raw_sf = matched_row["safe_framing"]
    target_h = int((chapter_tl.get("canvas") or {}).get("height") or 0)
    row_h = int(matched_row.get("height") or 0)
    scale_h = (target_h / row_h) if (target_h > 0 and row_h > 0) else 1.0
    scaled_sf = {
        **copy.deepcopy(raw_sf),
        "offset_px": round(float(raw_sf.get("offset_px", 0.0)) * scale_h, 2),
    }

    changed = False
    new_pres = copy.deepcopy(pres)
    if "safe_framing" not in new_pres:
        new_pres["safe_framing"] = scaled_sf
        changed = True

    tracks = copy.deepcopy(chapter_tl.get("tracks") or {})
    visuals = tracks.get("visuals")
    if isinstance(visuals, list) and (scaled_sf.get("offset_px", 0.0) != 0.0 or float(scaled_sf.get("scale", 1.0)) != 1.0):
        new_visuals = []
        for vis in visuals:
            if not isinstance(vis, dict):
                new_visuals.append(vis)
                continue
            is_match = (
                (matched_key is not None and (vis.get("item") == matched_key or vis.get("id") == matched_key))
                or (pres_source is not None and vis.get("source") == pres_source)
                or str(vis.get("kind") or "").strip().lower() == "presenter"
            )
            if is_match:
                fr = vis.get("framing")
                has_explicit = isinstance(fr, dict) and ("offset_px" in fr or "scale" in fr)
                if not has_explicit:
                    base_shape = fr.get("shape") if isinstance(fr, dict) else (fr or "full")
                    base_dict = dict(fr) if isinstance(fr, dict) else {}
                    vis = {
                        **vis,
                        "framing": {
                            **base_dict,
                            "shape": base_shape,
                            "scale": float(scaled_sf.get("scale", 1.0)),
                            "offset_px": float(scaled_sf.get("offset_px", 0.0)),
                        },
                    }
                    changed = True
            new_visuals.append(vis)
        tracks["visuals"] = new_visuals

    if not changed:
        return chapter_tl

    body = {k: v for k, v in chapter_tl.items() if k != "digest"}
    body["presenter"] = new_pres
    body["tracks"] = tracks
    return {**body, "digest": files.digest(body)}


def _spoken_here(chapter: dict, episode: dict | None, start_s: float) -> dict | None:
    """The moments and selections that a chapter names, counted from its own start. One that was spoken
    before the chapter starts is left out, and so the entry that names it is refused."""
    named = {(ref["kind"], ref["name"]) for ref in anchors.collect_anchor_refs({"edit": chapter})}
    if not episode or not named:
        return None
    return {"moments": {name: round(max(0.0, at - start_s), 3) for name, at in episode["moments"].items()
                        if ("moment", name) in named and at > start_s - .1},
            "selections": {name: {"start": round(max(0.0, win["start"] - start_s), 3), "end": round(win["end"] - start_s, 3)}
                           for name, win in episode["selections"].items() if ("selection", name) in named and win["end"] > start_s}}


def compile_episode(
    ws: Workspace,
    run_id: str,
    *,
    plan: dict,
    manifest_rows: dict[str, dict],
    account: dict | None = None,
    size_record: dict,
    packs_root: Path | None = None,
) -> dict:
    """Compile a deterministic multi-chapter `episode.json` dict for one delivery size."""
    if not isinstance(plan, dict) or not isinstance(plan.get("board"), str) or not plan["board"]:
        raise Refused(
            fault(
                "shape",
                "plan.board",
                "plan names its board id",
                plan.get("board") if isinstance(plan, dict) else None,
                "Provide a valid plan dict with `board`.",
            )
        )

    edit_block = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    if "chapters" in edit_block and edit_block["chapters"] is not None:
        raw_chapters = edit_block["chapters"]
    else:
        raw_chapters = plan.get("chapters")
    chapters_spec = _validate_chapters(raw_chapters)

    rows_map = manifest_rows if isinstance(manifest_rows, dict) else {}
    items_by_id = {
        item["id"]: item
        for item in (plan.get("items") or ())
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }

    base_audio = edit_block.get("audio") if isinstance(edit_block.get("audio"), dict) else (
        plan.get("audio") if isinstance(plan.get("audio"), dict) else {}
    )
    default_opener = edit_block["opener"] if "opener" in edit_block else None
    plan_end_card = (
        edit_block["end_card"]
        if "end_card" in edit_block
        else plan.get("end_card")
    )

    total_chapters = len(chapters_spec)
    compiled_chapters: list[dict] = []
    cursor_s = 0.0

    # Clips that speak on camera, each in its own chapter, are read there. One track under the whole episode is read here.
    named = base_audio.get("voice_file") or base_audio.get("mix_file") or base_audio.get("speech_file") or edit_block.get("words")
    clips_speak = not named and not any(isinstance(row, dict) and row.get("job") == "voice" for row in rows_map.values()) and len(
        [part for part in talk.parts(plan) if part["reads"] or part["script"]]) > 1
    # Detect episode-level ASR transcript words once so chapters without explicit words/captions
    # automatically receive time-sliced, chapter-rebased word captions.
    episode_words, episode_speech_file = timeline._load_speech_words(ws, run_id, {"audio": base_audio, "items": plan.get("items")}, rows_map)
    has_chapter_audio_override = any(
        isinstance(ch.get("audio"), dict) and bool(ch["audio"].get("voice_file") or ch["audio"].get("music_file"))
        for ch in chapters_spec
    )

    if clips_speak:
        episode_words, episode_speech_file = [], None
    if (track := timeline.on_the_track(ws, run_id, {**plan, **edit_block, "audio": base_audio}, plan, rows_map)):
        episode_words = track["words"]

    # One voice over the whole episode marks its moments once, on the episode's own clock.
    episode_anchors = track["anchors"] if track else None if has_chapter_audio_override or clips_speak else timeline._resolve_speech_and_anchors(
        ws, run_id, {**plan, **edit_block, "audio": base_audio}, rows_map,
        fallback_duration_s=next((float(r["seconds"]) for r in rows_map.values() if isinstance(r, dict) and r.get("job") == "voice"
                                  and isinstance(r.get("seconds"), (int, float)) and r["seconds"] > 0), None))[2]

    for idx, ch in enumerate(chapters_spec, 1):
        chapter_id = ch["id"]
        title = _clean_title(ch.get("title"), chapter_id.replace("-", " ").title())
        opener_device, opener_beat = _resolve_opener_beat(
            ch,
            chapter_id=chapter_id,
            title=title,
            default_opener=default_opener,
        )

        ch_visuals, ch_items, ch_rows = _chapter_media_and_rows(
            ch,
            chapter_idx=idx - 1,
            items_by_id=items_by_id,
            manifest_rows=rows_map,
        )

        ch_beats = copy.deepcopy(ch.get("beats") or []) if isinstance(ch.get("beats"), list) else []
        if opener_beat is not None and not any(
            isinstance(b, dict) and b.get("id") == opener_beat["id"] for b in ch_beats
        ):
            ch_beats = [opener_beat, *ch_beats]

        is_final = idx == total_chapters
        if is_final:
            raw_end_card = ch["end_card"] if "end_card" in ch else plan_end_card
            if isinstance(raw_end_card, dict) and raw_end_card.get("enabled") is not False:
                ch_end_card = copy.deepcopy(raw_end_card)
            else:
                ch_end_card = {"enabled": False}
        else:
            # Never emit mid-episode end cards on intermediate chapters.
            ch_end_card = {"enabled": False}

        ch_audio_raw = ch.get("audio") if isinstance(ch.get("audio"), dict) else {}
        ch_audio = _merge_chapter_audio(base_audio, ch_audio_raw)
        if not ch_audio_raw.get("speech_file") and episode_words:
            # Episode-wide ASR transcripts are sliced per chapter below so chapter 1 does not
            # absorb words belonging to later chapters.
            ch_audio.pop("speech_file", None)
        if not has_chapter_audio_override:
            # When using one continuous episode-wide voice/music track, keep individual chapters'
            # durations driven by their own visuals/beats rather than inflating every chapter to
            # the full episode voice length.
            ch_rows = {k: v for k, v in ch_rows.items() if not (isinstance(v, dict) and v.get("job") == "speech")}

        chapter_plan: dict = {
            "version": plan.get("version", 1),
            "kind": plan.get("kind", "video"),
            "format": plan.get("format", ""),
            "board": plan["board"],
            "sizes": list(plan.get("sizes") or ()),
            "items": ch_items,
            "beats": ch_beats,
            "audio": ch_audio,
            "end_card": ch_end_card,
            "sync_to_voice": has_chapter_audio_override,
        }
        if ch_visuals is not None:
            chapter_plan["visuals"] = ch_visuals
        if isinstance(ch.get("words"), list):
            chapter_plan["words"] = copy.deepcopy(ch["words"])
        if isinstance(ch.get("captions"), list):
            chapter_plan["captions"] = copy.deepcopy(ch["captions"])

        if ch.get("joins") is not None:     # a join belongs to the cuts of its own chapter
            chapter_plan["joins"] = copy.deepcopy(ch["joins"])
        for opt in ("fps", "motion_blur", "captions_enabled", "caption_max_chars", "caption_font_px",
                    "presenter", "avatar", "avatar_file", "presenter_layout", "talk_s", "framing", "seam"):
            if opt in ch:
                chapter_plan[opt] = copy.deepcopy(ch[opt])
            elif opt in edit_block:
                chapter_plan[opt] = copy.deepcopy(edit_block[opt])
            elif opt in plan:
                chapter_plan[opt] = copy.deepcopy(plan[opt])

        # Include episode-level presenter row if inherited via edit.presenter.item
        inherited_pres = chapter_plan.get("presenter") if isinstance(chapter_plan.get("presenter"), dict) else {}
        inherited_pres_item = inherited_pres.get("item") if isinstance(inherited_pres.get("item"), str) else None
        if inherited_pres_item and inherited_pres_item in rows_map and inherited_pres_item not in ch_rows:
            ch_rows = {**ch_rows, inherited_pres_item: rows_map[inherited_pres_item]}
        # Auto-bind a chapter-local presenter item when present in ch_items/ch_rows and not overridden
        if not inherited_pres.get("source") and not inherited_pres.get("file") and not inherited_pres_item:
            ch_pres_id = next(
                (it["id"] for it in ch_items if isinstance(it, dict) and it.get("job") == "presenter"),
                None,
            ) or next(
                (k for k, v in ch_rows.items() if isinstance(v, dict) and v.get("job") == "presenter"),
                None,
            )
            if ch_pres_id:
                chapter_plan["presenter"] = {**inherited_pres, "item": ch_pres_id}

        # One recording under the whole episode goes on where the chapter before left it.
        # A clip that is shorter than that is no recording of the episode: it starts again, as it always did.
        if (inherited_pres.get("source") and "presenter" not in ch and not inherited_pres.get("offset_s")
                and not has_chapter_audio_override and cursor_s > 0.0):
            shared = timeline._safe_source(ws, inherited_pres["source"], run_id=run_id, field="presenter.source")
            lasts = timeline._media_seconds(ws, shared) if shared else None
            if lasts is None or cursor_s < lasts - 0.1:
                chapter_plan["presenter"] = {**inherited_pres, "offset_s": round(cursor_s, 3)}

        resolved_pres_item = (
            chapter_plan["presenter"].get("item")
            if isinstance(chapter_plan.get("presenter"), dict)
            else None
        )
        spoken = _spoken_here(ch, episode_anchors, cursor_s)
        chapter_tl = timeline.compile_timeline(
            ws,
            run_id,
            plan=chapter_plan,
            manifest_rows=ch_rows,
            account=account,
            size_record=size_record,
            packs_root=packs_root,
            spoken=spoken,
            speaking=(plan, rows_map) if clips_speak else ({}, {}),
        )
        chapter_tl = apply_presenter_safe_framing(
            chapter_tl,
            ch_rows,
            presenter_item=resolved_pres_item,
            run_id=run_id,
        )

        # If episode has a continuous ASR transcript and this chapter had no explicit words/captions,
        # slice the chapter's [start_s, end_s] word window and recompile chapter captions cleanly.
        if episode_words and "words" not in chapter_plan and "captions" not in chapter_plan:
            ch_start = round(cursor_s, 3)
            ch_ec = chapter_tl["tracks"]["end_card"]
            ch_ec_mode = str(ch_ec.get("mode") or "").strip().lower()
            ch_appended_end = ch_ec_mode in ("sheet", "fade_black", "kinetic_poster_close") or (not ch_ec_mode and ch_ec.get("sheet") is not False)
            ch_talk_end = round(
                ch_start + (
                    float(ch_ec["start"])
                    if ch_ec.get("enabled") and ch_appended_end
                    else float(chapter_tl["duration_s"])
                ),
                3,
            )
            sliced = [
                {
                    **w,
                    "start": round(max(0.0, float(w["start"]) - ch_start), 3),
                    "end": round(max(0.0, float(w["end"]) - ch_start), 3),
                }
                for w in episode_words
                if ch_start <= float(w.get("start", -1.0)) < ch_talk_end
            ]
            if sliced:
                chapter_plan["words"] = sliced
                chapter_tl = timeline.compile_timeline(
                    ws,
                    run_id,
                    plan=chapter_plan,
                    manifest_rows=ch_rows,
                    account=account,
                    size_record=size_record,
                    packs_root=packs_root,
                    spoken=spoken,
                    speaking=({}, {}),
                )
                chapter_tl = apply_presenter_safe_framing(
                    chapter_tl,
                    ch_rows,
                    presenter_item=resolved_pres_item,
                    run_id=run_id,
                )

        duration_s = round(float(chapter_tl["duration_s"]), 3)
        start_s = round(cursor_s, 3)
        end_s = round(start_s + duration_s, 3)
        cursor_s = end_s

        compiled_chapters.append({
            "index": idx,
            "id": chapter_id,
            "title": title,
            "opener_device": opener_device,
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": duration_s,
            "part_file": f"chapters/{idx:02d}-{chapter_id}.mp4",
            "digest": chapter_tl["digest"],
            "needs_html": bool(chapter_tl["needs_html"]),
            "timeline": chapter_tl,
        })

    first_tl = compiled_chapters[0]["timeline"]
    first_audio = first_tl["tracks"]["audio"]
    canvas = copy.deepcopy(first_tl["canvas"])
    size_label = str(size_record.get("name") or f"{canvas['width']}x{canvas['height']}")
    total_duration_s = round(cursor_s, 3)
    timestamps = format_chapter_timestamps(compiled_chapters)
    pacing_audit = audit_longform_pacing(compiled_chapters)
    needs_html = any(ch["needs_html"] for ch in compiled_chapters)
    master_lufs = float(first_audio["target_lufs"])
    # carry chapter SFX (offset by each chapter's start_s) and music_in_s into shared episode audio
    episode_sfx: list[dict] = []
    for ch in compiled_chapters:
        ch_start_s = float(ch.get("start_s") or 0.0)
        ch_audio = ((ch.get("timeline") or {}).get("tracks") or {}).get("audio") or {}
        for cue in ch_audio.get("sfx") or ():
            if not isinstance(cue, dict):
                continue
            shifted = timeline.moved_sfx(cue, lambda t: round(ch_start_s + t, 3))
            if cue.get("end_s") is not None:
                shifted["end_s"] = round(ch_start_s + float(cue["end_s"]), 3)
            episode_sfx.append(shifted)
    episode_audio = {
        "voice_file": first_audio.get("voice_file"),
        "music_file": first_audio.get("music_file"),
        **({"music_in_s": round(float(first_audio["music_in_s"]), 3)} if first_audio.get("music_in_s") else {}),
        **({"sfx": episode_sfx} if episode_sfx else {}),
        **({"speech_file": episode_speech_file} if episode_speech_file else {}),
        "target_lufs": master_lufs,
        "music_duck_db": float(first_audio.get("music_duck_db", -16.0)),
        "hook_end_s": float(first_audio.get("hook_end_s", 0.0)),
        "align_drop": bool(first_audio.get("align_drop", True)),
        "clean_voice": bool(first_audio.get("clean_voice", True)),
        "shared_bed": (not has_chapter_audio_override) and bool(first_audio.get("voice_file") or first_audio.get("music_file")),
    }

    body = {
        "version": EPISODE_VERSION,
        "run_id": run_id,
        "board_id": plan["board"],
        "format": str(plan.get("format") or ""),
        "size": size_label,
        "canvas": canvas,
        "chapters": compiled_chapters,
        "total_duration_s": total_duration_s,
        "timestamps": timestamps,
        "pacing_audit": pacing_audit,
        "needs_html": needs_html,
        "master_lufs": master_lufs,
        "audio": episode_audio,
    }
    return {**body, "digest": files.digest(body)}


# --- 4. Persistence -----------------------------------------------------------------------------


def episode_file(ws: Workspace, run_id: str) -> Path:
    """Path to `runs/<run_id>/episode.json` confined inside `ws`."""
    return ws.path("runs", run_id, EPISODE_FILENAME)


def chapters_txt_file(ws: Workspace, run_id: str) -> Path:
    """Path to `runs/<run_id>/chapters.txt` confined inside `ws`."""
    return ws.path("runs", run_id, CHAPTERS_TXT_FILENAME)


def save_episode(ws: Workspace, run_id: str, episode: dict) -> tuple[Path, Path]:
    """Write `runs/<run_id>/episode.json` and `runs/<run_id>/chapters.txt` atomically."""
    if not isinstance(episode, dict) or episode.get("version") != EPISODE_VERSION:
        raise ValueError(f"refusing to write invalid episode: expected version {EPISODE_VERSION}")
    if episode.get("run_id") != run_id:
        raise ValueError(
            f"refusing to write episode with run_id={episode.get('run_id')!r} into run {run_id!r}"
        )

    ep_path = ws.write_json(episode_file(ws, run_id), episode)
    ts_block = episode.get("timestamps") if isinstance(episode.get("timestamps"), dict) else {}
    ts_text = str(ts_block.get("text") or "")
    if ts_text and not ts_text.endswith("\n"):
        ts_text += "\n"
    txt_path = ws.write(chapters_txt_file(ws, run_id), ts_text)
    return ep_path, txt_path


def read_episode(ws: Workspace, run_id: str) -> dict | None:
    """Read `runs/<run_id>/episode.json` if present, else `None`."""
    path = episode_file(ws, run_id)
    if not path.is_file():
        return None
    where = ws.rel(path)
    try:
        doc = ws.read_json(path)
    except ValueError:
        raise Refused(
            fault(
                "shape",
                where,
                "episode.json is one JSON object",
                None,
                "Recompile the episode from the plan and manifest.",
            )
        ) from None
    if not isinstance(doc, dict) or doc.get("version") != EPISODE_VERSION:
        got = doc.get("version") if isinstance(doc, dict) else None
        raise Refused(
            fault(
                "version",
                where,
                f"this version reads episode version {EPISODE_VERSION}",
                got,
                "Recompile the episode with this version.",
                allowed=[EPISODE_VERSION],
            )
        )
    return doc
