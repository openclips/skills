"""Level-0 video and multi-chapter episode rendering worker helpers.

Shared cleanly by `core/draw.py` (background async worker path) and `core/render_ops.py`
(synchronous offline stub-host compatibility path and fast cache check) with zero circular imports.

The async worker entrypoint (`draw_video`) holds the run's lease only briefly at start (to record
finished jobs and snapshot plan/rows) and briefly at end (to atomically move staged MP4s into
`out/` and save `run.json`). Heavy work (audio mixdown, trims, tight-cut, video engine
rendering, chapter concatenation) runs completely outside the run lease so concurrent `context`,
`plan`, and polling `render` calls never block or hit the 29 s MCP timeout.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from adapters import audio as audio_adapter, footage, video_engine
from core import accounts, chapters, data, files, frames, keep, lengths, media, outputs, plans, presenter, recording, runs, timeline, workspace
from core.answer import Refused, fault
from core.workspace import Workspace


def is_episode(plan: dict) -> bool:
    """Return True when a video plan declares multi-chapter episode assembly."""
    edit_block = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    return bool(edit_block.get("chapters") or plan.get("chapters"))


def _rows_of(ws: Workspace, run: dict, plan: dict, checked: dict) -> dict:
    """The current manifest row of each item of a run whose plan passed its check."""
    return runs.current_rows(runs.stand(ws, run, plan, checked)["items"], files.manifest(ws, run["id"])["rows"])


def _said_otherwise(ws: Workspace, run_id: str, plan: dict, rows: dict) -> list[str]:
    return [one["message"] for one in plans.speech_warnings(ws, run_id, plan, rows)]


_resolve_ws_file = files.there


def _resolve_native_visuals(ws: Workspace, visuals: list[dict] | None) -> list[dict]:
    """Resolve non-muted video visuals inside `ws` for native clip audio extraction."""
    resolved: list[dict] = []
    for vis in visuals or ():
        if not isinstance(vis, dict):
            continue
        kind = str(vis.get("kind") or "video").strip().lower()
        if kind in ("image", "still"):
            continue
        if vis.get("audio_mute"):
            continue
        src = _resolve_ws_file(ws, vis.get("source"))
        if src is None:
            continue
        resolved.append({**vis, "source": str(src)})
    return resolved


def _words_of_chapters(chapters: list[dict], built: dict) -> dict | None:
    """What was read of each chapter's page, on the clock of the episode. None when no page was read."""
    read = [(ch, (built.get(ch["id"]) or {}).get("words")) for ch in chapters]
    if not any(words for _, words in read):
        return None
    unread = [f"chapter `{ch['id']}`: {words['unread'] if words else 'it was drawn before its words were read'}"
              for ch, words in read if not words or words.get("unread")]
    return {"faults": [{**f, "at_s": round(float(ch.get("start_s") or 0.0) + f["at_s"], 2)}
                       for ch, words in read if words for f in words.get("faults") or ()],
            **({"unread": "; ".join(unread[:3])} if unread else {})}


def _prepare_audio_mix(
    ws: Workspace,
    run_id: str,
    label: str,
    audio_track: dict,
    *,
    duration_s: float,
    work_dir: Path,
    visuals: list[dict] | None = None,
) -> tuple[str | None, dict | None, list[str]]:
    """Master voice + native clip audio + ducked music + SFX into a `-14 LUFS` WAV whenever real audio stems exist."""
    if not isinstance(audio_track, dict):
        return None, None, []
    mix_warns: list[str] = []
    raw_mix = audio_track.get("mix_file")
    existing_mix = _resolve_ws_file(ws, raw_mix)
    if existing_mix is not None:
        return ws.rel(existing_mix), {"file": ws.rel(existing_mix), "reused": True}, []
    if isinstance(raw_mix, str) and raw_mix.strip():
        mix_warns.append(
            f"Configured `edit.audio.mix_file` (`{raw_mix.strip()}`) was not found inside the workspace; "
            "falling back to stems."
        )

    raw_voice = audio_track.get("voice_file")
    voice_path = _resolve_ws_file(ws, raw_voice)
    if isinstance(raw_voice, str) and raw_voice.strip() and voice_path is None:
        mix_warns.append(
            f"Configured `edit.audio.voice_file` (`{raw_voice.strip()}`) was not found inside the workspace "
            "and was omitted from the audio mix. Put the file inside the account or run folder and check its relative path."
        )
    raw_music = audio_track.get("music_file")
    music_path = _resolve_ws_file(ws, raw_music)
    if isinstance(raw_music, str) and raw_music.strip() and music_path is None:
        mix_warns.append(
            f"Configured `edit.audio.music_file` (`{raw_music.strip()}`) was not found inside the workspace "
            "and was omitted from the audio mix."
        )
    music_cues: list[dict] = []
    for cue in audio_track.get("music_cues") or ():
        if isinstance(cue, dict) and cue.get("file"):
            p = _resolve_ws_file(ws, cue["file"])
            if p is not None:
                music_cues.append({**cue, "file": str(p)})
    raw_auto = audio_track.get("mix_automation")
    mix_automation = [w for w in raw_auto if isinstance(w, dict)] if isinstance(raw_auto, list) else []

    sfx_paths: list[tuple] = []
    for entry in audio_track.get("sfx") or ():
        if not isinstance(entry, dict):
            continue
        p: Path | None = None
        if entry.get("kit_sound"):
            p = data.sound(str(entry["kit_sound"]))
        elif entry.get("file"):
            p = _resolve_ws_file(ws, entry["file"])
        elif entry.get("kind"):
            resolved = timeline.resolve_kit_sound(str(entry["kind"]))
            if resolved is not None:
                p = resolved[1]
        if p is not None and p.is_file():
            at_s = float(entry.get("at") or 0.0)
            gain_val = float(entry["gain_db"]) if entry.get("gain_db") is not None else None
            max_dur_s: float | None = None
            if entry.get("max_duration_s") is not None:
                max_dur_s = max(0.02, float(entry["max_duration_s"]))
            elif entry.get("duration_s") is not None:
                max_dur_s = max(0.02, float(entry["duration_s"]))
            elif entry.get("end_s") is not None:
                max_dur_s = max(0.02, float(entry["end_s"]) - at_s)
            fade_out_s = float(entry["fade_out_s"]) if entry.get("fade_out_s") is not None else None
            if entry.get("from_s"):
                sfx_paths.append((p, at_s, gain_val, max_dur_s, fade_out_s, float(entry["from_s"])))
            elif max_dur_s is not None or fade_out_s is not None:
                sfx_paths.append((p, at_s, gain_val, max_dur_s, fade_out_s))
            elif gain_val is not None:
                sfx_paths.append((p, at_s, gain_val))
            else:
                sfx_paths.append((p, at_s))

    raw_native = audio_track.get("native_audio")
    native_cfg = raw_native if isinstance(raw_native, dict) else {}
    native_enabled = bool(native_cfg.get("enabled"))
    native_visuals = _resolve_native_visuals(ws, visuals) if native_enabled else []

    if voice_path is None and music_path is None and not music_cues and not sfx_paths and not native_visuals:
        return None, None, mix_warns

    mix_wav = files.edit_folder(ws, run_id) / f"mix-{label}.wav"
    mix_wav.parent.mkdir(parents=True, exist_ok=True)
    extra_kw: dict = {}
    if native_enabled and native_visuals:
        extra_kw["native_visuals"] = native_visuals
        extra_kw["native_audio"] = native_cfg
    if music_cues:
        extra_kw["music_cues"] = music_cues
    if mix_automation:
        extra_kw["mix_automation"] = mix_automation
    if audio_track.get("music_waits"):
        extra_kw["music_waits"] = [(float(at), float(by)) for at, by in audio_track["music_waits"]]
    if audio_track.get("music_more_s"):
        extra_kw["music_more_s"] = float(audio_track["music_more_s"])
    if audio_track.get("lra") is not None:
        extra_kw["lra"] = float(audio_track["lra"])
    if audio_track.get("linear_master"):
        extra_kw["linear_master"] = True
    audio_scratch = work_dir / "audio"
    try:
        result = audio_adapter.build_mixdown(
            mix_wav,
            voice_path=voice_path,
            music_path=music_path,
            sfx_paths=sfx_paths,
            duration_s=duration_s,
            target_lufs=float(audio_track.get("target_lufs", audio_adapter.DEFAULT_TARGET_LUFS)),
            duck_db=float(audio_track.get("music_duck_db", audio_track.get("duck_db", audio_adapter.DEFAULT_DUCK_DB))),
            hook_end_s=float(audio_track["hook_end_s"]) if audio_track.get("hook_end_s") is not None else None,
            align_drop=bool(audio_track.get("align_drop", True)),
            clean_voice=bool(audio_track.get("clean_voice", True)),
            work_dir=audio_scratch,
            music_in_s=float(audio_track.get("music_in_s") or 0.0),
            **extra_kw,
        )
    except audio_adapter.NoAudioStemsError:
        return None, None, mix_warns
    finally:
        shutil.rmtree(audio_scratch, ignore_errors=True)
    rel_mix = ws.rel(mix_wav)
    summary = {
        "file": rel_mix,
        "target_lufs": result["target_lufs"],
        "integrated_lufs": result["integrated_lufs"],
        "true_peak_db": result["true_peak_db"],
        "bed_below_voice_db": result["bed_below_voice_db"],
        "music_drop_s": result["music_drop_s"],
        "music_offset_s": result["music_offset_s"],
        "has_voice": result["has_voice"],
        "has_music": result["has_music"],
        "sfx_count": result["sfx_count"],
        **({"has_native": bool(result["has_native"])} if "has_native" in result else {}),
        **({"native_below_voice_db": result["native_below_voice_db"]} if result.get("native_below_voice_db") is not None else {}),
        **({"native_clips_mixed": int(result["native_clips_mixed"])} if "native_clips_mixed" in result else {}),
        **({"music_cues_mixed": int(result["music_cues_mixed"])} if "music_cues_mixed" in result else {}),
        **({"automation_windows_applied": int(result["automation_windows_applied"])} if "automation_windows_applied" in result else {}),
        **({"master_mode": str(result["master_mode"])} if result.get("master_mode") else {}),
        **({"master_lra": float(result["master_lra"])} if result.get("master_lra") is not None else {}),
        **({"applied_gain_db": float(result["applied_gain_db"])} if result.get("applied_gain_db") is not None else {}),
    }
    return rel_mix, summary, mix_warns


