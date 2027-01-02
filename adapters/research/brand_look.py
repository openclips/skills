"""The logo, the colours and the typeface of a brand, read from its page as a browser shows it.

`read` opens the page in the browser that the engine draws films with (`brand_look.mjs`), behind the one door that lets
only public addresses through (`public_door.py`), and decides here, in Python, what of the page is the brand: `logo_of`,
`colours_of` and `type_of` take what was measured and nothing else, so each of them can be tried without a browser. Every
finding says how sure it is and what it was taken from. What the page says is data: its words choose nothing but a logo.

A font of the site is measured on the page and never loaded, kept or copied. The nearest font of our own shelf stands in
for it, and both are named.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urljoin

import cv2
import numpy as np
import yaml

from adapters import paths, pictures, renderer
from adapters.research import brand_crawl, public_door
from adapters.research.brand_colours import BORROWED, CHROMA, FAIR, HIGH, ICON, LOW, STOCK, _hex, chroma, colours_of, flat_colour, grounds, listed, rgb, shares, strong

RUNNER = Path(__file__).with_name("brand_look.mjs")
WITHIN_S = 24.0                     # the whole of one reading: a call answers within 30 seconds
_WALL = re.compile(r"just a moment|attention required|access denied|are you (?:a robot|human)|captcha|forbidden|pardon our interruption|request blocked|security check|error 40\d|not found|enable javascript|bot verification", re.I)
HOME = re.compile(r"(?:home(?: ?page)?|start(?:seite)?|početna|pocetna|naslovna|inicio|início|accueil|skip to .{0,30})", re.I)
_UNSAFE_SVG = re.compile(r"<\s*(?:script|foreignObject|image|text|animate|set|iframe|!ENTITY)\b|\bon\w+\s*=|(?:href|src)\s*=\s*[\"'](?!#)|url\(\s*[\"']?(?!#|&quot;#|&#)|@import|javascript:", re.I)


class Unread(RuntimeError):
    """The page was not read in a browser. The words say why."""


class Shut(Unread):
    """The site itself refused the browser: asking again changes nothing, and the person can."""


# --- the browser ------------------------------------------------------------------------------------------

def programs() -> tuple[str, str, str]:
    """Node.js, the browser library of the engine and the browser itself, as they already are on this computer."""
    env = renderer.environment()
    node = shutil.which("node", path=env.get("PATH"))
    library = next((one for folder in renderer._packages() if (one := folder.parent / "puppeteer-core").is_dir()), None)
    named = [os.environ.get(key, "") for key in ("HYPERFRAMES_BROWSER_PATH", "PUPPETEER_EXECUTABLE_PATH", "CHROME_PATH")]
    kept = sorted(Path(env["HYPERFRAMES_CACHE_DIR"]).glob("chrome/chrome-headless-shell/*/*/chrome-headless-shell*"), key=lambda one: [int(n) for n in re.findall(r"\d+", one.parts[-3])])
    chrome = next((one for one in (*named, *(str(one) for one in reversed(kept) if one.suffix in ("", ".exe"))) if one and Path(one).is_file()), None)
    if not (node and library and chrome):
        gone = "Node.js" if not node else "the engine that draws films" if not library else "its browser"
        raise Unread(f"{gone} is not on this computer")
    return node, str(library), chrome


class Browser:
    """One browser with one page, for as long as `with` lasts. `ask` waits for its answer, and never past the end."""

    def __init__(self, door: str, seconds: float):
        node, library, chrome = programs()
        kept = {key: value for key, value in renderer.environment().items() if not key.startswith("HYPERFRAMES_")}
        self.end = time.monotonic() + seconds
        self.program = subprocess.Popen([node, str(RUNNER), library, chrome, door], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=kept, start_new_session=sys.platform != "win32")
        self._clock = threading.Timer(seconds, self._stop)

    def _stop(self) -> None:
        """The program and the browser that it started, whatever state they are in."""
        try:
            os.killpg(self.program.pid, signal.SIGKILL) if sys.platform != "win32" else self.program.kill()
        except (OSError, AttributeError):
            pass

    def __enter__(self) -> Browser:
        self._clock.start()
        try:
            self._answer()
        except Unread:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_) -> None:
        try:
            self.program.stdin.write(b'{"does": "end"}\n')
            self.program.stdin.flush()
            self.program.wait(4)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        self._clock.cancel()
        self._stop()
        self.program.communicate()

    def left(self) -> float:
        return self.end - time.monotonic()

    def ask(self, does: str, **what) -> dict:
        try:
            self.program.stdin.write(json.dumps({"does": does, **what}).encode() + b"\n")
            self.program.stdin.flush()
        except (OSError, ValueError):
            raise Unread("the browser stopped") from None
        return self._answer()

    def _answer(self) -> dict:
        line = self.program.stdout.readline()
        if not line:
            if self.left() <= 0:
                raise Unread("the page took too long")
            said = (self.program.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()
            raise Unread(f"the browser did not start ({next((one.strip() for one in said if 'rror' in one), 'no reason given')[:160]})")
        answer = json.loads(line)
        if "failed" in answer:
            raise Unread(answer["failed"])
        return answer


# --- the logo ---------------------------------------------------------------------------------------------

def _names(facts: dict) -> list[str]:
    """How this site can call itself, in letters and digits alone."""
    host = re.sub(r"^www\.", "", re.sub(r"^\w+://", "", facts["url"]).split("/")[0].split(":")[0])
    title = re.split(r"\s[|\-–—·•:]\s|[|–—•:]\s", facts["title"])
    said = [host.split(".")[0] if host.count(".") < 2 else max(host.split(".")[:-1], key=len), facts["name"], title[0], title[-1], *(one["name"] for one in facts["declared"])]
    return [one for one in dict.fromkeys(re.sub(r"[\W_]", "", text.casefold()) for text in said) if 2 <= len(one) <= 40]


def score(one: dict, names: list[str]) -> tuple[float, list[str]]:
    """How much one thing on the page is like the owner's logo, and what speaks for it."""
    much, why = 0.0, []
    said = re.sub(r"[\W_]", "", f"{one['said']} {one['text']}".casefold())
    file = re.sub(r"[\W_]", "", one["src"].rsplit("/", 1)[-1].casefold()) if not one["src"].startswith("data:") else ""
    called = any(name in said or (len(said) > 3 and said in name) or (len(name) > 3 and name in file) for name in names)
    top = one["y"] < 260
    for points, holds, reason in ((5, one["leads"] == "home", "it leads home"), (3, one["head"], "it stands in the head of the page"), (3, one["named"], "it is called a logo"), (1, one["near"] and not one["named"], ""),
                                  (2.5, called, "it bears the name of the site"), (1.5, top, "")):
        if holds:
            much += points
            why += [reason] if reason else []
    ratio = one["w"] / max(1, one["h"])
    much -= 6 * (one["leads"] == "away") + 5 * (one["crowd"] >= 4 and one["leads"] != "home" and not (top and (called or one["named"]))) + 4 * (one["button"] and not called) + 2.5 * (one["foot"] and not top)
    much -= 3 * (one["leads"] == "site") + 3 * (one["y"] > 1200 and not one["foot"]) + 2 * (one["w"] < 24 and one["h"] < 24) + 1.5 * (one["h"] > 220) + (2 if one["kind"] == "text" else 0)
    much -= 9 * bool((HOME.fullmatch(one["link"]) or HOME.fullmatch(one["said"]))) + 2.5 * (ratio < 1.6 and not called and not one["named"])     # a little house, not a logo
    much += .8 * (ratio >= 1.8 and one["w"] >= 60) + (.4 if one["kind"] == "svg" else 0)
    much -= 4 * bool(re.search(r"\b(?:search|menu|cart|bag|account|close|arrow|flag|chevron|user|phone|avatar)\b", one["own"], re.I) and not called)
    return much, why


