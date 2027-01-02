"""Measured verification for rendered video outputs (`core/render_ops.py`).

Measures exact pixel geometry, duration, integrated loudness (EBU R128), unintended black frames,
presenter eye safe-zone compliance (28-37% frame height via YuNet), empty-stage gaps from the
compiled timeline, and file-size bloat regressions, while cutting review frame strips across every
cut for human inspection: the timeline's joins and the cuts seen in the picture, such as the cuts
that a model made inside one multi-shot take. Near-dark spans go to `look` and captions that meet
a cut go to `warnings`: a person checks both, and neither fails the film. So does one speaker who
sounds like two (`core/voices.py`).
"""
from __future__ import annotations

import re
from pathlib import Path

from adapters import audio, face, video_engine, video_measure
from core import data, files, frames, recording, seam_gate, timeline, voices
from core.workspace import Workspace

MIN_FONT_PX = 30
DEFAULT_TARGET_LUFS = -14.0
LUFS_TOLERANCE = 2.0
CHANGED_S = 0.15               # a file that is off by more than this is not the file that was built
MUSIC_STOPS_S = 0.6           # music that stops dead this long before the picture ends sounds cut off
SOUND_SHORT_S = 0.3            # how much sooner than the picture a sound track may end
BED_NEAR_VOICE_DB = 8.0       # music that is less than this below the voice makes words hard to understand
MAX_TRUE_PEAK_DB = -1.0       # warn above -1.0 dBTP; fail above -0.1 dBTP (clipping)
CLIP_TRUE_PEAK_DB = -0.1
AVATAR_RIGHT_CARD_RECT = (0.095, 0.81)  # top 9.5%, bottom 9.5% -> 81% height
MAX_SCENE_TEXT_ELEMENTS = 5   # rule 8f (editorial/explainer screens)
MAX_UI_SCENE_TEXT_ELEMENTS = 14   # interactive product/app UI mockup scenes (rule 8e / 8f balance)
MAX_MB_PER_SECOND = 2.5   # guards against full-frame per-frame noise/grain bloat
MAX_STRIPS = 16           # the most cut strips of one film: a cut seen in the picture gets one while there is room
MIN_CAPTION_CONTRAST = 3.0   # large type on its ground, as WCAG counts it: under it, words are lost on a phone
CAPTION_CLEAR_S = 0.2     # how far a caption keeps from each cut of the film

_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style)\b[^>]*>.*?</(?:script|style)>", re.I | re.S)
_HTML_TEXT_NODE_RE = re.compile(r"<(?:h[1-6]|p|li|span|text|label|div)\b[^>]*>([^<]+)</(?:h[1-6]|p|li|span|text|label|div)>", re.I)
_SEQ_PANEL_OPEN_RE = re.compile(
    r"<(?:div|section|article)\b[^>]*(?:"
    r"\bdata-(?:panel|step|screen|slide|phase|stage|beat|cue)\b|"
    r'\bclass\s*=\s*["\'][^"\']*\b(?:panel|step|screen|slide|phase|stage|beat-panel|cue-panel)\b[^"\']*["\']'
    r")[^>]*>",
    re.I,
)
_TIMELINE_IMMEDIATE_FALSE_RE = re.compile(r"fromTo\([^)]*immediateRender\s*:\s*false", re.I | re.S)
_TIMELINE_SET_RE = re.compile(r"(?:OpenClipsTimeline|gsap)\.set\s*\(", re.I)
_UI_MOCKUP_SCENE_RE = re.compile(
    r"(?:"
    r"\bdata-ui-mockup\b|"
    r'\bdata-scene-type\s*=\s*["\']ui["\']|'
    r"<(?:button|input|select|textarea)\b|"
    r'\bclass\s*=\s*["\'][^"\']*\b(?:ui-window|app-frame|app-window|phone-ui|phone-frame|browser-frame|checkout-ui|dashboard-ui|mockup-window|erp-ui|pos-ui|wallet-ui)\b[^"\']*["\']'
    r")",
    re.I,
)


def _is_ui_mockup_scene(stripped_html: str) -> bool:
    """True when a scene renders an interactive product/app UI mockup rather than a bare stat/explainer slide."""
    return bool(_UI_MOCKUP_SCENE_RE.search(stripped_html))


def _scene_peak_text_count(stripped_html: str) -> int:
    """Count visible text elements on a scene screen without overcounting sequential multi-panel scenes.

    When a single scene HTML defines >= 2 sequential panel/step/screen/slide containers, measure the peak
    text count inside any single panel instead of summing all sequential frames across the entire clip.
    """
    opens = list(_SEQ_PANEL_OPEN_RE.finditer(stripped_html))
    if len(opens) >= 2:
        peak = 0
        for idx, m in enumerate(opens):
            start = m.start()
            end = opens[idx + 1].start() if idx + 1 < len(opens) else len(stripped_html)
            chunk = stripped_html[start:end]
            cnt = sum(1 for tm in _HTML_TEXT_NODE_RE.finditer(chunk) if tm.group(1).strip())
            if cnt > peak:
                peak = cnt
        return peak
    return sum(1 for m in _HTML_TEXT_NODE_RE.finditer(stripped_html) if m.group(1).strip())


def _row(check: str, output_id: str, ok: bool, got, limit, fix: str) -> dict:
    return {
        "check": check,
        "output": output_id,
        "status": "ok" if ok else "fail",
        "got": got,
        "limit": limit,
        "fix": "" if ok else fix,
    }


def _hex_luma_255(color: object) -> float | None:
    """Return BT.601 sRGB luma (0..255) for a 6-digit hex colour string, or None."""
    if not isinstance(color, str):
        return None
    raw = color.strip().lstrip("#")
    if len(raw) != 6:
        return None
    try:
        r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    except ValueError:
        return None
    return round(0.299 * r + 0.587 * g + 0.114 * b, 2)


def _resolve_dim_luma(timeline_doc: dict | None) -> float:
    """Resolve the near-dark luma floor for `timeline_doc`.

    - Uses `timeline_doc["ground_luma"]` when declared by the Style/Board (e.g. dark chart canvases).
    - On scene/canvas-led dark timelines (HTML/scene beats or `avatar-right`), scales down to a
      floor below the Board palette's `ink` luma so intentional dark-ink canvases do not false-alarm.
    - Otherwise preserves `video_engine.DIM_LUMA` (45.0).
    """
    default_floor = float(video_engine.DIM_LUMA)
    if not isinstance(timeline_doc, dict):
        return default_floor
    declared = timeline_doc.get("ground_luma")
    if isinstance(declared, (int, float)) and not isinstance(declared, bool) and float(declared) >= 0.0:
        return round(min(default_floor, max(6.0, float(declared) - 5.0)), 2)

    if str(timeline_doc.get("surface") or "dark").strip().lower() == "light":
        return default_floor
    tracks = timeline_doc.get("tracks") if isinstance(timeline_doc.get("tracks"), dict) else {}
    beats = tracks.get("beats") if isinstance(tracks.get("beats"), list) else []
    has_scene = any(isinstance(b, dict) and (b.get("scene") or b.get("needs_html")) for b in beats)
    pres = timeline_doc.get("presenter") if isinstance(timeline_doc.get("presenter"), dict) else {}
    is_card = str(pres.get("layout") or "").strip().lower() == "avatar-right"
    if has_scene or is_card:
        colours = timeline_doc.get("colours") if isinstance(timeline_doc.get("colours"), dict) else {}
        ink_luma = _hex_luma_255(colours.get("ink"))
        if ink_luma is not None and ink_luma < default_floor:
            return round(min(default_floor, max(6.0, ink_luma * 0.65)), 2)
    return default_floor


