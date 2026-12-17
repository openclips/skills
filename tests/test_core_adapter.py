"""The one adapter of the first picture model, behind the gate of paid jobs: the real registry,
the real sheet layout and the real adapter, over a wire that a test fakes. No request leaves."""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

from adapters import env, network, providers
from core import data, frames, tools
from tests import corekit
from tests.corekit import Wire, png

LINK = "https://files.example/made.png"
MADE = png((200, 20, 20), 32)
KIND = "prop"   # the shipped layout of an object: the mug is one
MUG = {"asset": "mug", "name": "The red mug", "what": "enamel mug", "signature": "glossy red enamel and a black rim"}
IMAGE_MODEL = "seedream-5.0-flash"
VIDEO_MODEL = "seedance-2.5"


@pytest.fixture
def studio(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    return SimpleNamespace(ws=ws, board=board)


def wire(monkeypatch, post=None, get=MADE) -> Wire:
    return Wire(monkeypatch, {("POST", "/images/generations"): post or {"data": [{"url": LINK}]}, ("GET", LINK): get})


def paid(s, model: str | None = IMAGE_MODEL) -> str:
    """One draw of the mug with a yes to its estimate, and its worker run. Returns the job's id."""
    extra = {"model": model} if model else {}
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "kind": KIND, **MUG, **extra})["estimate"]
    job = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": "mug", **extra,
                                    "approve": {"estimate": estimate["digest"], "said": "da"}})
    corekit.work(s.ws)
    return job["job"]["id"]


def posts(sent: Wire) -> list[dict]:
    return [s for s in sent.sent if s["method"] == "POST"]


def test_the_picture_model_draws_a_sheet_through_its_one_adapter(studio, monkeypatch):
    sent = wire(monkeypatch)
    model = data.model(IMAGE_MODEL)

    job = corekit.job_json(studio.ws, paid(studio))

    assert job["state"] == "done" and (job["usd"], job["basis"]) == (model["usd_per_image"], "list")
    assert (job["provider"], job["model"], job["handle"]) == (model["provider"], model["name"], {"url": LINK})
    (post,) = posts(sent)
    assert json.loads(post["data"]) == job["request"] == {
        "model": model["api_id"], "prompt": job["prompt"], "size": model["makes"]["sizes"]["1:1"], "response_format": "url",
        "output_format": "png", "watermark": False}
    assert post["headers"]["Authorization"] == "Bearer test-key", "the key of the test, never a real one"
    assert (studio.ws.root / job["files"][0]["file"]).read_bytes() == MADE and job["files"][0]["file"].endswith("default-r1-a.png")


def test_the_prompt_of_the_real_sheet_has_the_line_and_the_parts_of_the_shipped_style_unchanged(studio, monkeypatch):
    wire(monkeypatch)

    prompt = corekit.job_json(studio.ws, paid(studio))["prompt"]

    from core import prompt as core_prompt
    style = data.style(data.start_style())["body"]
    assert "The red mug, enamel mug, with glossy red enamel and a black rim." in prompt and "{line}" not in prompt
    style_parts = core_prompt.parts(style)
    # neutral-ground non-human `prop` sheets strip Style `Drawn` set framing and
    # human skin/pore cues from `Finish`, while preserving camera/lighting optics ahead of `Five cells`.
    assert "Captured on an everyday 35mm camera" in prompt
    assert style_parts["Drawn"] not in prompt
    assert "pores" not in prompt.lower()
    assert prompt.index("Captured on an everyday 35mm camera") < prompt.index("Five cells")


def test_a_clear_no_of_the_provider_is_a_refused_job_in_the_providers_words(studio, monkeypatch):
    sent = wire(monkeypatch, post=(400, {"error": {"code": "InputTextSensitiveContentDetected", "message": "the prompt was refused"}}))

    job = corekit.job_json(studio.ws, paid(studio))

    assert (job["state"], job["usd"]) == ("refused", 0.0) and "HTTP 400" in job["error"] and "InputTextSensitiveContentDetected" in job["error"]
    assert len(posts(sent)) == 1 and not list((studio.ws.root / "boards" / studio.board).glob("assets/mug/default-*"))


