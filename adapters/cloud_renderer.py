"""Cloud Linux render-worker manifest and the hosted OpenClips render client (`media/renders/`).

Pure adapter: zero imports from `core/`. Engine names and pinned versions are sourced exclusively
from `adapters.video_engine` and `adapters.renderer` (never duplicated), and all HTTP traffic passes
through `adapters.network` after strict SSRF URL validation (`adapters.network.validate_url`).

The hosted render service turns one HyperFrames page into a library video or a PNG still:

| Call | Route under `/api/workspaces/{ws}/media/renders/` | Money |
|---|---|---|
| `check_remote` | `POST check/` | free: lints the page, renders nothing |
| `preview_remote_cost` | `POST preview_cost/` | free: the price and the workspace balance |
| `render_remote` | `POST ` (once), then `GET {render_id}/?waitS=` | **paid per render unit** |
| `resume_remote` | `GET {render_id}/?waitS=` | free: fetches a render that was already started |

`render_remote` is the one paid call here. It never runs without `expected_credits`: the price that a
person approved after a free `preview_remote_cost` Estimate (with `composition_leaves` naming every
file that leaves the machine). The service refuses any other price (`409 price_changed`) and does
nothing. No step of `core/` calls it yet, so whoever wires it in passes the Money Gate first; local
rendering stays free. The API key never appears in a message or an exception of this module.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path

import yaml

from adapters import network, personal, providers, renderer, video_engine
from adapters.providers import openclips_api

USER_AGENT = "openclips/2.0"
CONTAINER_FONTS_PATH = "/app/kit/fonts"
DESKTOP_FONT_EXTS = frozenset({".ttf", ".otf"})

# The live render contract (`POST /api/workspaces/{ws}/media/renders/`), read from the public API
# description on 2026-12-21. A request outside these limits is refused here, before any network call.
HOSTED_URL = "https://mcp.openclips.ai"   # the hosted OAuth connector: it also spends plan and bonus credits
MAX_FILES = 200
MAX_PATH_CHARS = 200
MIN_SIDE, MAX_SIDE = 240, 3840
FPS_CHOICES = (15, 24, 25, 30, 60)
MIN_DURATION_S, MAX_DURATION_S = 0.5, 600.0
QUALITIES = ("draft", "standard")
OUTPUTS = ("mp4", "png")
MAX_SNAPSHOTS = 12
MAX_WAIT_S = 20.0            # the longest the service holds one status read (`?waitS=`)
MAX_FONT_FAMILY_CHARS = 64
FILE_SOURCES = ("text", "url", "creativeId", "avatarId")
TEXT_EXTS = frozenset({".html", ".htm", ".css", ".js", ".mjs", ".json", ".svg", ".txt", ".vtt"})
REMOTE_RUNNING = frozenset({"authoring", "running"})
REMOTE_DONE = frozenset({"done"})
REMOTE_FAILED = frozenset({"failed"})
LINT_LINES_SHOWN = 20        # how many lint lines an error message quotes verbatim
LINT_LINE_CHARS = 300

_BODY_KEYS = ("files", "entry", "width", "height", "fps", "durationS", "quality", "include", "googleFonts",
              "audio", "snapshotAt", "coverAtS", "output", "stillAtS", "name")
_WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class RemoteRenderError(video_engine.EngineError):
    """A hosted render that was refused, failed or could not be followed, with an actionable `fix`.

    `uncertain` is true when the service may have started (and held credits for) the render although
    this call cannot prove it. Such a render is never started again blindly: it is looked up, and
    fetched with `resume_remote` once its `render_id` is known.
    """

    def __init__(self, why: str, fix: str = "", *, status: int | None = None, code: str = "", uncertain: bool = False,
                 render_id: int | None = None, lint: list[str] | None = None, credits: int | None = None):
        super().__init__(why, fix)
        self.status = status
        self.code = code
        self.uncertain = uncertain
        self.render_id = render_id
        self.lint = list(lint or ())
        self.credits = credits


# --- the Linux worker's manifest ----------------------------------------------------------------

def worker_manifest(*, fonts_dir: Path | None = None) -> dict:
    """Build the deterministic Linux cloud render-worker specification and verify the kit font shelf.

    Scans `fonts_dir` (defaulting to `video_engine.kit_fonts_dir()`) for `*.yaml` font records, checks
    every bundled `.ttf`/`.otf` file's existence and SHA-256 digest, and declares pinned engine
    versions alongside the zero-machine-font container invariant.
    """
    shelf = Path(fonts_dir) if fonts_dir is not None else video_engine.kit_fonts_dir()
    shelf_resolved = shelf.resolve()
    fonts: list[dict] = []

    if shelf.is_dir():
        for yaml_path in sorted(shelf.glob("*.yaml")):
            rec = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
            if not isinstance(rec, dict):
                rec = {}
            font_id = str(rec.get("font") or yaml_path.stem)
            family = str(rec.get("family") or "")
            file_name = str(rec.get("file") or "")
            expected_sha = str(rec.get("sha256") or "").strip().lower()

            present = False
            actual_sha = ""
            sha256_ok = False
            if file_name and Path(file_name).suffix.lower() in DESKTOP_FONT_EXTS:
                candidate = (shelf / file_name).resolve()
                try:
                    candidate.relative_to(shelf_resolved)
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    present = True
                    actual_sha = hashlib.sha256(candidate.read_bytes()).hexdigest()
                    sha256_ok = bool(expected_sha) and actual_sha == expected_sha

            fonts.append({
                "font": font_id,
                "family": family,
                "file": file_name,
                "sha256": actual_sha or expected_sha,
                "present": present,
                "sha256_ok": sha256_ok,
            })

    fonts.sort(key=lambda entry: entry["font"])
    all_verified = bool(fonts) and all(f["present"] and f["sha256_ok"] for f in fonts)

    return {
        "worker_schema": 1,
        "os": "linux",
        "engines": {
            "default": {
                "name": video_engine.EFFECTCRAFT_TOOL,
                "version": video_engine.EFFECTCRAFT_VERSION,
            },
            "html_fallback": {
                "name": renderer.ENGINE,
                "version": renderer.VERSION,
            },
        },
        "font_shelf": {
            "env_var": "EFFECTCRAFT_FONT_DIRS",
            "container_path": CONTAINER_FONTS_PATH,
            "machine_fonts_allowed": False,
            "fonts": fonts,
        },
        "all_fonts_verified": all_verified,
    }


# --- the render request: checked here, before anything leaves -----------------------------------

def _bad(why: str, fix: str) -> video_engine.EngineError:
    return video_engine.EngineError(why, fix)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _positive_id(value: object, field: str) -> int:
    """A library id as the service takes it: a whole number above zero."""
    if isinstance(value, bool) or value is None:
        raise _bad(f"`{field}` must be a positive whole number; got {value!r}.", f"Pass the library id as `{field}`.")
    raw = str(value).strip()
    if not re.fullmatch(r"[1-9][0-9]{0,18}", raw):
        raise _bad(f"`{field}` must be a positive whole number; got {value!r}.", f"Pass the library id as `{field}`.")
    return int(raw)


def _safe_rel(path: object, field: str) -> str:
    """A path inside the page's own folder, as the service serves it: relative, with forward slashes."""
    raw = path.strip() if isinstance(path, str) else ""
    fix = "Use a relative path with forward slashes inside the page's folder, such as `assets/logo.png`."
    if not raw:
        raise _bad(f"`{field}` must be a non-empty relative path.", fix)
    if len(raw) > MAX_PATH_CHARS:
        raise _bad(f"`{field}` is longer than {MAX_PATH_CHARS} characters: {raw[:60]}...", "Shorten the file's path.")
    parts = raw.split("/")
    if "\\" in raw or "\x00" in raw or raw.startswith("/") or _DRIVE_RE.match(raw) or any(p in ("", ".", "..") for p in parts):
        raise _bad(f"`{field}` leaves the page's folder or is not a clean relative path: {raw!r}.", fix)
    return raw