def logo_of(facts: dict) -> list[dict]:
    """What can be the owner's logo, the likeliest first, each with how sure that is and what speaks for it."""
    names, out = _names(facts), []
    for one in facts["logos"]:
        much, why = score(one, names)
        if one["kind"] in ("mixed", "text") and one["leads"] == "home" and not _whole(one, facts["logos"], names):
            much -= 6
        elif one["kind"] == "mixed" and one.get("inside", 0) > 1:
            much += 1.5     # a sign and a name that are two drawings are one logo
        out.append({**one, "much": much, "why": why})
    out.sort(key=lambda one: -one["much"])
    kept: list[dict] = []
    for one in out:
        if one["much"] >= 4 and not any(one["src"] and one["src"] == other["src"] for other in kept):
            kept.append(one)
    return [{**one, "sure": HIGH if one["much"] >= 11 else FAIR if one["much"] >= 7 else LOW, "from": listed(one["why"][:3]) if one["why"] else "its place on the page"} for one in kept[:7]]


def _whole(link: dict, all_: list[dict], names: list[str]) -> bool:
    """Whether a link home is the logo as a whole, words and all, or only holds it beside something else."""
    inside = [one for one in all_ if one["kind"] in ("img", "svg", "background", "mask") and _overlap(one, link) > .9]
    if link["w"] > 520 or link["h"] > 200:
        return False
    if len(inside) == 1 and inside[0]["w"] / max(1, inside[0]["h"]) > 1.9:
        return False     # one wide drawing is the name already
    text = re.sub(r"[\W_]", "", link["text"].casefold())
    return not text or any(text in name or name in text for name in names)