# Words that lie on others for this long, or for half of a short film, are no change of scene. On 192 films of the
# bench each shorter overlap only crossed from one panel to the next.
OVERLAP_HELD_S = 4.0
CUT_HELD_S = 0.9       # words that slide in from outside of the frame are cut for less, and they are looked for once a second
# Under this contrast even large words sink into what is behind them. The standard asks 3 of large words and 4.5 of small ones.
FAINT_RATIO = 2.3


def _is_read(words: str) -> bool:
    """Whether somebody reads this, and not only sees it: an emoji, a plus sign or a number in a badge is seen."""
    return sum(ch.isalnum() for ch in words) >= 3


def words_on_the_page(out_id: str, words: dict | None, film_s: float) -> tuple[list[dict], list[dict], list[str]]:
    """What the engine read of the words on a film's page (`renderer.check_words`), as rows, points to look at and
    warnings. Cut words and words that stay on top of others fail. Faint words are a warning, since a year behind a
    chart is faint on purpose, and only somebody who looks can tell the two apart. A page that was not read to its
    end is never called clean."""
    if not words:
        return [], [], []
    faults = [f for f in words.get("faults") or () if _is_read(f["words"])]
    held = {"cut": CUT_HELD_S, "overlap": min(OVERLAP_HELD_S, max(1.0, film_s / 2))}
    lost = [f for f in faults if f["kind"] in held and f["held_s"] >= held[f["kind"]]]
    look = [{"what": f"Not all words of {out_id} could be measured ({words['unread']}). Look at each title for words "
                     "that are cut, faint or on top of others.", "kind": "words_unread"}] if words.get("unread") else []
    rows = [_row(
        "words", out_id, not lost, [{key: f[key] for key in ("kind", "words", "at_s")} for f in lost[:5]] or 0,
        "no words cut off, and none that stay on top of others",
        "`cut`: make the words shorter or smaller, or their box larger. `overlap`: give each text a zone of its own, or take the first "
        "away before the second comes. In a scene of your own, words that are decoration take `data-layout-ignore`, and an overlap "
        "that is meant takes `data-layout-allow-overlap`. Then rebuild with `render`.",
    )] if lost or not look else []
    faint = sorted((f for f in faults if f["kind"] == "faint" and f["seen"] > 1 and f.get("ratio", 9) < FAINT_RATIO), key=lambda f: f["ratio"])
    return rows, look, [
        f"“{f['words']}” is hard to read at {f['at_s']:.1f} s in {out_id}: its contrast with what is behind it is {f['ratio']:.1f} to 1, and "
        "large words need 3 to 1. Look at that frame. Put a soft shade behind the words or take another colour. In a scene of your own, "
        "words that are decoration take `data-layout-ignore`." for f in faint[:3]]


def filmed_spans(timeline_doc: dict | None, offset: float = 0.0) -> list[list[float]]:
    """When a film shows footage: its clips, and the person whose recording it is."""
    doc = timeline_doc or {}
    if "filmed" in doc:   # an episode, whose chapters were asked
        return doc["filmed"]
    spans = [(v.get("start"), v.get("end")) for v in (doc.get("tracks") or {}).get("visuals") or ()
             if isinstance(v, dict) and v.get("source") and v.get("kind") != "image"]
    if (presenter := doc.get("presenter") or {}).get("source"):
        framing = [s for s in presenter.get("framing") or () if isinstance(s, dict)] if isinstance(presenter.get("framing"), list) else []
        spans += [(s.get("start"), s.get("end")) for s in framing if s.get("presenter") != "off"] if framing else [(0.0, doc.get("duration_s"))]
    return [[round(offset + float(a or 0.0), 3), round(offset + float(b or 0.0), 3)] for a, b in spans]


def flash_rows(out_id: str, measured: dict, timeline_doc: dict | None) -> tuple[list[dict], list[str]]:
    """More than three flashes within a second can start a seizure (WCAG 2.3.1).
    What the film draws fails. Footage that flashes is a warning, since its light was there when it was filmed."""
    if "flashes" not in measured:
        return [], []
    clips = filmed_spans(timeline_doc)

    def is_filmed(span: dict) -> bool:
        a, b = span["start_s"], span["end_s"]
        return any(min(b, end) - max(a, start) >= (b - a) / 2 for start, end in clips)
    filmed = [span for span in measured["flashes"] if is_filmed(span)]
    drawn = [span for span in measured["flashes"] if span not in filmed]
    return [_row("flash", out_id, not drawn, drawn or 0, "at most 3 flashes within a second",
                 "Slow the change between light and dark, make it smaller than a quarter of the frame, or soften its contrast. Then rebuild with `render`.")], [
        f"The footage in {out_id} flashes more than three times a second from {span['start_s']:.1f} to {span['end_s']:.1f} s. That can start a "
        "seizure. Cut the stretch, or slow it down." for span in filmed]


