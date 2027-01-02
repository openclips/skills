#!/usr/bin/env python3
"""The gate: no secret is tracked, no legacy v1 directory, recipe bridge, import or path reference
exists, every shipped Style Pack, Starter Film, guide, sheet, Format, size record, font record and static Layout
is complete, and the platform core keeps its rules: a step imports no step, imports go down only,
only an adapter opens a socket or starts a child process, every import can be read, no code of the
core names a provider, a model, a style, a format or a sheet, and only the gate of paid jobs names
the function that sends a paid request. Every task in the model registry declares a `kind` backed
by a model whose `does` holds it and a provider adapter, every Format declares `kind` with no
`recipe` block and rules that the plan check can read, and no canonical document holds a path of
one computer. The gate reads the code and never runs it: `core/README.md` says what it cannot see.

    .venv/bin/python tools/validate.py
"""
from __future__ import annotations

import ast
import functools
import hashlib
import json
import math
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import yaml
from fontTools.ttLib import TTFont
from packaging.specifiers import SpecifierSet

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import data as core_data, films as core_films, prompt as core_prompt, style as core_style  # noqa: E402

SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bark-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAKLT[A-Za-z0-9+/=]{16,}"),
)


def _style_head(path: Path, where: str) -> tuple[dict, list[str]]:
    """A style's settings, and what its head lacks: it names its folder, says what it is and
    where it comes from, and has a description."""
    try:
        style = core_data.parse(path)
    except (OSError, AttributeError, TypeError, yaml.YAMLError):
        return {}, [f"{where}: no style.md with a head between two --- lines"]
    failures = [f"{where}/style.md: style '{style.get('style')}' != folder name"] if style.get("style") != path.parent.name else []
    return style, failures + [f"{where}/style.md: no `{k}`" for k in ("title", "evidence", "body") if not style.get(k)]


def check_secrets(root: Path) -> list[str]:
    tracked = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    failures = []
    for rel in tracked.splitlines():
        try:
            text = (root / rel).read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if any(p.search(text) for p in SECRET_PATTERNS):
            failures.append(f"{rel}: looks like it contains an API key")
    return failures


# --- hard v1-ban regression gate (ADR-0009) ------------------------------------------------------
V1_FORBIDDEN_DIRS = (
    "lib",
    "runners",
    "skills",
    "library",
    "assets",
    "packs/looks",
    "packs/edits",
    "packs/industries",
    "docs/platform",
)
V1_FORBIDDEN_FILES = (
    "core/recipes.py",
    "adapters/providers/recipe.py",
)
V1_FORBIDDEN_IMPORTS = ("lib", "runners", "skills")
V1_PYTHON_DIRS = ("core", "adapters", "tools", "tests")
_LEGACY_SKILLS_DIR = "skills"
V1_FORBIDDEN_TOKENS = (
    f"{_LEGACY_SKILLS_DIR}/video-editor",
    f"{_LEGACY_SKILLS_DIR}/video-director",
    "runners/",
    "OPENCLIPS_RECIPES",
)
# The gate and its fault-injection suite define and plant forbidden tokens as test fixtures;
# they are still checked by the AST import scan (zero actual legacy imports allowed anywhere).
V1_TOKEN_EXEMPT = frozenset({"tools/validate.py", "tests/test_core_gate.py"})
DOCKERFILE_REL = "deploy/cloud-render-worker/Dockerfile"
DOCKERFILE_REQUIRED_FONT_ENV = "EFFECTCRAFT_FONT_DIRS=/app/kit/fonts"
_DOCKERFILE_REQUIRED_FONT_RE = re.compile(r"(?:^|\s)EFFECTCRAFT_FONT_DIRS=/app/kit/fonts(?:\s|\\|$)")
_DOCKERFILE_LIB_RE = re.compile(r"(?:^|[\s\"'=]|\./|/app/)lib/")
_DOCKERFILE_SKILLS_RE = re.compile(rf"(?:^|[\s\"'=]|\./|/app/){_LEGACY_SKILLS_DIR}/")


def check_v1_dirs(root: Path) -> list[str]:
    """Fail immediately if any retired v1 directory or path exists under `root`."""
    return [
        f"{rel}: forbidden legacy v1 path: remove it (v2-only platform, ADR-0009)"
        for rel in V1_FORBIDDEN_DIRS
        if (root / rel).exists() or (root / rel).is_symlink()
    ]


def check_v1_recipes(root: Path) -> list[str]:
    """Fail immediately if any subprocess recipe bridge module exists in `core/` or `adapters/`."""
    found: list[str] = []
    seen: set[str] = set()
    for rel in V1_FORBIDDEN_FILES:
        path = root / rel
        if path.exists() or path.is_symlink():
            seen.add(rel)
            found.append(f"{rel}: forbidden legacy recipe bridge module: v2 executes via the 9-tool core, not recipes")
    for folder in ("core", "adapters"):
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*recipe*.py")):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel or rel in seen:
                continue
            seen.add(rel)
            found.append(f"{rel}: forbidden legacy recipe bridge module: v2 executes via the 9-tool core, not recipes")
    return found


def check_v1_refs(root: Path) -> list[str]:
    """Scan all Python files in `core/`, `adapters/`, `tools/`, `tests/` and the cloud render
    worker Dockerfile for retired v1 imports, paths, or recipe references."""
    failures: list[str] = []
    for folder in V1_PYTHON_DIRS:
        base = root / folder
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if "__pycache__" in rel or not path.is_file():
                continue
            text = path.read_text()
            try:
                tree = ast.parse(text)
            except SyntaxError as e:
                failures.append(f"{rel}:{e.lineno}: does not parse, so v1 import rules cannot be checked")
            else:
                bad_imports: set[tuple[int, str]] = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            if _within(alias.name, V1_FORBIDDEN_IMPORTS):
                                bad_imports.add((node.lineno, alias.name))
                    elif isinstance(node, ast.ImportFrom):
                        if node.level == 0 and node.module and _within(node.module, V1_FORBIDDEN_IMPORTS):
                            bad_imports.add((node.lineno, node.module))
                    elif isinstance(node, ast.Call):
                        callee = getattr(node.func, "id", getattr(node.func, "attr", ""))
                        if callee in LOADER_ATTRS and len(node.args) == 1 and not node.keywords \
                                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) \
                                and _within(node.args[0].value, V1_FORBIDDEN_IMPORTS):
                            bad_imports.add((node.lineno, node.args[0].value))
                for lineno, name in sorted(bad_imports):
                    failures.append(f"{rel}:{lineno}: forbidden legacy v1 import `{name}`")
            if rel not in V1_TOKEN_EXEMPT:
                for lineno, line in enumerate(text.splitlines(), 1):
                    for token in V1_FORBIDDEN_TOKENS:
                        if token in line:
                            failures.append(f"{rel}:{lineno}: forbidden legacy v1 reference `{token}`")
    dockerfile = root / DOCKERFILE_REL
    if dockerfile.is_file():
        lines = dockerfile.read_text().splitlines()
        has_kit_fonts_env = False
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped.startswith("#") and _DOCKERFILE_REQUIRED_FONT_RE.search(line):
                has_kit_fonts_env = True
            matched_specific_skill = False
            for token in V1_FORBIDDEN_TOKENS:
                if token in line:
                    failures.append(f"{DOCKERFILE_REL}:{lineno}: forbidden legacy v1 reference `{token}`")
                    if token.startswith(f"{_LEGACY_SKILLS_DIR}/"):
                        matched_specific_skill = True
            if not matched_specific_skill and _DOCKERFILE_SKILLS_RE.search(line):
                failures.append(f"{DOCKERFILE_REL}:{lineno}: forbidden legacy v1 reference `{_LEGACY_SKILLS_DIR}/`")
            if _DOCKERFILE_LIB_RE.search(line):
                failures.append(f"{DOCKERFILE_REL}:{lineno}: forbidden legacy v1 reference `lib/`")
        if not has_kit_fonts_env:
            failures.append(f"{DOCKERFILE_REL}: missing `{DOCKERFILE_REQUIRED_FONT_ENV}`")
    return failures


def check_v1_ban(root: Path) -> list[str]:
    """Unified hard static v1-ban regression gate (ADR-0009)."""
    return check_v1_dirs(root) + check_v1_recipes(root) + check_v1_refs(root)