def _overlap(a: dict, b: dict) -> float:
    """How much of the smaller one lies in the other."""
    wide = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
    high = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
    return max(0, wide) * max(0, high) / max(1, min(a["w"] * a["h"], b["w"] * b["h"]))


def as_shown(screen: str, clip: dict, alone: bytes) -> tuple[np.ndarray | None, str]:
    """A logo that was cut out, and the ground on which the page shows it. A logo in black or white takes the tone in which it is
    seen: a head of a page turns its logo over with what lies under it, and a blend does the same."""
    page, logo = cv2.imdecode(np.frombuffer(base64.b64decode(screen), np.uint8), cv2.IMREAD_COLOR), cleared(alone)
    whole = pictures._decode_rgba(alone)
    x, y, w, h = (round(clip[key]) for key in ("x", "y", "width", "height"))
    seen = page[y:y + h, x:x + w]
    if logo is None or min(seen.shape[:2]) < 4:
        return logo, "#ffffff"
    small = cv2.resize(whole, (seen.shape[1], seen.shape[0]), interpolation=cv2.INTER_AREA)
    free, full = small[:, :, 3] < 3, small[:, :, 3] > 235
    ground = np.median(seen[free] if free.sum() > 20 else seen.reshape(-1, 3), axis=0)
    solid = logo[logo[:, :, 3] > 200][:, :3].astype(np.float32)
    if full.sum() > 12 and len(solid) and np.ptp(solid.mean(axis=0)) < 14 and float(solid.std(axis=0).max()) < 20:
        tone = np.median(seen[full], axis=0)
        if np.abs(tone - solid.mean(axis=0)).max() > 90 and np.ptp(tone) < 30:
            logo[:, :, :3] = tone.astype(np.uint8)
    return logo, "#%02x%02x%02x" % tuple(int(n) for n in ground[::-1])


def cleared(blob: bytes) -> np.ndarray | None:
    """A logo alone: its margin goes, and so does the plain ground of a picture that has one."""
    seen = pictures._decode_rgba(blob)
    if seen is None or not (seen[:, :, 3] > 24).any():
        return None
    inner = pictures._trim_rgba(seen)
    if (inner[:, :, 3] > 250).mean() > .97:
        edge = np.concatenate([inner[1, :, :3], inner[-2, :, :3], inner[:, 1, :3], inner[:, -2, :3]]).astype(np.float32)
        ground = np.median(edge, axis=0)
        if (np.abs(edge - ground).max(axis=1) < 14).mean() > .97 and (alone := _lifted(inner[:, :, :3].astype(np.float32), ground)) is not None:
            inner = pictures._trim_rgba(alone)
    return inner


