"""A clip in which a person speaks on camera (#45): Gemini Omni films the face and the voice
together, started on a first frame that may show a face. The plan asks for it with `says`, the
gate prices it by the second, the Google adapter sends it once and fetches its file, and a
`speech` item with `ref` to the clip transcribes its sound. No request leaves: a test fakes the wire."""
from __future__ import annotations

import base64
import hashlib
import json

import pytest

from adapters import audio as audio_adapter, network
from adapters.providers import Refused, elevenlabs, google
from core import data, files, tools
from tests import corekit
from tests.corekit import Wire, png
from tests.test_core_clip import SHOTS, TRIED, _set, check, clip, plan, set_  # noqa: F401  (`set_` is a fixture)

OMNI = "gemini-omni-1.2-flash"
FILE = "f1a2b3"
WORDS = "Send one link. The Director does the rest."
MADE = {"id": "v1_interaction", "status": "completed",
        "steps": [{"type": "model_output", "content": [{"type": "video", "uri": f"{google.API}/files/{FILE}:download?alt=media"}]}],
        "usage": {"total_input_tokens": 1800, "total_output_tokens": 36000, "total_thought_tokens": 200,
                  "output_tokens_by_modality": [{"modality": "video", "tokens": 35000}]}}


@pytest.fixture
def frame(tmp_path, monkeypatch) -> dict:
    monkeypatch.setenv(google.KEY, "test-google-key")
    blob = png((40, 60, 200), 32)
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "first.png").write_bytes(blob)
    return {"file": "runs/first.png", "sha256": hashlib.sha256(blob).hexdigest(), "bytes": blob}


def request(frame: dict, seconds: int = 6) -> dict:
    record = data.model(OMNI)
    return google.prepare(record, {"prompt": "Shot 1, 0 to 6 s: Arlo at the mic.", "shape": "16:9", "resolution": "1080p",
                                   "seconds": seconds, "pictures": [], "frame": {k: frame[k] for k in ("file", "sha256")}})


def test_the_omni_record_films_speech_on_a_first_frame_with_a_face():
    record = data.model(OMNI)

    assert record["does"] == ["video"] and record["makes"]["sound"] is True
    assert record["takes"]["first_frame"] == {"pictures": False, "faces": "any"}, "a face starts the clip; no reference goes with it"
    assert record["makes"]["seconds"] == record["durations"] == [4, 5, 6, 7, 8]
    assert record["makes"]["resolutions"] == ["1080p"] and record["makes"]["shapes"] == ["16:9", "9:16"]
    assert set(record["makes"]["resolutions"]) <= set(record["usd_per_second"])
    assert record["usd_per_second"]["1080p"] == 0.11
    assert data.adapter(record) is google


def test_a_spoken_clip_is_priced_by_the_second_and_its_request_holds_the_frame_by_path(frame):
    req = request(frame)

    assert req["frame"] == {"file": "runs/first.png", "sha256": frame["sha256"]}, "the path and the checksum, never the bytes"
    assert google.cost(data.model(OMNI), req) == {"usd": 0.66, "basis": "list", "read": "2026-11-27"}
    assert google.cost(data.model(OMNI), request(frame, seconds=4))["usd"] == 0.44


def test_a_spoken_clip_is_sent_once_with_its_frame_and_its_words_and_its_file_is_the_handle(frame, tmp_path, monkeypatch):
    wire = Wire(monkeypatch, {("POST", "/interactions"): MADE})

    handle = google.submit(data.model(OMNI), request(frame), tmp_path)

    body = wire.body("/interactions")
    picture, words = body["input"]
    assert base64.b64decode(picture["data"]) == frame["bytes"] and picture["mime_type"] == "image/png"
    assert words["text"].startswith(google.FIRST + "\n") and "Arlo at the mic" in words["text"]
    assert body["response_format"] == {"type": "video", "delivery": "uri", "aspect_ratio": "16:9", "resolution": "1080p", "duration": "6s"}
    assert body["model"] == OMNI and body["background"] is False and len(wire.sent) == 1
    assert handle == {"kind": "clip", "interaction": "v1_interaction", "file": FILE,
                      "usage": {"video": 35000, "in": 1800, "other": 1200}}