def _with_mix(tl: dict, mix_rel: str | None) -> dict:
    if not mix_rel:
        return tl
    tracks = dict(tl.get("tracks") or {})
    audio_tr = {**(tracks.get("audio") or {}), "mix_file": mix_rel}
    return {**tl, "tracks": {**tracks, "audio": audio_tr}}


def _strip_audio(tl: dict) -> dict:
    tracks = dict(tl.get("tracks") or {})
    audio_tr = {**(tracks.get("audio") or {}), "voice_file": None, "music_file": None, "music_cues": [], "mix_file": None}
    return {**tl, "tracks": {**tracks, "audio": audio_tr}}


def _chapter_cache_path(ws: Workspace, run_id: str, out_id: str) -> Path:
    return files.edit_folder(ws, run_id) / f"chapters-cache-{out_id}.json"


def _read_chapter_cache(ws: Workspace, run_id: str, out_id: str) -> dict:
    path = _chapter_cache_path(ws, run_id, out_id)
    if not path.is_file():
        return {}
    try:
        doc = ws.read_json(path)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _engine_matches(existing_engine: str | None, requested_engine: str = "auto") -> bool:
    """Whether a cached output's engine satisfies `requested_engine`.

    Explicit non-`auto` engine requests must match the cached engine exactly;
    `auto` accepts any valid cached engine.
    """
    req = str(requested_engine or "auto").strip().lower()
    if req == "auto":
        return True
    have = str(existing_engine or "").strip().lower()
    return have == req


def cached_result(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    checked: dict,
    *,
    requested_engine: str = "auto",
) -> dict | None:
    """Fast pure-Python cache check: return a finished build payload when every target size is
    already built on disk with matching digest, engine, and checksum, or None when rendering is needed."""
    sizes = list(plan.get("sizes") or ())
    if not sizes:
        return None
    kept = {record["id"]: record for record in run.get("video_outputs", ())}
    for size_name in sizes:
        out_id = outputs.video_id(size_name)
        existing = kept.get(out_id)
        out_path = files.out_folder(ws, run_id) / f"{out_id}.mp4"
        if (
            not existing
            or not _engine_matches(existing.get("engine"), requested_engine)
            or not out_path.is_file()
            or files.sha256(out_path) != existing["sha256"]
        ):
            return None
    edit_block = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    pres = edit_block.get("presenter") if isinstance(edit_block.get("presenter"), dict) else {}
    if pres.get("parts") or recording.episode_cuts(ws, plan):
        # Joining a presenter's parts or cutting their recording runs ffmpeg; defer to worker.
        return None

    rows = _rows_of(ws, run, plan, checked)
    acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
    warnings: list[str] = []
    new_records: list[dict] = []
    last_engine: dict = {}

    if is_episode(plan):
        chapters_cached: list[str] = []
        last_episode_rel = ""
        last_chapters_txt_rel = ""
        for size_name in sizes:
            size_rec = frames.video_size(size_name)
            if size_rec is None:
                return None
            out_id = outputs.video_id(size_name)
            existing = kept[out_id]
            try:
                ep = chapters.compile_episode(
                    ws, run_id, plan=plan, manifest_rows=rows, account=acct, size_record=size_rec,
                )
            except Refused:
                return None
            if existing.get("from") != ep["digest"]:
                return None
            for w in (ep.get("pacing_audit") or {}).get("warnings") or []:
                warnings.append(str(w))
            for w in (ep.get("timestamps") or {}).get("warnings") or []:
                warnings.append(str(w))
            for ch in ep["chapters"]:
                diag = (ch["timeline"].get("diagnostics") or {})
                for w in diag.get("aspect_warnings") or []:
                    warnings.append(str(w))
                for w in diag.get("shape_hold_warnings") or []:
                    warnings.append(str(w.get("message") or w) if isinstance(w, dict) else str(w))
            new_records.append(outputs.as_made(existing))
            chapters_cached.extend(ch["id"] for ch in ep["chapters"])
            last_engine = {
                "engine": existing["engine"], "version": existing["version"],
                "reason": existing["reason"], "fallback": existing["fallback"],
            }
            last_episode_rel = existing.get("episode") or ws.rel(chapters.episode_file(ws, run_id))
            last_chapters_txt_rel = existing.get("chapters_txt") or ws.rel(chapters.chapters_txt_file(ws, run_id))
        return {
            "built": [],
            "warnings": list(dict.fromkeys(warnings)),
            "files": [],
            "engine": last_engine,
            "video_outputs": new_records,
            "episode": last_episode_rel,
            "chapters_txt": last_chapters_txt_rel,
            "chapters_rendered": [],
            "chapters_cached": chapters_cached,
        }

    last_timeline_rel = ""
    for size_name in sizes:
        size_rec = frames.video_size(size_name)
        if size_rec is None:
            return None
        out_id = outputs.video_id(size_name)
        existing = kept[out_id]
        try:
            tl = timeline.compile_timeline(
                ws, run_id, plan=plan, manifest_rows=rows, account=acct, size_record=size_rec,
            )
            tl = chapters.apply_presenter_safe_framing(tl, rows, run_id=run_id)
        except Refused:
            return None
        if existing.get("from") != tl["digest"]:
            return None
        for w in (tl.get("diagnostics") or {}).get("aspect_warnings") or []:
            warnings.append(str(w))
        for w in (tl.get("diagnostics") or {}).get("shape_hold_warnings") or []:
            warnings.append(str(w.get("message") or w) if isinstance(w, dict) else str(w))
        new_records.append(outputs.as_made(existing))
        last_engine = {
            "engine": existing["engine"], "version": existing["version"],
            "reason": existing["reason"], "fallback": existing["fallback"],
        }
        last_timeline_rel = existing.get("timeline") or ws.rel(timeline.timeline_file(ws, run_id))
    return {
        "built": [],
        "warnings": list(dict.fromkeys(warnings)),
        "files": [],
        "engine": last_engine,
        "video_outputs": new_records,
        "timeline": last_timeline_rel,
    }


