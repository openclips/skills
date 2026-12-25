"""`translate-image-ad`: one ad, many languages, one yes. The words are checked before the price and read back afterwards. The
service is a fake one, and so is the reader: it knows how each text of these tests is drawn and looks for it in the picture."""
from __future__ import annotations

import json
import re

import cv2
import numpy as np
import pytest

from adapters import given, network, picture_words, reader, translate_picture
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import corekit

pytestmark = pytest.mark.live_prices
YES = "yes, all of them"
SLUG = "translate-image-ad"
WIDE, HIGH = 800, 1000
ENGLISH = {"SLOW BREAD": (60, 120, 2.2), "20% off": (60, 260, 1.6), "$6.40": (60, 820, 2.0), "Order now": (480, 820, 1.2)}
LABEL = {"RYE 780 g": (300, 560, 1.1)}
GERMAN = {"BROT MIT ZEIT": (60, 120, 2.0), "20 % Rabatt": (60, 260, 1.6), "6,40 $": (60, 820, 2.0), "Jetzt holen": (470, 820, 1.2)}
SPANISH = {"PAN CON CALMA": (60, 120, 2.0), "20 % menos": (60, 260, 1.6), "6,40 $": (60, 820, 2.0), "Pedir ya": (480, 820, 1.2)}
WORDS = {"keep": ["RYE 780 g"], "lines": [{"original": a, "de": b, "es": c} for a, b, c in zip(ENGLISH, GERMAN, SPANISH, strict=True)]}
INK = (20, 20, 25)