@pytest.mark.parametrize("status, rpc", [
    (400, "INVALID_ARGUMENT"),
    (401, "UNAUTHENTICATED"),
    (403, "PERMISSION_DENIED"),
    (404, "NOT_FOUND"),
    (429, "RESOURCE_EXHAUSTED"),
])
def test_clear_no_statuses_with_google_error_object_refuse_and_5xx_or_broken_line_leave_uncertain(
    frame, tmp_path, monkeypatch, status, rpc
):
    no = (status, {"error": {"code": status, "message": f"refused: {rpc}", "status": rpc}})
    Wire(monkeypatch, {("POST", "/interactions"): [no, (503, b"<html>upstream</html>")]})

    with pytest.raises(Refused, match=rpc):
        google.submit(data.model(OMNI), request(frame), tmp_path)
    with pytest.raises(network.HttpError):   # not a clear no: nobody knows whether the clip was made
        google.submit(data.model(OMNI), request(frame), tmp_path)


def test_broken_connection_and_tampered_frame_behave_safely(frame, tmp_path, monkeypatch):
    def broken(method, url, **_):
        raise ConnectionError("connection reset by peer")
    monkeypatch.setattr(network, "request", broken)
    with pytest.raises(ConnectionError):   # Money Gate marks uncertain, never retries automatically
        google.submit(data.model(OMNI), request(frame), tmp_path)

    (tmp_path / "runs" / "first.png").write_bytes(png((1, 2, 3), 32))
    with pytest.raises(Refused, match="changed after its estimate was approved"):
        google.submit(data.model(OMNI), request(frame), tmp_path)


def test_an_answer_with_no_clip_fails_at_its_metered_cost(frame, tmp_path, monkeypatch):
    Wire(monkeypatch, {("POST", "/interactions"): {**MADE, "status": "failed", "steps": []}})

    handle = google.submit(data.model(OMNI), request(frame), tmp_path)
    got = google.collect(data.model(OMNI), handle, tmp_path / "clip.part")

    assert got["state"] == "failed" and "made no clip (status failed)" in got["error"]
    assert google.cost(data.model(OMNI), request(frame), got["usage"])["basis"] == "metered"


def test_the_file_is_fetched_once_it_is_ready_and_the_clip_is_billed_by_its_tokens(frame, tmp_path, monkeypatch):
    record, made = data.model(OMNI), corekit.mp4(6.0, 1920, 1080)
    states = [{"state": "PROCESSING"}, {"state": "SOMETHING_NEW"}, {"state": "ACTIVE"}]
    wire = Wire(monkeypatch, {("GET", ":download"): made, ("GET", f"/files/{FILE}"): states})
    handle = {"kind": "clip", "interaction": "v1_interaction", "file": FILE, "usage": {"video": 35000, "in": 1800, "other": 1200}}
    dest = tmp_path / "clip.part"

    assert google.collect(record, handle, dest) == {"state": "running", "said": "PROCESSING"}
    assert google.collect(record, handle, dest) == {"state": "unknown", "said": "SOMETHING_NEW"}
    got = google.collect(record, handle, dest)

    assert got == {"state": "done", "usage": handle["usage"]} and dest.read_bytes() == made
    assert wire.sent[-1]["url"].endswith(f"/files/{FILE}:download?alt=media")
    metered = google.cost(record, request(frame), got["usage"])
    assert metered["basis"] == "metered" and metered["usd"] == pytest.approx((35000 * 12 + 1800 * 1.5 + 1200 * 9) / 1e6, abs=1e-4)


@pytest.mark.parametrize("answer, error", [({"state": "FAILED"}, "could not process"), ((404, b"gone"), "file has ended")])
def test_a_file_that_failed_or_is_gone_ends_the_clip_as_failed(answer, error, tmp_path, monkeypatch):
    monkeypatch.setenv(google.KEY, "test-google-key")
    Wire(monkeypatch, {("GET", f"/files/{FILE}"): answer})

    got = google.collect(data.model(OMNI), {"kind": "clip", "file": FILE, "usage": {}}, tmp_path / "clip.part")

    assert got["state"] == "failed" and error in got["error"]


def test_words_on_camera_need_a_model_that_makes_sound(set_):
    out = check(set_, plan(set_, clip(says=WORDS)))

    assert [(e["class"], e["field"]) for e in out["errors"]] == [("model", "items[0].says")]
    assert "leave `says` out" in out["errors"][0]["fix"]


