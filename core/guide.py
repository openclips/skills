"""The helper `guide`: the text that says how to do one step, in parts that a client can hold.

Three topics. `start` is the flow on one page, and the server's instructions are the same text.
`board` says how to describe a look, draw an asset and keep an exact file. `format` says how to
write the plan of one format of the platform: its first part holds the facts of the job in named
blocks (the format's rules, the sizes, the layouts and their slots, the models and what they
make, the board's assets, the fields of each item, and one plan that passes the check), so that
a client that reads one part only can still write a plan that passes; the craft of the format
comes after. With `board`, the facts are that board's, and the example plan is checked on it.

Each part holds at most `LIMIT` characters, and `next` names the next part until the last one:
the parts, put together, are the whole text.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re

from core import catalog, data, files, frames, jobs, plans, status, where
from core.answer import Refused, agent, answer, fault
from core.workspace import Workspace

LIMIT = 20_000                           # the most characters of one answer's text: about 5,000 tokens
TOPICS = ("start", "board", "format", "direct", "hooks", "static", "social-copy")
EXAMPLE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)   # the example plan in the text of a format
EXAMPLE_CODE = re.compile(r"```json\s+code_animation\s*(\{.*?\})\s*```", re.S)   # local example for code_animation boards


def guide(ws: Workspace, args: dict, *, prefix: str = "", suffix: str = "") -> dict:
    """One part of one guide, with the number of parts, and the step after it."""
    topic, board_id, part = args["topic"], args.get("board"), args.get("part", 1)
    if board_id is not None:
        files.board(ws, board_id)   # a board that is not there is refused with the fix
    if topic == "start":
        text = start(ws)
    elif topic == "board":
        text = board(ws, board_id)
    elif topic == "direct":
        text = direct()
    elif topic == "hooks":
        text = hooks_guide()
    elif topic == "static":
        text = static_guide()
    elif topic == "social-copy":
        text = social_copy_guide()
    else:
        text = form(ws, _format(args), board_id)
    combined = "\n\n".join(chunk for chunk in (prefix.strip(), text.strip(), suffix.strip()) if chunk)
    pieces = split(combined)
    if part > len(pieces):
        raise Refused(fault("shape", "part", f"`part` is from 1 to {len(pieces)}", part,
                            f"Ask for a part from 1 to {len(pieces)}.", allowed=list(range(1, len(pieces) + 1))))
    named = f" {args['format']}" if topic == "format" else ""
    if part < len(pieces):
        step = agent("guide", f"This guide has {len(pieces)} parts. Read the next one.",
                     args={**{k: v for k, v in args.items() if k != "part"}, "part": part + 1})
    elif topic == "format":
        step = agent("plan_check", "Write the plan of the output that the person asked for, as this guide says, and send the "
                     "whole plan.", fill=["plan"])
    else:
        step = where.next_for(ws, board_id)
    return answer(f"guide: {topic}{named}, part {part} of {len(pieces)}", step, text=pieces[part - 1], part=part,
                  parts=len(pieces))


def split(text: str) -> list[str]:
    """A text in parts of at most `LIMIT` characters, each one the slice of the text that follows
    the one before: put together, the parts are the whole text. A part ends after the last blank
    line that fits, else after the last line, else after the last space, else at the limit."""
    text, pieces = text.strip(), []
    while len(text) > LIMIT:
        cut = LIMIT
        for mark in ("\n\n", "\n", " "):
            at = text.rfind(mark, 1, LIMIT - len(mark) + 1)
            if at > 0:
                cut = at + len(mark)
                break
        pieces.append(text[:cut])
        text = text[cut:]
    return [*pieces, text]


# --- the three topics --------------------------------------------------------------------------------

def start(ws: Workspace | None = None) -> str:
    """The flow on one page, with every format of the platform, and the folder of the workspace
    that every path of an answer starts at. The server's instructions."""
    listed = "\n".join(f"- `{name}`: {data.format(name)['kind']}. {data.format(name).get('title', '')}".rstrip()
                       for name in data.formats())
    text = data.guide("start")["body"].replace("{formats}", listed).strip()
    return text.replace("{workspace}", str(ws.root) if ws else "the folder that the server was started with")


def board(ws: Workspace, board_id: str | None) -> str:
    """How a board is made; with a board, what it holds now."""
    text = data.guide("board")["body"].replace("{kinds}", ", ".join(f"`{kind}`" for kind in data.sheets())).strip()
    return f"{_board_facts(ws, board_id)}\n\n{text}" if board_id else text


def direct() -> str:
    """Creative Director planning gate (plus cold-feed hook & beat-map script rules) for video production."""
    parts: list[str] = []
    avail = set(data.guides())
    for name in ("direct", "hooks"):
        if name in avail:
            parts.append(data.guide(name)["body"].strip())
    return "\n\n".join(parts)


def hooks_guide() -> str:
    """Cold-feed scroll-stop hook, beat-map script, and closing craft guide (`packs/guides/hooks.md`)."""
    return data.guide("hooks")["body"].strip() if "hooks" in set(data.guides()) else ""


def _static_body() -> str:
    """Raw body of `packs/guides/static.md` without the preset/vertical catalog appendix."""
    return data.guide("static")["body"].strip() if "static" in set(data.guides()) else ""