@pytest.mark.parametrize("answer", [(500, {"error": "internal"}), (502, b"bad gateway"), {"data": []}])
def test_an_answer_that_does_not_say_whether_the_job_started_leaves_it_uncertain_and_it_is_sent_once(studio, monkeypatch, answer):
    sent = wire(monkeypatch, post=answer)

    job = paid(studio)
    tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert corekit.job_json(studio.ws, job)["state"] == "uncertain" and len(posts(sent)) == 1


def test_a_line_that_broke_during_the_send_leaves_the_job_uncertain(studio, monkeypatch):
    def broken(method, url, **_):
        raise TimeoutError("the read operation timed out")
    monkeypatch.setattr(network, "request", broken)

    job = corekit.job_json(studio.ws, paid(studio))

    assert job["state"] == "uncertain" and "TimeoutError" in job["error"]


def test_a_missing_key_is_a_clear_no_and_nothing_is_sent(studio, monkeypatch):
    sent = wire(monkeypatch)
    # 1. Missing key at quote time is refused immediately before asking for approval.
    monkeypatch.setattr(env, "_file", {})
    refused_pre = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "kind": KIND, **MUG, "model": IMAGE_MODEL})
    assert not refused_pre["ok"]
    assert refused_pre["errors"][0]["class"] == "machine"
    assert "BYTEPLUS_API_KEY" in refused_pre["errors"][0]["rule"]
    assert sent.sent == []

    # 2. If a key disappears after approval (before worker execution), the worker still refuses cleanly at $0.
    monkeypatch.setattr(env, "_file", {"BYTEPLUS_API_KEY": "test-key"})
    estimate = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "kind": KIND, **MUG, "model": IMAGE_MODEL})["estimate"]
    approved_job = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "model": IMAGE_MODEL,
                                                  "approve": {"estimate": estimate["digest"], "said": "da"}})
    monkeypatch.setattr(env, "_file", {})
    corekit.work(studio.ws)
    job = corekit.job_json(studio.ws, approved_job["job"]["id"])

    assert job["state"] == "refused" and "is not set" in job["error"] and sent.sent == []


def test_a_paid_picture_whose_fetch_fails_is_fetched_again_without_a_second_request(studio, monkeypatch):
    sent = wire(monkeypatch, get=[(503, b""), (503, b""), (503, b""), MADE])

    job = paid(studio)
    stuck = corekit.job_json(studio.ws, job)
    tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert stuck["state"] == "accepted" and stuck["handle"] == {"url": LINK} and "HTTP 503" in stuck["error"]
    assert corekit.job_json(studio.ws, job)["state"] == "done" and len(posts(sent)) == 1


def test_a_picture_whose_link_has_ended_fails_the_job_and_its_cost_stays(studio, monkeypatch):
    wire(monkeypatch, get=(404, b"gone"))

    job = corekit.job_json(studio.ws, paid(studio))

    assert job["state"] == "failed" and "link has ended" in job["error"] and job["usd"] > 0


def test_the_second_model_of_the_provider_is_drawn_by_the_same_adapter_from_its_own_record(studio, monkeypatch, tmp_path):
    provider = data.model(IMAGE_MODEL)["provider"]
    first, second = [name for name in data.models("image") if data.model(name)["provider"] == provider][:2]
    other = second if IMAGE_MODEL == first else first
    registry = tmp_path / "models.yaml"
    registry.write_text(data.REGISTRY.read_text().replace(f"kind: image\n    default: {data.task('sheet.draw')['default']}",
                                                         f"kind: image\n    default: {other}"))
    monkeypatch.setattr(data, "REGISTRY", registry)
    sent = wire(monkeypatch)

    job = corekit.job_json(studio.ws, paid(studio, model=None))

    record = data.model(other)
    assert job["model"] == other and job["state"] == "done" and job["usd"] == record["usd_per_image"]
    assert json.loads(posts(sent)[0]["data"])["model"] == record["api_id"]
    assert data.adapter(record) is data.adapter(data.model(first)), "one adapter for both records"


