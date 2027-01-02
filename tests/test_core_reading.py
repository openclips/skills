"""A round of the style on the real registry, the real guide and the real adapters, over a wire
that a test fakes: the reading model's adapter sends one request, is paid by its metered usage,
and its estimate is never low. No request leaves."""
from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest

from adapters import env
from adapters.providers import google, openclips_api
from core import data, style as looks, tools
from tests import corekit
from tests.corekit import Wire, png, put

LINK = "https://files.example/made.png"
UPLOAD = "https://upload.example/ref"
ANSWER = {"groups": [{"pictures": [1, 2], "look": "flat cartoon"}], "title": "A flat cartoon",
          "drawn": "Flat 2D cartoon. Thick even black outlines, round heads and dot eyes.",
          "colours": "Six saturated colours on pale grounds.", "finish": "Bright even light. No texture, no depth of field.",
          "avoid": "Gradients.", "feel": "bright, playful"}


def answered(text=None, finish="STOP", usage=(4000, 900)) -> dict:
    return {"candidates": [{"finishReason": finish, "content": {"parts": [{"text": "thinking", "thought": True},
                                                                          {"text": text or json.dumps(ANSWER)}]}}],
            "usageMetadata": {"promptTokenCount": usage[0], "candidatesTokenCount": usage[1] // 2,
                              "thoughtsTokenCount": usage[1] - usage[1] // 2}}


def wire(monkeypatch, read=None) -> Wire:
    openclips_api.clear_cache()
    monkeypatch.setattr(env, "_file", {**env._file, "OPENCLIPS_API_BASE": "https://api.openclips.test",
                                       "OPENCLIPS_WORKSPACE_ID": "ws_test"})
    return Wire(monkeypatch, {("POST", ":generateContent"): read or answered(),
                              ("POST", "/presigned_upload_url/"): {"uploadUrl": UPLOAD, "publicUrl": "https://cdn.example/ref.png"},
                              ("PUT", UPLOAD): b"",
                              ("POST", "/marketplace_proxy/"): {"creative_id": "cr-1"},
                              ("GET", "/generated_creatives/cr-1/"): {"id": "cr-1", "status": "completed", "imageUrl": LINK, "creditsUsed": 4},
                              ("GET", LINK): png((30, 140, 200), 32)})


@pytest.fixture
def studio(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Cartoon"})["board"]["id"]
    files = [put(tmp_path / "in", f"{i}.png", png((60 * i, 200, 40))) for i in range(2)]
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": files})
    return SimpleNamespace(ws=ws, board=board)


def read_job(s) -> dict:
    estimate = tools.call(s.ws, "style", {"action": "learn", "board": s.board})["estimate"]
    out = tools.call(s.ws, "style", {"action": "learn", "board": s.board, "approve": {"estimate": estimate["digest"], "said": "da"}})
    corekit.work(s.ws)
    return corekit.job_json(s.ws, out["job"]["id"])


def test_the_reading_model_reads_the_references_in_one_request_and_is_paid_by_its_usage(studio, monkeypatch):
    sent = wire(monkeypatch)
    model = data.model(data.task(looks.READ)["default"])

    job = read_job(studio)

    (post,) = [s for s in sent.sent if s["method"] == "POST"]
    body = json.loads(post["data"])
    assert post["headers"]["x-goog-api-key"] == "test-key", "the key of the test, never a real one"
    assert body["systemInstruction"]["parts"][0]["text"] == job["request"]["system"]
    pictures = [p["inlineData"] for p in body["contents"][0]["parts"][:-1]]
    refs = corekit.board_json(studio.ws, studio.board)["references"]
    assert [base64.b64decode(p["data"]) for p in pictures] == [
        (studio.ws.root / "boards" / studio.board / r["file"]).read_bytes() for r in refs]
    assert body["generationConfig"]["maxOutputTokens"] == looks.guide()["answer_tokens"]
    assert body["generationConfig"]["responseJsonSchema"] == looks.ANSWER
    assert job["state"] == "done" and job["basis"] == "metered" and job["files"][0]["file"].endswith("style/r1-read.json")
    price = google._price(model)
    assert job["usd"] == pytest.approx((4000 * price["in"] + 900 * price["out"]) / 1e6, abs=1e-4)
    assert job["usd"] <= job["held_usd"], "the estimate is never low"
    assert json.loads((studio.ws.root / job["files"][0]["file"]).read_text()) == ANSWER, "the thought is not the answer"


def test_a_whole_round_on_the_real_adapters_draws_three_pictures_in_the_words_that_were_read(studio, monkeypatch):
    sent = wire(monkeypatch)
    read_job(studio)
    step = tools.call(studio.ws, "context", {"board": studio.board})["next"]

    tools.call(studio.ws, "style", step["args"])
    corekit.work(studio.ws)

    drawn = [json.loads(s["data"]) for s in sent.sent if "/marketplace_proxy/" in s["url"]]
    assert len(drawn) == 3 and all(len(d["images"]) == 2 for d in drawn), "each test picture takes the references as its look"
    for body in drawn:
        assert all(ANSWER[k] in body["prompt"] for k in ("drawn", "colours", "finish")) and ANSWER["avoid"] not in body["prompt"]
        assert body["prompt"].startswith("The first reference picture shows the look only. The second reference picture "
                                         "shows the look only.")
    item = tools.call(studio.ws, "style", {"action": "show", "board": studio.board})["items"][0]
    assert item["candidates"][0]["state"] == "done"


def test_a_clear_no_of_the_reading_provider_is_refused_at_no_cost(studio, monkeypatch):
    wire(monkeypatch, read=(400, {"error": {"message": "image too large"}}))

    job = read_job(studio)

    assert (job["state"], job["usd"]) == ("refused", 0.0) and "image too large" in job["error"]


def test_a_reading_whose_answer_was_lost_is_uncertain_and_is_sent_once(studio, monkeypatch):
    sent = wire(monkeypatch, read=(503, {"error": "unavailable"}))

    job = read_job(studio)
    tools.call(studio.ws, "job", {"action": "wait", "job": job["id"], "wait_s": 0})
    corekit.work(studio.ws)

    assert corekit.job_json(studio.ws, job["id"])["state"] == "uncertain"
    assert len([s for s in sent.sent if s["method"] == "POST"]) == 1


def test_a_reading_that_stopped_early_failed_and_its_tokens_are_billed(studio, monkeypatch):
    wire(monkeypatch, read=answered(text='{"title": "A fl', finish="MAX_TOKENS", usage=(4000, 8192)))

    job = read_job(studio)

    assert job["state"] == "failed" and "MAX_TOKENS" in job["error"] and job["usd"] > 0 and job["basis"] == "metered"


def test_a_missing_key_is_a_clear_no_and_nothing_is_sent(studio, monkeypatch):
    sent = wire(monkeypatch)
    saved = dict(env._file)
    # 1. Missing key at quote time is refused before asking for approval.
    monkeypatch.setattr(env, "_file", {})
    refused_pre = tools.call(studio.ws, "style", {"action": "learn", "board": studio.board})
    assert not refused_pre["ok"]
    assert refused_pre["errors"][0]["class"] == "machine"
    assert "GOOGLE_API_KEY" in refused_pre["errors"][0]["rule"]
    repair = refused_pre["errors"][0]["fix"]
    assert "action: learn" in repair and "style_parts" in repair and "$0.00" in repair
    assert "GOOGLE_API_KEY" not in repair and "action: write" not in repair
    assert sent.sent == []

    # 2. If the key vanishes after approval, the worker still refuses cleanly and sends nothing.
    monkeypatch.setattr(env, "_file", saved)
    estimate = tools.call(studio.ws, "style", {"action": "learn", "board": studio.board})["estimate"]
    out = tools.call(studio.ws, "style", {"action": "learn", "board": studio.board, "approve": {"estimate": estimate["digest"], "said": "da"}})
    monkeypatch.setattr(env, "_file", {})
    corekit.work(studio.ws)
    job = corekit.job_json(studio.ws, out["job"]["id"])

    assert job["state"] == "refused" and "is not set" in job["error"] and sent.sent == []


def test_the_estimate_of_a_reading_follows_a_dated_price_change(monkeypatch):
    from adapters.providers import google
    record = {**data.model(data.task(looks.READ)["default"]),
              "usd_per_mtok": {"in": 1.0, "out": 1.0}, "price_changes": [{"from": "2000-01-01", "in": 2.0, "out": 2.0}]}
    request = {"system": "", "text": "", "schema": {}, "pictures": [], "max_tokens": 1_000_000}

    assert google.cost(record, request)["usd"] >= 2.0
    assert google.cost({**record, "price_changes": [{"from": "2999-01-01", "in": 2.0, "out": 2.0}]}, request)["usd"] < 2.0
