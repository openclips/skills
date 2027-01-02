"""Deterministic Offline Seam-Gate Linter for Video Timelines & HTML/CSS/GSAP Scenes.

Catches visual seam bugs at `$0` before Chromium renders a single frame:
1. White-flash guard (`seam_transparent_root`): `#root` / `body` must carry an opaque ground
   unless explicitly marked `data-transparent-overlay="true"`.
2. Vector Law continuity (`seam_vector_law`): consecutive animated scenes across a seam must
   preserve axis, direction sign (including Z scale-sign), and mirrored ease polarity
   (`*.in` exit -> `*.out` enter) when motion vectors are declared.
3. Dead-frame gap guard (`seam_dead_gap`): catches 1-15 frame (`0.015s < gap < 0.50s`) empty
   visual gaps between consecutive visual clips that flash black or white.
4. Track/band collision guard (`seam_overlay_collision`): catches overlapping concurrent overlays
   or widgets competing for the same vertical screen band.
5. Offline & seek-safety guards (`seam_external_load`, `seam_nondeterministic_js`,
   `seam_idle_wobble`, `seam_per_frame_noise`, `seam_machine_font`).

It also runs the Taste lint: `$0` warnings (never errors) about what a scene draws, read from the
scene's markup and the timeline alone. They flag the usual marks of a machine-made film so that a
person looks before money or a render is spent:
6. `taste_synthetic_picture`: a scene with no real picture (`<img>`, `<video>`, SVG `<image>`, a
   raster `url(...)`) that draws more than `TASTE_MAX_DRAWN_SHAPES` shapes (SVG shapes, CSS
   gradients, CSS-drawn boxes). Opt in with `data-allow-illustration="true"`.
7. `taste_glass_glow`: `backdrop-filter: blur`, gradient-filled type (`background-clip: text`) or a
   coloured glow `text-shadow`. Opt in with `data-allow-glass="true"`. A dark legibility shadow
   never fires.
8. `taste_fake_control`: a button or pill whose words tell the viewer what to do ("Tell us in the
   comments") outside the end card (`is_end_card`, or `data-end-card="true"`).
9. `taste_text_count`: more text elements than one clean editorial screen holds
   (`TASTE_MAX_TEXT_ELEMENTS`; `TASTE_MAX_UI_TEXT_ELEMENTS` for a rebuilt product screen). Captions,
   hidden elements and repeated data rows do not count.
10. `taste_medium_mix`: the timeline goes back and forth between full-screen footage and
    full-screen drawn scenes more than `TASTE_MAX_MEDIUM_SWITCHES` times.
11. `taste_placeholder_art`: a beat mounts a widget that its caller names as placeholder art
    (`placeholder_widgets`).
12. `taste_read_time`: a beat, the end card, or a caption of a film with no voice leaves before a
    viewer can read its words once, at `READ_CHARS_PER_S`. A rebuilt product screen never fires.

Level 0 `core/` module: pure stdlib only, zero hardcoded providers/models/styles/widgets/fonts.
"""
from __future__ import annotations

import html as html_lib
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

# External resource URL patterns inside HTML/CSS attributes or rules
_EXTERNAL_URL_RE = re.compile(
    r"""(?:(?:src|href)\s*=\s*["']\s*(?:https?:|//)|@import\s+(?:url\()?["']?\s*(?:https?:|//)|url\(\s*["']?\s*(?:https?:|//))""",
    re.I,
)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)
_STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.I | re.S)
_NONDET_JS_RE = re.compile(r"\b(?:Math\.random|Date\.now|requestAnimationFrame)\s*\(|new\s+Date\s*\(")
# A number that counts on the screen: a clock, a sum with its thousands, or a rounded value written anew in each frame.
_WRITES_TEXT_RE = re.compile(r"\b(?:textContent|innerText|innerHTML)\b|\bfillText\s*\(")
_COUNTS_RE = re.compile(
    r"""\.toLocaleString\s*\(|:(?:["'`]\s*\+|\$\{)[^;\n]{0,60}\.padStart\s*\("""
    r"""|(?:\b(?:textContent|innerText|innerHTML)\s*=|\bfillText\s*\()[^;\n]*(?:\.toFixed\s*\(|\bMath\.(?:round|floor|ceil)\s*\()"""
    r"""|\b(\w+)\s*=\s*Math\.(?:round|floor|ceil)\s*\([^;\n]*[;\n][^}]{0,200}?(?:\b(?:textContent|innerText|innerHTML)\s*=\s*|\bfillText\s*\(\s*)(?:String\s*\(\s*)?\1\b"""
)
_EVEN_DIGITS_RE = re.compile(r"""\btabular-nums\b|["']tnum["']|\.digits\s*\(|\bmeasureText\(\s*["'][08]["']""")
_WOBBLE_JS_RE = re.compile(r"\brepeat\s*:\s*-1\b|\byoyo\s*:\s*true\b")
_WOBBLE_CSS_RE = re.compile(r"\banimation(?:-iteration-count)?\s*:[^;}]*\binfinite\b", re.I)
_NOISE_BLOAT_RE = re.compile(
    r"(?:setAttribute\s*\(\s*['\"]seed['\"]|feTurbulence[^>]*(?:animate|seed\s*=\s*['\"]\s*\$\{)|createImageData\s*\()",
    re.I | re.S,
)
_TRANSPARENT_ROOT_RE = re.compile(
    r"(?:#root|html|body|\.stage|\.scene)\s*\{[^}]*background(?:-color)?\s*:\s*(?:transparent|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0+)?\s*\))",
    re.I | re.S,
)
_OPAQUE_GROUND_RE = re.compile(
    r"(?:#root|html|body|\.stage|\.scene|\[data-composition\])\s*\{[^}]*background(?:-color)?\s*:\s*(?!transparent\b|none\b|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0+)?\s*\))[^;}]+",
    re.I | re.S,
)
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
_MACHINE_FONT_RE = re.compile(
    r"\b(?:arial|helvetica|times\s+new\s+roman|segoe\s+ui|-apple-system|blinkmacsystemfont|system-ui|georgia|verdana|tahoma|courier\s+new)\b",
    re.I,
)
_DATA_ATTR_RE = re.compile(r'data-(exit|enter)-(axis|dir|ease)\s*=\s*["\']([^"\']+)["\']', re.I)

_VALID_AXES = frozenset({"x", "y", "z"})
_DEAD_GAP_MIN_S = 0.015
_DEAD_GAP_MAX_S = 0.50
_SEAM_TOUCH_MAX_S = 0.12
_OVERLAP_MIN_S = 0.15

# --- Taste lint: thresholds ---------------------------------------------------------------------------
TASTE_MAX_DRAWN_SHAPES = 12        # drawn shapes that one scene with no real picture may hold
TASTE_MAX_TEXT_ELEMENTS = 5        # text elements of one editorial screen, besides the caption
TASTE_MAX_UI_TEXT_ELEMENTS = 14    # text elements of one rebuilt product screen
TASTE_MAX_MEDIUM_SWITCHES = 2      # switches between full-screen footage and full-screen drawn scenes
_TASTE_SAME_SHAPE_CAP = 3          # one repeated primitive (the bars of a chart) counts this often at most
_TASTE_DATA_ROW_MIN = 3            # this many text elements of one kind are the rows of one list or chart
READ_CHARS_PER_S = 20.0            # the upper reading speed of subtitles for adults
READ_WIDE_CHARS_PER_S = 9.0        # the same for Chinese, Japanese and Korean, where one character is more of a word
READ_FIND_S = 0.3                  # the time the eye takes to find new words and for them to come in
READ_GLANCE_CHARS = 12             # a word or a price this short is seen at a glance
READ_SHORT_BY = 0.2                # the share of the reading time that may be missing: viewers skim the last words
LAST_REVEAL_RE = re.compile(r'data-last-reveal\s*=\s*["\']([0-9]+(?:\.[0-9]+)?)["\']', re.I)
LAST_REVEAL_READ_S = 1.5           # how long the last thing that comes into a scene is seen at least
_TASTE_MIN_SEGMENT_S = 0.3         # a shorter stretch of the timeline is a transition, and no screen
_TASTE_CONTROL_TEXT_MAX = 90       # a control's words are short