def static_catalog_index() -> str:
    """Compact 1-line index of every static preset and vertical read dynamically from `packs/static/`."""
    presets_map = (data.static_presets_doc().get("presets") or {})
    verts_map = (data.static_verticals_doc().get("verticals") or {})
    blocks: list[str] = []
    if isinstance(presets_map, dict) and presets_map:
        rows = ["STATIC PRESETS  Full catalog of static compose presets (slug: label — note):"]
        for slug in sorted(presets_map):
            rec = presets_map.get(slug)
            if not isinstance(rec, dict):
                continue
            label = str(rec.get("label") or slug).strip()
            note = " ".join(str(rec.get("note") or "").split())
            if len(note) > 100:
                note = note[:97].rsplit(" ", 1)[0] + "..."
            arch = str(rec.get("archetype") or "").strip()
            arch_bit = f" [{arch}]" if arch else ""
            rows.append(f"                `{slug}`{arch_bit}: {label} — {note}")
        blocks.append("\n".join(rows))
    if isinstance(verts_map, dict) and verts_map:
        rows = ["STATIC VERTICALS  Full catalog of vertical briefs (slug: label — recommended presets):"]
        for slug in sorted(verts_map):
            rec = verts_map.get(slug)
            if not isinstance(rec, dict):
                continue
            label = str(rec.get("label") or slug).strip()
            recs = ", ".join(f"`{p}`" for p in (rec.get("recommended_presets") or ())[:4])
            hero = " ".join(str(rec.get("hero") or "").split())
            if len(hero) > 80:
                hero = hero[:77].rsplit(" ", 1)[0] + "..."
            rec_bit = f" · presets: {recs}" if recs else ""
            rows.append(f"                  `{slug}`: {label} ({hero}){rec_bit}")
        blocks.append("\n".join(rows))
    return "\n\n".join(blocks)


def static_guide() -> str:
    """AI-native static creative direction, preset, copy, logo, and verify guide (`packs/guides/static.md`)."""
    body = _static_body()
    idx = static_catalog_index()
    return "\n\n".join(chunk for chunk in (body, idx) if chunk)


def _channels_summary(*, compact: bool = False) -> str:
    """Compact 2-step platform copy/media constraints table read declaratively from `packs/sizes/*.yaml`."""
    slugs = list(data.channels())
    if not slugs:
        return ""
    if compact:
        listed = ", ".join(f"`{s}`" for s in slugs)
        return (
            f"CHANNELS  {len(slugs)} social channels ({listed}). "
            "Call `plan` (`action: guide`, `topic: social-copy`) for per-channel char/fold/hashtag/alt-text/split-URL rules."
        )
    rows: list[str] = []
    for slug in slugs:
        ch = data.channel(slug) or {}
        post = ch.get("post")
        if not isinstance(post, dict):
            continue
        aliases = ch.get("aliases") or []
        alias_txt = f" (aliases: {', '.join(aliases)})" if aliases else ""
        bits = [
            f"max={post.get('max_chars')} {post.get('count_unit', 'chars')}",
            f"rec={post.get('recommended_chars')}",
        ]
        if post.get("fold_chars"):
            bits.append(f"fold={post['fold_chars']}")
        if post.get("url_char_cost"):
            bits.append(f"url_cost={post['url_char_cost']}")
        if post.get("max_hashtags") is not None:
            bits.append(f"hashtags<={post['max_hashtags']}")
        if post.get("alt_text_max") is not None:
            bits.append(f"alt<={post['alt_text_max']}")
        bits.append(f"imgs<={post.get('max_images', 0)}")
        flags = [
            label
            for key, label in (
                ("supports_thread", "thread"),
                ("supports_first_comment", "first_comment"),
                ("split_url_recommended", "split_url"),
                ("supports_pdf_carousel", "pdf_carousel"),
            )
            if post.get(key)
        ]
        if flags:
            bits.append("[" + ", ".join(flags) + "]")
        rows.append(f"          `{slug}`{alias_txt}: " + " · ".join(bits))
    if not rows:
        return ""
    return "CHANNELS  Declarative per-channel social post limits (from `packs/sizes/*.yaml`):\n" + "\n".join(rows)


def social_copy_guide() -> str:
    """Social post copy craft, platform adaptation, fold, split-URL, and alt-text guide (`packs/guides/social-copy.md`)."""
    body = data.guide("social-copy")["body"].strip() if "social-copy" in set(data.guides()) else ""
    ch = _channels_summary()
    return "\n\n".join(part for part in (ch, body) if part)


def form(ws: Workspace, name: str, board_id: str | None) -> str:
    """How to write the plan of one format: the facts first, then the format's own text."""
    fmt = data.format(name)
    example = _example(ws, fmt, board_id)
    static = fmt["kind"] == "static"
    blocks = [f"FORMAT    {name} · kind `{fmt['kind']}` · {fmt.get('title', '')}", _rules(fmt), _sizes(static),
              _layouts() if static else "",
              _static_presets() if static else "",
              _channels_summary(compact=True) if static else "",
              _models(example), _fields(static=static), _board_facts(ws, board_id) if board_id else
              "BOARD     Read this guide with `board` set to see the board's assets, and an example that is checked on it.",
              _reference_blueprint_summary(ws, board_id) if board_id else "",
              _plan(ws, example, board_id),
              "NEXT      Send the plan to `plan` (`action: check`). Each error names the field and the fix: repair them all and send "
              "the whole plan again. Below: how to write a good plan of this format."]
    body = EXAMPLE.sub("(The example plan is under PLAN above.)", EXAMPLE_CODE.sub("", fmt["body"])).strip()
    if static:
        s_body = _static_body()
        if s_body:
            blocks.append(f"STATIC    {s_body}")
        blocks.append(body)
    else:
        for extra_block in (_edit_schema_block(), _video_widgets_block(), _sounds_block(), _direction_axes_block()):
            if extra_block:
                blocks.append(extra_block)
        blocks.append(body)
    return "\n\n".join(block for block in blocks if block)


