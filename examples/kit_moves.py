"""Turn a closing-time offer into a bakery ad with the local Kit. Run python -m examples.kit_moves."""
from __future__ import annotations

import argparse
import array
from datetime import datetime
import io
import json
import math
import os
import random
from pathlib import Path
import sys
import tempfile
import wave


FOLDER = Path(__file__).with_name("kit-moves")


def read_offer(path):
    """Only short, printable copy enters the artwork. The ad never infers a discount."""
    offer = json.loads(Path(path).read_text(encoding="utf-8"))
    bounds = {"shop": 22, "product": 20, "deal": 18, "draft": 44, "time": 8, "deadline": 8}
    if not isinstance(offer, dict) or set(offer) != {*bounds, "count"}:
        raise ValueError("Use the same fields as kit-moves/offer.json.")
    for key, limit in bounds.items():
        value = offer[key]
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > limit:
            raise ValueError(f"Provide {key} as one line of 1 to {limit} characters.")
        offer[key] = value.strip()
    if type(offer["count"]) is not int or not 1 <= offer["count"] <= 6:
        raise ValueError("Supply a count from 1 to 6 to fit one tray.")
    now, close = (datetime.strptime(offer[key], "%I:%M %p") for key in ("time", "deadline"))
    minutes = int((close - now).total_seconds() / 60)
    if not 1 <= minutes <= 99:
        raise ValueError("Choose a deadline 1 to 99 minutes after the brief, on the same day.")
    # Only illustrate known items. A donut box or a croissant sandwich isn't a pastry count.
    product = offer["product"].casefold()
    art = "bag"
    if product in ("croissant", "croissants"):
        art = "crescent"
    elif product in ("donut", "donuts", "doughnut", "doughnuts"):
        art = "ring"
    return {**offer, "minutes": minutes, "hour": close.hour % 12, "minute": close.minute, "art": art}


def _score(start, seconds):
    """Play the same original music under both versions of the eight-second ad."""
    rate = 48_000
    samples = array.array("f", [0]) * (seconds * rate)
    def add(at, length, waveform):
        # Let each musical phrase resolve inside the export boundaries.
        length = min(length, next(end for end in (8, 16, 22) if end > at) - at)
        offset = round((at - start) * rate)
        if 0 <= offset < len(samples):
            for i in range(min(round(rate * length), len(samples) - offset)):
                t = i / rate
                samples[offset + i] += waveform(t) * min(1, 1200 * t, 90 * (length - t))

    def pluck(at, pitch, gain):
        # Karplus–Strong string. Seed by event so the short export has the same performance.
        hz = 440 * 2 ** ((pitch - 69) / 12)
        rng = random.Random(round(at * rate) + pitch)
        length = round(rate / hz - .5)
        # A smooth displacement keeps the attack soft enough to hear the door and printer.
        point = rng.uniform(.22, .37)
        string = [min(x / point, (1 - x) / (1 - point)) - .5 + rng.uniform(-.025, .025)
                  for x in (j / length for j in range(length))]
        i = 0
        decay = math.exp(-4.6 / hz)

        def sample(t):
            nonlocal i
            nxt = (i + 1) % length
            value = string[i] = .5 * (string[i] + string[nxt]) * decay
            i = nxt
            body = math.sin(math.tau * hz * .997 * t) * math.exp(-6 * t)
            return gain * min(1, 180 * t) * (.67 * value + .10 * body)

        add(at, .78, sample)

    def sustain(at, chord, gain):
        # Quiet, slightly detuned string body under the fingerpicked notes.
        lo, mid, hi = (math.tau * 440 * 2 ** ((p - 69) / 12) for p in chord)

        def body(t):
            breath = min(1, 5*t, 2.2*(2-t))
            return gain * breath * math.exp(-.68*t) * (
                .65 * math.sin(lo*t) + .29 * math.sin(2.006*lo*t)
                + .41 * math.sin(mid*t) + .39 * math.sin(.998*hi*t)
            )

        add(at, 2, body)

    # Leave the correction and the three print strokes exposed.
    for at, chord in [(0, (45, 52, 60)), (2, (41, 48, 57)), (4, (43, 50, 59)), (6, (48, 55, 64))]:
        sustain(at, chord, .032)

    for at, pitch in [(0, 45), (.04, 64), (.76, 60), (1.24, 57), (1.74, 52),
                      (2.10, 41), (2.16, 57), (2.21, 60), (2.75, 55), (6.58, 48), (6.66, 60)]:
        pluck(at, pitch, .53)
    for at in (4.70, 5.30, 5.90):
        rng = random.Random(round(at * 100))
        add(at, .18, lambda t: (.017 * rng.uniform(-1, 1) + .019 * math.sin(2930*t + 2300*t*t))
            * (.56 + .44 * math.sin(481*t)) * min(1, 43*t, 38*(.18-t)))
    # One two-second bar per ad beat. Roll neighbouring strings a few milliseconds apart.
    for bar, chord in enumerate([(48, 55, 64), (45, 57, 60), (41, 57, 60), (43, 55, 62),
                                 (48, 55, 64), (41, 57, 60), (48, 55, 64)]):
        sustain(8 + 2 * bar, chord, .046 if bar != 6 else .077)
        for beat, voice in [(0, 0), (.04, 1), (.08, 2), (.76, 2), (1.02, 0), (1.56, 1)]:
            if (bar % 2 == 0 and beat == .76) or (bar % 2 and beat == .04):
                continue
            if bar in (2, 6) and beat > .1:
                continue
            pluck(8 + 2 * bar + beat, chord[voice], .51 if voice == 0 else .33)
    for at, pitch in [(3.86, 48), (4.12, 59), (6.16, 55), (7.36, 64), (7.57, 67),
                      (13.39, 57), (13.65, 60), (16.58, 67), (18.35, 65), (20.47, 67), (21.04, 60)]:
        pluck(at, pitch, .225)
    for at, hz in [(8.03, 881), (8.17, 1318), (14.02, 1046), (20.12, 1318)]:
        add(at, .86, lambda t: .048 * math.exp(-5*t) *
            (math.sin(math.tau*hz*t) + .26 * math.sin(math.tau*2.74*hz*t)))
    pcm = array.array("h", (round(math.tanh(x * 1.35) * 24000) for x in samples))
    if sys.byteorder != "little":
        pcm.byteswap()
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(pcm.tobytes())
    return stream.getvalue()