def measure_output(
    ws: Workspace,
    run_id: str,
    record: dict,
    *,
    timeline_doc: dict | None = None,
    drawn_on_purpose: bool = False,
) -> tuple[list[dict], list[dict], list[str], list[str]]:
    """Measure one rendered video file, cut review strips across its cuts, and say what a person
    checks: near-dark spans, long holds and one-frame returns (`look`) and
    captions that meet a cut (`warnings`).

    Returns `(rows, look, warnings, written_rel_paths)`.
    """
    scope = f"runs/{run_id}"
    out_id = record["id"]
    path = ws.path(scope, record["file"])
    size_rec = frames.size(record["size"])
    rows: list[dict] = []
    look: list[dict] = []
    warnings: list[str] = []
    written: list[str] = []

    if not path.is_file():
        rows.append(_row("size", out_id, False, "missing", size_rec["px"] if size_rec else None,
                         "Rebuild the video with `render` (`action: build`)."))
        return rows, look, warnings, written

    look.append({"what": f"rendered clip {out_id} at {record['size']}", "file": ws.rel(path)})

    dim_threshold = _resolve_dim_luma(timeline_doc)
    try:
        measured = video_engine.measure_video(path, dim_luma=dim_threshold)
    except TypeError:
        measured = video_engine.measure_video(path)
    width, height = int(measured.get("width") or 0), int(measured.get("height") or 0)
    duration_s = float(measured.get("duration_s") or 0.0)
    file_bytes = int(measured.get("bytes") or path.stat().st_size)

    # 1. Exact pixel size check
    if size_rec is not None:
        want_px = list(size_rec["px"])
        got_px = [width, height]
        rows.append(_row(
            "size", out_id, got_px == want_px, got_px, want_px,
            f"Rebuild {out_id} so its frame matches {want_px[0]}x{want_px[1]}.",
        ))

    # 2. Duration check against compiled timeline
    expected_s = float((timeline_doc or {}).get("duration_s") or record.get("duration_s") or 0.0)
    if expected_s > 0:
        tol = max(1.0, expected_s * 0.03)
        ok_len = duration_s > 0 and abs(duration_s - expected_s) <= tol
        rows.append(_row(
            "length", out_id, ok_len, round(duration_s, 2),
            f"{round(expected_s, 2)} s (+/- {round(tol, 2)} s)",
            "Check the compiled timeline and source footage durations, then rebuild with `render`.",
        ))
    else:
        rows.append(_row(
            "length", out_id, duration_s > 0, round(duration_s, 2), "> 0 s",
            "Source footage or clips produced zero duration; rebuild with `render`.",
        ))

    # 2b. The file against the file that was built: a film that lost its end or its sound on the way is not ready
    built_s = float(record.get("duration_s") or 0.0)
    if built_s > 0 and duration_s > 0 and abs(duration_s - built_s) > CHANGED_S:
        rows.append(_row(
            "whole", out_id, False, round(duration_s, 2), f"{round(built_s, 2)} s, as it was built",
            "The file is not the one that was built. Rebuild it with `render`.",
        ))
    if record.get("audio_mix") and measured.get("has_audio") is False:
        rows.append(_row(
            "audio", out_id, False, "no sound in the file", "the sound that was mixed for it",
            "Rebuild the film with `render`: its file has no sound track.",
        ))
    sound_s = measured.get("audio_s")
    if record.get("audio_mix") and sound_s and duration_s - float(sound_s) > SOUND_SHORT_S:
        rows.append(_row(
            "audio", out_id, False, f"the sound ends after {float(sound_s):.2f} s", f"{round(duration_s, 2)} s, as long as the picture",
            "Rebuild the film with `render`: its sound track is shorter than the picture.",
        ))

    # 3. Audio integrated loudness check (when audio stream is present)
    if measured.get("has_audio") and measured.get("integrated_lufs") is not None:
        lufs = float(measured["integrated_lufs"])
        target_lufs = float(
            (((timeline_doc or {}).get("tracks") or {}).get("audio") or {}).get("target_lufs")
            or DEFAULT_TARGET_LUFS
        )
        ok_audio = abs(lufs - target_lufs) <= LUFS_TOLERANCE
        tp = measured.get("true_peak_db")
        tp_clip = isinstance(tp, (int, float)) and float(tp) > CLIP_TRUE_PEAK_DB
        if tp_clip:
            ok_audio = False
        rows.append(_row(
            "audio", out_id, ok_audio,
            round(lufs, 2) if not tp_clip else f"{round(lufs, 2)} LUFS / {round(float(tp), 2)} dBTP",
            f"{target_lufs} LUFS (+/- {LUFS_TOLERANCE} LU), <= {MAX_TRUE_PEAK_DB} dBTP",
            f"Run two-pass loudnorm targeting {target_lufs} LUFS with -2.0 dBTP ceiling so AAC peaks stay <= {MAX_TRUE_PEAK_DB} dBTP.",
        ))
        if isinstance(tp, (int, float)) and float(tp) > MAX_TRUE_PEAK_DB:
            warnings.append(
                f"Delivered true peak on {out_id} is {float(tp):.2f} dBTP (> {MAX_TRUE_PEAK_DB:.1f} dBTP): "
                "lower master limiter ceiling to -2.0 dBTP before AAC encoding so platform transcodes do not clip."
            )

    # 3b. Voice-over-bed separation telemetry, and how the music ends
    mix_meta = record.get("audio_mix") if isinstance(record.get("audio_mix"), dict) else {}
    ends = audio.how_it_ends(path, duration_s) if mix_meta.get("has_music") and duration_s > 0 else None
    if ends and ends["dead"] and ends["silent_s"] >= MUSIC_STOPS_S:
        warnings.append(
            f"The music of {out_id} stops dead {ends['silent_s']:.1f} s before the picture ends. Let its last note ring to the end, "
            "fade it over about a second (`mix_automation` on the `music` stem), or take a longer piece."
        )
    bed_sep = mix_meta.get("bed_below_voice_db")
    if isinstance(bed_sep, (int, float)):
        if float(bed_sep) < BED_NEAR_VOICE_DB:
            warnings.append(
                f"Music bed on {out_id} sits only {bed_sep:.1f} dB below voice (< {BED_NEAR_VOICE_DB:g} dB): "
                "increase ducking in `manner.yaml` (`sound.duck_db`) so narration stays clear."
            )
        elif float(bed_sep) > 28.0:
            warnings.append(
                f"Music bed on {out_id} sits {bed_sep:.1f} dB below voice (> 28 dB): "
                "the bed may sound inaudible on phone speakers; check by ear."
            )

    # 4. Black-frame gap check across cuts (tolerating intended fade_black end-frame spans with logo/headline)
    fb_span = timeline.fade_black_end_span(timeline_doc) if isinstance(timeline_doc, dict) else None
    raw_black_gaps = list(measured.get("black_gaps") or measured.get("black_spans") or [])
    black_gaps: list[dict] = []
    for g in raw_black_gaps:
        g_start = g.get("start") if g.get("start") is not None else g.get("start_s")
        g_end = g.get("end") if g.get("end") is not None else g.get("end_s")
        g_dur = float(g.get("duration") if g.get("duration") is not None else g.get("duration_s", 0.0))
        if g_start is not None and g_end is None:
            g_end = float(g_start) + g_dur
        if (
            fb_span is not None
            and g_start is not None
            and g_end is not None
            and float(g_start) >= fb_span[0] - 0.15
            and float(g_end) <= fb_span[1] + 0.15
        ):
            look.append({
                "what": f"intended fade_black end-frame dark span {float(g_start):.2f}-{float(g_end):.2f} s of {out_id}; check logo/line timing",
                "file": ws.rel(path),
                "start_s": round(float(g_start), 3),
                "end_s": round(float(g_end), 3),
                "duration_s": round(g_dur, 3),
            })
            continue
        black_gaps.append(g)
    black_total = round(sum(float(g.get("duration") if g.get("duration") is not None else g.get("duration_s", 0.0)) for g in black_gaps), 3)
    rows.append(_row(
        "black", out_id, len(black_gaps) == 0, black_total, "0 s unintended black gaps",
        "Remove blank frames between cuts or extend the end-card push transition and rebuild.",
    ))

    # 4b. Flashes, and the words that the engine read on the page
    flash, flash_warnings = flash_rows(out_id, measured, timeline_doc)
    word_rows, word_look, word_warnings = words_on_the_page(out_id, record.get("words"), duration_s)
    rows += flash + word_rows
    look += [{**item, "file": ws.rel(path)} for item in word_look]
    warnings += flash_warnings + word_warnings

    # 5. Presenter eye safe-zone audit (28-37%) whenever a presenter is on screen:
    # `presenter.source` present OR `mode` in ("real_person", "virtual_figure") — except pure full-frame
    # narrative B-roll reels where `presenter.source` and `presenter.framing` are absent and `tracks.visuals`
    # consists exclusively of `framing: full` visual clips.
    presenter_cfg = (timeline_doc or {}).get("presenter") or {}
    tracks_for_eye = (timeline_doc or {}).get("tracks") or {}
    visuals_for_eye = tracks_for_eye.get("visuals") or []
    pure_full_broll = (
        not presenter_cfg.get("source")
        and not presenter_cfg.get("framing")
        and isinstance(visuals_for_eye, list)
        and len(visuals_for_eye) > 0
        and all(
            isinstance(v, dict) and str(v.get("framing") or "full").strip().lower() == "full"
            for v in visuals_for_eye
        )
        and not tracks_for_eye.get("presenter")
    )
    has_presenter = (
        bool(presenter_cfg.get("source"))
        or (presenter_cfg.get("mode") in ("real_person", "virtual_figure") and not pure_full_broll)
    )
    somebody_is_seen = False   # a person who filmed themselves: a dim room is a real picture, and no empty stage
    if has_presenter and face.available():
        band = tuple(presenter_cfg.get("eye_band") or face.EYE_BAND)
        is_card = str(presenter_cfg.get("layout") or "").strip().lower() == "avatar-right"
        framing_spans = presenter_cfg.get("framing")
        audit_kw = {
            "eye_band": (float(band[0]), float(band[1])),
            **({"card_rect": AVATAR_RIGHT_CARD_RECT} if is_card else {}),
            **({"framing_spans": framing_spans} if (is_card or framing_spans) else {}),
        }
        try:
            audit = face.audit_video_eyes(path, **audit_kw)
        except TypeError:
            # Compatibility with unit-test mocks that accept only `(path, eye_band=...)`
            audit = face.audit_video_eyes(path, eye_band=(float(band[0]), float(band[1])))
        filmed = presenter_cfg.get("filmed") or any(isinstance(v, dict) and v.get("recording") for v in visuals_for_eye)
        somebody_is_seen = bool(filmed) and audit.get("detected", 0) * 2 >= max(1, audit.get("sampled", 0))
        if filmed:
            # Somebody filmed themselves: where they stand is worth a word, and fails nothing.
            if audit.get("detected", 0) > 0 and audit["outside_frames"]:
                warnings.append(
                    f"The eyes in {out_id} sit at {audit['min_eye_ratio'] * 100:.0f}-{audit['max_eye_ratio'] * 100:.0f}% of the height. "
                    f"{band[0] * 100:.0f}-{band[1] * 100:.0f}% reads best. Look whether a title{" or the channel's buttons" if height > width else ''} "
                    "crowds the face. To move the person, name the recording in `edit.visuals` with a `framing` such as "
                    '`{"shape": "full", "zoom": 1.1, "offset_px": -60}`.'
                )
            shown = [(round((float(c["start"]) + float(c["end"])) / 2.0, 3), *(float(c["position"]["box"][i]) / max(1, height) for i in (1, 3)))
                     for c in recording.captions_over(timeline_doc or {}, recording.shots_of_the_person(timeline_doc or {}))]
            if height > width and (covered := face.mouths_covered(path, shown)):
                rows.append(_row(
                    "captions", out_id, False, {"on_the_mouth_at_s": covered}, "no caption lies on the mouth of the person",
                    "Move the picture up: name the recording in `edit.visuals` with a `framing` such as "
                    '`{"shape": "full", "zoom": 1.1, "offset_px": -90}`, or leave its `framing` out and `render` finds where it stands.',
                ))
        elif audit.get("detected", 0) > 0:
            rows.append(_row(
                "eyes", out_id, int(audit.get("outside_frames", 0)) == 0,
                {"outside_frames": audit["outside_frames"], "min": audit["min_eye_ratio"], "max": audit["max_eye_ratio"]},
                f"0 frames outside {band[0]:.2f}-{band[1]:.2f}" + (" (card-relative on card spans)" if is_card else ""),
                "Reframe presenter shots using safe vertical crop so eyes stay inside 28-37% height.",
            ))

    # 6. Stage integrity check: split-band empty gaps, missing visual sources, or all-dark stage
    diag = (timeline_doc or {}).get("diagnostics") or {}
    empty_gaps = list(diag.get("empty_stage_gaps") or [])
    missing_sources = list(diag.get("missing_visual_sources") or [])
    tracks_chk = (timeline_doc or {}).get("tracks") or {}
    beats_chk = tracks_chk.get("beats") or []
    has_html_or_scene = any(isinstance(b, dict) and (b.get("scene") or b.get("needs_html")) for b in beats_chk)
    has_pres_src = bool(presenter_cfg.get("source"))
    raw_dim_spans = list(measured.get("dim_spans") or [])
    dim_spans = (
        [s for s in raw_dim_spans if float(s.get("mean_luma") or 0.0) < dim_threshold]
        if dim_threshold < float(video_engine.DIM_LUMA) - 1e-6
        else raw_dim_spans
    )
    dim_total_s = sum(float(s.get("duration_s") or 0.0) for s in dim_spans)
    dark_total_s = dim_total_s + black_total
    all_dark_stage = duration_s >= 1.0 and dark_total_s >= duration_s * 0.90
    if all_dark_stage and somebody_is_seen:
        all_dark_stage = False
        warnings.append(f"{out_id} is dark from start to end, because the recording is. The person is there, so nothing fails: "
                        "ask whether the dim room is meant. Light on the face, or a brighter copy of the recording, changes it.")

    stage_issues: list[str] = []
    if empty_gaps:
        stage_issues.append(f"{len(empty_gaps)} empty-stage gap(s) > 1.0 s")
    if missing_sources and not has_html_or_scene and not has_pres_src:
        stage_issues.append(f"missing visual source(s): {', '.join(missing_sources)}")
    if all_dark_stage:
        stage_issues.append(f"entire film sits dark/under DIM_LUMA ({dark_total_s:.1f}s / {duration_s:.1f}s)")

    rows.append(_row(
        "stage", out_id, not stage_issues,
        0 if not stage_issues else "; ".join(stage_issues),
        "0 empty-stage gaps > 1.0 s, every visual sourced, non-dark picture",
        "Collect finished takes into the manifest with `generate`, fix empty split gaps, and rebuild with `render`.",
    ))

    # 7. File-size bloat check (catches accidental per-frame full-screen noise/grain)
    mb = round(file_bytes / 1_000_000, 2)
    mb_per_s = round(mb / max(duration_s, 1.0), 3)
    rows.append(_row(
        "filesize", out_id, mb_per_s <= MAX_MB_PER_SECOND,
        f"{mb} MB ({mb_per_s} MB/s)", f"<= {MAX_MB_PER_SECOND} MB/s",
        "Check for per-frame full-screen noise/grain or excessive bitrate and re-encode cleanly.",
    ))

    # Cut horizontal review strips across every cut: each join of the timeline, then each cut seen in
    # the picture that is no join, while there is room for its strip
    film_end = max(duration_s, 0.1)
    joins = [float(t) for t in (diag.get("cut_times") or []) if 0.0 < float(t) < film_end]
    seen = [float(t) for t in (measured.get("scene_cuts") or []) if 0.0 < float(t) < film_end
            and all(abs(float(t) - j) >= video_engine.CUT_MERGE_S for j in joins)]
    cut_times = sorted(joins + seen[:max(0, MAX_STRIPS - len(joins))])
    if cut_times:
        strip_dir = files.edit_folder(ws, run_id) / f"strips-{out_id}"
        try:
            strips = video_engine.cut_review_strips(path, cut_times, strip_dir)
        except Exception as exc:
            warnings.append(f"Could not cut review strips for {out_id}: {exc}")
        else:
            for strip in strips:
                rel = ws.rel(strip)
                written.append(rel)
                look.append({"what": f"cut transition strip ({strip.stem}) for {out_id}", "file": rel})

    # A near-dark span may be meant (a pass behind a dark column) or not: a person looks, and it never fails
    for span in dim_spans:
        look.append({"what": f"near-dark span {span['start_s']:.2f}-{span['end_s']:.2f} s of {out_id}: mean luma "
                             f"{span['mean_luma']:.0f} of 255, under {dim_threshold:.0f}; check that it is meant",
                     "file": ws.rel(path), **span})

    # Protect purposeful pauses. Give the person the time and the file to
    # inspect, without changing readiness or starting a replacement render.
    events = measured.get("motion_review") or []
    holds = sorted((e for e in events if e["kind"] == "hold"), key=lambda e: -e["duration_s"])
    slack = sorted((e for e in events if e["kind"] == "slack"), key=lambda e: -e["duration_s"])
    returns = [e for e in events if e["kind"] == "single_frame_return"]
    for event in sorted(holds[:3] + slack[:2] + returns[:3], key=lambda e: e["start_s"]):
        at = event["start_s"]
        if event["kind"] == "hold":
            what = (f"Nearly still from {at:.2f} to {event['end_s']:.2f} s in {out_id}. "
                    "Keep a useful reading pause. Otherwise trim the wait or continue the action.")
        elif event["kind"] == "slack":
            what = (f"Little moves from {at:.2f} to {event['end_s']:.2f} s in {out_id}: about {event['share']:.0%} of the film's "
                    "usual movement. Keep it when the viewer needs the calm. Otherwise shorten it, or bring the next action forward.")
        else:
            what = (f"{'A part of the picture jumps' if event.get('part') else 'One-frame change'} at {at:.3f} s in {out_id}. The previous picture returns. "
                    f"Check the frames on both sides for {'a word or an object that is where it should not be' if event.get('part') else 'a stray shot'} or a deliberate accent.")
        look.append({"what": what, "file": ws.rel(path), **event})

    tracks = (timeline_doc or {}).get("tracks") or {}
    end_card = tracks.get("end_card") or {}
    warnings += words_out_of_reach_warnings(out_id, path, timeline_doc)
    warnings += speaking_eyes_warnings(ws, run_id, out_id, path, timeline_doc)
    if (question := takes_question(ws, run_id, out_id, timeline_doc)):
        look.append({"what": question, "file": ws.rel(path)})
    two_voices, whose = voices.film(ws, run_id, out_id, timeline_doc)   # one speaker, one voice
    warnings += two_voices
    look += [{"what": question, "file": ws.rel(path)} for question in whose]
    warnings += caption_cut_warnings(out_id, tracks.get("captions") or [], sorted(joins + seen), duration_s,
                                     float(end_card["start"]) if end_card.get("enabled") else None)
    # warn when light-mode caption scrims darken the source band beyond threshold
    cap_luma = measured.get("caption_luma")
    if isinstance(cap_luma, dict):
        src_l = cap_luma.get("source_luma") if cap_luma.get("source_luma") is not None else cap_luma.get("source")
        ren_l = cap_luma.get("rendered_luma") if cap_luma.get("rendered_luma") is not None else cap_luma.get("rendered")
        if src_l is not None and ren_l is not None:
            luma_chk = video_engine.measure_caption_luma_drop(float(src_l), float(ren_l))
            if not luma_chk.get("ok") and luma_chk.get("warning"):
                warnings.append(f"{out_id}: {luma_chk['warning']}")
    # warn when a minimal_overlay end card overlaps detected closing-shot faces
    if end_card.get("enabled") and str(end_card.get("mode") or "") == "minimal_overlay":
        face_boxes = end_card.get("face_boxes") or measured.get("end_card_face_boxes") or []
        if face_boxes:
            canvas_w = width or int(((timeline_doc or {}).get("canvas") or {}).get("width") or 1080)
            canvas_h = height or int(((timeline_doc or {}).get("canvas") or {}).get("height") or 1920)
            sol = video_engine.solve_end_card_placement(
                face_boxes, canvas_h, requested=str(end_card.get("placement") or "auto"),
            )
            ec_rect = (0.0, float(sol["y_top"]), float(canvas_w), float(max(1, sol["y_bottom"] - sol["y_top"])))
            ov = video_engine.check_end_card_face_overlap(ec_rect, face_boxes)
            if not ov.get("ok") and ov.get("warning"):
                warnings.append(f"{out_id}: {ov['warning']}")
    warnings += lint_timeline_craft(ws, out_id, timeline_doc, drawn_on_purpose=drawn_on_purpose)
    # Warn on severely short source video clips that could not be auto-retimed cleanly
    for vis in tracks.get("visuals") or ():
        if not isinstance(vis, dict):
            continue
        sf = vis.get("shortfall_s")
        if isinstance(sf, (int, float)) and not isinstance(sf, bool) and float(sf) > 0.25:
            avail_s = float(vis.get("source_avail_s") or 0.0)
            slot_s = float(vis.get("duration_s") or (float(vis.get("end") or 0.0) - float(vis.get("start") or 0.0)))
            warnings.append(
                f"Visual `{vis.get('id') or 'clip'}` in {out_id} has only {avail_s:.2f} s of source video "
                f"for a {slot_s:.2f} s slot (short by {float(sf):.2f} s; freezes on last frame). "
                f"Trim its segment to `duration_s: {avail_s:.2f}` or regenerate the clip."
            )
    # Warn when <720p generated video clips were stretched onto a >=1080p delivery canvas
    if min(width, height) >= 1080:
        try:
            manifest_rows = (files.manifest(ws, run_id) or {}).get("rows") or []
        except Exception:
            manifest_rows = []
        vis_sources = {
            str(v.get("source") or "") for v in (tracks.get("visuals") or ())
            if isinstance(v, dict) and v.get("kind") == "video" and v.get("source")
        }
        vis_ids = {
            str(v.get("id") or "") for v in (tracks.get("visuals") or ())
            if isinstance(v, dict) and v.get("kind") == "video" and v.get("id")
        }
        for mrow in manifest_rows:
            if not isinstance(mrow, dict) or mrow.get("job") != "video":
                continue
            mw, mh = int(mrow.get("width") or 0), int(mrow.get("height") or 0)
            if mw <= 0 or mh <= 0 or min(mw, mh) >= 720:
                continue
            mfile = str(mrow.get("file") or "")
            mitem = str(mrow.get("item") or "")
            if vis_sources and not (
                mitem in vis_ids
                or any(mfile and (s == mfile or s.endswith(f"/{mfile}") or Path(s).name == Path(mfile).name) for s in vis_sources)
            ):
                continue
            scale = round(min(width, height) / min(mw, mh), 2)
            warnings.append(
                f"Source clip `{mitem or mrow.get('id')}` ({mw}x{mh}) was upscaled {scale:.2f}x onto "
                f"{width}x{height} in {out_id}, causing soft picture/text. Promote the clip to `720p` or `1080p`."
            )
    for warn in diag.get("shape_hold_warnings") or []:
        warnings.append(str(warn.get("message") or warn) if isinstance(warn, dict) else str(warn))
    for warn in diag.get("aspect_warnings") or []:
        warnings.append(str(warn))

    return rows, look, list(dict.fromkeys(warnings)), written