def _format(args: dict) -> str:
    known = data.formats()
    if "format" not in args:
        raise Refused(fault("shape", "format", "topic `format` names a format", None,
                            f"Set `format` to one of: {', '.join(known)}.", allowed=known))
    if args["format"] not in known:
        raise Refused(fault("reference", "format", "`format` is a format of the platform", args["format"],
                            f"Use one of: {', '.join(known)}.", allowed=known))
    return args["format"]


# --- the facts of the job, each one read from its own home ----------------------------------------------

def _rules(fmt: dict) -> str:
    rules = []
    if "panels" in fmt:
        low, high = fmt["panels"]
        rules.append(f"{low} panel(s)" if low == high else f"{low} to {high} panels")
    if "videos" in fmt:
        low, high = fmt["videos"]
        rules.append(f"{low} clip(s)" if low == high else f"{low} to {high} clips")
    most = (fmt.get("words") or {}).get("max")
    if most is not None:
        rules.append("no words on a panel" if most == 0 else f"at most {most} line(s) of words on a panel")
    if fmt["kind"] == "static":
        rules.append(plans.STILLS)
        rules.append(plans.DRAWN + " (name it in the panel's `assets`)")
    order = f"items are made in the order {', '.join(files.JOBS)}; an item names only items of an earlier kind"
    return f"RULES     {' · '.join([*rules, order])}"


def _sizes(static: bool) -> str:
    if not static:
        film_rec = data.model(data.default_model(plans.FILM)) or {}
        makes = film_rec.get("makes") or {}
        default_res = (film_rec.get("params") or {}).get("resolution")
        resolutions = makes.get("resolutions") or ["720p"]
        quality = default_res if default_res in resolutions else (resolutions[-1] if len(resolutions) > 1 else resolutions[0])
        shape = (makes.get("shapes") or ["16:9"])[0]
        example = frames.clip_size(shape, quality) or "its pixels"
        return (f"SIZES     {plans.SIZED}, such as {example} for {shape} at {quality}. Write it in bare pixels, and name "
                "each size once.")
    listed = []
    for name in data.sizes():
        size = data.size(name)
        listed.append(f"`{name}` {size['px'][0]}x{size['px'][1]} ({size['shape']})")
    return (f"SIZES     `sizes` names each size once: {' · '.join(listed)} · or bare pixels (e.g. 1080x1350). "
            "Tall: h>w; wide: w>h; square: w=h.")


def _layouts() -> str:
    lines = ["LAYOUTS   a panel with words names one layout in `layout`, and each line of `words` names a slot in `as`:"]
    for name in data.layouts():
        layout = data.layout(name)
        slots = []
        for slot, spec in layout["slots"].items():
            if spec["type"] == "text":
                max_ch = spec.get("max")
                lines_n = spec.get("lines")
                lim = f"at most {max_ch} characters in all" + (f" ({lines_n}L)" if lines_n else "") if max_ch else frames.limit(spec)
                slots.append(f"`{slot}` (words{', required' if spec.get('required') else ''}: {lim})")
            elif spec["type"] == "picture":
                slots.append(f"`{slot}` (picture)")
            else:
                slots.append(f"`{slot}` (asset)")
        has = frames.grids(layout)
        none = [way for way in frames.STANDS if way not in has]
        frame = f"It has a grid for a frame that stands {' or '.join(has)}" + (
            f", and none for one that stands {' or '.join(none)}." if none else ".")
        what = str(layout.get("what") or "").split(". ")[0].rstrip(".")
        if len(what) > 55:
            what = what[:52].rsplit(" ", 1)[0] + "..."
        lines.append(f"          `{name}`: {what}. Slots: {'; '.join(slots)}. {frame}")
    return "\n".join(lines)


def _static_presets() -> str:
    presets = data.static_presets()
    verticals = data.static_verticals()
    if not presets:
        return ""
    sample = ", ".join(f"`{p}`" for p in presets[:6])
    vert_list = ", ".join(f"`{v}`" for v in verticals)
    tasks = data.registry().get("tasks") or {}
    compose_task = tasks.get("static.compose") or tasks.get("picture.draw") or {}
    compose_default = compose_task.get("default") or "the image default"
    retry_default = compose_task.get("retry_default") or compose_default
    return (
        f"PRESETS   AI-native compose (`mode: compose` on `image` with `preset`, `vertical`, `composition`, "
        f"plus layout-less `panel` + optional `assets: [\"logo\"]`) renders via `{compose_default}` "
        f"(retry `mode: rerender` on `{retry_default}`) with code logo compositing and Money-Gated `render` (`verify`, `critic: true`).\n"
        f"          `panel`: `logo_placement` (`auto|top-center|top-right|top-left|bottom-center|bottom-right|bottom-left`), "
        f"`logo_pill_bg` (6-digit `#rrggbb` hex, never boolean), `logo_max_width_pct` (`0.05..0.40`), `theme` (`dark|light`). "
        f"Changing `panel` logo options or removing `panel.assets` re-composites for $0.00.\n"
        f"          `composition`: `headline`, `subline`, `cta`, `price`, `domain`, `steps` (list), "
        f"`comparison_rows` (`[[\"Old way\", \"New way\"]]` — never dicts), `requester_lines`, `pinned_lines`, `props`, `typography`.\n"
        f"          {len(presets)} presets (e.g. {sample} ...; full catalog in `topic: static`); {len(verticals)} verticals: {vert_list}."
    )


