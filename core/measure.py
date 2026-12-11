"""What `verify` measures on a finished static file. Every row comes from a file: the pixels of
the finished file, the measured still that was drawn with it, the bytes of the exact file and of
the raw picture under its words. A row can fail an output; nothing here judges how it looks.

The rows of the type and the safe box are read from the measured still, so they hold only for
the file that was drawn with it: `built` fails a finished file whose bytes are not those that
were built, and the still is read only while it has the checksum of its record. `picture` fails
a raw picture whose bytes changed after its row was written.

The measured still shows every word as a flat bar from the foot to the top of its capitals, in
the colour of its slot, and the logo as a flat box. So the height of a bar is the height of that
word's capitals, and where a bar stands is where the word stands.
"""
from __future__ import annotations

import cv2
import numpy as np

from adapters import face
from core import files, media
from core.workspace import Workspace

NEAR = 60        # how far a pixel may be from a slot's flat colour and still count as that slot's
SLACK = 1        # a pixel of slack: the edge of a bar falls between two pixels
SQUEEZE = 0.02   # how far the shape of the placed logo may be from the file's own
REBUILD = "Build the output again with `edit_build`."


def boxes(still: np.ndarray, colour: str) -> list[list[int]]:
    """Every flat area of one colour in a measured still, as left, top, right, bottom."""
    want = np.array([int(colour[i:i + 2], 16) for i in (5, 3, 1)], dtype=np.int16)   # the picture is read as blue, green, red
    mask = (np.abs(still[:, :, :3].astype(np.int16) - want).max(axis=2) < NEAR).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    found = [[int(x), int(y), int(x + w), int(y + h)] for x, y, w, h, area in stats[1:count] if area >= 4]
    return sorted(found, key=lambda box: (box[1], box[0]))


def _inside(box: list[int], safe: list[int]) -> bool:
    return box[0] >= safe[0] - SLACK and box[1] >= safe[1] - SLACK and box[2] <= safe[2] + SLACK and box[3] <= safe[3] + SLACK


def _touches(box: list[int], other: list[int]) -> bool:
    return box[0] < other[2] and other[0] < box[2] and box[1] < other[3] and other[1] < box[3]


def rows(ws: Workspace, scope: str, record: dict, size: dict, asset_file) -> list[dict]:
    """The measured rows of one finished file: `size`, `type`, `safe`, `logo`, `built` and
    `picture`, each `ok` or `fail` with what it got, the limit and the fix. `asset_file` is the
    board's own exact file as it lies now, or None when the output places none."""
    def row(check: str, bad: bool, got, limit, fix: str) -> dict:
        return {"check": check, "output": record["id"], "status": "fail" if bad else "ok", "got": got, "limit": limit,
                "fix": fix if bad else ""}
    return _drawn(ws, scope, record, size, asset_file, row) + [_built(ws, scope, record, row), _picture(ws, scope, record, row)]


def _sum(path) -> str:
    return files.sha256(path) if path.is_file() else ""


def _built(ws: Workspace, scope: str, record: dict, row) -> dict:
    """The finished file is the one that was built: its bytes, and so its pixels, are those of its record."""
    now = _sum(ws.path(scope, record["file"]))
    return row("built", now != record["sha256"], f"the file's checksum is {now[:12] or 'gone'}",
               f"the checksum of the file that was built, {record['sha256'][:12]}",
               f"{scope}/{record['file']} is not the file that `edit_build` drew: another picture stands where it was written. "
               f"{REBUILD} A verdict belongs to the file that was built.")


def _picture(ws: Workspace, scope: str, record: dict, row) -> dict:
    """The raw picture under the words still has the bytes of its row, as the file was built from it."""
    held = record["picture"]
    if not held:
        return row("picture", False, None, None, "")
    now = _sum(ws.path(scope, held["file"]))
    return row("picture", now != held["sha256"], f"{held['file']} has the checksum {now[:12] or 'of no file: it is gone'}",
               f"the checksum of its row {held['id']}, {held['sha256'][:12]}",
               f"The raw picture {scope}/{held['file']} changed after its row was written, so no row, no job and no yes stands "
               "behind what it shows now. Put back the file that was made; or change its item in the plan with `plan_check`, "
               "so that a new picture is made.")