def caption_cut_warnings(out_id: str, captions: list[dict], cuts: list[float], film_s: float,
                         end_frame_s: float | None = None) -> list[str]:
    """A warning for each caption that runs across a cut of the film, or starts or ends within
    `CAPTION_CLEAR_S` of one, with a window for it inside one shot that it touches.
    Words that stay on through a cut read as a mistake, and a caption timed to the planned shots
    misses the cuts that a model made inside a take. A window ends `CAPTION_CLEAR_S` before the end
    frame (`end_frame_s`), and the film's own start and end need no clearance."""
    limit = end_frame_s if end_frame_s is not None and 0.0 < end_frame_s < film_s else film_s
    edges = [0.0, *sorted(c for c in cuts if 0.0 < c < limit), limit]
    said = []
    for n, cap in enumerate(captions, 1):
        start, end = float(cap.get("start") or 0.0), float(cap.get("end") or 0.0)
        near = [c for c in cuts if round(start - CAPTION_CLEAR_S, 3) < round(c, 3) < round(end + CAPTION_CLEAR_S, 3)]
        if end <= start or not near:
            continue
        meets = " and ".join(
            f"runs across the cut at {c:.2f} s" if start < c < end
            else f"ends {c - end:.2f} s before the cut at {c:.2f} s" if c >= end
            else f"starts {start - c:.2f} s after the cut at {c:.2f} s"
            for c in near)
        said.append(f"Caption {n} \"{cap.get('text', '')}\" ({start:.2f}-{end:.2f} s) of {out_id} {meets}. A caption "
                    f"stays inside one shot, at least {CAPTION_CLEAR_S} s from its cuts: {_window(start, end, edges, film_s)}.")
    return said


