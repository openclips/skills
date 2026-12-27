"""The edges of what stands out in a photo, found on this computer by an open model (BiRefNet lite, MIT). It gives a picture
with transparency, as the paid cut-out does. It does not know what a person means: everything that stands out is kept.

As it is published the model needs 10 to 14 GB of memory, nearly all of it in 20 steps that look aside from their place
(deformable convolutions), which the file spells out in 60 small steps each. The program that runs it knows such a step by name. So each is written
back as that one step while the file is read (`_leaner`). The answer is the same to one part in a hundred thousand, it takes under 4 GB, and it is
twice as fast. Measured on 26 December 2026."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np

from adapters import engines

SET = "cutout"             # its name in `kit/models/engines.yaml`
SIDE = 1024                # the model looks at a picture of this size, whatever the shape of the photo
MEAN, SPREAD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
THREADS = 4
STEP = "/atrous_conv/"     # stands in the name of every small step that such a step was spelled out in
KEPT = ("offset_conv/Conv", "modulator_conv/Conv", "Sigmoid", "Mul", "Constant", "Constant_48", "Add_3")   # what stays of them: where to look, how much it counts, and the last sum
OPSET = 19                 # the first edition of the language that knows the step


# --- the file of the model, as a list of numbered fields (Protocol Buffers)

def _number(blob: memoryview, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = blob[at]
        value, at, shift = value | (byte & 127) << shift, at + 1, shift + 7
        if byte < 128:
            return value, at


def _written(value: int) -> bytes:
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes([*out, value])


def _fields(blob: memoryview, at: int, end: int) -> Iterator[tuple[int, int, int, int]]:
    """Each field between two places: its number, where it starts, where its value starts, and where it ends."""
    while at < end:
        start = at
        key, at = _number(blob, at)
        kind = key & 7
        if kind == 2:
            size, at = _number(blob, at)
            yield key >> 3, start, at, at + size
            at += size
        elif kind == 0:
            value = at
            _, at = _number(blob, at)
            yield key >> 3, start, value, at
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            yield key >> 3, start, at, at + size
            at += size
        else:
            raise ValueError("the file of the model cannot be read")


def _field(number: int, value: bytes | str) -> bytes:
    value = value.encode() if isinstance(value, str) else value
    return _written(number << 3 | 2) + _written(len(value)) + value


def _numbers(name: str, values: list[int]) -> bytes:
    """An attribute that holds whole numbers."""
    return _field(5, _field(1, name) + b"".join(_written(8 << 3) + _written(one) for one in values) + _written(20 << 3) + _written(7))


def _leaner(model: bytes) -> bytes:
    """The file of the model with each spelled out step as the one step that it is."""
    blob, out, steps = memoryview(model), [], 0
    for number, start, value, end in _fields(blob, 0, len(blob)):
        if number == 8:
            out.append(_field(8, _written(2 << 3) + _written(OPSET)))
        elif number != 7:
            out.append(blob[start:end])
        else:
            graph, made = _graph(blob, value, end)
            steps += made
            out += [_written(7 << 3 | 2), _written(sum(map(len, graph))), *graph]
    if steps != 20:
        raise ValueError(f"the model has {steps} of the 20 steps that were expected")
    return b"".join(out)


def _graph(blob: memoryview, at: int, end: int) -> tuple[list, int]:
    out, found, made = [], {}, 0
    for number, start, value, stop in _fields(blob, at, end):
        told = {1: [], 2: [], 3: [""], 4: [""]}
        for inner, _, a, b in _fields(blob, value, stop) if number == 1 else ():
            if inner in told:
                told[inner].append(bytes(blob[a:b]).decode())
        place, spelled, rest = told[3][-1].partition(STEP)
        if not spelled:
            out.append(blob[start:stop])
            continue
        here = found.setdefault(place, {})
        if rest == "offset_conv/Conv":
            here |= {"from": told[1][0], "where": told[2][0], "wide": _width(blob, value, stop)}
        elif rest == "Mul":
            here["weigh"] = told[2][0]
        if rest == "Conv":
            wide = here["wide"]
            out.append(_field(1, b"".join([*(_field(1, one) for one in (here["from"], told[1][1], here["where"], "", here["weigh"])), _field(2, told[2][0]), _field(3, told[3][-1]),
                                           _field(4, "DeformConv"), _numbers("kernel_shape", [wide, wide]), _numbers("pads", [wide // 2] * 4)])))
            made += 1
        elif rest in KEPT:
            out.append(blob[start:stop])
    return out, made


def _width(blob: memoryview, at: int, end: int) -> int:
    """How wide a step looks: the first number of its `kernel_shape`."""
    for number, _, a, b in _fields(blob, at, end):
        if number == 5:
            told = list(_fields(blob, a, b))
            if any(inner == 1 and bytes(blob[c:d]) == b"kernel_shape" for inner, _, c, d in told):
                return next(_number(blob, c)[0] for inner, _, c, _ in told if inner == 8)
    raise ValueError("a step of the model does not say how wide it looks")


# --- the photo

def _seen(model: Path, picture: np.ndarray) -> np.ndarray:
    import onnxruntime

    how = onnxruntime.SessionOptions()
    how.intra_op_num_threads, how.log_severity_level = THREADS, 3
    run = onnxruntime.InferenceSession(_leaner(model.read_bytes()), how, providers=["CPUExecutionProvider"])
    look = cv2.resize(picture, (SIDE, SIDE), interpolation=cv2.INTER_AREA if max(picture.shape) > SIDE else cv2.INTER_CUBIC)[:, :, ::-1].astype(np.float32) / 255
    look = ((look - MEAN) / SPREAD).transpose(2, 0, 1)[None].astype(np.float32)
    return 1 / (1 + np.exp(-run.run(None, {run.get_inputs()[0].name: look})[-1][0, 0].astype(np.float32)))


def cut(picture: np.ndarray) -> np.ndarray:
    """How much each pixel of a photo (blue, green and red, in 8 bits) belongs to what stands out, from 0 to 255."""
    folder = engines.ready(SET)
    found = _seen(folder / "model_fp16.onnx", picture)
    high, wide = picture.shape[:2]
    return (np.clip(cv2.resize(found, (wide, high), interpolation=cv2.INTER_CUBIC if max(high, wide) > SIDE else cv2.INTER_AREA), 0, 1) * 255).round().astype(np.uint8)
