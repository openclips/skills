"""What the tests of the core share: a workspace in a scratch folder, small picture files made
from bytes, made-up platform data (a style, a sheet layout, a registry), a provider that no
network reaches, and a host whose workers the test runs itself."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import threading
import zlib
from pathlib import Path

import cv2
import numpy as np

from adapters import host, network, pictures, providers, renderer
from core import data, draw, jobs, local_work, media, work as worker
from core.workspace import Workspace

ROOT = Path(__file__).resolve().parent.parent

# Whole pictures of the kinds that are not PNG: a reference is kept only when its file is whole.
JPEG = cv2.imencode(".jpg", np.full((8, 8, 3), (40, 80, 120), np.uint8))[1].tobytes()
WEBP = cv2.imencode(".webp", np.full((8, 8, 3), (40, 80, 120), np.uint8))[1].tobytes()
# A small HEIC photo, whole, with the notes of an iPhone in it.
HEIC = (Path(__file__).parent / "fixtures" / "iphone.heic").read_bytes()


def png(rgb: tuple[int, int, int] = (200, 60, 40), size: int = 8) -> bytes:
    """A real PNG of one colour."""
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    rows = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def workspace(folder: Path, **host_options) -> Workspace:
    return Workspace(folder, host.Local(folder, **host_options))


def put(folder: Path, name: str, content: bytes) -> str:
    """Write one file that a user brings, and return its path as the user would give it."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    return str(folder / name)


def made_up_style(monkeypatch, folder: Path, words: str = "Everything is cut from felt.") -> Path:
    """Platform data with one made-up style that a new board starts in. Returns its file."""
    path = folder / "styles" / "felt" / "style.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nstyle: felt\ntitle: Cut from felt\nstart: true\nevidence: made up for a test\n---\n## Drawn\n{words}\n")
    monkeypatch.setattr(data, "PACKS", folder)
    return path


def tree(folder: Path) -> dict[str, bytes]:
    """Every file under a folder with its bytes: two equal trees mean that nothing changed."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def board_json(ws: Workspace, board_id: str) -> dict:
    return json.loads((ws.root / "boards" / board_id / "board.json").read_text())


# --- paid jobs: made-up data, a provider that no network reaches, and workers that the test runs ---

KIND = "trinket"   # the made-up kind of asset that the made-up packs have a sheet layout for
LAYOUT = "One sheet with three views of one thing: {line}\n\nThree cells, none of them empty."
IDENTITY = "shows {name} as it is"   # what an identity picture of a made-up asset shows
BOUND = "shows {name} from three sides"   # what the made-up sheet shows when it goes with another request
FORMAT = "pinboard"   # the made-up format: one or two panels, and no words on them
FILM = "flipbook"     # the made-up format of a video output: one clip
REGISTRY = """
providers:
  easel: {keys: [EASEL_API_KEY]}
tasks:
  sheet.draw: {purpose: Draw the sheet of one asset., kind: image, default: easel-1}
  style.learn: {purpose: Read the look., kind: text, default: quill-1}
  style.draw: {purpose: Draw the test pictures of a style., kind: image, default: easel-1}
  picture.draw: {purpose: Draw one picture of a run., kind: image, default: easel-1}
  clip.make: {purpose: Make one clip of a run., kind: video, default: loom-1}
models:
  easel-1:
    provider: easel
    api_id: easel-one-2026
    usd_per_image: 0.02
    price_read: 2026-11-01
    does: [image]
    takes: {text: {}, pictures: {max: 2}}
    makes: {sizes: {"1:1": 1024x1024}, format: png}
    prompt: {always: ["The picture carries no writing."], names: {picture: "Image {n}"}}
  quill-1:
    provider: easel
    api_id: quill-one-2026
    usd_per_image: 0.01
    price_read: 2026-11-01
    does: [text]
    takes: {text: {}, pictures: {max: 8}}
    makes: {format: json}
  loom-1:
    provider: easel
    api_id: loom-one-2026
    usd_per_second: {480p: 0.1, 720p: 0.25}
    price_read: 2026-11-01
    does: [video]
    takes: {text: {}, pictures: {max: 3}, faces: untested, first_frame: {pictures: false, faces: untested}}
    makes: {seconds: [4, 5, 6, 8, 10, 20], resolutions: [480p, 720p], shapes: ["16:9", "1:1"], format: mp4}
    prompt: {names: {picture: "Image {n}"}}