def words_out_of_reach_warnings(out_id: str, path: Path, timeline_doc: dict | None) -> list[str]:
    """Captions that a phone does not show well: outside of the size's safe box, where the channel's own
    interface lies over them, or with no box of their own over a picture as bright as they are."""
    doc = timeline_doc or {}
    captions = [cap for cap in ((doc.get("tracks") or {}).get("captions") or ()) if isinstance(cap, dict)]
    safe = (doc.get("canvas") or {}).get("safe") or doc.get("safe")
    placed = [(cap, cap["position"]) for cap in captions if isinstance(cap.get("position"), dict)
              and isinstance(cap["position"].get("y"), (int, float))]
    if not placed or not isinstance(safe, list) or len(safe) != 4:
        return []
    found = []
    half = lambda cap: float(cap.get("font_px") or MIN_FONT_PX) * 0.6   # noqa: E731
    out = [cap for cap, pos in placed if pos["y"] - half(cap) < safe[1] - 1 or pos["y"] + half(cap) > safe[3] + 1]
    if out:
        found.append(f"{len(out)} caption(s) of {out_id} stand outside of the safe box ({safe[1]}-{safe[3]} px of the height), first at "
                     f"{float(out[0]['start']):.2f} s: the channel's own interface covers them on a phone. Remove "
                     "`captions.center_y` or `edit.seam`, or move it inside.")
    bare = [(cap, pos) for cap, pos in placed if str(cap.get("ground") or "box") == "none"]
    if not bare:
        return found
    light = str(doc.get("surface") or "dark").strip().lower() == "light"   # the words are the ink there, else near white
    boxes = [{"at_s": (float(cap["start"]) + float(cap["end"])) / 2,
              "box": [safe[0], pos["y"] - half(cap), safe[2], pos["y"] + half(cap)]} for cap, pos in bare]
    try:
        grounds = video_measure.measure_ground_behind_words(path, boxes)
    except Exception:   # a film that OpenCV cannot read has its own failing rows
        return found
    words = 0.01 if light else 0.90
    lost = [(box["at_s"], contrast) for box, ground in zip(boxes, grounds) if ground is not None
            and (contrast := (max(words, ground) + 0.05) / (min(words, ground) + 0.05)) < MIN_CAPTION_CONTRAST]
    if lost:
        times = ", ".join(f"{at:.1f}" for at, _ in lost[:6])
        found.append(f"{len(lost)} of {len(bare)} captions of {out_id} are hard to read over the picture (contrast "
                     f"{min(contrast for _, contrast in lost):.1f}:1, and {MIN_CAPTION_CONTRAST:.0f}:1 is the least), at {times} s. "
                     "Set `edit.caption_ground` to `outline`, or to `box`.")
    return found