@pytest.fixture
def talking(tmp_path, monkeypatch):
    """The board of the clip tests on a clip model whose record says that its clips carry their own sound."""
    plain = 'makes: {seconds: [4, 5, 6, 8, 10, 20], resolutions: [480p, 720p], shapes: ["16:9", "1:1"], format: mp4}'
    assert plain in corekit.REGISTRY
    monkeypatch.setattr(corekit, "REGISTRY", corekit.REGISTRY.replace(plain, plain.replace("format: mp4", "sound: true, format: mp4")))
    return _set(tmp_path, monkeypatch, TRIED)


def test_a_clip_that_says_words_carries_them_its_tone_and_its_language_in_its_prompt(talking):
    out = check(talking, {**plan(talking, clip(says=WORDS, delivery="warm and quick")), "language": "en"})

    assert out["ok"], out["errors"]
    said = out["prompts"]["walk"]
    assert (f"Speech: the person in the frame says these words to the camera in English, in one take. Tone: warm and quick. "
            f'The words: "{WORDS}"\nNo music and no subtitles. The only sound is the voice.') in said
    assert said.index("Shot 3,") < said.index("Speech:"), "the words follow the shots"
    assert SHOTS[0]["seen"] in said


def _approve_presenter_cast(ws, board: str, monkeypatch) -> None:
    """Create and approve a Cast presenter on the real shipped registry without paid calls."""
    link = "https://files.example/sheet.png"
    Wire(monkeypatch, {("POST", "/images/generations"): {"data": [{"url": link}]}, ("GET", link): png((120, 90, 70), 32)})
    est = tools.call(ws, "cast", {
        "action": "draw", "board": board, "asset": "arlo", "kind": "presenter-portrait",
        "name": "Arlo", "what": "founder, early thirties", "real": False,
        "signature": "short dark hair and a charcoal crew-neck sweater", "model": "seedream-5.0-flash",
    })["estimate"]
    out = tools.call(ws, "cast", {
        "action": "draw", "board": board, "asset": "arlo", "model": "seedream-5.0-flash",
        "approve": {"estimate": est["digest"], "said": "yes, do it"},
    })
    assert out["ok"], out["errors"]
    corekit.work(ws)
    shown = tools.call(ws, "style", {"action": "show", "board": board})
    item = next(i for i in shown["items"] if i["id"] == "arlo")
    dec = tools.call(ws, "style", {
        "action": "decide", "board": board, "item": "arlo", "decision": "approve",
        "seen": item["candidates"][-1]["seen"], "said": "approved",
    })
    assert dec["ok"], dec["errors"]