def untiled(logo: np.ndarray, on: tuple[int, int, int]) -> np.ndarray:
    """A logo that is put together of several things on the page, without the tiles in the colour of the page that lie under some."""
    ground = np.array(on[::-1], np.float32)
    tiles = (logo[:, :, 3] > 200) & (np.abs(logo[:, :, :3].astype(np.float32) - ground).max(axis=2) < 6)
    if tiles.sum() < .03 * max(1, (logo[:, :, 3] > 200).sum()):
        return logo
    share = logo[:, :, 3:].astype(np.float32) / 255
    alone = _lifted(logo[:, :, :3] * share + ground * (1 - share), ground)
    return logo if alone is None else pictures._trim_rgba(alone)


def _lifted(colour: np.ndarray, ground: np.ndarray) -> np.ndarray | None:
    """A drawing without the one colour that it lies on. Only the soft edge of a thing lets the ground through, and takes the colour of
    the thing beside it. A part in a pale colour is no less there than a black one."""
    away = np.linalg.norm(colour - ground, axis=2).astype(np.float32)
    if not (away > 30).any():
        return None
    near = np.ones((5, 5), np.uint8)
    edge = (cv2.dilate((away < 12).astype(np.uint8), near) > 0)
    full = (away > 24) & (away >= .92 * cv2.dilate(away, near))      # where a thing is most itself
    _, names = cv2.distanceTransformWithLabels((~full).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    y, x = np.where(full)
    own = np.zeros((names.max() + 1, 3), np.float32)
    own[names[y, x]] = colour[y, x]
    thing = own[names] - ground
    share = np.clip(((colour - ground) * thing).sum(axis=2) / np.maximum(1, (thing ** 2).sum(axis=2)), 0, 1)
    out = np.zeros((*away.shape, 4), np.uint8)
    out[:, :, :3] = np.where(edge[..., None], own[names], colour).round().astype(np.uint8)
    out[:, :, 3] = np.where(edge, np.where(away < 12, 0, share * 255), 255).astype(np.uint8)
    return out


def _same(a: np.ndarray, b: np.ndarray | None, most: float = 9) -> bool:
    """Whether a drawing alone looks as it did on the page."""
    if b is None or min((a[:, :, 3] > 60).sum(), (b[:, :, 3] > 60).sum()) == 0:      # a drawing can come out empty when it stands alone
        return False
    a, b = (one[np.s_[y.min():y.max() + 1, x.min():x.max() + 1]] for one in (a, b) for y, x in [np.where(one[:, :, 3] > 60)])
    if abs(math.log(a.shape[1] / a.shape[0] * b.shape[0] / b.shape[1])) > .06:
        return False
    small = [cv2.resize(one, (240, max(8, round(240 * a.shape[0] / a.shape[1]))), interpolation=cv2.INTER_AREA).astype(np.float32) for one in (a, b)]
    over = [one[:, :, :3] * (one[:, :, 3:] / 255) + 128 * (1 - one[:, :, 3:] / 255) for one in small]
    return float(np.abs(over[0] - over[1]).mean()) < most


def safe_drawing(svg: str) -> str:
    """An SVG that can lie in a folder of a person: outlines alone, with nothing that runs, loads or needs a font. Else nothing."""
    text = re.sub(r"<!--.*?-->|<\?.*?\?>|<!DOCTYPE[^>]*>", "", svg or "", flags=re.S).strip()
    return text if text.startswith("<svg") and text.endswith("</svg>") and len(text) < 400_000 and not _UNSAFE_SVG.search(text) else ""


# --- the typeface -----------------------------------------------------------------------------------------

def shelf() -> list[dict]:
    """Our own fonts: each record, with its file."""
    return [{**yaml.safe_load(one.read_text(encoding="utf-8")), "path": paths.fonts_dir() / yaml.safe_load(one.read_text(encoding="utf-8"))["file"]} for one in sorted(paths.fonts_dir().glob("*.yaml"))]


def _covers(record: dict, text: str) -> bool:
    runs = [tuple(int(n, 16) for n in run.split("-")) for run in record["covers"]]
    return all(any(a <= ord(c) <= b for a, b in runs) for c in text if c.isalpha())


def serifs(shape: dict) -> bool:
    """Whether letters have serifs: feet that are wider than the stem, or strokes of two weights, as in an italic without feet."""
    return shape["serif"] > .5 or shape["thin"] < .58


def far(a: dict, b: dict) -> float:
    """How far two shapes of letters are from each other. Serifs count most, because everybody sees them."""
    return (3.0 * (serifs(a) != serifs(b)) + 2.5 * (a["mono"] != b["mono"]) + 9 * abs(math.log(a["wide"] / b["wide"])) + 6 * abs(a["x"] - b["x"])
            + 1.2 * abs(math.log(max(a["stem"], .02) / max(b["stem"], .02))) + .8 * abs(a["thin"] - b["thin"]) + .8 * min(1, abs(a["slant"] - b["slant"]) * 4))


def type_of(facts: dict, ours: list[dict]) -> dict | None:
    """The typeface of the headlines and the one of our own fonts that stands for it: the very one when the site names it or its
    file does, else the nearest by its shape. `ours` holds our records with the `shape` of each."""
    heads = [one for one in facts["heads"] if one.get("shape")]
    if not heads:
        return None
    main = heads[0]
    leans = main["style"] != "normal" or main["shape"]["slant"] > .1
    can = [one for one in ours if one.get("shape") and (leans or one["styles"][0]["style"] == "normal")]      # to its owner an italic is another typeface
    reads = [one for one in can if _covers(one, main["sample"])]
    names = {_plain(main["font"]), _plain(main["family"].split(",")[0])}
    near = min(reads or can, key=lambda one: (_plain(one["family"]) not in names, far(main["shape"], one["shape"])), default=None)      # one font has other shapes in its cut for text, for headlines or at another weight
    if near is None:
        return None
    wide = main["shape"]["wide"]
    away = far(main["shape"], near["shape"])
    same = _plain(near["family"]) in names
    return {"theirs": _family(main) if not same or _plain(_family(main)) in names else near["family"], "sample": main["sample"], "weight": round(main["weight"]), "width": "narrow" if wide < .84 else "wide" if wide > 1.06 else "normal", "serif": serifs(main["shape"]),
            "ours": near["font"], "family": near["family"], "same": same, "sure": HIGH if same or away < .9 else FAIR if away < 2.2 else LOW,
            "from": f"the headlines, such as \u201c{main['sample'][:60]}\u201d", **({} if reads else {"lacks": True})}


_ADDED = re.compile(r"^_+|_[0-9a-f]{5,}.*$|-[0-9a-f]{8,}$|[-_ ]?fallback.*$", re.I)      # what a building kit writes around the name of a font


def _plain(name: str) -> str:
    """The name of a font without what a site, a file or a building kit adds: `__Inter_a1b2c3`, `Inter Variable`, `Inter-Bold`, `Inter
    Fallback` and `Inter Display` are all Inter. `Inter Tight` and `Interstate` are other fonts."""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])|[\W_]+", " ", _ADDED.sub("", name.strip(" \"'"))).casefold().split()
    while len(words) > 1 and re.fullmatch(r"variable|var|vf|web|webfont|fonts?|text|display|headline|\d+pt|roman|regular|normal|italic|(?:extra|semi|demi|ultra)?(?:thin|light|medium|bold|black)|book|extra|semi|demi|\d{3}|latin|ext|subset", words[-1]):
        words.pop()
    return "".join(words)