def _drawn(ws: Workspace, scope: str, record: dict, size: dict, asset_file, row) -> list[dict]:
    """The rows of what was drawn: the file's pixels, and from the measured still its type, its safe box and its logo."""
    width, height = size["px"]
    path = ws.path(scope, record["file"])
    measured = media.size(path.read_bytes()) if path.is_file() else None
    out = [row("size", measured != (width, height), "no file" if measured is None else f"{measured[0]}x{measured[1]}",
               f"{width}x{height}", f"The file is not at the exact pixels of {size['name']}. {REBUILD}")]
    still_path = ws.path(scope, record["measure"]["file"])
    still = cv2.imdecode(np.frombuffer(still_path.read_bytes(), np.uint8), cv2.IMREAD_COLOR) \
        if _sum(still_path) == record["measure"]["sha256"] else None   # only the still that was drawn with the file
    slots = record["measure"]["slots"]
    if still is None:
        gone = "the measured still of this file is gone, changed or cannot be read"
        return out + [row("type", True, gone, f"{size['min_cap']} px", REBUILD), row("safe", True, gone, size["safe"], REBUILD),
                      row("logo", bool(record["logo"]), gone if record["logo"] else None, None, REBUILD)]
    found = {name: boxes(still, slot["colour"]) for name, slot in slots.items()}
    words = {name: found[name] for name, slot in slots.items() if slot["type"] == "text"}
    # type: no word's capitals are lower than the smallest type of the size (honoring slot min_cap_scale for badges/kickers)
    low = [
        (
            min(box[3] - box[1] for box in bars),
            max(1, round(size["min_cap"] * float(slots[name].get("min_cap_scale", 1.0)))),
            name,
        )
        for name, bars in words.items()
        if bars
    ]
    lost = [name for name, bars in words.items() if not bars]
    if lost:
        out.append(row("type", True, f"no word of `{lost[0]}` stands in the measured still", f"{size['min_cap']} px", REBUILD))
    else:
        violations = [(h, floor, name) for h, floor, name in low if h < floor - SLACK]
        if violations:
            bad_h, bad_floor, bad_name = min(violations, key=lambda t: t[0] - t[1])
            out.append(row("type", True, f"the lowest capitals are {bad_h} px high, in `{bad_name}`",
                           f"{bad_floor} px", f"The words of `{bad_name}` are set under the smallest type of {size['name']}. "
                           "Give the panel fewer or shorter words, so that they can be set larger."))
        else:
            lowest = min(low, key=lambda t: t[0], default=(None, size["min_cap"], None))
            out.append(row("type", False,
                           f"the lowest capitals are {lowest[0]} px high, in `{lowest[2]}`" if low else "no words on this panel",
                           f"{lowest[1]} px" if low else f"{size['min_cap']} px", ""))
    # safe: every word and the logo stand inside the safe box, and on nothing that the platform covers
    outside = [(name, box) for name, group in found.items() for box in group if not _inside(box, size["safe"])]
    under = [(name, box, covered["what"]) for name, group in found.items() for box in group
             for covered in size.get("covered", ()) if _touches(box, covered["box"])]
    if outside:
        name, box = outside[0]
        out.append(row("safe", True, f"`{name}` stands at {box}", size["safe"],
                       f"A part of `{name}` leaves the safe box of {size['name']}. Shorten its words, so that they fit inside."))
    elif under:
        name, box, what = under[0]
        out.append(row("safe", True, f"`{name}` stands at {box}, under {what}", size["safe"],
                       f"A part of `{name}` stands where {size['name']} lays {what} over the picture. Shorten its words."))
    else:
        out.append(row("safe", False, f"{sum(len(group) for group in found.values())} part(s), all inside", size["safe"], ""))
    out.append(_logo(row, record, found, asset_file))
    face_row = _face(record, found, path, row)
    if face_row is not None:
        out.append(face_row)
    return out


