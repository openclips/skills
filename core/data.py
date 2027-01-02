"""Platform data: what the platform ships for every user, and what holds no user content.
The core reads it and never names one piece of it. One file adds a piece, and one record a model.

All paths resolve through the shared deterministic three-tier asset-root resolver in
`adapters/paths.py` (`OPENCLIPS_DATA_DIR` -> repository checkout root -> bundled package data).
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import importlib
import json
import os
import re
from pathlib import Path

import yaml

from adapters import env as adapter_env, host as machine, paths
from core.answer import Refused, fault

DATA_DIR_ENV = paths.DATA_DIR_ENV
ROOT = paths.data_root()
PACKS = ROOT / "packs"
KIT = ROOT / "kit"                           # the renderer kit: static/video pages, layouts, fonts, sounds, vendor, models
VENDOR = KIT / "vendor"                      # offline runtime scripts loaded beside a page of the kit
STILL = "static"                             # the static renderer subtree (`kit/static/page.html` & `kit/static/layouts/`)
DESKTOP = (".ttf", ".otf")                   # the forms of a font file that both engines read
REGISTRY = ROOT / "config" / "models.yaml"   # the model registry: every model, price and limit
SLOT = "{line}"                              # where a sheet's layout takes the asset's own line
HOST_FILE = "config/host.yaml"               # one deployment's own facts, beside the registry; git ignores it
HOST = ROOT / HOST_FILE
DRAFT_TOOLS_ENV = "OPENCLIPS_DRAFT_TOOLS"   # "1" also offers the Agent Tools that are not tested yet
HOST_ENV = "OPENCLIPS_HOST"                  # names another file for them, when the checkout is not the place

_DEFAULT_PACKS = PACKS
_DEFAULT_KIT = KIT
_DEFAULT_VENDOR = VENDOR
_DEFAULT_REGISTRY = REGISTRY
_DEFAULT_HOST = HOST


def data_root() -> Path:
    """Resolve the active platform data root (env override -> checkout root -> bundled package data)."""
    return paths.data_root()


def packs_dir() -> Path:
    """Resolve the active Catalog directory (`packs/`), respecting monkeypatches and `OPENCLIPS_DATA_DIR`."""
    return PACKS if PACKS != _DEFAULT_PACKS else paths.packs_dir()


def kit_dir() -> Path:
    """Resolve the active Renderer Kit directory (`kit/`), respecting monkeypatches and `OPENCLIPS_DATA_DIR`."""
    return KIT if KIT != _DEFAULT_KIT else paths.kit_dir()


def registry_path() -> Path:
    """Resolve the active model registry YAML (`config/models.yaml`)."""
    return REGISTRY if REGISTRY != _DEFAULT_REGISTRY else paths.registry_path()


def static_dir() -> Path:
    """Resolve the static renderer directory (`kit/static/`)."""
    return kit_dir() / STILL


def static_page_path() -> Path:
    """Resolve the static frame HTML shell (`kit/static/page.html`)."""
    return static_dir() / "page.html"


def static_layouts_dir() -> Path:
    """Resolve the static Layouts directory (`kit/static/layouts/`)."""
    return static_dir() / "layouts"


def video_dir() -> Path:
    """Resolve the video Layouts directory (`kit/video/`)."""
    return kit_dir() / "video"


def video_widgets_dir() -> Path:
    """Resolve the reusable brand-neutral Video Widgets directory (`kit/video/widgets/`)."""
    return video_dir() / "widgets"


def video_joins_dir() -> Path:
    """Resolve the drawn joins between two shots (`kit/video/joins/`)."""
    return video_dir() / "joins"


def fonts_dir() -> Path:
    """Resolve the bundled desktop font shelf (`kit/fonts/`)."""
    return kit_dir() / "fonts"


def sounds_dir() -> Path:
    """Resolve the bundled sound effects directory (`kit/sounds/`)."""
    return kit_dir() / "sounds"


def vendor_dir() -> Path:
    """Resolve the offline browser vendor scripts directory (`kit/vendor/`)."""
    return VENDOR if VENDOR != _DEFAULT_VENDOR else kit_dir() / "vendor"


def models_dir() -> Path:
    """Resolve the local CV/ML models directory (`kit/models/`)."""
    return kit_dir() / "models"


def parse(path: Path) -> dict:
    """A file with a head between two --- lines: the settings of its head, and its text as `body`."""
    head, body = re.match(r"^---\n(.*?)\n---\n(.*)$", path.read_text(), re.S).groups()
    return {**yaml.safe_load(head), "body": body.strip()}


def styles() -> list[str]:
    """The names of the styles that the platform ships."""
    return sorted(p.parent.name for p in (packs_dir() / "styles").glob("*/style.md"))


def style(name: str) -> dict | None:
    """One shipped style: the settings of its head, and its words as `body`. None when it is not shipped."""
    path = packs_dir() / "styles" / name / "style.md"
    return parse(path) if name in styles() else None


def start_style() -> str:
    """The style a new board starts in: the one whose head says `start: true`."""
    starts = [name for name in styles() if style(name).get("start") is True]
    if len(starts) != 1:
        raise RuntimeError(f"platform data must hold one style with `start: true`; {packs_dir() / 'styles'} holds {len(starts)}")
    return starts[0]


def sheets() -> list[str]:
    """The kinds of asset that the platform has a sheet layout for."""
    return sorted(p.stem for p in (packs_dir() / "sheets").glob("*.md"))


def sheet(kind: str) -> dict | None:
    """The sheet of one kind of asset: its shape, and its layout words as `body`, which hold the
    slot for the asset's own line. None when the platform has no layout for that kind."""
    return parse(packs_dir() / "sheets" / f"{kind}.md") if kind in sheets() else None


