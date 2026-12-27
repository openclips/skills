"""Systemic Multi-Style, Multi-Language Script & Hook Studio + Multi-Model A/B Bench.

Drives declarative Script Studio profiles under `packs/scripts/*.yaml` across all shipped
production grammars, English and BHS (`sr`/`hr`/`bs`/`cnr`/`bhs`, with explicit `ekavian` vs
`ijekavian` dialect guards), staged multi-angle openers (3-5 distinct visual/action openings),
originality copy-testing, verified-fact number auditing, and blind cross-family judge panels
with hard `truth_gate`, `pull_gate`, `share_trigger_strength`, and `cold_reader_payoff` evaluation.

Usage:
    .venv/bin/python tools/script_bench.py --list-profiles
    .venv/bin/python tools/script_bench.py \
      --profile faceless-story \
      --language en \
      --brief-file path/to/brief.txt \
      --brand "Brand Name" \
      --out path/to/output_dir \
      --models neon,carbon,opus-5.5,sonnet-5.5
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import env as aenv  # noqa: E402
from core import data as core_data  # noqa: E402

MODEL_REGISTRY: dict[str, dict[str, Any]] = {
    "neon": {
        "provider": "google",
        "api_id": "gemini-4-neon",
        "label": "Gemini 4 Neon",
        "usd_per_mtok": {"in": 2.50, "out": 15.00},
    },
    "carbon": {
        "provider": "google",
        "api_id": "gemini-4-carbon",
        "label": "Gemini 4 Carbon",
        "usd_per_mtok": {"in": 0.50, "out": 3.00},
    },
    "opus-5.5": {
        "provider": "anthropic",
        "api_id": "claude-opus-5-5",
        "label": "Claude Opus 5.5",
        "usd_per_mtok": {"in": 15.00, "out": 75.00},
    },
    "sonnet-5.5": {
        "provider": "anthropic",
        "api_id": "claude-sonnet-5-5",
        "label": "Claude Sonnet 5.5",
        "usd_per_mtok": {"in": 3.00, "out": 15.00},
    },
}

HOOK_MECHANISMS: tuple[str, ...] = (
    "curiosity_gap",
    "contrarian",
    "stakes_cost",
    "specificity_numbers",
    "identity_callout",
    "in_media_res",
    "mistake_negativity",
    "transformation",
    "question",
    "timeliness_fomo",
    "authority_proof",
)

VALID_GOALS: tuple[str, ...] = ("views", "follows", "trust", "leads")

GOAL_DIRECTIONS: dict[str, str] = {
    "views": "Maximize cold-feed scroll-stop, universal curiosity, rapid escalation, and DM/repost shareability.",
    "follows": "Build an unmistakable practitioner POV, sharp pattern recognition, and a repeatable reason to follow.",
    "trust": "Lead with verifiable proof, concrete specificity, and candid caveats that earn deep audience credibility.",
    "leads": "Surface an expensive concrete workflow/buyer problem, demonstrate the real outcome visually, and bridge cleanly to one specific action.",
}

BHS_LANGUAGES: frozenset[str] = frozenset({"sr", "hr", "bs", "cnr", "cg", "bhs"})

LEGACY_JUDGE_AXES: tuple[str, ...] = (
    "hook_stop_power",
    "character_and_stakes",
    "cutaway_visualizability",
    "spoken_rhythm_and_cadence",
    "twist_and_payoff",
    "zero_ai_slop",
)

DEFAULT_AXIS_RUBRICS: dict[str, str] = {
    "hook_stop_power": "Does sentence 1 + Frame-0 visual physically arrest a cold-feed scroller in <2 s with concrete stakes?",
    "truth_and_proof": "Is every number, date, actor, and claim strictly grounded in the source brief with zero fabrication?",
    "visual_staging": "Are the 3-5 staged openers genuinely distinct physical scenes/actions with non-redundant <= 6-word on-screen text?",
    "spoken_rhythm_and_cadence": "Natural spoken cadence within target WPM alternating vivid flow with sharp 2-7 word punches?",
    "payoff_and_retention": "Does each beat escalate cleanly to a turn/payoff that answers the opening loop and invites replay/sharing?",
    "zero_ai_slop": "Completely free of essay clichés, filler adjectives, stock CTAs, English calques, and robotic phrasing?",
    "character_and_stakes": "Do we feel real human stakes in a vivid physical world rather than a dry Wikipedia lecture?",
    "cutaway_visualizability": "Do the beats naturally drive kinetic 2D-in-3D cutaway shafts, rooms, vaults, props, and reactions?",
    "twist_and_payoff": "Does the ~65% turn hit hard and does the final line linger in memory?",
}

BANNED_AI_PHRASES = (
    "in this video",
    "let me tell you",
    "have you ever wondered",
    "once upon a time",
    "little did they know",
    "little did he know",
    "but here's the thing",
    "here's the thing",
    "what happened next will shock you",
    "fascinating",
    "incredible",
    "amazing",
    "delve",
    "tapestry",
    "testament",
    "journey",
    "follow for more",
    "subscribe",
)

BANNED_OPENERS = (
    "imagine",
    "have you ever",
    "in this video",
    "once upon a time",
    "did you ever wonder",
    "let me tell you",
    "welcome to",
)

BANNED_OPENERS_BHS = (
    "zamislite",
    "zamisli",
    "da li ste ikada",
    "jeste li ikada",
    "da li ste se ikada zapitali",
    "jeste li se ikada zapitali",
    "u ovom videu",
    "u današnjem videu",
    "u danasnjem videu",
    "dobrodošli u",
    "dobrodosli u",
    "dobro došli u",
    "ćao svima",
    "cao svima",
    "zdravo svima",
    "pozdrav svima",
    "nekada davno",
    "jednom davno",
    "dozvolite mi da vam ispričam",
    "danas ćemo pričati o",
    "danas cemo pricati o",
    "danas govorimo o",
)

BANNED_AI_PHRASES_BHS = (
    "u ovom videu",
    "u današnjem videu",
    "u danasnjem videu",
    "da li ste se ikada zapitali",
    "jeste li se ikada zapitali",
    "malo su znali",
    "nisu ni slutili",
    "ono što se desilo sljedeće će vas šokirati",
    "ono što se desilo sledeće će vas šokirati",
    "ono što slijedi će vas šokirati",
    "evo u čemu je stvar",
    "ali evo u čemu je stvar",
    "otključajte moć",
    "otključaj moć",
    "otkljucajte moc",
    "podignite vaš",
    "podignite svoj",
    "revolucionirajte",
    "revolucionaran",
    "fascinantno",
    "nevjerovatno putovanje",
    "neverovatno putovanje",
    "tapiserija",
    "svjedočanstvo o",
    "svedočanstvo o",
    "zapratite za više",
    "zaprati za više",
    "zapratite za vise",
    "pretplatite se",
    "lajkujte i zapratite",
    "u današnjem brzom svijetu",
    "u današnjem brzom svetu",
    "u digitalnom dobu",
    "nije tajna da",
)

VIRAL_SCRIPT_SYSTEM_PROMPT = """\
You are an elite viral short-form storyteller writing a 42-46 second vertical faceless story script
(for 2D-in-3D Three.js cartoon cutaway animation, matching high-retention historical and mystery
diorama storytelling reels).

YOUR ONE JOB: People watch to the final second and replay it immediately.
NEVER sound like a dry university textbook, Wikipedia summary, or corporate essay.

NON-NEGOTIABLE VIRAL STORYTELLING DOCTRINE:
1. WORD BUDGET: Strictly 120 to 140 spoken words total (spoken at ~175-185 WPM -> ~42-46 seconds).
2. HOOK (first sentence, <= 16 words): Drop straight into an impossible human trap, shocking concrete
   stakes, or physical paradox WITH a specific year, number, place, or concrete object. Raise one
   burning open question paid off ONLY in the final third.
   NEVER open with "Imagine", "Have you ever wondered", "In this video", "Once upon a time", or a
   generic abstract thesis.
3. NAMED PROTAGONIST & PHYSICAL STAKES: Anchor the story in a real named person inside a real
   physical room/place you can draw as a 3D cutaway diorama (e.g., a room, a vault, a shaft, a clock,
   a trapdoor, a mirror desk). Every line names something concrete you can SEE and HEAR.
4. CAUSE-AND-EFFECT ESCALATION: Connect beats with "But", "So", "Until", "Then", "Every thirty
   seconds", "Four years later" — NEVER "and then", NEVER padded summaries.
5. RHYTHM CONTRAST: Alternate vivid 12-18 word narrative sentences with sharp 3-7 word punches
   (include at least 3 short punches in the script, especially during the twist/climax).
6. ~65% TURN & HAUNTING BUTTON: Build to one specific unexpected test/event that flips what we
   thought was true, then end on a short, devastatingly memorable final line (ZERO spoken CTA,
   ZERO "visit our website", ZERO "follow for more" — the visual poster handles the brand URL).
7. FACTUAL INTEGRITY: Use ONLY verified facts from the provided SOURCE BRIEF. Never invent fake
   statistics, fake dialogue quotes, or fake dates.
8. ZERO AI-SLOP WORDS: Strictly forbid: fascinating, incredible, amazing, delve, tapestry, testament,
   journey, truly, literally, "little did they know", "here's the thing".