def _face(record: dict, found: dict, path, row) -> dict | None:
    """$0 YuNet face-collision check on rendered static panels: no text or logo slot may overlap a detected face."""
    if not path.is_file() or not any(found.values()) or not face.available():
        return None
    rendered = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if rendered is None:
        return None
    detected = face.detect_face_boxes(rendered, score_threshold=0.60)
    if not detected:
        return None
    h, w = int(rendered.shape[0]), int(rendered.shape[1])
    face_rects = [
        [
            max(0, int(round(f["x"]))),
            max(0, int(round(f["y"] - f["h"] * 0.10))),
            min(w, int(round(f["x"] + f["w"]))),
            min(h, int(round(f["y"] + f["h"]))),
        ]
        for f in detected
        if float(f.get("w") or 0) >= 24 and float(f.get("h") or 0) >= 24
    ]
    if not face_rects:
        return None
    for name, group in found.items():
        for box in group:
            for fbox in face_rects:
                if _touches(box, fbox):
                    return row(
                        "face",
                        True,
                        f"`{name}` at {box} overlaps detected face at {fbox}",
                        "no text or logo over a face",
                        f"`{name}` sits over a person's face. Switch to a split layout that keeps copy off the photo, "
                        "move the logo, or reframe the photograph so faces stay clear of every text and logo slot.",
                    )
    return row("face", False, f"{len(face_rects)} face(s) clear of all text and logo slots", "no text or logo over a face", "")


def _logo(row, record: dict, found: dict, asset_file) -> dict:
    """The exact file is the board's own, byte for byte, and it stands in its own shape."""
    placed = record["logo"]
    if not placed:
        return row("logo", False, None, None, "")
    now = files.sha256(asset_file) if asset_file else ""
    if now != placed["sha256"]:
        return row("logo", True, f"the file that was placed has the checksum {placed['sha256'][:12]}",
                   f"the board's own file, {now[:12] or 'which is gone'}",
                   "The file on the output is not the board's own file as it lies now. Show the board with `board_show`; then "
                   "build the output again with `edit_build`.")
    name = next((name for name, slot in record["measure"]["slots"].items() if slot["type"] == "logo"), None)
    group = found.get(name) or []
    if len(group) != 1:
        return row("logo", True, f"{len(group)} flat box(es) of the logo in the measured still", "one", REBUILD)
    box = group[0]
    if placed.get("width") and placed.get("height"):
        own, stands = placed["width"] / placed["height"], (box[2] - box[0]) / max(1, box[3] - box[1])
        slack = SQUEEZE + SLACK / max(1, min(box[2] - box[0], box[3] - box[1]))
        if abs(stands / own - 1) > slack:
            return row("logo", True, f"it stands {box[2] - box[0]}x{box[3] - box[1]} px", f"the shape of its file, {placed['width']:g}x{placed['height']:g}",
                       "The logo is squeezed: it does not stand in the shape of its file. This is a fault of the layout: report it.")
    placement = placed.get("placement") if isinstance(placed.get("placement"), dict) else {}
    txt_overlap = float(placement.get("text_overlap_frac") or 0.0)
    if txt_overlap >= 0.20:
        corner = placement.get("corner") or "auto"
        return row(
            "logo",
            True,
            f"logo at `{corner}` overlaps detected text/UI ({txt_overlap * 100:.0f}% of mark area)",
            "< 20% text overlap",
            "Move `logo_placement` to an open corner or re-compose the panel with a calmer corner for the mark.",
        )
    return row("logo", False, f"the board's own file, {box[2] - box[0]}x{box[3] - box[1]} px", None, "")


def small(ws: Workspace, source, dest, width: int):
    """A copy of a finished file as wide as people see it on the platform."""
    picture = cv2.imdecode(np.frombuffer(source.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    if picture is None:
        return None
    height = max(1, round(picture.shape[0] * width / picture.shape[1]))
    ok, blob = cv2.imencode(".png", cv2.resize(picture, (width, height), interpolation=cv2.INTER_AREA))
    return ws.write(dest, blob.tobytes()) if ok else None
