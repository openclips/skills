"""Blind comparison of finished films made to the same brief.

It answers one question honestly: which of two films does a judge prefer who does not know where
they came from? It makes the packets and counts the answers. It calls no model and costs nothing:
the judges are people, or agents that you point at one packet each.

    .venv/bin/python tools/film_bench.py prepare --out <folder> --judges 4 \\
        --pair "teaser|brief-teaser.txt|ours=films/a.mp4|theirs=films/b.mp4" [--pair ...]
    .venv/bin/python tools/film_bench.py score --out <folder>

`prepare` writes `packets/judge-1/`, `judge-2/` and so on. For each pair a packet holds the brief,
the two films as `A.mp4` and `B.mp4` with their names, tags and metadata removed, a contact sheet of
each film (two frames a second), every fast change frame by frame, a picture of the sound, and the
measured facts. `index.html` plays both films and saves the answer. Half of the judges see each pair
the other way round. The key stays in `key.json`, outside the packets.

`score` reads `answers/judge-1.json` and so on, puts the names back, and prints wins, mean scores,
how often the film shown as A won, and how likely such a result is by chance alone. That chance counts
briefs and not votes, since every judge of a brief sees the same two films. A handful of briefs shows a
direction and proves nothing, and the report says so.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import audio, video_engine  # noqa: E402

AXES = {
    "idea": "One clear idea that a stranger could retell after one watch with the sound off.",
    "motion": "Movement has weight, cause and rhythm. Nothing stutters, jumps or drifts without a reason.",
    "type": "Words are few, well set, large enough and up long enough to read.",
    "brand": "Colour, mark and tone belong to this company and to no other.",
    "product": "What the product does is shown, specific and believable.",
    "sound": "Sound and picture feel like one thing. Give the middle score when you cannot hear it.",
    "finish": "No flaw that a careful studio would have fixed.",
    "brief": "It delivers what the client asked for.",
}
LABELS = ("A", "B")
SHEET_FPS = 2
SURE = 0.05     # under this chance of a coin doing the same, a result is more than a direction


def parse_pair(text: str) -> dict:
    """`name|brief file|one=film|two=film`."""
    parts = [part.strip() for part in text.split("|")]
    if len(parts) != 4 or not all("=" in film for film in parts[2:]):
        raise SystemExit(f"--pair is `name|brief file|one=film.mp4|two=film.mp4`; got `{text}`")
    films = dict(film.split("=", 1) for film in parts[2:])
    missing = [path for path in (parts[1], *films.values()) if not Path(path).is_file()]
    if len(films) != 2 or missing:
        raise SystemExit(f"A pair needs a brief and two films with different names. Not found: {', '.join(missing) or 'none'}")
    if (strange := [name for name in (parts[0], *films) if not re.fullmatch(r"\w[\w .-]*", name)]):
        raise SystemExit(f"A name becomes a folder: use letters, digits, spaces, dots and dashes. Not `{strange[0]}`")
    return {"name": parts[0], "brief": Path(parts[1]).read_text(encoding="utf-8").strip(), "films": films}


def deal(pairs: list[dict], judges: int, seed: int) -> dict:
    """Which film is A for each judge and pair. Neighbouring judges see a pair the other way round."""
    rng = random.Random(seed)
    key: dict = {}
    for pair in pairs:
        names = sorted(pair["films"])
        rng.shuffle(names)
        for n in range(judges):
            key.setdefault(f"judge-{n + 1}", {})[pair["name"]] = dict(zip(LABELS, names if n % 2 == 0 else names[::-1]))
    return key


def _grid(tiles: list[np.ndarray], columns: int, path: Path) -> None:
    blank = np.zeros_like(tiles[0])
    tiles = tiles + [blank] * (-len(tiles) % columns)
    cv2.imwrite(str(path), np.vstack([np.hstack(tiles[i:i + columns]) for i in range(0, len(tiles), columns)]),
                [cv2.IMWRITE_JPEG_QUALITY, 88])


def _tile(frame: np.ndarray, width: int, at: float) -> np.ndarray:
    tile = cv2.resize(frame, (width, round(frame.shape[0] * width / frame.shape[1])), interpolation=cv2.INTER_AREA)
    cv2.rectangle(tile, (0, 0), (52, 17), (0, 0, 0), -1)
    cv2.putText(tile, f"{at:.2f}", (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
    return tile


def look_at(film: Path, folder: Path) -> dict:
    """The pictures and the facts of one film, made the same way for every film."""
    folder.mkdir(parents=True, exist_ok=True)
    ffmpeg = audio.resolve_media_binary("ffmpeg") or "ffmpeg"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(film), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                    "-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact", str(folder / "film.mp4")], check=True,
                   stdin=subprocess.DEVNULL)
    cap = cv2.VideoCapture(str(film))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    sheet, changes, small, before = [], [], [], None
    step, n = max(1, round(fps / SHEET_FPS)), 0
    ok, frame = cap.read()
    wide = ok and frame.shape[1] > frame.shape[0]
    while ok:
        thumb = cv2.resize(frame, (240 if wide else 150, round(frame.shape[0] * (240 if wide else 150) / frame.shape[1])),
                           interpolation=cv2.INTER_AREA)
        changes.append(float(np.abs(thumb.astype(np.int16) - before).mean()) if before is not None else 0.0)
        before = thumb.astype(np.int16)
        small.append(thumb)
        if n % step == 0:
            sheet.append(_tile(frame, 400 if wide else 230, n / fps))
        n += 1
        ok, frame = cap.read()
    cap.release()
    _grid(sheet, 5 if wide else 8, folder / "sheet.jpg")
    # The moments that change most, each as a row of neighbouring frames: where motion is good or falls apart.
    rows, taken = [], []
    for i in np.argsort(changes)[::-1]:
        if len(taken) == 6 or changes[i] <= 0:
            break
        if all(abs(int(i) - j) > fps * .8 for j in taken):
            taken.append(int(i))
    for i in sorted(taken):
        rows += [_tile(small[min(max(0, j), n - 1)], small[0].shape[1], min(max(0, j), n - 1) / fps) for j in range(i - 4, i + 4)]
    if rows:
        _grid(rows, 8, folder / "changes.jpg")
    facts = video_engine.measure_video(film)
    if facts["has_audio"]:
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(film), "-filter_complex",
                        "[0:a]aformat=channel_layouts=mono,showwavespic=s=1600x240:colors=white[v]", "-map", "[v]", "-frames:v", "1",
                        str(folder / "sound.png")], check=True, stdin=subprocess.DEVNULL)
    return {"width": facts["width"], "height": facts["height"], "seconds": round(facts["duration_s"], 2), "fps": round(fps, 2),
            "sound": facts["has_audio"], "loudness_lufs": facts["integrated_lufs"], "true_peak_db": facts["true_peak_db"],
            "cuts_s": facts["scene_cuts"]}


def _page(judge: str, pairs: list[dict]) -> str:
    """The page on which a person watches each pair and answers."""
    blocks = []
    for pair in pairs:
        name = html.escape(pair["name"])
        films = "".join(f'<figure><video controls preload="metadata" src="{name}/{label}.mp4"></video><figcaption>{label}</figcaption></figure>'
                        for label in LABELS)
        rows = "".join(f'<tr><th>{axis}<small>{html.escape(says)}</small></th>' + "".join(
            f'<td><input type="number" min="1" max="5" data-pair="{name}" data-label="{label}" data-axis="{axis}"></td>' for label in LABELS)
            + "</tr>" for axis, says in AXES.items())
        choice = "".join(f'<label><input type="radio" name="{name}" value="{label}"> {label}</label>' for label in LABELS)
        blocks.append(f'<section data-pair="{name}"><h2>{name}</h2><p>{html.escape(pair["brief"])}</p><div class="films">{films}</div>'
                      f'<table><tr><th></th><th>A</th><th>B</th></tr>{rows}</table><p>Better film: {choice}</p>'
                      f'<textarea data-pair="{name}" placeholder="Why, in a sentence or two"></textarea></section>')
    return f"""<!doctype html><meta charset="utf-8"><title>{judge}</title>