def test_a_bound_picture_is_kept_in_the_request_as_its_path_and_fingerprint_and_leaves_as_its_bytes(monkeypatch, tmp_path):
    record = data.model(IMAGE_MODEL)
    adapter = data.adapter(record)
    (tmp_path / "ref.png").write_bytes(MADE)
    bound = {"file": "ref.png", "sha256": hashlib.sha256(MADE).hexdigest()}
    sent = wire(monkeypatch)

    request = adapter.prepare(record, {"prompt": "x", "shape": "1:1", "pictures": [bound]})
    handle = adapter.submit(record, request, tmp_path)

    assert request["image"] == [bound], "the record of a job holds no bytes of a file"
    assert handle == {"url": LINK} and json.loads(posts(sent)[0]["data"])["image"][0].startswith("data:image/png;base64,")

    (tmp_path / "ref.png").write_bytes(png((1, 1, 1), 32))
    with pytest.raises(providers.Refused, match="changed after its estimate was approved"):
        adapter.submit(record, request, tmp_path)
    assert len(posts(sent)) == 1, "a file that is not the approved one never leaves"


# --- the video model: one clip of a run, through the same adapter --------------------------------------

TASKS = "/contents/generations/tasks"
CLIP_LINK = "https://files.example/made.mp4"
MARA = {"asset": "mara", "kind": "character", "name": "Mara", "what": "woman, late twenties", "real": False,
        "signature": "a short copper bob and round green glasses"}
SHOP = {"asset": "shop", "kind": "place", "name": "Mara's shop", "what": "small corner shop",
        "signature": "a green tiled counter and one tall arched window"}


def approved(s, asset: dict) -> str:
    """One sheet of an asset drawn and approved, as the board's page shows it. Returns its file."""
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "model": IMAGE_MODEL, **asset})["estimate"]
    tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset["asset"], "model": IMAGE_MODEL,
                              "approve": {"estimate": estimate["digest"], "said": "da"}})
    corekit.work(s.ws)
    item = next(i for i in tools.call(s.ws, "style", {"action": "show", "board": s.board})["items"] if i["id"] == asset["asset"])
    out = tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": asset["asset"], "decision": "approve",
                                     "seen": item["candidates"][-1]["seen"], "said": "da"})
    assert out["ok"], out["errors"]
    return item["candidates"][-1]["file"]


def clip_plan(s, **item) -> dict:
    """The example of the shipped format of one clip, on this board."""
    import re
    name = "silent-clip"
    example = json.loads(re.search(r"```json\n(.*?)```", data.format(name)["body"], re.S).group(1))
    example["items"][0]["model"] = VIDEO_MODEL
    example["items"][0].update(item)
    clip = example["items"][0]
    return {**example, "board": s.board, "sizes": [frames.clip_size(clip["shape"], clip["resolution"])]}   # the clip's own size