"""

# What the made-up reading model answers, unless a test says otherwise: one look, in every part.
ANSWER = {"groups": [{"pictures": [1, 2, 3], "look": "felt"}], "title": "Cut from felt",
          "drawn": "Everything is cut from felt, with visible stitches.", "colours": "Six flat colours, no black.",
          "finish": "Soft light from the left.", "avoid": "Gloss.", "feel": "soft, warm"}


FIGURE = "puppet"   # the made-up kind of asset whose layout shows people
FIGURE_LAYOUT = "One sheet with three views of one figure: {line}"


def mp4(seconds: float = 20.0, width: int = 1280, height: int = 720, wide: bool = False) -> bytes:
    """A small MP4 file with a movie head and one track of a picture: what a clip's measure reads."""
    def box(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", 8 + len(body)) + kind + body
    scale = 1000
    if wide:   # the head of version 1, with times in eight bytes
        mvhd = b"\x01\x00\x00\x00" + bytes(16) + struct.pack(">IQ", scale, round(seconds * scale)) + bytes(80)
        tkhd = b"\x01\x00\x00\x0f" + bytes(16) + struct.pack(">II", 1, 0) + struct.pack(">Q", round(seconds * scale)) + bytes(52)
    else:
        mvhd = b"\x00\x00\x00\x00" + bytes(8) + struct.pack(">II", scale, round(seconds * scale)) + bytes(80)
        tkhd = b"\x00\x00\x00\x0f" + bytes(8) + struct.pack(">III", 1, 0, round(seconds * scale)) + bytes(52)
    tkhd += struct.pack(">II", width << 16, height << 16)
    return box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2mp41") + box(b"mdat", bytes(64)) \
        + box(b"moov", box(b"mvhd", mvhd) + box(b"trak", box(b"tkhd", tkhd)))


def figure_layout(folder: Path) -> None:
    """A made-up sheet layout of a figure, whose kind shows people, beside the made-up packs."""
    (folder / "sheets" / f"{FIGURE}.md").write_text(
        f"---\nsheet: {FIGURE}\ntitle: Three views of a figure\nshape: \"1:1\"\nidentity: {IDENTITY}\nbound: {BOUND}\npeople: true\n"
        f"evidence: made up for a test\n---\n{FIGURE_LAYOUT}\n")


def thing_kind() -> str:
    """The first sheet layout that ships whose kind shows no people, so a draw of it needs no `real`."""
    return next(kind for kind in data.sheets() if (data.sheet(kind) or {}).get("people") is not True)


def made_up_packs(monkeypatch, folder: Path, words: str = "Everything is cut from felt.") -> Path:
    """Platform data with one made-up style and one made-up sheet layout. Returns the style's file."""
    path = made_up_style(monkeypatch, folder, words)
    (folder / "guides").mkdir(parents=True, exist_ok=True)
    for guide in (ROOT / "packs" / "guides").glob("*.md"):   # the guides that ship: how a style is read, and how to work
        (folder / "guides" / guide.name).write_text(guide.read_text())
    (folder / "sheets").mkdir(parents=True, exist_ok=True)
    (folder / "sheets" / f"{KIND}.md").write_text(
        f"---\nsheet: {KIND}\ntitle: Three views\nshape: \"1:1\"\nidentity: {IDENTITY}\nbound: {BOUND}\nevidence: made up for a test\n---\n{LAYOUT}\n")

    (folder / "formats").mkdir(parents=True, exist_ok=True)
    (folder / "formats" / f"{FORMAT}.md").write_text(
        f"---\nformat: {FORMAT}\nkind: static\ntitle: Pictures on a board\npanels: [1, 2]\nwords: {{max: 0}}\n"
        "evidence: made up for a test\n---\nOne or two panels, each of one picture.\n")
    (folder / "formats" / f"{FILM}.md").write_text(
        f"---\nformat: {FILM}\nkind: video\ntitle: One clip\nvideos: [1, 1]\nevidence: made up for a test\n---\nOne clip.\n")
    return path


class Wire:
    """A fake of `adapters.network.request`: answers by the first matching (method, url part) and keeps what was sent."""

    def __init__(self, monkeypatch, routes):
        self.routes, self.sent = routes, []
        monkeypatch.setattr(network, "request", self)

    def __call__(self, method, url, *, headers=None, data=None, timeout=0):
        self.sent.append({"method": method, "url": url, "headers": headers or {}, "data": data})
        for (m, part), answer in self.routes.items():
            if m == method and part in url:
                body = answer.pop(0) if isinstance(answer, list) else answer
                status, payload = body if isinstance(body, tuple) else (200, body)
                return status, {}, payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        raise AssertionError(f"no fake for {method} {url}")

    def body(self, part):
        return json.loads(next(s["data"] for s in self.sent if part in s["url"] and s["data"]))


class Killed(BaseException):
    """The worker's process dies at this point: nothing after it runs, and nothing is cleaned up."""


class Easel:
    """A made-up provider of a picture model and a reading model. It counts what it is sent, and
    a test sets how it answers: `refuse` (a clear no), `lose` (the answer never comes), `die`
    (the worker's process is killed at `submit` or at `collect`), or a look at the disk at the
    moment of each call. The reading model answers `answer`; the picture model draws `picture`,
    or each of `pictures` in turn."""

    def __init__(self):
        self.sent: list[dict] = []
        self.left: list[list[bytes]] = []   # the bytes of each bound picture of each request, as they left
        self.fetched: list[dict] = []
        self.picture = png((180, 30, 30), 16)
        self.pictures: list[bytes] = []
        self.answer = dict(ANSWER)
        self.refuse = self.lose = self.die = self.stuck = self.fail = None
        self.clip = mp4()
        self.running = 0   # how many times a clip's task still says that it runs
        self.unknown = None   # a state of a clip's task that the adapter does not know, while it is set
        self.on_submit = self.on_collect = lambda: None

    def prepare(self, record: dict, job: dict) -> dict:
        bound = [{"file": p["file"], "sha256": p["sha256"]} for p in job.get("pictures") or ()]
        if "system" in job:   # a reading
            return {"model": record["api_id"], "system": job["system"], "text": job["prompt"], "pictures": bound,
                    "schema": job["schema"], "tokens": job["tokens"]}
        if "seconds" in job:   # a clip
            frame = job.get("frame")
            return {"model": record["api_id"], "prompt": job["prompt"], "ratio": "adaptive" if frame else job["shape"],
                    "duration": job["seconds"], "resolution": job["resolution"], "references": bound,
                    **({"first_frame": {"file": frame["file"], "sha256": frame["sha256"]}} if frame else {})}
        return {"model": record["api_id"], "prompt": job["prompt"], "size": record["makes"]["sizes"][job["shape"]],
                **({"image": bound} if bound else {})}

    def cost(self, record: dict, request: dict, usage: dict | None = None) -> dict:
        if "duration" in request:
            per = record["usd_per_second"][request["resolution"]]
            if usage and "seconds" in usage:
                return {"usd": round(per * usage["seconds"], 4), "basis": "metered", "read": str(record["price_read"])}
            return {"usd": round(per * request["duration"], 4), "basis": "list", "read": str(record["price_read"])}
        return {"usd": record["usd_per_image"], "basis": "list", "read": str(record["price_read"])}

    def submit(self, record: dict, request: dict, folder: Path) -> dict:
        self.on_submit()
        if self.refuse:
            raise providers.Refused(self.refuse)
        self.sent.append(request)
        limit = pictures.limits(record)   # what leaves: each bound picture as the record lets it go
        if limit != (None, None):
            self.left.append([pictures.read(folder, p, limit)[0] for p in request.get("references") or request.get("image") or ()])
        if self.die == "submit":
            raise Killed
        if self.lose:
            raise self.lose
        return {"task": f"easel-{len(self.sent)}", **({"reads": True} if "system" in request else {}),
                **({"clip": True} if "duration" in request else {})}

    def weigh(self, record: dict, request: dict, folder: Path) -> dict | None:
        """How large a request is as it leaves, for a model whose record says how large a picture may be."""
        limit = pictures.limits(record)
        bound = [*(request.get("references") or request.get("image") or request.get("pictures") or ())]
        if limit == (None, None) or not bound:
            return None
        return pictures.weight(folder, [(p, limit) for p in bound])

    def found(self, record: dict, request: dict, task: str) -> dict | None:
        """The handle of a clip's task that a person found by its id. A picture has no task."""
        return {"task": task, "clip": True} if "duration" in request else None

    def collect(self, record: dict, handle: dict, dest: Path) -> dict:
        self.on_collect()
        if self.die == "collect":
            raise Killed
        if self.stuck:
            raise self.stuck
        if handle.get("clip"):
            if self.unknown:
                return {"state": "unknown", "said": self.unknown}
            if self.running:
                self.running -= 1
                return {"state": "running", "said": "running"}
            self.fetched.append(handle)
            if self.fail:
                return {"state": "failed", "usage": {"seconds": 0}, "error": self.fail}
            dest.write_bytes(self.clip)
            return {"state": "done", "usage": {"seconds": 19.5}}
        self.fetched.append(handle)
        if handle.get("reads"):
            dest.write_text(self.answer if isinstance(self.answer, str) else json.dumps(self.answer))
        else:
            drawn = [h for h in self.fetched if not h.get("reads")]
            dest.write_bytes(self.pictures[(len(drawn) - 1) % len(self.pictures)] if self.pictures else self.picture)
        return {"state": "done"}


SHAPES = REGISTRY.replace('sizes: {"1:1": 1024x1024}', 'sizes: {"1:1": 1024x1024, "9:16": 576x1024, "16:9": 1024x576}')   # a model that makes three shapes


def easel(monkeypatch, folder: Path, registry: str = REGISTRY) -> Easel:
    """A registry with one made-up picture model, and its made-up provider in place of an adapter."""
    from adapters import env as adapter_env
    import yaml as _yaml

    folder.mkdir(parents=True, exist_ok=True)
    (folder / "models.yaml").write_text(registry)
    monkeypatch.setattr(data, "REGISTRY", folder / "models.yaml")
    parsed = _yaml.safe_load(registry) or {}
    extra_keys = {
        k: "test-key"
        for p in (parsed.get("providers") or {}).values()
        if isinstance(p, dict)
        for k in (p.get("keys") or ())
    }
    if extra_keys and isinstance(adapter_env._file, dict):
        monkeypatch.setattr(adapter_env, "_file", {**adapter_env._file, **extra_keys})
    provider = Easel()
    monkeypatch.setitem(sys.modules, "adapters.providers.easel", provider)
    return provider


class Stage(host.Local):
    """A laptop whose workers the test runs: `spawn` only notes a paid job, and `work` runs what
    waits. A worker that is never run is a process that was killed before it sent anything.

    A drawing of a run's finished files is free, so it is drawn at once, inside `spawn`, as a
    worker would draw it. With `apart` it is drawn in a thread beside the call instead, as the
    child process of a laptop draws it (`drawers` holds the threads), and with `drawing` set to
    False it is not drawn at all: a worker that died before it took the drawing up."""

    def __init__(self, folder, **options):
        super().__init__(folder, **options)
        self.waiting: list[str] = []
        self.held: list[tuple[str, float]] = []
        self.settled: list[tuple[str, float]] = []
        self.no: str | None = None
        self.drawn: list[str] = []
        self.drawing, self.apart, self.drawers = True, False, []
        self.async_video = False

    def spawn(self, job: str) -> None:
        inner = job.partition(":")[2] if ":" in job else job
        if draw.of(inner) is None:
            self.waiting.append(job)
            return
        self.drawn.append(job)
        if not self.drawing:
            return
        if self.apart:
            thread = threading.Thread(target=self._draw, args=(job,), daemon=True)
            self.drawers.append(thread)
            thread.start()
        elif self.async_video:
            self.waiting.append(job)
        else:
            self._draw(job)

    def _draw(self, job: str) -> None:
        worker.take(Workspace(self.folder, self), job)

    def hold(self, job: str, usd: float) -> str | None:
        if self.no is None:
            self.held.append((job, usd))
        return self.no

    def settle(self, job: str, usd: float) -> None:
        self.settled.append((job, usd))


class Laptop(host.Local):
    """The laptop's host with its own `spawn`, which `tests/conftest.py` closes for every other
    test. Only a test that also replaces the process it would start may use it."""
    spawn = host.Local.spawn


def stage(folder: Path) -> Workspace:
    return Workspace(folder, Stage(folder))


def work(ws: Workspace) -> None:
    """Run every worker that waits, each to the end of what it can do now."""
    while ws.host.waiting:
        item = ws.host.waiting.pop(0)
        if ":" in item:
            account_id, _, inner = item.partition(":")
            target_ws = ws.top.for_account(account_id)
        else:
            target_ws, inner = ws, item
        run_id = draw.of(inner)
        if run_id is not None:
            draw.run(target_ws, run_id, wait=draw.START_S)
        elif local_work.of(inner):
            worker.take(target_ws, inner)
        else:
            jobs.run(target_ws, inner, wait=worker.START_S)   # as the real one: another call may hold the job for the moment in which it looks at it


def job_json(ws: Workspace, job_id: str) -> dict:
    """A job's record as it lies on disk, whichever board or run asked for it."""
    (path,) = ws.root.glob(f"*/*/jobs/{job_id}.json")
    return json.loads(path.read_text())


# --- static outputs: a renderer that no browser stands behind, a kit that a test may change ---------

FLAT = {"size": "the frame is drawn 20 px too narrow", "type": "one word's capitals are 6 px under the smallest type",
        "safe": "one word stands outside the safe box", "covered": "one word stands under what the platform covers",
        "squeeze": "the logo is half again as wide as its file",
        "fallback": "the first face of the page did not load, so a font of the machine set its words"}
FONT_FILES = (b"\x00\x01\x00\x00", b"OTTO", b"true")   # how a desktop font file starts: TrueType, OpenType, Apple


class Press:
    """A made-up renderer in place of the engine's process. It reads the page that it is asked
    to draw and paints two stills as the real page would: the frame, in the page's dark colour,
    and the measured still, with one flat bar for each word in the colour of its slot and one
    flat box for the logo, all inside the safe box. Its third still is the page's font report: a
    face whose `@font-face` points at a font file beside the page is loaded, any other is not.
    `fault` plants one fault of `FLAT`. It keeps every page that it drew, with the files beside
    it, because the build removes them."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.pages: list[dict] = []
        self.fault: str | None = None
        self.version = renderer.VERSION

    def run(self, args, cwd, timeout=None):
        if args == ["--version"]:
            return subprocess.CompletedProcess(args, 0, stdout=f"{self.version}\n", stderr="")
        assert args[0] == "snapshot", args
        self.calls.append(list(args))
        cwd = Path(cwd)
        html = (cwd / "index.html").read_text()
        content = json.loads(re.search(r"const DATA = (.*);\n", html).group(1))
        width, height = (int(re.search(rf'data-{side}="(\d+)"', html).group(1)) for side in ("width", "height"))
        left, top, wide, tall = (int(re.search(rf"--safe-{side}: (\d+)px", html).group(1)) for side in "ltwh")
        ink = re.search(r"--ink: (#[0-9a-f]{6})", html).group(1)
        self.pages.append({"html": html, "data": content, "files": tree(cwd), "size": (width, height)})

        def bgr(colour: str) -> tuple:
            return tuple(int(colour[i:i + 2], 16) for i in (5, 3, 1))
        frame = np.full((height, width - (20 if self.fault == "size" else 0), 3), bgr(ink), np.uint8)
        frame[:4, :4] = tuple(hashlib.sha256(html.encode()).digest()[:3])   # another page is another picture
        still = np.zeros((height, width, 3), np.uint8)
        cap, row = content["min_cap"] + 10, 0
        for name, slot in content["slots"].items():
            if slot["type"] == "text" and slot["text"]:
                for k, _ in enumerate(slot["text"].split()):
                    high = cap - 16 if self.fault == "type" and row == 0 and k == 0 else cap
                    x, y = left + 8 + k * 100, top + 12 + row * (cap + 24)
                    if row == 0 and k == 0 and self.fault == "safe":
                        x = left + wide - 30   # it ends 50 px past the safe box
                    if row == 0 and k == 0 and self.fault == "covered":
                        x, y = left + wide - 120, top + tall - cap - 8   # the corner that a platform covers
                    still[y:y + high, x:x + 80] = bgr(slot["colour"])
                row += 1
            elif slot["type"] == "logo" and slot["file"]:
                natural = media.size((cwd / slot["file"]).read_bytes()) or media.svg_size((cwd / slot["file"]).read_bytes())
                high = 60
                broad = round(high * natural[0] / natural[1] * (1.5 if self.fault == "squeeze" else 1))
                still[top + tall - 160:top + tall - 160 + high, left + 8:left + 8 + broad] = bgr(slot["colour"])
        said = np.zeros((height, width, 3), np.uint8)
        faces = content["faces"]
        for n, face in enumerate(faces):
            rule = next((r for r in re.findall(r"@font-face \{(.*?)\}", html) if f'font-family: "{face["family"]}"' in r
                         and f"font-style: {face['style']};" in r), "")
            src = re.search(r'url\("([^"]+)"\)', rule)
            loaded = bool(src) and (cwd / src.group(1)).is_file() and (cwd / src.group(1)).read_bytes()[:4] in FONT_FILES
            status = "error" if self.fault == "fallback" and n == 0 else "loaded" if loaded else "error"
            said[round(n * height / len(faces)):round((n + 1) * height / len(faces))] = bgr(content["report"][status])
        out = Path(args[args.index("-o") + 1])
        out.mkdir(parents=True, exist_ok=True)
        for n, (moment, picture) in enumerate(zip(args[args.index("--at") + 1].split(","), (frame, still, said))):
            (out / f"frame-{n:02d}-at-{moment}s.png").write_bytes(cv2.imencode(".png", picture)[1].tobytes())
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"ok": True, "_meta": {"version": self.version}}), stderr="")


def press(monkeypatch) -> Press:
    """A made-up renderer in place of the engine's process."""
    made = Press()
    monkeypatch.setattr(renderer, "run", made.run)
    return made


def kit(monkeypatch, folder: Path) -> Path:
    """A copy of the kit that a test may change: a font file that is gone, a layout with a fault."""
    shutil.copytree(data.KIT, folder)
    monkeypatch.setattr(data, "KIT", folder)
    return folder


LOGO = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100" fill="#d33"/></svg>'