def _edit_schema_block() -> str:
    """Zero-context reference for `plan.edit`, Semantic Anchors, offline HTML scenes, and `render snapshot`."""
    end_modes = "|".join(catalog.END_FRAME_MODES)
    end_slots = "|".join(catalog.END_CARD_PLACEMENTS)
    return (
        "EDIT      Video assembly `plan.edit` keys (omitted fields inherit Board `manner.yaml`):\n"
        "          - Core: `fps` (30), `motion_blur` (false; `true` for drawn scenes with fast moves), `joins` ([{kind, at, ...}] draws a Kit join over a cut), `seam`, `tight_cut` (bool), `pause_max_s`, `captions_enabled`, "
        "`captions` (`{ground: box|outline|none, stress: chip|accent|none|joined-box, motion: editorial|kinetic|calm, scale, safe_bottom_px, max_words}`), "
        "`words`, `trims` ([{source, in_s, out_s, crossfade_s?}]).\n"
        "          - Semantic Anchors (`edit.script`, or each item's `says`/`text`): `@{name}words@{/name}` & `@{name!}` (never read out, timed by `speech`); "
        "bind via `during_selection`, `at_moment`, `offset_s`, `pad_start_s`, `pad_end_s`.\n"
        "          - `edit.visuals[]`: `{item|source, framing: full|split|card, start, duration_s, in_s?, out_s?, during_selection?, at_moment?, audio_gain_db?, audio_mute?}`. "
        "Video `speed` is 0.25 to 4. Use `item` for generated takes and `source` for local files, including SVG images.\n"
        "          - `edit.beats[]`: `{id, start, end, widget, widget_vars}` or `{id, start, end, device: \"scene\", scene: \"scenes/<id>.html\", media: []}`. "
        "Write the HTML file under this Account before checking. Use a `<template>` with `data-composition-id` matching the beat id and register "
        "`window.__timelines[id]` from its script. Use offline Kit fonts, Board tokens, >=30px type and no remote URLs.\n"
        "            The Kit supplies `const tl = window.OpenClipsTimeline.timeline({paused:true})`. "
        "Register `window.__timelines[id] = tl`. No global gsap is loaded. Animate transforms and opacity. "
        "To change words, switch layers or update text from a seekable onUpdate callback.\n"
        f"          - `edit.end_card`: `{{mode: {end_modes}, placement: {end_slots}, headline, points?, cta?, address?, logo?, shade?: {{colour, opacity}}, logo_px?}}`.\n"
        "          - `edit.audio`: `{voice_source?, music_file?, mix_file?, music_cues, sfx: [{kind|file, hit_at|hit_moment|at|at_s|at_moment|during_selection, offset_s?, duration_s?|end_s?|max_duration_s?, fade_out_s?, gain_db?}], keep_takes?: [second], native_audio, mix_automation}`.\n"
        "            `music_file` is your own bed, mixed under the voice and effects. `mix_file` is a finished mix that you made: it is used as it is, "
        "instead of everything else here, so master it to -14 LUFS yourself.\n"
        "            Put `hit_at` on the second when the picture lands, e.g. `{\"kind\":\"data-pop-1\",\"hit_at\":1.79}`: the Kit knows how far into its file "
        "each sound hits and starts it that much earlier. `at` starts the file there instead. Use one of them.\n"
        "          - Inspect cuts/scenes ($0): `render` (`action: snapshot`, `inspect: {range_s: [t0, t1], step_s: 0.25}`)."
    )


def _video_widgets_block() -> str:
    """Compact declarative index of bundled `kit/video/widgets/` slugs and vars (full schemas in `context`)."""
    widgets = data.video_widget_summaries()
    if not widgets:
        return ""
    lines = ["WIDGETS   Bundled video widgets (`edit.beats[]` with `widget` and `widget_vars`. Full schemas in `context`).",
             "          Give the main subject the frame. Show the action and its result. Keep short phrases together."]
    for item in widgets:
        presets = item.get("presets")
        preset_bit = f" [{','.join(presets)}]" if presets else ""
        var_bits = [f"{k}{'' if spec.get('required') else '?'}" for k, spec in (item.get("vars") or {}).items()]
        stand_in = " PLACEHOLDER ART: replace with the real picture before delivery" if item.get("placeholder") else ""
        lines.append(f"          `{item['widget']}`{preset_bit} ({', '.join(var_bits)}){stand_in}")
    return "\n".join(lines)


