"""Turn a short-video brief into an editable plan. No approval or outbound I/O."""
from __future__ import annotations

import math
from copy import deepcopy

from core import data, files, jobs, timeline
from core.answer import Refused, fault


def _require(ok, field, why, fix):
    if not ok:
        raise Refused(fault("shape", f"plan.{field}", why, None, fix))


def _parts(seconds: int, lengths: list[int], words: list[str]) -> list[tuple[int, list[str]]]:
    """Two cuts at most. Choose an affordable sentence boundary over a mid-phrase cut."""
    if seconds in lengths:
        return [(seconds, words)]
    splits = [a for a in lengths if seconds - a in lengths]
    if not splits:
        return []
    if not words:
        first = min(splits, key=lambda t: abs(seconds / 2 - t))
        return [(first, []), (seconds - first, [])]
    _require(len(words) >= 2, "script", "One word cannot be split across two performances.",
             "Provide the complete script or use a single shorter take.")
    def penalty(pair):
        sec, n = pair
        punctuation = words[n - 1].rstrip("’”\"'")
        cost = 0 if punctuation.endswith((".", "!", "?")) else .4 if punctuation.endswith(",") else .85
        return abs(n * seconds / len(words) - sec) + cost + .05 * abs(sec - seconds / 2)

    first, index = min(((t, n) for t in splits for n in range(1, len(words))), key=penalty)
    return [(first, words[:index]), (seconds - first, words[index:])]


def _choices(spec: dict, seconds: int, words: list[str]) -> list[dict]:
    choices = []
    for name, opt in spec["options"].items():
        record = data.model(opt["model"])
        if not record:
            continue
        makes = record["makes"]
        res = record["params"]["resolution"]
        if opt["kind"] == "video":
            takes = _parts(seconds, makes["seconds"], words)
        else:
            takes = [(seconds, words)] if makes["min_seconds"] <= seconds <= makes["max_seconds"] else []
        if not takes:
            continue
        adapter = data.adapter(record)
        prices = [adapter.cost(record, adapter.prepare(record, {"prompt": "", "seconds": n, "resolution": res}))
                  for n, _ in takes]
        usd = sum(p["usd"] for p in prices)
        choices.append({"mode": name, "kind": opt["kind"], "model": record["name"],
                        "provider": record["provider"], "configured": data.provider_ready(record["provider"]),
                        "resolution": res, "seconds": [n for n, _ in takes], "tradeoff": opt["tradeoff"],
                        "video_only_usd": round(usd, 4), "display": jobs.dollars(usd),
                        "credits": sum(p["credits"] for p in prices), "price_read": prices[0]["read"]})
    return choices