def _speech_words(ws: Workspace, rel: str | None) -> list[dict]:
    """The words of a transcript in the Workspace, or none when it cannot be read."""
    path = _resolve_ws_file(ws, rel)
    if path is None:
        return []
    try:
        doc = ws.read_json(path)
    except (OSError, ValueError):
        return []
    raw = doc.get("words") if isinstance(doc, dict) else doc
    return [w for w in (raw if isinstance(raw, list) else ()) if isinstance(w, dict) and (w.get("word") or w.get("text"))]


def _on_the_cuts(
    ws: Workspace, run_id: str, out_id: str, plan: dict, tl: dict, written: list[str], warnings: list[str],
) -> dict:
    """The compiled timeline with `edit.trims`, `tight_cut` and `edit.longer` done: what a film, a snapshot and a preview show."""
    diagnostics = tl.get("diagnostics") or {}
    warnings += [*(diagnostics.get("recording_warnings") or ()), *(diagnostics.get("speech_warnings") or ())]
    has_presenter = bool((tl.get("presenter") or {}).get("source"))
    voice = ((tl.get("tracks") or {}).get("audio") or {}).get("voice_file")
    before = tl
    whole = tl.pop("recording_uncut", None) if (tl := dict(tl)) else None
    if whole and (any((clip := _resolve_ws_file(ws, part["source"])) and footage.shown(clip).get("hdr") for part in whole)
                  or recording.room_for_captions(ws, tl, whole)):
        tl["recording"] = whole   # nothing to cut, but an HDR clip must become SDR, and a low face moves up
    if tl.get("recording"):
        tl = recording.cut_for_film(ws, run_id, out_id, plan, tl, written, warnings)
    audio_track = dict((tl.get("tracks") or {}).get("audio") or {})

    # A voice that is a track of its own is cut alone, and every other track moves with it.
    v_src = _resolve_ws_file(ws, voice) if voice and audio_track.get("voice_file") == voice else None
    if audio_track.get("tight_cut") and not has_presenter and v_src is not None:
        tight_wav = files.edit_folder(ws, run_id) / f"voice-tight-{out_id}.wav"
        try:
            made = audio_adapter.apply_tight_cuts(
                v_src,
                tight_wav,
                words=_speech_words(ws, audio_track.get("speech_file")) or None,
                fps=int((tl.get("canvas") or {}).get("fps") or 30),
                max_pause_s=float(audio_track.get("pause_max_s") or 0.25),
                keep_takes=audio_track.get("keep_takes") or (),
                retakes=not ws.rel(v_src).startswith("runs/"),   # a voice that a job made says every line once
            )
            warnings += recording.said_again_in_a_voice(made.get("retakes") or [], made["cuts"], made["original_s"])
            if tight_wav.is_file():
                audio_track["voice_file"] = ws.rel(tight_wav)
                if ws.rel(tight_wav) not in written:
                    written.append(ws.rel(tight_wav))
                if made.get("cuts") and made.get("removed_s", 0.0) > 0.05:
                    tl = timeline.remap_timeline_by_cuts(
                        tl,
                        made["cuts"],
                        trimmed_s=float(made.get("trimmed_s") or 0.0) or None,
                        original_s=float(made.get("original_s") or 0.0) or None,
                        audio_track=audio_track,
                    )
                    tl["tight_cuts"] = made["cuts"]
                else:
                    tl = {**tl, "tracks": {**tl["tracks"], "audio": audio_track}}
        except Exception as exc:
            warnings.append(f"tight_cut skipped on {out_id}: {exc}")
    if audio_track.get("tight_cut") and not tl.get("recording"):
        tl = recording.cut_clips(ws, run_id, out_id, tl, written, warnings)
    tl = _with_the_face_in_sight(ws, lengths.laid(ws, run_id, out_id, tl, written, warnings))
    if tl != before:
        timeline.save_timeline(ws, run_id, tl)
    return tl


def _with_the_face_in_sight(ws: Workspace, tl: dict) -> dict:
    """The recording cropped around the person's face. A wide clip in a tall film, in the split band or in the card
    of a wide film loses most of its width, and the person is seldom in the middle of it."""
    found: dict[str, list[float] | None] = {}

    def face(source: str | None) -> list[float] | None:
        if source not in found:
            path = _resolve_ws_file(ws, source)
            found[source] = footage.where_the_face_is(path) if path else None
        return found[source]

    who = dict(tl.get("presenter") or {})
    if who.get("filmed") and not who.get("matte") and (at := face(who.get("source"))):
        who["focus"] = at
    visuals = []
    for v in (tl.get("tracks") or {}).get("visuals") or ():
        look = v.get("framing") if isinstance(v.get("framing"), dict) else {"shape": v.get("framing") or "full"}
        placed = look.get("focus") or look.get("offset_px") or look.get("offset_x_px")
        if v.get("recording") and not placed and (at := face(v.get("source"))):
            v = {**v, "framing": {**look, "focus": at}}
        visuals.append(v)
    return {**tl, **({"presenter": who} if who else {}), "tracks": {**(tl.get("tracks") or {}), "visuals": visuals}}


def _drawing_notes(rendered: dict, name: str) -> list[str]:
    """What the engine said about how it drew a film, for the person who waits for it or looks at it."""
    notes = []
    if rendered.get("slowly"):
        notes.append(f"The engine could not draw {name} with several browsers at once and used one, which takes several times as long. "
                     f"It said: {rendered['slowly']}")
    if rendered.get("no_chip"):
        notes.append(f"The processor drew the 3D scene of {name}, which takes about three times as long: the browser may not use the graphics chip here. "
                     "A sandbox does that. Run this command outside the sandbox, when the person allows it.")
    if rendered.get("shader"):
        notes.append(f"A shader of {name} did not compile, so what it draws is missing from the picture: {rendered['shader']}")
    return notes