def _sounds_block() -> str:
    """Declarative index of bundled `kit/sounds/` stems grouped by category."""
    entries = data.sound_catalog()
    if not entries:
        return ""
    grouped: dict[str, list[str]] = {}
    for entry in entries:
        grouped.setdefault(entry.get("category") or "other", []).append(entry["name"])
    lines = [f"SOUNDS    {len(entries)} bundled 48 kHz SFX stems for `edit.audio.sfx[].kind` (never use kit SFX in `diegetic_only`/`none` styles):"]
    for cat in sorted(grouped):
        stems = ", ".join(f"`{s}`" for s in sorted(grouped[cat]))
        lines.append(f"          {cat}: {stems}")
    return "\n".join(lines)


def _direction_axes_block() -> str:
    """Declarative `direction` axes supported on `video` and `presenter` items from `config/models.yaml`."""
    axes = data.direction_axes()
    if not axes:
        return ""
    bits = [
        f"`{axis}` ({'|'.join(spec['choices'])}; default `{spec['default']}`)"
        for axis, spec in axes.items()
    ]
    return "DIRECTION Optional `direction` object on `video`/`presenter` items: " + " · ".join(bits) + "."


def _models(example: dict | None) -> str:
    kinds = list(dict.fromkeys(item["job"] for item in (example or {}).get("items", ()) if item.get("job") in plans.PAID)) or ["image"]
    lines = []
    for job in kinds:
        name = data.default_model(plans.PAID[job])
        record = data.model(name) or {}
        makes = record.get("makes") or {}
        shapes = ", ".join((makes.get("sizes") or {}) or makes.get("shapes") or ()) or "as its record says"
        made = [f"shapes {shapes}"]
        if makes.get("seconds"):
            made.append(f"lengths {jobs.lengths_said(sorted(makes['seconds']))}")
        if makes.get("resolutions"):
            made.append(f"qualities {', '.join(makes['resolutions'])}")
        made.append(f"at most {files.most_pictures(record)} bound picture(s)")
        prices = ", ".join(_price(key, value) for key, value in record.items() if key.startswith("usd_"))
        lines.append(f"MODEL     an item of the job `{job}` is made by `{name}` unless the plan sets `model`: "
                     f"{'; '.join(made)}{'; ' + prices if prices else ''}. A plan holds no price: the estimate does.")
    return "\n".join(lines)


def _price(key: str, value) -> str:
    per = key.removeprefix("usd_").replace("_", " ")
    if isinstance(value, dict):
        return f"{per} " + ", ".join(f"${price} at {at}" for at, price in value.items())
    return f"{per} ${value}"


def _fields(*, static: bool = False) -> str:
    def listed(schema: dict) -> str:
        need = schema.get("required", [])
        return ", ".join(f"`{key}`{'' if key in need else ' (optional)'}" for key in schema["properties"])
    lines = [f"PLAN HEAD {listed(files.PLAN)}. `version` is {files.PLAN_VERSION}. No other field: no price, no path, no prompt, "
             "no colour, no typeface, no pixel."]
    for job, schema in files.ITEMS.items():
        if static and job not in ("image", "panel"):
            continue
        lines.append(f"ITEM      `{job}`: {listed(schema)}")
    lines.append("          `seen` says what is in the frame and names each asset of `assets` by its name, never describing "
                 "it, and says nothing about the look. `shape` is a ratio that the model makes. A word between two "
                 "asterisks in a line of `words` carries it.")
    hr = data.hook_rules()
    if hr:
        goals = "|".join(str(g) for g in (hr.get("goals") or ()))
        stages = "|".join(str(s) for s in (hr.get("awareness_stages") or ()))
        stage_bit = f", `awareness_stage` ({stages})" if stages else ""
        formulas = "|".join(str(f) for f in (hr.get("formulas") or ()))
        mechs = ", ".join(str(m) for m in (hr.get("hook_mechanisms") or ()))
        triggers = ", ".join(str(t) for t in (hr.get("share_triggers") or ()))
        axes = ", ".join(str(a) for a in (hr.get("rubric_axes") or ()))
        gates = ", ".join(str(g) for g in (hr.get("hard_gates") or ()))
        cont = ", ".join(str(c) for c in (hr.get("continuity_required_fields") or ()))
        lines.append(
            f"BRIEF     Optional `plan.brief` object (checked pre-spend on `plan` `action: check`): "
            f"`topic`, `goal` ({goals}){stage_bit}, `formula` ({formulas}), `hook_kind`, `hook_mechanism` ({mechs}), "
            f"`share_triggers` ([{triggers}]), `frame0_text` (<=6 words, adds to spoken hook), `payoff_beat`, "
            f"`hook_rubric` ({{{axes}}} each 0..2; hard gates >=1: {gates}), `staged_openers` (>=3 objects with `visual`, `spoken`, `on_screen_text`), "
            f"`verified_facts`, `reference_transcript` (4-word copy test), `continuity` ([{{{cont}}}])."
        )
    return "\n".join(lines)


