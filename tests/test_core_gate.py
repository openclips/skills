"""The rules that keep the core clean, each shown by a planted fault: a step imports no step,
imports go down only, no code of the core opens a socket, no code of the core names a provider,
a model, a style, a format or a sheet, and only the gate of paid jobs sends a paid request. The
real tree passes all of them."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from validate import (V1_FORBIDDEN_DIRS, check_core, check_fonts, check_formats, check_layouts, check_package, check_plan,
                      check_registry, check_secrets, check_sheets, check_shipped_styles, check_sizes, check_style_words,
                      check_v1_ban, check_v1_dirs, check_v1_recipes, check_v1_refs, core_names)

ROOT = Path(__file__).resolve().parent.parent

REGISTRY = """
providers:
  byteplus: {keys: [BYTEPLUS_API_KEY]}
  openai: {keys: [OPENAI_API_KEY]}
tasks:
  sheet.draw: {kind: image, default: seedream-5.0-flash}
models:
  seedream-5.0-flash: {provider: byteplus, does: [image]}
"""
SHEET = "---\nsheet: prop\ntitle: Five views\nshape: \"1:1\"\nidentity: shows {name} as it is\nbound: shows {name} from five sides\nevidence: made up\n---\n" \
        "One sheet of one object: {line}\n"
FORMAT = "---\nformat: wall\nkind: static\ntitle: A wall of panels\npanels: [1, 4]\nwords: {max: 2}\nevidence: made up\n---\nwords\n"
ADAPTER = "def prepare(record, job): ...\ndef cost(record, request, usage=None): ...\n" \
          "def submit(record, request, folder): ...\ndef collect(record, handle, dest): ...\n"
DOCKERFILE = (
    "FROM python:3.12-slim\n"
    "ENV HYPERFRAMES_SKIP_SKILLS=1 \\\n"
    "    EFFECTCRAFT_FONT_DIRS=/app/kit/fonts \\\n"
    "    OPENCLIPS_WORKSPACE=/var/lib/openclips/workspaces\n"
    "RUN rm -rf /var/lib/apt/lists/*\n"
    "COPY kit/ /app/kit/\n"
)
CLEAN = {
    "config/models.yaml": REGISTRY,
    "packs/styles/plain/style.md": "---\nstyle: plain\n---\nwords\n",
    "packs/styles/miniature/style.md": "---\nstyle: miniature\n---\nwords\n",
    "packs/formats/reel.md": "---\nformat: reel\nkind: video\ntitle: A reel\nevidence: made up\n---\nwords\n",
    "packs/formats/how-to.md": "---\nformat: how-to\nkind: video\ntitle: A how-to\nevidence: made up\n---\nwords\n",
    "packs/sheets/prop.md": SHEET,
    "packs/sizes/billboards.yaml": "platform: billboards\nsizes:\n  roadside: {px: [1000, 500]}\n",
    "kit/static/layouts/big-letters.html": "<!--layout {} -->\n",
    "kit/fonts/grotesk-one.yaml": "font: grotesk-one\n",
    "core/jobs.py": "from adapters import providers\ndef run(adapter, record):\n    return adapter.submit(record, {}, None)\n",
    "adapters/providers/__init__.py": "",
    "adapters/providers/byteplus.py": ADAPTER,
    "adapters/providers/openai.py": ADAPTER,
    "core/__init__.py": "",
    "core/tools.yaml": "tools: []\n",
    "core/tools.py": "import importlib\nfrom core import files\n",
    "core/cli.py": "from adapters import host\nfrom core import tools\n",
    "core/mcp.py": "import anyio\nimport mcp_types\nfrom mcp.server.lowlevel import Server\nfrom core import tools\n",
    "core/files.py": "import json\nfrom urllib.parse import quote\nfrom core.workspace import Workspace\n",
    "core/workspace.py": "from pathlib import Path\n",
    "core/steps/__init__.py": "",
    "core/steps/board.py": "from core import files\nEXPLAIN = 'explain the storyline of a reeling openair show'\n"
                           "def start():\n    'A new board takes the plain style, for a reel or a story.'\n",
    "core/steps/plan.py": "from core import files\n",
    "adapters/__init__.py": "",
    "adapters/host.py": "import fcntl\n",
    "adapters/net.py": "import socket\nimport urllib.request\nPROVIDER = 'byteplus'\n",
    "tools/helper.py": "from pathlib import Path\n",
    "tests/test_sample.py": "def test_ok():\n    assert True\n",
    "deploy/cloud-render-worker/Dockerfile": DOCKERFILE,
}


def tree(root: Path, **changed: str) -> Path:
    """A small project with a clean core, and the files that a test plants or replaces."""
    for name, text in {**CLEAN, **{k.replace("__", "/"): v for k, v in changed.items()}}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def plant(root: Path, path: str, text: str) -> list[str]:
    return check_core(tree(root, **{path: text}))


def test_a_clean_core_passes(tmp_path):
    assert check_core(tree(tmp_path)) == []


def test_the_names_come_from_the_data(tmp_path):
    assert core_names(tree(tmp_path)) == {"provider": ["byteplus", "openai"], "model": ["seedream-5.0-flash"],
                                          "style": ["miniature", "plain"], "format": ["how-to", "reel"], "sheet": ["prop"],
                                          "size": ["billboards", "billboards/roadside"], "layout": ["big-letters"],
                                          "font": ["grotesk-one"]}


@pytest.mark.parametrize("line", [
    "from core.steps import plan",
    "from core.steps.plan import check",
    "import core.steps.plan",
    "from . import plan",
    "from .plan import check",
    "import importlib\nplan = importlib.import_module('core.steps.plan')",
])
def test_a_step_that_imports_another_step_fails(tmp_path, line):
    failures = plant(tmp_path, "core/steps/board.py", line + "\n")
    assert len(failures) == 1 and failures[0].startswith("core/steps/board.py:") and "a step imports no step" in failures[0]


@pytest.mark.parametrize("path, line, rule", [
    ("core/files.py", "from core.steps import board", "imports go down only"),
    ("core/workspace.py", "from core import tools", "imports go down only"),
    ("core/steps/board.py", "from core import cli", "imports go down only"),
    ("core/files.py", "from lib import runs", "the core imports nothing of this project but `core` and `adapters`"),
    ("core/steps/board.py", "import runners", "the core imports nothing of this project but `core` and `adapters`"),
    ("adapters/host.py", "from core import files", "an adapter imports nothing of the core"),
])
def test_an_import_that_goes_up_fails(tmp_path, path, line, rule):
    failures = plant(tmp_path, path, line + "\n")
    assert len(failures) == 1 and failures[0].startswith(f"{path}:1:") and rule in failures[0]


@pytest.mark.parametrize("line", [
    "import socket",
    "import urllib.request",
    "from urllib import request",
    "from urllib.request import urlopen",
    "import http.client",
    "from http import client",
    "import requests",
    "import httpx",
    "import ssl",
    "import asyncio",
    "import importlib\nnet = importlib.import_module('socket')",
    "net = __import__('urllib.request')",
    "import anyio",
    "from mcp.client.streamable_http import streamable_http_client",
])
def test_code_of_the_core_that_opens_a_socket_fails(tmp_path, line):
    failures = plant(tmp_path, "core/files.py", line + "\n")
    assert len(failures) == 1 and "only an adapter opens a socket" in failures[0]


@pytest.mark.parametrize("line, kind, name", [
    ("PROVIDER = 'byteplus'", "provider", "byteplus"),
    ("def send(to):\n    return to == 'OpenAI'", "provider", "openai"),
    ("import openai", "provider", "openai"),
    ("def byteplus_request():\n    pass", "provider", "byteplus"),
    ("MODEL = 'seedream-5.0-flash'", "model", "seedream-5.0-flash"),
    ("PROMPT = f'{who} uses seedream-5.0-flash for sheets'", "model", "seedream-5.0-flash"),
    ("START = 'plain'", "style", "plain"),
    ("def start():\n    '''The style of a new board.'''\n    return 'the plain style'", "style", "plain"),
    ("def look(style):\n    return style.miniature", "style", "miniature"),
    ("FORMATS = ['reel']", "format", "reel"),
    ("if kind == 'how-to':\n    pass", "format", "how-to"),
    ("how_to = 1", "format", "how-to"),
    ("KINDS = ['prop']", "sheet", "prop"),
    ("def draw(kind):\n    return kind == 'prop'", "sheet", "prop"),
    ("if platform == 'billboards':\n    pass", "size", "billboards"),
    ("LAYOUT = 'big-letters'", "layout", "big-letters"),
    ("FACE = 'grotesk-one'", "font", "grotesk-one"),
])
def test_code_of_the_core_that_names_a_provider_a_model_a_style_or_a_format_fails(tmp_path, line, kind, name):
    failures = plant(tmp_path, "core/steps/board.py", line + "\n")
    assert failures and all(f"names the {kind} `{name}`" in f for f in failures), failures
    assert failures[0].startswith("core/steps/board.py:")


def test_the_table_of_tools_is_held_to_the_same_names(tmp_path):
    failures = plant(tmp_path, "core/tools.yaml", "tools:\n  - summary: The board starts in the plain style.\n")
    assert failures == ["core/tools.yaml:2: names the style `plain`: a name is data, and the core reads it"]


def test_a_word_that_only_holds_a_name_is_no_name(tmp_path):
    assert plant(tmp_path, "core/files.py", "WHY = 'explain the reels and the plainest storyboard'\n") == []


def test_a_docstring_is_prose_and_may_say_a_word_that_is_also_a_name(tmp_path):
    prose = '"Pictures on a plain ground."\nclass Sheet:\n    "One plain picture."\n    def draw(self):\n        "As a reel shows it."\n'
    assert plant(tmp_path, "core/files.py", prose) == []
    assert plant(tmp_path, "core/files.py", prose + "        return 'plain'\n") != []


@pytest.mark.parametrize("path, line", [
    ("core/steps/board.py", "def draw(adapter, record):\n    return adapter.submit(record, {}, None)"),
    ("core/status.py", "from adapters import providers\nhandle = providers.easel.submit({}, {}, None)"),
    ("core/cli.py", "import importlib\nimportlib.import_module('adapters.providers.x').submit({}, {}, None)"),
])
def test_a_paid_request_that_is_sent_outside_the_gate_of_paid_jobs_fails(tmp_path, path, line):
    failures = plant(tmp_path, path, line + "\n")
    assert len(failures) == 1 and failures[0].startswith(f"{path}:") and "only the gate of paid jobs sends a paid request" in failures[0]


def test_the_mcp_library_is_for_the_one_file_that_serves_over_stdio(tmp_path):
    assert check_core(tree(tmp_path)) == [], "core/mcp.py of the clean tree imports it"
    assert "only an adapter opens a socket" in plant(tmp_path, "core/cli.py", "from mcp import Client\n")[0]


def test_a_file_of_the_core_that_does_not_parse_fails(tmp_path):
    assert "does not parse" in plant(tmp_path, "core/files.py", "def broken(:\n")[0]


def test_the_real_tree_passes():
    assert check_core(ROOT) == []
    names = core_names(ROOT)
    assert "plain" in names["style"] and "social-post" in names["format"] and names["provider"] and names["model"] and names["sheet"]


@pytest.mark.parametrize("path, line, says", [
    ("core/steps/plan.py", "from core.steps import board", "a step imports no step"),
    ("core/steps/board.py", "PROVIDER = 'byteplus'", "names the provider `byteplus`"),
    ("core/steps/board.py", "MODEL = 'seedream-5.0-flash'", "names the model `seedream-5.0-flash`"),
    ("core/steps/board.py", "START = 'plain'", "names the style `plain`"),
    ("core/status.py", "FORMAT = 'social-post'", "names the format `social-post`"),
    ("core/files.py", "import socket", "only an adapter opens a socket"),
    ("core/steps/board.py", "KIND = 'prop'", "names the sheet `prop`"),
    ("core/steps/board.py", "def again(adapter, job):\n    return adapter.submit({}, job, None)", "only the gate of paid jobs sends a paid request"),
])
def test_the_real_core_with_one_planted_fault_fails(real_core, path, line, says):
    failures = planted(real_core, path, line)

    assert len(failures) == 1 and failures[0].startswith(path + ":") and says in failures[0]


@pytest.fixture(scope="module")
def real_core(tmp_path_factory) -> Path:
    """One copy of the real core and of the data that its rules read. It passes the gate as it is."""
    root = tmp_path_factory.mktemp("real-core")
    for folder in ("core", "adapters", "config", "packs", "kit"):
        shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    assert check_core(root) == [], "the copy passes before any plant"
    return root


def planted(real_core: Path, path: str, text: str) -> list[str]:
    """What the gate says of the copy of the real core with one text added to one of its files. The file is put back."""
    file = real_core / path
    before = file.read_text() if file.exists() else None
    file.write_text((before or "") + "\n" + text + "\n")
    try:
        return check_core(real_core)
    finally:
        file.write_text(before) if before is not None else file.unlink()


# What the gate says of each rule: the start of its failure.
A_STEP, GOES_UP, A_SOCKET = "a step imports no step", "imports go down only", "only an adapter opens a socket"
A_CHILD, NOT_READ, A_PAYMENT = "only an adapter starts a child process", "the gate reads every import", "only the gate of paid jobs sends a paid request"


@pytest.mark.parametrize("path, text, says", [
    # a step that is reached through an import of the steps' package
    ("core/steps/plan.py", "from core import steps\ndef other(ws, a):\n    return steps.board.show(ws, a)", A_STEP),
    ("core/steps/plan.py", "import core.steps\ndef other(ws, a):\n    return core.steps.board.show(ws, a)", A_STEP),
    ("core/steps/plan.py", "from core import steps as verbs", A_STEP),
    ("core/steps/plan.py", "import core\ndef other(ws, a):\n    return core.steps.board.show(ws, a)", A_STEP),
    ("core/files.py", "import core\ndef other(ws, a):\n    return core.steps.board.show(ws, a)", GOES_UP),
    ("core/files.py", "from core import steps", GOES_UP),
    # a socket that is opened through the standard library's own modules for addresses
    ("core/files.py", "import urllib\ndef get(address):\n    return urllib.request.urlopen(address)", A_SOCKET),
    ("core/files.py", "import urllib.parse\ndef get(address):\n    return urllib.request.urlopen(address)", A_SOCKET),
    ("core/files.py", "import urllib.parse as addresses\nimport urllib as web\ndef get(address):\n    return web.request.urlopen(address)", A_SOCKET),
    ("core/files.py", "import _socket", A_SOCKET),
    # a child process
    ("core/files.py", "import subprocess\ndef get(address):\n    return subprocess.run(['curl', address])", A_CHILD),
    ("core/files.py", "from subprocess import Popen", A_CHILD),
    ("core/files.py", "import os\ndef get(address):\n    return os.system('curl ' + address)", A_CHILD),
    ("core/files.py", "from os import popen", A_CHILD),
    ("core/files.py", "import os as machine\ndef get(address):\n    return machine.execvp('curl', ['curl', address])", A_CHILD),
    ("core/files.py", "from multiprocessing.connection import Client", A_CHILD),
    ("core/files.py", "import posix\ndef get(address):\n    return posix.system('curl ' + address)", A_CHILD),
    ("core/steps/board.py", "import importlib\nrun = importlib.import_module('subprocess').run", A_CHILD),
    # an import by a name that is given as a string
    ("core/files.py", "from importlib import import_module as im\nnet = im('socket')", A_SOCKET),
    ("core/steps/plan.py", "from importlib import import_module as im\nother = im('core.steps.board')", A_STEP),
    ("core/files.py", "import sys\ndef other():\n    return sys.modules['core.steps.board']", NOT_READ),
    ("core/files.py", "import importlib\nload = importlib.import_module\nnet = load('socket')", NOT_READ),
    ("core/files.py", "import importlib\nnet = importlib.import_module('soc' + 'ket')", NOT_READ),
    ("core/files.py", "def other(name):\n    return __import__(name)", NOT_READ),
    ("core/steps/plan.py", "import importlib\nother = importlib.import_module('.board', 'core.steps')", NOT_READ),
    ("core/steps/plan.py", "other = __import__('board', globals(), locals(), [], 1)", NOT_READ),
    ("adapters/host.py", "import importlib\njobs = importlib.import_module('co' + 're.jobs')", NOT_READ),
    ("adapters/host.py", "def jobs():\n    return sys.modules['core.jobs']", NOT_READ),
    # an adapter's paying function that is called by another name
    ("core/steps/board.py", "def again(adapter, job):\n    send = adapter.submit\n    return send({}, job, None)", A_PAYMENT),
    ("core/steps/board.py", "def again(adapter, job):\n    return getattr(adapter, 'submit')({}, job, None)", A_PAYMENT),
    ("core/steps/board.py", "import operator\nsend = operator.methodcaller('submit', {}, {}, None)", A_PAYMENT),
    ("core/status.py", "from adapters.providers.shop import submit as send", A_PAYMENT),
])
def test_a_rule_that_is_broken_in_a_roundabout_way_fails_its_own_check_and_no_other(real_core, path, text, says):
    failures = planted(real_core, path, text)

    assert failures and all(f.startswith(path + ":") and says in f for f in failures), failures
    assert len({f.split(": ", 1)[1] for f in failures}) == 1, "one rule, and no other"


@pytest.mark.parametrize("path, text", [
    ("core/steps/board.py", "START = 'pla' + 'in'"),                       # a name of the data that is built from two strings
    ("core/steps/board.py", "START = b'plain'.decode()"),                  # ... or from bytes
    ("core/steps/board.py", "LAST = 'flash'\nMODEL = f'seedream-5.0-{LAST}'"),   # ... or from the parts of an f-string
    ("core/steps/board.py", "# the plain style, drawn by seedream-5.0-flash"),   # a comment is not code
    ("core/steps/board.py", "def again(adapter, job):\n    return getattr(adapter, 'sub' + 'mit')({}, job, None)"),
    ("core/data.py", "def other():\n    return importlib.import_module('soc' + 'ket')"),   # a built name, in a file that loads by name
    ("core/files.py", "import pycurl"),                                    # a client library that the list does not hold
    ("core/files.py", "import urllib.parse\nweb = urllib\ndef get(address):\n    return web.request.urlopen(address)"),   # a value that is passed on
    ("core/files.py", "from os import *\ndef get(address):\n    return system('curl ' + address)"),   # a star import
    ("core/files.py", "def other(text):\n    return " + "ev" + "al(text)"),  # code that is made while the program runs
])
def test_the_forms_that_the_gate_cannot_see_pass_it_and_the_readme_says_so(real_core, path, text):
    """The gate reads the code and does not run it. These faults pass it today, and
    `core/README.md` names each kind under "What the gate cannot see". When the gate learns to
    see one, this test fails: take the form out of this list and out of the README."""
    assert planted(real_core, path, text) == []
    assert "What the gate cannot see" in (ROOT / "core" / "README.md").read_text()


def test_a_step_that_is_a_package_may_use_its_own_files(tmp_path):
    tree(tmp_path)
    (tmp_path / "core" / "steps" / "board.py").unlink()
    for name, text in (("__init__.py", "import core.steps.board.lines\ndef show():\n    return core.steps.board.lines.of()\n"),
                       ("lines.py", "from core import files\ndef of():\n    return files\n")):
        (tmp_path / "core" / "steps" / "board" / name).parent.mkdir(exist_ok=True)
        (tmp_path / "core" / "steps" / "board" / name).write_text(text)

    assert check_core(tmp_path) == []
    (tmp_path / "core" / "steps" / "plan.py").write_text("import core\ndef other():\n    return core.steps.board.lines.of()\n")
    assert [f.split(": ", 1)[1] for f in check_core(tmp_path)] == ["a step imports no step: steps meet at the files of the workspace"]


def test_an_adapter_may_open_a_socket_and_start_a_child_process(real_core):
    text = "import subprocess\nimport urllib.request\nimport os\ndef get(address):\n    return os.system(address), urllib.request.urlopen(address)"
    assert planted(real_core, "adapters/network.py", text) == []


@pytest.mark.parametrize("where, line, found", [
    ("docs/architecture.md", "The transcripts lie in `/Users/someone/www/runs/paid/10/`.", "/Users/someone"),
    ("docs/models.md", "| The backend | `/home/builder/backend` | weeks old |", "/home/builder"),
    ("README.md", "Build it on /Volumes/Fast-Disk/tmp first.", "/Volumes/Fast-Disk"),
    ("core/README.md", "Open C:\\Users\\someone\\ws\\boards in a browser.", "C:\\Users\\someone"),
    ("core/README.md", "Open c:\\users\\someone\\ws in a browser.", "c:\\users\\someone"),
    ("CLAUDE.md", "- [x] Seen at /Users/someone/ws.", "/Users/someone"),
])
def test_a_document_of_the_plan_that_holds_a_path_of_one_computer_fails(tmp_path, where, line, found):
    clean = "The transcripts lie outside the repository, in `~/openclips/ws` or in `<workspace>/boards/`, at " \
            "https://example.org/Users/me/, and the app's route is `/home/feed`."
    for name in {"docs/architecture.md", "core/README.md", where}:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(clean + "\n")
    assert check_plan(tmp_path) == []
    (tmp_path / where).write_text(clean + "\n" + line + "\n")

    assert check_plan(tmp_path) == [f"{where}:2: holds a path of one computer (`{found}`): say what the file is and where it is kept"]


def test_a_path_of_one_computer_outside_the_plan_is_not_this_checks_business(tmp_path):
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "notes.md").write_text("Rendered at /Users/someone/renders.\n")

    assert check_plan(tmp_path) == []


def test_one_shipped_style_is_the_start_of_a_new_board(tmp_path):
    def style(name: str, head: str) -> None:
        path = tmp_path / "packs" / "styles" / name / "style.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nstyle: {name}\ntitle: A look\nevidence: made up\n{head}---\nwords\n")
    style("felt", "start: true\n")
    assert check_shipped_styles(tmp_path) == []
    style("wool", "start: true\n")
    assert "one style has `start: true`" in check_shipped_styles(tmp_path)[0]
    style("wool", "")
    style("felt", "")
    assert "found 0" in check_shipped_styles(tmp_path)[0]
    assert check_shipped_styles(ROOT) == []


@pytest.mark.parametrize("words, says", [
    ("## Drawn\nCut from felt.\n\n## Finish\nSoft light.\n", "Colours: a style has the part `Colours`"),
    ("## Drawn\nCut from felt.\n\n## Colours\n\n## Finish\nSoft light.\n", "Colours: the part `Colours` holds words"),
    ("## Drawn\nCut from felt, --ar 1:1\n\n## Colours\nRed.\n\n## Finish\nSoft light.\n", "Drawn: the words of a style hold no a flag"),
])
def test_a_shipped_style_whose_words_fail_the_check_of_a_style_fails(tmp_path, words, says):
    shutil.copytree(ROOT / "packs" / "guides", tmp_path / "packs" / "guides")
    path = tmp_path / "packs" / "styles" / "felt" / "style.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nstyle: felt\ntitle: Felt\nevidence: made up\nstart: true\n---\n## Drawn\nCut from felt.\n\n"
                    "## Colours\nRed.\n\n## Finish\nSoft light.\n")
    assert check_style_words(tmp_path) == [], "a shipped style may leave out `Avoid`"

    path.write_text(path.read_text().split("---\n## ")[0] + "---\n" + words)

    failures = check_style_words(tmp_path)
    assert len(failures) == 1 and failures[0].startswith("packs/styles/felt/style.md: " + says.split(":")[0]) and says in failures[0]


def test_a_guide_of_the_style_round_that_is_not_whole_fails(tmp_path):
    shutil.copytree(ROOT / "packs" / "guides", tmp_path / "packs" / "guides")
    guide = tmp_path / "packs" / "guides" / "style.md"
    guide.write_text(guide.read_text().replace("bind: 3\n", "").replace("Avoid: 25", "Mood: 25"))

    assert check_style_words(tmp_path) == ["packs/guides/style.md: no `bind`", "packs/guides/style.md: `limits` has no `Avoid`"]
    assert check_style_words(ROOT) == []


# --- the data that the gate of paid jobs stands on --------------------------------------------

@pytest.mark.parametrize("text, says", [
    (SHEET.replace("sheet: prop", "sheet: mug"), "sheet 'mug' != file name"),
    (SHEET.replace("evidence: made up\n", ""), "no `evidence`"),
    (SHEET.replace("shape: \"1:1\"\n", ""), "no `shape`"),
    (SHEET.replace("bound: shows {name} from five sides\n", ""), "no `bound`"),
    (SHEET.replace(" {line}", ""), "the slot {line} once"),
    (SHEET + "Again: {line}\n", "the slot {line} once"),
    ("One sheet of one object: {line}\n", "no head"),
    (SHEET.replace("identity: shows {name} as it is\n", ""), "`identity` says what an identity picture"),
    (SHEET.replace("identity: shows {name} as it is", "identity: shows it as it is"), "with {name}"),
    (SHEET.replace("evidence:", "people: maybe\nevidence:"), "`people` is true or false"),
    (SHEET.replace("evidence:", "study: always\nevidence:"), "`study` is one of first"),
])
def test_a_sheet_layout_that_is_not_complete_fails(tmp_path, text, says):
    assert check_sheets(tree(tmp_path)) == []
    failures = check_sheets(tree(tmp_path, **{"packs/sheets/prop.md": text}))
    assert len(failures) == 1 and failures[0].startswith("packs/sheets/prop.md:") and says in failures[0]


@pytest.mark.parametrize("change, prefix, says", [
    (("does: [image]", "does: [video]"), "config/models.yaml: tasks.sheet.draw:", "is a model whose `does` holds `image`"),
    ((", does: [image]", ""), "config/models.yaml: models.seedream-5.0-flash:", "no non-empty `does` list"),
    (("does: [image]", "does: []"), "config/models.yaml: models.seedream-5.0-flash:", "no non-empty `does` list"),
    (("sheet.draw: {kind: image, default: seedream-5.0-flash}", "sheet.draw: {kind: image, default: seedream-9}"),
     "config/models.yaml: tasks.sheet.draw:", "is a model whose `does` holds `image`"),
    (("sheet.draw: {kind: image, default: seedream-5.0-flash}", "sheet.draw: {default: seedream-5.0-flash}"),
     "config/models.yaml: tasks.sheet.draw:", "no `kind`"),
    (("seedream-5.0-flash: {provider: byteplus", "seedream-5.0-flash: {provider: ghost"),
     "config/models.yaml: models.seedream-5.0-flash:", "the provider `ghost` has no adapter"),
    (("openai: {keys: [OPENAI_API_KEY]}", "openai: {keys: [OPENAI_API_KEY]}\n  missing_prov: {keys: [MISSING_KEY]}"),
     "config/models.yaml: providers.missing_prov:", "the provider `missing_prov` has no adapter"),
    (("providers:", "languages:\n  en: {voice: default}\nproviders:"),
     "config/models.yaml:", "forbidden legacy `languages` section"),
])
def test_a_task_of_the_core_without_a_model_that_can_do_it_behind_an_adapter_fails(tmp_path, change, prefix, says):
    assert check_registry(tree(tmp_path)) == []
    failures = check_registry(tree(tmp_path, **{"config/models.yaml": REGISTRY.replace(*change)}))
    assert any(f.startswith(prefix) and says in f for f in failures), failures


def test_an_adapter_that_lacks_one_of_its_four_functions_fails(tmp_path):
    failures = check_registry(tree(tmp_path, **{"adapters/providers/byteplus.py": ADAPTER.replace("def collect", "def fetch")}))
    assert failures == ["config/models.yaml: providers.byteplus: adapters/providers/byteplus.py has no `collect`"]


def test_the_real_sheets_and_the_real_registry_pass():
    assert check_sheets(ROOT) == [] and check_registry(ROOT) == []


@pytest.mark.parametrize("text, says", [
    (FORMAT.replace("format: wall", "format: fence"), "format 'fence' != file name"),
    (FORMAT.replace("kind: static", "kind: mural"), "`kind` is one of video, static"),
    (FORMAT.replace("evidence: made up\n", ""), "no `evidence`"),
    (FORMAT.replace("title: A wall of panels\n", ""), "no `title`"),
    (FORMAT.replace("---\nwords\n", "---\n"), "no `body`"),
    (FORMAT.replace("panels: [1, 4]", "panels: 4"), "`panels` is the fewest and the most panels"),
    (FORMAT.replace("panels: [1, 4]", "panels: [4, 1]"), "`panels` is the fewest and the most panels"),
    (FORMAT.replace("words: {max: 2}", "words: none"), "`words` holds `max`"),
    (FORMAT.replace("words: {max: 2}", "videos: [2, 1]"), "`videos` is the fewest and the most clips"),
    (FORMAT.replace("evidence: made up\n", "evidence: made up\nrecipe:\n  steps: [run]\n"), "forbidden legacy `recipe` block"),
])
def test_a_format_of_the_platform_that_is_not_complete_fails(tmp_path, text, says):
    assert check_formats(tree(tmp_path, **{"packs/formats/wall.md": FORMAT})) == []
    failures = check_formats(tree(tmp_path, **{"packs/formats/wall.md": text}))
    assert len(failures) == 1 and failures[0].startswith("packs/formats/wall.md:") and says in failures[0]


def test_a_format_without_kind_or_head_fails(tmp_path):
    missing_kind = check_formats(tree(tmp_path, **{"packs/formats/wall.md": "---\nformat: wall\ntitle: Wall\nevidence: x\n---\nwords\n"}))
    assert len(missing_kind) == 1 and "no `kind`" in missing_kind[0]
    empty_kind = check_formats(tree(tmp_path, **{"packs/formats/wall.md": "---\nformat: wall\nkind:\ntitle: Wall\nevidence: x\n---\nwords\n"}))
    assert len(empty_kind) == 1 and "no `kind`" in empty_kind[0]
    recipe_only = check_formats(tree(tmp_path, **{"packs/formats/wall.md": "---\nformat: wall\ntitle: Wall\nrecipe: {run: old}\nevidence: x\n---\nwords\n"}))
    assert any("forbidden legacy `recipe` block" in f for f in recipe_only) and any("no `kind`" in f for f in recipe_only)
    no_head = check_formats(tree(tmp_path, **{"packs/formats/wall.md": "just plain text\n"}))
    assert len(no_head) == 1 and "no head" in no_head[0]


def test_the_real_formats_pass_and_every_format_declares_kind():
    from core import data
    assert check_formats(ROOT) == [] and data.formats()
    on_disk = sorted(p.stem for p in (ROOT / "packs" / "formats").glob("*.md"))
    assert data.formats() == on_disk


# --- the package ------------------------------------------------------------------------------

PYPROJECT = """
[project]
name = "{name}"
requires-python = "{requires}"
classifiers = [{classifiers}]

