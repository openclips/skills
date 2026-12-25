"""What the tests of the tools for finished ads share: small films made with code, and a service that no network reaches."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

SIZE, FPS = (360, 640), 24


def scene(seed: int, at: float, size: tuple[int, int] = SIZE) -> np.ndarray:
    """One frame of a scene that no other seed has: blocks in their places, and one that moves."""
    pick = np.random.default_rng(seed)
    wide, high = size
    frame = np.full((high, wide, 3), pick.integers(20, 110, 3), np.uint8)
    for _ in range(14):
        x, y, w, h = pick.integers(0, wide), pick.integers(high // 3, high), pick.integers(20, wide // 2), pick.integers(20, high // 4)
        cv2.rectangle(frame, (int(x), int(y)), (int(x + w), int(y + h)), [int(c) for c in pick.integers(0, 256, 3)], -1)
    cv2.circle(frame, (int(wide * (0.2 + 0.25 * at)), high // 2), 30, [int(c) for c in pick.integers(100, 256, 3)], -1)
    return frame


def film(path: Path, shots: list[tuple[int, float]], *, sound: str | None = "sine=frequency=330", fps: str = "24", size: tuple[int, int] = SIZE, more: tuple[str, ...] = ()) -> bytes:
    """A film of these scenes, each for so many seconds, over one sound."""
    rate = eval(fps)   # noqa: S307 - a rate such as 30000/1001, written in the test itself
    total = sum(seconds for _, seconds in shots)
    pipe = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", fps, "-i", "-",
                             *(["-f", "lavfi", "-t", str(total), "-i", sound] if sound else []), "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-colorspace", "bt709",
                             "-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", *(["-c:a", "aac"] if sound else []), *more, str(path)], stdin=subprocess.PIPE)
    for seed, seconds in shots:
        for n in range(round(seconds * rate)):
            pipe.stdin.write(scene(seed, n / rate, size).tobytes())
    pipe.stdin.close()
    assert pipe.wait() == 0
    return path.read_bytes()


def photo(seed: int = 5, size: tuple[int, int] = (700, 900)) -> bytes:
    return cv2.imencode(".png", scene(seed, 0.0, size))[1].tobytes()


class Service:
    """The hosted service: a price for each kind, and for each clip the next one of `clips`."""

    def __init__(self, clips: list[bytes], music: bytes = b""):
        self.clips, self.music, self.paid, self.uploads, self.bodies, self.previews = clips, music, [], [], [], []
        self.prices = {"image": 11, "video": 39, "audio": 13}

    @staticmethod
    def _kind(body: dict) -> str:
        return "image" if "image" in body["model"] else "audio" if "music" in body["model"] else "video"

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": f"https://cdn.example.com/in{len(self.uploads)}", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if url.endswith("/preview_cost/"):
            self.previews.append(body)
            return self._say({"tokenCost": self.prices[self._kind(body)], "currentBalance": 900, "sufficient": True, "upTo": False})
        if "/generate/" in url:
            self.paid.append(self._kind(body))
            self.bodies.append(body)
            return self._say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if "/generated_creatives/" in url:
            n = int(url.rstrip("/").rsplit("/", 1)[1]) - 101
            kind = self.paid[n]
            return self._say({"actionStatus": "success", f"{kind}Url": f"https://cdn.example.com/{kind}/{self.paid[:n].count(kind)}", "aiGenerationTokenCost": self.prices[kind]})
        if url.startswith("https://cdn.example.com/"):
            kind, n = url.rsplit("/", 2)[1:]
            return 200, {}, self.clips[int(n)] if kind == "video" else self.music if kind == "audio" else photo(30 + int(n), (576, 1024))
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()
