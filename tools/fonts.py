#!/usr/bin/env python3
"""The font shelf of the kit, for the people who keep it: write the record of a font file, or
put the file of a record back.

    .venv/bin/python tools/fonts.py record <name> --source <https url> --licence OFL-1.1 \
        --licence-file <file on the shelf> --nearest <another record> [--read 2026-11-24]
    .venv/bin/python tools/fonts.py fetch [<name> ...]

`record` reads the file `<name>.ttf` (or `.otf`) that lies on the shelf and writes `<name>.yaml`
beside it: the family and its styles, the letters it covers and the height of its capitals, all
read from the file itself, and its checksum. The source is where the file came from: an address
that names one fixed copy, such as a commit of a repository, never a branch.

`fetch` downloads each record's file that is not on the shelf from the source in its record,
and keeps it only when its checksum is the record's. A font enters the shelf only when its
licence lets us ship the file: `make check` holds every record to that.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

import yaml
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from adapters import network  # noqa: E402
from core import data as platform  # noqa: E402

SHELF = platform.fonts_dir()
DESKTOP = platform.DESKTOP   # the forms that both engines read


def read(path: Path) -> dict:
    """What a font file says about itself: its family, its styles, its letters and its capitals."""
    font = TTFont(path)
    names, os2 = font["name"], font["OS/2"]
    family = names.getDebugName(16) or names.getDebugName(1)
    italic = bool(os2.fsSelection & 1)
    weight = next(([int(a.minValue), int(a.maxValue)] for a in font["fvar"].axes if a.axisTag == "wght"), None) \
        if "fvar" in font else None
    return {"family": family,
            "styles": [{"style": "italic" if italic else "normal", "weight": weight or [os2.usWeightClass, os2.usWeightClass]}],
            "cap": round(os2.sCapHeight / font["head"].unitsPerEm, 4),
            "covers": ranges(sorted(font.getBestCmap()))}


def ranges(codes: list[int]) -> list[str]:
    """Sorted code points as runs, each `0020-007E`."""
    out, start, last = [], codes[0], codes[0]
    for code in codes[1:]:
        if code != last + 1:
            out.append((start, last))
            start = code
        last = code
    return [f"{a:04X}-{b:04X}" for a, b in [*out, (start, last)]]


def record(args) -> int:
    path = next((SHELF / f"{args.name}{end}" for end in DESKTOP if (SHELF / f"{args.name}{end}").is_file()), None)
    if path is None:
        print(f"no file {args.name}.ttf or {args.name}.otf on the shelf at {SHELF}")
        return 1
    blob = path.read_bytes()
    found = read(path)
    data = {"font": args.name, "file": path.name, "family": found["family"], "styles": found["styles"],
            "licence": {"id": args.licence, "file": args.licence_file}, "source": args.source,
            "read": args.read or time.strftime("%Y-%m-%d"), "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob),
            "nearest": args.nearest, "cap": found["cap"], "covers": found["covers"]}
    dest = SHELF / f"{args.name}.yaml"
    if dest.is_file() and (chosen := (yaml.safe_load(dest.read_text()) or {}).get("chosen")):
        data = {**data, "chosen": chosen}   # who chose this font, when, and in which words: a person's, kept as it was
    covers = data.pop("covers")   # the long list in rows of ten, so that a person can read the rest
    rows = [", ".join(f'"{run}"' for run in covers[i:i + 10]) for i in range(0, len(covers), 10)]
    dest.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=200)
                    + "covers: [\n  " + ",\n  ".join(rows) + "]\n")
    print(f"wrote {SHELF / (args.name + '.yaml')}: {found['family']}, {len(found['covers'])} runs of letters")
    return 0


def fetch(args) -> int:
    bad = 0
    for path in sorted(SHELF.glob("*.yaml")):
        data = yaml.safe_load(path.read_text())
        if args.names and data["font"] not in args.names:
            continue
        dest = SHELF / data["file"]
        if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == data["sha256"]:
            print(f"{data['font']}: on the shelf")
            continue
        try:
            blob = network.fetch(data["source"])   # the address of the record, and nothing of a user's
        except network.Failed as e:
            print(f"{data['font']}: not downloaded ({e})")
            bad += 1
            continue
        if hashlib.sha256(blob).hexdigest() != data["sha256"]:
            print(f"{data['font']}: the file at its source does not have the checksum of its record; nothing was kept")
            bad += 1
            continue
        dest.write_bytes(blob)
        print(f"{data['font']}: downloaded {dest.name}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="do", required=True)
    r = sub.add_parser("record", help="write the record of a font file that lies on the shelf")
    r.add_argument("name")
    r.add_argument("--source", required=True)
    r.add_argument("--licence", required=True)
    r.add_argument("--licence-file", required=True)
    r.add_argument("--nearest", required=True)
    r.add_argument("--read", default="")
    f = sub.add_parser("fetch", help="download each record's file that is not on the shelf")
    f.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    return record(args) if args.do == "record" else fetch(args)


if __name__ == "__main__":
    sys.exit(main())