def _clean_file(entry: object, at: int) -> dict:
    where = f"files[{at}]"
    if not isinstance(entry, dict):
        raise _bad(f"`{where}` must be an object with `path` and one source.",
                   "Give each file as {path, text | url | creativeId | avatarId}.")
    unknown = sorted(set(entry) - {"path", *FILE_SOURCES})
    if unknown:
        raise _bad(f"`{where}` holds unknown field(s): {', '.join(unknown)}.",
                   "Give each file as {path, text | url | creativeId | avatarId}.")
    path = _safe_rel(entry.get("path"), f"{where}.path")
    given = [key for key in FILE_SOURCES if entry.get(key) is not None]
    if len(given) != 1:
        raise _bad(f"`{where}` ({path}) needs exactly one source; got {len(given)} ({', '.join(given) or 'none'}).",
                   "Give exactly one of `text`, `url`, `creativeId` or `avatarId` for each file.")
    source = given[0]
    value = entry[source]
    if source == "text":
        if not isinstance(value, str):
            raise _bad(f"`{where}.text` must be a string.", "Pass the file's text, or use `url` for a binary file.")
    elif source == "url":
        try:
            value = network.validate_url(value.strip() if isinstance(value, str) else "")
        except network.UnsafeURL as no:
            raise _bad(f"`{where}.url` is not a public https address: {no}",
                       "Upload the file first and pass the public https address that the upload returns.") from None
    else:
        value = _positive_id(value, f"{where}.{source}")
    return {"path": path, source: value}


def _time_in(value: object, field: str, duration_s: float) -> float:
    if not _is_number(value) or not 0.0 <= float(value) <= duration_s:
        raise _bad(f"`{field}` must be a time between 0 and the render's {duration_s:g} s; got {value!r}.",
                   f"Pick a time inside the film for `{field}`.")
    return round(float(value), 3)