def test_real_registry_plan_check_accepts_omni_refuses_openclips_video_and_transcribes_clip(tmp_path, monkeypatch):
    """End-to-end offline proof of #45 acceptance criteria on the real `config/models.yaml`:
    1. `plan check` passes with `gemini-omni-1.2-flash`, `says`, and picked `frame` at $0.11/s.
    2. Same item with `openclips-video` fails with a `model` fault naming models that fit.
    3. A `speech` item with `ref` to the speaking clip transcribes its sound after clip finishes.
    """
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Studio"})["board"]["id"]
    _approve_presenter_cast(ws, board, monkeypatch)

    still = {"id": "first", "job": "image", "shape": "16:9", "assets": ["arlo"], "takes": 2, "pick": True,
             "seen": "Arlo seated at a sunlit desk facing camera.", "model": "seedream-5.0-flash"}
    speak = {"id": "part1", "job": "video", "seconds": 6, "shape": "16:9", "resolution": "1080p", "frame": "first",
             "shots": [{"seconds": 6, "seen": "Arlo speaks calmly into the lens.", "camera": "locked static"}],
             "says": WORDS, "delivery": "warm and clear", "model": OMNI}
    transcribe = {"id": "read1", "job": "speech", "model": "scribe-v2", "ref": "part1", "language": "en"}
    real_plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "language": "en",
                 "sizes": ["1920x1080"], "items": [still, speak, transcribe]}

    # 1. A silent video model (`openclips-kling`) refuses `says` with a `model` fault naming fitting models
    bad = tools.call(ws, "plan", {"action": "check", "plan": {
        **real_plan, "items": [still, {**speak, "model": "openclips-kling"}],
    }})
    assert not bad["ok"]
    (err,) = [e for e in bad["errors"] if e["field"] == "items[1].says"]
    assert err["class"] == "model" and OMNI in err["fits"] and OMNI in err["fix"]

    # 2. `gemini-omni-1.2-flash` passes `plan check` at $0.11/s ($0.66 for 6 s) with prompt carrying speech + tone + language
    checked = tools.call(ws, "plan", {"action": "check", "plan": real_plan})
    assert checked["ok"], checked["errors"]
    video_row = next(r for r in checked["estimate"]["rows"] if r["item"] == "part1")
    assert video_row["model"] == OMNI and video_row["usd"] == 0.66 and video_row["basis"] == "list"
    prompt_text = checked["prompts"]["part1"]
    assert f'The words: "{WORDS}"' in prompt_text and "Tone: warm and clear." in prompt_text and "in English" in prompt_text

    # 3. Generate frame -> pick -> generate speaking clip -> transcribe clip via `speech` item `ref: part1`
    monkeypatch.setenv(google.KEY, "test-google-key")
    monkeypatch.setenv(elevenlabs.KEY, "test-el-key")
    monkeypatch.setattr(audio_adapter, "probe_duration", lambda path: 6.0)
    still_bytes = png((80, 90, 100), 64)
    clip_bytes = corekit.mp4(6.0, 1920, 1080)
    link = "https://files.example/still.png"
    asr = {"language_code": "en", "words": [
        {"type": "word", "text": "Send", "start": 0.2, "end": 0.5},
        {"type": "spacing", "text": " "},
        {"type": "word", "text": "one", "start": 0.5, "end": 0.7},
        {"type": "spacing", "text": " "},
        {"type": "word", "text": "link.", "start": 0.7, "end": 1.0},
    ]}
    Wire(monkeypatch, {
        ("POST", "/images/generations"): {"data": [{"url": link}]},
        ("GET", link): still_bytes,
        ("POST", "/interactions"): MADE,
        ("GET", ":download"): clip_bytes,
        ("GET", f"/files/{FILE}"): [{"state": "PROCESSING"}, {"state": "ACTIVE"}],
        ("POST", "/v1/speech-to-text"): asr,
    })

    run_id = checked["run"]["id"]
    g1 = tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": checked["estimate"]["digest"], "said": "yes"}})
    assert g1["ok"], g1["errors"]
    corekit.work(ws)
    tools.call(ws, "generate", {"run": run_id})
    picked_row = next(r["id"] for r in files.manifest(ws, run_id)["rows"] if r["item"] == "first")
    picked = tools.call(ws, "generate", {"run": run_id, "pick": {"item": "first", "row": picked_row, "said": "use take a"}})
    assert picked["ok"], picked["errors"]

    # Approve and start the speaking clip (waits on PROCESSING, then ACTIVE)
    g2 = tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": picked["estimate"]["digest"], "said": "yes, do it"}})
    assert g2["ok"], g2["errors"]
    clip_job_id = g2["started"][0]["id"]
    corekit.work(ws)
    assert corekit.job_json(ws, clip_job_id)["state"] == "accepted"
    tools.call(ws, "job", {"action": "wait", "job": clip_job_id, "wait_s": 0})
    corekit.work(ws)
    clip_job = corekit.job_json(ws, clip_job_id)
    assert clip_job["state"] == "done" and clip_job["basis"] == "metered"
    assert clip_job["request"]["frame"]["file"].endswith(".png") and "bytes" not in clip_job["request"]

    # Record clip in manifest, then transcribe it via `speech` item `read1` (`ref: part1`)
    g3 = tools.call(ws, "generate", {"run": run_id})
    g4 = tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": g3["estimate"]["digest"], "said": "yes, do it"}})
    assert g4["ok"], g4["errors"]
    corekit.work(ws)
    tools.call(ws, "generate", {"run": run_id})
    speech_row = next(r for r in files.manifest(ws, run_id)["rows"] if r["item"] == "read1")
    transcript = json.loads((ws.root / "runs" / run_id / speech_row["file"]).read_text())
    assert [w["word"] for w in transcript["words"]] == ["Send", "one", "link"]
    assert transcript["text"] == "Send one link."