[tool.setuptools]
packages = [{packages}]
"""
BOTH = '"Programming Language :: Python :: 3.12", "Programming Language :: Python :: 3.13"'


def package(root: Path, name="openclips-core", requires=">=3.12", classifiers=BOTH, packages='"core", "core.steps", "adapters"'):
    (root / "pyproject.toml").write_text(PYPROJECT.format(name=name, requires=requires, classifiers=classifiers, packages=packages))
    return check_package(root)


def test_a_package_that_states_both_versions_and_is_not_named_app_passes(tmp_path):
    assert package(tmp_path) == []


@pytest.mark.parametrize("change, says", [
    ({"name": "app"}, "is not named `app`"),
    ({"packages": '"app", "adapters"'}, "is not named `app`"),
    ({"packages": '"core", "app.steps"'}, "is not named `app`"),
    ({"classifiers": '"Programming Language :: Python :: 3.12"'}, "states that it supports Python 3.13"),
    ({"classifiers": '"Programming Language :: Python :: 3.13"'}, "states that it supports Python 3.12"),
    ({"requires": ">=3.13"}, "states that it supports Python 3.12"),
    ({"requires": ">=3.12,<3.13"}, "states that it supports Python 3.13"),
])
def test_a_package_that_drops_a_version_or_takes_the_name_app_fails(tmp_path, change, says):
    failures = package(tmp_path, **change)
    assert len(failures) == 1 and says in failures[0]


def test_a_project_with_no_package_file_fails(tmp_path):
    assert "pyproject.toml" in check_package(tmp_path)[0]


def test_the_real_package_passes():
    assert check_package(ROOT) == []


# --- hard static v1-ban regression gate (ADR-0009) -----------------------------------------------

def test_clean_tree_and_real_repo_pass_v1_ban(tmp_path):
    assert check_v1_ban(tree(tmp_path)) == []
    assert check_v1_ban(ROOT) == []
    assert (ROOT / "deploy" / "cloud-render-worker" / "Dockerfile").is_file()


@pytest.mark.parametrize("rel", [
    "lib",
    "runners",
    "skills",
    "library",
    "assets",
    "packs/looks",
    "packs/edits",
    "packs/industries",
    "docs/platform",
])
def test_every_forbidden_v1_directory_fails(tmp_path, rel):
    assert rel in V1_FORBIDDEN_DIRS
    root = tree(tmp_path)
    (root / rel).mkdir(parents=True, exist_ok=True)
    failures = check_v1_dirs(root)
    assert len(failures) == 1 and failures[0].startswith(f"{rel}:") and "forbidden legacy v1 path" in failures[0]
    assert check_v1_ban(root) == failures


@pytest.mark.parametrize("rel", [
    "core/recipes.py",
    "adapters/providers/recipe.py",
    "core/recipe_bridge.py",
    "adapters/recipe_runner.py",
])
def test_planted_recipe_bridge_module_fails(tmp_path, rel):
    root = tree(tmp_path, **{rel: "def run():\n    return None\n"})
    failures = check_v1_recipes(root)
    assert len(failures) == 1 and failures[0].startswith(f"{rel}:") and "forbidden legacy recipe bridge module" in failures[0]
    assert check_v1_ban(root) == failures


@pytest.mark.parametrize("rel", [
    "core/foo.py",
    "adapters/bar.py",
    "tools/baz.py",
    "tests/test_something.py",
    "tools/validate.py",
    "tests/test_core_gate.py",
])
@pytest.mark.parametrize("stmt, mod", [
    ("import lib", "lib"),
    ("from lib import net", "lib"),
    ("from lib.net import fetch", "lib.net"),
    ("import runners", "runners"),
    ("from runners import director", "runners"),
    ("import skills", "skills"),
    ("from skills.video_editor import kit", "skills.video_editor"),
    ("import importlib\nimportlib.import_module('lib.net')", "lib.net"),
])
def test_planted_v1_import_fails_across_all_python_trees(tmp_path, rel, stmt, mod):
    root = tree(tmp_path, **{rel: stmt + "\n"})
    failures = check_v1_refs(root)
    assert len(failures) == 1 and failures[0].startswith(f"{rel}:") and f"forbidden legacy v1 import `{mod}`" in failures[0]
    assert check_v1_ban(root) == failures


@pytest.mark.parametrize("rel", [
    "core/foo.py",
    "adapters/bar.py",
    "tools/baz.py",
    "tests/test_something.py",
])
@pytest.mark.parametrize("line, token", [
    ("SCRIPT = 'runners/video-director.py'", "runners/"),
    ("FONTS = 'skills/video-editor/kit/fonts'", "skills/video-editor"),
    ("GUIDE = 'skills/video-director/SKILL.md'", "skills/video-director"),
    ("FLAG = 'OPENCLIPS_RECIPES'", "OPENCLIPS_RECIPES"),
])
def test_planted_v1_path_or_recipe_reference_fails_across_python_trees(tmp_path, rel, line, token):
    root = tree(tmp_path, **{rel: line + "\n"})
    failures = check_v1_refs(root)
    assert len(failures) == 1 and failures[0].startswith(f"{rel}:") and f"forbidden legacy v1 reference `{token}`" in failures[0]
    assert check_v1_ban(root) == failures


@pytest.mark.parametrize("dockerfile_text, says", [
    (DOCKERFILE + "RUN ls /app/skills/video-editor/kit/fonts\n", "forbidden legacy v1 reference `skills/video-editor`"),
    (DOCKERFILE + "RUN ls /app/skills/video-director/prompt.md\n", "forbidden legacy v1 reference `skills/video-director`"),
    (DOCKERFILE + "COPY skills/ /app/skills/\n", "forbidden legacy v1 reference `skills/`"),
    (DOCKERFILE + "COPY lib/ /app/lib/\n", "forbidden legacy v1 reference `lib/`"),
    (DOCKERFILE + "RUN python runners/video-director.py\n", "forbidden legacy v1 reference `runners/`"),
    (DOCKERFILE + "ENV OPENCLIPS_RECIPES=1\n", "forbidden legacy v1 reference `OPENCLIPS_RECIPES`"),
    ("FROM python:3.12-slim\n# EFFECTCRAFT_FONT_DIRS=/app/kit/fonts\nCOPY kit/ /app/kit/\n",
     "missing `EFFECTCRAFT_FONT_DIRS=/app/kit/fonts`"),
])
def test_cloud_render_worker_dockerfile_v1_ban_and_font_env(tmp_path, dockerfile_text, says):
    root = tree(tmp_path, **{"deploy/cloud-render-worker/Dockerfile": dockerfile_text})
    failures = check_v1_refs(root)
    assert any(f.startswith("deploy/cloud-render-worker/Dockerfile") and says in f for f in failures), failures
    assert check_v1_ban(root) == failures


def test_all_static_gate_checks_pass_on_real_repo():
    assert check_secrets(ROOT) == []
    assert check_v1_ban(ROOT) == []
    assert check_shipped_styles(ROOT) == []
    assert check_style_words(ROOT) == []
    assert check_sheets(ROOT) == []
    assert check_formats(ROOT) == []
    assert check_registry(ROOT) == []
    assert check_sizes(ROOT) == []
    assert check_fonts(ROOT) == []
    assert check_layouts(ROOT) == []
    assert check_core(ROOT) == []
    assert check_package(ROOT) == []
    assert check_plan(ROOT) == []