def formats() -> list[str]:
    """The formats of the platform: the files of `packs/formats/` whose head says what kind of
    output they are."""
    return sorted(p.stem for p in (packs_dir() / "formats").glob("*.md") if "kind" in parse(p))


def format(name: str) -> dict | None:
    """One format of the platform: the rules of its head, and its text for the writer of a plan
    as `body`. None when the platform has no such format."""
    return parse(packs_dir() / "formats" / f"{name}.md") if name in formats() else None


def sizes() -> list[str]:
    """The sizes that have a record, each as `<platform>/<size>`."""
    return sorted(f"{path.stem}/{name}" for path in (packs_dir() / "sizes").glob("*.yaml")
                  for name in (yaml.safe_load(path.read_text()) or {}).get("sizes") or {})


def size(name: str) -> dict | None:
    """One size record, with its own name as `name`: its pixels, its shape, its safe box, what
    the platform covers, its smallest capital and its evidence. None when no record has that name."""
    platform, _, own = name.partition("/")
    if name not in sizes():
        return None
    record = yaml.safe_load((packs_dir() / "sizes" / f"{platform}.yaml").read_text())["sizes"][own]
    return {**record, "name": name}


def channels() -> list[str]:
    """Every canonical social channel slug declared in `packs/sizes/*.yaml`."""
    return sorted(path.stem for path in (packs_dir() / "sizes").glob("*.yaml"))