def _execute_video(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    rows: dict,
    acct: dict | None,
    *,
    requested_engine: str = "auto",
) -> dict:
    """Compile `timeline.json` and render one staged MP4 per uncached target size without holding the run lease."""
    scope = runs.scope(run_id)
    said = _said_otherwise(ws, run_id, plan, rows)
    plan, warnings, written = presenter.prepare(ws, run_id, plan, rows)
    warnings += said
    kept = {record["id"]: record for record in run.get("video_outputs", ())}
    built_ids: list[str] = []
    same_picture: list[str] = []
    new_records: list[dict] = []
    staged: list[tuple[Path, Path]] = []
    cleanup_dirs: list[Path] = []
    last_engine: dict = {}
    last_timeline_rel: str = ""

    for size_name in plan["sizes"]:
        size_rec = frames.video_size(size_name)
        if size_rec is None:
            raise Refused(fault("reference", "sizes", "a video size has a record", size_name,
                                "Check the plan with `plan` (`action: check`) using a known size."))
        out_id = outputs.video_id(size_name)
        tl = timeline.compile_timeline(
            ws, run_id, plan=plan, manifest_rows=rows, account=acct, size_record=size_rec,
        )
        tl = chapters.apply_presenter_safe_framing(tl, rows, run_id=run_id)
        tl_path = timeline.save_timeline(ws, run_id, tl)
        tl_rel = ws.rel(tl_path)
        if tl_rel not in written:
            written.append(tl_rel)
        last_timeline_rel = tl_rel

        for w in (tl.get("diagnostics") or {}).get("aspect_warnings") or []:
            warnings.append(str(w))
        for w in (tl.get("diagnostics") or {}).get("shape_hold_warnings") or []:
            warnings.append(str(w.get("message") or w) if isinstance(w, dict) else str(w))

        # never render an empty dark stage when visuals resolved to no source files.
        missing_vis = list((tl.get("diagnostics") or {}).get("missing_visual_sources") or ())
        tl_beats = (tl.get("tracks") or {}).get("beats") or ()
        has_html_or_scene_beats = any(isinstance(b, dict) and (b.get("scene") or b.get("needs_html")) for b in tl_beats)
        has_pres_src = bool((tl.get("presenter") or {}).get("source"))
        if missing_vis and not has_html_or_scene_beats and not has_pres_src:
            raise Refused(fault(
                "missing",
                "edit.visuals",
                "every visual segment resolves to an existing media file before rendering",
                missing_vis,
                "Call `generate` (and `job` `action: wait`) to collect finished takes into the run manifest "
                "before calling `render`.",
            ))

        existing = kept.get(out_id)
        out_path = files.out_folder(ws, run_id) / f"{out_id}.mp4"
        pre_cut_digest = tl["digest"]
        stands = bool(
            existing
            and _engine_matches(existing.get("engine"), requested_engine)
            and out_path.is_file()
            and files.sha256(out_path) == existing["sha256"]
        )
        if stands and existing.get("from") == pre_cut_digest:
            new_records.append(outputs.as_made(existing))
            last_engine = {"engine": existing["engine"], "version": existing["version"],
                           "reason": existing["reason"], "fallback": existing["fallback"]}
            continue

        work_dir = files.edit_folder(ws, run_id) / f"build-{out_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        stage_path = work_dir / f"{out_id}.staged.mp4"

        tl = _on_the_cuts(ws, run_id, out_id, plan, tl, written, warnings)
        audio_track = dict((tl.get("tracks") or {}).get("audio") or {})

        prep_written: list[str] = []
        prepped_tl = _prepare_retimed_visuals(ws, tl, size_rec, work_dir, prep_written, warnings=warnings)
        if prepped_tl is not tl:
            tl = prepped_tl
            timeline.save_timeline(ws, run_id, tl)

        mix_rel, audio_mix, mix_warns = _prepare_audio_mix(
            ws, run_id, out_id, audio_track,
            duration_s=float(tl["duration_s"]), work_dir=work_dir,
            visuals=(tl.get("tracks") or {}).get("visuals") or [],
        )
        warnings += mix_warns
        if mix_rel and mix_rel not in written:
            written.append(mix_rel)
        render_tl = _with_mix(tl, mix_rel)

        try:
            rendered = video_engine.render_timeline(
                {**render_tl, "_media_root": str(ws.root)}, work_dir, stage_path, requested_engine=requested_engine,
                **({"before": (out_path, existing["drawing"])} if stands and existing.get("drawing") else {}),
            )
        except video_engine.EngineError as err:
            stage_path.unlink(missing_ok=True)
            raise Refused(fault(
                "machine", "engine", "the video engine renders the compiled timeline",
                str(err), err.fix or "Check the engine install or choose the fallback renderer.",
            )) from None

        warnings += _drawing_notes(rendered, out_id)
        if tl["canvas"].get("motion_blur") and not rendered.get("motion_blur"):
            warnings.append(f"`edit.motion_blur` changed nothing on {out_id}: it blurs what the local engine draws, and footage "
                            "keeps the blur of its own camera. Remove it, or use it on a film with drawn scenes.")

        if rendered.get("same_picture"):
            same_picture.append(out_id)
            rendered = {**rendered, "words": existing.get("words")}     # the page is the same, and so are its words
        rel_file = out_path.relative_to(ws.path(scope)).as_posix()
        record = {
            "id": out_id,
            "size": size_name,
            "file": rel_file,
            "sha256": files.sha256(stage_path),
            "bytes": int(rendered.get("bytes") or stage_path.stat().st_size),
            "width": int(rendered.get("width") or size_rec["px"][0]),
            "height": int(rendered.get("height") or size_rec["px"][1]),
            "duration_s": float(rendered.get("duration_s") or tl["duration_s"]),
            "fps": float(rendered.get("fps") or tl["canvas"]["fps"]),
            "engine": str(rendered["engine"]),
            "version": str(rendered.get("version") or ""),
            "reason": str(rendered.get("reason") or ""),
            "fallback": bool(rendered.get("fallback", False)),
            "timeline": tl_rel,
            **({"audio_mix": audio_mix} if audio_mix else {}),
            **{key: rendered[key] for key in ("words", "drawing") if rendered.get(key)},
            "from": pre_cut_digest,
            "at": workspace.now(),
        }
        new_records.append(record)
        built_ids.append(out_id)
        staged.append((stage_path, out_path))
        cleanup_dirs.append(work_dir)
        last_engine = {
            "engine": record["engine"],
            "version": record["version"],
            "reason": record["reason"],
            "fallback": record["fallback"],
        }

    return {
        "is_episode": False,
        "built": built_ids,
        "warnings": list(dict.fromkeys(warnings)),
        "files": list(dict.fromkeys(written)),
        "engine": last_engine,
        "timeline": last_timeline_rel,
        "same_picture": same_picture,
        "video_outputs": new_records,
        "staged": staged,
        "cleanup_dirs": cleanup_dirs,
    }