def _generated(ws: Workspace, run_id: str, timeline_doc: dict | None) -> list[tuple[dict, dict]]:
    """The generated clips that a film shows: each with its item of the plan and its place in the film."""
    try:
        items = {item["id"]: item for item in files.plan(ws, run_id).get("items") or () if item.get("job") == "video"}
        rows = [row for row in files.manifest(ws, run_id)["rows"] if row.get("item") in items and row.get("file")]
    except Exception:   # a film with no plan of its own, such as a chapter that is measured alone
        return []
    visuals = [v for v in ((timeline_doc or {}).get("tracks") or {}).get("visuals") or () if isinstance(v, dict) and v.get("source")]
    return [(items[row["item"]], v) for v in visuals for row in rows if str(v["source"]).endswith(f"/{row['file']}")]


def speaking_eyes_warnings(ws: Workspace, run_id: str, out_id: str, path: Path, timeline_doc: dict | None) -> list[str]:
    """Where the eyes sit while somebody in a filmed clip speaks to the viewer. A Presenter Take has a row of
    its own (`eyes`) that can fail; a clip can cut to a hand or an eye in the middle of a line, so here
    the usual height counts, and it is a warning."""
    spans = sorted((float(v["start"]), float(v["end"])) for item, v in _generated(ws, run_id, timeline_doc)
                   if (item.get("says") or item.get("audio_mode") == "speech") and item.get("to_camera") is not False)
    if not spans or not face.available():
        return []
    modes, at = [], 0.0
    for start, end in spans:
        modes += [{"start": at, "end": start, "mode": "off"}] if start > at else []
        modes.append({"start": start, "end": end, "mode": "full"})
        at = max(at, end)
    try:
        audit = face.audit_video_eyes(path, framing_spans=[*modes, {"start": at, "end": 1e9, "mode": "off"}])
    except Exception:
        return []
    ratios = sorted(float(r) for r in audit.get("eye_ratios") or ())
    if len(ratios) < 3:
        return []
    usual, (low, high) = ratios[len(ratios) // 2], face.EYE_BAND
    if low - 0.01 <= usual <= high + 0.01:
        return []
    return [f"The speaker's eyes in {out_id} usually sit at {usual:.0%} of the height, and {low:.0%} to {high:.0%} reads best "
            f"beside captions. Move the picture with `framing` on those `edit.visuals`, or film the next take with the head "
            f"{'higher' if usual > high else 'lower'} in the frame."]


def takes_question(ws: Workspace, run_id: str, out_id: str, timeline_doc: dict | None) -> str | None:
    """What only somebody who looks can say of generated clips. No row measures it, so it is asked."""
    takes = {item["id"] for item, _ in _generated(ws, run_id, timeline_doc)}
    if not takes:
        return None
    between = "Between the takes, are the room, the light, the skin, the clothes and each object the same? " if len(takes) > 1 else ""
    return (f"Look at the strips of {out_id} and answer each, because no measured row can: {between}Does every label and logo read "
            "as on the real product, letter by letter? Does anything move with no hand or cause? Name each fault with its "
            "second to the person, also when all rows hold.")


def _window(start: float, end: float, edges: list[float], film_s: float) -> str:
    """Where a caption goes: in the shots that it touches, the window nearest to it that holds it
    whole, else the longest one."""
    length, best = end - start, None
    for a, b in zip(edges, edges[1:]):
        lo, hi = a + CAPTION_CLEAR_S if a > 0.0 else a, b - CAPTION_CLEAR_S if b < film_s else b
        room = min(length, hi - lo)
        if a >= end or b <= start or room <= 0.0:
            continue
        at = min(max(start, lo), hi - room)
        short = room < length - 1e-6
        rank = (short, -room if short else 0.0, abs(at - start))
        if best is None or rank < best[0]:
            best = (rank, at, at + room)
    if best is None:
        return "no shot that it touches is long enough for it; shorten it or move it to a longer shot"
    _, at, to = best
    shorter = f" ({length - (to - at):.2f} s shorter)" if to - at < length - 1e-6 else ""
    return f"move it to {at:.2f}-{to:.2f} s{shorter}"


def lint_timeline_craft(ws: Workspace, out_id: str, timeline_doc: dict | None, *,
                        drawn_on_purpose: bool = False) -> list[str]:
    """Declarative non-blocking craft warnings from standing quality rules:
    - 4-5 word headlines with a 1-word orphan line (rule 8c)
    - HTML scene beats with > 5 visible text nodes on an explainer screen (rule 8f)
    - HTML scene beats using timeline `fromTo(... immediateRender: false)` without `OpenClipsTimeline.set` / `gsap.set`
    """
    if not isinstance(timeline_doc, dict):
        return []
    tracks = timeline_doc.get("tracks") or {}
    warns: list[str] = []

    def _check_headline(label: str, raw: str | None) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return
        text = raw.replace("<br/>", "\n").replace("<br />", "\n").replace("<br>", "\n")
        words = [w for w in re.split(r"\s+", text.replace("*", "").strip()) if w]
        if len(words) not in (4, 5):
            return
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) >= 2 and any(len(ln.split()) == 1 for ln in lines):
            warns.append(
                f"Headline on {label} of {out_id} (\"{raw.strip()}\") leaves one orphan word alone on a line: "
                "split 4-5 word headlines across two balanced lines (rule 8c)."
            )

    for beat in tracks.get("beats") or ():
        if not isinstance(beat, dict):
            continue
        bid = str(beat.get("id") or "beat")
        _check_headline(f"beat `{bid}`", beat.get("headline") or (beat.get("vars") or {}).get("headline"))
        scene_rel = beat.get("scene")
        if isinstance(scene_rel, str) and scene_rel.strip():
            try:
                sp = ws.path(scene_rel.strip())
                raw_html = sp.read_text(encoding="utf-8") if sp.is_file() else ""
            except (OSError, ValueError):
                raw_html = ""
            if raw_html:
                if _TIMELINE_IMMEDIATE_FALSE_RE.search(raw_html) and not _TIMELINE_SET_RE.search(raw_html):
                    warns.append(
                        f"Scene `{bid}` ({scene_rel}) uses `fromTo` with `immediateRender: false` without `OpenClipsTimeline.set` (or `gsap.set`): "
                        "initialize starting states before the timeline to prevent 1-frame cut flashes."
                    )
                stripped = _SCRIPT_STYLE_RE.sub("", raw_html)
                peak_texts = _scene_peak_text_count(stripped)
                is_ui_scene = _is_ui_mockup_scene(stripped)
                text_limit = MAX_UI_SCENE_TEXT_ELEMENTS if is_ui_scene else MAX_SCENE_TEXT_ELEMENTS
                if peak_texts > text_limit:
                    kind_hint = (
                        "keep each interactive UI screen focused on one clear action flow (<= 14 text elements per panel)"
                        if is_ui_scene
                        else "keep each explainer screen to one focal element + at most one supporting line and source (rule 8f)"
                    )
                    warns.append(
                        f"Scene `{bid}` ({scene_rel}) shows {peak_texts} text elements (> {text_limit}): {kind_hint}."
                    )

    end_card = tracks.get("end_card") or {}
    if end_card.get("enabled"):
        _check_headline("end_card", end_card.get("headline"))
    sg = seam_gate.lint_timeline_seams(
        timeline_doc, ws=ws,
        placeholder_widgets=data.placeholder_video_widgets(),   # said on every render until real media replaces it
        allow_illustration=drawn_on_purpose,
    )
    for sg_issue in sg.get("issues") or ():
        if sg_issue["code"] == "taste_text_count":
            continue   # this check counts the same text elements above, with the same limits: said once
        warns.append(f"[{sg_issue['code']}] {sg_issue['message']} {sg_issue['fix']}")
    return warns