def test_the_video_model_makes_one_clip_from_the_sheets_through_its_one_adapter(studio, monkeypatch):
    sent = Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": LINK}]}, ("GET", LINK): MADE,
                              ("POST", TASKS): {"id": "cgt-1"},
                              ("GET", f"{TASKS}/cgt-1"): [{"status": "queued"},
                                                          {"status": "succeeded", "content": {"video_url": CLIP_LINK},
                                                           "usage": {"completion_tokens": 432000}}],
                              ("GET", CLIP_LINK): corekit.mp4(20.04, 1280, 720)})
    sheets = [approved(studio, MARA), approved(studio, SHOP)]
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": clip_plan(studio)})
    assert checked["ok"], checked["errors"]
    run, model = checked["run"]["id"], data.model(VIDEO_MODEL)
    assert checked["estimate"]["to_pay_usd"] == round(model["usd_per_second"]["720p"] * 20, 4)

    out = tools.call(studio.ws, "generate", {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": "da"}})
    corekit.work(studio.ws)
    job_id = out["started"][0]["id"]
    assert corekit.job_json(studio.ws, job_id)["state"] == "accepted", "the task still runs: its id is saved, and nothing is sent again"
    tools.call(studio.ws, "job", {"action": "wait", "job": job_id, "wait_s": 0})
    corekit.work(studio.ws)
    done = tools.call(studio.ws, "generate", {"run": run})

    job = corekit.job_json(studio.ws, job_id)
    assert job["state"] == "done" and job["handle"] == {"task_id": "cgt-1"} and job["basis"] == "metered"
    assert job["usd"] == round(model["usd_per_second"]["720p"] * 432000 / model["tokens_per_second"]["720p"], 4)
    (post,) = [p for p in posts(sent) if TASKS in p["url"]]
    body = json.loads(post["data"])
    assert (body["model"], body["duration"], body["resolution"], body["ratio"]) == (model["api_id"], 20, "720p", "16:9")
    assert body["generate_audio"] is False and body["watermark"] is False, "a clip of this version has no sound"
    assert [part["role"] for part in body["content"][1:]] == ["reference_image", "reference_image"]
    for part, sheet in zip(body["content"][1:], sheets):
        assert part["image_url"]["url"].startswith("data:image/png;base64,")
        assert {"file": sheet, "sha256": hashlib.sha256((studio.ws.root / sheet).read_bytes()).hexdigest()} in \
            [p["image_url"] for p in job["request"]["content"][1:]], "the record keeps each picture as its path and fingerprint"
    assert body["content"][0] == {"type": "text", "text": job["prompt"]} and job["prompt"].startswith("Image 1 shows Mara")
    (row,) = done["recorded"] and json.loads((studio.ws.root / "runs" / run / "manifest.json").read_text())["rows"]
    assert (row["seconds"], row["width"], row["height"], row["usd"], row["model"]) == (20.04, 1280, 720, job["usd"], model["name"])
    assert len([p for p in posts(sent) if TASKS in p["url"]]) == 1


def test_a_refused_sheet_ends_the_clip_refused_in_the_providers_words_at_no_cost(studio, monkeypatch):
    words = {"error": {"code": "InputImageSensitiveContentDetected.PrivacyInformation",
                       "message": "The request failed because the input image may contain real person."}}
    Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": LINK}]}, ("GET", LINK): MADE, ("POST", TASKS): (400, words)})
    approved(studio, MARA)
    approved(studio, SHOP)
    short = clip_plan(studio, seconds=4, resolution="480p", shots=[{"seconds": 4, "seen": "Mara waves."}])
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": short})
    assert checked["estimate"]["to_pay_usd"] < 1.0, "the short test at the lowest quality"

    out = tools.call(studio.ws, "generate", {"run": checked["run"]["id"], "approve": {"estimate": checked["estimate"]["digest"], "said": "da"}})
    corekit.work(studio.ws)

    job = corekit.job_json(studio.ws, out["started"][0]["id"])
    assert (job["state"], job["usd"]) == ("refused", 0.0) and "InputImageSensitiveContentDetected" in job["error"]
    step = tools.call(studio.ws, "context", {"run": checked["run"]["id"]})["next"]
    assert step["who"] == "person" and "may contain real person" in step["ask"]


def test_too_many_requests_is_a_clear_no_and_a_task_with_no_link_fails(studio, monkeypatch):
    Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": LINK}]}, ("GET", LINK): MADE,
                       ("POST", TASKS): [(429, {"error": {"code": "RateLimitExceeded", "message": "slow down"}}), {"id": "cgt-3"}],
                       ("GET", f"{TASKS}/cgt-3"): {"status": "succeeded", "content": {}, "usage": {"completion_tokens": 86400}}})
    approved(studio, MARA)
    approved(studio, SHOP)
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": clip_plan(studio)})
    run = checked["run"]["id"]

    out = tools.call(studio.ws, "generate", {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": "da"}})
    corekit.work(studio.ws)
    first = corekit.job_json(studio.ws, out["started"][0]["id"])
    assert (first["state"], first["usd"]) == ("refused", 0.0) and "RateLimitExceeded" in first["error"], "nothing started, nothing is held"

    again = tools.call(studio.ws, "context", {"run": run})["estimate"]["digest"]
    out = tools.call(studio.ws, "generate", {"run": run, "approve": {"estimate": again, "said": "da"}})
    corekit.work(studio.ws)
    second = corekit.job_json(studio.ws, out["started"][0]["id"])
    assert second["state"] == "failed" and "no link" in second["error"] and second["basis"] == "metered"


def test_a_failed_task_is_a_failed_job_in_the_providers_words(studio, monkeypatch):
    Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": LINK}]}, ("GET", LINK): MADE, ("POST", TASKS): {"id": "cgt-2"},
                       ("GET", f"{TASKS}/cgt-2"): {"status": "failed", "error": {"code": "OutputVideoSensitiveContentDetected",
                                                                                "message": "the output was refused"}}})
    approved(studio, MARA)
    approved(studio, SHOP)
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": clip_plan(studio)})

    out = tools.call(studio.ws, "generate", {"run": checked["run"]["id"], "approve": {"estimate": checked["estimate"]["digest"], "said": "da"}})
    corekit.work(studio.ws)

    job = corekit.job_json(studio.ws, out["started"][0]["id"])
    assert job["state"] == "failed" and "OutputVideoSensitiveContentDetected: the output was refused" in job["error"]
    assert (job["usd"], job["basis"]) == (0.0, "metered"), "the provider counted no tokens for it"