def ground(shift: int = 0) -> np.ndarray:
    """A photo with something to hold on to."""
    noise = np.random.default_rng(4).integers(90, 230, (HIGH // 20, WIDE // 20, 3), np.uint8)
    out = cv2.GaussianBlur(cv2.resize(noise, (WIDE, HIGH), interpolation=cv2.INTER_NEAREST), (0, 0), 3)
    return np.clip(out.astype(int) + shift, 0, 255).astype(np.uint8)


def box(text: str, x: int, y: int, size: float) -> tuple[int, int, int, int]:
    (wide, high), low = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, size, 3)
    return x - 4, y - high - 4, x + wide + 4, y + low


def drawn(words: dict, shift: int = 0) -> np.ndarray:
    out = ground(shift)
    for text, (x, y, size) in words.items():
        a, b, c, d = box(text, x, y, size)
        cv2.rectangle(out, (a, b), (c, d), (245, 245, 245), -1)
        cv2.putText(out, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, size, INK, 3, cv2.LINE_AA)
    return out


def png(picture: np.ndarray) -> bytes:
    return cv2.imencode(".png", picture)[1].tobytes()


EVERY = [*ENGLISH.items(), *LABEL.items(), *GERMAN.items(), *SPANISH.items(), ("6,90 $", (60, 820, 2.0)), ("RYE 700 g", (300, 560, 1.1))]


def looks(picture: np.ndarray, sizes=(1, 2)) -> list[list[dict]]:
    """The stand-in for the reader: a text is read where the picture looks as that text is drawn."""
    found = []
    picture = cv2.resize(picture, (WIDE, HIGH)) if picture.shape[:2] != (HIGH, WIDE) else picture
    for text, (x, y, size) in EVERY:
        a, b, c, d = box(text, x, y, size)
        plate = np.full((d - b, c - a, 3), 245, np.uint8)
        cv2.putText(plate, text, (x - a, y - b), cv2.FONT_HERSHEY_SIMPLEX, size, INK, 3, cv2.LINE_AA)
        if (off := np.abs(picture[b:d, a:c].astype(int) - plate).mean()) < 9:
            found.append((off, {"text": text, "sure": 0.99, "corners": np.float32([[a, b], [c, b], [c, d], [a, d]])}))
    best: dict[tuple, dict] = {}   # two texts of one place look alike, so the nearer one is what stands there
    for _, piece in sorted(found, key=lambda one: one[0]):
        best.setdefault(tuple(piece["corners"][3] // 20), piece)
    return [list(best.values()) for _ in sizes]


class Service:
    def __init__(self):
        self.answers = {"German": {**GERMAN, **LABEL}, "Spanish": {**SPANISH, **LABEL}, "French": {}}
        self.paid, self.bodies, self.fails, self.uploads = [], [], set(), []

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        say = lambda told, status=200: (status, {}, json.dumps(told).encode())
        if url.endswith("/api/auth/me/"):
            return say({"workspaces": [{"id": 42}]})
        if url.endswith("/presigned_upload_url/"):
            return say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/ad", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if url.endswith("/preview_cost/"):
            return say({"tokenCost": 12, "currentBalance": 900, "sufficient": True, "upTo": False})
        if "/generate/" in url:
            self.paid.append(re.search(r"with their (\w+) version", body["prompt"])[1])
            self.bodies.append(body)
            return say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if "/generated_creatives/" in url:
            n = int(url.rstrip("/").rsplit("/", 1)[1]) - 101
            if self.paid[n] in self.fails:
                return say({"actionStatus": "failed", "error": "the model refused", "aiGenerationTokenCost": 0})
            return say({"actionStatus": "success", "imageUrl": f"https://cdn.example.com/made/{n}", "aiGenerationTokenCost": 12})
        if url.startswith("https://cdn.example.com/made/"):
            n = int(url.rsplit("/", 1)[1])
            size = tuple(map(int, self.bodies[n]["params"]["size"].split("x")))
            return 200, {}, png(cv2.resize(drawn(self.answers[self.paid[n]], shift=5), size, interpolation=cv2.INTER_CUBIC))
        raise AssertionError(f"no fake for {method} {url}")


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = Service()
    monkeypatch.setattr(network, "request", service)
    monkeypatch.setattr(reader, "looks", looks)
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home = tmp_path / "home"
    home.mkdir()
    ad, words = home / "ad.png", home / "words.json"
    ad.write_bytes(png(drawn({**ENGLISH, **LABEL})))
    words.write_text(json.dumps(WORDS), encoding="utf-8")

    def call(languages="de,es", **args):
        return agent_tools.call(ws, SLUG, {"input": str(ad), "languages": languages, **({"words": str(words)} | args)}, wait_s=20.0)

    def yes(**args):
        asked = call(**args)
        assert asked["state"] == "estimate", asked
        return call(approve=asked["estimate"]["digest"], said=YES, **args)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "ad": ad, "words": words, "call": staticmethod(call), "yes": staticmethod(yes)})
    openclips_api.clear_cache()


def seen(path) -> set[str]:
    return {one["text"] for one in looks(cv2.imread(str(path)))[0]}


def test_the_first_call_reads_the_ad_and_gives_the_file_to_fill_in(desk):
    out = agent_tools.call(desk.ws, SLUG, {"input": str(desk.ad), "languages": "de, es"}, wait_s=5.0)
    assert agent_tools.code(out) == 1 and desk.service.paid == [] == desk.service.uploads
    told = json.loads(out["errors"][0]["fix"][out["errors"][0]["fix"].index("{"):])
    fix = out["errors"][0]["fix"]
    assert "a promise that became bigger or another one" in fix and "es-MX for Mexico or es-ES for Spain" in fix and "pt-BR" not in fix
    assert {line["original"] for line in told["lines"]} == {*ENGLISH, *LABEL} and all(line["de"] == line["es"] == "" for line in told["lines"])


def test_one_price_and_one_yes_cover_every_language_and_the_question_holds_every_line(desk):
    asked = desk.call()
    ask = asked["next"]["ask"]
    assert "at most ⚡24" in ask and "the German picture ⚡12, the Spanish picture ⚡12" in ask
    assert "goes on to the next" not in ask   # no picture needs another one
    assert all(text in ask for text in (*ENGLISH, *GERMAN, *SPANISH, *LABEL)) and desk.service.paid == [] == desk.service.uploads
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "done" and desk.service.paid == ["German", "Spanish"], out
    assert [path.rsplit("/", 1)[1] for path in out["files"]] == ["ad-translated.jpg", "ad-translated.de.png", "ad-translated.es.png", "ad-translated.words.json"]
    assert "Every agreed word was read back in German, Spanish" in out["did"] and out["measured"]["read_back"] == {"de": True, "es": True}
    assert desk.call()["state"] == "done" and len(desk.service.paid) == 2


def test_the_model_gets_the_words_letter_for_letter_and_a_size_of_the_ads_shape(desk):
    desk.yes(languages="de")
    body = desk.service.bodies[0]
    assert '1. "SLOW BREAD" becomes "BROT MIT ZEIT"' in body["prompt"] and "stay exactly as they are: RYE 780 g" in body["prompt"]
    assert body["params"] == {"quality": "high", "size": "1088x1360"} and body["model"] == "gpt-image-2.6-sunburst"
    assert given.opened(desk.service.uploads[0]).shape == (1360, 1088, 3)


def test_only_the_places_of_the_words_come_from_the_model(desk):
    out = desk.yes(languages="de")
    before, after = cv2.imread(str(desk.ad)), cv2.imread(out["files"][1])
    assert after.shape == before.shape and seen(out["files"][1]) == {*GERMAN, *LABEL}
    same = (before == after).all(axis=2)
    a, b, c, d = box("RYE 780 g", *LABEL["RYE 780 g"])
    assert same[b:d, a:c].all() and same[330:740].all() and same[880:].all()   # the model made all of it a little lighter


def test_a_wrong_price_in_the_picture_is_named_and_not_called_right(desk):
    desk.service.answers["German"] = {**{text: at for text, at in GERMAN.items() if text != "6,40 $"}, "6,90 $": (60, 820, 2.0), **LABEL}
    out = desk.yes()
    assert out["state"] == "done" and any("German, line 3" in one and '"6,40$" was agreed' in one and '"6,90$"' in one for one in out["warnings"])
    assert "read back in Spanish" in out["did"] and "In German some words were read differently" in out["did"] and out["measured"]["read_back"] == {"de": False, "es": True}
    told = json.loads(next(path for path in desk.home.glob("*.words.json")).read_text())["pictures"]
    assert told["de"]["lines"][2]["not_read_as_agreed"] == [{"word": "6,40$", "read": "6,90$"}] and told["es"]["read_back"]


def test_words_that_the_model_left_in_the_first_language_are_named(desk):
    desk.service.answers["German"] = {**{text: at for text, at in GERMAN.items() if text != "Jetzt holen"}, "Order now": ENGLISH["Order now"], **LABEL}
    out = desk.yes(languages="de")
    assert any("jetzt" in one for one in out["warnings"]) and any("order" in one for one in out["warnings"])


def test_a_label_that_the_model_changed_comes_back_as_it_was(desk):
    desk.service.answers["German"] = {**GERMAN, "RYE 700 g": (300, 560, 1.1)}
    out = desk.yes(languages="de")
    assert "RYE 780 g" in seen(out["files"][1]) and "RYE 700 g" not in seen(out["files"][1]) and out["measured"]["read_back"]["de"]


def test_a_label_whose_line_is_read_in_two_parts_is_still_the_ads_own(desk, monkeypatch):
    """The reader cut the label in one picture and not in the other. It was then taken for a line that had moved, and drawn anew."""
    calls = []

    def torn(picture, sizes=(1, 2)):
        calls.append(1)
        found = looks(picture, sizes)
        if len(calls) % 2:
            return found
        out = []
        for look in found:
            for piece in look:
                if piece["text"] == "RYE 780 g":
                    (a, b), (c, d) = piece["corners"][0], piece["corners"][2]
                    m = a + (c - a) * 0.4
                    low = b + (d - b) * 0.5   # one half higher than the other, as on a bent paper, so that they are not joined again
                    out += [{**piece, "text": "RYE", "corners": np.float32([[a, b], [m, b], [m, low], [a, low]])},
                            {**piece, "text": "780 g", "corners": np.float32([[m, low], [c, low], [c, d], [m, d]])}]
                else:
                    out.append(piece)
        return [out for _ in sizes]
    monkeypatch.setattr(reader, "looks", torn)
    out = desk.yes(languages="de")
    before, after = cv2.imread(str(desk.ad)), cv2.imread(out["files"][1])
    a, b, c, d = box("RYE 780 g", *LABEL["RYE 780 g"])
    assert (before == after)[b - 20:d + 20, a - 20:c + 20].all()


def test_a_curved_line_that_comes_back_as_one_wide_letter_takes_nothing_of_the_label_along(desk, monkeypatch):
    def curved(picture, sizes=(1, 2)):   # the letter stands in a text, so it was taken for a part of it
        return [[*look, {"text": "L", "sure": 0.6, "corners": np.float32([[290, 580], [560, 580], [560, 612], [290, 612]])}] for look in looks(picture, sizes)]
    monkeypatch.setattr(reader, "looks", curved)
    out = desk.yes(languages="de")
    before, after = cv2.imread(str(desk.ad)), cv2.imread(out["files"][1])
    assert (before == after)[330:740].all() and out["measured"]["read_back"]["de"]


def test_small_print_on_the_product_that_nobody_can_read_makes_no_warning_of_its_own(desk):
    told = changed(keep=["RYE 780 g", "loose leaf, second flush"])
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    asked = desk.call(languages="de")
    assert '"loose leaf, second flush" in the ad, so this line cannot be checked afterwards' in asked["next"]["ask"]
    out = desk.call(languages="de", approve=asked["estimate"]["digest"], said=YES)
    assert "read back in German" in out["did"] and len(out["warnings"]) == 1   # only what is said of every result


def test_a_scrap_that_is_read_in_the_photo_takes_no_part_of_it_along(desk, monkeypatch):
    def leaves(picture, sizes=(1, 2)):
        return [[*look, {"text": ".", "sure": 0.7, "corners": np.float32([[600, 400], [660, 400], [660, 440], [600, 440]])},
                 {"text": "o", "sure": 0.7, "corners": np.float32([[600, 620], [660, 620], [660, 660], [600, 660]])}] for look in looks(picture, sizes)]
    monkeypatch.setattr(reader, "looks", leaves)
    out = desk.yes(languages="de")
    before, after = cv2.imread(str(desk.ad)), cv2.imread(out["files"][1])
    assert (before == after)[330:740].all()


def rows_of(*texts: tuple[str, int, int, float]) -> list[dict]:
    return picture_words.rows([{"text": text, "sure": 0.99, "corners": np.float32([[a, b], [c, b], [c, d], [a, d]])}
                               for text, x, y, size in texts for a, b, c, d in [box(text, x, y, size)]])


@pytest.mark.parametrize("new, grows", [("Kaufen", False), ("Jetzt gleich kaufen", True)])
def test_a_button_keeps_its_own_edge_when_the_words_fit_and_is_taken_whole_when_it_had_to_grow(new, grows):
    ad, drawn_ = ground(), ground(4)
    cv2.rectangle(ad, (280, 460), (560, 560), (60, 180, 230), -1)
    cv2.rectangle(drawn_, (150, 455) if grows else (278, 457), (640, 565) if grows else (562, 562), (50, 190, 240), -1)
    for picture, text, x in ((ad, "Buy now", 340), (drawn_, new, 190 if grows else 350)):
        cv2.putText(picture, text, (x, 520), cv2.FONT_HERSHEY_SIMPLEX, 1.2, INK, 3, cv2.LINE_AA)
    out, _, whole = translate_picture._joined(ad, drawn_, rows_of(("Buy now", 340, 520, 1.2)), rows_of((new, 190 if grows else 350, 520, 1.2)), np.zeros(ad.shape[:2], np.uint8))
    assert whole is grows
    assert np.abs(out[480, 300].astype(int) - (60, 180, 230)).max() <= 4   # in the color of the ad's own button
    if grows:
        assert np.abs(out[480, 170].astype(int) - (60, 180, 230)).max() <= 8 and np.abs(out[480, 630].astype(int) - (60, 180, 230)).max() <= 8
    else:
        edge = np.ones(ad.shape[:2], bool)
        edge[466:554, 286:554] = False
        assert (out == ad)[edge].all()


def test_another_language_or_a_changed_line_pays_for_its_own_picture_alone(desk):
    desk.yes(languages="de")
    asked = desk.call(languages="de,es")
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [12] and "the Spanish picture" in asked["next"]["ask"]
    desk.call(languages="de,es", approve=asked["estimate"]["digest"], said=YES)
    told = json.loads(json.dumps(WORDS))
    told["lines"][3]["es"] = "Pedir hoy"
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    assert len(desk.call()["estimate"]["rows"]) == 1 and desk.call(languages="de")["state"] == "done" and desk.service.paid == ["German", "Spanish"]


def test_again_makes_one_language_a_second_time_for_a_new_yes(desk):
    desk.yes()
    asked = desk.call(again="de")
    assert asked["state"] == "estimate" and len(asked["estimate"]["rows"]) == 1 and len(desk.service.paid) == 2
    out = desk.call(again="de", approve=asked["estimate"]["digest"], said=YES)
    assert "⚡12, $0.15 was charged" in out["did"]   # what this yes has cost, and not the first one with it
    assert out["state"] == "done" and desk.service.paid == ["German", "Spanish", "German"]


def test_a_language_that_fails_leaves_the_finished_ones_to_be_had_for_nothing(desk):
    desk.service.fails = {"Spanish"}
    out = desk.yes()
    assert agent_tools.code(out) == 1 and "the Spanish picture was not made" in out["did"]
    alone = desk.call(languages="de")
    assert alone["state"] == "done" and [path.rsplit(".", 2)[1] for path in alone["files"][1:2]] == ["de"], alone
    assert len(desk.service.paid) == 2


@pytest.mark.parametrize("languages, words", [("ru", "ru"), ("de,klingon", "klingon"), ("vi", "vi"), ("", "1 to")])
def test_a_language_that_cannot_be_checked_is_refused_before_the_price(desk, languages, words):
    out = desk.call(languages=languages)
    assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"] and desk.service.uploads == []


def test_the_language_of_the_ad_itself_is_no_picture_to_pay_for(desk):
    told = json.loads(json.dumps(WORDS))
    for line in told["lines"]:
        line["en"] = line["original"]
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    out = desk.call(languages="en,de")
    assert agent_tools.code(out) == 1 and "another one in English" in out["errors"][0]["rule"] and "leave this language out" in out["errors"][0]["fix"] and desk.service.uploads == []


def test_a_picture_that_cannot_be_used_holds_none_of_the_others_back_and_is_the_one_that_is_named(desk):
    desk.service.answers["Spanish"] = {}   # the model wrote no word
    out = desk.yes(languages="es,de")
    assert out["state"] == "done" and [path.rsplit("/", 1)[1] for path in out["files"]] == ["ad-translated.jpg", "ad-translated.de.png", "ad-translated.words.json"], out
    assert "The Spanish picture was made and paid for, and cannot be used" in " ".join(out["warnings"]) and "`--again es`" in " ".join(out["warnings"])


def test_a_words_file_that_is_gone_after_the_payment_loses_no_picture(desk):
    out = desk.yes(languages="de")
    desk.words.unlink()
    lost = desk.call(languages="de")
    assert agent_tools.code(lost) == 1 and "paid for before is kept" in lost["did"] and lost["files"] and lost["files"][0].endswith(".png")
    again = desk.call(languages="de", words=out["files"][-1])   # the list that came with the pictures
    assert again["state"] == "done" and desk.service.paid == ["German"]


def test_a_changed_word_after_the_payment_is_a_new_price_that_names_the_paid_picture(desk):
    desk.yes(languages="de")
    told = changed()
    told["lines"][0]["de"] = "BROT MIT ZEIT."
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    out = desk.call(languages="de")
    assert out["state"] == "estimate" and "A German picture was paid for before, with other words" in out["next"]["ask"]


def test_the_newest_try_counts_also_when_a_later_call_does_not_name_it(desk):
    desk.service.answers["German"] = {**{text: at for text, at in GERMAN.items() if text != "6,40 $"}, "6,90 $": (60, 820, 2.0), **LABEL}
    desk.yes(languages="de")
    desk.service.answers["German"] = {**GERMAN, **LABEL}
    desk.yes(languages="de", again="de")
    out = desk.yes(languages="de,es")
    assert out["measured"]["read_back"] == {"de": True, "es": True} and desk.service.paid == ["German", "German", "Spanish"]


def test_a_short_price_that_was_forgotten_is_asked_for(desk, monkeypatch):
    def more(picture, sizes=(1, 2)):
        return [[*look, {"text": "$9", "sure": 0.97, "corners": np.float32([[600, 400], [660, 400], [660, 440], [600, 440]])}] for look in looks(picture, sizes)]
    monkeypatch.setattr(reader, "looks", more)
    assert '"$9"' in desk.call()["errors"][0]["rule"]


def test_quotes_and_line_breaks_in_a_text_do_not_break_the_prompt(desk):
    told = changed()
    told["lines"][0]["de"] = 'BROT "MIT"\nZEIT'
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    desk.yes(languages="de")
    assert '1. "SLOW BREAD" becomes "BROT ”MIT” ZEIT"\n2. ' in desk.service.bodies[0]["prompt"]


def changed(**more) -> dict:
    told = json.loads(json.dumps(WORDS))
    return {**told, **more}


@pytest.mark.parametrize("told, words", [
    ("{", "is a JSON file"), ([], "`lines`"), (changed(lines=[]), "`lines`"), (changed(keep="RYE"), "`keep`"),
    (changed(keep=[]), '"RYE 780 g"'), (changed(keep=["RYE 780 g", "Order now"]), "cannot be told apart"),
    (changed(lines=[{**WORDS["lines"][0], "de": 640}, *WORDS["lines"][1:]]), "translation in every language, as a text"), (changed(lines=WORDS["lines"][:3]), '"Order now"'),
    (changed(lines=[{**WORDS["lines"][0], "es": " "}, *WORDS["lines"][1:]]), "translation in every language"),
    (changed(lines=[{**WORDS["lines"][0], "de": "МЕДЛЕННЫЙ"}, *WORDS["lines"][1:]]), "cannot be checked")])
def test_a_file_of_words_that_would_lose_something_is_refused_before_the_price(desk, told, words):
    desk.words.write_text(told if isinstance(told, str) else json.dumps(told, ensure_ascii=False), encoding="utf-8")
    out = desk.call()
    assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"] and desk.service.uploads == [], out["errors"]


def test_a_number_that_the_translation_changes_is_said_with_the_price(desk):
    told = changed()
    told["lines"][2]["de"] = "6,90 $"
    desk.words.write_text(json.dumps(told), encoding="utf-8")
    out = desk.call()
    assert "German line 3 has other numbers than the ad: $6.40 became 6,90 $" in out["next"]["ask"]


def test_what_no_ad_can_be_is_refused(desk):
    for picture, words in ((np.zeros((200, 200, 3), np.uint8), "too few"), (np.zeros((4200, 4200, 3), np.uint8), "megapixels"), (np.zeros((600, 2400, 3), np.uint8), "three times"),
                           (np.zeros((800, 800, 4), np.uint8), "see-through")):
        desk.ad.write_bytes(png(picture))
        out = desk.call()
        assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"]


@pytest.mark.parametrize("size, drawn_at", [((1080, 1350), (1088, 1360)), ((4000, 5000), (1632, 2048)), ((600, 600), (1360, 1360)), ((1080, 1920), (1088, 1920)), ((2400, 800), (2048, 688)), ((1500, 500), (1504, 512))])
def test_the_size_that_is_asked_for_is_one_that_the_model_takes(size, drawn_at):
    wide, high = translate_picture._drawn_at(*size)
    assert (wide, high) == drawn_at and wide % 16 == high % 16 == 0 and wide * high >= translate_picture.PIXELS


@pytest.mark.parametrize("one, other, same", [("$1,249.50", "1.249,50 $", True), ("March 14, 2027", "14. März 2027", True), ("€1,249", "1 249 €", True),
                                              ("20% off", "20 % de descuento", True), ("6 p.m.", "18 Uhr", True), ("6 p.m.", "6 Uhr", False), ("2 p. m.", "14:00", True), ("from 7:30 am", "ab 7:30 Uhr", True), ("$18.50", "$18.60", False), ("3 for 2", "3 zum Preis von 2", True), ("$6.40", "640 €", False), ("$6.40", "6,40 €", False), ("1.5 l", "15 l", False),
                                              ("+20%", "-20 %", False), ("20% off", "-20 %", True), ("5-7 p.m.", "17-19 Uhr", True), ("5-7 p.m.", "5-19 Uhr", False), ("$20", "20", False), ("$20", "20 dólares", True)])
def test_numbers_are_the_same_however_a_country_writes_them(one, other, same):
    assert (picture_words.numbers(one) == picture_words.numbers(other)) is same


def read(*lines: str) -> list[list[dict]]:
    """Two looks at a picture with these lines, one far below the other."""
    return [[{"text": text, "sure": 0.99, "high": 30.0, "wide": len(text) * 15.0, "middle": np.float32([200, n * 120]),
              "corners": [np.float32([[50, y], [50 + len(text) * 15, y], [50 + len(text) * 15, y + 30], [50, y + 30]]) for y in [n * 120]]} for n, text in enumerate(lines)]] * 2


@pytest.mark.parametrize("texts, agreed, shown, odd", [
    (["Free over $40"], ["Gratis ab 40 $"], ["GRATIS ab 40 $."], []),
    (["Free over $40"], ["Gratis ab 40 $"], ["Gratis ab", "40 $"], []),
    (["Long walk"], ["Spaziergang heute"], ["Spazier-", "gang heute"], []),
    (["Free over $40"], ["Gratis ab 40 $"], ["Gratis ab 1.40 $"], ["40$"]),
    (["Boy"], ["Niño"], ["Nino"], ["niño"]),
    (["Was $40", "Now $50"], ["Statt 50 $", "Jetzt 40 $"], ["Statt 40 $", "Jetzt 50 $"], ["50$", "40$"]),   # both prices stand in the picture, and not in their places
    (["Sale"], ["Rabatt"], ["Rabattt"], ["rabatt"]), (["Buy"], ["Kauf"], ["Verkauft"], ["kauf"]),
    (["$249", "1 year"], ["249 €", "1 Jahr"], ["1 249 €", "1 Jahr"], ["249€"])])
def test_every_agreed_word_is_looked_for_in_its_own_place(texts, agreed, shown, odd):
    told = picture_words.compared(texts, agreed, read(*shown))
    assert [one["agreed"] for one in told["differs"]] == odd and (odd or told["left"] == [])


@pytest.mark.parametrize("shown, left", [(["Langsames Brot", "Nur heute gratis"], "Nur heute gratis"), (["Langsames Brot", "Slow bread"], "Slow bread"), (["Langsames Brot Brot"], "Brot Brot")])
def test_words_that_nobody_agreed_to_are_named(shown, left):
    assert any(left in one for one in picture_words.compared(["Slow bread"], ["Langsames Brot"], read(*shown))["left"])


def test_a_word_that_one_look_misread_and_the_other_read_is_right():
    looks_ = [read("Langsanes Brot")[0], read("Langsames Brod")[0]]
    assert picture_words.compared(["Slow bread"], ["Langsames Brot"], looks_) == {"differs": [], "left": []}


def test_a_headline_and_a_label_with_the_same_word_are_told_apart_by_what_stands_beside_them():
    rows = [{"text": text, "sure": 1.0, "high": high, "wide": 200.0, "middle": np.float32([200, y]), "corners": [np.float32([[50, y], [250, y], [250, y + high], [50, y + high]])]}
            for text, y, high in (("Fresh", 100, 60.0), ("Coffee", 175, 60.0), ("Coffee", 600, 24.0))]
    assert picture_words.sorted_to(rows, ["Fresh Coffee"], ["Coffee"]) == [("text", 0), ("text", 0), ("keep", 0)]
    assert picture_words.sorted_to(rows, ["Fresh Coffee"], []) == [("text", 0), ("text", 0), None]   # the one on the product was forgotten


def test_the_reader_takes_only_the_models_that_it_knows(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "folder", lambda: tmp_path)
    monkeypatch.setattr(network, "request", lambda *_, **__: (200, {}, b"something else"))
    with pytest.raises(given.Unusable, match="another one than expected"):
        reader.fetched()
    assert list(tmp_path.iterdir()) == []