9. 4-BEAT 3D CUTAWAY MAPPING: Map the spoken script cleanly across 4 deterministic 3D cutaway beats
   (Beat 1 Hook & Trap, Beat 2 Vertical Cutaway Plunge into Mechanism, Beat 3 The Impossible Test &
   Hidden Vault Reveal, Beat 4 Payoff & Mirror Echo of Beat 1), naming each beat's parchment scroll
   label (<= 4 words), cartoon reaction speech bubble (<= 3 words, optional), and key 3D visual action.

Return ONLY one valid JSON object matching this exact schema (no markdown fences):
{
  "title": "Short curiosity title",
  "hook_options": ["3 distinct hook alternatives"],
  "script": "Full continuous spoken narration (120-140 words, clean natural punctuation for TTS)",
  "closing_poster_tagline": "5-8 word punchy editorial tagline for the silent visual end poster",
  "beats": [
    {
      "beat": 1,
      "name": "short_id",
      "spoken_segment": "Exact slice of script spoken during this beat",
      "scroll_label": "e.g. BOSTON · 1953",
      "reaction_bubble": "e.g. WHO ARE YOU?! or empty string",
      "cutaway_3d_action": "Concrete 2D-in-3D cutaway diorama action, camera move, and physical props"
    }
  ]
}
"""

JUDGE_SYSTEM_PROMPT = """\
You are a ruthlessly objective viral short-form story editor judging 4 anonymized faceless-story
scripts (Candidate A, B, C, D) written for the same 2D-in-3D Three.js cartoon cutaway brief.
Score EVERY candidate independently from 0.0 to 10.0 on six strict axes (be discriminating — reserve
9+ for truly gripping, replay-worthy hooks and twists; penalize dry textbook prose harshly):
1. hook_stop_power: Does sentence 1 physically arrest a scrolling viewer in <2s with concrete stakes?
2. character_and_stakes: Do we feel a real human trapped in a vivid physical world, or does it read
   like a dry Wikipedia lecture?
3. cutaway_visualizability: Do the lines naturally drive kinetic 3D cutaway shafts, rooms, vaults,
   props, and cartoon reactions?
4. spoken_rhythm_and_cadence: Natural spoken English at ~180 WPM, crisp mix of long flow + 3-7 word
   punches, zero tongue-twisters?
5. twist_and_payoff: Does the ~65% turn hit hard and does the final line linger in memory?
6. zero_ai_slop: Free of generic essay clichés, filler adjectives, and robotic phrasing?

Return ONLY valid JSON (no markdown fences):
{
  "scores": {
    "A": {"hook_stop_power": 0.0, "character_and_stakes": 0.0, "cutaway_visualizability": 0.0, "spoken_rhythm_and_cadence": 0.0, "twist_and_payoff": 0.0, "zero_ai_slop": 0.0, "overall": 0.0, "critique": "2 concise sentences"},
    "B": {...},
    "C": {...},
    "D": {...}
  },
  "winner_label": "A | B | C | D",
  "verdict_rationale": "3 crisp sentences explaining why the winner beats the other three."
}
"""

_TYPO_TRANS = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
})
_WORD_COUNT_RE = re.compile(r"[^\W_]+(?:['-][^\W_]+)*", re.UNICODE)
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_LEADING_QUOTE_RE = re.compile(r'^[\s"\'«»„“”()\[\]-]+')
_NUMERIC_TOKEN_RE = re.compile(
    r"(?P<prefix>[$€£]\s*)?(?P<num>\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)(?P<suffix>\s*(?:%|k|m|b|x|×))?(?![A-Za-zČĆŠŽĐčćšžđ])",
    re.IGNORECASE | re.UNICODE,
)
_SENTENCE_SPLIT_RE = re.compile(
    r"(?:(?<=[!?…])|(?<!\d)\.|(?<=\d)\.(?=\s+[A-ZČĆŠŽĐ]))\s+",
    re.UNICODE,
)
_META_SCORE_KEYS = frozenset({
    "overall",
    "critique",
    "truth_gate",
    "pull_gate",
    "share_trigger_strength",
    "cold_reader_payoff",
})


def _norm_nfc(text: str | None) -> str:
    """NFC-normalize, fold smart quotes/dashes, collapse whitespace, and lowercase."""
    cleaned = unicodedata.normalize("NFC", str(text or "")).translate(_TYPO_TRANS)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _count_words(text: str | None) -> list[str]:
    """Unicode-aware word tokenization keeping hyphenated compounds & contractions together."""
    cleaned = unicodedata.normalize("NFC", str(text or "")).translate(_TYPO_TRANS)
    return _WORD_COUNT_RE.findall(cleaned)


def _unicode_tokens(text: str | None) -> list[str]:
    """Unicode-aware whole-word lowercase tokens (`[^\\W_]+`) preserving BHS diacritics."""
    return _TOKEN_RE.findall(_norm_nfc(text))


def _normalize_language(language: str | None) -> str:
    raw = str(language or "en").strip().lower().replace("_", "-")
    return raw or "en"


def _is_bhs_language(language: str | None) -> bool:
    lang = _normalize_language(language)
    base = lang.split("-", 1)[0]
    return lang in BHS_LANGUAGES or base in BHS_LANGUAGES


def _normalize_dialect(dialect: str | None) -> str:
    raw = str(dialect or "").strip().lower()
    if raw in ("ijekavian", "ijekavica", "ijekavski"):
        return "ijekavian"
    if raw in ("ekavian", "ekavica", "ekavski"):
        return "ekavian"
    return raw


def _load_hook_rules() -> dict[str, Any]:
    """Read optional `packs/guides/hook_rules.yaml` if present; fall back gracefully to `{}`."""
    try:
        doc = core_data.hook_rules()
    except Exception:
        return {}
    return doc if isinstance(doc, dict) else {}


def _load_bhs_ekavian_leaks() -> dict[str, str]:
    """Read `bhs_ekavian_leaks` from `packs/static/copy_rules.yaml` (plus any hook_rules overrides)."""
    leaks: dict[str, str] = {}
    try:
        copy_rules = core_data.static_copy_rules()
    except Exception:
        copy_rules = {}
    raw_map = copy_rules.get("bhs_ekavian_leaks") if isinstance(copy_rules, dict) else None
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                leaks[_norm_nfc(k)] = _norm_nfc(v)
    hook_rules = _load_hook_rules()
    extra = hook_rules.get("bhs_ekavian_leaks")
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                leaks[_norm_nfc(k)] = _norm_nfc(v)
    return leaks


def _load_bhs_ijekavian_leaks() -> dict[str, str]:
    """Derive unambiguous `ijekavian -> ekavian` reverse leak pairs from `bhs_ekavian_leaks`.

    Filters out identical entries (such as `uporedite: uporedite`) and any ambiguous reverse
    collisions, and overlays any explicit `bhs_ijekavian_leaks` entries if present.
    """
    forward = _load_bhs_ekavian_leaks()
    reverse_candidates: dict[str, set[str]] = {}
    for ek, ijek in forward.items():
        if ek and ijek and ek != ijek:
            reverse_candidates.setdefault(ijek, set()).add(ek)
    leaks: dict[str, str] = {
        ijek: next(iter(eks))
        for ijek, eks in reverse_candidates.items()
        if len(eks) == 1
    }
    try:
        copy_rules = core_data.static_copy_rules()
    except Exception:
        copy_rules = {}
    for container in (copy_rules, _load_hook_rules()):
        extra = container.get("bhs_ijekavian_leaks") if isinstance(container, dict) else None
        if isinstance(extra, dict):
            for k, v in extra.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    nk, nv = _norm_nfc(k), _norm_nfc(v)
                    if nk != nv:
                        leaks[nk] = nv
    return leaks


def _collect_string_list(container: Any) -> list[str]:
    """Flatten a list or `{lang: [...]}` mapping of strings into normalized unique phrases."""
    out: list[str] = []
    if isinstance(container, (list, tuple)):
        for item in container:
            if isinstance(item, str) and item.strip():
                out.append(_norm_nfc(item))
    elif isinstance(container, dict):
        for val in container.values():
            out.extend(_collect_string_list(val))
    return out


def _effective_banned_openers() -> tuple[str, ...]:
    rules = _load_hook_rules()
    merged: list[str] = list(BANNED_OPENERS) + list(BANNED_OPENERS_BHS)
    merged.extend(_collect_string_list(rules.get("banned_openers")))
    return tuple(dict.fromkeys(_norm_nfc(p) for p in merged if p))


def _effective_banned_phrases() -> tuple[str, ...]:
    rules = _load_hook_rules()
    merged: list[str] = list(BANNED_AI_PHRASES) + list(BANNED_AI_PHRASES_BHS)
    merged.extend(_collect_string_list(rules.get("banned_ai_phrases")))
    merged.extend(_collect_string_list(rules.get("banned_phrases")))
    return tuple(dict.fromkeys(_norm_nfc(p) for p in merged if p))


def list_script_profiles() -> list[str]:
    """Return sorted slugs of every declarative Script Studio profile under `packs/scripts/`."""
    return core_data.script_profiles()


def load_script_profile(slug: str) -> dict[str, Any]:
    """Load one declarative Script Studio profile from `packs/scripts/<slug>.yaml`."""
    clean = str(slug or "").strip()
    prof = core_data.script_profile(clean)
    if not prof:
        avail = ", ".join(list_script_profiles()) or "(none)"
        raise ValueError(f"Unknown script profile {slug!r}; available: {avail}")
    return prof


def _resolve_profile(profile: dict[str, Any] | str) -> dict[str, Any]:
    if isinstance(profile, str):
        return load_script_profile(profile)
    if isinstance(profile, dict):
        return profile
    raise TypeError(f"profile must be a slug string or mapping, got {type(profile).__name__}")


def _extract_axis_names(raw_axes: Any) -> tuple[str, ...]:
    if not isinstance(raw_axes, (list, tuple)):
        return ()
    names: list[str] = []
    for item in raw_axes:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
        elif isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
            names.append(item["id"].strip())
    return tuple(dict.fromkeys(names))


def _format_beat_schema(beat_schema: Any) -> str:
    if isinstance(beat_schema, list):
        lines: list[str] = []
        for idx, item in enumerate(beat_schema, 1):
            if isinstance(item, dict):
                num = item.get("beat", idx)
                name = item.get("name", f"beat_{num}")
                role = item.get("role", "")
                vcue = item.get("visual_cue", "")
                line = f"  - Beat {num} (`{name}`): {role}"
                if vcue:
                    line += f" Visual: {vcue}"
                lines.append(line)
            elif isinstance(item, str) and item.strip():
                lines.append(f"  - Beat {idx}: {item.strip()}")
        return "\n".join(lines)
    if isinstance(beat_schema, dict):
        return "\n".join(f"  - {k}: {v}" for k, v in beat_schema.items())
    return f"  - {beat_schema}" if beat_schema else "  - 4 escalating beats (hook -> tension -> proof/turn -> payoff)."


def _language_directive(language: str, dialect: str) -> str:
    lang = _normalize_language(language)
    dial = _normalize_dialect(dialect)
    if _is_bhs_language(lang):
        parts = [
            f"LANGUAGE & VOICE: Write 100% natively in natural spoken BHS (`{lang}`) with complete Latin diacritics (`č, ć, š, ž, đ`) everywhere — never strip diacritics to ASCII.",
            "ZERO ENGLISH CLICHÉ CALQUES: Never translate English AI/marketing idioms literally (strictly forbid: 'otključajte moć', 'podignite vaš', 'u današnjem brzom svijetu/svetu', 'evo u čemu je stvar', 'malo su znali', 'u ovom videu', 'zamislite', 'ćao svima', 'zapratite za više', 'tapiserija', 'svjedočanstvo o').",
        ]
        if dial == "ijekavian":
            parts.append(
                "STRICT IJEKAVIAN DIALECT (Montenegrin / Croatian / Bosnian / ijekavica): Use ONLY ijekavian forms "
                "(`rješenje`, `vrijeme`, `uvijek`, `ovdje`, `gdje`, `cijena`, `svijet`, `uspjeh`, `ljepota`, `povjerenje`, "
                "`bezbjednost`, `sljedeći`, `poslije`, `mlijeko`, `svjetlo`). ZERO ekavian leaks (`rešenje`, `vreme`, `uvek`, `ovde`, `cena`)."
            )
        elif dial == "ekavian":
            parts.append(
                "STRICT EKAVIAN DIALECT (Serbian ekavica): Use ONLY ekavian forms (`rešenje`, `vreme`, `uvek`, `ovde`, "
                "`gde`, `cena`, `svet`, `uspeh`, `lepota`, `poverenje`, `bezbednost`, `sledeći`, `posle`). ZERO ijekavian mixing."
            )
        else:
            parts.append(
                "DIALECT CONSISTENCY: Keep one single consistent regional dialect (ekavian OR ijekavian) throughout the entire script, openers, and on-screen text."
            )
        return "\n".join(parts)
    if lang.startswith("en"):
        return (
            "LANGUAGE & VOICE: Natural, crisp spoken English with zero corporate buzzwords, zero Wikipedia prose, "
            "and zero AI-slop phrases ('fascinating', 'incredible', 'amazing', 'delve', 'tapestry', 'testament', "
            "'journey', 'here's the thing', 'little did they know', 'imagine', 'in this video', 'follow for more')."
        )
    return (
        f"LANGUAGE & VOICE: Write 100% natively in spoken `{lang}` with natural local rhythm, "
        "zero literal English cliché calques, and zero robotic AI filler."
    )


def build_system_prompt(
    profile: dict[str, Any] | str,
    *,
    language: str = "en",
    dialect: str = "",
    goal: str = "",
) -> str:
    """Build a style-specific, multi-language viral scriptwriter system prompt from a profile YAML."""
    prof = _resolve_profile(profile)
    slug = str(prof.get("profile") or prof.get("id") or "faceless-story")
    title = str(prof.get("title") or slug)
    grammar = str(prof.get("production_grammar") or "code_animation")
    dur = prof.get("target_duration_s") or [30, 48]
    wpm = prof.get("wpm_range") or [165, 190]
    word_range = prof.get("word_range") or [115, 145]
    hook_max = int(prof.get("hook_max_words", 16))
    frame0_max = min(6, int(prof.get("frame0_max_words", 6)))
    beats_range = prof.get("beats_range") or [4, 4]
    min_punches = int(prof.get("min_short_punches", 2))
    req_num = bool(prof.get("require_hook_number", False))
    min_openers = max(3, int(prof.get("min_staged_openers", 3)))
    effective_goal = str(goal or prof.get("default_goal") or "views").strip().lower()
    if effective_goal not in VALID_GOALS:
        effective_goal = str(prof.get("default_goal") or "views").strip().lower()
    goal_note = GOAL_DIRECTIONS.get(effective_goal, GOAL_DIRECTIONS["views"])
    formula = str(prof.get("default_formula") or "paradox-payoff")
    mechanisms = prof.get("preferred_hook_mechanisms") or list(HOOK_MECHANISMS[:5])
    closing_rule = str(prof.get("closing_rule") or "Close cleanly with one concrete earned payoff.")
    doctrine = prof.get("doctrine") or []
    beat_schema_text = _format_beat_schema(prof.get("beat_schema"))
    lang = _normalize_language(language)
    dial = _normalize_dialect(dialect)

    hook_rules = _load_hook_rules()
    share_triggers = _collect_string_list(hook_rules.get("share_triggers")) or [
        "identity",
        "high_arousal_emotion",
        "social_currency",
        "practical_value",
        "relatability",
        "triggers",
        "story",
    ]
    hook_num_rule = (
        "Sentence 1 MUST include a specific verified number, year, price, or concrete metric."
        if req_num
        else "Ground sentence 1 in a concrete situation, sensory detail, real cost, or verified proof point."
    )
    beats_desc = f"{beats_range[0]}" if beats_range[0] == beats_range[1] else f"{beats_range[0]} to {beats_range[1]}"
    doctrine_lines = "\n".join(f"- {rule}" for rule in doctrine) if doctrine else "- Keep every line concrete, visual, and grounded in verified facts."

    return f"""\
