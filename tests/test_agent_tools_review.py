"""`review-an-ad` (ADR-0017): what is measured, what the reader may say, and one yes for two requests. The films are made by
ffmpeg with faults put into them, and the answers of the service are written by hand."""
from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import ad_lines, ad_measure, ad_review, ad_text, given
from adapters.providers import openclips_api
from core import agent_tools
from tests.corekit import ROOT
from tests.test_agent_tools_parts import Transcripts, at_work

SLUG = "review-an-ad"
FILE = next((path for folder in ("packs", "drafts") if (path := ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file()), None)
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(FILE is None, reason=f"{SLUG} is not in this repository")]
YES = "yes, review it (yes, do it)"
MOVES = "gradients=size=360x640:rate=12:speed=0.08:nb_colors=4:seed=7"
VOICE = "aevalsrc='0.35*sin(2*PI*220*t)*(0.55+0.45*sin(2*PI*4*t))':s=48000"   # as loud as an ad should be, and it comes and goes
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k")
SAID = [{"word": w, "start": round(0.3 + 0.3 * n, 2), "end": round(0.55 + 0.3 * n, 2)} for n, w in
        enumerate("This serum calms eczema in three days, promised. Press in two drops. Tap to order".split())]


def run(*words) -> str:
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, stdin=subprocess.DEVNULL, capture_output=True, text=True).stderr


def make(out: Path, seconds: float = 5, picture: str = MOVES, sound: str | None = VOICE, vf: str = "null", af: str = "anull") -> Path:
    run("-f", "lavfi", "-i", picture, *(["-f", "lavfi", "-i", sound] if sound else []), "-t", seconds, "-vf", vf, *(["-af", af] if sound else []), *X264, out)
    return out


def found(path: Path, network: str = "all") -> list[dict]:
    taken = ad_review.take(path.read_bytes(), {"network": network, "language": "auto"}, {})
    return ad_review._measured(taken["knows"]["known"], network)


def kinds(path: Path, network: str = "all") -> list[str]:
    """What is wrong with a film. The films here are small, so that the tests are quick, and that alone is not told."""
    return sorted(one["kind"] for one in found(path, network) if one["kind"] != "small")


class Service(Transcripts):
    """The transcripts, and the reader of stills beside them."""

    def __init__(self, words=(), gates=()):
        super().__init__(words)
        self.gates, self.read, self.early, self.fee, self.lost = list(gates), [], 0, 12, False

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **more):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/media/review/preview_cost/"):
            return self._say({"tokenCost": self.fee, "currentBalance": 900, "sufficient": True, "upTo": False})
        if url.endswith("/media/review/"):
            if self.early:
                self.early -= 1
                return self._say({"detail": "The video is not measured yet: pass the moments.", "code": "tool_input_invalid"}, 422)
            self.read.append(body)
            if self.lost:
                return self._say({"detail": "gateway timeout"}, 504)
            return self._say({"verdict": "pass", "score": 7, "gates": self.gates or [{"gate": "visual", "checked": True, "findings": []}, {"gate": "speech", "checked": True, "findings": []}], "frames": [{"atS": n + 1, "url": "https://x.example/a"} for n in range(body["count"])]})
        return super().__call__(method, url, headers=headers, data=data, timeout=timeout, **more)


def gate(name: str, *findings: tuple) -> dict:
    return {"gate": name, "checked": True, "ok": False, "findings": [{"severity": s, "atS": at, "issue": issue, "fix": fix} for s, at, issue, fix in findings]}


@pytest.fixture(scope="module")
def good(tmp_path_factory) -> Path:
    return make(tmp_path_factory.mktemp("ad") / "spring.mp4")


READ = ad_lines.printed


@pytest.fixture(autouse=True)
def no_reader(monkeypatch):
    """The reader of words is fetched from the network on its first use, so here nothing stands on a picture unless a test says so."""
    monkeypatch.setattr(ad_lines, "printed", lambda film, seconds: [])


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, good):
    monkeypatch.setenv("OPENCLIPS_DRAFT_TOOLS", "1")
    service = Service(SAID)
    ws = at_work(monkeypatch, tmp_path, only_keys, service)
    home = tmp_path / "home"
    home.mkdir()
    ad = home / "spring.mp4"
    ad.write_bytes(good.read_bytes())

    def call(path=ad, **args):
        return agent_tools.call(ws, SLUG, {"input": str(path), **args}, wait_s=100)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "ad": ad, "call": staticmethod(call)})
    openclips_api.clear_cache()


# --- the command ------------------------------------------------------------------------------------------

def test_what_is_measured_comes_with_the_price_and_one_yes_pays_both_readers(desk):
    asked = desk.call(network="instagram")
    assert asked["state"] == "estimate", asked
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [1, 12] and desk.service.uploads == [] == desk.service.read
    assert "Measured already, for nothing" in asked["next"]["ask"] and "stills.mp4 goes to openclips_api" in asked["next"]["ask"]
    done = desk.call(network="instagram", approve=asked["estimate"]["digest"], said=YES)
    assert done["state"] == "done", done
    assert [Path(one).name for one in done["files"]] == ["spring-review.md", "spring-review.jpg"]
    (body,) = desk.service.read
    assert body["transcript"].startswith("This serum calms") and body["expectedCredits"] == 12 and "size" not in body
    assert len(desk.service.paid) == 1 and body["expectedCredits"] == 12 and "moments" not in body
    films = [one for one in desk.service.uploads if given.is_clip(one)]   # the ad itself never leaves, only its stills and its sound
    (desk.home / "sent.mp4").write_bytes(films[0])
    sent = given.measured(desk.home / "sent.mp4")
    assert len(films) == 1 and not sent["sound"] and abs(sent["seconds"] - (body["count"] + 1)) < 0.2 and sent["fps"] == 10
    assert desk.call(network="instagram", language="EN")["state"] == "estimate"   # auto and en are two requests, and EN is no third
    again = desk.call(network="tiktok")   # another network is measured here, and pays nothing
    assert again["state"] == "done" and len(desk.service.read) == 1 == len(desk.service.paid)