# --- only a clear no ends a job as refused, a found task is fetched, an unknown state is said (fix 06) ----

def clear_noes() -> list:
    """Each real provider file of the core's tasks, with its own table of clear noes."""
    names = {data.model(data.task(task)["default"])["provider"] for task in ("sheet.draw", "style.learn", "clip.make")}
    names.add(data.model(IMAGE_MODEL)["provider"])
    return sorted((name, data.adapter({"provider": name})) for name in names)


def test_each_adapter_names_the_answers_that_are_a_clear_no_with_their_source():
    for name, adapter in clear_noes():
        assert set(adapter.CLEAR_NO) <= {400, 401, 402, 403, 404, 422, 429}, name
        assert all(isinstance(why, str) and why for why in adapter.CLEAR_NO.values()), name
        text = open(adapter.__file__).read()
        above = text[:text.index("CLEAR_NO = {")].rsplit("\n\n", 1)[1]
        assert "clear no" in above and ("Source" in above or "guide" in above), f"{name}: the table says what it rests on"
        assert "NOT read" in above or "not read" in above, f"{name}: and it says what was not read for it"
        assert "Not a clear no" in above, f"{name}: and what is left uncertain on purpose"


@pytest.mark.parametrize("answer", [
    (408, {"error": {"code": "RequestTimeout", "message": "the request timed out"}}),   # a status that the table does not hold
    (409, {"error": {"code": "Conflict", "message": "try again"}}),
    (400, b"<html><body>400 Bad Request</body></html>"),   # a page of something in between: not the provider's own form
    (413, b"<html><body>413 Request Entity Too Large</body></html>"),
    (404, b""),
    (403, {"message": "Forbidden"}),   # no error object
])
def test_an_answer_that_is_not_a_clear_no_leaves_the_job_uncertain_and_it_is_sent_once(studio, monkeypatch, answer):
    sent = wire(monkeypatch, post=answer)

    job = paid(studio)
    tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    on_disk = corekit.job_json(studio.ws, job)
    assert on_disk["state"] == "uncertain" and f"HTTP {answer[0]}" in on_disk["error"] and on_disk["usd"] is None
    step = tools.call(studio.ws, "context", {"board": studio.board})["next"]
    assert len(posts(sent)) == 1 and step["tool"] == "job" and step["args"]["action"] == "settle"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_the_providers_own_error_object_with_a_status_of_the_table_is_a_clear_no(studio, monkeypatch, status):
    wire(monkeypatch, post=(status, {"error": {"code": "SomeCode", "message": "no"}}))

    job = corekit.job_json(studio.ws, paid(studio))

    assert (job["state"], job["usd"]) == ("refused", 0.0) and "SomeCode" in job["error"]