You are an elite short-form & editorial video script director writing for the `{slug}` Style Pack
({title} | production grammar: `{grammar}` | target duration: {dur[0]}-{dur[1]} s | target pace: {wpm[0]}-{wpm[1]} WPM).

PRIMARY GOAL: `{effective_goal}` — {goal_note}
DEFAULT NARRATIVE FORMULA: `{formula}`

{_language_directive(lang, dial)}

NON-NEGOTIABLE STYLE DOCTRINE (`{slug}`):
1. WORD BUDGET: Strictly {word_range[0]} to {word_range[1]} spoken words total (matching {wpm[0]}-{wpm[1]} WPM for {dur[0]}-{dur[1]} s).
2. OPENING HOOK (sentence 1, <= {hook_max} words): Drop immediately into tension inside 1.8 s. {hook_num_rule}
3. FRAME-0 ON-SCREEN TEXT (<= {frame0_max} words): Adds curiosity/tension; NEVER repeat the opening spoken line verbatim.
4. RHYTHM CONTRAST: Include at least {min_punches} crisp 2-7 word punches between narrative/proof lines for spoken momentum.
5. BEAT STRUCTURE ({beats_desc} beats):
{beat_schema_text}
6. STAGED OPENERS ({min_openers}-5 genuinely distinct openings): Design {min_openers} to 5 genuinely distinct *performed/staged* video openings (different physical visual setup, camera action, SFX, and <= {frame0_max}-word on-screen tension text — NEVER 3 slogans over 1 recycled shot!). Choose mechanisms from: {', '.join(str(m) for m in mechanisms)}.
7. FACTUAL INTEGRITY & ORIGINALITY: Use ONLY verified facts, numbers, dates, and quotes from the SOURCE BRIEF (zero invented stats or hallucinated claims). Never copy 4 or more consecutive words from any reference transcript.
8. CLOSING GRAMMAR: {closing_rule}
9. STYLE-SPECIFIC RULES:
{doctrine_lines}