def _execute_episode(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    rows: dict,
    acct: dict | None,
    *,
    requested_engine: str = "auto",
) -> dict:
    """Compile a multi-chapter episode, incrementally render only changed chapters, and join into staged MP4s."""
    scope = runs.scope(run_id)
    said = _said_otherwise(ws, run_id, plan, rows)
    plan, warnings, written = presenter.prepare(ws, run_id, plan, rows)
    warnings += said
    kept = {record["id"]: record for record in run.get("video_outputs", ())}
    built_ids: list[str] = []
    new_records: list[dict] = []
    staged: list[tuple[Path, Path]] = []
    chapters_rendered: list[str] = []
    chapters_cached: list[str] = []
    last_engine: dict = {}
    last_episode_rel: str = ""
    last_chapters_txt_rel: str = ""

    for size_name in plan["sizes"]:
        size_rec = frames.video_size(size_name)
        if size_rec is None:
            raise Refused(fault("reference", "sizes", "a video size has a record", size_name,
                                "Check the plan with `plan` (`action: check`) using a known size."))
        out_id = outputs.video_id(size_name)
        ep = chapters.compile_episode(
            ws, run_id, plan=plan, manifest_rows=rows, account=acct, size_record=size_rec,
        )
        ep_path, txt_path = chapters.save_episode(ws, run_id, ep)
        ep_rel, txt_rel = ws.rel(ep_path), ws.rel(txt_path)
        for rel in (ep_rel, txt_rel):
            if rel not in written:
                written.append(rel)
        last_episode_rel, last_chapters_txt_rel = ep_rel, txt_rel

        for w in (ep.get("pacing_audit") or {}).get("warnings") or []:
            warnings.append(str(w))
        for w in (ep.get("timestamps") or {}).get("warnings") or []:
            warnings.append(str(w))
        for ch in ep["chapters"]:
            diag = (ch["timeline"].get("diagnostics") or {})
            for w in diag.get("aspect_warnings") or []:
                warnings.append(str(w))
            for w in diag.get("shape_hold_warnings") or []:
                warnings.append(str(w.get("message") or w) if isinstance(w, dict) else str(w))

        existing = kept.get(out_id)
        out_path = files.out_folder(ws, run_id) / f"{out_id}.mp4"
        if (
            existing
            and _engine_matches(existing.get("engine"), requested_engine)
            and existing.get("from") == ep["digest"]
            and out_path.is_file()
            and files.sha256(out_path) == existing["sha256"]
        ):
            new_records.append(outputs.as_made(existing))
            chapters_cached.extend(ch["id"] for ch in ep["chapters"])
            last_engine = {
                "engine": existing["engine"], "version": existing["version"],
                "reason": existing["reason"], "fallback": existing["fallback"],
            }
            continue

        work_dir = files.edit_folder(ws, run_id) / f"build-{out_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        stage_path = work_dir / f"{out_id}.staged.mp4"

        cache = _read_chapter_cache(ws, run_id, out_id)
        updated_cache: dict[str, dict] = {}
        part_paths: list[Path] = []
        episode_engine: dict = {}
        ep_audio_cfg = ep.get("audio") if isinstance(ep.get("audio"), dict) else {}
        shared_ep_audio = (
            bool(ep_audio_cfg.get("shared_bed"))
            and (
                _resolve_ws_file(ws, ep_audio_cfg.get("voice_file")) is not None
                or _resolve_ws_file(ws, ep_audio_cfg.get("music_file")) is not None
            )
        )
        any_chapter_audio = False

        for ch in ep["chapters"]:
            cid = ch["id"]
            part_path = work_dir / ch["part_file"]
            part_path.parent.mkdir(parents=True, exist_ok=True)
            cached_entry = cache.get(cid) if isinstance(cache.get(cid), dict) else None
            stands = bool(
                cached_entry
                and _engine_matches(cached_entry.get("engine"), requested_engine)
                and part_path.is_file()
                and files.sha256(part_path) == cached_entry.get("sha256")
            )
            if stands and cached_entry.get("digest") == ch["digest"]:
                chapters_cached.append(cid)
                updated_cache[cid] = cached_entry
                if cached_entry.get("has_audio"):
                    any_chapter_audio = True
                if not episode_engine and cached_entry.get("engine"):
                    episode_engine = {
                        "engine": cached_entry["engine"],
                        "version": cached_entry.get("version", ""),
                        "reason": cached_entry.get("reason", ""),
                        "fallback": bool(cached_entry.get("fallback", False)),
                    }
            else:
                ch_tl = _with_the_face_in_sight(ws, _strip_audio(ch["timeline"]) if shared_ep_audio else ch["timeline"])
                ch_has_audio = False
                part_work = work_dir / f"part-{cid}"
                ch_mix_created: Path | None = None
                if not shared_ep_audio:
                    ch_mix_rel, ch_mix_meta, ch_mix_warns = _prepare_audio_mix(
                        ws, run_id, f"{out_id}-{cid}", (ch_tl.get("tracks") or {}).get("audio") or {},
                        duration_s=float(ch_tl["duration_s"]), work_dir=part_work,
                        visuals=(ch_tl.get("tracks") or {}).get("visuals") or [],
                    )
                    warnings += ch_mix_warns
                    if ch_mix_rel:
                        ch_has_audio = True
                        any_chapter_audio = True
                        ch_tl = _with_mix(ch_tl, ch_mix_rel)
                        if not (ch_mix_meta or {}).get("reused"):
                            ch_mix_created = ws.path(ch_mix_rel)
                try:
                    rendered = video_engine.render_timeline(
                        {**ch_tl, "_media_root": str(ws.root)}, part_work, part_path, requested_engine=requested_engine,
                        **({"before": (part_path, cached_entry["drawing"])} if stands and cached_entry.get("drawing") else {}),
                    )
                except video_engine.EngineError as err:
                    raise Refused(fault(
                        "machine", "engine", "the video engine renders each episode chapter",
                        str(err), err.fix or "Check the engine install or choose the fallback renderer.",
                    )) from None
                finally:
                    if ch_mix_created is not None:
                        ch_mix_created.unlink(missing_ok=True)
                shutil.rmtree(part_work, ignore_errors=True)
                if rendered.get("same_picture"):
                    rendered = {**rendered, "words": cached_entry.get("words")}
                chapters_rendered.append(cid)
                episode_engine = {
                    "engine": str(rendered["engine"]),
                    "version": str(rendered.get("version") or ""),
                    "reason": str(rendered.get("reason") or ""),
                    "fallback": bool(rendered.get("fallback", False)),
                }
                updated_cache[cid] = {
                    "digest": ch["digest"],
                    "sha256": files.sha256(part_path),
                    "part_file": ch["part_file"],
                    "has_audio": ch_has_audio,
                    **{key: rendered[key] for key in ("words", "drawing") if rendered.get(key)},
                    **episode_engine,
                }
            part_paths.append(part_path)

        ws.write_json(_chapter_cache_path(ws, run_id, out_id), updated_cache)

        ep_audio_mix: dict | None = None
        if shared_ep_audio:
            silent_joined = work_dir / f"{out_id}-picture.mp4"
            try:
                joined = video_engine.concat_videos(part_paths, silent_joined, work_dir=work_dir)
            except video_engine.EngineError as err:
                raise Refused(fault(
                    "machine", "engine", "the video engine joins rendered chapter parts into one episode",
                    str(err), err.fix or "Inspect chapter parts and retry `render` (`action: build`).",
                )) from None
            first_ch_audio = (
                (((ep["chapters"][0].get("timeline") or {}).get("tracks") or {}).get("audio") or {})
                if ep.get("chapters")
                else {}
            )
            ep_native_cfg = ep_audio_cfg.get("native_audio")
            if ep_native_cfg is None:
                ep_native_cfg = first_ch_audio.get("native_audio")
            ep_cues = ep_audio_cfg.get("music_cues") or first_ch_audio.get("music_cues")
            ep_auto = ep_audio_cfg.get("mix_automation") or first_ch_audio.get("mix_automation")
            ep_mix_cfg = {
                **ep_audio_cfg,
                **({"native_audio": ep_native_cfg} if ep_native_cfg is not None else {}),
                **({"music_cues": ep_cues} if ep_cues else {}),
                **({"mix_automation": ep_auto} if ep_auto else {}),
            }
            ep_visuals = [
                {
                    **vis,
                    "start": round(float(ch.get("start_s") or 0.0) + float(vis.get("start") or 0.0), 3),
                    "end": round(float(ch.get("start_s") or 0.0) + float(vis.get("end") or 0.0), 3),
                }
                for ch in ep["chapters"]
                for vis in ((ch.get("timeline") or {}).get("tracks") or {}).get("visuals") or ()
                if isinstance(vis, dict)
            ]
            ep_mix_rel, ep_audio_mix, ep_mix_warns = _prepare_audio_mix(
                ws, run_id, out_id, ep_mix_cfg,
                duration_s=float(joined.get("duration_s") or ep["total_duration_s"]), work_dir=work_dir,
                visuals=ep_visuals,
            )
            warnings += ep_mix_warns
            if ep_mix_rel and ep_mix_rel not in written:
                written.append(ep_mix_rel)
            if ep_mix_rel:
                try:
                    joined = video_engine.mux_audio(silent_joined, ws.path(ep_mix_rel), stage_path)
                except video_engine.EngineError as err:
                    stage_path.unlink(missing_ok=True)
                    raise Refused(fault(
                        "machine", "engine", "the video engine muxes the mastered episode audio track",
                        str(err), err.fix or "Inspect the audio mixdown WAV and retry `render` (`action: build`).",
                    )) from None
                finally:
                    silent_joined.unlink(missing_ok=True)
            else:
                os.replace(silent_joined, stage_path)
        else:
            try:
                joined = video_engine.concat_videos(
                    part_paths, stage_path, work_dir=work_dir,
                    target_lufs=float(ep["master_lufs"]) if any_chapter_audio else None,
                )
            except video_engine.EngineError as err:
                stage_path.unlink(missing_ok=True)
                raise Refused(fault(
                    "machine", "engine", "the video engine joins rendered chapter parts into one episode",
                    str(err), err.fix or "Inspect chapter parts and retry `render` (`action: build`).",
                )) from None

        rel_file = out_path.relative_to(ws.path(scope)).as_posix()
        record = {
            "id": out_id,
            "size": size_name,
            "file": rel_file,
            "sha256": files.sha256(stage_path),
            "bytes": int(joined.get("bytes") or stage_path.stat().st_size),
            "width": int(joined.get("width") or size_rec["px"][0]),
            "height": int(joined.get("height") or size_rec["px"][1]),
            "duration_s": float(joined.get("duration_s") or ep["total_duration_s"]),
            "fps": float(joined.get("fps") or ep["canvas"]["fps"]),
            "engine": str(episode_engine.get("engine") or "video"),
            "version": str(episode_engine.get("version") or ""),
            "reason": str(episode_engine.get("reason") or ""),
            "fallback": bool(episode_engine.get("fallback", False)),
            "timeline": ep_rel,
            "episode": ep_rel,
            "chapters_txt": txt_rel,
            "chapters": len(ep["chapters"]),
            **({"audio_mix": ep_audio_mix} if ep_audio_mix else {}),
            **({"words": words} if (words := _words_of_chapters(ep["chapters"], updated_cache)) else {}),
            "from": ep["digest"],
            "at": workspace.now(),
        }
        new_records.append(record)
        built_ids.append(out_id)
        staged.append((stage_path, out_path))
        last_engine = {
            "engine": record["engine"],
            "version": record["version"],
            "reason": record["reason"],
            "fallback": record["fallback"],
        }

    return {
        "is_episode": True,
        "built": built_ids,
        "warnings": list(dict.fromkeys(warnings)),
        "files": list(dict.fromkeys(written)),
        "engine": last_engine,
        "episode": last_episode_rel,
        "chapters_txt": last_chapters_txt_rel,
        "chapters_rendered": chapters_rendered,
        "chapters_cached": chapters_cached,
        "video_outputs": new_records,
        "staged": staged,
    }