def _normalise(body: object) -> dict:
    """The render body as the service takes it, with every default written out. Raises
    `EngineError` for anything the service would refuse; nothing is sent."""
    if not isinstance(body, dict):
        raise _bad("A cloud render request must be an object.", "Build it with `build_render_request`.")
    if "expectedCredits" in body:
        raise _bad("`expectedCredits` does not belong in the request body.",
                   "Pass the approved price as `expected_credits=` to `render_remote`.")
    unknown = sorted(set(body) - set(_BODY_KEYS))
    if unknown:
        raise _bad(f"Unknown cloud render field(s): {', '.join(unknown)}.", f"Use only: {', '.join(_BODY_KEYS)}.")

    raw_files = body.get("files")
    if not isinstance(raw_files, (list, tuple)) or not raw_files:
        raise _bad("`files` must list at least one file of the page.",
                   "Bundle the composition folder with `bundle_composition`, or pass [{path, text}].")
    if len(raw_files) > MAX_FILES:
        raise _bad(f"`files` holds {len(raw_files)} files; the render service takes at most {MAX_FILES}.",
                   "Remove unused assets, or add large media to the library and name it by `creativeId`.")
    files = [_clean_file(entry, at) for at, entry in enumerate(raw_files)]
    paths = [f["path"] for f in files]
    repeated = sorted({p for p in paths if paths.count(p) > 1})
    if repeated:
        raise _bad(f"`files` names the same path more than once: {', '.join(repeated)}.", "Give each path once.")
    entry = _safe_rel(body.get("entry", "index.html"), "entry")
    if entry not in paths:
        raise _bad(f"`entry` ({entry}) is not among `files`.", "Add the page itself to `files`, or correct `entry`.")

    sides = {}
    for key, default in (("width", 1920), ("height", 1080)):
        side = body.get(key, default)
        if isinstance(side, bool) or not isinstance(side, int) or not MIN_SIDE <= side <= MAX_SIDE or side % 2:
            raise _bad(f"`{key}` must be an even whole number of pixels from {MIN_SIDE} to {MAX_SIDE}; got {side!r}.",
                       f"Use an even `{key}`, such as 1080 or 1920.")
        sides[key] = side
    fps = body.get("fps", 30)
    if isinstance(fps, bool) or fps not in FPS_CHOICES:
        raise _bad(f"`fps` must be one of {', '.join(map(str, FPS_CHOICES))}; got {fps!r}.", "Use 30 unless the film needs another rate.")
    duration = body.get("durationS")
    if not _is_number(duration) or not MIN_DURATION_S <= float(duration) <= MAX_DURATION_S:
        raise _bad(f"`durationS` must be between {MIN_DURATION_S:g} and {MAX_DURATION_S:g} seconds; got {duration!r}.",
                   "Pass the film's length in seconds. Split a longer film into parts.")
    duration_s = round(float(duration), 3)
    quality = body.get("quality", QUALITIES[0])
    if quality not in QUALITIES:
        raise _bad(f"`quality` must be one of {', '.join(QUALITIES)}; got {quality!r}.",
                   "Use `standard` for a final film and `draft` for a quick look.")
    output = body.get("output", OUTPUTS[0])
    if output not in OUTPUTS:
        raise _bad(f"`output` must be one of {', '.join(OUTPUTS)}; got {output!r}.", "Use `mp4` for a film or `png` for one still.")

    clean: dict = {"files": files, "entry": entry, **sides, "fps": int(fps), "durationS": duration_s,
                   "quality": quality, "output": output}

    still = body.get("stillAtS")
    if output == "png":
        if still is None:
            raise _bad("A `png` render needs `stillAtS`: the moment of the page that the still shows.",
                       "Pass `still_at_s` inside the page's duration.")
        clean["stillAtS"] = _time_in(still, "stillAtS", duration_s)
    elif still is not None:
        raise _bad("`stillAtS` belongs to a `png` render only.", "Leave `stillAtS` out, or set `output` to `png`.")

    include = body.get("include")
    if include is not None:
        if not isinstance(include, (list, tuple)) or not all(isinstance(i, str) and i.strip() for i in include):
            raise _bad("`include` must list library names, such as `gsap` or `fonts`.",
                       "Pass names that the render service's libraries listing offers.")
        if include:
            clean["include"] = list(dict.fromkeys(i.strip() for i in include))

    faces = body.get("googleFonts")
    if faces is not None:
        if not isinstance(faces, (list, tuple)):
            raise _bad("`googleFonts` must be a list of {family, weight, style}.", "Pass one object for each face.")
        fonts = []
        for at, face in enumerate(faces):
            where = f"googleFonts[{at}]"
            if not isinstance(face, dict) or set(face) - {"family", "weight", "style"}:
                raise _bad(f"`{where}` must be an object of `family`, `weight` and `style` only.",
                           "Pass {family, weight (default 400), style (normal or italic)}.")
            family = face.get("family").strip() if isinstance(face.get("family"), str) else ""
            if not family or len(family) > MAX_FONT_FAMILY_CHARS:
                raise _bad(f"`{where}.family` must be a font family name of 1 to {MAX_FONT_FAMILY_CHARS} characters.",
                           "Write the family exactly as the font service names it.")
            weight = face.get("weight", 400)
            if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 1000:
                raise _bad(f"`{where}.weight` must be a whole number from 1 to 1000; got {weight!r}.", "Use a weight such as 400 or 700.")
            style = face.get("style", "normal")
            if style not in ("normal", "italic"):
                raise _bad(f"`{where}.style` must be `normal` or `italic`; got {style!r}.", "Use `normal` or `italic`.")
            fonts.append({"family": family, "weight": weight, "style": style})
        if fonts:
            clean["googleFonts"] = fonts

    audio = body.get("audio")
    if audio is not None:
        if not isinstance(audio, dict) or set(audio) - {"creativeId", "gainDb"}:
            raise _bad("`audio` must be an object of `creativeId` and optional `gainDb`.",
                       "Add the audio to the library first and pass its `creativeId`.")
        track: dict = {"creativeId": _positive_id(audio.get("creativeId"), "audio.creativeId")}
        if audio.get("gainDb") is not None:
            if not _is_number(audio["gainDb"]):
                raise _bad(f"`audio.gainDb` must be a number of decibels; got {audio['gainDb']!r}.", "Pass a gain such as -6.")
            track["gainDb"] = float(audio["gainDb"])
        clean["audio"] = track

    snaps = body.get("snapshotAt")
    if snaps is not None:
        if not isinstance(snaps, (list, tuple)):
            raise _bad("`snapshotAt` must be a list of times in seconds.", "Pass up to 12 times inside the film.")
        if len(snaps) > MAX_SNAPSHOTS:
            raise _bad(f"`snapshotAt` holds {len(snaps)} times; the render service takes at most {MAX_SNAPSHOTS}.",
                       f"Keep the {MAX_SNAPSHOTS} moments that matter most.")
        if snaps:
            clean["snapshotAt"] = [_time_in(at_s, f"snapshotAt[{at}]", duration_s) for at, at_s in enumerate(snaps)]

    if body.get("coverAtS") is not None:
        clean["coverAtS"] = _time_in(body["coverAtS"], "coverAtS", duration_s)
    if body.get("name") is not None:
        name = body["name"].strip() if isinstance(body["name"], str) else ""
        if not name:
            raise _bad("`name` must be a non-empty library name.", "Leave `name` out, or pass a short title.")
        clean["name"] = name[:MAX_PATH_CHARS]
    return clean