def _animation(spec: dict, draft: dict) -> dict:
    """Compare one shot without binding files, splitting it or drafting any paid items."""
    missing = [k for k in ("seconds", "resolution") if k not in draft]
    result = {"mode": "animation", "options": [], "plan": None, "needs": missing}
    if missing:
        return {**result, "why": "Compare one animated shot at an explicit duration and resolution."}
    seconds, resolution = draft["seconds"], draft["resolution"]
    shape, sound = draft.get("shape", "9:16"), draft.get("audio_mode", "native")
    _require(type(seconds) is int and seconds > 0, "seconds", "One shot needs a whole number of seconds.",
             "Set seconds to the duration of one clip.")
    _require(isinstance(resolution, str) and resolution, "resolution", "Choose a single resolution.",
             "Use a resolution such as 720p.")
    _require(isinstance(shape, str) and ":" in shape, "shape", "Supply a numeric frame ratio.", "Use a ratio such as 9:16.")
    _require(sound in ("native", "silent"), "audio_mode", "Compare native sound or silent video.",
             "For dialogue, use a full plan check.")
    for field in ("frame", "end_frame"):
        if field in draft:
            _require(isinstance(draft[field], str) and draft[field].strip(), field, "A frame needs a file or image item.",
                     "Supply a picked image id or an Account photo path.")
    _require("end_frame" not in draft or "frame" in draft, "end_frame", "A closing frame needs an opening frame.",
             "Add frame or omit end_frame.")
    references = ("audio_source", "audio_ref", "reference_video", "motion_guide", "assets", "element_refs", "pictures")
    _require(not any(draft.get(k) for k in references),
             "mode", "This comparison covers text and optional opening and closing frames only.",
             "Use plan check with dry_run for other inputs.")
    # These routes price output seconds equally for text and existing keyframes.
    # Never read caller files or construct a request carrying a user's prompt here.
    job = {"seconds": seconds, "resolution": resolution, "shape": shape, "audio_mode": sound,
           "prompt": "Compare one animated shot."}
    candidates = spec.get("animation", {})
    if "model" in draft:
        candidates = {**candidates, **spec.get("animation_on_request", {})}
    for name, runtime in candidates.items():
        if "model" in draft and draft["model"] != name:
            continue
        record = data.model(name)
        if not record or "video" not in record.get("does", ()) or "text" not in record.get("takes", {}):
            continue
        if record.get("generation_status") == jobs.UNTESTED and draft.get("model") != name:
            continue
        makes = record.get("makes") or {}
        if (seconds not in makes.get("seconds", ()) or resolution not in makes.get("resolutions", ())
                or shape not in makes.get("shapes", ())
                or (sound == "silent" and makes.get("sound_required")) or (sound == "native" and not makes.get("sound"))
                or (draft.get("frame") and not files.first_frame(record))
                or (draft.get("end_frame") and not files.last_frame(record))):
            continue
        rate = (record.get("credits_per_second") or {}).get(resolution)
        if (not record.get("price_read") or type(rate) not in (int, float) or not math.isfinite(rate) or rate <= 0
                or (record.get("own_id") and record["own_id"] != record.get("public_id"))):
            result.setdefault("unpriced", []).append(name)
            continue
        adapter = data.adapter(record)
        price = adapter.cost(record, adapter.prepare(record, job))
        result["options"].append({"model": name, "provider": record["provider"],
                                  "configured": data.provider_ready(record["provider"]),
                                  "seconds": [seconds], "resolution": resolution, "credits": price["credits"],
                                  "video_only_usd": price["usd"], "display": jobs.dollars(price["usd"]),
                                  "basis": price["basis"], "price_read": price["read"], "runtime": runtime})
    result["why"] = ("Local list rates for one paid clip. No live price or availability check. "
                     "Choose one model explicitly and run plan check with dry_run for the full Estimate and uploads. "
                     "Never retry or switch models automatically." if result["options"] else
                     "No priced single clip matches these settings. Change the shot explicitly or use local Kit graphics.")
    return result


def shadowed_takes(plan: dict, pending: set[str]) -> list[dict]:
    """Refuse new charges displaced by explicit timeline sources. Implicit tracks stay automatic."""
    edit = plan.get("edit") or {}
    if not pending or plan.get("kind") != "video" or not isinstance(edit, dict):
        return []
    items = {it["id"]: it["job"] for it in plan["items"] if it["job"] in ("video", "image", "presenter")}
    visuals = edit.get("visuals")
    # A take can also feed a later request, e.g. a transcript or reference video.
    used = {it[k] for it in plan["items"] for k in ("ref", "reference_video", "audio_ref")
            if isinstance(it.get(k), str)}
    if isinstance(visuals, list):
        known_ids = set(items)
        for n, seg in enumerate(visuals, 1):
            if isinstance(seg, dict) and (key := timeline.visual_item(seg, n, known_ids)):
                used.add(key)
    pres = edit.get("presenter") if isinstance(edit.get("presenter"), dict) else {}
    override = pres.get("source") or pres.get("file") or edit.get("avatar_file") or edit.get("avatar")
    if not override and isinstance(pres.get("item"), str):
        used.add(pres["item"])
    # A trim list replaces the automatic visual track when it supplies the cuts.
    trims = edit.get("trims") if not visuals and not edit.get("footage") else None
    if isinstance(trims, list):
        used.update(str(t.get("source") or "").strip() for t in trims if isinstance(t, dict))
    errors = []
    if visuals or trims:
        missing = sorted(k for k in pending - used if items.get(k) == "video")
        if missing:
            field = "edit.visuals" if visuals else "edit.trims"
            errors.append(fault(
                "routing", field, "This edit skips paid footage.", missing,
                "Remove the unused video items or include each take in the edit. Use its item id in "
                "edit.visuals[].item without a source override, or in edit.trims[].source for a trim list.",
            ))
    if override:
        missing = sorted(k for k in pending - used if items.get(k) == "presenter")
        if missing:
            errors.append(fault(
                "routing", "edit.presenter", "An existing presenter file hides a new paid Presenter Take.", missing,
                "Keep the existing file and remove the paid Presenter Take, or remove the file override "
                "and set edit.presenter.item to the new take id.",
            ))
    return errors