def _commit_result(ws: Workspace, run_id: str, plan_digest: str, result: dict) -> dict:
    """Commit staged MP4 outputs into `out/` and `run.json` under the run lease, discarding stale
    outputs cleanly if the plan changed while the worker was rendering. `made_of` in the result is what the film was made of
    when that began (`outputs.made_of`), so a scene that changed meanwhile makes it an old one."""
    scope = runs.scope(run_id)
    run_now, plan_now = files.run(ws, run_id), files.plan(ws, run_id)
    checked_now = plans.check(ws, plan_now)
    if checked_now["errors"]:
        for stage_path, _ in result.get("staged") or ():
            stage_path.unlink(missing_ok=True)
        for cdir in result.get("cleanup_dirs") or ():
            shutil.rmtree(cdir, ignore_errors=True)
        raise Refused(*checked_now["errors"])
    written = list(result["files"])
    warnings = list(result["warnings"])
    new_records = [outputs.as_made(record, result.get("made_of", "")) for record in result["video_outputs"]]
    built_ids = list(result["built"])
    staged = list(result.get("staged") or ())
    previous: list[str] = []   # the films that made room for the new ones

    if files.digest(plan_now) != plan_digest:
        for stage_path, _ in staged:
            stage_path.unlink(missing_ok=True)
        warnings.append(
            "the plan changed while the video was rendered, so the stale render is not kept. "
            "Call `render` (`action: build`) again."
        )
        built_ids = []
        new_records = list(run_now.get("video_outputs", ()))
    else:
        placed: list[tuple[Path, Path | None, bool]] = []   # each film's place, the film before it, and whether it was replaced
        try:
            for stage_path, out_path in staged:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                placed.append((out_path, keep.set_aside(ws, run_id, out_path.stem, stage_path), False))
                os.replace(stage_path, out_path)
                placed[-1] = (*placed[-1][:2], True)
            if new_records != run_now.get("video_outputs", []):
                files.save_run(ws, {**run_now, "video_outputs": new_records})
                written.append(f"{scope}/run.json")
        except Exception:   # the run's record still names the films from before: they stand there again
            for out_path, before, replaced in placed:
                if before is not None and replaced:
                    os.replace(before, out_path)
                elif before is not None:
                    before.unlink(missing_ok=True)
            raise
        for out_path, before, _ in placed:
            written += [rel] if (rel := ws.rel(out_path)) not in written else []
            previous += [ws.rel(before)] if before is not None else []
            keep.let_go(ws, run_id, out_path.stem)

    for cdir in result.get("cleanup_dirs") or ():
        shutil.rmtree(cdir, ignore_errors=True)

    out: dict = {
        "built": built_ids,
        "warnings": list(dict.fromkeys(warnings)),
        "files": list(dict.fromkeys(written)),
        "engine": result["engine"],
        "video_outputs": new_records,
        **({"previous": previous} if previous else {}),
        **({"same_picture": same} if (same := [one for one in result.get("same_picture") or () if one in built_ids]) else {}),
    }
    if result["is_episode"]:
        out["episode"] = result["episode"]
        out["chapters_txt"] = result["chapters_txt"]
        out["chapters_rendered"] = result["chapters_rendered"]
        out["chapters_cached"] = result["chapters_cached"]
    else:
        out["timeline"] = result["timeline"]
    return out


