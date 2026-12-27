"""`camera: handheld` moves a picture as a recorded hand did, and never shows its edge."""
import html
import json
import re

import cv2
import numpy as np
import pytest

from adapters import video_engine


def page(folder, camera):
    files = [str(folder / name) for name in ("a.jpg", "b.jpg")]
    for file in files:
        cv2.imwrite(file, np.full((192, 108, 3), 120, np.uint8))
    return video_engine._build_hyperframes_html({"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 4.0, "tracks": {"visuals": [
        {"source": file, "kind": "image", "start": 2 * n, "end": 2 * n + 2, "camera": camera} for n, file in enumerate(files)]}})


def test_the_record_is_in_the_page_only_when_a_picture_asks_for_it(tmp_path):
    held, still = page(tmp_path, "handheld"), page(tmp_path, "slow_drift")
    assert held.count(" data-hand=") == 2 and "const HAND = {" in held
    assert " data-hand=" not in still and "const HAND" not in still
    starts = [json.loads(html.unescape(one))["at"] for one in re.findall(r'data-hand="([^"]+)"', held)]
    assert len(set(starts)) == 2, "two pictures in a row do not shake alike"


@pytest.mark.parametrize("box", [(1080, 1920), (1920, 1080), (1080, 1080), (1080, 1350), (600, 300)])
def test_no_edge_of_the_picture_comes_into_its_box(box):
    held, hand = video_engine._hand(box, 3), video_engine._hand_record()
    wide, high = box
    for x, y, roll in zip(hand["x"], hand["y"], hand["roll"]):
        turn = abs(roll) * 1e-5
        assert held["s"] * wide / 2 >= wide / 2 + abs(x) * held["l"] + turn * high / 2
        assert held["s"] * high / 2 >= high / 2 + abs(y) * held["l"] + turn * wide / 2
    assert held["s"] < 1.12, "it may not cost more of the picture than that"


def test_the_record_says_where_it_is_from():
    hand = video_engine._hand_record()
    assert hand["license"] == "CC0-1.0" and "camera_shakify" in hand["from"]
    assert len(hand["x"]) == len(hand["y"]) == len(hand["roll"]) > 10 * hand["fps"]