_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_DECLARATION_RE = re.compile(r"<[!?][^>]*>")   # a doctype or a processing instruction: no element, no text
_SCRIPT_OR_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_INLINE_STYLE_RE = re.compile(r"""\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_CLASS_ATTR_RE = re.compile(r"""\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_SRC_ATTR_RE = re.compile(r"""\b(?:src|href|xlink:href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_IMG_TAG_RE = re.compile(r"<(?:img|image)\b[^>]*>", re.I)
_MOVING_MEDIA_RE = re.compile(r"<(?:video|picture)\b", re.I)
_RASTER_URL_RE = re.compile(
    r"""url\(\s*["']?[^)"']+\.(?:jpe?g|png|webp|avif|gif|bmp|mp4|webm|mov|m4v)(?:[?#][^)"']*)?["']?\s*\)""", re.I)
_SVG_SHAPE_RE = re.compile(r"<(path|circle|ellipse|rect|polygon|polyline|line)\b([^>]*)>", re.I)
_JS_SHAPE_RE = re.compile(
    r"""createElementNS\s*\([^)]*["'](?:path|circle|ellipse|rect|polygon|polyline|line)["']\s*\)""", re.I)
_GRADIENT_RE = re.compile(r"(?:repeating-)?(?:linear|radial|conic)-gradient\s*\(", re.I)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.S)
_CSS_SHAPE_RE = re.compile(r"\b(?:border(?:-[a-z-]+)?-radius|clip-path)\s*:", re.I)
_CSS_PAINT_RE = re.compile(
    r"\b(?:background(?:-color|-image)?|border(?:-(?:top|right|bottom|left))?|box-shadow)\s*:\s*(?!none\b|transparent\b|0\b)",
    re.I)
_CSS_BOX_RE = re.compile(r"(?:^|[;\s{])(?:width|height|inset|aspect-ratio)\s*:", re.I)
_CSS_TYPE_RE = re.compile(
    r"\b(?:font(?:-[a-z-]+)?|line-height|letter-spacing|text-align|text-transform|padding(?:-[a-z-]+)?)\s*:", re.I)
_CSS_EMPTY_CONTENT_RE = re.compile(r"""\bcontent\s*:\s*(?:""|'')""")
_BACKDROP_BLUR_RE = re.compile(r"\b(?:-webkit-)?backdrop-filter\s*:\s*[^;}]*\bblur\s*\(", re.I)
_CLIP_TEXT_RE = re.compile(r"\b(?:-webkit-)?background-clip\s*:\s*text\b", re.I)
_TEXT_SHADOW_RE = re.compile(r"\btext-shadow\s*:\s*([^;}]+)", re.I)
_CSS_LENGTH_RE = re.compile(r"(-?\d*\.?\d+)(px|rem|em|vmin|vmax|vw|vh|cqmin|cqmax|cqw|cqh|pt)?(?![\w%.])", re.I)
_CSS_FUNC_RE = re.compile(r"[a-z-]+\((?:[^()]|\([^()]*\))*\)", re.I)
_HEX_COLOUR_RE = re.compile(r"#([0-9a-f]{3,8})\b", re.I)
_RGB_COLOUR_RE = re.compile(r"rgba?\(\s*(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)[\s,]+(\d+(?:\.\d+)?)", re.I)
_HSL_COLOUR_RE = re.compile(r"hsla?\(\s*-?\d+(?:\.\d+)?(?:deg)?[\s,]+(\d+(?:\.\d+)?)%[\s,]+(\d+(?:\.\d+)?)%", re.I)
_GLOW_TOKEN_RE = re.compile(r"accent|glow|neon|brand|primary|highlight|currentcolor", re.I)
_DARK_TOKEN_RE = re.compile(r"black|shadow|shade|scrim|ink|base|dark|transparent", re.I)
_GLOW_NAMED_RE = re.compile(
    r"\b(?:white|cyan|aqua|magenta|fuchsia|lime|yellow|gold|orange|red|pink|hotpink|deeppink|violet|purple|blue|"
    r"dodgerblue|deepskyblue|turquoise|springgreen|chartreuse|orangered|tomato|crimson)\b", re.I)
_END_CARD_MARK_RE = re.compile(r"""\bdata-end-card\s*=\s*["']true["']""", re.I)
_END_CARD_WORDS = frozenset({"end_card", "end-card", "endcard", "end_frame", "end-frame", "endframe"})
_END_CARD_ID_RE = re.compile(r"^(?:end[-_ ]?(?:card|frame)|outro)(?:[-_ ]?\d+)?$", re.I)
_CONTROL_CLASS_RE = re.compile(r"(?:^|[\s_-])(?:btn|button|cta|pill|chip)(?:$|[\s_-])", re.I)
_CONTROL_ROLE_RE = re.compile(r"""\brole\s*=\s*["']button["']""", re.I)
_CSS_PADDING_RE = re.compile(r"\bpadding(?:-[a-z-]+)?\s*:", re.I)
# What a film tells its viewer to do, in English and in Bosnian/Croatian/Serbian/Montenegrin. A product's own
# interface ("Sign in", "Add to cart") is no such prompt: it is rebuilt from a real screen.
_VIEWER_PROMPT_RE = re.compile(
    r"\b(?:tell\s+us|let\s+us\s+know|comments?\s+below|in\s+the\s+comments?|drop\s+(?:a|your)\s+comment|comment\s+(?:below|now|here)|"
    r"link\s+in\s+(?:the\s+)?bio|swipe\s+(?:up|left|right)|tap\s+(?:to|the|here|for|below)|click\s+(?:the|here|below|to)|"
    r"follow\s+(?:us|for|me)|like\s*(?:,|and|&)\s*(?:share|subscribe|follow)|subscribe|save\s+this|share\s+this|"
    r"double[-\s]tap|dm\s+us|message\s+us|"
    r"u\s+komentar(?:ima|e|u)|pi[sš]i(?:te)?\s+(?:nam\s+)?u\s+komentar|javi(?:te)?\s+nam|link\s+u\s+(?:opisu|biografiji|bio)|"
    r"zaprati(?:te)?|klikni(?:te)?\s+(?:na\s+)?(?:link|ovdje|ovde)|prevuci(?:te)?\s+(?:na)?gore|podijeli(?:te)?|podeli(?:te)?)\b",
    re.I)
_ROUNDED_RE = re.compile(r"\bborder(?:-[a-z-]+)?-radius\s*:\s*(?!0[a-z%]*\s*(?:[;}]|$))", re.I)   # any corner that is not square
_UNSEEN_ATTRS_RE = re.compile(
    r"""\baria-hidden\s*=\s*["']true["']|(?:^|\s)hidden(?=\s|=|$)|\bdata-caption\b|"""
    r"""\bclass\s*=\s*["'][^"']*(?<![\w-])(?:captions?|subtitles?|sr-only|visually-hidden)(?![\w-])[^"']*["']""",
    re.I)
_UNSEEN_TAGS = frozenset({"head", "title", "desc", "metadata", "defs", "noscript", "datalist"})
_TOKEN_RE = re.compile(r"<(/?)([a-zA-Z][\w:-]*)\b([^>]*?)(/?)>|([^<]+)", re.S)
_INLINE_TAGS = frozenset({"span", "b", "i", "em", "strong", "u", "s", "mark", "small", "sup", "sub", "br", "wbr", "a",
                          "abbr", "cite", "code", "kbd", "q", "time", "tspan", "font", "bdi", "bdo"})
_VOID_TAGS = frozenset({"br", "wbr", "hr", "img", "input", "meta", "link", "source", "track", "area", "col", "embed"})
_ROW_TAGS = frozenset({"li", "tr", "td", "th", "dt", "dd", "option", "text"})   # `text`: the SVG labels of a chart
_PANEL_OPEN_RE = re.compile(
    r"<(?:div|section|article)\b[^>]*(?:"
    r"\bdata-(?:panel|step|screen|slide|phase|stage|beat|cue)\b|"
    r"""\bclass\s*=\s*["'][^"']*\b(?:panel|step|screen|slide|phase|stage|beat-panel|cue-panel)\b[^"']*["']"""
    r")[^>]*>",
    re.I,
)
# A scene that says it rebuilds a product's own screen: its boxes and buttons are that interface.
_UI_DECLARED_RE = re.compile(
    r"(?:"
    r"\bdata-ui-mockup\b|"
    r"""\bdata-scene-type\s*=\s*["']ui["']|"""
    r"""\bclass\s*=\s*["'][^"']*\b(?:ui-window|app-frame|app-window|phone-ui|phone-frame|browser-frame|checkout-ui|"""
    r"""dashboard-ui|mockup-window|erp-ui|pos-ui|wallet-ui)\b[^"']*["']"""
    r")",
    re.I,
)
_UI_INPUT_RE = re.compile(r"<(?:button|input|select|textarea)\b", re.I)
_JS_MEDIA_RE = re.compile(r"""createElement\s*\(\s*["'](?:img|video|picture)["']\s*\)|\bnew\s+Image\s*\(""", re.I)
_INLINE_RULE = "[style]"   # the selector under which a scene's inline styles are read as rules
_COVER_ZONES = frozenset({"full", "cover", "fullscreen"})
_SOLO_ZONES = frozenset({"room", "stage", "center", "middle", "mid"})


def _issue(code: str, severity: str, scene_id: str, message: str, fix: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "scene_id": scene_id,
        "message": message,
        "fix": fix,
    }
    if extra:
        out.update(extra)
    return out


def extract_html_vectors(html_text: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Parse optional `data-enter-*` and `data-exit-*` Vector Law attributes from an HTML scene."""
    enter: dict[str, Any] = {}
    exit_: dict[str, Any] = {}
    for side, key, raw_val in _DATA_ATTR_RE.findall(html_text or ""):
        target = enter if side.lower() == "enter" else exit_
        val = raw_val.strip().lower()
        if key.lower() == "axis" and val in _VALID_AXES:
            target["axis"] = val
        elif key.lower() == "dir":
            try:
                num = int(val)
                if num in (-1, 1):
                    target["dir"] = num
            except ValueError:
                if val in ("pos", "+", "in", "right", "down", "forward"):
                    target["dir"] = 1
                elif val in ("neg", "-", "out", "left", "up", "backward"):
                    target["dir"] = -1
        elif key.lower() == "ease" and val:
            target["ease"] = val
    return (enter or None), (exit_ or None)


def needs_external_timeline(html_text: str) -> bool:
    """Catch a direct call to an absent global in an otherwise self-contained scene."""
    if "gsap" not in html_text or re.search(r"<script\b[^>]*\bsrc\s*=", html_text, re.I):
        return False
    script = "\n".join(_SCRIPT_BLOCK_RE.findall(html_text))
    # Ignore comments, prose and code samples in strings. Leave locally bound or
    # feature-detected libraries alone. This is an authoring check, not a JS parser.
    js = re.sub(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`""",
                " ", script, flags=re.S)
    calls = re.sub(r"(?<![\w$.])(?:window\.)?gsap\s*\.\s*timeline\s*\(", "(", js)
    return calls != js and not re.search(r"\bgsap\b", calls)


# --- Taste lint: what one scene draws -----------------------------------------------------------------

def _marked(raw: str, name: str) -> bool:
    """Whether a scene opts in to something by a `data-...="true"` attribute."""
    return f'{name}="true"' in raw or f"{name}='true'" in raw


def _attr_value(match: re.Match | None) -> str:
    return next((g for g in match.groups() if g is not None), "") if match else ""


def _scene_parts(raw: str) -> tuple[str, str, str]:
    """A scene as `(markup, styles, scripts)`: the markup with no comment, style or script, every
    style sheet with every inline `style`, and every script."""
    clean = _COMMENT_RE.sub("", raw)
    styles = "\n".join(_STYLE_BLOCK_RE.findall(clean))
    scripts = "\n".join(_SCRIPT_BLOCK_RE.findall(clean))
    markup = _DECLARATION_RE.sub("", _SCRIPT_OR_STYLE_RE.sub("", clean))
    inline = "\n".join(f"{_INLINE_RULE}{{{_attr_value(m)}}}" for m in _INLINE_STYLE_RE.finditer(markup))
    return markup, f"{styles}\n{inline}", scripts


def has_real_media(html_text: str) -> bool:
    """Whether a scene shows a real picture: a photo, a film, or a raster file that its styles load.
    A vector file (a logo) is a drawing, and so is a `<canvas>`."""
    markup, styles, scripts = _scene_parts(str(html_text or ""))
    if _MOVING_MEDIA_RE.search(markup) or _RASTER_URL_RE.search(styles) or _JS_MEDIA_RE.search(scripts):
        return True
    for tag in _IMG_TAG_RE.findall(markup):
        src = _attr_value(_SRC_ATTR_RE.search(tag)).strip().lower()
        if not src:   # a script or the engine sets the file later
            return True
        if src.startswith("data:image/svg") or src.split("?")[0].split("#")[0].endswith(".svg"):
            continue
        return True
    return False


def _drawn_shapes(markup: str, styles: str, scripts: str) -> int:
    """How many shapes a scene draws: its SVG shapes, and each style rule that paints a shape (a
    gradient fill, a box with a radius or a clip path and a size of its own, an empty `::before` or
    `::after`). A rule counts once however many layers it paints, and a primitive repeated under
    one class (the bars of a chart) counts `_TASTE_SAME_SHAPE_CAP` times at most. A rule that sets
    type or padding holds words: it is a card or a pill, and no drawn shape."""
    kinds: dict[tuple[str, str], int] = {}
    for tag, attrs in _SVG_SHAPE_RE.findall(markup):
        css_class = " ".join(_attr_value(_CLASS_ATTR_RE.search(attrs)).split())
        low = tag.lower()
        if css_class:
            key = (low, css_class)
        elif low in ("rect", "line"):   # axis and bar primitives with no class of their own
            key = (low, "")
        else:
            key = (low, " ".join(attrs.split()))
        kinds[key] = kinds.get(key, 0) + 1
    count = sum(min(n, _TASTE_SAME_SHAPE_CAP) for n in kinds.values())
    count += len(_JS_SHAPE_RE.findall(scripts))
    for selector, body in _CSS_RULE_RE.findall(styles):
        if not selector.strip() or selector.strip().startswith("@"):
            continue
        if _GRADIENT_RE.search(body):
            count += 1
            continue
        if not _CSS_PAINT_RE.search(body) or _CSS_TYPE_RE.search(body):
            continue
        pseudo = ":before" in selector or ":after" in selector
        if (pseudo and _CSS_EMPTY_CONTENT_RE.search(body)) or (_CSS_SHAPE_RE.search(body) and _CSS_BOX_RE.search(body)):
            count += 1
    return count


def _length_px(number: str, unit: str | None) -> float:
    """A CSS length as rough pixels of a 1080 px wide frame: enough to tell a soft glow from a hairline."""
    value = abs(float(number))
    low = (unit or "px").lower()
    if low in ("rem", "em"):
        return value * 16.0
    if low == "pt":
        return value * 1.333
    if low in ("vmin", "vmax", "vw", "vh", "cqmin", "cqmax", "cqw", "cqh"):
        return value * 10.8
    return value


def _is_glow_colour(layer: str) -> bool:
    """Whether the colour of one shadow layer is a light or a colour (a glow), and not a dark legibility shadow."""
    low = layer.lower()
    if (found := _HEX_COLOUR_RE.search(low)):
        digits = found.group(1)
        if len(digits) in (3, 4):
            digits = "".join(ch * 2 for ch in digits[:3])
        red, green, blue = (int(digits[i:i + 2], 16) for i in (0, 2, 4))
        return max(red, green, blue) >= 110
    if (found := _RGB_COLOUR_RE.search(low)):
        return max(float(found.group(i)) for i in (1, 2, 3)) >= 110
    if (found := _HSL_COLOUR_RE.search(low)):
        return float(found.group(2)) >= 35.0
    if _GLOW_TOKEN_RE.search(low):
        return True
    if _DARK_TOKEN_RE.search(low):
        return False
    return bool(_GLOW_NAMED_RE.search(low))


def _glow_text_shadow(styles: str) -> str | None:
    """The first `text-shadow` that is a coloured glow: one soft coloured layer, or two stacked ones."""
    for found in _TEXT_SHADOW_RE.finditer(styles):
        value = found.group(1).strip()
        if value.lower().startswith(("none", "inherit", "initial", "unset")):
            continue
        soft = 0
        for layer in re.split(r",(?![^()]*\))", value):
            lengths = _CSS_LENGTH_RE.findall(_HEX_COLOUR_RE.sub(" ", _CSS_FUNC_RE.sub(" ", layer)))
            if len(lengths) < 3 or not _is_glow_colour(layer):
                continue
            blur = _length_px(*lengths[2])
            if blur >= 8.0:
                return " ".join(value.split())[:80]
            if blur >= 4.0:
                soft += 1
        if soft >= 2:
            return " ".join(value.split())[:80]
    return None


def _class_rules(styles: str) -> dict[str, str]:
    """The declarations that the styles give each class, joined."""
    rules: dict[str, str] = {}
    for selector, body in _CSS_RULE_RE.findall(styles):
        for name in re.findall(r"\.(-?[_a-zA-Z][\w-]*)", selector):
            rules[name] = f"{rules.get(name, '')};{body}"
    return rules


def _fake_controls(markup: str, styles: str) -> list[str]:
    """The words of each button-shaped element that tell the viewer what to do: a `<button>`, a
    `role="button"`, a class that names a control, or a box that its styles shape as a pill."""
    rules = _class_rules(styles)
    found: list[str] = []

    def shaped(tag: str, attrs: str) -> bool:
        if tag == "button" or _CONTROL_ROLE_RE.search(attrs):
            return True
        classes = _attr_value(_CLASS_ATTR_RE.search(attrs)).split()
        if any(_CONTROL_CLASS_RE.search(name) for name in classes):
            return True
        look = ";".join([_attr_value(_INLINE_STYLE_RE.search(attrs)), *(rules.get(name, "") for name in classes)])
        return bool(_ROUNDED_RE.search(look) and _CSS_PAINT_RE.search(look) and _CSS_PADDING_RE.search(look))

    open_tags: list[tuple[str, str, list[str]]] = []

    def close(index: int) -> None:
        for tag, attrs, parts in reversed(open_tags[index:]):
            words = " ".join(html_lib.unescape(" ".join(parts)).split())
            if (words and len(words) <= _TASTE_CONTROL_TEXT_MAX and _VIEWER_PROMPT_RE.search(words)
                    and shaped(tag, attrs) and words not in found):
                found.append(words)
        del open_tags[index:]

    for closing, name, attrs, self_closing, text in _TOKEN_RE.findall(markup):
        if text:
            for _, _, parts in open_tags:
                parts.append(text)
            continue
        tag = name.lower()
        if closing:
            for index in range(len(open_tags) - 1, -1, -1):
                if open_tags[index][0] == tag:
                    close(index)
                    break
        elif not self_closing and tag not in _VOID_TAGS:
            open_tags.append((tag, attrs, []))
    close(0)
    return found


def _text_runs(fragment: str) -> list[tuple[tuple[str, str], str]]:
    """The text elements of a piece of markup in order, each as `((tag, class), words)`. Words that
    only inline tags part are one element. A caption, a hidden element and a document's own title
    hold no text of the screen."""
    runs: list[tuple[tuple[str, str], str]] = []
    stack: list[tuple[str, str, bool, bool]] = []   # tag, class, unseen, an inline tag kept only because it is unseen
    open_run: tuple[str, str] | None = None
    words: list[str] = []

    def close_run() -> None:
        nonlocal open_run
        if open_run is not None:
            runs.append((open_run, " ".join("".join(words).split())))
            open_run = None
        words.clear()

    for closing, name, attrs, self_closing, text in _TOKEN_RE.findall(fragment):
        unseen = bool(stack) and stack[-1][2]
        if text:
            if not unseen:
                words.append(html_lib.unescape(text))
                if open_run is None and re.search(r"\w", words[-1]):
                    open_run = stack[-1][:2] if stack else ("", "")
            continue
        tag = name.lower()
        inline = tag in _INLINE_TAGS
        if closing:
            if inline:
                if stack and stack[-1][3] and stack[-1][0] == tag:
                    stack.pop()
                continue
            close_run()
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == tag:
                    del stack[index:]
                    break
            continue
        if self_closing or tag in _VOID_TAGS:
            if not inline:
                close_run()
            continue
        if inline:
            if unseen or _UNSEEN_ATTRS_RE.search(attrs):
                stack.append((tag, "", True, True))
            continue
        close_run()
        stack.append((tag, " ".join(_attr_value(_CLASS_ATTR_RE.search(attrs)).split()),
                      unseen or tag in _UNSEEN_TAGS or bool(_UNSEEN_ATTRS_RE.search(attrs)), False))
    close_run()
    return runs


def _text_elements(fragment: str) -> int:
    """How many text elements one screen holds. `_TASTE_DATA_ROW_MIN` or more elements of one kind
    (the rows of a list, the labels of a chart) are one element together."""
    kinds: dict[tuple[str, str], int] = {}
    for kind, _ in _text_runs(fragment):
        kinds[kind] = kinds.get(kind, 0) + 1
    total = 0
    for (tag, css_class), n in kinds.items():
        total += 1 if n >= _TASTE_DATA_ROW_MIN and (css_class or tag in _ROW_TAGS) else n
    return total


def _peak_text_elements(markup: str) -> int:
    """The most text elements that one screen of a scene holds. A scene of several panels in a row
    is measured panel by panel, as `render verify` measures it."""
    opens = list(_PANEL_OPEN_RE.finditer(markup))
    if len(opens) >= 2:
        ends = [m.start() for m in opens[1:]] + [len(markup)]
        return max(_text_elements(markup[m.start():end]) for m, end in zip(opens, ends))
    return _text_elements(markup)


def _taste_issues(raw: str, scene_id: str, *, is_end_card: bool, allow_illustration: bool) -> list[dict[str, Any]]:
    """The Taste warnings of one scene."""
    markup, styles, scripts = _scene_parts(raw)
    issues: list[dict[str, Any]] = []
    product_screen = bool(_UI_DECLARED_RE.search(markup))   # a rebuilt product screen: its shapes and buttons are the product's

    if not (allow_illustration or product_screen or _marked(raw, "data-allow-illustration") or has_real_media(raw)):
        drawn = _drawn_shapes(markup, styles, scripts)
        if drawn > TASTE_MAX_DRAWN_SHAPES:
            issues.append(_issue(
                "taste_synthetic_picture", "warning", scene_id,
                f"Scene `{scene_id}` shows no real picture (no `<img>` or `<video>`) and draws {drawn} shapes "
                f"(> {TASTE_MAX_DRAWN_SHAPES}) in SVG and CSS: a hand-drawn stand-in for food, people, products or rooms "
                "reads as machine-made.",
                "Show the Account's own photo or footage (ask for three to five phone photos), a kept Cast photo, or "
                "generated photoreal footage; else set the words alone on the Board's ground colour. Mark a deliberate "
                "illustration with `data-allow-illustration=\"true\"`, and a rebuilt product screen with `data-ui-mockup`.",
                drawn_shapes=drawn,
            ))

    if not _marked(raw, "data-allow-glass"):
        marks: list[str] = []
        if _BACKDROP_BLUR_RE.search(styles):
            marks.append("`backdrop-filter: blur` glass")
        if _CLIP_TEXT_RE.search(styles):
            marks.append("gradient-filled type (`background-clip: text`)")
        if (glow := _glow_text_shadow(styles)):
            marks.append(f"a coloured glow `text-shadow` (`{glow}`)")
        if marks:
            issues.append(_issue(
                "taste_glass_glow", "warning", scene_id,
                f"Scene `{scene_id}` uses {', '.join(marks)}: the stock marks of a machine-made title.",
                "Set type in one solid Board colour on a clean ground and keep at most a dark legibility shadow. "
                "Mark a Style that is built on glass with `data-allow-glass=\"true\"`.",
            ))

    if not (is_end_card or product_screen or _END_CARD_MARK_RE.search(raw)):
        controls = _fake_controls(markup, styles)
        if controls:
            shown = "; ".join(f'"{words}"' for words in controls[:3])
            issues.append(_issue(
                "taste_fake_control", "warning", scene_id,
                f"Scene `{scene_id}` shows a button or pill that tells the viewer what to do ({shown}): "
                "nobody can press a control inside a film.",
                "Say the ask in the voice or the caption, and keep the one action pill for the end card "
                "(`data-end-card=\"true\"` marks an end card scene).",
                controls=controls[:3],
            ))

    texts = _peak_text_elements(markup)
    is_ui = product_screen or bool(_UI_INPUT_RE.search(markup))
    limit = TASTE_MAX_UI_TEXT_ELEMENTS if is_ui else TASTE_MAX_TEXT_ELEMENTS
    if texts > limit:
        issues.append(_issue(
            "taste_text_count", "warning", scene_id,
            f"Scene `{scene_id}` holds {texts} text elements on one screen (> {limit}).",
            "Keep one focal element, at most one supporting line and one source line, and move the rest to the "
            "next beat or the caption." if not is_ui else
            "Keep the rebuilt product screen to one clear action and remove labels that the action does not need.",
            text_elements=texts,
            limit=limit,
        ))
    return issues


def lint_html_scene(
    html_text: str,
    *,
    scene_id: str = "scene",
    is_end_card: bool = False,
    allow_illustration: bool = False,
) -> dict[str, Any]:
    """Lint one HTML/CSS/GSAP scene document offline for seam, seek-safety, and offline defects,
    and for the Taste warnings. `is_end_card` marks the film's end card, whose one action pill is
    its ask. `allow_illustration` is for a Board whose Style is illustration on purpose."""
    raw = str(html_text or "")
    issues: list[dict[str, Any]] = []
    if not raw.strip():
        return {"ok": True, "scene_id": scene_id, "errors": 0, "warnings": 0, "issues": []}

    allow_transparent = 'data-transparent-overlay="true"' in raw or "data-transparent-overlay='true'" in raw
    allow_loop = 'data-allow-loop="true"' in raw or "data-allow-loop='true'" in raw

    # 1. White-flash guard on full-document scenes or explicit transparent root rules
    if not allow_transparent:
        is_full_doc = bool(re.search(r"<(?:html|body)\b|#root\b", raw, re.I))
        if _TRANSPARENT_ROOT_RE.search(raw):
            issues.append(
                _issue(
                    "seam_transparent_root",
                    "error",
                    scene_id,
                    f"Scene `{scene_id}` sets a transparent root/body background, risking 1-2 frame white flashes across cuts.",
                    "Set an explicit opaque ground colour (e.g. `background: var(--paper)` on `#root` / `body`) or opt in with `data-transparent-overlay=\"true\"` for an alpha overlay.",
                )
            )
        elif is_full_doc and not _OPAQUE_GROUND_RE.search(raw):
            issues.append(
                _issue(
                    "seam_transparent_root",
                    "error",
                    scene_id,
                    f"Full-document scene `{scene_id}` declares no opaque `#root` / `body` background (white-flash risk).",
                    "Add an opaque `background` colour on `#root` or `body` (using Board CSS token `var(--paper)`).",
                )
            )

    # 2. Offline-only external resource check
    if (ext := _EXTERNAL_URL_RE.search(raw)):
        issues.append(
            _issue(
                "seam_external_load",
                "error",
                scene_id,
                f"Scene `{scene_id}` loads an external URL (`{ext.group(0).strip()}`), breaking offline deterministic rendering.",
                "Bundle local assets or use offline Kit vendor modules and Board CSS tokens instead of external URLs.",
            )
        )

    # 3. Seek-safe deterministic JS check
    scripts = "\n".join(_SCRIPT_BLOCK_RE.findall(raw))
    if _WRITES_TEXT_RE.search(scripts) and _COUNTS_RE.search(scripts) and not _EVEN_DIGITS_RE.search(raw):
        issues.append(
            _issue(
                "seam_number_jumps",
                "warning",
                scene_id,
                f"Scene `{scene_id}` counts a number whose digits have different widths, so the whole number jumps from side to side while it counts.",
                "In HTML set `font-variant-numeric: tabular-nums` on it. On a canvas draw it with "
                "`OpenClipsTimeline.digits(ctx, text, x, y)`. Then look at five frames in a row.",
            )
        )
    if scripts:
        if (nd := _NONDET_JS_RE.search(scripts)):
            issues.append(
                _issue(
                    "seam_nondeterministic_js",
                    "error",
                    scene_id,
                    f"Scene `{scene_id}` calls non-deterministic `{nd.group(0).strip()}` inside `<script>`, breaking seek-by-frame determinism.",
                    "Drive every animation purely from timeline progress `t` and fixed PRNG seeds; never use `Math.random()`, `Date.now()`, or `requestAnimationFrame()`.",
                )
            )
        if not allow_loop and (wob := _WOBBLE_JS_RE.search(scripts)):
            issues.append(
                _issue(
                    "seam_idle_wobble",
                    "warning",
                    scene_id,
                    f"Scene `{scene_id}` uses infinite/yoyo loop (`{wob.group(0).strip()}`) without explicit opt-in.",
                    "Use finite, beat-locked motion curves or add `data-allow-loop=\"true\"` if a continuous subtle loop is intentional.",
                )
            )

    # 4. CSS infinite wobble & machine/OS fonts
    styles = "\n".join(_STYLE_BLOCK_RE.findall(raw))
    if styles:
        if not allow_loop and _WOBBLE_CSS_RE.search(styles):
            issues.append(
                _issue(
                    "seam_idle_wobble",
                    "warning",
                    scene_id,
                    f"Scene `{scene_id}` declares an `infinite` CSS animation that risks unmotivated idle wobble.",
                    "Bind motion to timeline timestamps via GSAP rather than infinite CSS loops, or opt in with `data-allow-loop=\"true\"`.",
                )
            )
        for m in _FONT_FAMILY_RE.finditer(styles):
            fam = m.group(1).strip()
            if _MACHINE_FONT_RE.search(fam):
                issues.append(
                    _issue(
                        "seam_machine_font",
                        "warning",
                        scene_id,
                        f"Scene `{scene_id}` references OS/machine font in `font-family: {fam}`.",
                        "Use Board typography tokens (`var(--display)` / `var(--carry)`) backed by bundled Kit fonts.",
                    )
                )
                break

    # 5. Per-frame noise / grain bloat guard
    if _NOISE_BLOAT_RE.search(raw):
        issues.append(
            _issue(
                "seam_per_frame_noise",
                "warning",
                scene_id,
                f"Scene `{scene_id}` animates per-frame noise/grain, which bloats output file size and breaks clean compression.",
                "Fix SVG `feTurbulence` to a static `seed` or remove per-frame pixel noise.",
            )
        )

    # 6. Taste lint: what the scene draws (warnings only)
    issues.extend(_taste_issues(raw, scene_id, is_end_card=is_end_card, allow_illustration=allow_illustration))

    err_count = sum(1 for it in issues if it["severity"] == "error")
    warn_count = sum(1 for it in issues if it["severity"] == "warning")
    return {
        "ok": err_count == 0,
        "scene_id": scene_id,
        "errors": err_count,
        "warnings": warn_count,
        "issues": issues,
    }


def _beat_interval(entry: dict[str, Any]) -> tuple[float, float] | None:
    """Extract normalized `(start_s, end_s)` from a beat or visual entry."""
    start = entry.get("start_s")
    if start is None:
        start = entry.get("at")
    if start is None:
        start = entry.get("t0")
    if start is None:
        return None
    try:
        t0 = float(start)
    except (TypeError, ValueError):
        return None
    end = entry.get("end_s")
    if end is None:
        end = entry.get("t1")
    if end is not None:
        try:
            t1 = float(end)
        except (TypeError, ValueError):
            t1 = t0
    elif entry.get("duration_s") is not None:
        try:
            t1 = t0 + float(entry["duration_s"])
        except (TypeError, ValueError):
            t1 = t0
    elif entry.get("duration") is not None:
        try:
            t1 = t0 + float(entry["duration"])
        except (TypeError, ValueError):
            t1 = t0
    else:
        t1 = t0
    return (t0, t1) if t1 > t0 else None


def _ease_polarity(ease_name: str | None) -> str | None:
    """Classify a GSAP/CSS ease string into `in`, `out`, or `inout`."""
    if not isinstance(ease_name, str) or not ease_name.strip():
        return None
    low = ease_name.strip().lower()
    if "inout" in low or "in-out" in low:
        return "inout"
    if ".in" in low or low.endswith("in") or low.startswith("ease-in"):
        return "in"
    if ".out" in low or low.endswith("out") or low.startswith("ease-out"):
        return "out"
    return None


def _beat_zone(beat: dict[str, Any]) -> str | None:
    """Resolve an overlay/widget/scene beat's screen zone for collision detection."""
    btype = str(beat.get("type") or "").strip().lower()
    if btype in ("caption", "captions", "subtitle", "sfx", "sound", "music"):
        return None
    for key in ("zone", "position", "band", "placement"):
        raw = beat.get(key)
        if isinstance(raw, str) and raw.strip():
            low = raw.strip().lower()
            if low in ("top", "upper", "header", "upper_band"):
                return "top"
            if low in ("bottom", "lower", "footer", "lower_third"):
                return "bottom"
            if low in ("center", "middle", "mid"):
                return "center"
            if low in ("full", "fullscreen", "stage"):
                return "full"
            return low
    # Full-frame scene beats occupy `full` unless explicit zone is set
    if btype == "scene" or beat.get("widget") or beat.get("scene") or beat.get("html"):
        return "full"
    return None


def _vector_from_beat(beat: dict[str, Any], key: str) -> dict[str, Any] | None:
    raw = beat.get(key)
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    axis = str(raw.get("axis") or "").strip().lower()
    if axis in _VALID_AXES:
        out["axis"] = axis
    if raw.get("dir") in (-1, 1):
        out["dir"] = int(raw["dir"])
    ease = str(raw.get("ease") or "").strip()
    if ease:
        out["ease"] = ease
    return out or None


def _resolve_scene_html(beat: dict[str, Any], ws: Any | None) -> str | None:
    markup = beat.get("html")
    if isinstance(markup, str) and markup.strip() and not markup.strip().lower().endswith(".html"):
        return markup
    rel = beat.get("scene") or beat.get("html_file") or markup
    if isinstance(rel, str) and rel.strip().lower().endswith(".html") and ws is not None:
        try:
            path = ws.path(rel.strip())
        except Exception:
            path = None
        if isinstance(path, Path) and path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


# --- Taste lint: what the timeline alternates ---------------------------------------------------------

def _span(entry: dict[str, Any]) -> tuple[float, float] | None:
    """`(start, end)` of a beat or a visual, in the keys of a plan (`start`, `end`), of an editing
    client (`at`, `start_s`, `end_s`, `duration_s`) and of a compiled timeline alike."""
    start = next((entry[k] for k in ("start", "start_s", "at", "t0") if entry.get(k) is not None), None)
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        return None
    end = next((entry[k] for k in ("end", "end_s", "t1") if entry.get(k) is not None), None)
    if end is None:
        length = next((entry[k] for k in ("duration_s", "duration") if entry.get(k) is not None), None)
        end = float(start) + float(length) if isinstance(length, (int, float)) and not isinstance(length, bool) else None
    if isinstance(end, bool) or not isinstance(end, (int, float)) or float(end) <= float(start):
        return None
    return float(start), float(end)


def _is_end_card_beat(beat: dict[str, Any], end_card_start: float | None) -> bool:
    """Whether a beat is the film's end card: it says so (`end_card: true`, or its `device`, `type`
    or `role`), its id names it, or it starts where the timeline's end card starts."""
    if beat.get("end_card") is True:
        return True
    for key in ("device", "type", "role"):
        if str(beat.get(key) or "").strip().lower() in _END_CARD_WORDS:
            return True
    if _END_CARD_ID_RE.match(str(beat.get("id") or "").strip()):
        return True
    span = _span(beat)
    return bool(end_card_start is not None and span is not None and span[0] >= end_card_start - 0.05)


def _end_card_start(doc: dict[str, Any], tracks: dict[str, Any]) -> float | None:
    card = tracks.get("end_card") if isinstance(tracks.get("end_card"), dict) else doc.get("end_card")
    if not isinstance(card, dict) or card.get("enabled") is False:
        return None
    start = card.get("start", card.get("t0"))
    return float(start) if isinstance(start, (int, float)) and not isinstance(start, bool) else None


def _screen_use(beat: dict[str, Any], html_text: str | None) -> str | None:
    """How a beat with a scene or a widget takes the screen: `cover` (over everything), `solo` (the
    whole frame wherever no footage lies under it), or None for a band, a caption or a text device.
    A scene that shows real media is no drawn screen."""
    if not (beat.get("scene") or beat.get("html") or beat.get("html_file") or beat.get("widget")):
        return None
    if beat.get("media") or (html_text is not None and has_real_media(html_text)):
        return None
    zone = next((str(beat[k]).strip().lower() for k in ("placement", "region", "zone", "position", "band")
                 if isinstance(beat.get(k), str) and beat[k].strip()), "room")
    if zone in _COVER_ZONES:
        return "cover"
    return "solo" if zone in _SOLO_ZONES else None


def _medium_runs(visuals: list[tuple[float, float]], drawn: list[tuple[float, float, str]]) -> list[str]:
    """The film as a row of full-screen media, in order: `footage` or `drawn`, each named once for
    as long as it lasts. A stretch shorter than `_TASTE_MIN_SEGMENT_S` is a transition."""
    edges = sorted({t for a, b in visuals for t in (a, b)} | {t for a, b, _ in drawn for t in (a, b)})
    runs: list[str] = []
    for a, b in zip(edges, edges[1:]):
        if b - a < _TASTE_MIN_SEGMENT_S:
            continue
        mid = (a + b) / 2.0
        on_footage = any(x <= mid < y for x, y in visuals)
        uses = {use for x, y, use in drawn if x <= mid < y}
        medium = "drawn" if "cover" in uses or ("solo" in uses and not on_footage) else "footage" if on_footage else None
        if medium and (not runs or runs[-1] != medium):
            runs.append(medium)
    return runs


# --- Taste lint: whether a viewer has the time to read ------------------------------------------------

_WIDE_CHAR_RE = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
_WORD_CHAR_RE = re.compile(r"\w")
# The fields of a beat or of a widget's variables that a viewer reads. Every other text there is a setting.
_READ_KEYS = ("kicker", "title", "subtitle", "headline", "prefix", "text", "comment", "value", "unit", "delta", "body", "label",
              "sub", "meta", "stat", "caption", "subline", "suffix", "author", "app", "verdict_badge", "before_label",
              "before_value", "before_note", "after_label", "after_value", "after_note", "badge", "display")


def _read_s(text: str) -> float:
    """The seconds that a viewer takes to read `text` once, without the time to find it."""
    words = " ".join(w for w in str(text).split() if _WORD_CHAR_RE.search(w))
    wide = len(_WIDE_CHAR_RE.findall(words))
    return wide / READ_WIDE_CHARS_PER_S + (len(words) - wide) / READ_CHARS_PER_S


def _read_rows(value: Any, at: float | None = None) -> list[tuple[float | None, str]]:
    """The words of a beat's fields as `(the second they appear, or None for the beat's own start, words)`."""
    if isinstance(value, str):
        return [(at, value)] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [row for entry in value for row in _read_rows(entry, at)]
    if not isinstance(value, dict):
        return []
    own = value.get("at")
    at = float(own) if isinstance(own, (int, float)) and not isinstance(own, bool) else at
    rows = [(at, str(value[key])) for key in _READ_KEYS if isinstance(value.get(key), (str, int, float))
            and not isinstance(value[key], bool) and str(value[key]).strip()]
    return rows + [row for entry in value.values() if isinstance(entry, (list, tuple)) for row in _read_rows(entry, at)]


def counts_from_its_beat(times: list[float], start: float, end: float) -> bool:
    """Whether the times of a list count from the start of their beat: a list that begins at zero
    inside a later beat, and fits in it. Every other time is a second of the film."""
    return start > 0 and bool(times) and times[0] == 0 and all(0 <= at <= end - start + .001 for at in times)


def _on_the_film(value: Any, start: float, end: float) -> Any:
    """The fields of a beat with the times of each list as seconds of the film."""
    if isinstance(value, dict):
        return {key: _on_the_film(entry, start, end) if isinstance(entry, list) else entry for key, entry in value.items()}
    timed = [row["at"] for row in value if isinstance(row, dict) and isinstance(row.get("at"), (int, float)) and not isinstance(row["at"], bool)]
    if not counts_from_its_beat(timed, start, end):
        return value
    return [{**row, "at": start + row["at"]} if isinstance(row, dict) and row.get("at") in timed else row for row in value]


def _beat_rows(beat: dict[str, Any], html_text: str | None) -> list[tuple[float | None, str]]:
    """The words that one beat shows. A rebuilt product screen is looked at and not read, and so are
    the labels inside a drawing."""
    if html_text is not None:
        markup = _scene_parts(html_text)[0]
        if _UI_DECLARED_RE.search(markup):
            return []
        return [(None, words) for (tag, _), words in _text_runs(markup) if tag != "text"]
    if beat.get("scene") or beat.get("html"):
        return []
    fields = beat.get("widget_vars") or beat.get("vars") if beat.get("widget") else {k: beat.get(k) for k in (*_READ_KEYS, "items")}
    return _read_rows(_on_the_film(fields, *span) if (span := _span(beat)) and isinstance(fields, dict) else fields)


def _read_once(rows: list[tuple[float | None, str]], start: float) -> tuple[float, int, float]:
    """When a viewer has read all words once, in order, how many characters they are, and the seconds of reading alone."""
    done, chars, reading = start, 0, 0.0
    for at, words in sorted(((max(start, at if at is not None else start), words) for at, words in rows), key=lambda r: r[0]):
        need = _read_s(words)
        if need:
            done = max(done, at + READ_FIND_S) + need
            chars, reading = chars + len(words), reading + need
    return done, chars, reading


def takes_to_read(texts: Iterable[str]) -> float:
    """The seconds that a screen stays at least, so that a viewer can read these texts once, one after the other."""
    done, chars, reading = _read_once([(None, text) for text in texts], 0.0)
    return 0.0 if chars <= READ_GLANCE_CHARS else done - READ_SHORT_BY * reading


def read_until(beat: dict[str, Any], ws: Any | None = None) -> float:
    """The second until which a beat or the end card stays at least: left earlier, `taste_read_time` would say so. A scene that
    names its last arrival (`data-last-reveal`) stays a moment after that."""
    start, _ = _span(beat) or (0.0, 0.0)
    markup = _resolve_scene_html(beat, ws)
    done, chars, reading = _read_once([*_beat_rows(beat, markup), *_read_rows([beat.get(key) for key in ("bullets", "cta", "url")])], start)
    comes = LAST_REVEAL_RE.search(markup or "")
    return max(start if chars <= READ_GLANCE_CHARS else done - READ_SHORT_BY * reading, start + float(comes[1]) + LAST_REVEAL_READ_S if comes else start)


def _read_issue(what: str, scene_id: str, rows: list[tuple[float | None, str]], start: float, end: float) -> dict[str, Any] | None:
    """The warning about words that leave the screen before a viewer has read them once, in order."""
    done, chars, reading = _read_once(rows, start)
    if chars <= READ_GLANCE_CHARS or done - end <= READ_SHORT_BY * reading:
        return None
    shown = max(1, round(chars * max(0.0, end - start - READ_FIND_S) / max(0.01, done - start - READ_FIND_S)))
    return _issue(
        "taste_read_time", "warning", scene_id,
        f"{what} shows {chars} characters of text for {end - start:.2f} s, and reading them once takes about {done - start:.1f} s.",
        f"Show it for {done - start:.1f} s, or cut the words to about {shown} characters. Keep it when the words are only texture.",
        chars=chars, need_s=round(done - start, 2), have_s=round(end - start, 2), at_s=round(start, 3),
    )


def _spoken(caption: dict[str, Any]) -> bool:
    """Whether a caption carries the times of spoken words."""
    return any(isinstance(word, dict) and "start" in word for word in caption.get("words") or ())


def _reading_issues(doc: dict[str, Any], tracks: dict[str, Any], beats: list[dict[str, Any]], ws: Any | None,
                    voiced: bool = False) -> list[dict[str, Any]]:
    """`taste_read_time` for each beat, for the end card, and for the captions of a film with no voice."""
    issues: list[dict[str, Any] | None] = []
    before: list[tuple[float, float, set[str]]] = []
    timed = sorted(((span, n, beat) for n, beat in enumerate(beats) if (span := _span(beat))), key=lambda b: b[:2])
    for (start, end), n, beat in timed:
        rows = _beat_rows(beat, _resolve_scene_html(beat, ws))
        # Words that the last beat already showed, and that simply stay, were read there.
        kept = {words for a, b, shown in before if a < start and b >= start - _SEAM_TOUCH_MAX_S for words in shown}
        before.append((start, end, {words for _, words in rows}))
        bid = str(beat.get("id") or f"beat_{n}")
        issues.append(_read_issue(f"Beat `{bid}`", bid, [r for r in rows if r[1] not in kept], start, end))

    card = tracks.get("end_card") if isinstance(tracks.get("end_card"), dict) else doc.get("end_card")
    if isinstance(card, dict) and card.get("enabled") is not False:
        length = card.get("duration_s")
        if isinstance(length, (int, float)) and not isinstance(length, bool) and length > 0:
            start = _end_card_start(doc, tracks) or 0.0
            rows = _read_rows([card.get(k) for k in ("headline", "bullets", "cta", "url")])
            issues.append(_read_issue("The end card", "end_card", rows, start, start + float(length)))

    # Captions of a voice follow the voice, which is slower than a reader.
    audio = tracks.get("audio") if isinstance(tracks.get("audio"), dict) else doc.get("audio")
    voiced = voiced or isinstance(audio, dict) and bool(audio.get("voice_file") or audio.get("speech_file"))
    captions = tracks.get("captions") if isinstance(tracks.get("captions"), list) else doc.get("captions")
    if isinstance(captions, list) and not voiced:
        fast = [issue for cap in captions if isinstance(cap, dict) and not _spoken(cap) and (span := _span(cap))
                and (issue := _read_issue(f'The caption "{cap.get("text")}"', "captions", [(None, str(cap.get("text") or ""))], *span))]
        if fast:
            worst = max(fast, key=lambda issue: issue["need_s"] / max(0.01, issue["have_s"]))
            if len(fast) > 1:
                worst["message"] += f" {len(fast) - 1} more of its captions leave too early."
            issues.append(worst)
    return [issue for issue in issues if issue]


def chapter_reading_issues(chapters: Any, *, ws: Any | None = None, voiced: bool = False) -> list[dict[str, Any]]:
    """`taste_read_time` for the chapters of an episode, as the plan or a compiled episode holds them."""
    issues = []
    for n, chapter in enumerate(chapters if isinstance(chapters, list) else ()):
        if not isinstance(chapter, dict):
            continue
        doc = chapter["timeline"] if isinstance(chapter.get("timeline"), dict) else chapter
        name = str(chapter.get("id") or n + 1)
        issues += [{**issue, "message": f"Chapter `{name}`: {issue['message']}"}
                   for issue in lint_timeline_seams(doc, ws=ws, voiced=voiced)["issues"] if issue["code"] == "taste_read_time"]
    return issues


def lint_timeline_seams(
    timeline_doc: dict[str, Any],
    *,
    ws: Any | None = None,
    placeholder_widgets: Iterable[str] = (),
    allow_illustration: bool = False,
    voiced: bool = False,
) -> dict[str, Any]:
    """Run deterministic offline seam checks, and the Taste warnings, across a timeline or
    `plan.edit` document. `placeholder_widgets` names the widgets that their own records mark as
    placeholder art. `allow_illustration` is for a Board whose Style is illustration on purpose.
    `voiced` says that the film has a voice which its audio does not hold yet."""
    doc = timeline_doc if isinstance(timeline_doc, dict) else {}
    tracks = doc.get("tracks") if isinstance(doc.get("tracks"), dict) else {}
    raw_visuals = tracks.get("visuals") if isinstance(tracks.get("visuals"), list) else doc.get("visuals")
    raw_beats = tracks.get("beats") if isinstance(tracks.get("beats"), list) else doc.get("beats")
    visuals = [v for v in (raw_visuals or ()) if isinstance(v, dict)]
    beats = [b for b in (raw_beats or ()) if isinstance(b, dict)]

    issues: list[dict[str, Any]] = []

    # 1. Dead-frame gap check on sequential visual clips
    timed_vis: list[tuple[float, float, dict[str, Any]]] = []
    for idx, vis in enumerate(visuals):
        iv = _beat_interval(vis)
        if iv is not None:
            timed_vis.append((iv[0], iv[1], vis))
    timed_vis.sort(key=lambda item: (item[0], item[1]))
    for idx in range(len(timed_vis) - 1):
        _, end_a, vis_a = timed_vis[idx]
        start_b, _, vis_b = timed_vis[idx + 1]
        gap = round(start_b - end_a, 4)
        if _DEAD_GAP_MIN_S < gap < _DEAD_GAP_MAX_S:
            id_a = str(vis_a.get("id") or vis_a.get("source") or f"visual_{idx}")
            id_b = str(vis_b.get("id") or vis_b.get("source") or f"visual_{idx + 1}")
            issues.append(
                _issue(
                    "seam_dead_gap",
                    "error",
                    f"{id_a}->{id_b}",
                    f"Empty {gap:.3f}s visual gap between `{id_a}` (ends {end_a:.3f}s) and `{id_b}` (starts {start_b:.3f}s) risks a flash frame.",
                    f"Snap `{id_b}` start time to `{end_a:.3f}s` or extend `{id_a}` to `{start_b:.3f}s`.",
                    gap_s=gap,
                    at_s=end_a,
                )
            )

    # 2. Per-beat HTML scene linting + Vector Law + overlay collision extraction
    beat_records: list[dict[str, Any]] = []
    named = (placeholder_widgets,) if isinstance(placeholder_widgets, str) else (placeholder_widgets or ())
    placeholders = {name for name in named if isinstance(name, str) and name}
    end_card_at = _end_card_start(doc, tracks)
    drawn_spans: list[tuple[float, float, str]] = []
    for idx, beat in enumerate(beats):
        bid = str(beat.get("id") or f"beat_{idx}")
        html_text = _resolve_scene_html(beat, ws)
        html_enter: dict[str, Any] | None = None
        html_exit: dict[str, Any] | None = None
        if html_text is not None:
            html_res = lint_html_scene(
                html_text,
                scene_id=bid,
                is_end_card=_is_end_card_beat(beat, end_card_at),
                allow_illustration=allow_illustration,
            )
            issues.extend(html_res["issues"])
            html_enter, html_exit = extract_html_vectors(html_text)
        widget = beat.get("widget")
        if isinstance(widget, str) and widget in placeholders:
            issues.append(
                _issue(
                    "taste_placeholder_art",
                    "warning",
                    bid,
                    f"Beat `{bid}` mounts `{widget}`, which is placeholder art: a generic drawing that stands in for the real subject.",
                    "Before delivery, show the real photo or footage of the subject (a kept Cast photo, the Account's "
                    "own clip, or a generated photoreal take), or tell the person that the film still holds placeholder art.",
                    widget=widget,
                )
            )
        use, taste_span = _screen_use(beat, html_text), _span(beat)
        if use and taste_span:
            drawn_spans.append((taste_span[0], taste_span[1], use))

        iv = _beat_interval(beat)
        enter_vec = _vector_from_beat(beat, "enter_vector") or html_enter
        exit_vec = _vector_from_beat(beat, "exit_vector") or html_exit
        if iv is not None:
            beat_records.append(
                {
                    "id": bid,
                    "t0": iv[0],
                    "t1": iv[1],
                    "zone": _beat_zone(beat),
                    "enter": enter_vec,
                    "exit": exit_vec,
                }
            )

    beat_records.sort(key=lambda r: (r["t0"], r["t1"]))

    # 3. Vector Law continuity across consecutive touching scenes
    for idx in range(len(beat_records) - 1):
        a = beat_records[idx]
        b = beat_records[idx + 1]
        if abs(b["t0"] - a["t1"]) > _SEAM_TOUCH_MAX_S:
            continue
        ex, en = a["exit"], b["enter"]
        if not ex or not en:
            continue
        seam_id = f"{a['id']}->{b['id']}"
        if ex.get("axis") and en.get("axis") and ex["axis"] != en["axis"]:
            issues.append(
                _issue(
                    "seam_vector_law",
                    "warning",
                    seam_id,
                    f"Vector Law axis break across `{seam_id}`: exit axis `{ex['axis']}` meets enter axis `{en['axis']}`.",
                    f"Match enter axis of `{b['id']}` to `{ex['axis']}` (or use an intentional hard cut without directional whip vectors).",
                    at_s=a["t1"],
                )
            )
        elif ex.get("axis") and ex.get("axis") == en.get("axis"):
            if ex.get("dir") is not None and en.get("dir") is not None and ex["dir"] != en["dir"]:
                issues.append(
                    _issue(
                        "seam_vector_law",
                        "error",
                        seam_id,
                        f"Vector Law direction reversal across `{seam_id}` on axis `{ex['axis']}` (exit dir {ex['dir']:+d} vs enter dir {en['dir']:+d}).",
                        f"Align `{b['id']}` enter direction to `{ex['dir']:+d}` so momentum carries smoothly through the seam.",
                        at_s=a["t1"],
                    )
                )
            pol_ex = _ease_polarity(ex.get("ease"))
            pol_en = _ease_polarity(en.get("ease"))
            if pol_ex == "out" and pol_en == "in":
                issues.append(
                    _issue(
                        "seam_vector_law",
                        "warning",
                        seam_id,
                        f"Vector Law ease inversion across `{seam_id}`: exit uses decelerating `{ex.get('ease')}` into accelerating `{en.get('ease')}` (stalls at the cut).",
                        "Mirror the cut with an accelerating `.in` exit (`power3.in` / `power4.in`) into a decelerating `.out` enter (`power3.out` / `power4.out`).",
                        at_s=a["t1"],
                    )
                )

    # 4. Concurrent overlay/widget zone collision guard
    for i in range(len(beat_records)):
        a = beat_records[i]
        if not a["zone"]:
            continue
        for j in range(i + 1, len(beat_records)):
            b = beat_records[j]
            if b["t0"] >= a["t1"]:
                break
            if not b["zone"]:
                continue
            overlap = round(min(a["t1"], b["t1"]) - max(a["t0"], b["t0"]), 4)
            if overlap <= _OVERLAP_MIN_S:
                continue
            same_band = a["zone"] == b["zone"] or "full" in (a["zone"], b["zone"])
            if same_band:
                issues.append(
                    _issue(
                        "seam_overlay_collision",
                        "warning",
                        f"{a['id']}+{b['id']}",
                        f"Beats `{a['id']}` ({a['zone']}) and `{b['id']}` ({b['zone']}) overlap for {overlap:.2f}s in the same screen zone.",
                        f"Separate `{a['id']}` and `{b['id']}` in time or assign distinct vertical bands (`top` vs `bottom`).",
                        overlap_s=overlap,
                        at_s=b["t0"],
                    )
                )

    # 5. Taste lint: full-screen footage and full-screen drawn scenes taking turns
    footage_spans = [span for vis in visuals if (span := _span(vis))]
    runs = _medium_runs(footage_spans, drawn_spans)
    switches = len(runs) - 1
    if switches > TASTE_MAX_MEDIUM_SWITCHES:
        issues.append(
            _issue(
                "taste_medium_mix",
                "warning",
                "timeline",
                f"The film switches {switches} times between full-screen footage and full-screen drawn scenes "
                f"({' -> '.join(runs)}): two visual worlds taking turns read as two films cut together.",
                "Keep one medium for the whole film: lay graphics over the footage as small overlays, or cut the "
                "explanation from real pictures too. A film may leave its footage for one drawn passage.",
                switches=switches,
                runs=runs,
            )
        )

    # 6. Taste lint: words that leave before a viewer has read them. A scene that holds too much text
    # is told so once, by `taste_text_count`.
    crowded = {issue["scene_id"] for issue in issues if issue["code"] == "taste_text_count"}
    issues.extend(issue for issue in _reading_issues(doc, tracks, beats, ws, voiced) if issue["scene_id"] not in crowded)

    err_count = sum(1 for it in issues if it["severity"] == "error")
    warn_count = sum(1 for it in issues if it["severity"] == "warning")
    return {
        "ok": err_count == 0,
        "errors": err_count,
        "warnings": warn_count,
        "issues": issues,
    }
