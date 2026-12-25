"""Single-key audio uses registry creatives for both price previews and dispatch."""
import json

import pytest

from adapters import audio
from adapters.providers import openclips_api
from core import data, jobs
from tests.corekit import Wire

BASE = "https://api.openclips.test"
ROUTE = "/api/workspaces/42/generated_creatives/generate/registry_proxy/"


@pytest.mark.parametrize("model,job,credits,slug,params", [
    ("openclips-voice", {"text": "One photo, five different openings.", "language": "en",
                         "voice_id": "male", "delivery": "viral", "speed": 1.15}, 1, "eleven-v4",
     {"voiceName": "Eric", "outputFormat": "mp3_44100_128", "language": "en", "tone": "viral"}),
    ("openclips-music", {"prompt": "Piano.", "seconds": 60}, 77, "eleven-music-v2.5",
     {"instrumental": True, "duration": 60}),
    ("openclips-sfx", {"prompt": "One click.", "seconds": 1}, 2, "eleven-sound-effects-v2",
     {"duration": 1}),
])
def test_registry_audio_wire(only_keys, monkeypatch, tmp_path, model, job, credits, slug, params):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test", "OPENCLIPS_API_BASE": BASE})
    rec = data.model(model)
    url = "https://test.example/audio.mp3"
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE + "preview_cost/"): {"tokenCost": credits, "sufficient": True},
        ("POST", ROUTE): {"id": 17, "tokenCost": credits},
        ("GET", "/api/workspaces/42/generated_creatives/17/"): {
            "actionStatus": "success", "audioUrl": url, "imageUrl": "https://test.example/cover.jpg",
        },
        ("GET", url): b"ID3-track",
    })
    req = openclips_api.prepare(rec, job)
    assert openclips_api.cost(rec, req)["credits"] == credits
    assert openclips_api.preview_cost(rec, req)["credits"] == credits
    handle = openclips_api.submit(rec, req, tmp_path)
    bodies = [json.loads(c["data"]) for c in wire.sent if "/registry_proxy/" in c["url"]]
    assert bodies == [{"model": slug, "prompt": job.get("prompt") or job["text"], "params": params}] * 2

    def transcode(src, dst, *, speed):
        assert src.read_bytes() == b"ID3-track"
        assert speed == job.get("speed", 1.0)
        dst.write_bytes(b"wav")

    monkeypatch.setattr(audio, "transcode_wav", transcode)
    out = tmp_path / "track.part"
    result = openclips_api.collect(rec, handle, out)
    assert result == {"state": "done", "usage": {"credits": credits}}
    assert out.read_bytes() == (b"ID3-track" if model == "openclips-music" else b"wav")
    assert not out.with_suffix(".download").exists()
    openclips_api.clear_cache()


def test_registry_voice_ids_and_language():
    rec = data.model("openclips-voice")
    for supplied, name in [("Sarah", "Sarah"), ("bhs_male", "Eric"), ("bhs_female", "Sarah"), ("Brian", "Brian")]:
        req = openclips_api.prepare(rec, {"prompt": "Dobro jutro.", "voice_id": supplied, "language": "hr-HR"})
        assert req["params"]["language"] == "hr"
        assert req["params"]["voiceName"] == name
        assert "voiceId" not in req["params"]
    req = openclips_api.prepare(rec, {"prompt": "Morning.", "voice_id": "external123"})
    assert req["params"]["voiceId"] == "external123" and "voiceName" not in req["params"]


def test_audio_length_limits_are_checked_before_upload():
    for model, kind, secs in [("openclips-music", "music", 9), ("openclips-music", "music", 301),
                              ("openclips-sfx", "sfx", 23)]:
        assert jobs.faults({"model": model, "kind": kind, "job": {"seconds": secs, "prompt": "One hit."}})


@pytest.mark.parametrize("preview", [{"sufficient": False, "credits": 1}, {"sufficient": True, "credits": 3}])
def test_transcript_never_exceeds_the_approved_quote(monkeypatch, preview):
    monkeypatch.setattr(openclips_api, "preview_cost", lambda *args, **_: preview)
    with pytest.raises(openclips_api.Refused):
        openclips_api._check_media_price(data.model("openclips-scribe"), {"seconds": 10}, 42)


def test_measurement_wait_is_bounded_and_reuses_the_upload(monkeypatch):
    tried = []
    def pending(record, request, **_):
        tried.append(request["creative_id"])
        raise openclips_api.Refused("That file is still being measured.")
    monkeypatch.setattr(openclips_api, "preview_cost", pending)
    with pytest.raises(openclips_api.Refused, match="still measuring"):
        openclips_api._check_media_price(data.model("openclips-scribe"), {"seconds": 10}, 42)
    assert tried == [42] * 7