def _validate_local_widgets(edit: dict) -> None:
    """Validate declarative Kit widget names and `widget_vars` early during `plan route`."""
    beats = edit.get("beats")
    if not isinstance(beats, list):
        return
    for idx, beat in enumerate(beats):
        if not isinstance(beat, dict) or not beat.get("widget"):
            continue
        raw_start = beat.get("start") if beat.get("start") is not None else beat.get("at")
        raw_end = beat.get("end")
        raw_dur = beat.get("duration_s")
        b_start = float(raw_start) if isinstance(raw_start, (int, float)) and not isinstance(raw_start, bool) else 0.0
        if isinstance(raw_end, (int, float)) and not isinstance(raw_end, bool):
            b_end = float(raw_end)
        elif isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) and raw_dur > 0:
            b_end = b_start + float(raw_dur)
        else:
            b_end = b_start + 1.0
        timeline._compile_widget_beat(beat, idx, beat_start=b_start, beat_end=max(b_start, b_end))


FOOTAGE = "footage"   # the mode of a film of clips with no presenter
NOBODY_SPEAKS = ("footage_only", "faceless_narrator")   # the presenter modes of an Account whose films show no host


def route(draft: dict, board: str | None, *, code_board: bool = False, on_camera: bool = True) -> dict:
    """Draft new items only. Never overwrite existing selections or implicitly request paid footage.
    `auto` compares every way to film it, with footage first when the Account's films show no host
    (`on_camera` false)."""
    spec = data.registry()["short_video_routes"]
    brief, edit = draft.get("brief", {}), deepcopy(draft.get("edit", {}))
    if isinstance(brief, str) and brief.strip():
        # A natural brief is usually a topic. Only named audience
        # goals are legal in brief.goal. Keep the full text for Board Memory.
        text = brief.strip()
        brief = {"goal": text} if text in data.hook_rules().get("goals", []) else {"topic": text}
    _require(isinstance(brief, dict) and isinstance(edit, dict), "brief", "Provide a brief and an edit object.",
             "Use a brief with a clone_mode or an edit with timed beats.")
    _require(not draft.get("items"), "items", "Routing starts from a brief, not an existing item list.",
             "Use plan check on the existing plan to preserve selected items.")
    mode = draft.get("mode", "auto")
    if mode in ("auto", "animation") and draft.get("route") in ("kit", "local"):
        mode = "local"
    _require(isinstance(mode, str) and mode in ("auto", "local", "animation", FOOTAGE, *spec["options"]), "mode",
             "Unknown video mode.", "Choose auto, local, animation, footage, " + ", ".join(spec["options"]) + ".")
    code = code_board or brief.get("clone_mode") == "motion_graphics_clone"
    if draft.get("faceless") is True:
        brief = {**brief, "faceless": True}
    faceless = brief.get("faceless") is True
    static_visuals = bool(edit.get("beats") or edit.get("visuals"))
    base = {"version": files.PLAN_VERSION, "kind": "video", "format": draft.get("format", spec["format"]),
            "sizes": draft.get("sizes", [spec["size"]]), "brief": brief, "board": board,
            "items": [], "edit": edit}
    if mode == "local" or (mode in ("auto", "animation") and (code or static_visuals or faceless)):
        _validate_local_widgets(edit)
        return {"mode": "local", "video_only_usd": 0.0, "display": jobs.dollars(0.0),
                "widgets": data.video_widgets(), "plan": base if board and static_visuals else None,
                "needs": [*(() if board else ("board",)), *(() if static_visuals else ("edit.beats",))],
                "why": "Use a Kit widget or a local scene. Show one action and a result the viewer can check. "
                       "No generated clips, uploads or paid render."}

    if mode == "animation":
        _require(draft.get("kind", "video") == "video" and ("format" not in draft or
                 (data.format(draft["format"]) or {}).get("kind") == "video"),
                 "format", "Animation compares video shots only.", "Use a video Format or check the static plan directly.")
        return _animation(spec, draft)

    seconds = draft.get("seconds", 30)
    _require(type(seconds) is int and 2 <= seconds <= 60, "seconds", "Duration is 2–60 whole seconds.",
             "Choose a duration from 2 to 60 seconds.")
    text = draft.get("script", edit.get("script", ""))
    _require(isinstance(text, str), "script", "Spoken words must be text.", "Provide one complete script.")
    text = text.strip()
    options = _choices(spec, seconds, text.split())
    by_name = {c["mode"]: c for c in options}
    result = {"mode": mode, "options": options, "plan": None, "needs": [],
              "why": "Video only, at snapshot prices of the date in price_read. Voice or portrait creation may cost extra. "
                     "The Estimate of plan check has the live prices."}
    if mode in ("auto", FOOTAGE):
        priced = {**spec["footage"], "kind": "video", "model": data.registry()["tasks"][spec["footage"]["task"]]["default"]}
        footage = _choices({"options": {FOOTAGE: priced}}, seconds, text.split())
        if mode == FOOTAGE:
            _require(bool(footage), "seconds", "No footage model makes a clip of this length.",
                     "Choose a longer duration, or name a model in plan check.")
            result.update(options=footage, needs=["items"], why=result["why"] + " Write the shots as `video` items and send them to plan check.")
            return result
        result["options"] = [*footage, *options] if not on_camera else [*options, *footage]
    if mode == "auto":
        result["needs"] = ["mode"]
        return result
    _require(mode in by_name, "seconds", "This mode does not support the requested duration.",
             "Choose a duration supported by the selected model or use a different mode.")
    if code or faceless:
        _require(isinstance(brief.get("live_action_reason"), str) and brief["live_action_reason"].strip(),
                 "brief.live_action_reason", "This brief calls for faceless or code-based visuals.",
                 "Use local mode, or describe what must be filmed for the hybrid edit.")
    choice = by_name[mode]
    frame = draft.get("portrait")
    track = draft.get("audio_source")
    _require(not frame or isinstance(frame, str), "portrait", "Portrait must be an Account file.",
             "Use an owned portrait path.")
    if not board:
        result["needs"].append("board")
    if not frame:
        result["needs"].append("portrait")
    if not text and (choice["kind"] == "video" or not track):
        result["needs"].append("script")
    if result["needs"]:
        return result
    model, quality = choice["model"], choice["resolution"]
    shape = draft.get("shape", "9:16")
    if choice["kind"] == "presenter":
        _require(not track or isinstance(track, str), "audio_source", "Presenter audio must be one file.",
                 "Give the path to your original voice track.")
        items = [{"id": "portrait", "job": "image", "mode": "crop", "source_image": frame,
                  "shape": shape, "crop": {"cx": .5, "top": 0, "width": 1}}]
        if not track:
            items.append({"id": "narration", "job": "voice", "text": text, "model": spec["voice"],
                          **({"voice_id": draft["voice_id"]} if draft.get("voice_id") else {})})
        items.append({"id": "host", "job": "presenter", "frame": "portrait", "model": model, "shape": shape,
                      "resolution": quality, **({"audio_source": track} if track else {"audio_ref": "narration", "seconds": seconds})})
        edit.setdefault("presenter", {"item": "host"})
    else:
        parts = _parts(seconds, data.model(model)["makes"]["seconds"], text.split())
        tracks = [track] if isinstance(track, str) else track
        _require(track is None or (isinstance(tracks, list) and len(tracks) == len(parts)
                                   and all(isinstance(p, str) and p.strip() for p in tracks)),
                 "audio_source", "Each clip needs one corresponding voice file.",
                 "Split the performance into clips of " + ", ".join(str(s) for s, _ in parts) + " seconds, or omit audio_source.")
        items, cuts = [], []
        for index, (duration, words) in enumerate(parts):
            item_id = f"take{index + 1}"
            direction = "Steady chest-up portrait. Speak to the lens in one continuous, natural take."
            if tracks:
                direction += " " + spec["options"][mode]["reference_cue"]
            items.append({"id": item_id, "job": "video", "model": model, "frame": frame, "shape": shape,
                          "resolution": quality, "seconds": duration, "says": " ".join(words),
                          "include_moodboard": False, "to_camera": True,
                          "shots": [{"seconds": duration, "seen": direction}],
                          **({"audio_source": tracks[index]} if tracks else {})})
            cuts.append({"item": item_id, "kind": "video", "duration_s": duration})
        if not edit.get("visuals") and not edit.get("trims"):
            edit["visuals"] = cuts
        audio = edit.setdefault("audio", {})
        _require(isinstance(audio, dict), "edit.audio", "Audio settings must be an object.", "Use edit.audio.native_audio.")
        audio.setdefault("native_audio", {"enabled": True})
        if len(parts) > 1:
            result["join"] = {"at_s": parts[0][0], "last_words": " ".join(parts[0][1][-5:]),
                              "next_words": " ".join(parts[1][1][:5]),
                              "check": "Listen across the cut. Check word order, voice, lip sync and identity. Cover a visible jump with a proof insert."}
    base["items"] = items
    if errors := shadowed_takes(base, {it["id"] for it in items}):
        raise Refused(*errors)
    if draft.get("language"):
        base["language"] = draft["language"]
    result["plan"] = base
    return result
