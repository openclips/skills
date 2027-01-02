"""What the drawing engine sees in a finished film: when something changes inside a shot, and what a remake leaves empty.

Cuts alone miss most of a drawn film, where one shot can hold a whole story. Both questions run on this computer, cost
nothing, and never raise: a film is measured without them when the engine is not there.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from adapters import renderer

MOST_S = 120.0          # a longer film takes minutes to look through
WAIT_S = 120
GRID = 4                # the picture is looked at in so many columns and rows
WHOLE = 10              # from so many of its 16 parts on, it is the whole picture that changes
JOIN_S = 0.5            # two empty stretches this near to each other are one
SHORT_S = 0.1           # and one that is over sooner than this is a move that came a little late
STRIP = "turns.png"
SHEET = "beside-the-example.jpg"


def _where(cells: list[tuple[int, int]]) -> str:
    """Where in the picture these parts are, in words."""
    if len(cells) >= WHOLE:
        return "the whole picture"
    half = GRID // 2
    rows, cols = {row for row, _ in cells}, {col for _, col in cells}
    down = "top" if max(rows) < half else "bottom" if min(rows) >= half else ""
    across = "left" if max(cols) < half else "right" if min(cols) >= half else ""
    wide = max(rows) - min(rows) > half and max(cols) - min(cols) > half
    return " ".join(word for word in (down, across) if word) or ("most of the picture" if wide else "the middle")


def _turn(window: dict) -> dict:
    kinds, cells = [], []
    for one in window["what"]:
        kind, _, named = one.partition(" ")
        kinds.append(kind)
        cells += [(int(part[1:part.index("c")]), int(part[part.index("c") + 1:])) for part in named.split(",") if part]
    cells = sorted(set(cells)) or [(row, col) for row in range(GRID) for col in range(GRID)]
    top, left = min(row for row, _ in cells), min(col for _, col in cells)
    bottom, right = max(row for row, _ in cells) + 1, max(col for _, col in cells) + 1
    return {"from_s": round(float(window["start"]), 2), "to_s": round(float(window["end"]), 2), "what": list(dict.fromkeys(kinds)),
            "where": _where(cells), "box": [left / GRID, top / GRID, (right - left) / GRID, (bottom - top) / GRID]}


def inside(video: Path, out: Path, film_s: float) -> dict:
    """When something appears, leaves or changes in this film, also where no cut is: `{"turns": [{"from_s", "to_s", "what",
    "where", "box"}], "strip"}`. `box` is left, top, width and height as shares of the picture, and `strip` a picture with
    the moment before and after each. `unread` says why there is nothing."""
    if film_s > MOST_S:
        return {"turns": [], "unread": f"the film is longer than {MOST_S:g} s"}
    try:
        out.mkdir(parents=True, exist_ok=True)
        done = renderer.run(["measure", "events", str(video), "--map", "--grid", f"{GRID}x{GRID}", "--out", str(out / "turns")], cwd=out, timeout=WAIT_S)
        said = json.loads(done.stdout)
        found = {"turns": [_turn(window) for window in said["windows"] if window["what"]]}
        if (strip := Path(str(said.get("strip") or ""))).is_file():
            found["strip"] = str(shutil.copyfile(strip, out / STRIP))
        return found
    except Exception as e:   # no engine on this machine, an answer in another shape, a timeout
        return {"turns": [], "unread": f"{type(e).__name__}: {str(e)[:160]}"}
    finally:
        shutil.rmtree(out / "turns", ignore_errors=True)


def left_empty(example: Path, film: Path, out: Path, film_s: float) -> dict:
    """Where the example shows something and the new film, at the same second, shows a plain ground:
    `{"empty": [[from, to]], "sheet"}`, with the least alike moments of both beside each other in `sheet`.

    The pictures of a remake differ on purpose, so nothing else of the engine's comparison is told. In filmed shots
    a wall or a sky reads as empty too, so this is a place to look at and never a fault by itself."""
    if film_s > MOST_S:
        return {"empty": [], "unread": f"the film is longer than {MOST_S:g} s"}
    try:
        out.mkdir(parents=True, exist_ok=True)
        done = renderer.run(["diff", str(example), str(film), "--json", "--out", str(out / "beside")], cwd=out, timeout=WAIT_S)
        said = json.loads(done.stdout)
        spans: list[list[float]] = []
        for start, end in sorted(said["missing_content"]["spans"]):
            if spans and start - spans[-1][1] <= JOIN_S:
                spans[-1][1] = max(spans[-1][1], end)
            else:
                spans.append([start, end])
        found = {"empty": [[round(a, 2), round(b, 2)] for a, b in spans if b - a >= SHORT_S]}
        if (sheet := Path(str(said.get("sheet") or ""))).is_file():
            found["sheet"] = str(shutil.copyfile(sheet, out / SHEET))
        return found
    except Exception as e:
        return {"empty": [], "unread": f"{type(e).__name__}: {str(e)[:160]}"}
    finally:
        shutil.rmtree(out / "beside", ignore_errors=True)