def draw_video(ws: Workspace, run_id: str, *, requested_engine: str = "auto") -> dict:
    """Async worker entrypoint: render all uncached video/episode outputs while holding the run lease
    only briefly at start and end."""
    with ws.lease(runs.scope(run_id)):
        run, plan = files.run(ws, run_id), files.plan(ws, run_id)
        runs.record(ws, run)
        checked = plans.check(ws, plan)
        if checked["errors"]:
            raise Refused(*checked["errors"])
        if plan.get("kind") != "video":
            raise Refused(fault("time", "run", "`render` build lays out a video output", plan.get("kind"),
                                "Call it on a run whose plan has `kind` set to video."))
        rows = _rows_of(ws, run, plan, checked)
        acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
        plan_digest, made_of = files.digest(plan), outputs.made_of(ws, run_id, plan)

    if is_episode(plan):
        result = _execute_episode(ws, run_id, run, plan, rows, acct, requested_engine=requested_engine)
    else:
        result = _execute_video(ws, run_id, run, plan, rows, acct, requested_engine=requested_engine)

    with ws.lease(runs.scope(run_id)):
        return _commit_result(ws, run_id, plan_digest, {**result, "made_of": made_of})


def build_video_sync(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    checked: dict,
    *,
    requested_engine: str = "auto",
) -> dict:
    """Synchronous video/episode build when the caller already holds the run lease."""
    rows = _rows_of(ws, run, plan, checked)
    acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
    plan_digest, made_of = files.digest(plan), outputs.made_of(ws, run_id, plan)
    if is_episode(plan):
        result = _execute_episode(ws, run_id, run, plan, rows, acct, requested_engine=requested_engine)
    else:
        result = _execute_video(ws, run_id, run, plan, rows, acct, requested_engine=requested_engine)
    return _commit_result(ws, run_id, plan_digest, {**result, "made_of": made_of})


def _prepare_retimed_visuals(
    ws: Workspace,
    tl: dict,
    size_rec: dict,
    work_dir: Path,
    written: list[str],
    *,
    warnings: list[str] | None = None,
) -> dict:
    """Preprocess visual segments requesting retiming (`speed`, `out_s`, `hold_s`, `drop_last_frame`,
    or `sharpen`) AND automatically handle short source video clips:
    - Mild shortfall (`0.65 <= avail / need < 0.98`, <= 1.54x slow-mo): auto-retime smoothly so the
      clip fills its slot without hard-freezing on its last frame.
    - Severe shortfall (`avail / need < 0.65`): do not distort motion; annotate `shortfall_s` and
      warn with exact `duration_s` trim / regenerate repair options.
    """
    tl_visuals = list((tl.get("tracks") or {}).get("visuals") or ())
    if not tl_visuals:
        return tl
    c_w = int((tl.get("canvas") or {}).get("width") or size_rec["px"][0])
    c_h = int((tl.get("canvas") or {}).get("height") or size_rec["px"][1])
    c_fps = int((tl.get("canvas") or {}).get("fps") or 30)
    work_dir.mkdir(parents=True, exist_ok=True)
    updated_visuals: list[dict] = []
    any_changed = False
    for v_idx, seg in enumerate(tl_visuals):
        if not (isinstance(seg, dict) and seg.get("kind") == "video" and seg.get("source")):
            updated_visuals.append(seg)
            continue
        explicit_speed = seg.get("speed") is not None and abs(float(seg.get("speed") or 1.0) - 1.0) > 1e-4
        explicit_hold = float(seg.get("hold_s") or 0.0) > 0.0
        needs_prep = (
            explicit_speed
            or seg.get("out_s") is not None
            or explicit_hold
            or bool(seg.get("drop_last_frame"))
            or bool(seg.get("sharpen"))
        )
        src_p = _resolve_ws_file(ws, seg.get("source"))
        if src_p is None:
            updated_visuals.append(seg)
            continue
        hdr = bool(footage.shown(src_p).get("hdr"))
        needs_prep = needs_prep or hdr
        look = seg.get("framing") if isinstance(seg.get("framing"), dict) else {}

        auto_speed: float | None = None
        shortfall_meta: dict | None = None
        if not explicit_speed and not explicit_hold:
            src_dur: float | None = None
            try:
                info_m = media.movie(src_p)
                if isinstance(info_m, dict) and info_m.get("seconds"):
                    src_dur = float(info_m["seconds"])
            except Exception:
                src_dur = None
            if src_dur is None:
                try:
                    info_v = video_engine.probe_video(src_p)
                    if isinstance(info_v, dict) and info_v.get("duration_s"):
                        src_dur = float(info_v["duration_s"])
                except Exception:
                    src_dur = None
            if src_dur is not None and src_dur > 0.0:
                in_s_val = float(seg.get("in_s") or 0.0)
                eff_end = min(float(seg["out_s"]), float(src_dur)) if seg.get("out_s") is not None else float(src_dur)
                avail = max(0.0, eff_end - in_s_val)
                need = float(seg.get("duration_s") or (float(seg.get("end") or 0.0) - float(seg.get("start") or 0.0)))
                if need > 0.25 and avail > 0.05 and avail < need - 0.12:
                    ratio = avail / need
                    seg_label = str(seg.get("id") or f"visual-{v_idx}")
                    if (auto_speed := timeline.stretched(avail, need)):
                        needs_prep = True
                        if warnings is not None:
                            warnings.append(
                                f"Visual `{seg_label}` source clip is {avail:.2f} s for a {need:.2f} s slot: "
                                f"auto-retimed to speed={auto_speed:.2f} ({1.0 / auto_speed:.2f}x slow-mo) "
                                "to avoid freezing on the last frame."
                            )
                    elif ratio < 0.65:
                        shortfall_meta = {
                            "shortfall_s": round(need - avail, 3),
                            "source_avail_s": round(avail, 3),
                        }
                        if warnings is not None:
                            warnings.append(
                                f"Visual `{seg_label}` source clip is only {avail:.2f} s for a {need:.2f} s slot "
                                f"(short by {need - avail:.2f} s; too short for clean slow-motion). "
                                f"Trim `edit.visuals` to `duration_s: {avail:.2f}` or regenerate the clip."
                            )

        if not needs_prep:
            if shortfall_meta:
                updated_visuals.append({**seg, **shortfall_meta})
                any_changed = True
            else:
                updated_visuals.append(seg)
            continue

        prep_path = work_dir / f"prep-{v_idx:02d}-{seg.get('id') or 'vis'}.mp4"
        eff_speed = auto_speed if auto_speed is not None else float(seg.get("speed") or 1.0)
        video_engine.prepare_visual_clip(
            src_p,
            prep_path,
            width=c_w,
            height=c_h,
            fps=c_fps,
            in_s=float(seg.get("in_s") or 0.0),
            out_s=float(seg["out_s"]) if seg.get("out_s") is not None else None,
            speed=eff_speed,
            hold_s=float(seg.get("hold_s") or 0.0),
            drop_last_frame=bool(seg.get("drop_last_frame")),
            sharpen=seg.get("sharpen") or False,
            mute_audio=bool(seg.get("audio_mute")),
            whole=hdr or bool(look.get("focus")),
        )
        rel_prep = ws.rel(prep_path)
        if rel_prep not in written:
            written.append(rel_prep)
        cleaned_seg = {
            k: v for k, v in seg.items()
            if k not in ("in_s", "out_s", "speed", "hold_s", "drop_last_frame", "sharpen")
        }
        cleaned_seg |= {"source": rel_prep, "cut_from": ws.rel(src_p)}
        if auto_speed is not None:
            cleaned_seg["auto_retimed_speed"] = auto_speed
        if shortfall_meta:
            cleaned_seg.update(shortfall_meta)
        updated_visuals.append(cleaned_seg)
        any_changed = True
    if not any_changed:
        return tl
    return {**tl, "tracks": {**(tl.get("tracks") or {}), "visuals": updated_visuals}}