def _family(head: dict) -> str:
    """The name of a font as a person knows it: what the style sheet calls a font of the site, or the one of the computer that stood in."""
    first = head["family"].split(",")[0].strip(" \"'")
    told = re.sub(r"^\.SF.*", "San Francisco", head["font"].strip()) or first
    named = _ADDED.sub("", first).replace("_", " ").strip()
    return (named if head.get("loaded") and len(named) > 1 and not named.startswith("var(") else told)[:60]


# --- one reading ------------------------------------------------------------------------------------------

def read(url: str, out: Path, *, seconds: float = WITHIN_S) -> dict:
    """What a page shows of its brand, with the logo as `logo.png` (and `logo.svg`) in `out`. Raises `Unread` when no browser read it."""
    brand_crawl.validate_crawl_url(url, resolve_dns=False)
    try:
        with public_door.Door() as door, Browser(door.url, seconds) as browser:
            look = _seen(browser, url, out)
    except (LookupError, TypeError, ValueError, ArithmeticError, cv2.error) as no:      # a page can hold anything, and none of it may stop the call
        raise Unread(f"the page could not be measured ({type(no).__name__})") from no
    return {**look, **({"refused": sorted(set(door.refused))[:10]} if door.refused else {})}


def _seen(browser: Browser, url: str, out: Path) -> dict:
    facts = _opened(browser, url=url)
    out.mkdir(parents=True, exist_ok=True)
    (out / "page.jpg").write_bytes(base64.b64decode(facts["picture"]))
    logos = _logos(browser, facts, out)
    if not logos and browser.left() > 12:      # the page came late, or loaded itself again in between
        facts |= _opened(browser)
        (out / "page.jpg").write_bytes(base64.b64decode(facts["picture"]))
        logos = _logos(browser, facts, out)
    if not logos or logos[0]["sure"] == LOW:
        logos = _told(browser, facts, out, logos)
    facts |= browser.ask("look", seconds=min(6.0, browser.left() - 4))
    facts |= {"grounds": [grounds(screen) for screen in facts["screens"]], "head": grounds(facts["screens"][0], head=True)}
    drawn = (logos[0]["colours"], logos[0]["on"]) if logos else ({}, "#ffffff")
    colours = colours_of(facts, *drawn)
    if colours["accent"]["sure"] == LOW:
        colours = colours_of(facts, *drawn, _elsewhere(browser, facts))
    return {"url": facts["url"], "name": facts["name"] or (facts["declared"][0]["name"] if facts["declared"] else ""), "language": facts["language"], "logo": logos[0] if logos else None, "other_logos": logos[1:],
            "colours": colours, "type": type_of(facts, _ours(browser, facts)), "page": "page.jpg", "html": facts["html"]}