Return ONLY one valid JSON object matching this exact schema (no markdown fences):
{{
  "title": "Short curiosity title",
  "profile": "{slug}",
  "language": "{lang}",
  "dialect": "{dial}",
  "goal": "{effective_goal}",
  "formula": "{formula}",
  "share_trigger": "1 crisp sentence naming the STEPPS trigger ({', '.join(share_triggers)}) and why a viewer saves or DMs this",
  "payoff_beat": "Exact closing revelation or final spoken button that resolves the opening loop",
  "staged_openers": [
    {{
      "hook_mechanism": "{mechanisms[0] if mechanisms else 'curiosity_gap'}",
      "visual": "Concrete distinct Frame-0 visual/shot/prop (unique per opener — never recycle the same shot)",
      "action": "Specific physical movement, reveal, or camera motion in seconds 0.0-2.0",
      "on_screen_text": "<= {frame0_max} words adding tension (NEVER duplicate the spoken line)",
      "spoken": "Opening spoken hook line (<= {hook_max} words)",
      "sfx": "Concrete real-material or room audio cue",
      "bridge": "Short 1-sentence bridge into Beat 2"
    }}
  ],
  "hook_options": ["Spoken lines matching each staged opener"],
  "script": "Full continuous spoken narration ({word_range[0]}-{word_range[1]} words, clean natural punctuation for TTS)",
  "closing_poster_tagline": "5-8 word punchy editorial tagline for the closing frame",
  "beats": [
    {{
      "beat": 1,
      "name": "short_id",
      "spoken_segment": "Exact slice of script spoken during this beat",
      "on_screen_text": "<= {frame0_max} word visual label/callout",
      "visual_action": "Concrete staging, camera move, and visual proof action matching `{grammar}`"
    }}
  ]
}}
"""


def build_judge_prompt(
    profile: dict[str, Any] | str,
    *,
    language: str = "en",
    dialect: str = "",
) -> str:
    """Build a blind cross-family judge prompt with profile axes, truth/pull gates, and cold-reader payoff."""
    prof = _resolve_profile(profile)
    slug = str(prof.get("profile") or prof.get("id") or "faceless-story")
    title = str(prof.get("title") or slug)
    grammar = str(prof.get("production_grammar") or "code_animation")
    axes = _extract_axis_names(prof.get("judge_axes")) or LEGACY_JUDGE_AXES
    custom_rubrics = prof.get("judge_axis_rubrics") if isinstance(prof.get("judge_axis_rubrics"), dict) else {}
    lang = _normalize_language(language)
    dial = _normalize_dialect(dialect)

    axis_lines = []
    for idx, ax in enumerate(axes, 1):
        desc = custom_rubrics.get(ax) or DEFAULT_AXIS_RUBRICS.get(ax) or f"Score quality of `{ax}` from 0.0 to 10.0."
        axis_lines.append(f"{idx}. {ax}: {desc}")

    lang_audit = ""
    if _is_bhs_language(lang):
        dial_clause = (
            "Verify strict ijekavian consistency (penalize ekavian leaks like rešenje/vreme/uvek/ovde/cena harshly)."
            if dial == "ijekavian"
            else "Verify strict ekavian consistency (penalize ijekavian mixing harshly)."
            if dial == "ekavian"
            else "Verify consistent regional dialect without mixing ekavian and ijekavian."
        )
        lang_audit = (
            f"\nLANGUAGE & DIALECT AUDIT (`{lang}`, dialect=`{dial or 'consistent'}`):\n"
            f"- {dial_clause}\n"
            "- Penalize missing Latin diacritics (`č, ć, š, ž, đ`) and literal English cliché calques.\n"
        )

    axis_json_fields = ", ".join(f'"{ax}": 0.0' for ax in axes)

    return f"""\
You are a ruthlessly objective senior Script Director judging anonymized candidate scripts (Candidate A, B, C, ...)
written for the `{slug}` Style Pack ({title} | production grammar: `{grammar}`).

Score EVERY candidate independently from 0.0 to 10.0 on these strict axes (reserve 9+ for truly gripping,
production-ready scripts; penalize generic AI prose, unsourced claims, and weak staging harshly):
{chr(10).join(axis_lines)}
{lang_audit}
MANDATORY HARD GATES & GEN-3 DIAGNOSTICS (for EVERY candidate):
- truth_gate (boolean HARD PASS/FAIL): `true` ONLY if every number, date, actor, quote, and factual claim traces
  strictly to the SOURCE BRIEF with ZERO hallucinated statistics or invented claims. Set `false` on ANY fabrication.
- pull_gate (boolean HARD PASS/FAIL): `true` ONLY if seconds 0.0-2.0 genuinely stop a cold-feed scroller AND
  `staged_openers` present genuinely distinct visual/action setups (NOT 3 slogans over 1 static shot, and Frame-0
  text does not lazily duplicate the spoken line). Set `false` if the hook is flat, generic, or visually recycled.
- share_trigger_strength (0.0 to 10.0): How strongly would a real viewer save, DM to a friend, or debate this?
- cold_reader_payoff: Act as a cold viewer who has NEVER seen the brief. Reconstruct purely from the script:
  - `reconstructed_desire`: What tension/question/desire grabs the viewer in seconds 0-3?
  - `reconstructed_action`: What concrete mechanism, proof, or demonstration happens in the middle?
  - `reconstructed_payoff`: What exact takeaway/outcome lands at the end?
  - `passed` (boolean): `true` ONLY if all three are crystal clear and the ending genuinely resolves the opening desire.