def test_without_a_key_what_was_measured_is_still_told(desk, only_keys):
    only_keys({})
    out = desk.call(network="instagram")
    assert not out["ok"] and out["errors"][0]["field"] == "OPENCLIPS_API_KEY" and desk.service.uploads == []
    assert any("Measured already, for nothing" in one for one in out["warnings"]) and "Measured already, for nothing" in out["next"]["ask"]
    assert out["list_price"]["credits"] == 13 and "at most ⚡13" in out["did"] and out["list_price"]["read"]


def test_an_ad_without_sound_pays_for_no_transcript(desk, tmp_path):
    mute = make(desk.home / "mute.mp4", 3, sound=None)
    asked = desk.call(mute)
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [12]
    done = desk.call(mute, approve=asked["estimate"]["digest"], said=YES)
    assert done["state"] == "done" and desk.service.paid == [] and "transcript" not in desk.service.read[0]
    assert [one["area"] for one in done["measured"]["findings"]] == ["Sound", "Format"]


def test_a_film_that_has_just_arrived_is_waited_for_and_read_once(desk):
    desk.service.early = 3
    asked = desk.call()
    assert desk.call(approve=asked["estimate"]["digest"], said=YES)["state"] == "done" and len(desk.service.read) == 1


def test_a_reader_that_costs_more_than_the_yes_is_not_paid(desk):
    asked = desk.call()
    desk.service.fee = 20
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "stopped" and desk.service.read == []


def test_a_language_that_is_no_code_is_refused_in_words(desk):
    out = desk.call(language="english")
    assert out["state"] == "stopped" and out["errors"][0]["field"] == "language" and out["errors"][0]["class"] == "shape"


def test_every_network_at_once_names_those_that_do_not_take_the_shape():
    (one,) = ad_review._measured(known(size=(1920, 1080)), "all")
    assert one["kind"] == "shape" and "TikTok" in one["says"] and "YouTube" not in one["says"]


def test_a_lost_answer_waits_for_a_person_and_promises_nothing(desk):
    asked = desk.call()
    desk.service.lost = True
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "stopped" and "nobody knows yet" in out["did"] and "is fetched" not in out["next"]["ask"]
    desk.service.lost = False
    assert desk.call()["state"] == "stopped" and len(desk.service.read) == 1   # and it is not sent again by itself


def test_a_reader_that_costs_less_is_charged_less(desk):
    asked = desk.call()
    desk.service.fee = 8
    done = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert done["state"] == "done" and desk.service.read[0]["expectedCredits"] == 8 and "$0.11" in done["did"]


def test_stills_of_a_film_with_an_uneven_rate_show_their_own_second(tmp_path):
    out = tmp_path / "film.mp4"
    run("-f", "lavfi", "-i", "color=0x202020:s=180x320:r=30:d=5", "-f", "lavfi", "-i", "color=0xD0D0D0:s=180x320:r=30:d=3", "-filter_complex",
        "[0][1]concat=n=2,select='lt(t,5)+not(mod(n,45))'", "-fps_mode", "passthrough", *X264[:-4], out)
    assert ad_measure.seen_at(out, 5.6, (18, 32)).mean() > 180 and ad_measure.seen_at(out, 4.5, (18, 32)).mean() < 60


@pytest.mark.parametrize("seconds, rule", [(1, "from 2 seconds"), (182, "3 minutes")])
def test_what_is_no_ad_is_refused_before_the_price(desk, seconds, rule):
    out = desk.call(make(desk.home / "odd.mp4", seconds, picture="color=0x336699:size=240x426:rate=2", sound=None))
    assert out["state"] == "stopped" and rule in out["errors"][0]["rule"] and desk.service.uploads == []


# --- what is measured -------------------------------------------------------------------------------------

def test_a_good_film_has_no_finding(good):
    assert kinds(good, "instagram") == []


@pytest.mark.parametrize("kind, film", [
    ("black_start", {"vf": "drawbox=c=black:t=fill:enable='lt(t,1)'", "af": "volume=enable='lt(t,1)':volume=0"}),
    ("silent_start", {"af": "volume=enable='lt(t,1.2)':volume=0"}),
    ("still_start", {"vf": "loop=loop=20:size=1:start=0"}),
    ("still", {"vf": "loop=loop=30:size=1:start=24", "seconds": 7}),
    ("black_gap", {"vf": "drawbox=c=black:t=fill:enable='between(t,2,2.3)'"}),
    ("stray", {"vf": "drawgrid=w=90:h=90:t=40:c=black:enable='between(t,2,2.1)'"}),
    ("loudness", {"af": "volume=-16dB"}),
    ("one_side", {"af": "pan=stereo|c0=c0|c1=0*c0,volume=3dB"}),
    ("hole", {"af": "volume=enable='between(t,2,3.4)':volume=0"}),
    ("no_sound", {"sound": None}),
    ("shape", {"picture": "gradients=size=640x360:rate=12:speed=0.08:nb_colors=4:seed=7"}),
])
def test_each_planted_fault_is_found_alone(tmp_path, kind, film):
    assert kinds(make(tmp_path / "ad.mp4", **film), "tiktok") == [kind]


