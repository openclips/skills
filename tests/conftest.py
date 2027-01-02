"""Suite-wide guards: no test reaches a paid service, a real key, a real renderer, or a live
background worker.

Every HTTP socket in the platform goes through `adapters.network.request`. That boundary, raw
sockets, `urllib.request.urlopen`, and DNS resolution are closed here for every test; a test that
needs an answer installs its own fake on top. A forgotten fake therefore fails the test instead of
spending money. The laptop's worker (`adapters.host.Local.spawn`) and both rendering engines
(`adapters.renderer`, `adapters.video_engine`) are sealed too: a test of a paid job or draw
installs its own fake (`tests/corekit.py`).
"""
from __future__ import annotations

import functools
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from adapters import env as adapter_env, host, network, renderer, video_engine  # noqa: E402
from adapters.providers import openclips_api  # noqa: E402
from adapters.research import brand_look  # noqa: E402
from core import agent_tools, data as platform, keep  # noqa: E402


def _closed(*args, **kwargs):
    raise AssertionError("a test reached the network: install a fake for this call")


def _no_worker(*args, **kwargs):
    raise AssertionError("a test started a real worker for a paid job: give the workspace the stage of tests/corekit.py")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(network, "request", _closed)
    monkeypatch.setattr(network.time, "sleep", lambda s: None)
    monkeypatch.setattr(urllib.request, "urlopen", _closed)
    monkeypatch.setattr(socket.socket, "connect", _closed)
    monkeypatch.setattr(socket.socket, "connect_ex", _closed)
    monkeypatch.setattr(socket, "getaddrinfo", _closed)
    monkeypatch.setattr(host.Local, "spawn", _no_worker)


@pytest.fixture(autouse=True)
def _installed_program(monkeypatch):
    """Printed commands begin with the program's name, however this copy is run. The real one is behind `__wrapped__`."""
    monkeypatch.setattr(agent_tools, "program", functools.wraps(agent_tools.program)(lambda: agent_tools.PROGRAM))


@pytest.fixture(autouse=True)
def _list_price_service(request, monkeypatch):
    """The hosted service asks the registry's price for every request, so a test of anything else
    needs no answers about prices. A test of the live prices carries the mark `live_prices` and
    brings its own."""
    if request.node.get_closest_marker("live_prices"):
        return

    def quotes(asks, until):
        costs = [openclips_api.cost(record, wanted) for record, wanted in asks]
        return [{"credits": cost["credits"], "usd": cost["usd"], "basis": "live"} for cost in costs]
    monkeypatch.setattr(openclips_api, "live_quotes", quotes)
    monkeypatch.setattr(openclips_api, "payer", lambda until, before=None: None)
    monkeypatch.setattr(openclips_api, "avatar_training_price", lambda **_: {"credits": 25, "usd": 0.3125, "basis": "live"})
    monkeypatch.setattr(openclips_api, "_check_price", lambda *args: None)


@pytest.fixture(autouse=True)
def _no_library_films(request, monkeypatch):
    """A finished film goes to the Library in a worker of its own. A test of anything else has none;
    a test of that carries the mark `library_films`."""
    if not request.node.get_closest_marker("library_films"):
        monkeypatch.setattr(keep, "save", lambda *_, **__: [])


@pytest.fixture(autouse=True)
def _no_host_file(monkeypatch, tmp_path):
    """No test reads the host's own file of the machine it runs on (`config/host.yaml`, outside
    git): an account's own model id there would change what a request holds. A test that needs
    one writes its own."""
    monkeypatch.setattr(platform, "HOST", tmp_path / "no-host.yaml")
    monkeypatch.delenv(platform.HOST_ENV, raising=False)


@pytest.fixture(autouse=True)
def _no_renderer(monkeypatch):
    """No test starts HyperFrames or EffectCraft on the machine it runs on. Asked for its version,
    HyperFrames answers that it is here so a plan can be checked; a test that draws installs its
    own (`tests/corekit.py`, `Press`, or mocks on `adapters.video_engine`)."""
    def run(args, cwd, timeout=None):
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, stdout=f"{renderer.VERSION}\n", stderr="")
        raise AssertionError("a test started the real renderer: give it the press of tests/corekit.py")
    monkeypatch.setattr(renderer, "run", run)
    monkeypatch.setattr(renderer, "node", lambda: "/fake/bin/npx")
    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: None)


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch):
    """No test opens a page in a browser by accident: a reading then falls back to the text of the page. A test of the reading itself
    brings what was seen, or takes the real one from `__wrapped__` for a small page of its own."""
    def read(url, out, **_):
        raise brand_look.Unread("a test opens no browser")
    monkeypatch.setattr(brand_look, "read", functools.wraps(brand_look.read)(read))


@pytest.fixture(autouse=True)
def _fake_keys(monkeypatch, tmp_path):
    """Every provider key has a fake value, and the developer's own `.env` is never read."""
    monkeypatch.delenv("OPENCLIPS_NO_DOTENV", raising=False)
    names = {k for p in (platform.registry().get("providers") or {}).values() for k in p.get("keys") or ()}
    for name in names:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(adapter_env, "ROOT", tmp_path)
    monkeypatch.setattr(
        adapter_env,
        "_file",
        {name: ("https://api.openclips.test" if name == "OPENCLIPS_API_BASE" else "test-key") for name in names},
    )


@pytest.fixture
def only_keys(monkeypatch, tmp_path):
    """Configure ONLY the supplied provider credentials, clearing every other provider key.

    Use this to test key-aware provider routing and missing-credential refusal paths cleanly.
    """
    names = {k for p in (platform.registry().get("providers") or {}).values() for k in p.get("keys") or ()}

    def _apply(keys: dict[str, str]) -> None:
        for name in names | set(keys):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(adapter_env, "ROOT", tmp_path)
        monkeypatch.setattr(adapter_env, "_file", dict(keys))

    return _apply