# --- the platform core ---------------------------------------------------------------------------
# The layers of `core/`, the highest first: the interfaces, the door of the tool table, the
# steps, and the files under them. `adapters/` lies under all of it. The worker is an interface too:
# a program of its own that no file of the core imports, and one of its works is a call of `render`.
INTERFACES = ("core.cli", "core.mcp", "core.work")
DOOR = "core.tools"
STEPS = "core.steps"
# Other project namespaces (and retired v1 namespaces) that `core/` may never import.
OWN = ("lib", "runners", "tools", "skills", "tests")
# The modules that open a socket. A provider's own client is caught by its name. This is a check of
# imports, so it cannot see every road: `tests/conftest.py` also closes the socket in every test.
NET = ("socket", "_socket", "socketserver", "ssl", "http", "urllib.request", "urllib3", "requests", "httpx", "aiohttp",
       "websocket", "websockets", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc", "grpc", "asyncio")
# What starts a child process: the modules, and the functions of `os`. A child can open a socket and pay, and no rule
# of the core reaches into it. `asyncio` starts one too, and stands above.
CHILD = ("subprocess", "_posixsubprocess", "multiprocessing", "pty", "pexpect", "webbrowser", "concurrent.futures.process",
         "concurrent.futures.ProcessPoolExecutor")
_OS_CHILD = re.compile(r"(?:os|posix|nt)\.(?:system|popen|startfile|fork|forkpty|exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?)(?:\.|$)")
# An import by a name. The gate reads one that is a plain string. A name that the code builds can be read by nobody,
# so only two files may load by one: the door loads a step from the table, and the registry's reader loads an adapter.
LOADERS = ("importlib.import_module", "importlib.__import__", "builtins.__import__")   # the functions that import by a name
LOADER_ATTRS = ("import_module", "__import__")                                         # and how they are called on any object
BY_NAME = ("core.tools", "core.data")
SIDE_ROADS = ("sys.modules", "runpy", "pkgutil", "imp", "zipimport", "importlib.util", "importlib.machinery")   # other roads to a module
READABLE = "the gate reads every import: a module is named by one plain string, and only " \
           + " and ".join(f"`{m.replace('.', '/')}.py`" for m in BY_NAME) + " load one by a name from the data"
# The MCP library can serve over HTTP. One file may import it, and that file serves over stdio.
STDIO = ("mcp", "mcp_types", "anyio")
STDIO_FILE = "core.mcp"
DATA_FILES = (".yaml", ".yml", ".json")
PAY_GATE = "core/jobs.py"    # the one file of the core that may send a paid request
PAID = "submit"              # the function of a provider's adapter that sends one
ADAPTER = ("prepare", "cost", "submit", "collect")   # what a provider's file gives the gate
SHEET_NEEDS = ("title", "shape", "bound", "evidence", "body")
FORMAT_NEEDS = ("title", "evidence", "body")   # of a format of the platform core, beside its `kind`
OUTPUTS = ("video", "static")                  # the kinds of output; `core/files.py` holds the same two
SHEET_STUDY = ("first",)     # someone else's picture may guide the first draw of the kind, once (`core/cast.py`)
SLOT = "{line}"              # where a sheet's layout takes the asset's own line; `core/data.py` reads the same slot
PYTHONS = ("3.12", "3.13")   # the laptop's and the hosted product's


def core_names(root: Path) -> dict[str, list[str]]:
    """The names that no code of the core may hold, read from the data that owns them."""
    path = root / "config" / "models.yaml"
    registry = (yaml.safe_load(path.read_text()) if path.is_file() else None) or {}
    styles = {p.parent.name for p in (root / "packs" / "styles").glob("*/style.md")}
    widgets = sorted(p.stem for p in (root / KIT / "video" / "widgets").glob("*.yaml"))
    return {"provider": sorted(registry.get("providers") or {}), "model": sorted(registry.get("models") or {}),
            "style": sorted(styles), "format": sorted(p.stem for p in (root / "packs" / "formats").glob("*.md")),
            "sheet": sorted(p.stem for p in (root / "packs" / "sheets").glob("*.md")),
            "size": sorted({p.stem for p in (root / "packs" / "sizes").glob("*.yaml")}
                           | {f"{p.stem}/{name}" for p in (root / "packs" / "sizes").glob("*.yaml")
                              for name in ((yaml.safe_load(p.read_text()) or {}).get("sizes") or {})}),
            "layout": sorted(p.stem for p in (root / KIT / "static" / "layouts").glob("*.html")),
            **({"widget": widgets} if widgets else {}), **({"film": found} if (found := core_films.slugs(root)) else {}),
            "font": sorted(p.stem for p in (root / KIT / "fonts").glob("*.yaml"))}


def _within(name: str, modules: tuple[str, ...] | str) -> bool:
    return any(name == m or name.startswith(m + ".") for m in ((modules,) if isinstance(modules, str) else modules))


def _from(node: ast.ImportFrom, package: str) -> str:
    """The full name of the module that a `from` import reads, also when it is written with dots."""
    base = node.module or ""
    if node.level:
        up = package.split(".")[:len(package.split(".")) - node.level + 1]
        base = ".".join([*up, base] if base else up)
    return base


def _dotted(node: ast.AST, bound: dict[str, str]) -> str | None:
    """The full name that a name or a chain of attributes stands for, when an import of the file bound its first part."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in bound:
        return None
    return ".".join([bound[node.id], *reversed(parts)])


def _imports(tree: ast.AST, package: str) -> tuple[list[tuple[int, list[str]]], dict[str, str]]:
    """Each import statement of a file of `package`: its line, and the full names of what it
    reaches. And each name that those imports bind, with the full name that it stands for."""
    found, bound = [], {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.append((node.lineno, [a.name for a in node.names]))
            bound.update({a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0] for a in node.names})
        elif isinstance(node, ast.ImportFrom):
            base = _from(node, package)
            found.append((node.lineno, [base] + [f"{base}.{a.name}" for a in node.names]))
            bound.update({a.asname or a.name: f"{base}.{a.name}" for a in node.names})
    return found, bound


def _by_name(tree: ast.AST, bound: dict[str, str]) -> tuple[list[tuple[int, list[str]]], list[int]]:
    """Each import by a name. One whose name is a plain string, with nothing beside it, is an
    import of that module, on its line. Any other is hidden from the gate: a name that is built
    or relative, and the loader itself where it is kept or passed on and not called."""
    def loads(node: ast.AST) -> bool:
        return getattr(node, "id", getattr(node, "attr", "")) in LOADER_ATTRS or _dotted(node, bound) in LOADERS

    found, hidden, called = [], [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and loads(node.func):
            called.add(id(node.func))
            name = node.args[0].value if len(node.args) == 1 and not node.keywords and isinstance(node.args[0], ast.Constant) else None
            if isinstance(name, str) and not name.startswith("."):
                found.append((node.lineno, [name]))
            else:
                hidden.append(node.lineno)
    hidden += [node.lineno for node in ast.walk(tree)
               if isinstance(node, (ast.Name, ast.Attribute)) and loads(node) and id(node) not in called]
    return found, hidden


def _uses(tree: ast.AST, bound: dict[str, str]) -> list[tuple[int, list[str]]]:
    """Each use of a module through a name that an import bound, by its whole chain:
    `urllib.request.urlopen` after `import urllib` is a use of `urllib.request`. The gate
    knows no scopes: a local name that hides an import is read as the import."""
    inner = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    return [(node.lineno, [name]) for node in ast.walk(tree)
            if isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in inner and (name := _dotted(node, bound))]


def _reaches(tree: ast.AST, package: str) -> tuple[list[tuple[int, list[str]]], list[int]]:
    """What a file of `package` reaches: each line with the full names of the modules that it
    imports there, by a statement or by a name, or uses there through an import. And the
    lines of each import by a name that the gate cannot read."""
    found, bound = _imports(tree, package)
    named, hidden = _by_name(tree, bound)
    return found + named + _uses(tree, bound), hidden


def _level(module: str) -> int:
    """How high a module of the core stands: an interface, the door, a step, or a file under
    them. The steps' package stands as high as a step: through it every step is reached."""
    if _within(module, INTERFACES):
        return 3
    if _within(module, DOOR):
        return 2
    return 1 if _within(module, STEPS) else 0


def _step(module: str) -> str:
    """Which step a module of the steps' package is. The package itself is none of them."""
    return (module.split(".") + [""])[2]


def _import_rule(module: str, target: str) -> str | None:
    """The rule that one import, or one use of a module through an import, breaks, if any."""
    if _within(module, "adapters"):   # an adapter may open a socket and start a process: that is its job
        return "an adapter imports nothing of the core" if _within(target, "core") else READABLE if _within(target, SIDE_ROADS) else None
    if _within(target, OWN):
        return "the core imports nothing of this project but `core` and `adapters`"
    if _within(target, NET) or (_within(target, STDIO) and module != STDIO_FILE):
        return "only an adapter opens a socket"
    if _within(target, CHILD) or _OS_CHILD.match(target):
        return "only an adapter starts a child process"
    if _within(target, SIDE_ROADS):
        return READABLE
    if _level(module) == 1 and _level(target) == 1 and _step(target) != _step(module):
        return "a step imports no step: steps meet at the files of the workspace"
    if _level(target) > _level(module):
        return "imports go down only: the interfaces, then the tool table, then the steps, then the other files"
    return None


@functools.lru_cache(maxsize=16)
def _compile_names(
    items: tuple[tuple[str, tuple[str, ...]], ...],
) -> tuple[re.Pattern[str] | None, list[tuple[str, str, re.Pattern[str]]]]:
    compiled: list[tuple[str, str, re.Pattern[str]]] = []
    unique_low: set[str] = set()
    for kind, group in items:
        for name in group:
            low = name.lower()
            unique_low.add(low)
            compiled.append((kind, name, re.compile(rf"(?<![a-z0-9]){re.escape(low)}(?![a-z0-9])")))
    if not unique_low:
        return None, compiled
    alts = "|".join(re.escape(n) for n in sorted(unique_low, key=len, reverse=True))
    return re.compile(rf"(?<![a-z0-9])(?:{alts})(?![a-z0-9])"), compiled


def _named(text: str, names: dict[str, list[str]]) -> list[tuple[str, str]]:
    """The names that stand in a text as whole words."""
    if not text:
        return []
    key = tuple((kind, tuple(group)) for kind, group in names.items())
    any_pat, compiled = _compile_names(key)
    if any_pat is None:
        return []
    low = text.lower()
    if any_pat.search(low) is None:
        return []
    return [(kind, name) for kind, name, pat in compiled if pat.search(low)]


def _prose(tree: ast.AST) -> set[int]:
    """The docstrings of a file: prose about the code, and no code."""
    return {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body
            and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}


def _paid(tree: ast.AST) -> list[int]:
    """The lines of a file that name the paying function of an adapter: as an attribute,
    called or not, as an imported name, or as a string that can fetch it."""
    prose = _prose(tree)
    return [node.lineno for node in ast.walk(tree)
            if (isinstance(node, ast.Attribute) and node.attr == PAID)
            or (isinstance(node, ast.Constant) and node.value == PAID and id(node) not in prose)
            or (isinstance(node, ast.ImportFrom) and any(a.name == PAID for a in node.names))]


def _words(tree: ast.AST) -> list[tuple[int, str]]:
    """Every string and every name that the code of a file writes down, with its line. A
    docstring is left out: it is prose about the code, and prose may say a word that is also a name."""
    prose = _prose(tree)
    out = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose:
            out.append((line, node.value))
        for field in ("id", "attr", "name", "arg", "asname"):
            value = getattr(node, field, None)
            if isinstance(value, str) and not isinstance(node, ast.Constant):
                out.append((line, value.replace("_", "-").replace(".", " ")))
    return out


def check_core(root: Path) -> list[str]:
    """The rules of the core, on every file of `core/` and `adapters/`."""
    names = core_names(root)
    failures: list[str] = []
    for path in sorted([*(root / "core").rglob("*"), *(root / "adapters").rglob("*.py")]):
        rel = path.relative_to(root).as_posix()
        in_core = rel.startswith("core/")
        if "__pycache__" in rel or not path.is_file():
            continue
        if path.suffix in DATA_FILES and in_core:
            for n, line in enumerate(path.read_text().splitlines(), 1):
                failures += [f"{rel}:{n}: names the {kind} `{name}`: a name is data, and the core reads it"
                             for kind, name in _named(line, names)]
        if path.suffix != ".py":
            continue
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError as e:
            failures.append(f"{rel}:{e.lineno}: does not parse, so its rules cannot be checked")
            continue
        module = rel[:-3].replace("/", ".").removesuffix(".__init__")
        seen = set()
        reached, hidden = _reaches(tree, module if path.name == "__init__.py" else module.rsplit(".", 1)[0])
        for line, targets in reached:
            for rule in dict.fromkeys(r for t in targets if (r := _import_rule(module, t))):
                seen.add((line, rule))
        if module not in BY_NAME:
            seen |= {(line, READABLE) for line in hidden}
        if in_core:
            for line, word in _words(tree):
                seen |= {(line, f"names the {kind} `{name}`: a name is data, and the core reads it")
                         for kind, name in _named(word, names)}
            if rel != PAY_GATE:
                seen |= {(line, f"only the gate of paid jobs sends a paid request: `{PAID}` is named in {PAY_GATE} alone")
                         for line in _paid(tree)}
        failures += [f"{rel}:{line}: {rule}" for line, rule in sorted(seen)]
    return failures


def check_package(root: Path) -> list[str]:
    """The core is a package that the hosted product can import: it says that it supports both
    Pythons, and neither it nor a package in it is named `app`, the product's own name."""
    path = root / "pyproject.toml"
    if not path.is_file():
        return ["pyproject.toml: no package file, so the core is not a package that a host can import"]
    data = tomllib.loads(path.read_text())
    project = data.get("project") or {}
    packages = ((data.get("tool") or {}).get("setuptools") or {}).get("packages") or []
    failures = []
    taken = [n for n in [project.get("name", ""), *(packages if isinstance(packages, list) else [])] if n.split(".")[0] == "app"]
    if taken:
        failures.append(f"pyproject.toml: the package is not named `app`, the hosted product's own package; got {', '.join(taken)}")
    for version in PYTHONS:
        stated = f"Programming Language :: Python :: {version}" in (project.get("classifiers") or [])
        if not stated or not SpecifierSet(project.get("requires-python") or "").contains(version):
            failures.append(f"pyproject.toml: the package states that it supports Python {version}: "
                            "in `requires-python` and as a classifier")
    return failures


_CLONE_MODES = ("talking_head_edit_clone", "motion_graphics_clone", "product_ugc_clone", "cinematic_broll_clone")


def _check_style_recipe_blueprint(bp_path: Path, slug: str, rel: str) -> list[str]:
    """Validate an optional shipped Style Pack `reference_blueprint.json` v2 viral recipe."""
    errs: list[str] = []
    try:
        raw_text = bp_path.read_text(encoding="utf-8")
        doc = json.loads(raw_text)
    except (OSError, ValueError) as exc:
        return [f"{rel}: invalid JSON ({exc})"]
    if not isinstance(doc, dict):
        return [f"{rel}: must be a JSON object"]
    if doc.get("version") != 2:
        errs.append(f"{rel}: `version` must be 2; got {doc.get('version')!r}")
    if doc.get("slug") != slug:
        errs.append(f"{rel}: `slug` {doc.get('slug')!r} != folder `{slug}`")
    if doc.get("clone_mode") not in _CLONE_MODES:
        errs.append(f"{rel}: `clone_mode` must be one of {', '.join(_CLONE_MODES)}; got {doc.get('clone_mode')!r}")
    if not isinstance(doc.get("swappable_slots"), list) or not doc["swappable_slots"]:
        errs.append(f"{rel}: missing non-empty `swappable_slots`")
    if not isinstance(doc.get("stays_behind"), list) or not doc["stays_behind"]:
        errs.append(f"{rel}: missing non-empty `stays_behind`")
    if _OWN_PATH.search(raw_text):
        errs.append(f"{rel}: contains a machine-local path")
    if re.search(r"https?://", raw_text, re.I):
        errs.append(f"{rel}: shipped catalog recipe must stay generic with zero external third-party URLs")
    return errs


def check_shipped_styles(root: Path) -> list[str]:
    """Every style that the platform ships has a complete head, and exactly one of them is the
    style that a new board starts in."""
    failures, starts = [], []
    for folder in sorted(p for p in (root / "packs" / "styles").glob("*") if p.is_dir()):
        style, bad = _style_head(folder / "style.md", f"packs/styles/{folder.name}")
        failures += bad
        starts += [folder.name] if style.get("start") is True else []
        bp_path = folder / "reference_blueprint.json"
        if bp_path.is_file():
            failures += _check_style_recipe_blueprint(bp_path, folder.name, f"packs/styles/{folder.name}/reference_blueprint.json")
    if len(starts) != 1:
        failures.append(f"packs/styles: one style has `start: true`, the style of a new board; found {len(starts)}: {starts}")
    return failures


GUIDE_NEEDS = ("title", "evidence", "read", "bind", "shape", "answer_tokens", "limits", "subjects", "bound", "bound_clip", "bound_cast", "say", "body")


def check_style_words(root: Path) -> list[str]:
    """The guide of a style round is whole, and the words of every shipped style pass the check
    of a style: its fixed parts, each with words, within its limit and with no model's syntax.
    A shipped style may leave out `Avoid`; a learned one may not."""
    where = "packs/guides/style.md"
    try:
        guide = core_data.parse(root / where)
    except (OSError, AttributeError, TypeError, yaml.YAMLError):
        return [f"{where}: no guide with a head between two --- lines"]
    failures = [f"{where}: no `{k}`" for k in GUIDE_NEEDS if not guide.get(k)]
    failures += [f"{where}: `limits` has no `{part}`" for part in core_style.PARTS if part not in (guide.get("limits") or {})]
    if failures:
        return failures
    for path in sorted((root / "packs" / "styles").glob("*/style.md")):
        try:
            body = core_data.parse(path)["body"]
        except (AttributeError, TypeError, yaml.YAMLError):
            continue   # `check_shipped_styles` names a style with no head
        failures += [f"{path.relative_to(root).as_posix()}: {e['field'] or 'style'}: {e['rule']} (got {e['got']!r}). {e['fix']}"
                     for e in core_style.check(body, needs=core_prompt.LOOK, limits=guide["limits"])]
    return failures


def check_films(root: Path) -> list[str]:
    """Every Starter Film can be given away and changed: its record is whole, its files are the ones of the record
    and ours, each place of its swap list exists, and once everything on that list is changed nothing of its invented
    brand is left in the Plan, the scenes, the drawings and the transcripts (`core/films.py`)."""
    base = core_films.folder(root)
    if not base.is_dir():
        return []
    styles = {p.parent.name for p in (root / "packs" / "styles").glob("*/style.yaml")}
    failures = []
    for home in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        bad = core_films.faults(home, styles)
        if not bad and home.name in core_films.slugs():   # and what the check of a Plan says when every shot is made from one photo
            from tools import starter_film

            bad = starter_film.made(home)
        failures += [f"packs/films/{home.name}: {one}" for one in bad]
        for path in sorted([home / core_films.RECORD, home / core_films.PLAN, *home.glob("scenes/*")]):
            if path.is_file() and (found := _OWN_PATH.search(path.read_text(encoding="utf-8", errors="replace"))):
                failures.append(f"packs/films/{home.name}/{path.relative_to(home).as_posix()}: holds a path of one computer (`{found.group(0)}`)")
    return failures


def check_sheets(root: Path) -> list[str]:
    """Every sheet layout that the platform ships names its file, says its shape and where its
    words come from, and has the one slot for the asset's own line."""
    failures = []
    for path in sorted((root / "packs" / "sheets").glob("*.md")):
        where = f"packs/sheets/{path.name}"
        try:
            sheet = core_data.parse(path)
        except (OSError, AttributeError, TypeError, yaml.YAMLError):
            failures.append(f"{where}: no head between two --- lines")
            continue
        if sheet.get("sheet") != path.stem:
            failures.append(f"{where}: sheet '{sheet.get('sheet')}' != file name")
        failures += [f"{where}: no `{k}`" for k in SHEET_NEEDS if not sheet.get(k)]
        if str(sheet.get("body") or "").count(SLOT) != 1:
            failures.append(f"{where}: the layout holds the slot {SLOT} once, for the asset's own line")
        if "{name}" not in str(sheet.get("identity") or ""):
            failures.append(f"{where}: `identity` says what an identity picture of the asset shows, with {{name}}")
        if "people" in sheet and not isinstance(sheet["people"], bool):
            failures.append(f"{where}: `people` is true or false: whether the kind shows people")
        if "study" in sheet and sheet["study"] not in SHEET_STUDY:
            failures.append(f"{where}: `study` is one of {', '.join(SHEET_STUDY)}: when someone else's picture may guide a draw")
    return failures


def check_formats(root: Path) -> list[str]:
    """Every format of the platform core names its file, says which kind of output it is and
    where its rules come from, and has the text that the writer of a plan reads. A rule of its
    head is a pair of numbers or a limit, so the plan check can read it."""
    failures = []
    for path in sorted((root / "packs" / "formats").glob("*.md")):
        where = f"packs/formats/{path.name}"
        try:
            form = core_data.parse(path)
        except (OSError, AttributeError, TypeError, yaml.YAMLError):
            failures.append(f"{where}: no head between two --- lines")
            continue
        if "recipe" in form or "recipes" in form:
            failures.append(f"{where}: forbidden legacy `recipe` block: v2 formats execute via the 9-tool core, not recipes")
        if not form.get("kind"):
            failures.append(f"{where}: no `kind`: every format declares `kind` ({', '.join(OUTPUTS)})")
            continue
        if form.get("format") != path.stem:
            failures.append(f"{where}: format '{form.get('format')}' != file name")
        if form["kind"] not in OUTPUTS:
            failures.append(f"{where}: `kind` is one of {', '.join(OUTPUTS)}; got '{form['kind']}'")
        failures += [f"{where}: no `{k}`" for k in FORMAT_NEEDS if not form.get(k)]
        panels = form.get("panels")
        if "panels" in form and not (isinstance(panels, list) and len(panels) == 2 and all(isinstance(n, int) for n in panels)
                                     and 0 <= panels[0] <= panels[1]):
            failures.append(f"{where}: `panels` is the fewest and the most panels of a plan, as two whole numbers; got {panels}")
        videos = form.get("videos")
        if "videos" in form and not (isinstance(videos, list) and len(videos) == 2 and all(isinstance(n, int) for n in videos)
                                     and 0 <= videos[0] <= videos[1]):
            failures.append(f"{where}: `videos` is the fewest and the most clips of a plan, as two whole numbers; got {videos}")
        if "parts" in form and not (isinstance(form["parts"], list) and form["parts"] and all(isinstance(part, str) for part in form["parts"])):
            failures.append(f"{where}: `parts` lists the parts of an output that a person can rate; got {form['parts']}")
        words = form.get("words")
        if "words" in form and not (isinstance(words, dict) and isinstance(words.get("max"), int) and words["max"] >= 0):
            failures.append(f"{where}: `words` holds `max`, the most lines of words on a panel, as a whole number; got {words}")
        if "allow_layout_slots" in form and not isinstance(form["allow_layout_slots"], bool):
            failures.append(f"{where}: `allow_layout_slots` must be true or false; got {form['allow_layout_slots']!r}")
    return failures


KIT = core_data.KIT.relative_to(core_data.ROOT)   # the kit, from a project's root; `core/data.py` is its home
DESKTOP = core_data.DESKTOP                     # the forms of a font file that both engines read
SHIPS = ("OFL-1.1", "Apache-2.0")               # the licences that let us ship a font's file with the kit
FONT_NEEDS = ("font", "file", "family", "styles", "licence", "source", "read", "sha256", "nearest", "cap", "covers")
SIZE_NEEDS = ("title", "px", "shape", "safe", "min_cap", "evidence")
STANDS = ("tall", "wide", "square")             # how a frame stands; a layout has a grid for each that it serves
SLOTS = ("text", "picture", "logo")
# What a layout may not hold: a pixel, a colour and a typeface. Its lengths are shares of the frame,
# its colours are the board's three and its faces are the kit's tokens.
_LENGTH = re.compile(r"(?<![\w.#-])\d*\.?\d+(?:px|pt|pc|cm|mm|in|q)\b", re.I)   # a length that is no share of the frame
# Every colour that CSS knows by a name, a code or a function. `transparent` and `currentColor` are no colour of a look.
_NAMED = ("aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood cadetblue "
          "chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray darkgreen darkgrey "
          "darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen darkslateblue darkslategray "
          "darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen "
          "fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki "
          "lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow lightgray lightgreen "
          "lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray lightslategrey lightsteelblue lightyellow lime "
          "limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue "
          "mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive "
          "olivedrab orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru pink plum "
          "powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue "
          "slateblue slategray slategrey snow springgreen steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke "
          "yellow yellowgreen").split()
_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch|color)\(|(?<![\w-])(?:" + "|".join(_NAMED)
                     + r")(?![\w-])", re.I)
# A face that a text names: the property in any case, as the shorthand too, with its value on any line.
_FACE = re.compile(r"(?<![\w-])font(?:-family)?\s*:\s*([^;}]+)", re.I)
# The markup's own ways to set a face: a `font` tag, and the attribute that a drawn text takes.
_FONT_TAG = re.compile(r"<(?:base)?font\b|(?<![\w-])font-family\s*=", re.I)
_CSS_NOTE = re.compile(r"/\*.*?\*/", re.S)   # a comment of a style: it may stand inside a property's name
# What would make a layout load a file, from this machine or another one: the page alone loads files, and only its own.
_LOADS = re.compile(r"url\(|@import|@font-face|://|<script|<link|<iframe|<object|<embed|\bsrc(?:set)?\s*=|\bhref\s*=", re.I)
_TOKEN = re.compile(
    r"(?<![\w-])(--(?:accent|ink|paper|on-accent|surface|surface-alt|on-surface|muted|border|radius|u|safe-[ltwh]|display|carry))\s*:"
)   # a token that the page sets


def check_sizes(root: Path) -> list[str]:
    """Every size record names its platform's file, and has its pixels, its shape, its safe box,
    its smallest capital and the source of its numbers. A size with no evidence is no record.
    Optional `aliases` and `post` channel rules are validated when present."""
    failures = []
    seen_aliases: dict[str, str] = {}
    for path in sorted((root / "packs" / "sizes").glob("*.yaml")):
        where = f"packs/sizes/{path.name}"
        try:
            pack = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError:
            failures.append(f"{where}: is not YAML")
            continue
        if pack.get("platform") != path.stem:
            failures.append(f"{where}: platform '{pack.get('platform')}' != file name")
        if "aliases" in pack:
            aliases = pack.get("aliases")
            if not (isinstance(aliases, list) and all(isinstance(a, str) and a.strip() for a in aliases)):
                failures.append(f"{where}: `aliases` must be a list of non-empty strings")
            else:
                for alias in aliases:
                    key = alias.strip().lower()
                    if key in seen_aliases:
                        failures.append(f"{where}: duplicate alias `{alias}` already declared in {seen_aliases[key]}")
                    else:
                        seen_aliases[key] = where
        if "post" in pack:
            post = pack.get("post")
            if not isinstance(post, dict):
                failures.append(f"{where}: `post` must be a YAML mapping")
            else:
                for int_pos in ("max_chars", "recommended_chars"):
                    val = post.get(int_pos)
                    if not (_is_whole_int(val) and val > 0):
                        failures.append(f"{where}: `post.{int_pos}` must be a positive integer; got {val!r}")
                for int_nn in ("fold_chars", "url_char_cost", "max_images"):
                    if int_nn in post and not (_is_whole_int(post[int_nn]) and post[int_nn] >= 0):
                        failures.append(f"{where}: `post.{int_nn}` must be a non-negative integer; got {post[int_nn]!r}")
                for opt_int in ("max_hashtags", "recommended_hashtags", "alt_text_max"):
                    if opt_int in post and post[opt_int] is not None and not (_is_whole_int(post[opt_int]) and post[opt_int] >= 0):
                        failures.append(f"{where}: `post.{opt_int}` must be a non-negative integer or null; got {post[opt_int]!r}")
                if "count_unit" in post and post["count_unit"] not in ("chars", "graphemes"):
                    failures.append(f"{where}: `post.count_unit` must be `chars` or `graphemes`; got {post['count_unit']!r}")
                for flag in ("supports_thread", "supports_first_comment", "split_url_recommended", "supports_pdf_carousel"):
                    if flag in post and not isinstance(post[flag], bool):
                        failures.append(f"{where}: `post.{flag}` must be boolean; got {post[flag]!r}")
                if "style_cues" in post and not _is_nonempty_str_list(post["style_cues"]):
                    failures.append(f"{where}: `post.style_cues` must be a non-empty list of strings")
        if not isinstance(pack.get("sizes"), dict) or not pack["sizes"]:
            failures.append(f"{where}: no `sizes`")
            continue
        for name, size in pack["sizes"].items():
            at = f"{where}: {name}"
            size = size if isinstance(size, dict) else {}
            failures += [f"{at}: no `{k}`" for k in SIZE_NEEDS if not size.get(k)]
            px, safe = size.get("px"), size.get("safe")
            whole = lambda box, n: isinstance(box, list) and len(box) == n and all(isinstance(v, int) and v >= 0 for v in box)   # noqa: E731
            if not whole(px, 2) or min(px) < 1:
                failures.append(f"{at}: `px` is the width and the height in whole pixels; got {px}")
                continue
            if str(size.get("shape")) != "{}:{}".format(*(v // math.gcd(*px) for v in px)):
                failures.append(f"{at}: `shape` is the ratio of `px`; got {size.get('shape')}")
            boxes = [("safe", safe)] + [(f"covered[{i}]", (c or {}).get("box")) for i, c in enumerate(size.get("covered") or ())]
            for label, box in boxes:
                if not whole(box, 4) or not (box[0] < box[2] <= px[0] and box[1] < box[3] <= px[1]):
                    failures.append(f"{at}: `{label}` is a box inside the frame, as left, top, right, bottom; got {box}")
            failures += [f"{at}: `covered[{i}]` says what covers it, in `what`" for i, c in enumerate(size.get("covered") or ())
                         if not (c or {}).get("what")]
            if "min_cap" in size and not (isinstance(size["min_cap"], int) and size["min_cap"] > 0):
                failures.append(f"{at}: `min_cap` is the smallest height of a capital in whole pixels; got {size['min_cap']}")
    return failures


def check_fonts(root: Path) -> list[str]:
    """The font shelf of the kit is whole. Every font file in a desktop form has a record, and
    every record names its family and styles, a licence that lets us ship the file (with its
    text on the shelf), the letters it covers, its source as one fixed https address, its
    checksum and its nearest font on the shelf. A file that is there has the record's checksum,
    and holds every letter that the record says it covers."""
    shelf = root / KIT / "fonts"
    records = {p.stem: p for p in sorted(shelf.glob("*.yaml"))}
    failures = [f"{(KIT / 'fonts' / p.name).as_posix()}: a font file with no record: write `{p.stem}.yaml` with tools/fonts.py"
                for p in sorted(shelf.glob("*")) if p.suffix.lower() in DESKTOP and p.stem not in records]
    for name, path in records.items():
        where = (KIT / "fonts" / path.name).as_posix()
        try:
            record = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError:
            failures.append(f"{where}: is not YAML")
            continue
        failures += [f"{where}: no `{k}`" for k in FONT_NEEDS if not record.get(k)]
        if record.get("font") != name:
            failures.append(f"{where}: font '{record.get('font')}' != file name")
        file = str(record.get("file") or "")
        if Path(file).suffix.lower() not in DESKTOP or Path(file).stem != name:
            failures.append(f"{where}: `file` is `{name}` in a desktop form ({' or '.join(DESKTOP)}); got '{file}'")
        licence = record.get("licence") if isinstance(record.get("licence"), dict) else {}
        if licence.get("id") not in SHIPS:
            failures.append(f"{where}: its licence does not let us ship the file: `licence.id` is one of {', '.join(SHIPS)}; "
                            f"got '{licence.get('id')}'")
        if not licence.get("file") or not (shelf / str(licence.get("file"))).is_file():
            failures.append(f"{where}: the text of its licence lies on the shelf, named in `licence.file`; got '{licence.get('file')}'")
        if not re.fullmatch(r"https://\S+", str(record.get("source") or "")):
            failures.append(f"{where}: `source` is one https address; got '{record.get('source')}'")
        if record.get("nearest") == name or record.get("nearest") not in records:
            failures.append(f"{where}: `nearest` names another font of the shelf; got '{record.get('nearest')}'")
        styles = record.get("styles")
        if not (isinstance(styles, list) and styles and all(isinstance(s, dict) and s.get("style") in ("normal", "italic")
                and isinstance(s.get("weight"), list) and len(s["weight"]) == 2 for s in styles)):
            failures.append(f"{where}: `styles` lists each style with the weights it holds, as two numbers; got {styles}")
        covers = record.get("covers")
        if not (isinstance(covers, list) and covers and all(re.fullmatch(r"[0-9A-F]{4,6}-[0-9A-F]{4,6}", str(run)) for run in covers)):
            failures.append(f"{where}: `covers` lists the runs of letters as `0020-007E`")
            covers = []
        font = shelf / file
        if not font.is_file() or Path(file).suffix.lower() not in DESKTOP:
            continue   # a record may stand without its file: the file is then downloaded from `source`
        if hashlib.sha256(font.read_bytes()).hexdigest() != record.get("sha256"):
            failures.append(f"{where}: the file {file} does not have the checksum of its record")
            continue
        held = set(TTFont(font, lazy=True).getBestCmap())
        claimed = {code for run in covers for code in range(int(run.split("-")[0], 16), int(run.split("-")[1], 16) + 1)}
        if claimed - held:
            failures.append(f"{where}: `covers` names {len(claimed - held)} letter(s) that the file does not hold")
    return failures


def _kit_head(path: Path, mark: str) -> dict:
    found = re.search(rf"<!--{mark}\s*(\{{.*?\}})\s*-->", path.read_text(), re.S)
    return json.loads(found.group(1))


def check_layouts(root: Path) -> list[str]:
    """Every layout of the kit has a head that the plan check can read (its slots, and for each
    way a frame stands the two sentences that keep room in the picture), and holds no pixel, no
    colour and no typeface of its own: no font of the machine is ever named. The page that the
    layouts stand on names its own values, and its faces are records of the font shelf."""
    failures = []
    fonts = {p.stem for p in (root / KIT / "fonts").glob("*.yaml")}
    static_dir = root / KIT / "static"
    faces = set()   # the faces that a layout may name: the type tokens of the kit's pages
    for path in static_dir.glob("*.html"):
        try:
            faces |= {f"var(--{token})" for token in _kit_head(path, "page").get("type") or {}}
        except (AttributeError, ValueError):
            pass
    tokens = sorted(face[len("var(--"):-1] for face in faces)
    for path in sorted((static_dir / "layouts").glob("*.html")):
        where = (KIT / "static" / "layouts" / path.name).as_posix()
        try:
            head = _kit_head(path, "layout")
        except (AttributeError, ValueError):
            failures.append(f"{where}: no head `<!--layout {{...}} -->` with one JSON object")
            continue
        if head.get("layout") != path.stem:
            failures.append(f"{where}: layout '{head.get('layout')}' != file name")
        failures += [f"{where}: no `{k}`" for k in ("what", "when", "slots", "room", "evidence") if not head.get(k)]
        for name, slot in (head.get("slots") or {}).items():
            if not isinstance(slot, dict) or slot.get("type") not in SLOTS:
                failures.append(f"{where}: the slot `{name}` has a `type`, one of {', '.join(SLOTS)}")
            elif slot["type"] == "text" and not (isinstance(slot.get("max"), int) and isinstance(slot.get("rows"), int) and slot.get("face")):
                failures.append(f"{where}: the text slot `{name}` says how long a line may be (`max`), its `rows` and its `face`")
            elif slot["type"] == "text" and slot["face"] not in tokens:
                failures.append(f"{where}: the text slot `{name}` names the face `{slot['face']}`, which the kit's page does not "
                                f"set: a face is one of {', '.join(f'`{token}`' for token in tokens)}")
        for stands, said in (head.get("room") or {}).items():
            if stands not in STANDS or not (isinstance(said, list) and len(said) == 2 and all(isinstance(s, str) and s.strip() for s in said)):
                failures.append(f"{where}: `room.{stands}` is two sentences for a frame that stands {' or '.join(STANDS)}: where the "
                                "subject stands, and which part stays calm")
        body = _CSS_NOTE.sub("", re.sub(r"<!--.*?-->", "", path.read_text(), flags=re.S))
        for line in body.splitlines():
            if (found := _LENGTH.search(line)):
                failures.append(f"{where}: holds a pixel (`{found.group(0)}`): a length is a share of the frame, in `--u`")
            if (found := _COLOUR.search(line)):
                failures.append(f"{where}: holds a colour (`{found.group(0)}`): a colour is one of the board's three")
            if (found := _LOADS.search(line)):
                failures.append(f"{where}: loads a file (`{found.group(0)}`): a layout is style and markup, and the page loads "
                                "only the files that the platform lays beside it")
            if (found := _TOKEN.search(line)):
                failures.append(f"{where}: sets `{found.group(1)}`, a token of the page: a layout reads the board's colours and "
                                "the kit's faces, and never gives its own")
        for value in [" ".join(v.split()) for v in _FACE.findall(body)] + [tag.group(0) for tag in _FONT_TAG.finditer(body)]:
            if value not in faces:
                failures.append(f"{where}: names a typeface (`{value}`): a face is one of {', '.join(sorted(faces))}, "
                                "and never a font of the machine")
    for path in sorted(static_dir.glob("*.html")):
        try:
            head = _kit_head(path, "page")
        except (AttributeError, ValueError):
            continue
        where = (KIT / "static" / path.name).as_posix()
        failures += [f"{where}: no `{k}`" for k in ("look", "type", "bare", "evidence") if not head.get(k)]
        failures += [f"{where}: `type.{token}` names a record of the font shelf; got '{name}'"
                     for token, name in (head.get("type") or {}).items() if name not in fonts]
        text = _CSS_NOTE.sub("", re.sub(r"<!--.*?-->", "", path.read_text(), flags=re.S))
        if re.search(r"\blocal\(", text) or _FONT_TAG.search(text) \
                or [v for v in _FACE.findall(text) if not re.fullmatch(r"\s*var\(--[a-z-]+\)\s*", v)]:
            failures.append(f"{where}: names a font of the machine: every face is a file of the shelf, behind a token")
    return failures


def check_video_widgets(root: Path) -> list[str]:
    """Every video widget in `kit/video/widgets/` ships paired `.yaml` + `.html`, declares valid
    schema metadata, uses only Board CSS tokens (zero hardcoded colours, zero machine fonts,
    zero external loads, zero `<script>` tags)."""
    return _check_drawn_parts(root, "widgets", "widget", ("title", "what", "when", "evidence"))


def check_video_joins(root: Path) -> list[str]:
    """Every join in `kit/video/joins/` keeps the rules of a widget, names a sound of the Kit, and
    is drawn from `--in` and `--out`, the two numbers that the engine moves."""
    failures = _check_drawn_parts(root, "joins", "join", ("title", "what", "when", "evidence", "sound", "color"))
    for path in sorted((root / KIT / "video" / "joins").glob("*.yaml")):
        try:
            where, doc = f"kit/video/joins/{path.stem}", yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(doc, dict):       # both are said above
            continue
        if not (root / KIT / "sounds" / f"{doc.get('sound')}.wav").is_file():
            failures.append(f"{where}.yaml: `sound` names no file in kit/sounds/ (`{doc.get('sound')}`)")
        page = path.with_suffix(".html")
        if page.is_file() and not all(f"var({name})" in page.read_text(encoding="utf-8") for name in ("--in", "--out", "--c")):
            failures.append(f"{where}.html: a join is drawn from `var(--in)`, `var(--out)` and its colour `var(--c)`")
    return failures


def _check_drawn_parts(root: Path, folder: str, name: str, needs: tuple[str, ...]) -> list[str]:
    """The shared rules of the drawn parts in `kit/video/<folder>/`."""
    wdir = root / KIT / "video" / folder
    if not wdir.is_dir():
        return []
    failures: list[str] = []
    yamls = {p.stem: p for p in sorted(wdir.glob("*.yaml"))}
    htmls = {p.stem: p for p in sorted(wdir.glob("*.html"))}
    for slug in sorted(set(yamls) | set(htmls)):
        if slug not in yamls:
            failures.append(f"kit/video/{folder}/{slug}.html: missing paired `{slug}.yaml` schema")
            continue
        if slug not in htmls:
            failures.append(f"kit/video/{folder}/{slug}.yaml: missing paired `{slug}.html` template")
            continue
        where_y = f"kit/video/{folder}/{slug}.yaml"
        where_h = f"kit/video/{folder}/{slug}.html"
        try:
            doc = yaml.safe_load(yamls[slug].read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            failures.append(f"{where_y}: invalid YAML ({exc})")
            continue
        if not isinstance(doc, dict):
            failures.append(f"{where_y}: must be a YAML mapping")
            continue
        if doc.get(name) != slug:
            failures.append(f"{where_y}: `{name}` '{doc.get(name)}' != file name '{slug}'")
        for key in needs:
            val = doc.get(key)
            if not isinstance(val, str) or not val.strip():
                failures.append(f"{where_y}: missing non-empty `{key}`")
        wvars = doc.get("vars")
        if not isinstance(wvars, dict) or not wvars:
            failures.append(f"{where_y}: missing non-empty `vars` mapping")
        body = _CSS_NOTE.sub("", re.sub(r"<!--.*?-->", "", htmls[slug].read_text(encoding="utf-8"), flags=re.S))
        if re.search(r"<script\b", body, re.I):
            failures.append(f"{where_h}: must be declarative HTML+CSS without `<script>` tags")
        for line in body.splitlines():
            if (found := _COLOUR.search(line)):
                failures.append(f"{where_h}: holds a hardcoded colour (`{found.group(0)}`): use Board tokens (`var(--accent)`, `var(--ink)`, `var(--paper)`, `var(--on-accent)`)")
            if (found := _LOADS.search(line)):
                failures.append(f"{where_h}: loads an external resource (`{found.group(0)}`): the Kit stays 100% offline")
        allowed_faces = {"var(--display)", "var(--carry)", "inherit"}
        for value in [" ".join(v.split()) for v in _FACE.findall(body)] + [tag.group(0) for tag in _FONT_TAG.finditer(body)]:
            if value not in allowed_faces:
                failures.append(f"{where_h}: names a machine typeface (`{value}`): use `var(--display)` or `var(--carry)`")
    return failures


PLAN = ("docs/architecture.md", "docs/models.md", "docs/adr", "core/README.md", "README.md", "CLAUDE.md", "packs/README.md", "kit/README.md")   # canonical platform docs
# A folder inside one person's home or on one mounted disk, on a Mac, on Linux or on Windows. The home's own sign
# (`~`) is no such path, and neither is a route of one part, such as `/home/feed`.
_OWN_PATH = re.compile(r"(?<![\w.~-])(?:/Users/|/home/|/Volumes/|[A-Za-z]:\\[Uu]sers\\)[\w.-]+(?=[/\\])")


def check_plan(root: Path) -> list[str]:
    """No document of the plan holds a path of one computer: a reader on another machine
    cannot follow it. A file that lies outside the repository is named by what it is and whose
    computer holds it."""
    failures = []
    for path in sorted(p for part in PLAN for p in ([root / part] if (root / part).is_file() else (root / part).rglob("*.md"))):
        rel = path.relative_to(root).as_posix()
        failures += [f"{rel}:{n}: holds a path of one computer (`{found.group(0)}`): say what the file is and where it is kept"
                     for n, line in enumerate(path.read_text().splitlines(), 1) if (found := _OWN_PATH.search(line))]
    return failures


def _check_provider_adapter(root: Path, where: str, provider: object) -> list[str]:
    """Verify `provider` maps to a parseable `adapters/providers/<provider>.py` with all four functions."""
    if not isinstance(provider, str) or not provider.strip():
        return [f"{where}: no `provider`"]
    adapter = root / "adapters" / "providers" / f"{provider}.py"
    try:
        given = {n.name for n in ast.parse(adapter.read_text()).body if isinstance(n, ast.FunctionDef)}
    except (OSError, SyntaxError):
        return [f"{where}: the provider `{provider}` has no adapter at adapters/providers/{provider}.py"]
    return [f"{where}: adapters/providers/{adapter.name} has no `{f}`" for f in ADAPTER if f not in given]


def check_registry(root: Path) -> list[str]:
    """Every task of the registry declares a `kind` backed by a model whose `does` holds it,
    every model declares a non-empty `does` list, every declared or referenced provider has an
    adapter with the four functions, and no legacy `languages` section exists."""
    path = root / "config" / "models.yaml"
    if not path.is_file():
        return ["config/models.yaml: missing model registry"]
    try:
        registry = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError:
        return ["config/models.yaml: is not YAML"]
    if not isinstance(registry, dict):
        return ["config/models.yaml: must be a YAML mapping"]
    failures: list[str] = []
    if "languages" in registry:
        failures.append("config/models.yaml: forbidden legacy `languages` section: v2 has no language-specific model table")
    providers = registry.get("providers") or {}
    models = registry.get("models") or {}
    tasks = registry.get("tasks") or {}
    checked_providers: set[str] = set()
    if isinstance(providers, dict):
        for provider in sorted(providers):
            checked_providers.add(provider)
            failures += _check_provider_adapter(root, f"config/models.yaml: providers.{provider}", provider)
    if isinstance(models, dict):
        for model_name, record in sorted(models.items()):
            where = f"config/models.yaml: models.{model_name}"
            if not isinstance(record, dict):
                failures.append(f"{where}: must be a mapping")
                continue
            does = record.get("does")
            if not (isinstance(does, list) and does and all(isinstance(d, str) and d.strip() for d in does)):
                failures.append(f"{where}: no non-empty `does` list")
            provider = record.get("provider")
            if not isinstance(provider, str) or not provider.strip():
                failures.append(f"{where}: no `provider`")
            elif provider not in checked_providers:
                checked_providers.add(provider)
                failures += _check_provider_adapter(root, where, provider)
            prompt_prof = record.get("prompt")
            if isinstance(prompt_prof, dict) and "direction_axes" in prompt_prof:
                d_axes = prompt_prof.get("direction_axes")
                if not isinstance(d_axes, dict) or not d_axes:
                    failures.append(f"{where}: `prompt.direction_axes` must be a non-empty mapping")
                else:
                    for axis_name, axis_spec in sorted(d_axes.items()):
                        aw = f"{where}: prompt.direction_axes.{axis_name}"
                        if not isinstance(axis_spec, dict):
                            failures.append(f"{aw}: must be a mapping with `default` and `choices`")
                            continue
                        choices = axis_spec.get("choices")
                        default_c = axis_spec.get("default")
                        if not isinstance(choices, dict) or not choices:
                            failures.append(f"{aw}: `choices` must be a non-empty mapping")
                            continue
                        for c_key, c_val in sorted(choices.items()):
                            if not isinstance(c_val, str) or not c_val.strip():
                                failures.append(f"{aw}.choices.{c_key}: must be a non-empty string cue")
                        if not isinstance(default_c, str) or default_c not in choices:
                            failures.append(f"{aw}: `default` (`{default_c}`) must name one of `choices`: {', '.join(sorted(choices))}")
    if isinstance(tasks, dict):
        for name, task in sorted(tasks.items()):
            where = f"config/models.yaml: tasks.{name}"
            if not isinstance(task, dict) or not (isinstance(task.get("kind"), str) and task["kind"].strip()):
                failures.append(f"{where}: no `kind`: every v2 task declares `kind`")
                continue
            if "provider" in task:
                tp = task.get("provider")
                if not isinstance(tp, str) or not tp.strip():
                    failures.append(f"{where}: no `provider`")
                elif tp not in checked_providers:
                    checked_providers.add(tp)
                    failures += _check_provider_adapter(root, where, tp)
            record = models.get(task.get("default")) if isinstance(models, dict) else None
            if not isinstance(record, dict) or task["kind"] not in (record.get("does") or ()):
                failures.append(f"{where}: its default `{task.get('default')}` is a model whose `does` holds `{task['kind']}`")
                continue
            provider = record.get("provider")
            if isinstance(provider, str) and provider.strip() and provider not in checked_providers:
                checked_providers.add(provider)
                failures += _check_provider_adapter(root, where, provider)
            fallbacks = task.get("fallbacks")
            if fallbacks is not None:
                if not isinstance(fallbacks, list) or not all(isinstance(m, str) and m.strip() for m in fallbacks):
                    failures.append(f"{where}: `fallbacks` must be a list of model ids")
                elif isinstance(models, dict):
                    for fb in fallbacks:
                        fb_rec = models.get(fb)
                        if not isinstance(fb_rec, dict) or task["kind"] not in (fb_rec.get("does") or ()):
                            failures.append(f"{where}: fallback `{fb}` must be a model whose `does` holds `{task['kind']}`")
    return failures


def check_static_catalog(root: Path) -> list[str]:
    """Validate declarative static presets, archetypes, verticals, and copy/verify rules (`packs/static/`)."""
    base = root / "packs" / "static"
    if not base.is_dir():
        return []
    failures: list[str] = []
    required = ("presets.yaml", "archetypes.yaml", "verticals.yaml", "copy_rules.yaml")
    loaded: dict[str, dict] = {}
    for fname in required:
        path = base / fname
        where = f"packs/static/{fname}"
        if not path.is_file():
            failures.append(f"{where}: missing required static catalog file")
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            failures.append(f"{where}: invalid YAML ({exc})")
            continue
        if not isinstance(doc, dict):
            failures.append(f"{where}: must be a YAML mapping")
            continue
        loaded[fname] = doc
    arch_map = ((loaded.get("archetypes.yaml") or {}).get("archetype_to_family") or {})
    presets = ((loaded.get("presets.yaml") or {}).get("presets") or {})
    if isinstance(presets, dict):
        if not presets:
            failures.append("packs/static/presets.yaml: `presets` must be non-empty")
        for slug, rec in sorted(presets.items()):
            if not isinstance(rec, dict) or not rec.get("label") or not rec.get("note"):
                failures.append(f"packs/static/presets.yaml: preset `{slug}` must declare `label` and `note`")
                continue
            arch = rec.get("archetype")
            if arch is not None and arch not in arch_map:
                failures.append(f"packs/static/presets.yaml: preset `{slug}` names unknown archetype `{arch}`")
    verts = ((loaded.get("verticals.yaml") or {}).get("verticals") or {})
    if isinstance(verts, dict):
        if not verts:
            failures.append("packs/static/verticals.yaml: `verticals` must be non-empty")
        for slug, rec in sorted(verts.items()):
            if not isinstance(rec, dict) or not rec.get("label") or not rec.get("hero"):
                failures.append(f"packs/static/verticals.yaml: vertical `{slug}` must declare `label` and `hero`")
            for p_slug in rec.get("recommended_presets") or ():
                if isinstance(presets, dict) and p_slug not in presets:
                    failures.append(f"packs/static/verticals.yaml: vertical `{slug}` recommends unknown preset `{p_slug}`")
    copy_doc = loaded.get("copy_rules.yaml") or {}
    if copy_doc and not isinstance((copy_doc.get("verify") or {}).get("schema"), dict):
        failures.append("packs/static/copy_rules.yaml: missing `verify.schema` object")
    return failures


def _is_whole_int(val: object) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_number(val: object) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_nonempty_str_list(val: object, *, min_len: int = 1) -> bool:
    return isinstance(val, list) and len(val) >= min_len and all(isinstance(item, str) and item.strip() for item in val)


def _read_guide_topics(root: Path) -> tuple[set[str] | None, list[str]]:
    """Read `TOPICS` statically via AST from `core/guide.py` without executing it."""
    guide_py = root / "core" / "guide.py"
    if not guide_py.is_file():
        return None, []
    try:
        tree = ast.parse(guide_py.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as exc:
        return None, [f"core/guide.py: cannot parse `TOPICS` statically ({exc})"]
    for node in tree.body:
        value = None
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "TOPICS" for t in node.targets):
                value = node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "TOPICS":
                value = node.value
        if value is not None:
            try:
                lit = ast.literal_eval(value)
            except (ValueError, SyntaxError) as exc:
                return None, [f"core/guide.py: `TOPICS` must be a static literal tuple/list/set of strings ({exc})"]
            if not isinstance(lit, (tuple, list, set, frozenset)) or not all(isinstance(x, str) and x.strip() for x in lit):
                return None, ["core/guide.py: `TOPICS` must contain only non-empty strings"]
            return set(lit), []
    return None, ["core/guide.py: missing module-level `TOPICS` declaration"]


def check_guides(root: Path) -> list[str]:
    """Every guide in `packs/guides/*.md` has valid YAML frontmatter (`guide == path.stem`,
    non-empty `title`, `evidence`, `body`) and every non-`style` guide is registered in
    `core/guide.py:TOPICS`."""
    guides_dir = root / "packs" / "guides"
    if not guides_dir.is_dir():
        return []
    topics, failures = _read_guide_topics(root)
    for path in sorted(guides_dir.glob("*.md")):
        where = f"packs/guides/{path.name}"
        try:
            doc = core_data.parse(path)
        except (OSError, AttributeError, TypeError, yaml.YAMLError):
            failures.append(f"{where}: no head between two --- lines")
            continue
        if doc.get("guide") != path.stem:
            failures.append(f"{where}: guide '{doc.get('guide')}' != file name")
        for key in ("title", "evidence", "body"):
            val = doc.get(key)
            if not isinstance(val, str) or not val.strip():
                failures.append(f"{where}: no `{key}`")
        if topics is not None and path.stem != "style" and path.stem not in topics:
            failures.append(f"{where}: guide `{path.stem}` is not registered in `core/guide.py:TOPICS`")
    return failures


def check_hook_rules(root: Path) -> list[str]:
    """Validate declarative EN+BHS video hook, Frame-0, copy-test, rubric, and continuity rules."""
    where = "packs/guides/hook_rules.yaml"
    path = root / where
    if not path.is_file():
        return []
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [f"{where}: invalid YAML ({exc})"]
    if not isinstance(doc, dict):
        return [f"{where}: must be a YAML mapping"]
    failures: list[str] = []
    if not _is_whole_int(doc.get("version")) or doc["version"] < 1:
        failures.append(f"{where}: `version` must be an integer >= 1")
    for field in ("goals", "formulas", "rubric_axes", "continuity_required_fields"):
        if not _is_nonempty_str_list(doc.get(field)):
            failures.append(f"{where}: `{field}` must be a non-empty list of strings")
    if not _is_nonempty_str_list(doc.get("awareness_stages"), min_len=5):
        failures.append(f"{where}: `awareness_stages` must list at least 5 non-empty strings")
    if not _is_nonempty_str_list(doc.get("hook_mechanisms"), min_len=10):
        failures.append(f"{where}: `hook_mechanisms` must list at least 10 non-empty strings")
    if not _is_nonempty_str_list(doc.get("share_triggers"), min_len=6):
        failures.append(f"{where}: `share_triggers` must list at least 6 non-empty strings")
    axes = set(doc["rubric_axes"]) if isinstance(doc.get("rubric_axes"), list) else set()
    hard_gates = doc.get("hard_gates")
    if not _is_nonempty_str_list(hard_gates):
        failures.append(f"{where}: `hard_gates` must be a non-empty list of strings")
    elif axes and not set(hard_gates).issubset(axes):
        unknown = sorted(set(hard_gates) - axes)
        failures.append(f"{where}: `hard_gates` must be a subset of `rubric_axes`; unknown: {', '.join(unknown)}")
    copy_test = doc.get("copy_test")
    if not isinstance(copy_test, dict) or not _is_whole_int(copy_test.get("min_overlap_words")) or copy_test["min_overlap_words"] < 2:
        failures.append(f"{where}: `copy_test.min_overlap_words` must be an integer >= 2")
    frame0 = doc.get("frame0")
    if not isinstance(frame0, dict) or not _is_whole_int(frame0.get("max_on_screen_words")) or frame0["max_on_screen_words"] <= 0:
        failures.append(f"{where}: `frame0.max_on_screen_words` must be an integer > 0")
    for field in ("banned_openers", "banned_ai_phrases"):
        section = doc.get(field)
        if not isinstance(section, dict):
            failures.append(f"{where}: `{field}` must be a mapping with `en` and `bhs` lists")
        else:
            for lang in ("en", "bhs"):
                if not _is_nonempty_str_list(section.get(lang)):
                    failures.append(f"{where}: `{field}.{lang}` must be a non-empty list of strings")
    stat_pat = doc.get("unsourced_stat_pattern")
    if not isinstance(stat_pat, str) or not stat_pat.strip():
        failures.append(f"{where}: `unsourced_stat_pattern` must be a non-empty regex string")
    else:
        try:
            re.compile(stat_pat)
        except re.error as exc:
            failures.append(f"{where}: `unsourced_stat_pattern` is not a valid regex ({exc})")
    testimony = doc.get("testimony") if isinstance(doc.get("testimony"), dict) else {}
    products, first_person = (testimony.get(key) if isinstance(testimony.get(key), dict) else {} for key in ("products", "first_person"))
    for lang in ("en", "bhs"):
        lines = first_person.get(lang)
        patterns = [products.get(lang), *(lines if isinstance(lines, list) and lines else [None])]
        for pattern in patterns:
            try:
                re.compile(pattern)
            except (TypeError, re.error) as exc:
                failures.append(f"{where}: `testimony` needs a valid regex in `products.{lang}` and in each line of "
                                f"`first_person.{lang}` ({exc})")
    return failures


def check_script_profiles(root: Path) -> list[str]:
    """Validate declarative multi-style script benchmark profiles in `packs/scripts/*.yaml`."""
    base = root / "packs" / "scripts"
    if not base.is_dir():
        return []
    failures: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        where = f"packs/scripts/{path.name}"
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            failures.append(f"{where}: invalid YAML ({exc})")
            continue
        if not isinstance(doc, dict):
            failures.append(f"{where}: must be a YAML mapping")
            continue
        if doc.get("profile") != path.stem:
            failures.append(f"{where}: profile '{doc.get('profile')}' != file name")
        for field in ("title", "production_grammar", "default_goal"):
            val = doc.get(field)
            if not isinstance(val, str) or not val.strip():
                failures.append(f"{where}: no `{field}`")
        wr = doc.get("word_range")
        if not (isinstance(wr, list) and len(wr) == 2 and all(_is_whole_int(v) for v in wr) and 0 < wr[0] <= wr[1]):
            failures.append(f"{where}: `word_range` must be two ints `[lo, hi]` with `0 < lo <= hi`; got {wr!r}")
        br = doc.get("beats_range")
        if not (isinstance(br, list) and len(br) == 2 and all(_is_whole_int(v) for v in br) and 1 <= br[0] <= br[1]):
            failures.append(f"{where}: `beats_range` must be two ints `[lo, hi]` with `1 <= lo <= hi`; got {br!r}")
        hmw = doc.get("hook_max_words")
        if not _is_whole_int(hmw) or hmw <= 0:
            failures.append(f"{where}: `hook_max_words` must be an integer > 0; got {hmw!r}")
        fmw = doc.get("frame0_max_words")
        if not _is_whole_int(fmw) or not (1 <= fmw <= 8):
            failures.append(f"{where}: `frame0_max_words` must be an integer in 1..8; got {fmw!r}")
        mso = doc.get("min_staged_openers")
        if not _is_whole_int(mso) or mso < 1:
            failures.append(f"{where}: `min_staged_openers` must be an integer >= 1; got {mso!r}")
        if not _is_nonempty_str_list(doc.get("preferred_hook_mechanisms")):
            failures.append(f"{where}: `preferred_hook_mechanisms` must be a non-empty list of strings")
        if not _is_nonempty_str_list(doc.get("doctrine")):
            failures.append(f"{where}: `doctrine` must be a non-empty list of strings")
    return failures


RESEARCH_RULES_KEYS = ("version", "organic", "ads", "demand", "voc", "transcript", "trend_gate", "teardown", "ideas", "sources")
PERF_RULES_KEYS = ("version", "duration_bands", "thresholds", "diagnostic_rules", "canonical_kpis")


def check_research_and_perf_rules(root: Path) -> list[str]:
    """Validate declarative Account research rules (`packs/research/rules.yaml`) and
    post-publish performance rules (`packs/perf/rules.yaml`)."""
    failures: list[str] = []

    research_rel = "packs/research/rules.yaml"
    research_path = root / research_rel
    if research_path.is_file():
        try:
            rdoc = yaml.safe_load(research_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            failures.append(f"{research_rel}: invalid YAML ({exc})")
            rdoc = None
        if rdoc is not None and not isinstance(rdoc, dict):
            failures.append(f"{research_rel}: must be a YAML mapping")
            rdoc = None
        if isinstance(rdoc, dict):
            for key in RESEARCH_RULES_KEYS:
                if key not in rdoc or rdoc.get(key) is None:
                    failures.append(f"{research_rel}: missing required key `{key}`")
            if "version" in rdoc and (not _is_whole_int(rdoc.get("version")) or rdoc["version"] < 1):
                failures.append(f"{research_rel}: `version` must be an integer >= 1")
            ideas = rdoc.get("ideas")
            if isinstance(ideas, dict):
                if not _is_whole_int(ideas.get("min_self_score")):
                    failures.append(f"{research_rel}: `ideas.min_self_score` must be an integer")
                if not _is_whole_int(ideas.get("taste_rule_threshold")) or ideas["taste_rule_threshold"] < 2:
                    failures.append(f"{research_rel}: `ideas.taste_rule_threshold` must be an integer >= 2")
            elif "ideas" in rdoc and rdoc.get("ideas") is not None:
                failures.append(f"{research_rel}: `ideas` must be a mapping")
            voc = rdoc.get("voc")
            if isinstance(voc, dict):
                buckets = voc.get("buckets")
                if not isinstance(buckets, dict) or len(buckets) != 9:
                    got = len(buckets) if isinstance(buckets, dict) else type(buckets).__name__
                    failures.append(f"{research_rel}: `voc.buckets` must define exactly 9 buckets; got {got}")
                else:
                    for bname, pats in sorted(buckets.items()):
                        if not _is_nonempty_str_list(pats):
                            failures.append(f"{research_rel}: `voc.buckets.{bname}` must be a non-empty list of regexes")
                            continue
                        for idx, pat in enumerate(pats):
                            try:
                                re.compile(pat)
                            except re.error as exc:
                                failures.append(f"{research_rel}: `voc.buckets.{bname}[{idx}]` invalid regex ({exc})")
            elif "voc" in rdoc and rdoc.get("voc") is not None:
                failures.append(f"{research_rel}: `voc` must be a mapping")
            ads = rdoc.get("ads")
            if isinstance(ads, dict):
                offer_tags = ads.get("offer_tags")
                if not isinstance(offer_tags, dict) or not offer_tags:
                    failures.append(f"{research_rel}: `ads.offer_tags` must be a non-empty mapping")
                else:
                    for tag, pats in sorted(offer_tags.items()):
                        if not _is_nonempty_str_list(pats):
                            failures.append(f"{research_rel}: `ads.offer_tags.{tag}` must be a non-empty list of regexes")
                            continue
                        for idx, pat in enumerate(pats):
                            try:
                                re.compile(pat)
                            except re.error as exc:
                                failures.append(f"{research_rel}: `ads.offer_tags.{tag}[{idx}]` invalid regex ({exc})")
            elif "ads" in rdoc and rdoc.get("ads") is not None:
                failures.append(f"{research_rel}: `ads` must be a mapping")
            demand = rdoc.get("demand")
            if isinstance(demand, dict):
                patterns = demand.get("buyer_intent_patterns")
                if not _is_nonempty_str_list(patterns):
                    failures.append(f"{research_rel}: `demand.buyer_intent_patterns` must be a non-empty list of regexes")
                else:
                    for idx, pat in enumerate(patterns):
                        try:
                            re.compile(pat)
                        except re.error as exc:
                            failures.append(f"{research_rel}: `demand.buyer_intent_patterns[{idx}]` invalid regex ({exc})")
            elif "demand" in rdoc and rdoc.get("demand") is not None:
                failures.append(f"{research_rel}: `demand` must be a mapping")
            repurposer = rdoc.get("repurposer")
            if isinstance(repurposer, dict):
                dc = repurposer.get("default_count")
                mc = repurposer.get("max_count")
                if not _is_whole_int(dc) or dc < 1:
                    failures.append(f"{research_rel}: `repurposer.default_count` must be integer >= 1")
                if not _is_whole_int(mc) or mc < 1 or (_is_whole_int(dc) and mc < dc):
                    failures.append(f"{research_rel}: `repurposer.max_count` must be integer >= default_count")
                ov = repurposer.get("max_angle_overlap")
                if not _is_number(ov) or not (0.0 < float(ov) <= 1.0):
                    failures.append(f"{research_rel}: `repurposer.max_angle_overlap` must be in (0, 1]")
                angles = repurposer.get("angle_library")
                if not isinstance(angles, list) or not angles:
                    failures.append(f"{research_rel}: `repurposer.angle_library` must be a non-empty list")
                else:
                    seen_angles: set[str] = set()
                    for idx, angle in enumerate(angles):
                        aid = angle.get("id") if isinstance(angle, dict) else None
                        if not isinstance(aid, str) or not aid.strip():
                            failures.append(f"{research_rel}: `repurposer.angle_library[{idx}]` missing string `id`")
                        elif aid in seen_angles:
                            failures.append(f"{research_rel}: duplicate `repurposer.angle_library` id `{aid}`")
                        else:
                            seen_angles.add(aid)
                cfd = repurposer.get("channel_format_defaults")
                if not isinstance(cfd, dict) or not cfd:
                    failures.append(f"{research_rel}: `repurposer.channel_format_defaults` must be a non-empty mapping")
            elif "repurposer" in rdoc and rdoc.get("repurposer") is not None:
                failures.append(f"{research_rel}: `repurposer` must be a mapping")

    perf_rel = "packs/perf/rules.yaml"
    perf_path = root / perf_rel
    if perf_path.is_file():
        try:
            pdoc = yaml.safe_load(perf_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            failures.append(f"{perf_rel}: invalid YAML ({exc})")
            pdoc = None
        if pdoc is not None and not isinstance(pdoc, dict):
            failures.append(f"{perf_rel}: must be a YAML mapping")
            pdoc = None
        if isinstance(pdoc, dict):
            for key in PERF_RULES_KEYS:
                if key not in pdoc or pdoc.get(key) is None:
                    failures.append(f"{perf_rel}: missing required key `{key}`")
            if "version" in pdoc and (not _is_whole_int(pdoc.get("version")) or pdoc["version"] < 1):
                failures.append(f"{perf_rel}: `version` must be an integer >= 1")
            rules = pdoc.get("diagnostic_rules")
            if "diagnostic_rules" in pdoc and pdoc.get("diagnostic_rules") is not None:
                if not isinstance(rules, list) or len(rules) != 10:
                    got = len(rules) if isinstance(rules, list) else type(rules).__name__
                    failures.append(f"{perf_rel}: `diagnostic_rules` must have exactly 10 entries; got {got}")
                else:
                    seen_ids: set[str] = set()
                    for idx, entry in enumerate(rules):
                        rid = entry.get("id") if isinstance(entry, dict) else None
                        if not isinstance(rid, str) or not rid.strip():
                            failures.append(f"{perf_rel}: `diagnostic_rules[{idx}]` missing string `id`")
                        elif rid in seen_ids:
                            failures.append(f"{perf_rel}: duplicate `diagnostic_rules` id `{rid}`")
                        else:
                            seen_ids.add(rid)
                    static_rules = pdoc.get("static_diagnostic_rules")
                    if "static_diagnostic_rules" in pdoc and static_rules is not None:
                        if not isinstance(static_rules, list) or not static_rules:
                            failures.append(f"{perf_rel}: `static_diagnostic_rules` must be a non-empty list")
                        else:
                            for idx, entry in enumerate(static_rules):
                                rid = entry.get("id") if isinstance(entry, dict) else None
                                if not isinstance(rid, str) or not rid.strip():
                                    failures.append(f"{perf_rel}: `static_diagnostic_rules[{idx}]` missing string `id`")
                                elif rid in seen_ids:
                                    failures.append(f"{perf_rel}: duplicate diagnostic rule id `{rid}`")
                                else:
                                    seen_ids.add(rid)
                                applies = entry.get("applies_to") if isinstance(entry, dict) else None
                                if not _is_nonempty_str_list(applies):
                                    failures.append(f"{perf_rel}: `static_diagnostic_rules[{idx}]` missing non-empty `applies_to` list")
            bands = pdoc.get("duration_bands")
            if "duration_bands" in pdoc and pdoc.get("duration_bands") is not None:
                if not isinstance(bands, list) or not bands:
                    failures.append(f"{perf_rel}: `duration_bands` must be a non-empty list")
                else:
                    prev_max: float = 0.0
                    for idx, band in enumerate(bands):
                        if not isinstance(band, dict):
                            failures.append(f"{perf_rel}: `duration_bands[{idx}]` must be a mapping")
                            continue
                        bname = band.get("name")
                        lo, hi = band.get("min_s"), band.get("max_s")
                        if not isinstance(bname, str) or not bname.strip():
                            failures.append(f"{perf_rel}: `duration_bands[{idx}]` missing non-empty `name`")
                        if not _is_number(lo) or not _is_number(hi) or lo < 0 or lo >= hi:
                            failures.append(f"{perf_rel}: `duration_bands[{idx}]` must have `0 <= min_s < max_s`; got {lo!r}..{hi!r}")
                            continue
                        if idx > 0 and lo < prev_max:
                            failures.append(
                                f"{perf_rel}: `duration_bands[{idx}]` (`{bname}`) is not monotonic (`min_s` {lo} < previous `max_s` {prev_max})"
                            )
                        prev_max = float(hi)
            if "canonical_kpis" in pdoc and pdoc.get("canonical_kpis") is not None and not _is_nonempty_str_list(pdoc.get("canonical_kpis")):
                failures.append(f"{perf_rel}: `canonical_kpis` must be a non-empty list of strings")
            if "thresholds" in pdoc and pdoc.get("thresholds") is not None and (not isinstance(pdoc.get("thresholds"), dict) or not pdoc["thresholds"]):
                failures.append(f"{perf_rel}: `thresholds` must be a non-empty mapping")

    return failures


def check_eval_suites(root: Path) -> list[str]:
    """Validate declarative offline eval suites under `packs/evals/*.json`."""
    base = root / "packs" / "evals"
    if not base.is_dir():
        return []
    from tools import eval_packs

    failures: list[str] = []
    for path in sorted(base.glob("*.json")):
        where = f"packs/evals/{path.name}"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            failures.append(f"{where}: invalid JSON ({exc})")
            continue
        failures += eval_packs.validate_suite_doc(doc, source=where)
    return failures


_RETIRED_MODEL_RE = re.compile(r"\bveo[- ]?3\.1\b", re.I)
_SKILL_LOCAL_PATH_RE = re.compile(r"(?:/Users/|/home/|C:\\\\Users\\\\)")
_SKILL_REL_REF_RE = re.compile(r"\]\((references/[^)\s]+)\)")


def check_plugin_skills(root: Path) -> list[str]:
    """Validate bundled plugin skills under `plugins/openclips`: frontmatter parity,
    zero retired model recommendations (`veo-3.1` / `Veo 3.1`), zero machine-local paths,
    and valid relative `references` links."""
    base = root / "plugins" / "openclips" / _LEGACY_SKILLS_DIR
    if not base.is_dir():
        return []
    failures: list[str] = []
    for skill_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        skill_md = skill_dir / "SKILL.md"
        rel_md = skill_md.relative_to(root).as_posix()
        if not skill_md.is_file():
            failures.append(f"{skill_dir.relative_to(root).as_posix()}: missing SKILL.md")
            continue
        raw = skill_md.read_text(encoding="utf-8")
        if not raw.startswith("---\n") or raw.count("---\n") < 2:
            failures.append(f"{rel_md}: missing YAML frontmatter delimited by ---")
            continue
        _, head, body = raw.split("---\n", 2)
        try:
            meta = yaml.safe_load(head)
        except yaml.YAMLError as exc:
            failures.append(f"{rel_md}: invalid YAML frontmatter ({exc})")
            continue
        if not isinstance(meta, dict) or meta.get("name") != skill_dir.name:
            failures.append(f"{rel_md}: frontmatter `name` must equal folder name `{skill_dir.name}`")
        if not isinstance(meta.get("description"), str) or not meta["description"].strip():
            failures.append(f"{rel_md}: frontmatter missing non-empty `description`")
        if not body.strip():
            failures.append(f"{rel_md}: empty skill body")
        for ref_rel in _SKILL_REL_REF_RE.findall(body):
            if not (skill_dir / ref_rel).is_file():
                failures.append(f"{rel_md}: broken relative reference `{ref_rel}`")
        for doc_path in sorted(skill_dir.rglob("*.md")):
            doc_rel = doc_path.relative_to(root).as_posix()
            text = doc_path.read_text(encoding="utf-8")
            if _SKILL_LOCAL_PATH_RE.search(text):
                failures.append(f"{doc_rel}: contains a machine-local path")
            for lineno, line in enumerate(text.splitlines(), 1):
                low = line.lower()
                if _RETIRED_MODEL_RE.search(line):
                    if not any(tok in low for tok in ("never", "ban", "retired", "do not")):
                        failures.append(f"{doc_rel}:{lineno}: mentions retired `veo-3.1` outside a prohibition")
                if line.strip().lower() == "## about openclips.ai":
                    failures.append(f"{doc_rel}:{lineno}: contains marketing bloat `## About OpenClips.ai` (keep marketing in README)")
                if "byteplus_api_key" in low:
                    if not any(tok in low for tok in ("never", "no ", "zero", "do not", "without", "not required", "not needed")):
                        failures.append(f"{doc_rel}:{lineno}: requires `BYTEPLUS_API_KEY` (users must only need `OPENCLIPS_API_KEY`)")
                if "promote" in low and "1080p" in low and "same" in low and "run" in low:
                    failures.append(f"{doc_rel}:{lineno}: promises unshipped in-place `480p -> 1080p` Run promotion")
    return failures


def check_agent_tools(root: Path) -> list[str]:
    """The data files of the Agent Tools (ADR-0017) have their shape, and what is made from them is up to date."""
    if not (root / "tools.generated.json").is_file():
        return []
    from tools import agent_tools

    return agent_tools.faults(root) or [f"{rel}: out of date. Run `python tools/agent_tools.py`" for rel in agent_tools.stale(root)]


def main() -> int:
    failures = (
        check_secrets(ROOT)
        + check_v1_ban(ROOT)
        + check_plugin_skills(ROOT)
        + check_shipped_styles(ROOT)
        + check_style_words(ROOT)
        + check_films(ROOT)
        + check_guides(ROOT)
        + check_hook_rules(ROOT)
        + check_script_profiles(ROOT)
        + check_research_and_perf_rules(ROOT)
        + check_eval_suites(ROOT)
        + check_agent_tools(ROOT)
        + check_sheets(ROOT)
        + check_formats(ROOT)
        + check_registry(ROOT)
        + check_sizes(ROOT)
        + check_fonts(ROOT)
        + check_layouts(ROOT)
        + check_video_widgets(ROOT)
        + check_video_joins(ROOT)
        + check_static_catalog(ROOT)
        + check_core(ROOT)
        + check_package(ROOT)
        + check_plan(ROOT)
    )
    for f in failures:
        print(f"FAIL {f}")
    print("validate: ok" if not failures else f"validate: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