Return ONLY valid JSON (no markdown fences):
{{
  "scores": {{
    "A": {{
      {axis_json_fields},
      "overall": 0.0,
      "truth_gate": true,
      "pull_gate": true,
      "share_trigger_strength": 0.0,
      "cold_reader_payoff": {{
        "reconstructed_desire": "...",
        "reconstructed_action": "...",
        "reconstructed_payoff": "...",
        "passed": true
      }},
      "critique": "2 concise sentences naming exact strengths and concrete flaws."
    }}
  }},
  "winner_label": "A",
  "verdict_rationale": "3 crisp sentences explaining why the winner beats the other candidates."
}}
"""


def _split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
    return parts


def _phrase_matches(text_norm: str, phrase: str) -> bool:
    if not text_norm or not phrase:
        return False
    pattern = rf"(?<![^\W_]){re.escape(phrase)}(?![^\W_])"
    return bool(re.search(pattern, text_norm, re.UNICODE))


def _scan_bhs_dialect_leaks(texts: list[str], leaks_map: dict[str, str]) -> list[dict[str, str]]:
    if not leaks_map:
        return []
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for text in texts:
        for tok in _unicode_tokens(text):
            expected = leaks_map.get(tok)
            if expected and expected != tok and tok not in seen:
                seen.add(tok)
                found.append({"found": tok, "expected": expected})
    return found


def _check_bhs_ijekavian_leaks(texts: list[str]) -> list[dict[str, str]]:
    """Check for accidental ekavian words when targeting BHS ijekavian."""
    return _scan_bhs_dialect_leaks(texts, _load_bhs_ekavian_leaks())


def _check_bhs_ekavian_leaks(texts: list[str]) -> list[dict[str, str]]:
    """Check for accidental ijekavian words when targeting BHS ekavian."""
    return _scan_bhs_dialect_leaks(texts, _load_bhs_ijekavian_leaks())


def _find_copy_overlaps(texts: list[str], reference_transcript: str, *, min_words: int = 4) -> list[str]:
    """Detect copied runs of `min_words`+ consecutive normalized Unicode words from `reference_transcript`."""
    ref_tokens = _unicode_tokens(reference_transcript)
    if len(ref_tokens) < min_words:
        return []
    ref_ngrams = {
        tuple(ref_tokens[i : i + min_words])
        for i in range(len(ref_tokens) - min_words + 1)
    }
    found: list[str] = []
    seen: set[str] = set()
    for text in texts:
        toks = _unicode_tokens(text)
        if len(toks) < min_words:
            continue
        i = 0
        while i <= len(toks) - min_words:
            if tuple(toks[i : i + min_words]) in ref_ngrams:
                end = i + min_words
                while end < len(toks) and tuple(toks[end - min_words + 1 : end + 1]) in ref_ngrams:
                    end += 1
                span = " ".join(toks[i:end])
                if span not in seen:
                    seen.add(span)
                    found.append(span)
                i = end
            else:
                i += 1
    return found


def _parse_numeric_candidates(raw_num: str, suffix: str) -> tuple[set[str], float | None, bool]:
    """Return canonical numeric signatures for matching across formatting (1,000 / 1.000 / 500k)."""
    suf = (suffix or "").strip().lower()
    has_unit = bool(suf)
    clean_num = raw_num.strip()

    # Determine numeric value & canonical forms
    vals: set[str] = set()
    numeric_val: float | None = None

    thousands_dot = bool(re.fullmatch(r"\d{1,3}(?:\.\d{3})+", clean_num))
    thousands_comma = bool(re.fullmatch(r"\d{1,3}(?:,\d{3})+", clean_num))
    if thousands_dot:
        int_str = clean_num.replace(".", "")
        numeric_val = float(int_str)
        vals.add(int_str)
    elif thousands_comma:
        int_str = clean_num.replace(",", "")
        numeric_val = float(int_str)
        vals.add(int_str)
    else:
        normalized = clean_num.replace(",", ".")
        try:
            numeric_val = float(normalized)
        except ValueError:
            numeric_val = None
        if numeric_val is not None and numeric_val.is_integer():
            vals.add(str(int(numeric_val)))
        else:
            vals.add(normalized.rstrip("0").rstrip(".") if "." in normalized else normalized)

    mult = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}.get(suf)
    if mult and numeric_val is not None:
        scaled = numeric_val * mult
        scaled_str = str(int(scaled)) if scaled.is_integer() else f"{scaled:g}"
        return {scaled_str}, scaled, True

    return vals, numeric_val, has_unit


def _extract_fact_numbers(text: str) -> set[str]:
    norm_text = unicodedata.normalize("NFC", str(text or "")).translate(_TYPO_TRANS)
    sigs: set[str] = set()
    for match in _NUMERIC_TOKEN_RE.finditer(norm_text):
        forms, _, _ = _parse_numeric_candidates(match.group("num"), match.group("suffix") or "")
        sigs.update(forms)
    return sigs


def _find_unsourced_numbers(texts: list[str], verified_facts: str) -> list[str]:
    """Return numeric claims in `texts` not backed by `verified_facts`."""
    if not str(verified_facts or "").strip():
        return []
    allowed = _extract_fact_numbers(verified_facts)
    unsourced: list[str] = []
    seen: set[str] = set()
    for text in texts:
        norm_text = unicodedata.normalize("NFC", str(text or "")).translate(_TYPO_TRANS)
        for match in _NUMERIC_TOKEN_RE.finditer(norm_text):
            raw_full = match.group(0).strip()
            prefix = (match.group("prefix") or "").strip()
            suffix = (match.group("suffix") or "").strip()
            forms, num_val, has_unit = _parse_numeric_candidates(match.group("num"), suffix)
            has_unit = has_unit or bool(prefix)
            # Ignore small narrative ordinals (0..3) when unattached to currency/percent/multiplier units
            if not has_unit and num_val is not None and num_val.is_integer() and 0 <= int(num_val) <= 3:
                continue
            if not (forms & allowed):
                key = raw_full.lower()
                if key not in seen:
                    seen.add(key)
                    unsourced.append(raw_full)
    return unsourced


def _is_frame0_duplicate_of_spoken(on_screen_text: str, spoken: str, *, max_overlap_ratio: float = 0.70) -> bool:
    ost_toks = _unicode_tokens(on_screen_text)
    spk_toks = _unicode_tokens(spoken)
    if not ost_toks or not spk_toks:
        return False
    if ost_toks == spk_toks:
        return True
    if len(ost_toks) >= 3:
        if spk_toks[: len(ost_toks)] == ost_toks:
            return True
        if " ".join(ost_toks) in " ".join(spk_toks):
            return True
    if len(ost_toks) >= 2:
        spk_set = set(spk_toks)
        overlap = sum(1 for tok in ost_toks if tok in spk_set) / len(ost_toks)
        if overlap > max_overlap_ratio:
            return True
    return False


def _lint_staged_openers(
    staged_openers: Any,
    *,
    min_staged_openers: int,
    frame0_max_words: int,
    max_overlap_ratio: float = 0.70,
) -> tuple[list[str], list[str], float, int]:
    """Validate staged_openers structure, distinctness, Frame-0 word cap, and non-duplication."""
    issues: list[str] = []
    frame0_issues: list[str] = []
    penalty = 0.0

    if not isinstance(staged_openers, list):
        return ["staged_openers_invalid_type"], [], 2.0, 0

    count = len(staged_openers)
    if count < min_staged_openers:
        issues.append(f"staged_openers={count} (< {min_staged_openers})")
        penalty += 1.5

    visuals: list[str] = []
    mechanisms: list[str] = []
    pairs: set[tuple[str, str]] = set()
    dup_pair_found = False

    for idx, item in enumerate(staged_openers, 1):
        if not isinstance(item, dict):
            issues.append(f"staged_opener_{idx}_not_object")
            penalty += 0.8
            continue
        missing = [k for k in ("visual", "action", "spoken", "on_screen_text") if not str(item.get(k) or "").strip()]
        if missing:
            issues.append(f"staged_opener_{idx}_missing={missing}")
            penalty += 0.8

        vis_norm = _norm_nfc(item.get("visual"))
        mech_norm = _norm_nfc(item.get("hook_mechanism"))
        if vis_norm:
            visuals.append(vis_norm)
        if mech_norm:
            mechanisms.append(mech_norm)
        if vis_norm or mech_norm:
            pair = (vis_norm, mech_norm)
            if pair in pairs:
                dup_pair_found = True
            pairs.add(pair)

        ost = str(item.get("on_screen_text") or "").strip()
        spk = str(item.get("spoken") or "").strip()
        ost_words = len(_count_words(ost))
        if ost_words > frame0_max_words:
            msg = f"staged_opener_{idx}_frame0_words={ost_words} (max {frame0_max_words})"
            issues.append(msg)
            frame0_issues.append(msg)
            penalty += 0.8
        if ost and spk and _is_frame0_duplicate_of_spoken(ost, spk, max_overlap_ratio=max_overlap_ratio):
            msg = f"staged_opener_{idx}_frame0_duplicates_spoken"
            issues.append(msg)
            frame0_issues.append(msg)
            penalty += 0.9

    if count >= 2:
        unique_visuals = set(visuals)
        unique_mechanisms = set(mechanisms)
        if len(visuals) >= 2 and len(unique_visuals) == 1:
            issues.append("staged_openers_same_visual")
            penalty += 1.5
        elif dup_pair_found:
            issues.append("staged_openers_not_distinct")
            penalty += 1.2
        elif (
            len(unique_visuals) < min(count, min_staged_openers)
            and len(unique_mechanisms) < min(count, min_staged_openers)
        ):
            issues.append("staged_openers_not_distinct")
            penalty += 1.2

    return issues, frame0_issues, min(4.0, penalty), count


def lint_script(
    script_obj: dict[str, Any],
    *,
    word_range: tuple[int, int] | None = None,
    profile: dict[str, Any] | str | None = None,
    language: str = "en",
    dialect: str = "",
    reference_transcript: str = "",
    verified_facts: str = "",
) -> dict[str, Any]:
    """Deterministic multi-style, multi-language viral script lint.

    Backward-compatible with legacy calls (`lint_script(obj)` / `lint_script(obj, word_range=(115, 145))`).
    """
    prof = _resolve_profile(profile) if profile is not None else None
    lang = _normalize_language(language)
    dial = _normalize_dialect(dialect)

    if word_range is not None:
        lo, hi = int(word_range[0]), int(word_range[1])
    elif prof and isinstance(prof.get("word_range"), (list, tuple)) and len(prof["word_range"]) == 2:
        lo, hi = int(prof["word_range"][0]), int(prof["word_range"][1])
    else:
        lo, hi = 115, 145

    hook_max_words = int(prof.get("hook_max_words", 16)) if prof else 16
    frame0_max_words = min(6, int(prof.get("frame0_max_words", 6))) if prof else 6
    min_short_punches = int(prof.get("min_short_punches", 3)) if prof else 3
    require_hook_number = bool(prof.get("require_hook_number", True)) if prof else True
    min_staged_openers = int(prof.get("min_staged_openers", 3)) if prof else 3
    if prof and isinstance(prof.get("beats_range"), (list, tuple)) and len(prof["beats_range"]) == 2:
        beats_lo, beats_hi = int(prof["beats_range"][0]), int(prof["beats_range"][1])
    else:
        beats_lo, beats_hi = 4, 4

    text = re.sub(r"\s+", " ", str(script_obj.get("script") or "").strip())
    words = _count_words(text)
    word_count = len(words)
    sentences = _split_sentences(text)
    first_sentence = sentences[0] if sentences else ""
    hook_words = len(_count_words(first_sentence))

    issues: list[str] = []
    frame0_issues: list[str] = []
    score = 10.0

    if not (lo <= word_count <= hi):
        issues.append(f"word_count={word_count} outside [{lo}, {hi}]")
        score -= min(3.0, abs(word_count - (lo if word_count < lo else hi)) * 0.12)

    if hook_words == 0 or hook_words > hook_max_words:
        issues.append(f"hook_words={hook_words} (target 1..{hook_max_words})")
        score -= 1.8

    low_first = _LEADING_QUOTE_RE.sub("", _norm_nfc(first_sentence))
    banned_openers = _effective_banned_openers()
    if any(
        low_first == op or re.match(rf"^{re.escape(op)}(?![^\W_])", low_first, re.UNICODE)
        for op in banned_openers
    ):
        issues.append("banned_opener")
        score -= 2.0

    if require_hook_number:
        has_hook_specific = bool(re.search(r"\d+", first_sentence))
        if not has_hook_specific:
            issues.append("hook_lacks_concrete_number_or_year")
            score -= 0.7

    low_text = _norm_nfc(text)
    banned_phrases = _effective_banned_phrases()
    banned_hits = [p for p in banned_phrases if _phrase_matches(low_text, p)]
    if banned_hits:
        issues.append(f"banned_ai_phrases={banned_hits}")
        score -= min(3.0, 1.0 * len(banned_hits))

    sent_lens = [len(_count_words(s)) for s in sentences]
    short_punches = sum(1 for n in sent_lens if 2 <= n <= 7)
    if short_punches < min_short_punches:
        issues.append(f"short_punches={short_punches} (< {min_short_punches})")
        score -= 1.0

    beats = script_obj.get("beats") if isinstance(script_obj.get("beats"), list) else []
    if not (beats_lo <= len(beats) <= beats_hi):
        if beats_lo == beats_hi:
            issues.append(f"beats={len(beats)} (expected {beats_lo})")
        else:
            issues.append(f"beats={len(beats)} outside [{beats_lo}, {beats_hi}]")
        score -= 1.2

    # Optional top-level Frame-0 on-screen text cap (<= frame0_max_words, always <= 6)
    hook_rules = _load_hook_rules()
    f0_cfg = hook_rules.get("frame0") if isinstance(hook_rules.get("frame0"), dict) else {}
    max_overlap_ratio = float(f0_cfg.get("max_overlap_ratio") or 0.70)
    for f0_key in ("frame0_text", "on_screen_text"):
        raw_f0 = str(script_obj.get(f0_key) or "").strip()
        if raw_f0:
            f0_n = len(_count_words(raw_f0))
            if f0_n > frame0_max_words:
                msg = f"{f0_key}_words={f0_n} (max {frame0_max_words})"
                issues.append(msg)
                frame0_issues.append(msg)
                score -= 1.0
            if first_sentence and _is_frame0_duplicate_of_spoken(raw_f0, first_sentence, max_overlap_ratio=max_overlap_ratio):
                msg = f"{f0_key}_duplicates_spoken"
                issues.append(msg)
                frame0_issues.append(msg)
                score -= 0.9

    # Validate staged_openers when present
    staged_openers_count = 0
    opener_spoken_texts: list[str] = []
    opener_all_texts: list[str] = []
    if "staged_openers" in script_obj and script_obj.get("staged_openers") is not None:
        raw_openers = script_obj.get("staged_openers")
        so_issues, so_f0_issues, so_penalty, staged_openers_count = _lint_staged_openers(
            raw_openers,
            min_staged_openers=min_staged_openers,
            frame0_max_words=frame0_max_words,
            max_overlap_ratio=max_overlap_ratio,
        )
        issues.extend(so_issues)
        frame0_issues.extend(so_f0_issues)
        score -= so_penalty
        if isinstance(raw_openers, list):
            for item in raw_openers:
                if isinstance(item, dict):
                    if item.get("spoken"):
                        opener_spoken_texts.append(str(item["spoken"]))
                    for k in ("spoken", "on_screen_text", "bridge"):
                        if item.get(k):
                            opener_all_texts.append(str(item[k]))

    # BHS dialect guard (ekavian leaks when dialect == "ijekavian"; reverse ijekavian leaks when dialect == "ekavian")
    dialect_leaks: list[dict[str, str]] = []
    if dial in ("ijekavian", "ekavian"):
        texts_to_check = [
            text,
            str(script_obj.get("title") or ""),
            str(script_obj.get("payoff_beat") or ""),
            str(script_obj.get("closing_poster_tagline") or ""),
            str(script_obj.get("frame0_text") or ""),
            str(script_obj.get("on_screen_text") or ""),
            *opener_all_texts,
        ]
        for b in beats:
            if isinstance(b, dict):
                for bk in ("spoken_segment", "on_screen_text", "scroll_label"):
                    if b.get(bk):
                        texts_to_check.append(str(b[bk]))
        if dial == "ijekavian":
            dialect_leaks = _check_bhs_ijekavian_leaks(texts_to_check)
            if dialect_leaks:
                leak_words = [d["found"] for d in dialect_leaks]
                issues.append(f"bhs_ekavian_leaks={leak_words}")
                score -= min(3.5, 1.0 * len(dialect_leaks))
        else:
            dialect_leaks = _check_bhs_ekavian_leaks(texts_to_check)
            if dialect_leaks:
                leak_words = [d["found"] for d in dialect_leaks]
                issues.append(f"bhs_ijekavian_leaks={leak_words}")
                score -= min(3.5, 1.0 * len(dialect_leaks))

    # 4+ consecutive word originality copy-test against reference_transcript
    copy_cfg = hook_rules.get("copy_test") if isinstance(hook_rules.get("copy_test"), dict) else {}
    min_copy_words = int(copy_cfg.get("max_consecutive_words") or copy_cfg.get("min_overlap_words") or 4)
    copied_phrases: list[str] = []
    if str(reference_transcript or "").strip():
        copied_phrases = _find_copy_overlaps([text, *opener_spoken_texts], reference_transcript, min_words=min_copy_words)
        if copied_phrases:
            issues.append(f"reference_copy_overlap={copied_phrases[:3]}")
            score -= min(4.0, 2.0 + 0.5 * (len(copied_phrases) - 1))

    # Unsourced numeric claim check against verified_facts
    unsourced_numbers: list[str] = []
    if str(verified_facts or "").strip():
        unsourced_numbers = _find_unsourced_numbers([text, *opener_spoken_texts], verified_facts)
        if unsourced_numbers:
            issues.append(f"unsourced_numeric_claims={unsourced_numbers}")
            score -= min(3.5, 1.5 * len(unsourced_numbers))

    return {
        "ok": len(issues) == 0,
        "lint_score": round(max(0.0, min(10.0, score)), 2),
        "word_count": word_count,
        "hook_words": hook_words,
        "sentence_count": len(sentences),
        "short_punches": short_punches,
        "banned_hits": banned_hits,
        "beats_count": len(beats),
        "issues": issues,
        "profile": (prof.get("profile") or prof.get("id")) if prof else None,
        "language": lang,
        "dialect": dial,
        "dialect_leaks": dialect_leaks,
        "copied_phrases": copied_phrases,
        "unsourced_numbers": unsourced_numbers,
        "staged_openers_count": staged_openers_count,
        "frame0_issues": frame0_issues,
    }


def _strip_json_fences(raw: str) -> str:
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def _parse_json_lenient(raw: str, *, context: str = "") -> dict[str, Any]:
    cleaned = _strip_json_fences(raw)
    if not cleaned:
        raise RuntimeError(f"Empty JSON response ({context})")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise RuntimeError(f"Invalid JSON ({context}): {cleaned[:240]!r}")


def _call_google(api_id: str, system: str, user: str, *, temperature: float = 0.7) -> tuple[dict[str, Any], dict[str, int]]:
    api_key = aenv.require("GOOGLE_API_KEY")
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": 16384,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 2048},
        },
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{api_id}:generateContent?key={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Google API {api_id} HTTP {exc.code}: {detail}") from exc
    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    usage = data.get("usageMetadata") or {}
    return _parse_json_lenient(text, context=f"google:{api_id}"), {
        "in": int(usage.get("promptTokenCount") or 0),
        "out": int(usage.get("candidatesTokenCount") or 0),
    }


def _call_anthropic(api_id: str, system: str, user: str, *, temperature: float = 0.7) -> tuple[dict[str, Any], dict[str, int]]:
    api_key = aenv.require("ANTHROPIC_API_KEY")
    # Note: Anthropic 5.5 models (claude-opus-5-5, claude-sonnet-5-5) deprecate `temperature` (HTTP 400)
    # and default to adaptive thinking, so generous max_tokens prevents thinking from starving JSON output.
    body: dict[str, Any] = {
        "model": api_id,
        "max_tokens": 8192,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    if not ("-5-5" in api_id or "-5." in api_id):
        body["temperature"] = temperature
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"Anthropic API {api_id} HTTP {exc.code}: {detail}") from exc
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    usage = data.get("usage") or {}
    stop_reason = data.get("stop_reason")
    return _parse_json_lenient(text, context=f"anthropic:{api_id}:stop={stop_reason}"), {
        "in": int(usage.get("input_tokens") or 0),
        "out": int(usage.get("output_tokens") or 0),
    }


def _call_model(alias: str, system: str, user: str, *, temperature: float = 0.7) -> tuple[dict[str, Any], dict[str, int], float]:
    spec = MODEL_REGISTRY[alias]
    if spec["provider"] == "google":
        obj, toks = _call_google(spec["api_id"], system, user, temperature=temperature)
    else:
        obj, toks = _call_anthropic(spec["api_id"], system, user, temperature=temperature)
    rates = spec["usd_per_mtok"]
    usd = round((toks["in"] * rates["in"] + toks["out"] * rates["out"]) / 1_000_000, 6)
    return obj, toks, usd


def _infer_axes_from_panels(judge_panels: list[dict[str, Any]], blind_map: dict[str, str]) -> tuple[str, ...]:
    observed: list[str] = []
    for jp in judge_panels:
        scores = jp.get("scores") or {}
        for label in blind_map:
            sc = scores.get(label) or {}
            if not isinstance(sc, dict):
                continue
            for key, val in sc.items():
                if key in _META_SCORE_KEYS:
                    continue
                if isinstance(val, (int, float)) and not isinstance(val, bool) and key not in observed:
                    observed.append(key)
    if observed:
        return tuple(observed)
    return LEGACY_JUDGE_AXES


def aggregate_blind_scores(
    candidates: dict[str, dict[str, Any]],
    judge_panels: list[dict[str, Any]],
    blind_map: dict[str, str],
    *,
    axes: tuple[str, ...] | list[str] | None = None,
    profile: dict[str, Any] | str | None = None,
) -> list[dict[str, Any]]:
    """Combine deterministic lint + multi-judge blind rubric scores + hard gates into a ranked leaderboard."""
    if axes is not None:
        resolved_axes = _extract_axis_names(list(axes)) or LEGACY_JUDGE_AXES
    elif profile is not None:
        prof = _resolve_profile(profile)
        resolved_axes = _extract_axis_names(prof.get("judge_axes")) or _infer_axes_from_panels(judge_panels, blind_map)
    else:
        resolved_axes = _infer_axes_from_panels(judge_panels, blind_map)

    rows: list[dict[str, Any]] = []
    for label, alias in blind_map.items():
        cand = candidates[alias]
        axis_avgs: dict[str, float] = {}
        overalls: list[float] = []
        critiques: list[str] = []
        truth_votes: list[bool] = []
        pull_votes: list[bool] = []
        share_vals: list[float] = []
        cold_reader_passes: list[bool] = []
        cold_reader_payoffs: list[dict[str, Any]] = []

        for ax in resolved_axes:
            vals = []
            for jp in judge_panels:
                sc = (jp.get("scores") or {}).get(label) or {}
                if ax in sc and isinstance(sc[ax], (int, float)) and not isinstance(sc[ax], bool):
                    vals.append(float(sc[ax]))
            axis_avgs[ax] = round(sum(vals) / len(vals), 2) if vals else 0.0

        for jp in judge_panels:
            sc = (jp.get("scores") or {}).get(label) or {}
            if "overall" in sc and isinstance(sc["overall"], (int, float)) and not isinstance(sc["overall"], bool):
                overalls.append(float(sc["overall"]))
            else:
                overalls.append(sum(axis_avgs.values()) / len(resolved_axes) if resolved_axes else 0.0)
            if sc.get("critique"):
                critiques.append(f"[{jp.get('judge')}] {sc['critique']}")
            if "truth_gate" in sc and isinstance(sc["truth_gate"], bool):
                truth_votes.append(sc["truth_gate"])
            if "pull_gate" in sc and isinstance(sc["pull_gate"], bool):
                pull_votes.append(sc["pull_gate"])
            if "share_trigger_strength" in sc and isinstance(sc["share_trigger_strength"], (int, float)) and not isinstance(sc["share_trigger_strength"], bool):
                share_vals.append(float(sc["share_trigger_strength"]))
            crp = sc.get("cold_reader_payoff")
            if isinstance(crp, dict):
                cold_reader_payoffs.append({"judge": jp.get("judge"), **crp})
                if isinstance(crp.get("passed"), bool):
                    cold_reader_passes.append(crp["passed"])

        judge_avg = round(sum(overalls) / len(overalls), 2) if overalls else 0.0
        lint_sc = float((cand.get("lint") or {}).get("lint_score") or 0.0)
        base_score = 0.75 * judge_avg + 0.25 * lint_sc

        truth_fail_ratio = (
            sum(1 for v in truth_votes if not v) / len(truth_votes)
            if truth_votes
            else 0.0
        )
        pull_fail_ratio = (
            sum(1 for v in pull_votes if not v) / len(pull_votes)
            if pull_votes
            else 0.0
        )
        cold_fail_ratio = (
            sum(1 for v in cold_reader_passes if not v) / len(cold_reader_passes)
            if cold_reader_passes
            else 0.0
        )

        truth_gate_passed = truth_fail_ratio == 0.0
        pull_gate_passed = pull_fail_ratio == 0.0
        gate_penalty = round(3.5 * truth_fail_ratio + 2.5 * pull_fail_ratio + 0.8 * cold_fail_ratio, 2)

        adjusted_score = max(0.0, base_score - gate_penalty)
        if truth_fail_ratio >= 0.5:
            adjusted_score = min(adjusted_score, 4.9)
        if pull_fail_ratio >= 0.5:
            adjusted_score = min(adjusted_score, 5.9)
        final_score = round(adjusted_score, 2)

        reg_entry = MODEL_REGISTRY.get(alias) or {"label": alias, "api_id": alias}
        rows.append({
            "model": alias,
            "label": reg_entry["label"],
            "api_id": reg_entry["api_id"],
            "blind_slot": label,
            "final_score": final_score,
            "blind_judge_score": judge_avg,
            "lint_score": lint_sc,
            "word_count": (cand.get("lint") or {}).get("word_count", 0),
            "hook_words": (cand.get("lint") or {}).get("hook_words", 0),
            "lint_issues": (cand.get("lint") or {}).get("issues") or [],
            "axes": axis_avgs,
            "truth_gate_passed": truth_gate_passed,
            "pull_gate_passed": pull_gate_passed,
            "gate_penalty": gate_penalty,
            "share_trigger_strength": round(sum(share_vals) / len(share_vals), 2) if share_vals else None,
            "cold_reader_payoff_passed": all(cold_reader_passes) if cold_reader_passes else None,
            "cold_reader_payoffs": cold_reader_payoffs,
            "critiques": critiques,
            "cost_usd": cand.get("cost_usd", 0.0),
        })
    rows.sort(
        key=lambda r: (
            r["truth_gate_passed"] and r["pull_gate_passed"],
            r["final_score"],
            r["blind_judge_score"],
            r["lint_score"],
        ),
        reverse=True,
    )
    return rows


def render_report_markdown(report: dict[str, Any]) -> str:
    """Render a clean human-readable Markdown report of the multi-model Script A/B Test."""
    winner = report["winner"]
    profile_slug = report.get("profile") or "faceless-story"
    lang = report.get("language") or "en"
    dialect = report.get("dialect") or ""
    goal = report.get("goal") or ""

    heading_prefix = (
        "Faceless Script Multi-Model A/B Test"
        if "profile" not in report
        else f"Script Studio Multi-Model A/B Test (`{profile_slug}`)"
    )
    lines = [
        f"# {heading_prefix} — {report.get('brand', '')}",
        "",
        f"- **Autonomous Winner:** **{winner['label']} (`{winner['api_id']}`)** — Final Score **`{winner['final_score']}/10`** (Blind Panel `{winner['blind_judge_score']}/10`, Lint `{winner['lint_score']}/10`, `{winner['word_count']}` words)",
        f"- **Blind Judge Panel:** {', '.join(report.get('judges') or [])} (shuffled anonymous slots)",
        f"- **Total Benchmark Cost:** `${report.get('total_cost_usd', 0):.5f}`",
    ]
    if "profile" in report:
        meta_bits = [f"Profile `{profile_slug}`", f"Language `{lang}`"]
        if dialect:
            meta_bits.append(f"Dialect `{dialect}`")
        if goal:
            meta_bits.append(f"Goal `{goal}`")
        lines.append(f"- **Run Config:** {' | '.join(meta_bits)}")

    has_gen3_cols = any(
        row.get("share_trigger_strength") is not None or row.get("cold_reader_payoff_passed") is not None
        for row in report.get("leaderboard") or []
    )

    lines.extend(["", "## Leaderboard", ""])
    if has_gen3_cols:
        lines.extend([
            "| Rank | Model | API ID | Final | Blind Judge | Lint | Words | Hook | Payoff | Truth | Pull | Share | Cost |",
            "|---:|---|---|---:|---:|---:|---:|---:|---:|:---:|:---:|---:|---:|",
        ])
        for rank, row in enumerate(report["leaderboard"], 1):
            ax = row["axes"]
            crown = " **WINNER**" if rank == 1 else ""
            payoff_val = ax.get("payoff_and_retention", ax.get("twist_and_payoff", 0))
            truth_txt = "PASS" if row.get("truth_gate_passed", True) else "FAIL"
            pull_txt = "PASS" if row.get("pull_gate_passed", True) else "FAIL"
            share_txt = f"{row['share_trigger_strength']}" if row.get("share_trigger_strength") is not None else "-"
            lines.append(
                f"| {rank} | {row['label']}{crown} | `{row['api_id']}` | **{row['final_score']}** | "
                f"{row['blind_judge_score']} | {row['lint_score']} | {row['word_count']} | "
                f"{ax.get('hook_stop_power', 0)} | {payoff_val} | {truth_txt} | {pull_txt} | {share_txt} | `${row['cost_usd']:.4f}` |"
            )
    else:
        lines.extend([
            "| Rank | Model | API ID | Final | Blind Judge | Lint | Words | Hook | Twist | Cutaway | Cost |",
            "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for rank, row in enumerate(report["leaderboard"], 1):
            ax = row["axes"]
            crown = " **WINNER**" if rank == 1 else ""
            lines.append(
                f"| {rank} | {row['label']}{crown} | `{row['api_id']}` | **{row['final_score']}** | "
                f"{row['blind_judge_score']} | {row['lint_score']} | {row['word_count']} | "
                f"{ax.get('hook_stop_power', 0)} | {ax.get('twist_and_payoff', ax.get('payoff_and_retention', 0))} | "
                f"{ax.get('cutaway_visualizability', ax.get('visual_staging', 0))} | `${row['cost_usd']:.4f}` |"
            )

    lines.extend(["", "## Winning Script (Autonomous Verdict)", ""])
    win_obj = report["candidates"][winner["model"]]["output"]
    lines.append(f"**Title:** {win_obj.get('title', '')}")
    if win_obj.get("share_trigger"):
        lines.append(f"**Share Trigger:** {win_obj.get('share_trigger')}")
    lines.append("")
    lines.append(f"> {win_obj.get('script', '')}")
    lines.append("")

    if isinstance(win_obj.get("staged_openers"), list) and win_obj["staged_openers"]:
        lines.extend(["### Winning Staged Openers", ""])
        for idx, op in enumerate(win_obj["staged_openers"], 1):
            if not isinstance(op, dict):
                continue
            lines.append(
                f"{idx}. **`{op.get('hook_mechanism', '')}`** — Frame-0: `{op.get('on_screen_text', '')}` | "
                f"Visual: {op.get('visual', '')} | Action: {op.get('action', '')} | Spoken: \"{op.get('spoken', '')}\""
            )
        lines.append("")

    lines.append("## Judge Verdicts & All Candidate Hooks")
    lines.append("")
    for jp in report.get("judge_panels") or []:
        lines.append(
            f"- **Judge `{jp['judge']}`** picked slot `{jp.get('winner_label')}` "
            f"(`{report['blind_map'].get(jp.get('winner_label'), '?')}`): {jp.get('verdict_rationale', '')}"
        )
    lines.append("")
    for row in report["leaderboard"]:
        cand_out = report["candidates"][row["model"]]["output"]
        first = _split_sentences(cand_out.get("script", ""))
        hook = first[0] if first else ""
        lines.append(f"### {row['label']} (`{row['api_id']}`) — `{row['final_score']}/10`")
        lines.append(f"- **Opening Hook:** \"{hook}\"")
        lines.append(f"- **Lint Issues:** {', '.join(row['lint_issues']) or 'None (10/10)'}")
        if row.get("cold_reader_payoff_passed") is not None:
            crp_status = "PASS" if row["cold_reader_payoff_passed"] else "FAIL"
            lines.append(f"- **Cold-Reader Payoff:** {crp_status}")
        for cr in row["critiques"]:
            lines.append(f"- {cr}")
        lines.append("")
    return "\n".join(lines)


def run_bench(
    brief: str,
    brand: str,
    out_dir: Path,
    *,
    models: list[str] | None = None,
    judges: list[str] | None = None,
    seed: int = 20261205,
    profile: str | dict[str, Any] = "faceless-story",
    language: str = "en",
    dialect: str = "",
    goal: str = "",
    reference_transcript: str = "",
) -> dict[str, Any]:
    """Execute the multi-model script A/B test, blind judge panel, and autonomous verdict."""
    out_dir.mkdir(parents=True, exist_ok=True)
    models = models or ["neon", "carbon", "opus-5.5", "sonnet-5.5"]
    judges = judges or ["neon", "opus-5.5"]

    profile_doc = _resolve_profile(profile)
    profile_slug = str(profile_doc.get("profile") or profile_doc.get("id") or "faceless-story")
    lang = _normalize_language(language)
    dial = _normalize_dialect(dialect)
    effective_goal = str(goal or profile_doc.get("default_goal") or "views").strip().lower()

    system_prompt = build_system_prompt(profile_doc, language=lang, dialect=dial, goal=effective_goal)
    judge_prompt = build_judge_prompt(profile_doc, language=lang, dialect=dial)

    dur = profile_doc.get("target_duration_s") or [40, 48]
    wpm = profile_doc.get("wpm_range") or [170, 190]
    word_range = profile_doc.get("word_range") or [115, 145]
    aspect = str(profile_doc.get("aspect") or "9:16")

    user_lines = [
        f"BRAND: {brand}",
        f"SCRIPT PROFILE: {profile_slug} ({profile_doc.get('title', profile_slug)} | {aspect} | {profile_doc.get('production_grammar', '')})",
        f"TARGET DURATION & PACE: {dur[0]}-{dur[1]} s at ~{wpm[0]}-{wpm[1]} WPM ({word_range[0]}-{word_range[1]} words total)",
        f"LANGUAGE: {lang}" + (f" ({dial})" if dial else ""),
        f"GOAL: {effective_goal}",
        "",
        f"SOURCE BRIEF & VERIFIED FACTS:\n{brief}",
    ]
    if str(reference_transcript or "").strip():
        user_lines.extend([
            "",
            "REFERENCE TRANSCRIPT (for rhythm inspiration ONLY — NEVER copy 4+ consecutive words):",
            reference_transcript.strip(),
        ])
    user_prompt = "\n".join(user_lines) + "\n"

    candidates: dict[str, dict[str, Any]] = {}
    total_cost = 0.0

    def _gen_one(alias: str) -> tuple[str, dict[str, Any]]:
        obj, toks, usd = _call_model(alias, system_prompt, user_prompt, temperature=0.75)
        lint = lint_script(
            obj,
            profile=profile_doc,
            language=lang,
            dialect=dial,
            reference_transcript=reference_transcript,
            verified_facts=brief,
        )
        return alias, {"output": obj, "tokens": toks, "cost_usd": usd, "lint": lint}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(models)) as pool:
        for alias, res in pool.map(_gen_one, models):
            candidates[alias] = res
            total_cost += float(res["cost_usd"])

    rng = random.Random(seed)
    shuffled = list(models)
    rng.shuffle(shuffled)
    slots = ["A", "B", "C", "D", "E", "F"][: len(shuffled)]
    blind_map = dict(zip(slots, shuffled))

    judge_user_parts = [
        f"BRAND: {brand}",
        f"PROFILE: {profile_slug} | LANGUAGE: {lang}" + (f" ({dial})" if dial else ""),
        f"SOURCE BRIEF:\n{brief}\n",
        "EVALUATE THESE ANONYMIZED CANDIDATE SCRIPTS:\n",
    ]
    for slot, alias in blind_map.items():
        c = candidates[alias]["output"]
        judge_user_parts.append(
            f"=== CANDIDATE {slot} ===\n"
            f"Title: {c.get('title', '')}\n"
            f"Goal: {c.get('goal', effective_goal)} | Share trigger: {c.get('share_trigger', '')}\n"
            f"Staged openers: {json.dumps(c.get('staged_openers', []), ensure_ascii=False)}\n"
            f"Script ({candidates[alias]['lint']['word_count']} words): {c.get('script', '')}\n"
            f"Payoff beat: {c.get('payoff_beat', '')}\n"
            f"Beats: {json.dumps(c.get('beats', []), ensure_ascii=False)}\n"
        )
    judge_user = "\n".join(judge_user_parts)

    judge_panels: list[dict[str, Any]] = []

    def _judge_one(j_alias: str) -> dict[str, Any]:
        obj, toks, usd = _call_model(j_alias, judge_prompt, judge_user, temperature=0.1)
        obj["judge"] = j_alias
        obj["judge_api_id"] = MODEL_REGISTRY[j_alias]["api_id"]
        obj["tokens"] = toks
        obj["cost_usd"] = usd
        return obj

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(judges)) as pool:
        for jp in pool.map(_judge_one, judges):
            judge_panels.append(jp)
            total_cost += float(jp["cost_usd"])

    leaderboard = aggregate_blind_scores(candidates, judge_panels, blind_map, profile=profile_doc)
    winner = leaderboard[0]
    report = {
        "brand": brand,
        "profile": profile_slug,
        "language": lang,
        "dialect": dial,
        "goal": effective_goal,
        "models_tested": models,
        "judges": judges,
        "blind_map": blind_map,
        "winner": winner,
        "winning_script": candidates[winner["model"]]["output"],
        "leaderboard": leaderboard,
        "judge_panels": judge_panels,
        "candidates": candidates,
        "total_cost_usd": round(total_cost, 6),
    }
    (out_dir / "script_ab_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "script_ab_report.md").write_text(render_report_markdown(report), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run Multi-Style, Multi-Language Script & Hook Studio A/B Bench")
    ap.add_argument("--list-profiles", action="store_true", help="List available Script Studio profiles and exit 0")
    ap.add_argument("--profile", default="faceless-story", help="Script Studio profile slug under packs/scripts/")
    ap.add_argument("--language", default="en", help="Target script language (e.g. en, sr, hr, bs, cnr, bhs)")
    ap.add_argument("--dialect", default="", help="Optional regional dialect (e.g. ekavian, ijekavian)")
    ap.add_argument("--goal", default="", help="Optional campaign goal override (views, follows, trust, leads)")
    ap.add_argument("--reference-transcript-file", default=None, help="Optional reference transcript for 4-word copy-test")
    ap.add_argument("--brief-file", default=None, help="Path to brief text/markdown file")
    ap.add_argument("--brand", default=None, help="Brand name")
    ap.add_argument("--out", default=None, help="Output directory for script_ab_report.{json,md}")
    ap.add_argument("--models", default="neon,carbon,opus-5.5,sonnet-5.5")
    ap.add_argument("--judges", default="neon,opus-5.5")
    args = ap.parse_args(argv)

    if args.list_profiles:
        for slug in list_script_profiles():
            prof = load_script_profile(slug)
            wr = prof.get("word_range") or [0, 0]
            print(
                f"{slug}\t{prof.get('title', slug)}\t"
                f"grammar={prof.get('production_grammar', '')}\t"
                f"words={wr[0]}-{wr[1]}\tgoal={prof.get('default_goal', '')}"
            )
        return 0

    missing = [flag for flag, val in (("--brief-file", args.brief_file), ("--brand", args.brand), ("--out", args.out)) if not val]
    if missing:
        ap.error(f"the following arguments are required: {', '.join(missing)}")

    brief = Path(args.brief_file).read_text(encoding="utf-8")
    reference_transcript = (
        Path(args.reference_transcript_file).read_text(encoding="utf-8")
        if args.reference_transcript_file
        else ""
    )
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    judges = [j.strip() for j in args.judges.split(",") if j.strip()]
    report = run_bench(
        brief,
        args.brand,
        Path(args.out),
        models=models,
        judges=judges,
        profile=args.profile,
        language=args.language,
        dialect=args.dialect,
        goal=args.goal,
        reference_transcript=reference_transcript,
    )
    w = report["winner"]
    print(
        f"script_bench: ok | profile={report['profile']} lang={report['language']} | "
        f"winner={w['label']} ({w['api_id']}) "
        f"score={w['final_score']}/10 (judge={w['blind_judge_score']}, lint={w['lint_score']}, words={w['word_count']}) "
        f"| total_cost=${report['total_cost_usd']:.5f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