def build_render_request(
    files: list[dict] | tuple[dict, ...],
    *,
    duration_s: float,
    entry: str = "index.html",
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
    quality: str = "draft",
    output: str = "mp4",
    include: list[str] | tuple[str, ...] | None = None,
    google_fonts: list[dict] | tuple[dict, ...] | None = None,
    audio: dict | None = None,
    snapshot_at: list[float] | tuple[float, ...] | None = None,
    cover_at_s: float | None = None,
    still_at_s: float | None = None,
    name: str | None = None,
) -> dict:
    """Build and check one render body for the hosted render service. Sends nothing.

    `files` lists the page and everything it loads, each as `{path, text | url | creativeId |
    avatarId}` (`bundle_composition` makes the list from a local composition folder). The body
    carries every default explicitly, so its `request_digest` names exactly what is rendered.
    `quality` follows the service's own default (`draft`): pass `standard` for a final film.
    Raises `video_engine.EngineError` with a `fix` for anything the service would refuse.
    """
    body: dict = {"files": list(files) if isinstance(files, (list, tuple)) else files, "entry": entry, "width": width,
                  "height": height, "fps": fps, "durationS": duration_s, "quality": quality, "output": output}
    for key, value in (("include", include), ("googleFonts", google_fonts), ("audio", audio), ("snapshotAt", snapshot_at),
                       ("coverAtS", cover_at_s), ("stillAtS", still_at_s), ("name", name)):
        if value is not None:
            body[key] = list(value) if isinstance(value, tuple) else value
    return _normalise(body)


def request_digest(body: dict) -> str:
    """The SHA-256 of a render body in its one canonical form: what an approval and the
    `Idempotency-Key` of the paid request name."""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


# --- a local composition folder as `files` ------------------------------------------------------

def _composition_files(folder: Path | str, entry: str) -> list[tuple[str, Path]]:
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise _bad(f"The composition folder does not exist: {folder}", "Build the composition first, then bundle its folder.")
    root = root.resolve()
    entry_rel = _safe_rel(entry, "entry")
    found: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if any(part.startswith(".") for part in rel.split("/")) or path.is_dir():
            continue   # hidden files of the machine are never part of the page
        real = path.resolve()
        try:
            real.relative_to(root)
        except ValueError:
            raise _bad(f"`{rel}` points outside the composition folder.",
                       "Copy the file into the folder: a link out of it is never followed.") from None
        if not real.is_file():
            continue
        found.append((_safe_rel(rel, f"file `{rel[:80]}`"), real))
    if entry_rel not in [rel for rel, _ in found]:
        raise _bad(f"The composition folder holds no `{entry_rel}`.", "Name the page that the render opens in `entry`.")
    if len(found) > MAX_FILES:
        raise _bad(f"The composition folder holds {len(found)} files; the render service takes at most {MAX_FILES}.",
                   "Remove unused assets, or add large media to the library and name it by `creativeId`.")
    found.sort(key=lambda item: (item[0] != entry_rel, item[0]))   # the page first, then the rest by path
    return found


def _read_asset(rel: str, path: Path) -> tuple[bytes, str | None, dict]:
    """One file of a composition: its bytes, its text when it goes inline, and how it leaves."""
    blob = personal.clip(path)[0] if personal.is_clip(path) else personal.picture(path.read_bytes())
    text = None
    if path.suffix.lower() in TEXT_EXTS:
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            text = None   # not text after all: it is uploaded as it is
    leave = {"path": rel, "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
             "as": "text" if text is not None else "upload",
             "content_type": network.media_type(path) if text is None else "text/plain; charset=utf-8"}
    return blob, text, leave


def composition_leaves(folder: Path | str, *, entry: str = "index.html") -> list[dict]:
    """Every file of a local composition that a hosted render sends off the machine, each as
    `{path, sha256, bytes, as, content_type}` (`as`: inline `text`, or `upload`). Free and local:
    nothing is read by anyone else. An Estimate shows this list before any upload."""
    return [_read_asset(rel, path)[2] for rel, path in _composition_files(folder, entry)]


def bundle_composition(
    folder: Path | str,
    *,
    entry: str = "index.html",
    upload=None,
    leaves: list[dict] | None = None,
    base_url: str | None = None,
    auth_token: str | None = None,
    workspace_id: str | None = None,
) -> list[dict]:
    """Turn a local HyperFrames composition folder into the `files` of a render body.

    Text assets (`.html`, `.css`, `.js`, `.mjs`, `.json`, `.svg`, `.txt`, `.vtt`) go inline as
    `text`. Every other file (fonts, pictures, video, audio) is uploaded once through
    `upload(data, content_type, filename) -> https url` and named by that address; the default
    uploads to the workspace's presigned storage with the configured API key. Uploading sends the
    file off the machine, so disclose `composition_leaves` first. When `leaves` is a list, the same
    records are appended to it as each file leaves. Hidden files are skipped, a link out of the
    folder is refused, and so is a folder of more than 200 files, before anything is uploaded.
    """
    found = _composition_files(folder, entry)
    files: list[dict] = []
    uploaded: dict[str, str] = {}
    send = upload
    for rel, path in found:
        blob, text, leave = _read_asset(rel, path)
        if text is not None:
            files.append({"path": rel, "text": text})
        else:
            if send is None:   # resolved only when a binary file is there: a page of text alone opens no connection
                send = _workspace_upload(base_url, auth_token, workspace_id)
            if leave["sha256"] not in uploaded:
                try:
                    got = send(blob, leave["content_type"], path.name)
                except video_engine.EngineError:
                    raise
                except Exception as exc:   # nothing paid has started: say which file, and why
                    raise _bad(f"Uploading `{rel}` for the cloud render failed: {type(exc).__name__}: {exc}",
                               "Check the connection and the API key, then bundle again. Nothing was rendered.") from None
                try:
                    uploaded[leave["sha256"]] = network.validate_url(got.strip() if isinstance(got, str) else "")
                except network.UnsafeURL:
                    raise _bad(f"Uploading `{rel}` returned no public https address.",
                               "Use an upload that answers with the file's public https address.") from None
            files.append({"path": rel, "url": uploaded[leave["sha256"]]})
        if leaves is not None:
            leaves.append(leave)
    return files


def _workspace_upload(base_url: str | None, auth_token: str | None, workspace_id: str | None):
    """The default upload of a binary asset: the workspace's presigned storage, with the API key."""
    base, headers, ws = _connect(base_url, auth_token, workspace_id)

    def send(data: bytes, content_type: str, filename: str) -> str:
        return openclips_api.upload_reference(base, headers, ws, data, content_type, filename)

    return send


# --- the wire -----------------------------------------------------------------------------------