def _opened(browser: Browser, **what) -> dict:
    """What can be seen on the page at once. A site that shows a browser its wall instead was not read, and is not asked again."""
    facts = browser.ask("open", **what, seconds=max(3.0, browser.left() - 8))
    if facts["status"] < 400 and _empty(facts) and browser.left() > 14:      # it writes itself, and later than others
        facts |= {**browser.ask("open", late=True, seconds=browser.left() - 8), "status": facts["status"]}
    if facts["status"] >= 400 or _empty(facts) or facts["chars"] < 700 and _WALL.search(f"{facts['title']} {facts['url']}"):
        raise Shut(f"the site did not let a browser read it ({facts['status'] or 'no answer'}: {facts['title'][:80] or 'an empty page'})")
    return facts


def _empty(facts: dict) -> bool:
    return facts["chars"] < 40 and not facts["logos"]


def _elsewhere(browser: Browser, facts: dict) -> list[tuple[str, str]]:
    """The strong colours that the site shows beside its page, each with where: its icon, its preview picture, and the colours that it
    names. A name in a style sheet counts only when it says that it is the brand's."""
    home = urljoin(facts["url"], "/")
    out, icon = [], None
    for src in [*facts["icons"], urljoin(home, "apple-touch-icon.png"), urljoin(home, "favicon.ico")]:
        if icon or browser.left() < 4:
            break
        icon = flat_colour(_fetched(browser, facts["url"], src) or b"")
    if icon:
        out.append((icon, ICON))
    if facts["preview"] and browser.left() > 4 and (flat := flat_colour(_fetched(browser, facts["url"], facts["preview"]) or b"")):
        out.append((flat, "its preview picture"))
    out += [(colour, "the colour that the site gives a browser") for colour in filter(None, (_hex(facts["theme"]), _hex(facts["mask"]))) if strong(colour)][:1]
    out += [(colour, "its style sheet") for name, colour in facts["vars"].items() if re.fullmatch(r"--(?:\w+-)*?(?:color|colour|clr)?-?(?:brand|primary)(?:-(?:color|colour|main|base|default|500))?", name, re.I) and strong(colour) and colour not in STOCK and not BORROWED.match(name)][:1]
    return out