def _board_facts(ws: Workspace, board_id: str) -> str:
    shown = status.view(ws, board_id)
    style = shown["items"][0]
    said = {"approved": "approved", "stale": "changed after it was approved"}.get(style["state"], "not approved")
    if style["waits"] == "decision":
        said = (f"round {style['rounds'][-1]['round']} waits for the person's decision; a plan is checked in it, and the "
                "run asks the person for the style and the price at once")
    assets = []
    for item in shown["items"][1:]:
        vsum = (item.get("visual_meta") or {}).get("summary") if isinstance(item.get("visual_meta"), dict) else ""
        extra_v = f" [{vsum}]" if vsum else ""
        assets.append(f"`{item['id']}` ({item['kind']}, {item['state']}: {item['title']}{extra_v})")
    return (f"BOARD     `{board_id}` ({shown['board']['name']}). Style: {said}. Assets: "
            f"{'; '.join(assets) if assets else 'none: an image item then names no assets, and a panel places no exact file'}. "
            "A plan names only approved assets, by their ids.")


def _derived_pack_slug(raw) -> str:
    if isinstance(raw, dict) and isinstance(raw.get("pack"), str) and raw["pack"].strip():
        return raw["pack"].strip()
    if isinstance(raw, str) and raw.strip():
        return raw.split("@", 1)[0].strip()
    return ""


def _board_style_slug(ws: Workspace, board_id: str) -> str:
    """Resolve the active board's derived style slug from lineage.json, style.md, or board.json."""
    try:
        board_doc = files.board(ws, board_id)
    except Exception:
        return ""
    style_path = files.style_file(ws, board_id)
    lineage_path = style_path.parent / "lineage.json"
    if lineage_path.is_file():
        try:
            lin = ws.read_json(lineage_path)
            if isinstance(lin, dict) and (slug := _derived_pack_slug(lin.get("derived_from"))):
                return slug
        except Exception:
            pass
    if style_path.is_file():
        try:
            head = data.parse(style_path)
            if isinstance(head, dict):
                if (slug := _derived_pack_slug(head.get("derived_from"))):
                    return slug
                if isinstance(head.get("style"), str) and head["style"].strip():
                    return head["style"].strip()
        except Exception:
            pass
    if (slug := _derived_pack_slug(board_doc.get("derived_from"))):
        return slug
    return str(board_doc.get("style") or "").strip()


def _safe_slug(slug: str) -> bool:
    return bool(slug) and "/" not in slug and "\\" not in slug and ".." not in slug and not slug.startswith(".")


def _read_json_dict(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError):
        return None