def _connect(base_url: str | None, auth_token: str | None, workspace_id: str | None) -> tuple[str, dict[str, str], str]:
    """`(base, headers, workspace)` of one call. What the caller leaves out comes from the
    configured API key (`adapters.env`); the base address is always checked for SSRF."""
    env_base = env_headers = None
    if base_url is None or auth_token is None:
        try:
            env_base, env_headers = openclips_api._auth()
        except providers.Refused as no:
            raise _bad(f"Cloud render is not configured: {no}",
                       "Set OPENCLIPS_API_KEY, or render locally for $0.00.") from None
    base = network.validate_url(str(base_url) if base_url is not None else env_base).rstrip("/")
    token = str(auth_token).strip() if auth_token is not None else str(env_headers.get("X-Auth-Token") or "").strip()
    if not token:
        raise _bad("Cloud render auth_token is empty.", "Configure OPENCLIPS_API_KEY or pass a valid X-Auth-Token.")
    headers = {"X-Auth-Token": token, "User-Agent": USER_AGENT}
    if workspace_id is None:
        try:
            workspace_id = openclips_api.discover_workspace(headers, base)
        except providers.Refused as no:
            raise _bad(f"Cloud render could not resolve the workspace: {no}",
                       "Check OPENCLIPS_API_KEY, or set OPENCLIPS_WORKSPACE_ID.") from None
        except (network.HttpError, *network.TRANSIENT, OSError, ValueError) as exc:
            raise _bad(f"Cloud render could not resolve the workspace: {type(exc).__name__}: {exc}",
                       "Check the connection, or set OPENCLIPS_WORKSPACE_ID. Nothing was rendered.") from None
    ws = str(workspace_id or "").strip()
    if not _WORKSPACE_ID_RE.fullmatch(ws):
        raise _bad(f"Invalid workspace_id for cloud render: {workspace_id!r}",
                   "Pass a valid single-segment OpenClips workspace_id.")
    return base, headers, ws


def _renders_url(base: str, ws: str, tail: str = "") -> str:
    return f"{base}/api/workspaces/{ws}/media/renders/{tail}"


def _lint_lines(value: object) -> list[str]:
    """Lint findings as lines of text, verbatim: the service sends strings or small objects."""
    if value is None:
        return []
    rows = value if isinstance(value, (list, tuple)) else [value]
    lines = []
    for row in rows:
        line = row if isinstance(row, str) else json.dumps(row, ensure_ascii=False, sort_keys=True)
        if line.strip():
            lines.append(line.strip())
    return lines


def _refusal(text: str) -> dict:
    """What a refusal's body says: `{code, message, lint, issues, field, credits, quoted, balance}`.
    Reads the service's own `{code, message, ...}` whether it stands at the top, under `detail`
    or under `error`; a page that is no JSON gives its first words as the message."""
    out: dict = {"code": "", "message": "", "lint": [], "issues": [], "field": None, "credits": None,
                 "quoted": None, "balance": None, "json": False}
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        out["message"] = " ".join(str(text or "").split())[:300]
        return out
    out["json"] = True
    layers = [parsed] if isinstance(parsed, dict) else []
    if not layers:
        out["message"] = " ".join(str(parsed).split())[:300]
    bare = ""   # a plain `detail` or `error` string: the message when no object gives one
    for layer in list(layers):
        for key in ("detail", "error"):
            inner = layer.get(key)
            if isinstance(inner, dict):
                layers.append(inner)
            elif isinstance(inner, str) and inner.strip() and not bare:
                bare = inner.strip()
            elif isinstance(inner, list) and inner and not out["issues"]:
                out["issues"] = list(inner)
    for layer in layers:
        if not out["code"] and isinstance(layer.get("code"), str):
            out["code"] = layer["code"].strip()
        if not out["message"] and isinstance(layer.get("message"), str) and layer["message"].strip():
            out["message"] = layer["message"].strip()
        if not out["lint"] and layer.get("lint") is not None:
            out["lint"] = _lint_lines(layer["lint"])
        if isinstance(layer.get("issues"), list) and layer["issues"]:
            out["issues"] = list(layer["issues"])
        if out["field"] is None and isinstance(layer.get("field"), str):
            out["field"] = layer["field"]
        for key in ("credits", "quoted", "balance"):
            if out[key] is None and _is_number(layer.get(key)):
                out[key] = layer[key]
    out["message"] = out["message"] or bare
    if not out["message"] and out["issues"]:
        out["message"] = "; ".join(
            str(i.get("msg") or i.get("message") or i) if isinstance(i, dict) else str(i) for i in out["issues"][:5])[:300]
    return out


def _quoted_lint(lines: list[str]) -> str:
    shown = [line[:LINT_LINE_CHARS] for line in lines[:LINT_LINES_SHOWN]]
    more = f" (+{len(lines) - len(shown)} more)" if len(lines) > len(shown) else ""
    return " | ".join(shown) + more


LOOK_UP = ("Do not start it again. Look the render up in the workspace's library, then fetch it with "
           "`resume_remote(render_id, out_path)`.")


def _remote_error(exc: network.HttpError, *, stage: str, ws: str, paid: bool = False, expected: int | None = None,
                  render_id: int | None = None) -> RemoteRenderError:
    """An answer outside 2xx as one clear error with a fix. `paid` marks the one request that may
    hold credits: an answer that is no clear refusal of the service itself (a 5xx, or a page of
    something between us and the service) then leaves the render `uncertain`."""
    said = _refusal(exc.body)
    error = _mapped(exc, said, stage=stage, ws=ws, paid=paid, expected=expected, render_id=render_id)
    if paid and not said["json"] and not error.uncertain:
        error = RemoteRenderError(
            f"{error.why} The answer was not the render service's own JSON, so the render may still have started.",
            LOOK_UP, status=error.status, code=error.code, uncertain=True, render_id=render_id, lint=error.lint,
            credits=error.credits)
    return error