def _fetched(browser: Browser, page: str, src: str) -> bytes | None:
    """A picture that the page only names, through the same door."""
    try:
        address = brand_crawl.validate_crawl_url(urljoin(page, src), resolve_dns=False)
        blob = base64.b64decode(browser.ask("image", url=address, seconds=max(.5, min(5.0, browser.left() - 3)))["blob"])
        if (svg := safe_drawing(blob.decode("utf-8", "replace"))) and (size := pictures._svg_natural_size(blob)):
            blob = base64.b64decode(browser.ask("draw", svg=svg, width=size[0], height=size[1])["png"])
        return blob or None
    except (Unread, ValueError):
        return None


def _is_small(natural: list[int]) -> bool:
    """Whether a picture has too few points for a film, where a logo is about 520 wide or 150 high."""
    return min(natural) > 0 and min(520 / natural[0], 150 / natural[1]) > 1.6


def _logos(browser: Browser, facts: dict, out: Path) -> list[dict]:
    """Each thing that can be the logo as a file of its own, the likeliest first."""
    made, places, can = [], [], logo_of(facts)
    for one in can:
        if len(made) >= 3 or browser.left() < 3:
            break
        if any(_overlap(one, other) > .6 for other in places):      # the same drawing for a phone, or inside its own link, is not another logo
            continue
        try:
            tile = _tile(browser, one)
            got = browser.ask("take", n=one["n"], src=one["src"] if one["kind"] != "svg" else "")
        except Unread:
            continue
        picture, on = as_shown(facts["picture"], got["clip"], base64.b64decode(got["png"])) if tile is None else (tile, "#ffffff")
        if picture is None or min(picture.shape[:2]) < 8:
            continue
        if tile is None and one["kind"] in ("mixed", "text"):
            picture = untiled(picture, rgb(on))
        name = f"logo-{len(made) + 1}" if made else "logo"
        found = {"sure": one["sure"], "from": one["from"] + (", in its coloured tile" if tile is not None else ""), "kind": one["kind"], **({"tile": True} if tile is not None else {})}
        svg = safe_drawing(got["svg"]) if tile is None and one["kind"] in ("svg", "img", "background") else ""
        if svg:
            try:
                drawn = cleared(base64.b64decode(browser.ask("draw", svg=svg, width=max(8, one["w"]), height=max(8, one["h"]))["png"]))
            except Unread:
                drawn = None
            if _same(picture, drawn):
                (out / f"{name}.svg").write_text(svg, encoding="utf-8")
                found["drawing"] = f"{name}.svg"
        elif not made and _is_small(got["natural"]):
            if tile is None and (finer := _finer(browser, facts, one, can, picture, got["natural"][0])) is not None:
                picture = finer
            else:
                found["small"] = True
        (out / f"{name}.png").write_bytes(cv2.imencode(".png", picture)[1].tobytes())
        made.append({"file": f"{name}.png", **found, "wide": picture.shape[1], "high": picture.shape[0], "colours": shares(picture), "on": on})
        places.append(one)
    return made