def episode_verify_context(ep_doc: dict, ws: Workspace | None = None) -> tuple[dict, list[str]]:
    """Synthesize a unified verification timeline context from a compiled `episode.json`.

    Aggregates cuts, stage diagnostics, and chapter-offset presenter `framing` spans across ALL
    chapters (including full-frame presenter chapters and non-presenter `off` chapters) so
    `measure_output` audits eye-band framing cleanly on every presenter span in the episode.
    """
    ch_list = ep_doc.get("chapters") or []
    cut_times: set[float] = set()
    empty_gaps: list[dict] = []
    shape_warns: list = []
    aspect_warns: list[str] = []

    base_presenter: dict = {}
    fallback_presenter: dict = {}
    any_card = False
    any_full_presenter = False
    episode_framing: list[dict] = []
    filmed: list[list[float]] = []

    for ch in ch_list:
        if not isinstance(ch, dict):
            continue
        offset = float(ch.get("start_s") or 0.0)
        if offset > 0.0:
            cut_times.add(round(offset, 3))
        ch_tl = ch.get("timeline") if isinstance(ch.get("timeline"), dict) else {}
        dur = float(ch.get("duration_s") or ch_tl.get("duration_s") or 0.0)
        filmed += filmed_spans({"duration_s": dur, **ch_tl}, offset)
        diag = ch_tl.get("diagnostics") or {}
        for t in diag.get("cut_times") or []:
            cut_times.add(round(offset + float(t), 3))
        for gap in diag.get("empty_stage_gaps") or []:
            empty_gaps.append({**gap, "chapter": ch.get("id")})
        shape_warns.extend(diag.get("shape_hold_warnings") or [])
        aspect_warns.extend(diag.get("aspect_warnings") or [])

        ch_pres = ch_tl.get("presenter") if isinstance(ch_tl.get("presenter"), dict) else {}
        if ch_pres and not fallback_presenter:
            fallback_presenter = dict(ch_pres)
        ch_layout = str(ch_pres.get("layout") or "").strip().lower()
        ch_visuals = (ch_tl.get("tracks") or {}).get("visuals") or ()
        ch_pres_visuals = [
            v for v in ch_visuals
            if isinstance(v, dict) and str(v.get("kind") or "").strip().lower() == "presenter" and v.get("source")
        ]
        ch_has_pres = (
            bool(ch_pres.get("source"))
            or (ch_pres.get("mode") in ("real_person", "virtual_figure") and ch_layout != "none")
            or bool(ch_pres_visuals)
        )
        if ch_has_pres:
            if not base_presenter:
                base_presenter = dict(ch_pres)
                if not base_presenter.get("source") and ch_pres_visuals:
                    base_presenter["source"] = ch_pres_visuals[0]["source"]
            elif not base_presenter.get("source") and ch_pres.get("source"):
                base_presenter["source"] = ch_pres["source"]
            if ch_layout == "avatar-right":
                any_card = True
            raw_framing = ch_pres.get("framing")
            if isinstance(raw_framing, list) and raw_framing:
                for span in raw_framing:
                    if not isinstance(span, dict) or not span.get("presenter"):
                        continue
                    s0 = round(offset + float(span.get("start") or 0.0), 3)
                    s1 = round(offset + float(span.get("end") or 0.0), 3)
                    if s1 > s0:
                        episode_framing.append({"start": s0, "end": s1, "presenter": span["presenter"]})
                        if span["presenter"] == "full":
                            any_full_presenter = True
            elif ch_layout != "avatar-right" and dur > 0.0:
                any_full_presenter = True
                episode_framing.append({"start": round(offset, 3), "end": round(offset + dur, 3), "presenter": "full"})
            elif ch_pres_visuals and dur > 0.0:
                for vis in ch_pres_visuals:
                    vf = vis.get("framing")
                    v_shape = str(vf.get("shape") if isinstance(vf, dict) else (vf or "full")).strip().lower()
                    if v_shape == "full":
                        v_start = float(vis.get("start") or 0.0)
                        v_end = float(vis["end"]) if "end" in vis else v_start + float(vis.get("duration_s") or 0.0)
                        v0, v1 = round(offset + v_start, 3), round(offset + v_end, 3)
                        if v1 > v0:
                            any_full_presenter = True
                            episode_framing.append({"start": v0, "end": v1, "presenter": "full"})
        elif dur > 0.0:
            episode_framing.append({"start": round(offset, 3), "end": round(offset + dur, 3), "presenter": "off"})

    unified_presenter = dict(base_presenter or fallback_presenter)
    if unified_presenter:
        if any_card:
            unified_presenter["layout"] = "avatar-right"
        elif any_full_presenter and str(unified_presenter.get("layout") or "").strip().lower() in ("", "none"):
            unified_presenter["layout"] = "full"
        has_any_pres = bool(unified_presenter.get("source")) or unified_presenter.get("mode") in ("real_person", "virtual_figure")
        if has_any_pres and episode_framing:
            unified_presenter["framing"] = sorted(episode_framing, key=lambda s: (s["start"], s["end"]))
        else:
            unified_presenter.pop("framing", None)

    audio = ep_doc.get("audio") if isinstance(ep_doc.get("audio"), dict) else {}
    voiced = bool(audio.get("voice_file") or audio.get("speech_file"))
    extra_warnings = [
        *list((ep_doc.get("pacing_audit") or {}).get("warnings") or ()),
        *list((ep_doc.get("timestamps") or {}).get("warnings") or ()),
        *(f"[{issue['code']}] {issue['message']} {issue['fix']}" for issue in seam_gate.chapter_reading_issues(ch_list, ws=ws, voiced=voiced)),
    ]
    ctx = {
        "duration_s": float(ep_doc.get("total_duration_s") or 0.0),
        "tracks": {"audio": {"target_lufs": float(ep_doc.get("master_lufs") or -14.0)}},
        "presenter": unified_presenter,
        "filmed": filmed,
        "chapters": [{"start_s": float(ch.get("start_s") or 0.0), "timeline": ch["timeline"]} for ch in ch_list
                     if isinstance(ch, dict) and isinstance(ch.get("timeline"), dict)],
        "shared_voice": bool(audio.get("shared_bed") and audio.get("voice_file")),
        "diagnostics": {
            "cut_times": sorted(cut_times),
            "empty_stage_gaps": empty_gaps,
            "shape_hold_warnings": shape_warns,
            "aspect_warnings": list(dict.fromkeys(aspect_warns)),
        },
    }
    return ctx, extra_warnings