def _mapped(exc: network.HttpError, said: dict, *, stage: str, ws: str, paid: bool, expected: int | None,
            render_id: int | None) -> RemoteRenderError:
    status = exc.status
    code = said["code"]
    low = code.lower()
    meta = {"status": status, "code": code, "render_id": render_id}
    nothing = " Nothing was started." if paid and said["json"] else ""
    if status == 402 or low == "insufficient_balance":
        sums = "".join([f" It is quoted at {said['quoted']:g} credits." if said["quoted"] is not None else "",
                        f" This key can spend {said['balance']:g}." if said["balance"] is not None else ""])
        return RemoteRenderError(
            f"Cloud render refused (HTTP {status} insufficient_balance): the workspace's API-spendable credits do not "
            f"cover the render.{sums}{nothing}",
            "An OpenClips API key spends top-up credits only. Plan and bonus (free) credits are spent by the app and by "
            f"the hosted OAuth connector at {HOSTED_URL}. Add top-up credits to this workspace, render through the "
            "hosted connector, or render locally for $0.00.", **meta)
    if status == 409 or low == "price_changed":
        now = f"{said['credits']:g} credits" if said["credits"] is not None else "another price"
        was = f", not the approved {expected}" if expected is not None else ""
        return RemoteRenderError(
            f"Cloud render price changed: it now costs {now}{was}.{nothing}",
            "Call `preview_remote_cost` again, show the person the new Estimate, and pass the newly approved "
            "`expected_credits`.", credits=int(said["credits"]) if said["credits"] is not None else None, **meta)
    if low == "user_token_limit_exceeded":
        return RemoteRenderError(
            f"Cloud render refused (USER_TOKEN_LIMIT_EXCEEDED): this member's own credit limit in the workspace is used up.{nothing}",
            "Ask a workspace owner to raise the member's credit limit, or wait until the limit resets.", **meta)
    if status == 422 or low in ("lint_failed", "invalid_request", "tool_input_invalid"):
        if said["lint"]:
            return RemoteRenderError(
                f"Cloud render refused by the page lint ({code or 'lint_failed'}): {_quoted_lint(said['lint'])}",
                "Fix each finding in the page, then run `check_remote` (free) until it passes. Nothing was held.",
                lint=said["lint"], **meta)
        about = f" for `{said['field']}`" if said["field"] else ""
        return RemoteRenderError(
            f"Cloud render request refused ({code or f'HTTP {status}'}){about}: {said['message'] or 'no reason given'}",
            "Correct the request and try again. Nothing was held.", **meta)
    if status in (401, 403):
        return RemoteRenderError(
            f"Cloud render refused (HTTP {status}): the API key was rejected or has no access to workspace {ws}.",
            "Check OPENCLIPS_API_KEY and OPENCLIPS_WORKSPACE_ID, then try again.", **meta)
    if status == 404:
        what = f"Render {render_id} was not found in workspace {ws}" if render_id is not None else \
            f"Workspace {ws} or its render route was not found"
        return RemoteRenderError(f"Cloud render {stage} refused (HTTP 404 {code or 'not_found'}): {what}.",
                                 "Check the render id and the workspace it was started in.", **meta)
    if status == 429:
        return RemoteRenderError(f"Cloud render {stage} refused (HTTP 429): too many requests right now.{nothing}",
                                 "Wait a minute and try again.", **meta)
    if paid and not (said["json"] and openclips_api._is_clear_no(status, exc.body)):
        return RemoteRenderError(
            f"Cloud render start answered HTTP {status} ({said['message'] or 'no reason given'}): the render may have "
            "started, and its credits may be held.", LOOK_UP, uncertain=True, **meta)
    return RemoteRenderError(
        f"Cloud render {stage} failed (HTTP {status}{' ' + code if code else ''}): {said['message'] or 'no reason given'}",
        "Check the request and the render service, then try again.", **meta)


def check_remote(
    body: dict,
    *,
    base_url: str | None = None,
    auth_token: str | None = None,
    workspace_id: str | None = None,
) -> dict:
    """Lint a render body on the render service without rendering. FREE: nothing is held.

    Answers `{ok: True, warnings, lint, issues, raw}` when the render would be taken,
    `{ok: False, code, message, field, lint, issues, raw}` when the lint or the request check
    refuses it (HTTP 422), and `{ok: None, unavailable: True, ...}` while the lint is down
    (HTTP 503). Any other fault raises `EngineError`.
    """
    clean = _normalise(body)
    base, headers, ws = _connect(base_url, auth_token, workspace_id)
    try:
        got = network.call("POST", _renders_url(base, ws, "check/"), headers=headers, payload=clean, timeout=60)
    except network.HttpError as exc:
        said = _refusal(exc.body)
        if exc.status == 422:
            return {"ok": False, "code": said["code"], "message": said["message"], "field": said["field"],
                    "warnings": 0, "lint": said["lint"], "issues": said["issues"], "raw": exc.body[:4000]}
        if exc.status == 503:
            return {"ok": None, "unavailable": True, "code": said["code"] or "tool_unavailable",
                    "message": said["message"] or "The render service's lint is not available right now.",
                    "warnings": 0, "lint": [], "issues": [], "raw": exc.body[:4000]}
        raise _remote_error(exc, stage="check", ws=ws) from None
    except (*network.TRANSIENT, OSError, ValueError) as exc:
        raise RemoteRenderError(f"Cloud render check failed: {type(exc).__name__}: {exc}",
                                "Check the connection and try again. The check is free.") from None
    got = got if isinstance(got, dict) else {}
    lint = _lint_lines(got.get("lint"))
    raw_warnings = got.get("warnings")
    warnings = int(raw_warnings) if _is_number(raw_warnings) else len(_lint_lines(raw_warnings))
    return {"ok": bool(got.get("ok", True)), "warnings": warnings, "lint": lint, "issues": [], "raw": got}