<style>body{{font:16px/1.5 system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem}}.films{{display:flex;gap:1rem}}figure{{margin:0;flex:1}}
video{{width:100%;max-height:70vh;background:#111}}th{{text-align:left}}th small{{display:block;font-weight:400;opacity:.7}}td input{{width:4rem}}
textarea{{width:100%;height:4rem}}</style>
<h1>Two films, one brief</h1><p>Watch A and B once each before you score. Score each from 1 (poor) to 5 (excellent), then choose the better film.</p>
{''.join(blocks)}<button>Save my answers</button>
<script>document.querySelector("button").onclick=()=>{{const out={{}};document.querySelectorAll("section").forEach(s=>{{const p=s.dataset.pair;
const pick=s.querySelector("input[type=radio]:checked");out[p]={{winner:pick&&pick.value,why:s.querySelector("textarea").value,A:{{}},B:{{}}}};
s.querySelectorAll("input[type=number]").forEach(i=>{{if(i.value)out[p][i.dataset.label][i.dataset.axis]=+i.value}})}});
const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(out,null,1)]));a.download="{judge}.json";a.click()}}</script>"""


def _task(pairs: list[dict]) -> str:
    """What an agent that judges is told: the same as a person, plus how to read the pictures."""
    axes = "\n".join(f"- `{axis}`: {says}" for axis, says in AXES.items())
    shape = json.dumps({pairs[0]["name"]: {"winner": "A or B", "why": "...", "A": {axis: 3 for axis in AXES}, "B": {axis: 3 for axis in AXES}}})
    return f"""# Judge two films made to the same brief