def _reference_blueprint_summary(ws: Workspace, board_id: str) -> str:
    """Expose a compact `reference_blueprint.json` summary when present for the board's style."""
    slug = _board_style_slug(ws, board_id)
    candidates: list[Path] = [ws.path("boards", board_id, "reference_blueprint.json")]
    if _safe_slug(slug):
        candidates.append(data.data_root() / "_library" / "style_research" / slug / "reference_blueprint.json")
        candidates.append(data.packs_dir() / "styles" / slug / "reference_blueprint.json")

    bp_path: Path | None = None
    doc: dict | None = None
    for cand in candidates:
        parsed = _read_json_dict(cand)
        if parsed is not None:
            bp_path = cand
            doc = parsed
            break
    if doc is None or bp_path is None:
        return ""

    bp = doc.get("blueprint") if isinstance(doc.get("blueprint"), dict) else {}
    accepted_raw = doc.get("accepted_count")
    if isinstance(accepted_raw, int) and not isinstance(accepted_raw, bool):
        accepted_count = accepted_raw
    else:
        acc_list = doc.get("accepted_references") or doc.get("accepted") or ()
        accepted_count = len(acc_list) if isinstance(acc_list, list) else 0

    audio_dna = doc.get("audio_dna") if isinstance(doc.get("audio_dna"), dict) else (
        bp.get("audio_dna") if isinstance(bp.get("audio_dna"), dict) else _read_json_dict(bp_path.parent / "audio_dna.json")
    )
    has_metrics = bool(
        bp
        or audio_dna
        or any(doc.get(k) is not None for k in ("target_wpm", "spoken_wpm_estimate", "avg_cut_interval_s", "hook_window_s", "hook_mechanic", "hook_style"))
    )
    if accepted_count <= 0 and not has_metrics:
        return ""

    wpm = (
        doc.get("target_wpm")
        or bp.get("spoken_wpm_estimate")
        or bp.get("target_wpm")
        or ((audio_dna or {}).get("spoken_wpm") if isinstance(audio_dna, dict) else None)
        or ((audio_dna or {}).get("wpm") if isinstance(audio_dna, dict) else None)
    )
    avg_cut = doc.get("avg_cut_interval_s") or bp.get("avg_cut_interval_s")
    if avg_cut is None and isinstance(bp.get("beat_map"), list) and bp["beat_map"]:
        durs = [
            float(b["t1_s"]) - float(b["t0_s"])
            for b in bp["beat_map"]
            if isinstance(b, dict)
            and isinstance(b.get("t0_s"), (int, float))
            and isinstance(b.get("t1_s"), (int, float))
            and float(b["t1_s"]) > float(b["t0_s"])
        ]
        if durs:
            avg_cut = round(sum(durs) / len(durs), 1)
    hook_win = doc.get("hook_window_s") or bp.get("hook_window_s")
    hook_style = str(doc.get("hook_style") or bp.get("hook_mechanic") or doc.get("hook_mechanic") or "").strip()
    if len(hook_style) > 120:
        hook_style = hook_style[:117].rstrip() + "..."

    measured = doc.get("status") == "measured_only"
    bits: list[str] = ["measured only" if measured else f"accepted={accepted_count}"]
    if measured:
        bits.append(f"{len(doc.get('measurements') or [doc])} distinct Reference(s)")
        bits.append(f"primary {bp.get('cuts_per_min')} cuts/min, median shot {bp.get('median_shot_s')}s")
    clone_mode = str(doc.get("clone_mode") or bp.get("clone_mode") or "").strip()
    if clone_mode:
        bits.append(f"mode={clone_mode}")
    framing_mode = str(doc.get("framing_mode") or bp.get("framing_mode") or "").strip()
    if framing_mode:
        bits.append(f"framing={framing_mode}")
    if isinstance(wpm, (int, float)) and not isinstance(wpm, bool):
        bits.append(f"target WPM {round(float(wpm))}")
    if isinstance(avg_cut, (int, float)) and not isinstance(avg_cut, bool):
        bits.append(f"avg cut {float(avg_cut):.1f}s")
    if isinstance(hook_win, (int, float)) and not isinstance(hook_win, bool):
        h_label = f"hook {float(hook_win):.1f}s"
        if hook_style:
            h_label += f" ({hook_style})"
        bits.append(h_label)
    elif hook_style:
        bits.append(f"hook ({hook_style})")
    raw_beats = bp.get("beat_map") if isinstance(bp.get("beat_map"), list) else doc.get("beat_map")
    if measured and bp.get("cut_times_s"):
        bits.append("shot boundaries (s) " + ", ".join(str(t) for t in bp["cut_times_s"]))
        if bp.get("cuts_truncated"):
            bits.append("partial cut list")
    elif isinstance(raw_beats, list) and raw_beats:
        beat_tags: list[str] = []
        for b in raw_beats[:8]:
            if not isinstance(b, dict):
                continue
            t0, t1 = b.get("t0_s"), b.get("t1_s")
            role = str(b.get("role") or b.get("label") or b.get("shot") or "").strip()
            if isinstance(t0, (int, float)) and isinstance(t1, (int, float)):
                span = f"{float(t0):.1f}-{float(t1):.1f}s"
                beat_tags.append(f"{span} {role}".strip() if role else span)
            elif role:
                beat_tags.append(role)
        if beat_tags:
            more = f" (+{len(raw_beats) - len(beat_tags)} more)" if len(raw_beats) > len(beat_tags) else ""
            bits.append("beats: " + ", ".join(beat_tags) + more)

    audio_parts: list[str] = []
    if isinstance(audio_dna, dict) and audio_dna:
        lufs = audio_dna.get("integrated_lufs") if audio_dna.get("integrated_lufs") is not None else audio_dna.get("lufs")
        if isinstance(lufs, (int, float)) and not isinstance(lufs, bool):
            audio_parts.append(f"{float(lufs):.1f} LUFS")
        ratio = audio_dna.get("voice_to_bgm_db")
        if isinstance(ratio, (int, float)) and not isinstance(ratio, bool):
            audio_parts.append(f"voice/BGM {float(ratio):+.1f} dB")
        bpm = audio_dna.get("bpm") or audio_dna.get("tempo_bpm")
        if isinstance(bpm, (int, float)) and not isinstance(bpm, bool):
            estimate = " estimated" if audio_dna.get("tempo_source") == "spectral_estimate" else ""
            audio_parts.append(f"{round(float(bpm))} BPM{estimate}")
        elif measured and audio_dna.get("has_audio"):
            audio_parts.append("tempo unresolved, verify by ear")
        levels = audio_dna.get("relative_levels_db")
        if isinstance(levels, list) and len(levels) == 8 and all(type(x) in (float, int) and -60 <= x <= 10 for x in levels):
            audio_parts.append("mix dB relative to average by eighth: " + ", ".join(f"{x:+.1f}" for x in levels))
        arch = audio_dna.get("archetype") or audio_dna.get("audio_archetype")
        if isinstance(arch, str) and arch.strip():
            audio_parts.append(arch.strip())
        vreg = audio_dna.get("vocal_register")
        if isinstance(vreg, str) and vreg.strip() and vreg != "unknown":
            audio_parts.append(f"vocal={vreg.strip()}")
    elif isinstance(bp.get("music_mood"), str) and bp["music_mood"].strip():
        audio_parts.append(bp["music_mood"].strip())
    if audio_parts:
        bits.append("Audio DNA: " + ", ".join(audio_parts))

    label = board_id if measured else str(doc.get("slug") or slug or board_id)
    out_lines = [f"BLUEPRINT Reference blueprint for `{label}`: {' · '.join(bits)}."]
    if measured:
        out_lines.append("          Match rhythm with original words and Cast. Confirm sampled geometry and sound. "
                         "Read the Board's Manner and Playbook for approved choices.")
        if len(doc.get("measurements") or []) > 1:
            out_lines.append("          Series Manner suggestion: " + json.dumps(doc.get("manner_patch") or {}))

    framing = doc.get("framing") if isinstance(doc.get("framing"), dict) else {}
    if framing.get("median_eye_y_pct") is not None:
        split = (f", split_y={framing['split_y']} with face {framing.get('face_side')} "
                 f"in {framing.get('split_samples')}/{framing.get('samples')} samples" if framing.get("split_y") else "")
        out_lines.append(f"          Observed eyes at median {framing['median_eye_y_pct']}% of frame{split}. "
                         "Respect delivery safe zones.")
    motion = doc.get("camera_motion") if isinstance(doc.get("camera_motion"), dict) else {}
    if motion.get("mean_flow_px") is not None:
        out_lines.append(f"          Optical flow {motion['mean_flow_px']}px mean at {motion.get('sample_width_px')}px "
                         f"width per {motion.get('sample_interval_s')}s, {motion.get('static_frame_pct')}% static. "
                         "Subject motion can contribute.")

    # Blueprint v2 structured details (Visual Look, Caption Band, Swappable Slots, Stays Behind, Skeleton)
    vl = doc.get("visual_look") if isinstance(doc.get("visual_look"), dict) else {}
    if vl.get("frames"):
        hexes = ", ".join(str(x) for x in (vl.get("dominant_hexes") or ())[:4])
        out_lines.append(
            f"          Visual Look: {vl.get('surface_polarity', 'dark')}, luma={vl.get('luma')}, "
            f"contrast={vl.get('contrast')}, warmth={vl.get('warmth')}" + (f", hexes=[{hexes}]" if hexes else "")
        )
    cb = doc.get("caption_band") if isinstance(doc.get("caption_band"), dict) else {}
    if cb.get("detected"):
        out_lines.append(
            f"          Caption Band: {cb.get('region')} (y={cb.get('y_top_pct')}-{cb.get('y_bottom_pct')}%, "
            f"~{cb.get('median_line_height_px')}px)"
        )
    raw_slots = doc.get("swappable_slots")
    if isinstance(raw_slots, list) and raw_slots:
        slot_bits: list[str] = []
        for sl in raw_slots[:8]:
            if not isinstance(sl, dict):
                continue
            t0, t1 = float(sl.get("t_start") or 0.0), float(sl.get("t_end") or 0.0)
            s_lbl = str(sl.get("label") or sl.get("kind") or "slot").strip()
            s_mode = str(sl.get("default_mode") or "ai_writes").strip()
            slot_bits.append(f"[{t0:.1f}-{t1:.1f}s] {s_lbl} ({s_mode})")
        if slot_bits:
            extra_s = f" (+{len(raw_slots) - len(slot_bits)} more)" if len(raw_slots) > len(slot_bits) else ""
            out_lines.append("          Swappable Slots: " + "; ".join(slot_bits) + extra_s)
    stays = doc.get("stays_behind")
    if isinstance(stays, list) and stays:
        clean_stays = [str(s).strip() for s in stays[:6] if str(s).strip()]
        if clean_stays:
            out_lines.append("          Stays Behind (DO NOT COPY): " + "; ".join(clean_stays))
    steal = doc.get("steal_for_brand") if isinstance(doc.get("steal_for_brand"), dict) else {}
    skel = str(steal.get("reusable_skeleton") or "").strip()
    if skel:
        out_lines.append(f"          Reusable Skeleton: {skel[:220]}")
    prim = doc.get("primary_reference") if isinstance(doc.get("primary_reference"), dict) else {}
    rel_vid = str(prim.get("local_video") or "").strip()
    if rel_vid and not Path(rel_vid).is_absolute() and bp_path.parent == ws.path("boards", board_id):
        if (bp_path.parent / rel_vid).is_file():
            out_lines.append(f"          Reference Clip (`against_ref`): boards/{board_id}/{rel_vid}")

    return "\n".join(out_lines)


