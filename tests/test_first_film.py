"""First-use motion example through the ordinary nine-tool contract."""
import io
import wave

import pytest

from core import files, tools
from examples import first_film
from tests import corekit


def test_free_example_checks_a_complete_scene_in_an_isolated_account(tmp_path, only_keys):
    only_keys({})
    workspace = corekit.stage(tmp_path / "empty")
    report = first_film.render_sample(workspace, check_only=True)
    assert report["mode"] == "local" and report["estimate_usd"] == 0 and report["uploads"] == []
    scoped = workspace.for_account(report["account"])
    assert not files.run_ids(scoped) and not workspace.host.waiting
    assert 'data-composition-id="grind"' in scoped.read_text(scoped.path("scenes", "grind.html"))
    for stem in ("ringer", "crunch"):
        with wave.open(io.BytesIO(scoped.path("scenes", stem + ".wav").read_bytes())) as wav:
            assert wav.getnchannels() == 1 and wav.getframerate() == 48000
            assert wav.getnframes() > 0
    with pytest.raises(ValueError, match="empty Workspace"):
        first_film.render_sample(workspace, check_only=True)


def test_free_example_stops_on_nonempty_estimate_before_run_creation(tmp_path, only_keys, monkeypatch):
    only_keys({})
    workspace = corekit.stage(tmp_path / "fresh")
    original = tools.call
    seen = []

    def unexpected_upload(ws, tool, args):
        seen.append(tool)
        result = original(ws, tool, args)
        if tool == "plan" and args["action"] == "check":
            result["estimate"]["leaves"] = [{"file": "would-upload.wav"}]
        return result

    monkeypatch.setattr(tools, "call", unexpected_upload)
    with pytest.raises(RuntimeError, match="no paid items or uploads"):
        first_film.render_sample(workspace)
    assert seen == ["context", "account", "style", "plan", "plan"]
    assert not workspace.host.waiting
