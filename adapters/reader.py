"""Read the printed words of a picture on this computer, with where each one stands. Nothing is paid, and no picture leaves.

The two models are PP-OCRv5 of PaddlePaddle (Apache 2.0): one finds lines of letters, the other spells them. They know every
language in Latin letters but Vietnamese. They are fetched once, 13 MB from a fixed version, and checked by their sums."""
from __future__ import annotations

import functools
import hashlib
import os
from pathlib import Path

import cv2
import numpy as np
import yaml

from adapters import env, given, network

HOME = "https://huggingface.co/PaddlePaddle"
FILES = {   # the name here: where it comes from, at a fixed version, and its sum
    "find.onnx": (f"{HOME}/PP-OCRv5_mobile_det_onnx/resolve/e6f4fa85f00e168c862bc462aebca69eef9b3d3d/inference.onnx", "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d"),
    "spell.onnx": (f"{HOME}/latin_PP-OCRv5_mobile_rec_onnx/resolve/89d3a50e2c27e2e7cceeab0e944c25c807d5db4f/inference.onnx", "7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498"),
    "spell.yml": (f"{HOME}/latin_PP-OCRv5_mobile_rec_onnx/resolve/89d3a50e2c27e2e7cceeab0e944c25c807d5db4f/inference.yml", "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84"),
}
LONG = (1024, 1600, 2240)      # the long side at which a picture is looked at: large letters are found in the small look, small print in the large one
SURE = 0.6                     # how sure the model is of a line before it counts as one
MARGIN = 1.5                   # how far a line is wider than what the model marks, as it was trained


def folder() -> Path:
    return env.default_data_dir() / "models" / "reader"


def _sum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetched() -> Path:
    """The folder with the models. The first use on a computer fetches them."""
    here = folder()
    for name, (link, right) in FILES.items():
        path = here / name
        if path.is_file() and _sum(path) == right:
            continue
        part = path.with_name(f"{name}.{os.getpid()}.part")
        try:
            network.download(link, part, timeout=120)
            if _sum(part) != right:
                raise RuntimeError("the file is another one than expected")
            os.replace(part, path)
        except (OSError, RuntimeError) as e:
            raise given.Unusable(f"the reader that checks the words could not be fetched ({e})",
                                 "Look whether this computer reaches huggingface.co, then make the same call again. It fetches 13 MB once, and nothing of the picture goes there.") from None
        finally:
            part.unlink(missing_ok=True)
    return here


@functools.lru_cache(maxsize=1)
def _letters() -> list[str]:
    told = yaml.safe_load((fetched() / "spell.yml").read_text(encoding="utf-8"))
    return ["", *map(str, told["PostProcess"]["character_dict"]), " "]


@functools.lru_cache(maxsize=2)
def _net(name: str):
    return cv2.dnn.readNetFromONNX(str(fetched() / name))


def _found(picture: np.ndarray, long: int) -> list[np.ndarray]:
    """The corners of each line of letters: top left, top right, bottom right, bottom left."""
    high, wide = picture.shape[:2]
    scale = long / max(high, wide)
    size = tuple(max(32, round(side * scale / 32) * 32) for side in (wide, high))
    small = cv2.resize(picture, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC).astype(np.float32) / 255
    small = (small - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
    net = _net("find.onnx")
    net.setInput(small.transpose(2, 0, 1)[None])
    sure = net.forward()[0, 0]
    lines = []
    for edge in cv2.findContours((sure > 0.3).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        middle, (a, b), turn = cv2.minAreaRect(edge)
        if min(a, b) < 3:
            continue
        x, y, w, h = cv2.boundingRect(edge)
        inside = np.zeros((h, w), np.uint8)
        cv2.fillPoly(inside, [edge - (x, y)], 1)
        if sure[y:y + h, x:x + w][inside > 0].mean() < SURE:
            continue
        more = a * b * MARGIN / (2 * (a + b))
        corners = cv2.boxPoints((middle, (a + 2 * more, b + 2 * more), turn)) * (wide / size[0], high / size[1])
        across, down = corners.sum(axis=1), corners[:, 1] - corners[:, 0]
        lines.append(np.float32([corners[across.argmin()], corners[down.argmin()], corners[across.argmax()], corners[down.argmax()]]))
    return lines


def spelled(picture: np.ndarray, corners: np.ndarray) -> tuple[str, float]:
    """What stands between these corners, and how sure the model is of its least sure letter."""
    a, b, c, d = corners
    wide, high = int(max(np.linalg.norm(a - b), np.linalg.norm(c - d))), int(max(np.linalg.norm(a - d), np.linalg.norm(b - c)))
    if min(wide, high) < 4:
        return "", 0.0
    flat = cv2.warpPerspective(picture, cv2.getPerspectiveTransform(corners, np.float32([[0, 0], [wide, 0], [wide, high], [0, high]])), (wide, high),
                               flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    line = cv2.resize(flat, (max(48, round(48 * wide / high)), 48), interpolation=cv2.INTER_AREA if high > 48 else cv2.INTER_CUBIC)
    net = _net("spell.onnx")
    net.setInput((line.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None])
    said = net.forward()[0]
    best, letters = said.argmax(axis=1), _letters()
    kept = [n for n, one in enumerate(best) if one and (n == 0 or one != best[n - 1])]
    return "".join(letters[best[n]] for n in kept).strip(), float(min((said[n, best[n]] for n in kept), default=0.0))


def looks(picture: np.ndarray, sizes: tuple[int, ...] = LONG) -> list[list[dict]]:
    """The words of a picture, read once at each of these sizes. Each piece has its `text`, how `sure` it is, and its `corners`."""
    out = []
    for long in sizes:
        told = [(*spelled(picture, corners), corners) for corners in _found(picture, long)]
        out.append([{"text": text, "sure": sure, "corners": corners} for text, sure, corners in told if text])
    return out
