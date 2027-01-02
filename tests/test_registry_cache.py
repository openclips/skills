"""The file may change between calls, including a same-size change on a coarse clock."""
import os

from core import data


def test_registry_reuses_parse_but_never_a_callers_mutable_copy(tmp_path, monkeypatch):
    path = tmp_path / "models.yaml"
    path.write_text("models: {example: {does: [image]}}")
    monkeypatch.setattr(data, "registry_path", lambda: path)
    parse = data.yaml.safe_load
    calls = []

    def count(text):
        calls.append(text)
        return parse(text)

    monkeypatch.setattr(data.yaml, "safe_load", count)
    data._parsed_registry.cache_clear()
    data.registry()["models"]["example"]["does"].append("voice")
    assert data.registry()["models"]["example"]["does"] == ["image"]
    assert len(calls) == 1
    mtime = path.stat().st_mtime_ns
    path.write_text("models: {example: {does: [video]}}")
    os.utime(path, ns=(mtime, mtime))
    assert data.registry()["models"]["example"]["does"] == ["video"]
    assert len(calls) == 2