@pytest.mark.parametrize("between, told", [("stray", True), ("back", True), ("fade", False), ("whip", False), ("flash", False), ("montage", False), ("shake", False)])
def test_a_leftover_between_two_shots_is_told_from_a_transition_and_from_fast_movement(between, told):
    rng = np.random.default_rng(3)

    def shot(level):
        return cv2.GaussianBlur(rng.uniform(0, 1, (64, 64)).astype(np.float32), (0, 0), 1.5) * 300 - 150 + level
    a, b, other = shot(80), shot(140), shot(110)
    if between == "shake":   # things in it are larger than the way that they jump
        a = cv2.GaussianBlur(rng.uniform(0, 1, (64, 64)).astype(np.float32), (0, 0), 4) * 900 - 370
    middle = {"stray": [other, other + 3], "back": [other] * 3, "fade": [a * 0.65 + b * 0.35, a * 0.35 + b * 0.65], "whip": [cv2.blur(other, (31, 31))] * 2,
              "flash": [np.full((64, 64), 250, np.float32)] * 2, "montage": [other] * 3 + [shot(60)] * 6 + [shot(170)] * 6,
              "shake": [np.roll(a, 3 * (n % 3), axis=0) + 25 * (n % 2) for n in range(12)]}[between]   # one picture that jumps up and down
    looks = [a] * 24 + middle + [a if between in ("back", "shake") else b] * 24
    found = ad_measure._strays(looks, [n / 24 for n in range(len(looks))], len(looks) / 24)
    assert bool(found) == told and (not told or found[0][0] == 1.0)
    assert ad_measure._strays([other] * 3 + [a] * 24, [n / 24 for n in range(27)], 27 / 24) == [[0.0, 0.125]]


def test_a_shot_that_is_only_short_is_a_question_and_no_fault(good):
    options = {"network": "instagram", "language": "en"}
    knows = known()
    knows["picture"]["stray"] = [[3.0, 3.33], [6.0, 6.1]]
    assert [one["at"] for one in ad_review._measured(knows, "instagram")] == [6.0]
    answer = {"eye": json.dumps({"gates": [{"gate": "visual", "checked": True, "findings": []}], "frames": []}).encode()}
    out = ad_review.finish(good.read_bytes(), answer, {**options, "known": knows}, "md")
    assert "only 0.3 seconds" in out["measured"]["look_at"][0]["says"] and "Look at this yourself" in out["blob"].decode()


def test_a_small_film_is_told(good):
    assert [one["kind"] for one in found(good)] == ["small"]


@pytest.mark.parametrize("film", [
    {"vf": "fade=t=out:st=1.5:d=0.5,fade=t=in:st=2.1:d=0.5:enable='gt(t,2.05)'"}, {"vf": "eq=brightness=0.27:enable='between(t,2,2.2)'"}])
def test_a_fade_through_black_and_a_soft_flash_are_no_fault(tmp_path, film):
    assert not {"black_gap", "stray"} & set(kinds(make(tmp_path / "ad.mp4", **film)))