def prepare(scoped, offer, ad_only, second=None):
    """Keep the shop scene byte-identical in the tutorial and the export."""
    brief = json.loads((FOLDER / "brief.json").read_text(encoding="utf-8"))
    edit = brief["edit"]
    start = 0
    if ad_only:
        ad = next(b for b in edit["beats"] if b["id"] == "ad")
        start, end = ad["start"], ad["end"]
        brief["seconds"] = end - start
        edit["beats"] = [{**ad, "start": 0, "end": brief["seconds"]}]
        edit["audio"]["sfx"] = [{**cue, "at": round(cue["at"] - start, 4)}
                                for cue in edit["audio"]["sfx"] if start <= cue["at"] < end]
    if second and not ad_only:
        cues = edit["audio"]["sfx"]
        cues.append({"kind": "card-slide-1", "at": 16.58, "gain_db": -17, "max_duration_s": .35})
        cues.sort(key=lambda cue: cue["at"])
    art = (FOLDER / "art.js").read_text(encoding="utf-8")
    shop = (FOLDER / "shop.js").read_text(encoding="utf-8")
    ticket = (FOLDER / "ticket.js").read_text(encoding="utf-8")
    icon = (FOLDER / "openclips-icon-flat.svg").read_text(encoding="utf-8")
    def literal(data):
        # Keep customer copy inside a JavaScript string, including tags and marker-like text.
        return json.dumps(data, ensure_ascii=True).replace("<", r"\u003c").replace("/", r"\u002f")

    customer = {key: value for key, value in offer.items() if key != "draft"}
    for beat in edit["beats"]:
        name = beat["id"]
        markup = (FOLDER / f"{name}.html").read_text(encoding="utf-8")
        markup = markup.replace("<!-- icon -->", icon.replace("tile", name + "-tile"))
        markup = markup.replace("/* art */", art).replace("/* shop */", shop)
        payload = literal(offer if name == "opener" else customer)
        markup = markup.replace("/* ticket */", ticket).replace("/* offer */", payload)
        if name == "finish":
            markup = markup.replace("/* second */", literal(second))
        scoped.write(scoped.path(beat["scene"]), markup)
    scoped.write(scoped.path("scenes", "score.wav"), _score(start, brief["seconds"]))
    return brief


