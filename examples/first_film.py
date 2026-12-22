"""Render the included 12-second motion example with no generation or uploads.

From a checkout after setup, run .venv/bin/python -m examples.first_film.
From an installed environment, run python /path/to/examples/first_film.py.
"""
from __future__ import annotations

import argparse
import array
import io
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
import wave


RATE = 48000


def _wav(values, db):
    rms = math.sqrt(sum(x * x for x in values) / len(values))
    gain = min(10**(db / 20) / rms, .79 / max(map(abs, values)))
    pcm = array.array("h", (round(x * gain * 32767) for x in values))
    if sys.byteorder != "little":
        pcm.byteswap()
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        output.writeframes(pcm.tobytes())
    return stream.getvalue()


def _ring():
    """Alternate two bells on the hammer extremes."""
    rng = random.Random(3181)
    samples = [0.0] * int(.735 * RATE)
    partials = ((1, .63, .083), (1.017, .2, .042), (1.51, .31, .066),
                (2.43, .19, .044), (3.78, .14, .031), (4.22, .07, .027))
    for i, gain in enumerate((1, .80, .93, .83, .96, .79, .94)):
        f = (1367, 1598)[i % 2] * (1 + rng.uniform(-.003, .003))
        offset = round(i * .088 * RATE)
        for j in range(len(samples) - offset):
            t = j / RATE
            attack = min(1, t / .0011)
            metal = sum(a * math.exp(-t / d) * math.sin(math.tau * f * m * t) for m, a, d in partials)
            thud = math.exp(-t / .008) * (.31 * rng.uniform(-1, 1) + .32 * math.sin(math.tau * 343 * t))
            samples[offset + j] += gain * attack * (metal + thud)
    return _wav([x * min(1, (len(samples) - i) / 960) for i, x in enumerate(samples)], -20)


def _grind():
    """Synthesize the burr and powder hiss from scratch."""
    rate = RATE
    rng = random.Random(91712)
    out = [0.0] * round(.626 * rate)
    sin, exp, tau = math.sin, math.exp, math.tau

    # The burr briefly comes under load, slowing before it stops. Filtered noise
    # follows individual teeth. The softer low band vents over the rim 190 ms in.
    phase = low = mid = high = 0.0
    for i in range(len(out)):
        t = i / rate
        phase += tau * (147 - 57 * min(1, t / .38) + 7 * sin(40 * t)) / rate
        noise = rng.uniform(-1, 1)
        low += .063 * (noise - low)
        mid += .17 * (noise - mid)
        high += .37 * (noise - high)
        bite = (1 - exp(-t / .012)) * exp(-(t / .308) ** 5)
        puff = max(0, t - .185)
        hiss = (1 - exp(-puff / .032)) * exp(-(puff / .19) ** 2)
        teeth = .63 + .30 * sin(phase) + .17 * sin(phase * 1.47)
        out[i] = bite * (.075 * sin(phase) + .039 * sin(2 * phase) + .49 * teeth * (high - low))
        out[i] += hiss * (.73 * low + .25 * (mid - low))

    # Overlapping brittle fractures. Early beans are larger and split into
    # multiple progressively smaller and brighter fragments.
    for j in range(68):
        onset = .005 + .318 * (j / 68) ** 1.28 + rng.uniform(-.0023, .0023)
        at = int(onset * rate)
        weight = (1 - onset / .4) * rng.uniform(.39, .94)
        freq = rng.uniform(530, 1410) * (1 + onset)
        decay = rng.uniform(.003, .009)
        previous = 0
        for k in range(round(decay * 6 * rate)):
            t = k / rate
            previous += .52 * (rng.uniform(-1, 1) - previous)
            a = tau * freq * t * (1 - .13 * t / (t + .003))
            click = .28 * sin(a) + .13 * sin(a * 2.61) + .74 * previous
            out[at + k] += weight * min(1, t / .00042) * exp(-t / decay) * click
    return _wav([math.tanh(1.68 * v) * min(1, (len(out) - i) / 1700) for i, v in enumerate(out)], -19.5)


def render_sample(workspace, *, check_only=False):
    from core import tools

    def call(tool, **args):
        result = tools.call(workspace, tool, args)
        if not result["ok"]:
            raise RuntimeError(result["errors"])
        return result

    def require_free(checked):
        estimate = checked["estimate"]
        if estimate["rows"] or estimate["leaves"] or estimate["to_pay_usd"] != 0:
            raise RuntimeError("Stopped before rendering. The sample must have no paid items or uploads.")

    status = call("context", include_catalog=False)
    if status["accounts"] or status["boards"] or status["runs"]:
        raise ValueError("Run this example in an empty Workspace.")
    account = call("account", action="create", name="Coffee studio", language="en")["account"]
    board = call("style", action="fork", account=account, pack="faceless-story")["board"]["id"]
    folder = Path(__file__).with_name("first-film")
    scoped = workspace.for_account(account)
    scoped.write(scoped.path("scenes", "grind.html"), (folder / "grind.html").read_bytes())
    scoped.write(scoped.path("scenes", "ringer.wav"), _ring())
    scoped.write(scoped.path("scenes", "crunch.wav"), _grind())
    brief = json.loads((folder / "brief.json").read_text(encoding="utf-8"))
    route = call("plan", action="route", account=account, board=board, plan=brief)
    if route["mode"] != "local" or not route["plan"] or route["plan"]["items"]:
        raise RuntimeError("This example requires local motion graphics.")
    args = route["next"]["args"]
    require_free(call("plan", **{**args, "dry_run": True}))
    report = {"workspace": str(workspace.root), "board": board, "mode": route["mode"],
              "uploads": [], "estimate_usd": 0, "account": account}
    if check_only:
        return report
    plan = call("plan", **{**args, "dry_run": False})
    require_free(plan)
    if plan["next"]["tool"] != "render":
        raise RuntimeError(plan["next"])
    result = call("render", action="both", engine="auto", account=account, run=plan["run"]["id"])
    if result.get("status") != "ready":
        raise RuntimeError(result.get("rows", result["did"]))
    paths = [workspace.path(p) for p in result["workspace_outputs"] if p.endswith(".mp4")]
    if len(paths) != 1 or not paths[0].is_file():
        raise RuntimeError("Expected one finished video in this Workspace.")
    return {**report, "video": str(paths[0]), "verified": True}


def main():
    parser = argparse.ArgumentParser(description="Make a local motion-design example in a new Workspace.")
    parser.add_argument("--check-only", action="store_true", help="Check the free Estimate and stop before rendering.")
    parser.add_argument("--parent", type=Path, help="Existing parent for the new Workspace.")
    args = parser.parse_args()
    os.environ["OPENCLIPS_NO_DOTENV"] = "1"
    for key in list(os.environ):
        if key.endswith("_API_KEY"):
            del os.environ[key]
    from adapters.host import Local
    from core.workspace import Workspace

    parent = args.parent or os.getenv("PANE_SCRATCH_DIR") or Path.home()
    root = Path(tempfile.mkdtemp(prefix="openclips-coffee-", dir=parent)).resolve()
    print(f"Preparing the local animation in {root}", flush=True)
    try:
        result = render_sample(Workspace(root, Local(root)), check_only=args.check_only)
    except (RuntimeError, ValueError) as problem:
        parser.exit(1, f"{problem}\n")
    print("Local Kit animation · $0.00 · no uploads")
    if args.check_only:
        print("Plan checked. Workspace", root)
    else:
        print("Verified video", result["video"])


if __name__ == "__main__":
    main()