def preview_remote_cost(
    body: dict,
    *,
    base_url: str | None = None,
    auth_token: str | None = None,
    workspace_id: str | None = None,
) -> dict:
    """What a render would cost, with the workspace balance. FREE: nothing is held.

    Answers `{credits, usd, balance, sufficient, raw}`. `credits` is the `expected_credits` that
    a person approves for `render_remote`. `balance` is the workspace's whole balance: an API key
    spends top-up credits only, so `sufficient` can be true for a render that the key cannot pay.
    """
    clean = _normalise(body)
    base, headers, ws = _connect(base_url, auth_token, workspace_id)
    url = _renders_url(base, ws, "preview_cost/")
    try:
        got = network.retry(lambda: network.call("POST", url, headers=headers, payload=clean, timeout=30))
    except network.HttpError as exc:
        raise _remote_error(exc, stage="price preview", ws=ws) from None
    except (*network.TRANSIENT, OSError, ValueError) as exc:
        raise RemoteRenderError(f"Cloud render price preview failed: {type(exc).__name__}: {exc}",
                                "Check the connection and try again. The preview is free.") from None
    got = got if isinstance(got, dict) else {}
    raw_credits = got.get("tokenCost")
    if not _is_number(raw_credits) or raw_credits < 0:
        raise RemoteRenderError(f"Cloud render price preview returned no `tokenCost`: {str(got)[:300]}",
                                "Try the preview again. Never start a render without its price.")
    credits = int(math.ceil(float(raw_credits)))
    balance = float(got["currentBalance"]) if _is_number(got.get("currentBalance")) else None
    raw_enough = got.get("sufficient")
    sufficient = bool(raw_enough) if raw_enough is not None else (balance >= credits if balance is not None else None)
    return {"credits": credits, "usd": round(credits * openclips_api.USD_PER_CREDIT, 4), "balance": balance,
            "sufficient": sufficient, "raw": got}


def _approved_credits(expected_credits: object) -> int:
    if isinstance(expected_credits, bool) or not isinstance(expected_credits, int) or expected_credits < 0:
        raise _bad(
            f"A cloud render is paid and needs `expected_credits`: the whole number of credits that a person approved; got {expected_credits!r}.",
            "Call `preview_remote_cost` (free), show its `credits` as the Estimate, and pass the approved number. "
            "Nothing was sent.")
    return expected_credits


def _render_id(value: object) -> int:
    if isinstance(value, bool) or value is None or not re.fullmatch(r"[1-9][0-9]{0,18}", str(value).strip()):
        raise _bad(f"`render_id` must be the positive number that the render service gave; got {value!r}.",
                   "Pass the `render_id` of the started render.")
    return int(str(value).strip())


def _resume_fix(render_id: int) -> str:
    return (f"The render keeps its place on the service: call `resume_remote({render_id}, out_path)` to fetch it. "
            "Never start it again: that would be paid twice.")


def _snapshots(got: dict, folder: Path | str | None) -> list[dict]:
    """Each inspection still of a render as `{at, url}`, saved under `folder` when one is given."""
    out: list[dict] = []
    for row in got.get("snapshots") or ():
        if not isinstance(row, dict) or not _is_number(row.get("at")):
            continue
        shot: dict = {"at": float(row["at"])}
        try:
            link = network.validate_url(row["url"].strip() if isinstance(row.get("url"), str) else "")
        except network.UnsafeURL as no:
            out.append({**shot, "error": f"unsafe address skipped: {no}"})
            continue
        shot["url"] = link
        if folder is not None:
            suffix = Path(link.split("?")[0]).suffix.lower()
            dest = Path(folder) / f"snapshot-{float(row['at']):08.3f}{suffix if suffix in ('.png', '.jpg', '.jpeg', '.webp') else '.png'}"
            try:
                network.download(link, dest, headers={"User-Agent": USER_AGENT})
                shot["file"] = str(dest)
            except (RuntimeError, OSError) as exc:
                shot["error"] = f"download failed: {exc}"
        out.append(shot)
    return out


def _settle(base: str, headers: dict, ws: str, render_id: int, out_path: Path | str, *, timeout_s: float,
            poll_wait_s: float, snapshots_dir: Path | str | None, credits: int | None, job: str | None) -> dict:
    """Follow a started render to its end and save its file. Reads only: safe to call again."""
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    last = "running"
    while True:
        asked = time.monotonic()
        wait_s = max(0.0, min(float(poll_wait_s), MAX_WAIT_S, deadline - asked))
        url = _renders_url(base, ws, f"{render_id}/?waitS={wait_s:g}")
        try:
            got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=int(wait_s) + 30))
        except network.HttpError as exc:
            raise _remote_error(exc, stage="status read", ws=ws, render_id=render_id) from None
        except (*network.TRANSIENT, OSError, ValueError) as exc:
            raise RemoteRenderError(
                f"Cloud render {render_id} was started, and reading its status failed: {type(exc).__name__}: {exc}",
                _resume_fix(render_id), uncertain=True, render_id=render_id) from None
        got = got if isinstance(got, dict) else {}
        status = str(got.get("status") or "").strip().lower()
        raw_lint = got.get("lint") if isinstance(got.get("lint"), dict) else {}
        lint = {"errors": _lint_lines(raw_lint.get("errors")), "warnings": _lint_lines(raw_lint.get("warnings"))}

        if status in REMOTE_DONE:
            kind = str(got.get("output") or "").strip().lower()
            if kind not in OUTPUTS:
                kind = "png" if isinstance(got.get("image"), dict) and not isinstance(got.get("video"), dict) else "mp4"
            media = got.get("image") if kind == "png" else got.get("video")
            media = media if isinstance(media, dict) else {}
            link = media.get("url")
            if not isinstance(link, str) or not link.strip():
                raise RemoteRenderError(
                    f"Cloud render {render_id} is done but gave no {'image' if kind == 'png' else 'video'} address yet.",
                    _resume_fix(render_id), render_id=render_id)
            safe_link = network.validate_url(link.strip())
            out = Path(out_path)
            try:
                network.download(safe_link, out, headers={"User-Agent": USER_AGENT})
            except (RuntimeError, OSError) as exc:
                raise RemoteRenderError(
                    f"Cloud render {render_id} is done, but downloading its file failed: {exc}",
                    _resume_fix(render_id), render_id=render_id) from None
            return {
                "engine": renderer.ENGINE,
                "version": "hosted",   # the service runs its own build of the engine: no local pin applies
                "render_id": render_id,
                "job": job or f"render:{render_id}",
                "credits": credits,
                "file": str(out),
                "bytes": out.stat().st_size if out.is_file() else 0,
                "remote": True,
                "output": kind,
                "creative_id": media.get("creativeId"),
                "url": safe_link,
                "poster_url": media.get("posterUrl"),
                "duration_s": got.get("durationS"),
                "width": got.get("width"),
                "height": got.get("height"),
                "snapshots": _snapshots(got, snapshots_dir),
                "lint": lint,
                "reason": "rendered by the OpenClips render service (media/renders)",
            }

        if status in REMOTE_FAILED:
            detail = str(got.get("error") or "").strip() or _quoted_lint(lint["errors"]) or "no reason given"
            raise RemoteRenderError(
                f"Cloud render {render_id} failed: {detail}",
                "Read the error and the lint, fix the page (`check_remote` is free), and ask for a fresh Estimate "
                "before rendering again.", render_id=render_id, lint=lint["errors"])

        last = status or last
        if time.monotonic() >= deadline:
            raise RemoteRenderError(
                f"Cloud render {render_id} timed out after {float(timeout_s):g}s (last status: {last}).",
                _resume_fix(render_id), uncertain=True, render_id=render_id)
        if time.monotonic() - asked < 1.0:   # the service answered at once: do not ask in a tight loop
            time.sleep(max(0.0, min(1.0, deadline - time.monotonic())))