def render_sample(workspace, *, check_only=False, ad_only=False, offer_path=FOLDER / "offer.json",
                  fps=30):
    """Fork the Style Pack and check the same local plan before and after Run creation."""
    from core import tools

    if type(fps) is not int or fps not in (30, 60):
        raise ValueError("Choose 30 or 60 frames per second.")

    def call(tool, **args):
        result = tools.call(workspace, tool, args)
        if not result["ok"]:
            raise RuntimeError(result["errors"])
        return result

    status = call("context", include_catalog=False)
    if status["accounts"] or status["boards"] or status["runs"]:
        raise ValueError("Use an empty Workspace for this example.")
    offer = read_offer(offer_path)
    account = call("account", action="create", name="OpenClips Skills", language="en",
                   presenter_mode="footage_only")["account"]
    board = call("style", action="fork", account=account, pack="prompts-kit")["board"]["id"]
    second = None
    if not ad_only and Path(offer_path).resolve() == (FOLDER / "offer.json").resolve():
        second = read_offer(FOLDER / "second-offer.json")
    brief = prepare(workspace.for_account(account), offer, ad_only, second)
    # Render more samples of the same clock. All picture cues and audio stay in seconds.
    brief["edit"]["fps"] = fps
    route = call("plan", action="route", account=account, board=board, plan=brief)
    if route["mode"] != "local" or not route["plan"] or route["plan"]["items"]:
        raise RuntimeError("This example requires local Kit graphics with no generated items.")

    def check(dry_run):
        result = call("plan", action="check", account=account, plan=route["plan"], dry_run=dry_run)
        cost = result["estimate"]
        if cost["rows"] or cost["leaves"] or cost["total_usd"] != 0 or cost["to_pay_usd"] != 0:
            raise RuntimeError("Stopped before rendering. Expected a $0.00 Estimate and no uploads.")
        return result

    preview = check(True)
    report = {"account": account, "board": board, "workspace": str(workspace.root.resolve()),
              "estimate_usd": preview["estimate"]["total_usd"], "uploads": preview["estimate"]["leaves"]}
    if check_only:
        return report
    checked = check(False)
    if checked["next"]["tool"] != "render":
        raise RuntimeError(checked["next"])
    request = {"action": "both", "account": account, "run": checked["run"]["id"], "engine": "hyperframes"}
    result = call("render", **request)
    # A long render can outlast a single tool call. The same request waits
    # for the existing worker, then verifies the film without starting over.
    while result.get("drawing"):
        if result["next"]["tool"] != "render":
            raise RuntimeError(result["next"])
        result = call("render", **request)
    if result.get("status") != "ready":
        raise RuntimeError(result.get("rows", result["did"]))
    outputs = [workspace.path(p) for p in result["workspace_outputs"] if p.endswith(".mp4")]
    if len(outputs) != 1 or not outputs[0].is_file():
        raise RuntimeError("Expected one verified MP4 in the Workspace.")
    return {**report, "video": str(outputs[0].resolve()), "verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Stop at the Estimate without creating a Run.")
    parser.add_argument("--ad-only", action="store_true", help="Export just the eight-second shop ad.")
    parser.add_argument("--fps", type=int, choices=(30, 60), default=30,
                        help="Draw 30 frames per second for a quick preview or 60 for smoother motion.")
    parser.add_argument("--offer", type=Path, default=FOLDER / "offer.json", help="Use your own offer JSON.")
    parser.add_argument("--parent", type=Path, help="Existing parent directory for a new Workspace.")
    args = parser.parse_args()
    os.environ["OPENCLIPS_NO_DOTENV"] = "1"
    for key in list(os.environ):
        if key.endswith("_API_KEY"):
            del os.environ[key]

    from adapters.host import Local
    from core.workspace import Workspace

    parent = args.parent or os.getenv("PANE_SCRATCH_DIR") or Path.home()
    try:
        root = Path(tempfile.mkdtemp(prefix="openclips-kit-", dir=parent)).resolve()
        print("Workspace", root, flush=True)
        result = render_sample(Workspace(root, Local(root)), check_only=args.check_only,
                               ad_only=args.ad_only, offer_path=args.offer, fps=args.fps)
    except (OSError, RuntimeError, ValueError) as problem:
        parser.exit(1, f"{problem}\n")
    print("Local Kit · $0.00 · no uploads")
    if args.check_only:
        print("Plan checked. No Run created.")
    else:
        print("Verified video", result["video"])


if __name__ == "__main__":
    main()