You are a creative director. For each folder here, read `brief.txt`, then look at both films. You do not know who made
them, and you should not guess. Watch the films if you can. If you cannot play video, read each film's `sheet.jpg` (two frames a
second, with the time in the corner), `changes.jpg` (the fastest moments, frame by frame) and `sound.png` (the sound over
time), with `facts.json`.

Score both films from 1 (poor) to 5 (excellent) on each of these, and use the whole scale:
{axes}

Then name the better film as a whole. There is no tie. Say what decided it, with times. Judge the film and not its length,
size or file. Write the answer as JSON for all folders, in this shape:

{shape}
"""


def prepare(pairs: list[dict], out: Path, judges: int, seed: int) -> dict:
    """Write one packet for each judge and the key beside them."""
    for made in (out / "packets", out / "films"):
        if made.exists():
            raise SystemExit(f"{made} exists. Give a new folder, so that no old film or answer is counted here.")
    looks, facts = out / "films", {}
    for pair in pairs:
        for name, film in pair["films"].items():
            facts[(pair["name"], name)] = look_at(Path(film), looks / pair["name"] / name)
    key = deal(pairs, judges, seed)
    for judge, dealt in key.items():
        packet = out / "packets" / judge
        for pair in pairs:
            folder = packet / pair["name"]
            folder.mkdir(parents=True)
            (folder / "brief.txt").write_text(pair["brief"] + "\n", encoding="utf-8")
            for label, name in dealt[pair["name"]].items():
                for part in sorted((looks / pair["name"] / name).iterdir()):
                    target = f"{label}.mp4" if part.name == "film.mp4" else f"{label}-{part.name}"
                    shutil.copyfile(part, folder / target)
            (folder / "facts.json").write_text(json.dumps({label: facts[(pair["name"], name)] for label, name in dealt[pair["name"]].items()},
                                                          indent=1), encoding="utf-8")
        (packet / "index.html").write_text(_page(judge, pairs), encoding="utf-8")
        (packet / "TASK.md").write_text(_task(pairs), encoding="utf-8")
    (out / "answers").mkdir(exist_ok=True)
    (out / "key.json").write_text(json.dumps(key, indent=1), encoding="utf-8")
    return key


def by_chance(wins: int, votes: int) -> float:
    """How often a fair coin would lean at least this far, to either side."""
    far = max(wins, votes - wins)
    return min(1.0, 2 * sum(math.comb(votes, k) for k in range(far, votes + 1)) / 2 ** votes) if votes else 1.0


def score(key: dict, answers: dict[str, dict]) -> dict:
    """Put the names back and count. An answer with no winner is left out and named."""
    pairs: dict = {}
    first, votes, left_out = 0, 0, []
    for judge, dealt in key.items():
        for pair, labels in dealt.items():
            said = (answers.get(judge) or {}).get(pair) or {}
            if said.get("winner") not in LABELS:
                left_out.append(f"{judge}/{pair}")
                continue
            row = pairs.setdefault(pair, {"wins": dict.fromkeys(sorted(labels.values()), 0), "scores": {}, "why": []})
            row["wins"][labels[said["winner"]]] += 1
            row["why"].append({"judge": judge, "winner": labels[said["winner"]], "why": str(said.get("why") or "")})
            votes, first = votes + 1, first + (said["winner"] == "A")
            for label, name in labels.items():
                for axis, value in (said.get(label) or {}).items():
                    if axis in AXES and isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 5:
                        row["scores"].setdefault(name, {}).setdefault(axis, []).append(float(value))
    total: dict = {}
    for row in pairs.values():
        row["scores"] = {name: {axis: round(sum(v) / len(v), 2) for axis, v in axes.items()} for name, axes in row["scores"].items()}
        for name, wins in row["wins"].items():
            total[name] = total.get(name, 0) + wins
    # The judges of one brief look at the same two films, so their votes are not independent. A brief counts once.
    briefs: dict = dict.fromkeys(total, 0)
    for row in pairs.values():
        best = max(row["wins"].values())
        ahead = [name for name, wins in row["wins"].items() if wins == best]
        if len(ahead) == 1:
            briefs[ahead[0]] += 1
    chance = by_chance(max(briefs.values(), default=0), sum(briefs.values())) if len(total) == 2 and any(briefs.values()) else 1.0
    return {"votes": votes, "wins": total, "briefs": briefs, "pairs": pairs, "shown_first_won": first, "chance": round(chance, 3),
            "reads_as": "a result" if votes and chance < SURE else "a direction, no proof", "left_out": left_out}


def report(result: dict) -> str:
    lines = [f"{result['votes']} votes: " + ", ".join(f"{name} {wins}" for name, wins in sorted(result["wins"].items(), key=lambda x: -x[1])),
             "Briefs won: " + ", ".join(f"{name} {n}" for name, n in sorted(result["briefs"].items(), key=lambda x: -x[1]))
             + f". A coin would lean this far {result['chance']:.0%} of the time, so this is {result['reads_as']}.",
             f"The film shown as A won {result['shown_first_won']} of {result['votes']}."]
    for pair, row in result["pairs"].items():
        lines.append(f"\n{pair}: " + ", ".join(f"{name} {wins}" for name, wins in row["wins"].items()))
        names = sorted(row["scores"])
        if names:
            lines.append("  " + " " * 9 + "".join(f"{name[:12]:>13}" for name in names))
            lines += [f"  {axis:<9}" + "".join(f"{row['scores'][name][axis]:>13.2f}" if axis in row["scores"][name] else f"{'-':>13}"
                                               for name in names) for axis in AXES]
        lines += [f"  {said['judge']} chose {said['winner']}: {said['why']}" for said in row["why"]]
    if result["left_out"]:
        lines.append(f"\nNo answer from: {', '.join(result['left_out'])}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("prepare", "score"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pair", action="append", default=[])
    parser.add_argument("--judges", type=int, default=4)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)
    if args.action == "prepare":
        if not args.pair or args.judges < 1:
            parser.error("prepare needs at least one --pair and one judge")
        seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2 ** 32)
        prepare([parse_pair(text) for text in args.pair], args.out, args.judges, seed)
        print(f"{args.judges} packet(s) in {args.out / 'packets'}. Give each judge one, and put the answers in {args.out / 'answers'}.")
        return 0
    key = json.loads((args.out / "key.json").read_text(encoding="utf-8"))
    answers = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted((args.out / "answers").glob("judge-*.json"))}
    result = score(key, answers)
    (args.out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