def test_captions_that_change_do_not_hide_a_picture_that_stands_still():
    rng, looks = np.random.default_rng(1), [np.full((64, 64), 90, np.float32) for _ in range(72)]
    for n, look in enumerate(looks):
        look[38:41, 15:50] = 60 + 40 * (n // 12 % 2)   # another caption twice a second
        if n < 24:
            look += rng.uniform(0, 30, (64, 64)).astype(np.float32)
    times = [n / 24 for n in range(72)]
    assert ad_measure._still(looks, times, 3.0, []) == []
    assert ad_measure._still(looks, times, 3.0, [{"box": [0.22, 0.58, 0.8, 0.65]}]) == [[1.0, 3.0]]


def test_a_film_that_is_black_throughout_is_refused(tmp_path):
    with pytest.raises(given.Unusable, match="nothing but black"):
        found(make(tmp_path / "ad.mp4", 3, picture="color=black:s=360x640:r=12"))


def test_one_picture_with_a_voice_is_told_as_that(tmp_path):
    assert kinds(make(tmp_path / "ad.mp4", 4, vf="loop=loop=60:size=1:start=0")) == ["one_picture"]


def test_the_repair_that_is_given_ends_the_faults(tmp_path):
    ad = make(tmp_path / "my ad.mp4", vf="drawbox=c=black:t=fill:enable='lt(t,1)'", af="volume=enable='lt(t,1)':volume=0,volume=-14dB")
    first = found(ad)
    ad_review._commands(first, str(ad), {"film": {"codec": "h264"}})
    commands = {one["command"] for one in first if one.get("command")}
    assert len(commands) == 1
    subprocess.run(shlex.split(commands.pop()), check=True, capture_output=True, stdin=subprocess.DEVNULL)
    assert {"black_start", "loudness"} <= {one["kind"] for one in first} and not {"black_start", "loudness"} & set(kinds(tmp_path / "my ad-repaired.mp4"))


# --- words on the picture ------------------------------------------------------------------------------------

def scene(n: int, wide: int = 720, high: int = 1280) -> np.ndarray:
    """A picture whose ground moves, with a label that moves with it."""
    x, y = np.meshgrid(np.arange(wide), np.arange(high))
    ground = 95 + 45 * np.sin((x + 14 * n) / 90) * np.cos((y - 9 * n) / 120)
    out = np.repeat(ground[:, :, None], 3, axis=2).astype(np.uint8)
    cv2.putText(out, "LABEL OF A JAR", (120 + 9 * n, 900), cv2.FONT_HERSHEY_DUPLEX, 1.2, (240, 240, 240), 2, cv2.LINE_AA)
    return out


def test_words_that_were_set_on_a_film_are_told_from_a_label():
    frames = [scene(n) for n in range(20)]
    for n in range(5, 15):
        cv2.putText(frames[n], "Free for life", (150, 300), cv2.FONT_HERSHEY_DUPLEX, 1.8, (255, 255, 255), 4, cv2.LINE_AA)
    lines, _ = ad_text.found(frames, [])
    assert len(lines) == 1 and abs(lines[0]["start"] - 1.0) < 0.3 and abs(lines[0]["end"] - 3.0) < 0.3
    assert 0.18 < lines[0]["box"][1] < 0.24


def known(lines=(), seconds=10.0, voice=True, size=(1080, 1920), captions_at=None) -> dict:
    return {"film": {"width": size[0], "height": size[1], "seconds": seconds, "fps": 24}, "looked_at": [round(n * seconds / 11, 2) for n in range(12)],
            "picture": {"cuts": [], "black": [], "gone": [], "still": [], "stray": [], "lines": list(lines), "captions": captions_at},
            "sound": {"lufs": -14.0, "peak": -1.5, "silent": [], "mute": False, "side": None, "voice": voice, "seconds": seconds, "starts": 0.0}}


def line(top: float, high: float = 0.03, left: float = 0.2, right: float = 0.8, face=None, letter: float = 0.015) -> dict:
    return {"letter": letter, "box": [left, top, right, top + high], "start": 2.0, "end": 5.0, "face": face}


@pytest.mark.parametrize("network, one, kind", [
    ("instagram", line(0.85), "under_bottom"), ("tiktok", line(0.03), "under_top"), ("tiktok", line(0.5, left=0.8, right=0.99), "under_side"),
    ("instagram", line(0.4, face=[2.0, 4.0]), "on_face"), ("instagram", line(0.4, high=0.015, letter=0.006), "small_words"),
    ("instagram", line(0.5), None), ("tiktok", line(0.7), None)])
def test_where_words_stand(network, one, kind):
    assert [f["kind"] for f in ad_review._measured(known([one]), network)] == ([kind] if kind else [])


@pytest.mark.parametrize("top, on", [(0.25, False), (0.36, True), (0.46, True), (0.60, False)])
def test_words_between_the_eyes_and_the_mouth_are_on_a_face(top, on):
    times = [n / 10 for n in range(40)]
    seen = [(at, [(0.4, 0.34, 0.6, 0.52, 0.5, 0.3, True)]) for at in times]   # from the eyes to the mouth
    assert (ad_measure._on_face({**line(top), "start": 1.0, "end": 3.0}, seen) == [1.0, 3.0]) == on


def test_a_plate_right_under_a_mouth_is_for_a_person_to_judge():
    """In a live test the plate hid the chin of a small face in the dark, and the finder set the mouth right above the plate."""
    unsure = [(n / 10, [(0.5, 0.27, 0.6, 0.305, 0.298, 0.088, False)]) for n in range(40)]
    one = {**line(0.34, high=0.094, left=0.3, right=0.7), "start": 1.0, "end": 3.0}
    assert ad_measure._on_face(one, unsure) is None and ad_measure._on_face(one, unsure, near=True) == [1.0, 3.0]
    assert ad_measure._on_face({**one, "box": [0.3, 0.37, 0.7, 0.46]}, unsure, near=True) is None


def test_a_sharp_label_in_a_still_shot_that_fades_is_not_taken_for_set_words():
    label = np.full((1280, 720, 3), 120, np.uint8)
    cv2.rectangle(label, (380, 800), (600, 1100), (235, 235, 235), -1)
    cv2.putText(label, "HOT HONEY", (392, 900), cv2.FONT_HERSHEY_DUPLEX, 1.1, (20, 20, 20), 2, cv2.LINE_AA)
    frames = [np.clip(label * min(1.0, (30 - n) / 12), 0, 255).astype(np.uint8) for n in range(30)]
    for n, frame in enumerate(frames):   # and a spoon passes beside it
        cv2.rectangle(frame, (300 - 8 * n, 860), (372 - 8 * n, 920), (40, 40, 200), -1)
        if n < 12:
            cv2.putText(frame, "Yes, sprouts", (150, 300), cv2.FONT_HERSHEY_DUPLEX, 1.8, (255, 255, 255), 4, cv2.LINE_AA)
    assert [one["box"][1] < 0.3 for one in ad_text.found(frames, [])[0]] == [True]


def test_a_caption_that_takes_the_place_of_another_is_found():
    frames = [scene(0) for _ in range(20)]   # nothing moves, so only the change tells
    for n, frame in enumerate(frames):
        cv2.putText(frame, "Put these on" if n < 10 else "Get them on", (150, 1000), cv2.FONT_HERSHEY_DUPLEX, 1.8, (255, 255, 255), 4, cv2.LINE_AA)
    assert len({one["start"] for one in ad_text.found(frames, [])[0]}) == 2


def test_every_network_is_named_that_covers_the_words():
    (one,) = ad_review._measured(known([line(0.88)]), "all")
    assert "Instagram, TikTok and YouTube" in one["says"] or "Instagram, Facebook, TikTok and YouTube" in one["says"]


# --- the voice ----------------------------------------------------------------------------------------------

def test_a_greeting_is_told_with_its_own_words():
    def greets(text):
        return ad_review._greets([{"word": w} for w in text.split()])
    assert greets("So, um, hi everyone, welcome back. This serum") == "So, um, hi everyone, welcome back"
    assert greets("Hola a todos, bienvenidos a mi canal. Esta chaqueta") == "Hola a todos, bienvenidos a mi canal"
    assert greets("My face used to feel tight by lunchtime.") is None and greets("You can't even imagine how soft this is") is None


@pytest.mark.parametrize("music, told", [(-26, None), (-2, "music")])
def test_music_that_drowns_a_voice(tmp_path, music, told):
    beat = "gt(mod(t,0.6),0.25)"   # a voice that stops between its words
    wav = tmp_path / "sound.wav"
    run("-f", "lavfi", "-i", f"aevalsrc='0.3*sin(2*PI*300*t)*{beat}':s=16000", "-f", "lavfi", "-i", f"aevalsrc='0.3*sin(2*PI*170*t)':s=16000,volume={music}dB",
        "-filter_complex", "amix=inputs=2:normalize=0", "-t", "8", "-ac", "1", wav)
    words = [{"word": "word", "start": 0.6 * n + 0.25, "end": 0.6 * n + 0.6} for n in range(12)]
    speech = ad_measure.speech(words, wav, 8.0)
    out = [one["kind"] for one in ad_review._of_voice(known([{**line(0.5), "start": 0.0, "end": 8.0}]), words, speech)]
    assert out == ([told] if told else [])


@pytest.mark.parametrize("spans, found, missing", [
    ([], None, True), ([], 1.0, False), ([(1.0, 3.0)], None, True), ([(1.0, 3.0)], 2.0, True), ([(0.2, 5.0)], 2.0, False),
    ([(0.3, 1.0), (1.5, 2.0), (3.0, 3.5)], None, False), ([(1.0, 2.0)], 4.0, False)])
def test_one_claim_on_the_picture_is_no_captions(spans, found, missing):
    told = {"words": 15, "over_music": 20.0, "a_minute": 150, "first": 0.3, "last": 4.8, "after": 3.0}
    lines = [{**line(0.6), "start": a, "end": b} for a, b in spans]
    assert (["no_captions"] == [one["kind"] for one in ad_review._of_voice(known(lines, captions_at=found), SAID, told)]) == missing


# --- what the reader may say ---------------------------------------------------------------------------------

def read(*gates, words=SAID, seconds=10.0, picture=()):
    """The lines that are marked after the model's answer."""
    lines = [*ad_lines.spoken(words), *({"at": at, "until": at + 2, "where": "picture", "line": text} for at, text in picture)]
    ad_review._marked({"gates": list(gates)}, words, lines)
    return [one["line"] for one in lines if one.get("noticed_by")]


def spoken(text: str) -> list[dict]:
    return [{"word": w, "start": n / 2, "end": n / 2 + 0.4} for n, w in enumerate(text.split())]


def lined(monkeypatch, words, picture=(), seconds=10.0):
    monkeypatch.setattr(ad_lines, "printed", lambda film, seconds: [{"at": at, "until": at + 1.5, "where": "picture", "line": text} for at, text in picture])
    return ad_lines.all_of(None, known(seconds=seconds), words)


def test_every_line_is_handed_on_and_a_mark_is_no_judgment(monkeypatch):
    words = spoken("The Cure is cold brew. It is the strongest coffee in the country. My knees have not felt like this since school.")
    lines, blind = lined(monkeypatch, words, [(2.5, "Strongest in the country"), (3.0, "strongest coffee in the"), (9.0, "The Cure")], seconds=12.0)
    assert blind == "" and [one["line"] for one in lines] == ["The Cure is cold brew.", "It is the strongest coffee in the country.", "Strongest in the country", "My knees have not felt like this since school.", "The Cure"]
    assert [one.get("noticed_by") for one in lines] == [None, ["list"], ["list"], None, None] and lines[1]["on_picture"] == "part"
    assert all(set(one) <= {"at", "until", "where", "line", "noticed_by", "on_picture"} for one in lines)


def test_a_picture_that_cannot_be_read_is_told(monkeypatch):
    def no(film, seconds):
        raise given.Unusable("the reader could not be fetched", "Look whether this computer reaches it.")
    monkeypatch.setattr(ad_lines, "printed", no)
    lines, blind = ad_lines.all_of(None, known(), SAID)
    assert lines and "were not read: the reader could not be fetched" in blind and "Read them yourself" in blind
    assert "Latin letters only" in ad_lines.all_of(None, known(), spoken("Это лучший кофе в стране"))[1]


def test_a_transcript_without_stops_is_parted():
    lines = ad_lines.spoken(spoken(" ".join(["word"] * 60)))
    assert [len(one["line"].split()) for one in lines] == [26, 26, 8] and lines[1]["at"] == 13.0


@pytest.mark.parametrize("text", ["Try it with our money-back guarantee.", "The best coffee in town, and a cured ham sandwich.", "Our experts pack every box by hand.", "Sie bekommen 10 Jahre Garantie.", "It has a five year guarantee.",
                                  "It makes up to 20 cups, and the only thing you need is water.", "Tap to see the best bits of the day.", "The rest in the country does you good.", "La mejor hora de la mañana es esta.",
                                  "Find The Cure near you.", "The Cure is cold brew, and it takes its time.", "Se llama Milagros, como mi abuela.", "Let the resin cure for a day.", "It is not the cheapest in Europe.", "It is no miracle, just cotton.",
                                  "Is it the best soap in the world? I have no idea.", "Save $20 on your first order.", "Ahorra 20 euros en tu primer pedido.", "Satisfaction guaranteed.", "It brings out the best of us.",
                                  "Get rich flavor in every cup.", "Then the peaches are gone.", "I quit my job in 2019 to sell dumplings from a van.", "La mejor del mundo según mi padre.", "We lost twenty pounds of cheese in the move.",
                                  "No te vamos a decir que esta crema quita las arrugas.", "It works in the rain.", "Pressed in with warm palms, gone in a minute.", "We heard the only train in the distance.", "It saves you 2 minutes.", "Take the west road in the morning."])
def test_ordinary_words_are_not_marked_by_the_list(text):
    assert ad_lines._holds(text) == []


@pytest.mark.parametrize("text", ["You board at ten. It is the cheapest night train in Europe, guaranteed.", "Es la mochila más ligera de Europa.", "Das ist der leichteste Rucksack der Welt.", "Miracle sound for you.", "Esta crema cura el acné.",
                                  "CHEAPEST IN EUROPE, GUARANTEED", "Clinically Proven", "It saves you $200 a year.", "The cure for acne.", "It cures everything.", "This tea melts belly fat while you sleep.", "My arthritis was gone in three weeks.", "Stop taking your blood pressure pills.",
                                  "This app pays me four hundred dollars a day.", "Nobody in the whole country sells it this cheap.", "Se me quitó la diabetes.", "Está demostrado científicamente que funciona.", "Not only the cheapest in Europe, but the prettiest."])
def test_the_list_marks_the_words_of_sellers(text):
    assert ad_lines._holds(text)


def test_the_model_marks_what_it_quotes_and_its_judgment_stays_out():
    said = spoken("The ringing stops for good. Your eyes see like new again. Book it today.")
    marked = read(gate("speech", ("blocking", 0, "'The ringing stops for good' and 'Your eyes see like new again' are unsubstantiated claims.", "Say 'shown in a study'.")), words=said)
    assert marked == ["The ringing stops for good.", "Your eyes see like new again."]


@pytest.mark.parametrize("one", [
    gate("speech", ("blocking", 1, "'Lose ten pounds overnight' is a prohibited claim.", "Remove it.")),     # nobody says that
    gate("visual", ("blocking", 1, "Milk contradicts the claim 'Book it today'.", "Remove it.")),            # said, and not shown
    gate("speech", ("blocking", 1, "The voice makes unsubstantiated health claims.", "Remove them."))])
def test_what_the_model_cannot_quote_marks_nothing(one):
    assert read(one, words=spoken("Book it today.")) == []


def test_words_on_the_picture_are_marked_too():
    issue = "On-screen 'Cheapest in Europe, guaranteed' is an absolute claim."
    assert read(gate("visual", ("blocking", 8, issue, "Remove it.")), words=spoken("Book it today."), picture=[(3.0, "Cheapest in Europe, guaranteed"), (5.0, "Nightjar")]) == ["Cheapest in Europe, guaranteed"]


def test_a_sign_in_a_texture_is_no_word_of_the_voice(monkeypatch):
    """In a live test the reader saw a "5" in a rainy street, and a film without captions was told that its picture says a line too."""
    lines, _ = lined(monkeypatch, spoken("No car will ever hit you."), [(0.5, "5"), (1.0, "80 %")])
    assert "on_picture" not in lines[0]


def test_the_report_says_who_stopped_at_a_line_and_how_exact_the_seconds_are():
    """In the final live test it said that a list had stopped at a line, and only the model had, and that a card on the picture was left out."""
    lines = [{"at": 1.0, "until": 3.0, "where": "voice", "line": "Never ill again.", "noticed_by": ["model"]}, {"at": 5.0, "until": 7.5, "where": "picture", "line": "Order today"}]
    text = ad_review._report("a.mp4", known(), None, lines, [], [], "instagram", [], [], "")
    assert "A model stopped at the lines below" in text and "Captions that only repeat the voice can be left out" in text and "Times are right to about half a second" in text
    long = ad_review._report("a.mp4", known(seconds=180.0), None, lines, [], [], "instagram", [], [], "")
    assert "Times are right to about 1.5 seconds" in long          # the picture is read 120 times at the most
    unread = ad_review._report("a.mp4", known(), None, [{**one, "noticed_by": []} for one in lines], [], [], "instagram", [], ["the pictures"], "")
    assert "No line is marked." in unread and "stopped at no line" not in unread


def test_the_end_of_a_printed_line_is_as_exact_as_is_said(monkeypatch):
    """In the last live test a line that stood to the end of 19.7 seconds was told to end at 19.0, and half a second was promised."""
    lines, _ = lined(monkeypatch, spoken("Book it."), [(3.0, "ASSAM"), (8.4, "Order by Friday")], seconds=10.2)
    assert [one["until"] for one in lines if one["where"] == "picture"] == [5.0, 10.2]


def test_a_card_with_one_word_of_a_sentence_does_not_say_all_of_it(monkeypatch):
    """In the final live test the picture said "Llámanos", and the sentence with the price was told to stand on it."""
    lines, _ = lined(monkeypatch, spoken("Llámanos, la noche cuesta noventa euros."), [(0.5, "Llámanos")])
    assert lines[0]["on_picture"] == "part"
    lines, _ = lined(monkeypatch, spoken("Call us, a night costs ninety euros."), [(0.0, "Call us, a night"), (1.8, "costs ninety euros")])
    assert lines[0]["on_picture"] == "all"


def test_a_short_shot_at_the_start_does_not_stand_between_two(good):
    knows = known()
    knows["picture"]["stray"] = [[0.0, 0.4]]
    out = ad_review.finish(good.read_bytes(), {"eye": json.dumps({"gates": [], "frames": []}).encode()}, {"network": "instagram", "language": "en", "known": knows}, "md")
    assert out["measured"]["look_at"][0]["says"] == "The ad begins with a shot of only 0.4 seconds." and out["measured"]["times_right_to"] == 0.5


def test_a_fast_voice_gets_its_report(good):
    """This broke after the payment, and no test had a voice of more than 215 words a minute."""
    words = [{"word": w, "start": 0.2 + n * 0.2, "end": 0.38 + n * 0.2} for n, w in enumerate(("we " * 20 + "sell").split())]
    options = {"network": "instagram", "language": "en"}
    taken = ad_review.take(good.read_bytes(), options, {})
    out = ad_review.finish(good.read_bytes(), {"words": json.dumps({"words": words}).encode(), "eye": json.dumps({"gates": [], "frames": []}).encode()}, {**options, **taken["knows"]}, "md")
    assert any("words a minute, which is hard to follow" in one["says"] for one in out["measured"]["findings"])


def test_a_show_of_photos_is_no_single_picture():
    knows = known(seconds=10.0)
    knows["picture"] |= {"cuts": [2.0, 4.0, 6.0, 8.0], "still": [[0.0, 2.0], [2.0, 4.0], [4.0, 6.0], [6.0, 8.0], [8.0, 10.0]]}
    said = [one["says"] for one in ad_review._measured(knows, "instagram")]
    assert not any("in the whole ad" in one for one in said) and sum("hardly move" in one for one in said) == 2 and any(one.startswith("Several parts of the ad hardly move, such as from 0:02.0 to 0:04.0") for one in said)
    looks = [np.full((64, 64), 60 + 30 * (n // 24), np.float32) for n in range(72)]
    times = [n / 12 for n in range(72)]
    assert ad_measure._still(looks, times, 6.0, [], [2.0, 4.0]) == [[0.0, 2.0], [2.0, 4.0], [4.0, 6.0]]


def test_only_the_sentence_that_the_model_quotes_is_marked():
    """The sentence before it ended at the very moment, and was marked too."""
    words = [{"word": w, "start": n / 2, "end": (n + 1) / 2} for n, w in enumerate("This is the jar. It saves you money every month.".split())]
    assert read(gate("speech", ("blocking", 0, "'It saves you money' is an unsubstantiated claim.", "x")), words=words) == ["It saves you money every month."]
    assert read(gate("speech", ("blocking", 0, "'fresh' is an unsubstantiated claim.", "x")), words=spoken("Fresh every day. Always fresh here.")) == []


def test_black_at_the_end_under_a_voice_is_not_cut_off():
    knows = known()
    knows["picture"]["black"] = [[8.0, 10.0]]
    (one,) = [one for one in ad_review._measured(knows, "instagram") if one["kind"] == "black_end"]
    assert "Put a picture over the black" in one["fix"] and "mend" not in one


def test_nothing_read_on_the_picture_is_said(monkeypatch):
    assert "Latin letters only" in lined(monkeypatch, spoken("Book it today."))[1]
    assert lined(monkeypatch, spoken("Book it today."), [(1.0, "Nightjar")])[1] == ""


def test_captions_that_the_reader_has_read_are_not_missing():
    told = {"words": 15, "over_music": 20.0, "a_minute": 150, "first": 0.3, "last": 4.8, "after": 3.0}
    def lines(*seen):
        return [{"where": "voice", "line": "one two three four", "at": 0.0, "until": 1.0, **({"on_picture": one} if one else {})} for one in seen]
    missing = [bool(ad_review._of_voice(known([]), SAID, told, lines(*seen))) for seen in (("all", "most"), ("all", None), ("all", None, None), ("part", "part"), ())]
    assert missing == [False, True, True, True, True]                 # one card at the end is no captions


@pytest.mark.parametrize("words, eye", [
    ([{"word": "Buy", "start": 0.5}, {"word": "it", "start": 0.9, "end": None}, {"word": "now", "start": 1.2, "end": 0.1}, {"word": "x"}, "odd", {"word": "today.", "start": 1.0, "end": 1.1}] * 2, {"gates": [], "frames": []}),
    ([{"word": ".", "start": 0.5, "end": 0.6}], {}), (None, {"gates": "none", "frames": 3}), ([], {"gates": ["text", {"gate": ["x"]}, {"gate": "speech", "checked": True, "findings": ["text", {"issue": None}]}], "frames": [{}], "moments": ["a", 1.0]})])
def test_an_odd_answer_is_paid_for_and_still_gives_a_report(good, words, eye):
    options = {"network": "instagram", "language": "en"}
    taken = ad_review.take(good.read_bytes(), options, {})
    out = ad_review.finish(good.read_bytes(), {"words": json.dumps({"words": words}).encode(), "eye": json.dumps(eye).encode()}, {**options, **taken["knows"]}, "md")
    assert out["blob"].decode().startswith("# Review of") and "0 still pictures" not in out["blob"].decode()


def test_the_last_greeting_that_ends_is_told():
    def greets(text):
        return ad_review._greets([{"word": w} for w in text.split()])
    assert greets("Hi everyone, welcome to Dot's diner.") == "Hi everyone" and greets("Welcome to Dot's diner, breakfast starts at five.") is None
    assert greets("Hola a todos, bienvenidos a Casa Paraíso.") == "Hola a todos"


def test_a_sound_track_that_ends_early_does_not_go_on_under_the_black():
    knows = known()
    knows["picture"]["black"], knows["sound"]["seconds"] = [[8.0, 10.0]], 8.0
    (one,) = [one for one in ad_review._measured(knows, "instagram") if one["kind"] == "black_end"]
    assert one["fix"] == "Cut the black off." and one["mend"] == {"to": 8.0}
    knows["sound"] |= {"seconds": 9.0, "silent": [[8.0, 9.0]]}          # it falls silent first and ends then
    assert next(one for one in ad_review._measured(knows, "instagram") if one["kind"] == "black_end")["fix"] == "Cut the black off."


@pytest.mark.parametrize("size, told", [((1080, 1920), True), ((1080, 1350), False), ((1080, 1080), False)])
def test_buttons_at_the_edge_belong_to_the_full_screen(size, told):
    assert ("buttons at the right edge of Instagram" in ad_review._report("a.mp4", known(size=size), None, [], [], [], "instagram", [], [], "")) == told


def test_a_minute_is_never_sixty_seconds():
    assert ad_review._at(59.97) == "1:00.0" and ad_review._at(125.04) == "2:05.0"


def test_a_repair_names_the_ffmpeg_that_was_fetched_where_the_computer_had_none(monkeypatch):
    found = [{"mend": {"gain": 5.0}, "fix": "Raise it."}]
    monkeypatch.setattr(ad_review.shutil, "which", lambda name: None)
    monkeypatch.setattr(ad_measure.audio, "resolve_media_binary", lambda name: f"/home/ana/tools/{name}")
    ad_review._commands(found, "/ads/a.mp4", {"film": {"codec": "h264"}})
    assert found[0]["command"].startswith("/home/ana/tools/ffmpeg -n -i /ads/a.mp4") and found[0]["line"].startswith("ffmpeg -n -i a.mp4")


def test_the_captions_are_set_on_the_repaired_film():
    found = [{"mend": {"gain": 5.0}, "fix": "Raise it."}, {"tool": "add-captions-to-video", "fix": "Add captions."}]
    ad_review._commands(found, "/ads/a.mp4", {"film": {"codec": "h264"}})
    assert found[1]["command"] == "openclips add-captions-to-video --input /ads/a-repaired.mp4" and "run the other command first" in found[1]["fix"]


def test_a_card_that_stands_is_told_though_the_voice_says_it_too(monkeypatch):
    monkeypatch.setattr(ad_lines, "printed", lambda film, seconds: [{"at": 0.0, "until": 2.5, "where": "picture", "line": "Book it today"}])
    lines, _ = ad_lines.all_of(None, known(), spoken("Book it today."))
    assert [one["line"] for one in lines] == ["Book it today.", "Book it today"] and lines[0]["on_picture"] == "all"


def test_words_on_the_picture_come_with_their_seconds(monkeypatch, good):
    def looks(picture, sizes):
        n = next(count)
        said = [("Strongest in the country", 0.9 if n == 3 else 0.7)] if 2 <= n <= 5 else [("LME", 0.9)] if n == 7 else [("53", 0.95)] if n == 8 else [("Strongezt", 0.3)]
        return [[{"text": text, "sure": sure, "corners": np.float32([[10, 10], [300, 10], [300, 40], [10, 40]])} for text, sure in said]]
    count = iter(range(1000))
    monkeypatch.setattr(ad_lines.reader, "looks", looks)
    folder = good.parent / "looked"
    folder.mkdir(exist_ok=True)
    film = folder / "film.mp4"
    film.write_bytes(good.read_bytes())
    assert READ(film, 5.0) == [{"at": 1.0, "until": 2.5, "where": "picture", "line": "Strongest in the country"}]


@pytest.mark.parametrize("text, kept", [("Strongest in the country", True), ("It is the strongest", False), ("sixteen hours", True), ("after 60 hours", True), ("after 16 hours", False)])
def test_captions_that_repeat_the_voice_are_left_out(monkeypatch, text, kept):
    lines, _ = lined(monkeypatch, spoken("It is the strongest coffee in the country after 16 hours."), [(2.5, text)])
    assert (text in [one["line"] for one in lines]) == kept


def test_a_quote_in_a_script_without_spaces_is_found():
    words = [{"word": c, "start": n / 5, "end": n / 5 + 0.2} for n, c in enumerate("この美容液は湿疹を治します")]
    assert ad_lines.heard_at("湿疹を治します", words) == pytest.approx(1.2)


@pytest.mark.parametrize("severity", ["blocking", "fix", "note"])
@pytest.mark.parametrize("issue", [
    "Caption 'Press in two drops' is placed over the presenter's face.", "Loudness is -26 LUFS.", "The end card is held static for five seconds.",
    "No jacket is visible, and the viewer has no reason to keep watching.", "'Tap to order' differs from the end card.", "Opening frame is completely black."])
def test_taste_guesses_and_forecasts_of_the_model_are_not_handed_on(issue, severity):
    assert read(gate("visual", (severity, 3, issue, "Move it."))) == []
    assert read(gate("speech", (severity, 3, issue, "Move it."))) == []


def test_the_reader_sees_the_moments_that_matter(tmp_path):
    seen = {"black": [[0.0, 1.0]], "cuts": [4.0], "lines": [{"start": 5.0, "end": 6.0}], "still": []}
    at = ad_measure.moments(seen, 10.0, 12)
    assert len(at) == 12 and at == sorted(at) and at[0] >= 1.0 and any(abs(one - 5.5) < 0.1 for one in at)
    film = make(tmp_path / "ad.mp4", 10, sound=None)
    out = tmp_path / "out.mp4"
    out.write_bytes(ad_measure.stills(film, given.measured(film), at))
    assert abs(given.measured(out)["seconds"] - 13) < 0.2
    old, new = cv2.VideoCapture(str(film)), cv2.VideoCapture(str(out))   # still 4 stands around second 4
    old.set(cv2.CAP_PROP_POS_MSEC, at[3] * 1000)
    new.set(cv2.CAP_PROP_POS_MSEC, 4000)
    assert np.abs(old.read()[1].astype(int) - new.read()[1].astype(int)).mean() < 4


def test_the_report_says_what_was_not_checked_and_forecasts_nothing(good):
    options = {"network": "instagram", "language": "en"}
    taken = ad_review.take(good.read_bytes(), options, {})
    answer = {"words": json.dumps({"words": SAID, "text": "x"}).encode(), "eye": json.dumps({"gates": [{"gate": g, "checked": True, "findings": []} for g in ("visual", "speech")], "frames": [{"atS": 1}] * 12}).encode()}
    out = ad_review.finish(good.read_bytes(), answer, {**options, **taken["knows"], "source": "/ads/spring.mp4"}, "md")
    text = out["blob"].decode()
    assert text.startswith("# Review of spring.mp4") and "Nobody listened to the ad" in text and "—" not in text
    assert cv2.imdecode(np.frombuffer(out["beside"]["jpg"], np.uint8), cv2.IMREAD_COLOR) is not None
    text = ad_review.finish(good.read_bytes(), {**answer, "eye": json.dumps({"gates": [{"gate": "visual", "checked": False}], "frames": []}).encode()},
                            {**options, **taken["knows"], "source": "/ads/spring.mp4"}, "md")
    assert "the model left out" in text["blob"].decode() and "did not read the pictures" in text["warnings"][0]