def test_a_reading_that_is_answered_by_no_clear_no_is_uncertain():
    google = data.adapter({"provider": "google"})

    assert providers.said_no(400, json.dumps({"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}}), google.CLEAR_NO)
    assert not providers.said_no(400, "<html>Bad Request</html>", google.CLEAR_NO)
    assert not providers.said_no(409, json.dumps({"error": {"code": 409, "status": "ABORTED"}}), google.CLEAR_NO)
    assert not providers.said_no(500, json.dumps({"error": {"code": 500, "status": "INTERNAL"}}), google.CLEAR_NO)
    assert not providers.said_no(404, "[]", google.CLEAR_NO), "a body that is no object is no clear no"


def clip_job(studio, monkeypatch, routes: dict) -> tuple[Wire, str, str]:
    """One clip of the shipped format, paid and worked once, over a wire that a test fakes."""
    sent = Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": LINK}]}, ("GET", LINK): MADE, **routes})
    approved(studio, MARA)
    approved(studio, SHOP)
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": clip_plan(studio)})
    assert checked["ok"], checked["errors"]
    run = checked["run"]["id"]
    out = tools.call(studio.ws, "generate", {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": "da"}})
    corekit.work(studio.ws)
    return sent, run, out["started"][0]["id"]


def test_a_clip_whose_answer_was_lost_is_fetched_by_the_task_id_that_a_person_found(studio, monkeypatch):
    done = {"status": "succeeded", "content": {"video_url": CLIP_LINK}, "usage": {"completion_tokens": 432000}}
    sent, run, job = clip_job(studio, monkeypatch, {("POST", TASKS): (502, b"bad gateway"), ("GET", f"{TASKS}/cgt-found-9"): done,
                                                    ("GET", CLIP_LINK): corekit.mp4(20.0, 1280, 720)})
    assert corekit.job_json(studio.ws, job)["state"] == "uncertain"
    model = data.model(VIDEO_MODEL)

    out = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "cgt-found-9", "said": "na listi je cgt-found-9"})
    corekit.work(studio.ws)
    tools.call(studio.ws, "generate", {"run": run})

    on_disk = corekit.job_json(studio.ws, job)
    assert out["ok"] and on_disk["state"] == "done" and on_disk["handle"] == {"task_id": "cgt-found-9"}
    assert (on_disk["usd"], on_disk["basis"]) == (round(model["usd_per_second"]["720p"] * 432000 / model["tokens_per_second"]["720p"], 4), "metered")
    (row,) = json.loads((studio.ws.root / "runs" / run / "manifest.json").read_text())["rows"]
    assert row["usd"] == on_disk["usd"] and row["seconds"] == 20.0
    assert len([p for p in posts(sent) if TASKS in p["url"]]) == 1, "the request left once"


def test_a_state_of_a_task_that_the_adapter_does_not_know_is_said_and_not_taken_for_running(studio, monkeypatch):
    _, run, job = clip_job(studio, monkeypatch, {("POST", TASKS): {"id": "cgt-7"}, ("GET", f"{TASKS}/cgt-7"): {"status": "paused"}})

    on_disk = corekit.job_json(studio.ws, job)
    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})

    assert on_disk["state"] == "accepted" and on_disk["task"]["state"] == "unknown" and on_disk["task"]["said"] == "paused"
    assert "`paused`" in on_disk["error"] and "still renders" not in waited["did"]


def test_a_task_that_is_queued_or_running_renders(studio, monkeypatch):
    _, run, job = clip_job(studio, monkeypatch, {("POST", TASKS): {"id": "cgt-8"},
                                                 ("GET", f"{TASKS}/cgt-8"): [{"status": "queued"}, {"status": "running"}]})

    first = corekit.job_json(studio.ws, job)
    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert first["task"]["state"] == "running" and first["task"]["said"] == "queued" and first["error"] is None
    assert waited["warnings"] == [] and "still renders" in waited["did"]
    assert corekit.job_json(studio.ws, job)["task"]["said"] == "running"