def render_remote(
    body: dict,
    out_path: Path | str,
    *,
    expected_credits: int | None = None,
    base_url: str | None = None,
    auth_token: str | None = None,
    workspace_id: str | None = None,
    timeout_s: float = 900.0,
    poll_wait_s: float = MAX_WAIT_S,
    snapshots_dir: Path | str | None = None,
) -> dict:
    """Render a page on the OpenClips render service and save the film or still. **PAID.**

    The caller passes the Money Gate first: a free `preview_remote_cost` Estimate, shown with the
    `composition_leaves` that go off the machine, and a person's explicit approval of its credits.
    That number is `expected_credits`. It is required, it is always sent as `expectedCredits`, and
    the service starts nothing at any other price. No step of `core/` calls this yet.

    The paid request is sent exactly once, with a deterministic `Idempotency-Key` (the
    `request_digest` of what is sent). The render is then followed with `?waitS=` status reads and
    its file is saved to `out_path`; each inspection still is saved under `snapshots_dir` when given.
    Returns `{engine, version, render_id, job, credits, expected_credits, file, bytes, remote,
    output, creative_id, url, poster_url, duration_s, width, height, snapshots, lint, reason}`.

    Raises `RemoteRenderError` (an `EngineError`) with a `fix`. `uncertain` on it means that the
    render may have started: fetch it with `resume_remote`, never start it again.
    `network.UnsafeURL` is raised for a base or media address that is not public https.
    """
    credits = _approved_credits(expected_credits)
    clean = _normalise(body)
    wanted = f".{clean['output']}"
    if Path(out_path).suffix.lower() != wanted:
        raise _bad(f"`out_path` must end in `{wanted}` for a `{clean['output']}` render; got {Path(out_path).name}.",
                   f"Name the file `*{wanted}`. Nothing was sent.")
    base, headers, ws = _connect(base_url, auth_token, workspace_id)
    sent = {**clean, "expectedCredits": credits}
    url = _renders_url(base, ws)
    try:
        created = network.call("POST", url, headers={**headers, "Idempotency-Key": request_digest(sent)},
                               payload=sent, timeout=60)
    except network.HttpError as exc:
        raise _remote_error(exc, stage="start", ws=ws, paid=True, expected=credits) from None
    except (*network.TRANSIENT, OSError, ValueError) as exc:
        if providers.is_pre_send_network_error(exc):
            raise RemoteRenderError(f"{providers.format_host_error(url, exc, stage='cloud render start')}. Nothing was sent.",
                                    "Check the connection and try again.") from None
        raise RemoteRenderError(
            f"The answer to the cloud render start was lost ({type(exc).__name__}: {exc}): the render may have started, "
            "and its credits may be held.", LOOK_UP, uncertain=True) from None
    created = created if isinstance(created, dict) else {}
    raw_id = created.get("renderId")
    if isinstance(raw_id, bool) or raw_id is None or not re.fullmatch(r"[1-9][0-9]{0,18}", str(raw_id).strip()):
        raise RemoteRenderError(
            f"The cloud render start was accepted but named no `renderId` ({str(created)[:300]}): the render may have "
            "started, and its credits may be held.", LOOK_UP, uncertain=True)
    render_id = int(str(raw_id).strip())
    held = int(created["credits"]) if _is_number(created.get("credits")) else credits
    job = str(created.get("job") or f"render:{render_id}")
    result = _settle(base, headers, ws, render_id, out_path, timeout_s=timeout_s, poll_wait_s=poll_wait_s,
                     snapshots_dir=snapshots_dir, credits=held, job=job)
    return {**result, "expected_credits": credits}


def resume_remote(
    render_id: int | str,
    out_path: Path | str,
    *,
    base_url: str | None = None,
    auth_token: str | None = None,
    workspace_id: str | None = None,
    timeout_s: float = 900.0,
    poll_wait_s: float = MAX_WAIT_S,
    snapshots_dir: Path | str | None = None,
) -> dict:
    """Fetch a render that was already started: follow it to its end and save its file. FREE.

    Reads only. It never sends the paid request again, so it is the one safe way on after a
    time-out, a lost answer or a broken download. Returns what `render_remote` returns, with
    `credits: None` (the start's answer, which named them, is not read here).
    """
    rid = _render_id(render_id)
    base, headers, ws = _connect(base_url, auth_token, workspace_id)
    return _settle(base, headers, ws, rid, out_path, timeout_s=timeout_s, poll_wait_s=poll_wait_s,
                   snapshots_dir=snapshots_dir, credits=None, job=None)