def verify_episode(
    ws: Workspace,
    run_id: str,
    record: dict,
    episode_doc: dict,
) -> tuple[list[dict], list[dict], list[str], list[str]]:
    """Measure one rendered multi-chapter episode video, including full-frame presenter eye-band audit."""
    ctx, ep_warns = episode_verify_context(episode_doc, ws)
    rows, look, warns, written = measure_output(ws, run_id, record, timeline_doc=ctx)
    return rows, look, list(dict.fromkeys([*ep_warns, *warns])), written


def measure_reference_parity(
    ws: Workspace,
    run_id: str,
    record: dict,
    *,
    ref_mp4: Path,
    blueprint: dict | None = None,
) -> tuple[dict | None, list[dict], list[str], list[str]]:
    """Compare a finished film with the Board's local Reference clip at `$0`, and put both beside each other in `edit/`.

    Nothing here fails a film, since a remake differs on purpose: missed cuts and empty moments are said with their second.
    """
    scope = f"runs/{run_id}"
    out_id = str(record.get("id") or "video")
    draft_path = ws.path(scope, record["file"])
    if not draft_path.is_file() or not Path(ref_mp4).is_file():
        return None, [], [], []

    bp = blueprint if isinstance(blueprint, dict) else {}
    clone_mode = str(bp.get("clone_mode") or (bp.get("blueprint") or {}).get("clone_mode") or "").strip()
    drawn = clone_mode == "motion_graphics_clone"   # in filmed shots a plain wall reads as something that is missing
    sbs_dest = files.edit_folder(ws, run_id) / f"sbs-{out_id}-vs-ref.mp4"

    try:
        parity = video_measure.compare_videos_parity(
            draft_path,
            Path(ref_mp4),
            sbs_out=sbs_dest,
            sheet_dir=files.edit_folder(ws, run_id) / f"beside-{out_id}" if drawn else None,
        )
    except Exception:
        return None, [], [], []

    # Skip empty/synthetic mock files that contain zero decodable frames
    ep = parity.get("energy_parity") or {}
    cp = parity.get("cuts_parity") or {}
    if float(ep.get("ref_mean_energy") or 0.0) == 0.0 and float(ep.get("draft_mean_energy") or 0.0) == 0.0 and int(cp.get("ref_cuts") or 0) == 0 and int(cp.get("draft_cuts") or 0) == 0:
        if not sbs_dest.is_file():
            return None, [], [], []

    look: list[dict] = []
    written: list[str] = []
    warnings: list[str] = []

    if parity.get("sbs_file") and sbs_dest.is_file():
        rel_sbs = ws.rel(sbs_dest)
        written.append(rel_sbs)
        parity["sbs_file"] = rel_sbs
        look.append({
            "what": f"both films on one clock (example | {out_id})",
            "file": rel_sbs,
        })
    for name, what in (("sheet", f"the moments in which {out_id} is least like the example, beside each other"),
                       ("movement_sheet", f"where {out_id} moves otherwise than the example, with the speed of both below")):
        if parity.get(name):
            parity[name] = ws.rel(Path(parity[name]))
            written.append(parity[name])
            look.append({"what": what, "file": parity[name]})

    warnings += [f"{out_id} beside its example: {note}" for note in video_measure.parity_notes(parity)]
    return parity, look, warnings, written
