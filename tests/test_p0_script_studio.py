"""Offline tests for P0 Multi-Style, Multi-Language Script & Hook Studio (`packs/scripts/*.yaml` & `tools/script_bench.py`)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from core import catalog, data as core_data
from tools import script_bench

EXPECTED_PROFILES = (
    "creator-talking-reel",
    "data-news-breakdown",
    "faceless-story",
    "saas-product-demo",
    "ugc-handheld-phone",
    "youtube-editorial",
)

CORE_JUDGE_AXES = (
    "hook_stop_power",
    "truth_and_proof",
    "visual_staging",
    "spoken_rhythm_and_cadence",
    "payoff_and_retention",
    "zero_ai_slop",
)


def _good_en_staged_openers() -> list[dict[str, str]]:
    return [
        {
            "hook_mechanism": "specificity_numbers",
            "visual": "3D cutaway surgical lamp snapping open above a 1953 Hartford operating table",
            "action": "Camera plunges vertically through ceiling rafters into the brass clock face",
            "on_screen_text": "HARTFORD · 1953",
            "spoken": "In 1953, a 27-year-old bicycle mechanic walked into surgery and lost every tomorrow forever.",
            "sfx": "Crisp mechanical clock-gear click",
            "bridge": "His seizures stopped, yet every thirty seconds his entire world reset to zero.",
        },
        {
            "hook_mechanism": "curiosity_gap",
            "visual": "Close-up cutaway desk with a tilted shaving mirror hiding a five-pointed paper star",
            "action": "Pencil hand traces a razor-sharp star line while the subject looks baffled",
            "on_screen_text": "THE IMPOSSIBLE STAR",
            "spoken": "A man who could not remember his own doctor traced a flawless star blind.",
            "sfx": "Dry graphite scratching heavy paper",
            "bridge": "How did his hands learn a skill his conscious brain swore he never saw?",
        },
        {
            "hook_mechanism": "stakes_cost",
            "visual": "Stacked identical 1957 magazines piled waist-high beside a quiet hospital armchair",
            "action": "Calendar pages flip violently off the wall while the teacup stays untouched",
            "on_screen_text": "RESET EVERY 30s",
            "spoken": "Every thirty seconds, Henry Molaison shook his own doctor's hand for the first time.",
            "sfx": "Rapid paper flip ending in dead room silence",
            "bridge": "One 1953 operation split human memory into two hidden vaults.",
        },
    ]


def _good_bhs_ijekavian_staged_openers() -> list[dict[str, str]]:
    return [
        {
            "hook_mechanism": "in_media_res",
            "visual": "Ruka u jutarnjoj svjetlosti otvara staklenu bočicu kreme iznad drvenog stola",
            "action": "Kap kreme pada na nadlanicu dok telefon lagano prilazi teksturi",
            "on_screen_text": "BEZ TEŠKOG SJAJA",
            "spoken": "Tri sedmice sam bježala od ove kreme dok nisam vidjela kožu ujutro.",
            "sfx": "Tihi klik staklenog poklopca u sobi",
            "bridge": "Mislila sam da će lice opet biti masno poslije pola sata.",
        },
        {
            "hook_mechanism": "mistake_negativity",
            "visual": "Polica u kupatilu puna napola potrošenih bijelih tuba na dnevnom svjetlu",
            "action": "Ruka sklanja tri stare bočice u stranu i ostavlja jednu jednostavnu staklenku",
            "on_screen_text": "TRI POGREŠNE KREME",
            "spoken": "Četiri skupe kreme nisu pomogle jer sam stalno birala pogrešnu bazu.",
            "sfx": "Lagano pomjeranje bočica po keramičkoj polici",
            "bridge": "Tek kad sam pročitala sastav shvatila sam gdje griješim svaki dan.",
        },
        {
            "hook_mechanism": "transformation",
            "visual": "Krupni plan lica pored otvorenog prozora na prirodnom podnevnom svjetlu",
            "action": "Kreatorka okreće obraz prema prozoru i prelazi prstima preko suve zone",
            "on_screen_text": "SEDAM DANA KASNIJE",
            "spoken": "Poslije sedam dana zatezanje oko obraza je nestalo bez ikakvog filtera.",
            "sfx": "Prirodni tihi ambijent sobe bez muzike",
            "bridge": "Evo kako izgleda odmah nakon nanošenja i šta mi jedino smeta.",
        },
    ]


# --- 1. Declarative YAML Schema Tests -----------------------------------------------------------


def test_all_six_script_profiles_exist_and_satisfy_schema():
    slugs = script_bench.list_script_profiles()
    assert slugs == sorted(EXPECTED_PROFILES)
    assert core_data.script_profiles() == sorted(EXPECTED_PROFILES)

    for slug in EXPECTED_PROFILES:
        prof = script_bench.load_script_profile(slug)
        assert prof["version"] == 1
        assert prof["profile"] == slug
        assert isinstance(prof["title"], str) and prof["title"].strip()

        # production_grammar matches both canonical enum and shipped Style Pack
        style_yaml = yaml.safe_load((Path("packs/styles") / slug / "style.yaml").read_text(encoding="utf-8"))
        assert prof["production_grammar"] in catalog.PRODUCTION_GRAMMARS
        assert prof["production_grammar"] == style_yaml["production_grammar"]

        for pair_key in ("target_duration_s", "wpm_range", "word_range", "beats_range"):
            pair = prof[pair_key]
            assert isinstance(pair, list) and len(pair) == 2, f"{slug}.{pair_key}"
            assert all(isinstance(v, int) for v in pair) and 0 < pair[0] <= pair[1]

        assert isinstance(prof["hook_max_words"], int) and 6 <= prof["hook_max_words"] <= 20
        assert isinstance(prof["frame0_max_words"], int) and 1 <= prof["frame0_max_words"] <= 6
        assert isinstance(prof["min_short_punches"], int) and prof["min_short_punches"] >= 2
        assert isinstance(prof["require_hook_number"], bool)
        assert isinstance(prof["min_staged_openers"], int) and prof["min_staged_openers"] >= 3
        assert prof["default_goal"] in script_bench.VALID_GOALS
        assert isinstance(prof["default_formula"], str) and prof["default_formula"].strip()

        mechs = prof["preferred_hook_mechanisms"]
        assert isinstance(mechs, list) and len(mechs) >= 3
        assert set(mechs).issubset(set(script_bench.HOOK_MECHANISMS))

        assert isinstance(prof["closing_rule"], str) and len(prof["closing_rule"].strip()) >= 20
        assert isinstance(prof["doctrine"], list) and len(prof["doctrine"]) >= 5
        assert isinstance(prof["beat_schema"], list) and len(prof["beat_schema"]) >= 4

        axes = prof["judge_axes"]
        assert isinstance(axes, list) and len(axes) >= 7
        for core_ax in CORE_JUDGE_AXES:
            assert core_ax in axes, f"{slug} missing core axis {core_ax}"

    # Verify key profile-specific invariants from spec
    fs = script_bench.load_script_profile("faceless-story")
    assert fs["word_range"] == [115, 145]
    assert fs["beats_range"] == [4, 4]
    assert fs["hook_max_words"] == 16
    assert fs["min_short_punches"] == 3
    assert fs["require_hook_number"] is True

    dnb = script_bench.load_script_profile("data-news-breakdown")
    assert dnb["require_hook_number"] is True
    assert dnb["hook_max_words"] == 14

    ugc = script_bench.load_script_profile("ugc-handheld-phone")
    assert ugc["require_hook_number"] is False
    assert ugc["hook_max_words"] == 12


def test_load_unknown_script_profile_raises():
    with pytest.raises(ValueError, match="Unknown script profile"):
        script_bench.load_script_profile("nonexistent-style")


# --- 2. Prompt Builder Tests (Multi-Style & Multi-Language) -------------------------------------


def test_build_system_and_judge_prompts_en_sr_ekavian_and_bhs_ijekavian():
    # EN: saas-product-demo
    saas = script_bench.load_script_profile("saas-product-demo")
    sys_en = script_bench.build_system_prompt(saas, language="en", goal="leads")
    for token in (
        "saas-product-demo",
        "PRIMARY GOAL: `leads`",
        "staged_openers",
        "hook_mechanism",
        "on_screen_text",
        "share_trigger",
        "payoff_beat",
        "\"bridge\"",
        "75 to 125 spoken words",
    ):
        assert token in sys_en

    judge_en = script_bench.build_judge_prompt(saas, language="en")
    for token in (
        "truth_gate",
        "pull_gate",
        "share_trigger_strength",
        "cold_reader_payoff",
        "reconstructed_desire",
        "reconstructed_action",
        "reconstructed_payoff",
        "product_proof_in_motion",
    ):
        assert token in judge_en

    # SR ekavian: creator-talking-reel
    ctr = script_bench.load_script_profile("creator-talking-reel")
    sys_sr = script_bench.build_system_prompt(ctr, language="sr", dialect="ekavian", goal="follows")
    assert "STRICT EKAVIAN DIALECT" in sys_sr
    assert "rešenje" in sys_sr
    assert "ZERO ENGLISH CLICHÉ CALQUES" in sys_sr
    assert "č, ć, š, ž, đ" in sys_sr
    judge_sr = script_bench.build_judge_prompt(ctr, language="sr", dialect="ekavian")
    assert "strict ekavian consistency" in judge_sr
    assert "direct_to_camera_authenticity" in judge_sr

    # CG / BHS ijekavian: ugc-handheld-phone
    ugc = script_bench.load_script_profile("ugc-handheld-phone")
    sys_cg = script_bench.build_system_prompt(ugc, language="cnr", dialect="ijekavian", goal="trust")
    assert "STRICT IJEKAVIAN DIALECT" in sys_cg
    assert "rješenje" in sys_cg
    assert "ZERO ekavian leaks" in sys_cg
    judge_cg = script_bench.build_judge_prompt(ugc, language="cnr", dialect="ijekavian")
    assert "strict ijekavian consistency" in judge_cg
    assert "ugc_believability" in judge_cg


# --- 3. Deterministic Lint Tests (BHS, Dialect, Copy-Test, Staged Openers, Facts) ---------------


def test_lint_script_passes_clean_en_script_with_staged_openers_and_facts():
    prof = script_bench.load_script_profile("faceless-story")
    script = (
        "In 1953, a 27-year-old bicycle mechanic walked into surgery and lost every tomorrow forever. "
        "Henry Molaison suffered brutal seizures, so a Hartford surgeon removed two thumb-sized chambers deep inside his brain. "
        "The seizures stopped. His memory vanished. "
        "Every thirty seconds, Henry's world wiped completely blank. "
        "He read the same magazine a hundred times, greeting his own doctor like a stranger every single morning. "
        "Then in 1957, psychologist Brenda Milner placed a mirror and a five-pointed star on his desk. "
        "She asked him to trace it watching only the reflection. "
        "Day one was chaos. Day two got sharper. By day three, Henry traced a flawless star. "
        "Yet he swore he had never seen that test before. "
        "His conscious vault was gone. His hidden hands remembered everything."
    )
    facts = (
        "In 1953, 27-year-old Henry Molaison had epilepsy surgery in Hartford. "
        "His conscious memory reset every 30 seconds. In 1957, Brenda Milner ran a 3-day mirror star test."
    )
    ref_transcript = "In 1963 a farmer knocked down a basement wall in Turkey and found an entire city underground."
    obj = {
        "title": "The 30-Second Prisoner",
        "goal": "views",
        "share_trigger": "People immediately test whether their own habits live outside conscious memory.",
        "payoff_beat": "His conscious vault was gone. His hidden hands remembered everything.",
        "staged_openers": _good_en_staged_openers(),
        "script": script,
        "beats": [{"beat": i, "name": f"b{i}"} for i in range(1, 5)],
    }
    res = script_bench.lint_script(
        obj,
        profile=prof,
        language="en",
        reference_transcript=ref_transcript,
        verified_facts=facts,
    )
    assert res["ok"] is True, res
    assert res["lint_score"] == 10.0
    assert res["staged_openers_count"] == 3
    assert res["copied_phrases"] == []
    assert res["unsourced_numbers"] == []
    assert res["dialect_leaks"] == []


def test_lint_script_passes_clean_bhs_ijekavian_ugc_script():
    prof = script_bench.load_script_profile("ugc-handheld-phone")
    bhs_script = (
        "Tri sedmice sam bježala od ove kreme dok nisam vidjela kožu ujutro. "
        "Svaka hidratantna krema ranije mi je ostavljala težak sjaj na čelu poslije pola sata. "
        "Odustala sam potpuno. "
        "Onda mi je prijateljica u Podgorici dala ovu laganu formulu bez mirisa da je testiram sedam dana. "
        "Tekstura je kao hladna voda. Upije se za deset sekundi. "
        "Nema peckanja oko očiju, nema bijelog traga pod šminkom, a obrazi ostaju mirni cijeli dan. "
        "Jedina mana je mala staklena bočica koja se brzo troši ako je nosiš svuda. "
        "Ipak, za suvu kožu na vjetru, ovo je jedino rješenje koje stvarno koristim svako jutro."
    )
    facts = "Lagana krema bez mirisa iz Podgorice, test od 7 dana, upija se za 10 sekundi."
    obj = {
        "title": "Test kreme bez filtera",
        "goal": "trust",
        "share_trigger": "Ljudi sa suvom kožom šalju drugaricama iskren test sa manom.",
        "payoff_beat": "Ovo je jedino rješenje koje stvarno koristim svako jutro.",
        "staged_openers": _good_bhs_ijekavian_staged_openers(),
        "script": bhs_script,
        "beats": [{"beat": i, "name": f"b{i}"} for i in range(1, 5)],
    }
    res = script_bench.lint_script(
        obj,
        profile=prof,
        language="cnr",
        dialect="ijekavian",
        verified_facts=facts,
    )
    assert res["ok"] is True, res
    assert res["lint_score"] == 10.0
    assert res["dialect_leaks"] == []
    assert res["staged_openers_count"] == 3


def test_lint_script_catches_bhs_banned_openers_and_ai_calques():
    prof = script_bench.load_script_profile("creator-talking-reel")
    bad = {
        "title": "Loš uvod",
        "script": (
            "Zamislite koliko je fascinantno kad u ovom videu otključajte moć vašeg brenda "
            "u današnjem brzom svijetu jer malo su znali da zapratite za više donosi rezultate."
        ),
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res = script_bench.lint_script(bad, profile=prof, language="cnr", dialect="ijekavian")
    assert res["ok"] is False
    assert "banned_opener" in res["issues"]
    assert "u ovom videu" in res["banned_hits"]
    assert "otključajte moć" in res["banned_hits"]
    assert "zapratite za više" in res["banned_hits"]
    assert res["lint_score"] < 5.0


def test_lint_script_catches_bhs_ijekavian_leaks_and_allows_ekavian_when_ekavian():
    prof = script_bench.load_script_profile("ugc-handheld-phone")
    ekavian_script = (
        "Tri nedelje sam testirala ovu kremu bez ikakvih očekivanja ujutro. "
        "Ranije sam uvek trošila vreme na teške formule čija je cena bila previsoka. "
        "Sve je stalo odmah. "
        "Ovde je tekstura lagana i koža ostaje mirna bez masnog sjaja ceo dan. "
        "Rešenje je bilo jednostavnije nego što sam mislila. "
        "Posle sedam dana više ne tražim drugu kremu za hladno jutro. "
        "Iskreno, ovo mi je spasilo rutinu."
    )
    obj = {
        "title": "Iskren test",
        "script": ekavian_script,
        "beats": [{"beat": i} for i in range(1, 5)],
    }

    res_ijek = script_bench.lint_script(obj, profile=prof, language="cnr", dialect="ijekavian")
    assert res_ijek["ok"] is False
    leaked_words = {item["found"] for item in res_ijek["dialect_leaks"]}
    assert {"rešenje", "vreme", "uvek", "cena", "ovde", "posle"}.issubset(leaked_words)
    assert any(iss.startswith("bhs_ekavian_leaks=") for iss in res_ijek["issues"])

    # Same text under Serbian ekavian dialect must NOT report ijekavian leaks
    res_ek = script_bench.lint_script(obj, profile=prof, language="sr", dialect="ekavian")
    assert res_ek["dialect_leaks"] == []
    assert not any(iss.startswith("bhs_ekavian_leaks=") for iss in res_ek["issues"])
    assert not any(iss.startswith("bhs_ijekavian_leaks=") for iss in res_ek["issues"])


def test_lint_script_catches_bhs_ijekavian_leaks_when_ekavian_and_allows_clean_ekavian():
    prof = script_bench.load_script_profile("ugc-handheld-phone")

    # Accidental ijekavian words in a Serbian ekavian script must be caught deterministically
    ijekavian_script = (
        "Tri sedmice sam testirala ovu kremu bez ikakvih očekivanja ujutro. "
        "Ranije sam uvijek trošila vrijeme na teške formule čija je cijena bila previsoka. "
        "Sve je stalo odmah. "
        "Na ovom mjestu tekstura je lagana i koža ostaje mirna cio dan. "
        "Sljedeći korak bio je jednostavan jer rješenje stvarno radi bez teškog sjaja. "
        "Uporedite osjećaj poslije sedam dana i vidjećete razliku na prvo jutro."
    )
    bad_ek_obj = {
        "title": "Test za ekavicu",
        "script": ijekavian_script,
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res_bad = script_bench.lint_script(bad_ek_obj, profile=prof, language="sr", dialect="ekavian")
    assert res_bad["ok"] is False
    leaks_by_word = {item["found"]: item["expected"] for item in res_bad["dialect_leaks"]}
    assert leaks_by_word["rješenje"] == "rešenje"
    assert leaks_by_word["vrijeme"] == "vreme"
    assert leaks_by_word["uvijek"] == "uvek"
    assert leaks_by_word["cijena"] == "cena"
    assert leaks_by_word["sljedeći"] == "sledeći"
    assert "uporedite" not in leaks_by_word
    assert any(iss.startswith("bhs_ijekavian_leaks=") for iss in res_bad["issues"])

    # Also verify `mjesto` is caught when present as exact token
    mjesto_obj = {
        "title": "Pravo mjesto",
        "script": (
            "Ovo mjesto čuva naš tim od haosa svakog jutra na snimanju. "
            "Sada uvek štedimo vreme i držimo istu cenu bez iznenađenja. "
            "Kratak test. Jasna razlika. "
            "Svaki kadar ostaje čist i prirodan kad proverimo svetlo unapred na licu mesta. "
            "Uporedite rezultat na kraju nedelje i videćete koliko je ceo proces brži i mirniji."
        ),
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res_mjesto = script_bench.lint_script(mjesto_obj, profile=prof, language="sr", dialect="ekavian")
    assert res_mjesto["ok"] is False
    assert {"found": "mjesto", "expected": "mesto"} in res_mjesto["dialect_leaks"]

    # Clean Serbian ekavian script using rešenje/vreme/uvek/mesto/cena/sledeći/uporedite passes cleanly
    clean_ek_script = (
        "Tri nedelje sam testirala ovu kremu bez ikakvih očekivanja svakog jutra. "
        "Ranije sam uvek trošila vreme na teške formule čija je cena bila previsoka. "
        "Sve je stalo odmah. "
        "Ovo mesto na polici sada čuva jedino rešenje koje ne ostavlja težak sjaj. "
        "Sledeći korak je bio da proverim kožu pod šminkom tokom celog radnog dana. "
        "Uporedite teksturu posle sedam dana. Razlika se vidi odmah na prvom svetlu."
    )
    clean_ek_obj = {
        "title": "Iskren test kreme",
        "script": clean_ek_script,
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res_clean = script_bench.lint_script(clean_ek_obj, profile=prof, language="sr", dialect="ekavian")
    assert res_clean["ok"] is True, res_clean
    assert res_clean["dialect_leaks"] == []
    assert not any(iss.startswith("bhs_ijekavian_leaks=") for iss in res_clean["issues"])


def test_lint_script_catches_4_word_reference_copy_overlap():
    prof = script_bench.load_script_profile("creator-talking-reel")
    ref = (
        "Most founders burn forty percent of their paid ad budget because they never test three distinct visual hooks "
        "before scaling a winning landing page."
    )
    copied_script = (
        "Stop scaling ads blindly when your creative burns cash daily. "
        "Most founders burn forty percent of their paid ad budget without noticing the leak. "
        "Fix hooks first. Cut waste fast. "
        "When we audited twelve campaigns last month, testing distinct visual openings cut acquisition costs in half. "
        "Keep every shot anchored to real customer proof, show the product working inside four seconds, "
        "and judge performance on net profit instead of vanity clicks."
    )
    obj = {
        "title": "Audit",
        "script": copied_script,
        "beats": [{"beat": i} for i in range(1, 5)],
    }
    res = script_bench.lint_script(obj, profile=prof, language="en", reference_transcript=ref)
    assert res["ok"] is False
    assert res["copied_phrases"]
    assert "most founders burn forty percent of their paid ad budget" in res["copied_phrases"][0]
    assert any(iss.startswith("reference_copy_overlap=") for iss in res["issues"])


def test_lint_script_catches_staged_opener_defects_and_frame0_violations():
    prof = script_bench.load_script_profile("creator-talking-reel")
    clean_body = (
        "Your landing page is leaking half its buyers before second three. "
        "Watch what happens when visitors hit a slow headline wall with zero proof. "
        "They bounce immediately. Money gone. "
        "Swap the hero slogan for one clear product clip showing the actual deliverable in motion. "
        "Keep every label plain sentence case, cut dead pauses under two tenths of a second, "
        "and put one concrete customer outcome right above the action button."
    )

    # Defect A: too few openers, missing fields, Frame-0 > 6 words, duplicate of spoken line
    bad_openers_a = [
        {
            "hook_mechanism": "contrarian",
            "visual": "Desk shot",
            "action": "",
            "on_screen_text": "This frame zero headline has way too many words on screen",
            "spoken": "Your landing page is leaking half its buyers.",
        },
        {
            "hook_mechanism": "contrarian",
            "visual": "Desk shot",
            "action": "Presenter points",
            "on_screen_text": "Your landing page leaks",
            "spoken": "Your landing page leaks buyers fast.",
        },
    ]
    res_a = script_bench.lint_script(
        {"title": "T", "script": clean_body, "beats": [{"beat": i} for i in range(1, 5)], "staged_openers": bad_openers_a},
        profile=prof,
    )
    assert res_a["ok"] is False
    assert any("staged_openers=2 (< 3)" in iss for iss in res_a["issues"])
    assert any("staged_opener_1_missing=['action']" in iss for iss in res_a["issues"])
    assert any("staged_opener_1_frame0_words=" in iss for iss in res_a["issues"])
    assert any("staged_opener_2_frame0_duplicates_spoken" in iss for iss in res_a["issues"])
    assert "staged_openers_same_visual" in res_a["issues"]

    # Defect B: 3 slogans over 1 static visual shot (fails Gen-3 distinctness!)
    three_slogans_one_shot = [
        {
            "hook_mechanism": "contrarian",
            "visual": "Presenter sitting at desk talking to camera",
            "action": "Leans forward",
            "on_screen_text": "STOP THIS HABIT",
            "spoken": "Stop writing slow hero headlines.",
        },
        {
            "hook_mechanism": "question",
            "visual": "Presenter sitting at desk talking to camera",
            "action": "Raises eyebrow",
            "on_screen_text": "WHY BUYERS LEAVE",
            "spoken": "Why do visitors leave in two seconds?",
        },
        {
            "hook_mechanism": "stakes_cost",
            "visual": "Presenter sitting at desk talking to camera",
            "action": "Taps desk",
            "on_screen_text": "HALF YOUR TRAFFIC",
            "spoken": "Half your ad clicks disappear at the fold.",
        },
    ]
    res_b = script_bench.lint_script(
        {"title": "T", "script": clean_body, "beats": [{"beat": i} for i in range(1, 5)], "staged_openers": three_slogans_one_shot},
        profile=prof,
    )
    assert res_b["ok"] is False
    assert "staged_openers_same_visual" in res_b["issues"]


def test_lint_script_catches_unsourced_numeric_claims():
    prof = script_bench.load_script_profile("data-news-breakdown")
    facts = "In 2024, Acme processed 500,000 orders across 12 European markets with a 14% margin."
    fabricated_script = (
        "In 2024, Acme processed 500k orders yet lost 89% of its repeat buyers. "
        "Across 12 European markets, margins hovered near 14% while 2018 debt tripled overnight. "
        "Costs spiked fast. Cash drained out. "
        "Analysts tracked 4,200 cancelled enterprise contracts after shipping delays hit 3x slower than rivals. "
        "By autumn, warehouse costs swallowed every remaining euro of operating profit on the ledger. "
        "Scale without retention never saves a leaky margin structure."
    )
    obj = {
        "title": "Acme Margin Trap",
        "script": fabricated_script,
        "beats": [{"beat": i} for i in range(1, 6)],
    }
    res = script_bench.lint_script(obj, profile=prof, verified_facts=facts)
    assert res["ok"] is False
    # 2024, 500k (== 500,000), 12, 14% are sourced; 89%, 2018, 4,200, 3x are fabricated
    assert "2024" not in res["unsourced_numbers"]
    assert "500k" not in res["unsourced_numbers"]
    assert "12" not in res["unsourced_numbers"]
    assert "14%" not in res["unsourced_numbers"]
    assert {"89%", "2018", "4,200", "3x"}.issubset(set(res["unsourced_numbers"]))


# --- 4. Blind Judge Aggregation with Truth/Pull Gates & Cold-Reader Payoff ----------------------


def test_aggregate_blind_scores_enforces_truth_pull_gates_and_cold_reader_payoff():
    prof = script_bench.load_script_profile("saas-product-demo")
    candidates = {
        "neon": {
            "output": {"title": "Truthful Winner", "script": "Cut render review from forty minutes to ninety seconds.", "staged_openers": _good_en_staged_openers()},
            "lint": {"lint_score": 9.8, "word_count": 96, "hook_words": 9, "issues": []},
            "cost_usd": 0.012,
        },
        "opus-5.5": {
            "output": {"title": "Fabricated Hype", "script": "Save 99% of your budget in ten seconds flat."},
            "lint": {"lint_score": 10.0, "word_count": 98, "hook_words": 9, "issues": []},
            "cost_usd": 0.048,
        },
        "sonnet-5.5": {
            "output": {"title": "Weak Hook", "script": "Here is our software workflow overview for teams."},
            "lint": {"lint_score": 9.5, "word_count": 95, "hook_words": 8, "issues": []},
            "cost_usd": 0.015,
        },
    }
    blind_map = {"A": "opus-5.5", "B": "neon", "C": "sonnet-5.5"}
    judges = [
        {
            "judge": "neon",
            "winner_label": "B",
            "verdict_rationale": "B passes both truth and pull gates with clear cold-reader payoff.",
            "scores": {
                "A": {
                    "hook_stop_power": 9.6,
                    "truth_and_proof": 2.0,
                    "visual_staging": 9.0,
                    "spoken_rhythm_and_cadence": 9.2,
                    "payoff_and_retention": 9.0,
                    "zero_ai_slop": 9.0,
                    "product_proof_in_motion": 9.0,
                    "overall": 9.2,
                    "truth_gate": False,
                    "pull_gate": True,
                    "share_trigger_strength": 8.0,
                    "cold_reader_payoff": {
                        "reconstructed_desire": "Cut ad spend fast",
                        "reconstructed_action": "Unclear magic claim",
                        "reconstructed_payoff": "Unproven 99% claim",
                        "passed": False,
                    },
                    "critique": "Invents 99% claim absent from brief.",
                },
                "B": {
                    "hook_stop_power": 8.9,
                    "truth_and_proof": 9.5,
                    "visual_staging": 9.1,
                    "spoken_rhythm_and_cadence": 8.8,
                    "payoff_and_retention": 9.0,
                    "zero_ai_slop": 9.4,
                    "product_proof_in_motion": 9.2,
                    "overall": 9.1,
                    "truth_gate": True,
                    "pull_gate": True,
                    "share_trigger_strength": 8.6,
                    "cold_reader_payoff": {
                        "reconstructed_desire": "Stop wasting 40 minutes reviewing renders",
                        "reconstructed_action": "One-click diff and live output preview",
                        "reconstructed_payoff": "Approve finished clip in 90 seconds",
                        "passed": True,
                    },
                    "critique": "Tight, truthful, and visually staged.",
                },
                "C": {
                    "hook_stop_power": 5.5,
                    "truth_and_proof": 9.0,
                    "visual_staging": 5.8,
                    "spoken_rhythm_and_cadence": 7.5,
                    "payoff_and_retention": 7.2,
                    "zero_ai_slop": 8.0,
                    "product_proof_in_motion": 7.4,
                    "overall": 7.4,
                    "truth_gate": True,
                    "pull_gate": False,
                    "share_trigger_strength": 4.5,
                    "cold_reader_payoff": {
                        "reconstructed_desire": "Generic workflow info",
                        "reconstructed_action": "Product walkthrough",
                        "reconstructed_payoff": "Use the app",
                        "passed": False,
                    },
                    "critique": "Fails cold-feed scroll stop.",
                },
            },
        }
    ]

    board = script_bench.aggregate_blind_scores(candidates, judges, blind_map, profile=prof)
    assert board[0]["model"] == "neon"
    assert board[0]["truth_gate_passed"] is True
    assert board[0]["pull_gate_passed"] is True
    assert board[0]["cold_reader_payoff_passed"] is True
    assert board[0]["share_trigger_strength"] == 8.6
    assert board[0]["gate_penalty"] == 0.0

    # Fabricated candidate (opus-5.5) had higher raw overall (9.2 vs 9.1) but failed truth_gate!
    opus_row = next(r for r in board if r["model"] == "opus-5.5")
    assert opus_row["truth_gate_passed"] is False
    assert opus_row["gate_penalty"] >= 3.5
    assert opus_row["final_score"] <= 4.9

    sonnet_row = next(r for r in board if r["model"] == "sonnet-5.5")
    assert sonnet_row["pull_gate_passed"] is False
    assert sonnet_row["final_score"] <= 5.9

    md = script_bench.render_report_markdown({
        "brand": "OpenClips",
        "profile": "saas-product-demo",
        "language": "en",
        "dialect": "",
        "goal": "leads",
        "judges": ["neon"],
        "blind_map": blind_map,
        "winner": board[0],
        "leaderboard": board,
        "judge_panels": judges,
        "candidates": candidates,
        "total_cost_usd": 0.075,
    })
    assert "Script Studio Multi-Model A/B Test (`saas-product-demo`)" in md
    assert "Winning Staged Openers" in md
    assert "Cold-Reader Payoff" in md
    assert "PASS" in md and "FAIL" in md


# --- 5. CLI & Mocked Offline `run_bench` Tests --------------------------------------------------


def test_cli_list_profiles_exits_zero_and_prints_all_profiles(capsys):
    rc = script_bench.main(["--list-profiles"])
    assert rc == 0
    out = capsys.readouterr().out
    for slug in EXPECTED_PROFILES:
        assert slug in out


def test_cli_run_bench_mocked_multi_style_bhs(tmp_path, monkeypatch):
    brief_file = tmp_path / "brief.txt"
    brief_file.write_text("Lagana krema bez mirisa iz Podgorice, test od 7 dana, upija se za 10 sekundi.", encoding="utf-8")
    ref_file = tmp_path / "ref.txt"
    ref_file.write_text("Potpuno nepovezan referentni tekst koji ne dijelimo sa našim skriptom.", encoding="utf-8")
    out_dir = tmp_path / "bench_out"

    sample_script_obj = {
        "title": "Iskren test",
        "profile": "ugc-handheld-phone",
        "language": "cnr",
        "dialect": "ijekavian",
        "goal": "trust",
        "formula": "BAB",
        "share_trigger": "Korisnici sa suvom kožom dijele iskrenu recenziju sa manom.",
        "payoff_beat": "Ovo je jedino rješenje koje stvarno koristim svako jutro.",
        "staged_openers": _good_bhs_ijekavian_staged_openers(),
        "script": (
            "Tri sedmice sam bježala od ove kreme dok nisam vidjela kožu ujutro. "
            "Svaka hidratantna krema ranije mi je ostavljala težak sjaj na čelu poslije pola sata. "
            "Odustala sam potpuno. "
            "Onda mi je prijateljica u Podgorici dala ovu laganu formulu bez mirisa da je testiram sedam dana. "
            "Tekstura je kao hladna voda. Upije se za deset sekundi. "
            "Nema peckanja oko očiju, nema bijelog traga pod šminkom, a obrazi ostaju mirni cijeli dan. "
            "Jedina mana je mala staklena bočica koja se brzo troši ako je nosiš svuda. "
            "Ipak, za suvu kožu na vjetru, ovo je jedino rješenje koje stvarno koristim svako jutro."
        ),
        "beats": [{"beat": i, "name": f"b{i}"} for i in range(1, 5)],
    }

    def fake_call_model(alias: str, system: str, user: str, *, temperature: float = 0.7):
        if "CANDIDATE A" in user:
            return (
                {
                    "scores": {
                        "A": {
                            "hook_stop_power": 9.0,
                            "truth_and_proof": 9.4,
                            "visual_staging": 9.1,
                            "spoken_rhythm_and_cadence": 9.0,
                            "payoff_and_retention": 8.9,
                            "zero_ai_slop": 9.5,
                            "ugc_believability": 9.3,
                            "overall": 9.2,
                            "truth_gate": True,
                            "pull_gate": True,
                            "share_trigger_strength": 8.5,
                            "cold_reader_payoff": {
                                "reconstructed_desire": "Naći kremu za suvu kožu bez masnog sjaja",
                                "reconstructed_action": "Sedmodnevni test sa iskrenom manom",
                                "reconstructed_payoff": "Koža mirna cijeli dan za deset sekundi upijanja",
                                "passed": True,
                            },
                            "critique": "Prirodan crnogorski ijekavski glas bez klišeja.",
                        },
                        "B": {
                            "hook_stop_power": 8.0,
                            "truth_and_proof": 9.0,
                            "visual_staging": 8.1,
                            "spoken_rhythm_and_cadence": 8.2,
                            "payoff_and_retention": 8.0,
                            "zero_ai_slop": 8.5,
                            "ugc_believability": 8.2,
                            "overall": 8.2,
                            "truth_gate": True,
                            "pull_gate": True,
                            "share_trigger_strength": 7.2,
                            "cold_reader_payoff": {
                                "reconstructed_desire": "Krema za lice",
                                "reconstructed_action": "Test",
                                "reconstructed_payoff": "Dobra tekstura",
                                "passed": True,
                            },
                            "critique": "Solidno ali manje živo.",
                        },
                    },
                    "winner_label": "A",
                    "verdict_rationale": "A zvuči autentičnije.",
                },
                {"in": 100, "out": 100},
                0.001,
            )
        return sample_script_obj, {"in": 100, "out": 150}, 0.002

    monkeypatch.setattr(script_bench, "_call_model", fake_call_model)
    rc = script_bench.main([
        "--profile", "ugc-handheld-phone",
        "--language", "cnr",
        "--dialect", "ijekavian",
        "--goal", "trust",
        "--reference-transcript-file", str(ref_file),
        "--brief-file", str(brief_file),
        "--brand", "Solis Botanics",
        "--out", str(out_dir),
        "--models", "neon,carbon",
        "--judges", "opus-5.5",
    ])
    assert rc == 0
    report_json = json.loads((out_dir / "script_ab_report.json").read_text(encoding="utf-8"))
    assert report_json["profile"] == "ugc-handheld-phone"
    assert report_json["language"] == "cnr"
    assert report_json["dialect"] == "ijekavian"
    assert report_json["winner"]["truth_gate_passed"] is True
    assert report_json["winner"]["pull_gate_passed"] is True
    assert (out_dir / "script_ab_report.md").is_file()