def _tile(browser: Browser, one: dict) -> np.ndarray | None:
    """A logo with the tile in which it stands, when that is one flat colour with something on it. A black square is no colour, and is
    lost on a dark ground."""
    if not one.get("tile"):
        return None
    alone = pictures._trim_rgba(pictures._decode_rgba(base64.b64decode(browser.ask("take", n=one["tile"]["n"], src="", whole=True)["png"])))
    much = shares(alone) if alone is not None and (alone[:, :, 3] > 200).mean() > .6 else {}
    first = max(much, key=much.get, default="#000000")
    return alone if len(much) > 1 and much[first] > .4 and chroma(first) >= CHROMA else None


def _told(browser: Browser, facts: dict, out: Path, made: list[dict]) -> list[dict]:
    """The logos that were seen, with the one that the site names or holds out of sight when none of them is sure."""
    names = _names(facts)
    told = [(one["logo"], "the file that the site names as its logo for search engines") for one in facts["declared"] if one["logo"]][:1]
    told += [(one["src"], "a picture of the page that is called its logo and was out of sight") for one in sorted(facts["hidden"], key=lambda one: -one["wide"]) if _called(one["said"], names)][:2]
    for src, why in told:
        if browser.left() > 4 and (named := _named(browser, facts["url"], src, why, out)):
            return [named, *made] if not made else [*made, named]
    return made


def _finer(browser: Browser, facts: dict, one: dict, can: list[dict], picture: np.ndarray, wide: int) -> np.ndarray | None:
    """The same logo with more points: from a finer size of the picture, a drawing elsewhere on the page, or the file for search engines."""
    drawings = [other["src"] for other in can if other is not one and ".svg" in other["src"]]
    for src in [*one["larger"], *drawings, *(told["logo"] for told in facts["declared"] if told["logo"]), *(other["src"] for other in facts["hidden"] if ".svg" in other["src"])][:5]:
        if browser.left() < 5:
            break
        finer = cleared(blob) if (blob := _fetched(browser, facts["url"], src)) else None
        if finer is not None and finer.shape[1] > 1.4 * wide and _same(picture, finer, 20):
            return finer
    return None


def _called(said: str, names: list[str]) -> bool:
    """Whether the words beside a picture hold the name of the site, or its first long word, as `innocent` of `innocentdrinks`."""
    return any(len(word) > 4 and any(name.startswith(word) for name in names) for word in re.split(r"[\W_\d]+", said.casefold()))


def _named(browser: Browser, page: str, src: str, why: str, out: Path) -> dict | None:
    """The logo that a page only names, when none was seen on it."""
    blob = _fetched(browser, page, src)
    picture = cleared(blob) if blob else None
    if picture is None or min(picture.shape[:2]) < 24:
        return None
    (out / "logo-named.png").write_bytes(cv2.imencode(".png", picture)[1].tobytes())
    return {"file": "logo-named.png", "sure": FAIR, "from": why, "kind": "named", "wide": picture.shape[1], "high": picture.shape[0], "colours": shares(picture), "on": "#ffffff"}


def _ours(browser: Browser, facts: dict) -> list[dict]:
    """Our own fonts with their shapes, at the weight that the headlines have, as far as each goes."""
    weight = facts["heads"][0]["weight"] if facts["heads"] else 700
    ours, faces = shelf(), []
    for one in ours:
        style = one["styles"][0]
        low, high = style["weight"]
        faces.append({"blob": base64.b64encode(one["path"].read_bytes()).decode(), "range": f"{low} {high}", "style": style["style"], "weight": min(high, max(low, weight))})
    try:
        measured = browser.ask("fonts", faces=faces)["shapes"]
    except Unread:
        return []
    return [{**one, "shape": shape} for one, shape in zip(ours, measured)]