def channel(name: str) -> dict | None:
    """One declarative channel record (sizes + optional `post:` rules) resolved by slug or alias."""
    key = str(name or "").strip().lower()
    if not key:
        return None
    sizes_dir = packs_dir() / "sizes"
    for path in sorted(sizes_dir.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(doc, dict):
            continue
        stem = path.stem.lower()
        plat = str(doc.get("platform") or stem).strip().lower()
        aliases = [str(a).strip().lower() for a in (doc.get("aliases") or ()) if isinstance(a, str) and a.strip()]
        if key in (stem, plat, *aliases):
            return {**doc, "platform": plat, "slug": path.stem}
    return None


def _head(path: Path, mark: str) -> dict:
    """The head of a file of the kit: the JSON object of its first comment `<!--mark ... -->`."""
    found = re.search(rf"<!--{mark}\s*(\{{.*?\}})\s*-->", path.read_text(), re.S)
    return json.loads(found.group(1))


def layouts() -> list[str]:
    """The static layouts of the kit: each says where the parts of a panel stand."""
    return sorted(path.stem for path in static_layouts_dir().glob("*.html"))


def layout(name: str) -> dict | None:
    """One static layout: the settings of its head, with its style and its markup as `html`. None when
    the kit has no such layout."""
    if name not in layouts():
        return None
    path = static_layouts_dir() / f"{name}.html"
    return {**_head(path, "layout"), "html": re.sub(r"<!--.*?-->", "", path.read_text(), flags=re.S).strip()}


def page(name: str = STILL) -> dict:
    """One page of the kit (`kit/<name>/page.html`): the settings of its head (the kit's own values),
    and its text as `html`."""
    path = kit_dir() / name / "page.html"
    return {**_head(path, "page"), "html": path.read_text()}


def static_page() -> dict:
    """The static frame page of the kit (`kit/static/page.html`)."""
    return page(STILL)


def fonts() -> list[str]:
    """The fonts of the kit's shelf: every font that has a record."""
    return sorted(path.stem for path in fonts_dir().glob("*.yaml"))


def font(name: str) -> dict | None:
    """One font's record: its family and styles, its licence, the letters it covers, its source,
    its checksum and its nearest font on the shelf. None when the shelf has no such record."""
    return yaml.safe_load((fonts_dir() / f"{name}.yaml").read_text()) if name in fonts() else None


def sounds() -> list[str]:
    """The sound effect takes bundled in `kit/sounds/`."""
    return sorted(path.stem for path in sounds_dir().glob("*.wav"))


def sound(name: str) -> Path | None:
    """Path to one bundled sound effect `.wav` in `kit/sounds/`, or None if absent."""
    path = sounds_dir() / f"{name}.wav"
    return path if path.is_file() else None


def sound_catalog() -> list[dict]:
    """Structured metadata for bundled sound effects in `kit/sounds/` (`CATALOG.json` + `.wav` scan)."""
    available = sounds()
    by_name: dict[str, dict] = {}
    cat_path = sounds_dir() / "CATALOG.json"
    if cat_path.is_file():
        try:
            raw = json.loads(cat_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        entries = raw.get("sounds") if isinstance(raw, dict) else None
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or "").strip()
                if not name:
                    continue
                by_name[name] = {
                    "name": name,
                    "category": str(entry.get("category") or "other").strip() or "other",
                    "duration_s": entry.get("duration_s"),
                    "use": str(entry.get("use") or "").strip(),
                    "hit_s": entry.get("hit_s"),
                }
    return [
        by_name.get(name, {"name": name, "category": "other", "duration_s": None, "use": "", "hit_s": None})
        for name in available
    ]


def video_widgets() -> list[str]:
    """Slugs of all reusable brand-neutral video widgets shipped in `kit/video/widgets/`."""
    wdir = video_widgets_dir()
    if not wdir.is_dir():
        return []
    return sorted(
        path.stem for path in wdir.glob("*.yaml")
        if (wdir / f"{path.stem}.html").is_file()
    )


def video_widget(name: str) -> dict | None:
    """One video widget's schema metadata + HTML template, or None when absent."""
    if not isinstance(name, str) or name not in video_widgets():
        return None
    wdir = video_widgets_dir()
    meta = yaml.safe_load((wdir / f"{name}.yaml").read_text(encoding="utf-8")) or {}
    if not isinstance(meta, dict):
        return None
    html_text = (wdir / f"{name}.html").read_text(encoding="utf-8").strip()
    return {**meta, "widget": name, "html": html_text}


def video_joins() -> list[str]:
    """The joins that the Kit can draw over a cut (`kit/video/joins/`)."""
    folder = video_joins_dir()
    return sorted(path.stem for path in folder.glob("*.yaml") if (folder / f"{path.stem}.html").is_file()) if folder.is_dir() else []


def video_join(name: object) -> dict | None:
    """One join's record, or None when the Kit has none of that name."""
    if not isinstance(name, str) or name not in video_joins():
        return None
    return yaml.safe_load((video_joins_dir() / f"{name}.yaml").read_text(encoding="utf-8"))


def placeholder_video_widgets() -> list[str]:
    """Slugs of the bundled video widgets whose own record says `placeholder: true`: a generic
    drawing that stands in for the real subject, to be replaced by real media before delivery."""
    wdir = video_widgets_dir()
    found: list[str] = []
    for slug in video_widgets():
        meta = yaml.safe_load((wdir / f"{slug}.yaml").read_text(encoding="utf-8")) or {}
        if isinstance(meta, dict) and meta.get("placeholder") is True:
            found.append(slug)
    return found


def video_widget_summaries() -> list[dict]:
    """Compact schema metadata for every bundled video widget (excluding raw HTML templates)."""
    out: list[dict] = []
    for slug in video_widgets():
        meta = video_widget(slug)
        if not isinstance(meta, dict):
            continue
        item: dict = {
            "widget": slug,
            "title": str(meta.get("title") or slug),
            "what": str(meta.get("what") or ""),
            "when": str(meta.get("when") or ""),
        }
        if isinstance(meta.get("presets"), list) and meta["presets"]:
            item["presets"] = list(meta["presets"])
        if meta.get("placeholder") is True:   # a stand-in for the real subject, never a finished picture
            item["placeholder"] = True
        wvars = meta.get("vars")
        if isinstance(wvars, dict):
            compact_vars: dict = {}
            for key, spec in wvars.items():
                if not isinstance(spec, dict):
                    continue
                entry: dict = {"type": spec.get("type", "string"), "required": bool(spec.get("required", False))}
                if "default" in spec:
                    entry["default"] = spec["default"]
                if "enum" in spec:
                    entry["enum"] = list(spec["enum"])
                if spec.get("description"):
                    entry["description"] = str(spec["description"])
                compact_vars[key] = entry
            item["vars"] = compact_vars
        out.append(item)
    return out


def direction_axes() -> dict[str, dict]:
    """Declarative `direction` axes and choices discovered dynamically from `config/models.yaml`."""
    reg = registry() or {}
    merged: dict[str, dict] = {}
    sources: list[dict] = []
    profiles = reg.get("_profiles")
    if isinstance(profiles, dict) and isinstance(profiles.get("direction_axes"), dict):
        sources.append(profiles["direction_axes"])
    models_map = reg.get("models")
    if isinstance(models_map, dict):
        for rec in models_map.values():
            if not isinstance(rec, dict):
                continue
            prompt_prof = rec.get("prompt")
            if isinstance(prompt_prof, dict) and isinstance(prompt_prof.get("direction_axes"), dict):
                sources.append(prompt_prof["direction_axes"])
    for axes in sources:
        for axis_name, spec in axes.items():
            if not isinstance(spec, dict) or not isinstance(spec.get("choices"), dict):
                continue
            entry = merged.setdefault(axis_name, {"default": spec.get("default"), "choices": []})
            if not entry.get("default") and spec.get("default"):
                entry["default"] = spec["default"]
            for choice in spec["choices"]:
                if choice not in entry["choices"]:
                    entry["choices"].append(choice)
    return merged


def guides() -> list[str]:
    """The names of the creative guides in `packs/guides/`."""
    return sorted(path.stem for path in (packs_dir() / "guides").glob("*.md"))


def guide(name: str) -> dict:
    """One guide of platform data: the settings of its head, and the words that a model reads as `body`."""
    return parse(packs_dir() / "guides" / f"{name}.md")


def _static_yaml(stem: str) -> dict:
    """Load one declarative YAML document from `packs/static/<stem>.yaml`."""
    path = packs_dir() / "static" / f"{stem}.yaml"
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def static_presets_doc() -> dict:
    """Complete declarative static preset catalog (`packs/static/presets.yaml`)."""
    return _static_yaml("presets")


def static_presets() -> list[str]:
    """Every static preset slug declared in `packs/static/presets.yaml`."""
    presets = static_presets_doc().get("presets") or {}
    return sorted(presets) if isinstance(presets, dict) else []


def static_preset(name: str) -> dict | None:
    """One declarative static preset record with its own `id`, or None if unknown."""
    presets = static_presets_doc().get("presets") or {}
    raw = presets.get(name) if isinstance(presets, dict) else None
    return {**raw, "id": name} if isinstance(raw, dict) else None


def static_archetypes() -> dict:
    """Declarative static archetype mapping, look cues, and compose rules (`packs/static/archetypes.yaml`)."""
    return _static_yaml("archetypes")


def static_verticals_doc() -> dict:
    """Complete declarative vertical Creative Director briefs (`packs/static/verticals.yaml`)."""
    return _static_yaml("verticals")


def static_verticals() -> list[str]:
    """Every static vertical slug declared in `packs/static/verticals.yaml`."""
    verts = static_verticals_doc().get("verticals") or {}
    return sorted(verts) if isinstance(verts, dict) else []


def static_vertical(name: str) -> dict | None:
    """One declarative vertical Creative Director brief with its own `id`, or None if unknown."""
    verts = static_verticals_doc().get("verticals") or {}
    raw = verts.get(name) if isinstance(verts, dict) else None
    return {**raw, "id": name} if isinstance(raw, dict) else None


def static_copy_rules() -> dict:
    """Declarative copy/CTA bans, BHS ijekavian dialect guards, and visual verify rubric."""
    return _static_yaml("copy_rules")


def _pack_yaml(*parts: str) -> dict:
    """Load one declarative YAML mapping under `packs/`."""
    path = packs_dir().joinpath(*parts)
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def hook_rules() -> dict:
    """Declarative video hook, script craft, copy-test, and continuity rules (`packs/guides/hook_rules.yaml`)."""
    return _pack_yaml("guides", "hook_rules.yaml")


def script_profiles() -> list[str]:
    """Every declarative script studio profile slug under `packs/scripts/`."""
    folder = packs_dir() / "scripts"
    return sorted(p.stem for p in folder.glob("*.yaml")) if folder.is_dir() else []


def script_profile(name: str) -> dict | None:
    """One declarative script profile (`packs/scripts/<name>.yaml`), or None if absent."""
    if name not in script_profiles():
        return None
    doc = _pack_yaml("scripts", f"{name}.yaml")
    return {**doc, "id": name} if doc else None


def research_rules() -> dict:
    """Declarative Account research, viral/ad scoring, VOC, demand, and idea bank rules (`packs/research/rules.yaml`)."""
    return _pack_yaml("research", "rules.yaml")


def perf_rules() -> dict:
    """Declarative post-publish KPI schema, duration bands, and diagnostic rules (`packs/perf/rules.yaml`)."""
    return _pack_yaml("perf", "rules.yaml")


def eval_suites() -> list[Path]:
    """All declarative eval suite JSON files under `packs/evals/`."""
    folder = packs_dir() / "evals"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def _agent_tool_dirs() -> list[Path]:
    """Where the Agent Tools lie. One that has not passed its live test is in `drafts/`, which no release and no package
    holds. Only whoever builds or tests it asks for the drafts, with `OPENCLIPS_DRAFT_TOOLS=1`."""
    drafts = [ROOT / "drafts" / "agent-tools"] if os.environ.get(DRAFT_TOOLS_ENV, "").strip() == "1" else []
    return [packs_dir() / "agent-tools", *drafts]


def work_of(name: str):
    """The module in `adapters/` that does the work of an Agent Tool, by the `work` of its data file."""
    return importlib.import_module(f"adapters.{name}")


def agent_tools() -> list[dict]:
    """Every Agent Tool that the platform ships (ADR-0017), in the order of its data."""
    found = [yaml.safe_load(path.read_text(encoding="utf-8")) for folder in _agent_tool_dirs() for path in sorted(folder.glob("*.yaml"))]
    drafts = len(_agent_tool_dirs()) > 1
    return sorted((tool for tool in found if drafts or tool["status"] == "tested"), key=lambda tool: (tool["order"], tool["slug"]))


def agent_tool(slug: str) -> dict | None:
    return next((tool for tool in agent_tools() if tool["slug"] == slug), None)


@lru_cache(maxsize=2)
def _parsed_registry(source: str) -> dict:
    """Only public model data is cached. Never cache credentials or host overrides."""
    return yaml.safe_load(source)


def registry() -> dict:
    """Read current bytes on every call, parse once, and isolate mutable caller copies."""
    return deepcopy(_parsed_registry(registry_path().read_text()))


def task(name: str) -> dict:
    """One named use of a kind of job: its `kind`, and the model that does it when nobody chose."""
    return registry()["tasks"][name]


def provider_missing_keys(provider_name: str) -> list[str]:
    """Environment variable names missing for `provider_name`, read from the model registry."""
    providers_map = registry().get("providers") or {}
    spec = providers_map.get(provider_name) if isinstance(providers_map, dict) else None
    keys = list((spec or {}).get("keys") or ()) if isinstance(spec, dict) else []
    return adapter_env.missing(keys)


def provider_ready(provider_name: str) -> bool:
    """Whether every credential key declared for `provider_name` in the registry is configured."""
    if not provider_name:
        return False
    return len(provider_missing_keys(provider_name)) == 0


def providers_status() -> dict[str, dict]:
    """Read-only readiness status of every provider declared in the registry (never returns secret values)."""
    reg = registry() or {}
    providers_map = reg.get("providers") or {}
    models_map = reg.get("models") or {}
    out: dict[str, dict] = {}
    for pname, spec in sorted(providers_map.items()):
        keys = list((spec or {}).get("keys") or ()) if isinstance(spec, dict) else []
        miss = adapter_env.missing(keys)
        kinds = sorted({
            kind
            for rec in models_map.values()
            if isinstance(rec, dict) and rec.get("provider") == pname and rec.get("only_for") != "agent-tools"
            for kind in (rec.get("does") or ())
        })
        out[pname] = {
            "ready": len(miss) == 0,
            "missing_keys": miss,
            "configured_keys": [k for k in keys if k not in miss],
            "capabilities": kinds,
        }
    return out


def default_model(task_name: str, *, field: str = "default") -> str:
    """Choose the default model for `task_name`, falling back to the first configured fallback model
    declared under `tasks.<task_name>.fallbacks` when the primary default's provider keys are missing.

    If no candidate's provider is configured, returns the declared primary default so downstream
    preflight checks report the missing keys cleanly before any approval.
    """
    t = task(task_name)
    primary = t.get(field) or t["default"]
    candidates = [primary]
    for fb in t.get("fallbacks") or ():
        if isinstance(fb, str) and fb and fb not in candidates:
            candidates.append(fb)
    models_map = registry().get("models") or {}
    for cand in candidates:
        rec = models_map.get(cand)
        if isinstance(rec, dict) and provider_ready(str(rec.get("provider") or "")):
            return cand
    return primary


def host() -> dict:
    """One deployment's own facts, from the host's file: for a model, the account's own id of it
    (`models.<name>.api_id`), as the id itself or as `{env: NAME}`, the name of a variable of the
    environment that holds it. The file lies outside git, and so does the id. No file: no facts."""
    default_host = HOST if HOST != _DEFAULT_HOST else data_root() / HOST_FILE
    path = Path(os.environ.get(HOST_ENV) or default_host)
    if not path.is_file():
        return {}
    try:
        found = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError:
        found = None
    models_ = found.get("models") if isinstance(found, dict) else None
    good = isinstance(found, dict) and isinstance(models_ or {}, dict) and all(
        isinstance(own, dict) and (isinstance(own.get("api_id"), str) or (
            isinstance(own.get("api_id"), dict) and isinstance(own["api_id"].get("env"), str)))
        for own in (models_ or {}).values())
    if not good:
        raise Refused(fault("machine", "host", "the host's own file holds `models: {<model>: {api_id: <id>}}`, or "
                            "`{api_id: {env: <NAME>}}`", path.name,
                            f"Repair {path.name} of this host, or remove it: `config/host.example.yaml` of the platform's checkout "
                            "shows its form."))
    return found


def own_id(name: str) -> str | None:
    """The account's own id of a model, when the host has one: the id in its file, or the value
    of the variable that the file names, read where the host keeps its keys (`host.setting`).
    None when the file names none, or the variable is not set."""
    own = ((host().get("models") or {}).get(name) or {}).get("api_id")
    found = machine.setting(own["env"]) if isinstance(own, dict) else own or ""
    return found.strip() or None


def model(name: str) -> dict | None:
    """One model's record, with its own name as `name`. None when the registry has no such model.
    When the host names the account's own id of the model, the record carries it as the id that a
    request goes to (`api_id`, and `own_id`), and keeps the registry's as `public_id`."""
    record = (registry().get("models") or {}).get(name)
    if not record:
        return None
    own = own_id(name)
    return {**record, "name": name, **({"api_id": own, "own_id": own, "public_id": record.get("api_id")} if own else {})}


def models(kind: str) -> list[str]:
    """Models to suggest for this kind. An untested generation requires an explicit name."""
    return sorted(name for name, record in (registry().get("models") or {}).items()
                  if kind in (record.get("does") or ()) and record.get("generation_status") != "untested")


def adapter(record: dict):
    """The one file that talks to a model's provider. The registry names it, and no code does."""
    return importlib.import_module(f"adapters.providers.{record['provider']}")