def _example(ws: Workspace, fmt: dict, board_id: str | None) -> dict | None:
    """The format's example plan, made the board's own: its id, and only assets that the board
    has approved, the exact files on a panel and the drawn ones in a picture."""
    found = None
    if board_id and fmt.get("kind") == "video":
        board_rec = files.board(ws, board_id)
        if plans.board_production_grammar(ws, board_rec, plans._board_manner(ws, board_rec)) == "code_animation":
            found = EXAMPLE_CODE.search(fmt["body"])
    if not found:
        found = EXAMPLE.search(fmt["body"])
    if not found:
        return None
    plan = json.loads(found.group(1))
    if not board_id:
        return plan
    plan = copy.deepcopy(plan)
    plan["board"] = board_id
    shown = status.view(ws, board_id)
    approved = {item["id"]: item for item in shown["items"][1:] if item["state"] == "approved"}
    for item in plan.get("items", ()):
        exact = item.get("job") == "panel"
        kept = [name for name in item.get("assets", ()) if name in approved and (approved[name]["kind"] == files.EXACT) == exact]
        kept = kept or [name for name, asset in approved.items() if (asset["kind"] == files.EXACT) == exact][:1 if exact else 0]
        if kept:
            item["assets"] = kept
        else:
            item.pop("assets", None)
    return plan


def _plan(ws: Workspace, plan: dict | None, board_id: str | None) -> str:
    if plan is None:
        return ""
    said = "the ids of its board and its assets are made up: use your own"
    if board_id:
        checked = plans.check(ws, plan)
        said = "it passes the check on this board as the board is now" if not checked["errors"] else \
            "on this board as it is now the check says: " + "; ".join(f"{e['field']}: {e['rule']}" for e in checked["errors"][:3])
    return (f"PLAN      One plan of this format ({said}). Put the person's own subject and words in it:\n"
            f"{json.dumps(plan, ensure_ascii=False)}")