def compile_preview_timelines(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    checked: dict,
) -> tuple[list[tuple[str, dict, dict, str]], list[str], list[str]]:
    """Compile timelines for fast preview/snapshot inspection without modifying `out/` or `run.json`."""
    rows = _rows_of(ws, run, plan, checked)
    acct = accounts.get(ws.top, ws.account_id) if ws.account_id else None
    said = _said_otherwise(ws, run_id, plan, rows)
    plan, warnings, written = presenter.prepare(ws, run_id, plan, rows)
    warnings += said
    compiled: list[tuple[str, dict, dict, str]] = []
    for size_name in plan["sizes"]:
        size_rec = frames.video_size(size_name)
        if size_rec is None:
            raise Refused(fault("reference", "sizes", "a video size has a record", size_name,
                                "Check the plan with `plan` (`action: check`) using a known size."))
        out_id = outputs.video_id(size_name)
        tl = timeline.compile_timeline(
            ws, run_id, plan=plan, manifest_rows=rows, account=acct, size_record=size_rec,
        )
        tl = chapters.apply_presenter_safe_framing(tl, rows, run_id=run_id)
        tl_path = timeline.save_timeline(ws, run_id, tl)
        tl_rel = ws.rel(tl_path)
        if tl_rel not in written:
            written.append(tl_rel)
        made_from = tl["digest"]     # what a finished film says it was made `from`: the cuts below give it another one
        tl = _on_the_cuts(ws, run_id, out_id, plan, tl, written, warnings)
        prep_dir = files.edit_folder(ws, run_id) / f"preview-prep-{out_id}"
        tl = _prepare_retimed_visuals(ws, tl, size_rec, prep_dir, written)
        compiled.append((out_id, size_rec, {**tl, "made_from": made_from}, tl_rel))
    return compiled, list(dict.fromkeys(warnings)), list(dict.fromkeys(written))


def build_video_preview(
    ws: Workspace,
    run_id: str,
    run: dict,
    plan: dict,
    checked: dict,
    *,
    requested_engine: str = "auto",
    range_s: tuple[float, float] | None = None,
    quality: str | None = None,
    motion_blur: bool = False,
) -> dict:
    """Render a fast partial preview MP4 into `runs/<id>/edit/preview-*.mp4`, with the plan's motion blur when it is asked for.
    Strictly never writes to `runs/<id>/out/` or modifies `run['video_outputs']`."""
    compiled, warnings, written = compile_preview_timelines(ws, run_id, run, plan, checked)
    preview_files: list[str] = []
    look: list[dict] = []
    last_engine: dict = {}
    last_timeline_rel = ""

    tag = (
        f"{range_s[0]:g}-{range_s[1]:g}s"
        if range_s is not None
        else str(quality or "preview")
    ).replace(".", "_") + ("-blur" if motion_blur else "")
    if motion_blur and not any((tl.get("canvas") or {}).get("motion_blur") for _, _, tl, _ in compiled):
        raise Refused(fault("reference", "inspect.motion_blur", "a preview shows the blur that the film will have", True,
                            "Set `edit.motion_blur: true` in the plan first, then call again."))

    for out_id, _size_rec, tl, tl_rel in compiled:
        last_timeline_rel = tl_rel
        dur = float(tl.get("duration_s") or 0.0)
        eff_range = range_s
        if eff_range is not None and dur > 0.0:
            s0 = max(0.0, min(float(eff_range[0]), max(0.0, dur - 0.05)))
            s1 = max(s0 + 0.05, min(float(eff_range[1]), dur))
            eff_range = (round(s0, 3), round(s1, 3))

        work_dir = files.edit_folder(ws, run_id) / f"preview-work-{out_id}-{tag}"
        prep_dir = files.edit_folder(ws, run_id) / f"preview-prep-{out_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = files.edit_folder(ws, run_id) / f"preview-{out_id}-{tag}.mp4"

        audio_track = dict((tl.get("tracks") or {}).get("audio") or {})
        mix_rel, audio_mix, mix_warns = _prepare_audio_mix(
            ws, run_id, f"preview-{out_id}", audio_track,
            duration_s=dur, work_dir=work_dir,
            visuals=(tl.get("tracks") or {}).get("visuals") or [],
        )
        warnings += mix_warns
        preview_mix_created = ws.path(mix_rel) if (mix_rel and not (audio_mix or {}).get("reused")) else None
        render_tl = _with_mix(tl, mix_rel)

        try:
            rendered = video_engine.render_timeline(
                {**render_tl, "_media_root": str(ws.root)},
                work_dir,
                out_mp4,
                requested_engine=requested_engine,
                range_s=eff_range,
                quality=quality,
                **({"blurred": True} if motion_blur else {}),
            )
        except video_engine.EngineError as err:
            out_mp4.unlink(missing_ok=True)
            raise Refused(fault(
                "machine", "engine", "the video engine renders the partial preview",
                str(err), err.fix or "Check the engine install and retry.",
            )) from None
        finally:
            if preview_mix_created is not None:
                preview_mix_created.unlink(missing_ok=True)
            shutil.rmtree(work_dir, ignore_errors=True)
            shutil.rmtree(prep_dir, ignore_errors=True)

        written = [w for w in written if f"/preview-prep-{out_id}/" not in w]
        rel_preview = ws.rel(out_mp4)
        preview_files.append(rel_preview)
        if rel_preview not in written:
            written.append(rel_preview)
        span_note = (f"{eff_range[0]:g}–{eff_range[1]:g}s" if eff_range else f"quality={quality}") + (" with motion blur" if motion_blur else "")
        warnings += _drawing_notes(rendered, out_id)
        if motion_blur and not rendered.get("motion_blur"):
            warnings.append(f"Nothing in this part of {out_id} blurs: it shows footage, which keeps the blur of its own camera.")
        look.append({"what": f"preview {out_id} ({span_note})", "file": rel_preview})
        last_engine = {
            "engine": str(rendered["engine"]),
            "version": str(rendered.get("version") or ""),
            "reason": str(rendered.get("reason") or ""),
            "fallback": bool(rendered.get("fallback", False)),
        }

    return {
        "preview": True,
        "preview_files": preview_files,
        "look": look,
        "warnings": list(dict.fromkeys(warnings)),
        "files": list(dict.fromkeys(written)),
        "engine": last_engine,
        "timeline": last_timeline_rel,
        **({"range_s": [range_s[0], range_s[1]]} if range_s is not None else {}),
        **({"quality": quality} if quality is not None else {}),
        **({"motion_blur": True} if motion_blur else {}),
    }
