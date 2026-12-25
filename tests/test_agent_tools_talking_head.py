"""`talking-head-from-photo` (ADR-0017): one yes for the voice, the check of its words and the film to it. The person is
invented, the film is made here from her photo, and the service is a fake."""
from __future__ import annotations

import json
import math
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import given, talking_head, talking_words
from adapters.providers import openclips_api
from core import agent_tools, data, workspace
from tests.corekit import ROOT
from tests.test_agent_tools_parts import Transcripts, at_work

SLUG = "talking-head-from-photo"
FILE = next((path for folder in ("packs", "drafts") if (path := ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file()), None)
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(FILE is None, reason=f"{SLUG} is not in this repository")]
YES = "yes, make the film"
PHOTO = ROOT / "tests" / "fixtures" / "talking_head" / "maker.jpg"
SCRIPT = "Hallo, ich bin Katharina. Ein Tisch braucht 38 Stunden."
VOICE = {"voice": "older-woman", "language": "de"}
LOOK = {"shape": "own", "quality": "1080p", "light": "own", "delivery": "natural"}
FILM, SPOKEN, LIT, DRAFT = "heygen-avatar-6", "eleven-v4", "gpt-image-2.6-sunburst", "p-video-2-pro-avatar"


def limits() -> dict:
    """What `take` gets: the limits of the film's model, and those of each step."""
    models = {"light": LIT, "voice": "openclips-voice", "heard": "openclips-scribe", "film": "openclips-avatar-6", "draft": DRAFT}
    return {**data.model("openclips-avatar-6")["takes"], "steps": {step: data.model(name)["takes"] for step, name in models.items()}}


def ffmpeg(*words) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, stdin=subprocess.DEVNULL)


def encoded(picture: np.ndarray, ending: str = ".png") -> bytes:
    return cv2.imencode(ending, picture)[1].tobytes()


@pytest.fixture(scope="module")
def maker() -> np.ndarray:
    return cv2.imread(str(PHOTO))


def filmed(folder: Path, maker: np.ndarray, frames: int = 72, warmer: tuple[int, int, int] = (-10, 0, 12), talks: bool = True, sound: str = "0.5,2.4", other: np.ndarray | None = None, asleep: int = 0) -> bytes:
    """A film as the service would send it: she sways a little, her mouth opens and shuts, her skin is warmer than in the photo,
    and the voice is a tone, in one piece or in more. With `other` another picture stands there in the second half, and she is
    `asleep` with an open mouth for the first frames."""
    reel = folder / "reel"
    reel.mkdir()
    small = cv2.resize(maker, (384, 480), interpolation=cv2.INTER_AREA)
    marks = talking_head._faces(small)[0]["marks"]
    for n in range(frames):
        picture = np.clip((other if other is not None and n > frames // 2 else small).astype(int) + warmer, 0, 255).astype(np.uint8)
        if talks and other is None and 10 < n < frames - 14:
            middle = tuple(int(v) for v in (marks[3] + marks[4]) / 2)
            cv2.ellipse(picture, middle, (20, 2 + 7 * (n // 3 % 3)), 0, 0, 360, (30, 25, 60), -1)
        if n < asleep:
            for eye in marks[:2]:
                cv2.ellipse(picture, tuple(int(v) for v in eye), (22, 11), 0, 0, 360, tuple(int(v) for v in picture[int(marks[2][1]) - 30, int(marks[2][0])]), -1)
            cv2.ellipse(picture, tuple(int(v) for v in (marks[3] + marks[4]) / 2), (22, 16), 0, 0, 360, (30, 25, 60), -1)
        if talks:
            picture = cv2.warpAffine(picture, np.float32([[1, 0, 2 * math.sin(n / 9)], [0, 1, 0]]), (384, 480), borderMode=cv2.BORDER_REPLICATE)
        cv2.imwrite(str(reel / f"{n:03d}.png"), picture)
    out = folder / "film.mp4"
    spoken_ = "+".join(f"between(t,{piece})" for piece in sound.split(";"))
    ffmpeg("-framerate", "24", "-i", reel / "%03d.png", "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=32000,volume=0.2,volume=0:enable='not({spoken_})'",
           "-t", str(frames / 24), "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-vf", "scale=out_color_matrix=bt709", "-colorspace", "bt709", "-c:a", "aac", out)
    return out.read_bytes()


@pytest.fixture(scope="module")
def film(tmp_path_factory, maker) -> bytes:
    return filmed(tmp_path_factory.mktemp("film"), maker)


def spoken(text: str) -> list[dict]:
    return [{"word": word, "start": 0.5 + 0.2 * n, "end": 0.65 + 0.2 * n} for n, word in enumerate(text.split())]


@pytest.fixture(scope="module")
def voice(tmp_path_factory) -> bytes:
    """A reading of 1.9 seconds, as the service sends one."""
    path = tmp_path_factory.mktemp("voice") / "voice.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100,volume=0.4", "-t", "1.9", path)
    return path.read_bytes()


@pytest.fixture(scope="module")
def said_film(tmp_path_factory, maker) -> bytes:
    """The film to that voice, which begins after the quarter of a second that the voice got."""
    return filmed(tmp_path_factory.mktemp("said"), maker, sound="0.25,2.15")


def side_lit(maker: np.ndarray, darker: float = 0.45) -> np.ndarray:
    """Her photo with light from the left: the right half of the picture lies in shade."""
    high, wide = maker.shape[:2]
    fall = np.interp(np.arange(wide), [0.35 * wide, 0.65 * wide], [1, darker])[None, :, None]
    return np.clip(maker * fall, 0, 255).astype(np.uint8)


class Studio(Transcripts):
    """The hosted service with the four models. It prices a film by the seconds of its voice, as the real one does."""

    def __init__(self, film: bytes, voice: bytes, lit: bytes):
        super().__init__(spoken("Hallo, ich bin Katharina. Ein Tisch braucht achtunddreißig Stunden."))
        self.gives = {FILM: film, DRAFT: film, SPOKEN: voice, LIT: lit}
        self.language, self.made, self.quotes, self.film_fails, self.seconds, self.measuring = "de", [], [], False, 3, 0
        self.deaf = self.unread = self.endless = False   # it turns the transcript away, its library cannot be read, a transcript never ends
        self.refused = False
        self.busy, self.stands = False, []   # it turns films away, and these creatives stand in the library

    def of(self, *models) -> list[dict]:
        return [body for body in self.made if body["model"] in models]

    @property
    def films(self) -> list[dict]:
        return self.of(FILM, DRAFT)

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **more):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("_proxy/preview_cost/"):
            self.quotes.append(body)
            if body.get("audioUrls") and self.measuring:
                self.measuring -= 1
                return self._say({"detail": "The audio is still being measured, try again", "code": "not_measured"}, 400)
            return self._say({"tokenCost": self._price(body), "currentBalance": 900, "sufficient": True, "upTo": False})
        if self.deaf and url.endswith("/transcripts/"):
            return self._say({"error": {"code": "too_many", "message": "too many at once"}}, 429)
        if self.endless and "/transcripts/t" in url:
            return self._say({"jobId": "t1", "status": "running"})
        if self.unread and "/generated_creatives/?page=" in url:
            return self._say({"detail": "later"}, 503)
        if method == "GET" and "/generated_creatives/?page=" in url:
            return self._say({"items": self.stands})
        if url.endswith("_proxy/") and self.busy and body["model"] in (FILM, DRAFT):
            self.turned, self.refused = body, True
            return self._say({"detail": "too many at once"}, 429)
        if url.endswith("_proxy/"):
            self.made.append(body)
            return self._say({"id": 900 + len(self.made), "actionStatus": "processing"}, 202)
        if "/generated_creatives/9" in url:
            body = self.made[int(url.rstrip("/").rsplit("/", 1)[1]) - 901]
            if self.film_fails and body["model"] in (FILM, DRAFT):
                return self._say({"actionStatus": "failed", "error": "the face was not found", "aiGenerationTokenCost": 0})
            kind = {SPOKEN: "audioUrl", LIT: "imageUrl"}.get(body["model"], "videoUrl")
            return self._say({"actionStatus": "success", kind: f"https://cdn.example.com/{body['model']}", "aiGenerationTokenCost": self._price(body)})
        if url.startswith("https://cdn.example.com/") and url.rsplit("/", 1)[1] in self.gives:
            return 200, {}, self.gives[url.rsplit("/", 1)[1]]
        return super().__call__(method, url, headers=headers, data=data, timeout=timeout, **more)

    def _price(self, body) -> int:
        if body["model"] in (SPOKEN, LIT):
            return 2 if body["model"] == SPOKEN else 11
        record = data.model("openclips-avatar-6" if body["model"] == FILM else DRAFT)
        return math.ceil(round(record["credits_per_second"][body["params"]["resolution"]] * self.seconds, 6))


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, said_film, voice, maker):
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    service = Studio(said_film, voice, encoded(side_lit(maker)))
    ws = at_work(monkeypatch, tmp_path, only_keys, service)
    home = tmp_path / "home"
    home.mkdir()
    photo = home / "katharina.jpg"
    photo.write_bytes(PHOTO.read_bytes())

    def call(wait=30.0, **args):
        same = {"input": str(photo), "script": SCRIPT, **VOICE} | args
        return agent_tools.call(ws, SLUG, {name: value for name, value in same.items() if value is not None}, wait_s=wait)

    def on(out, **args):
        """The person likes what they see and hear."""
        while out["state"] == "look":
            out = call(proof="good", **({"because": "she listened, and it is right"} if out["warnings"] else {}), **args)
        return out

    def buy(**args):
        asked = call(**args)
        assert asked["state"] == "estimate", asked
        return on(call(approve=asked["estimate"]["digest"], said=YES, **args), **args)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "call": staticmethod(call), "buy": staticmethod(buy), "on": staticmethod(on)})
    openclips_api.clear_cache()


# --- one price, one yes, one film ----------------------------------------------------------------------------

def test_the_question_holds_the_price_the_voice_the_length_and_what_can_go_wrong(desk):
    out = desk.call()
    ask, rows = out["next"]["ask"], out["estimate"]["rows"]
    assert out["state"] == "estimate" and agent_tools.code(out) == 3
    words = talking_head._words({"script": SCRIPT, **VOICE}, limits())
    assert [row["take"] for row in rows] == ["voice-t1", "voice-t2", "heard-t1", "heard-t2", "film-t1"] and [row["credits"] for row in rows] == [2, 2, 1, 1, 21 * words["slowest"]]
    for part in (f"at most ⚡{21 * words['slowest'] + 6}", "an older woman (Alice)", "in German", f"for a film of about {words['quickest']} to {words['slowest']} seconds", "1080 x 1350 pixels", "the 9 words",
                 "so listen to it yourself", "Watch the film to the end", "the photo only after your yes"):
        assert part in ask, (part, ask)
    assert len(ask.split()) <= 180 and not any(word in ask for word in ("openclips_api", "photo.png", "workspace", "is fixed", "step", "draft", "10 seconds")), ask
    assert ask.index("at most") < ask.index("seconds") < ask.index("The voice of") < ask.index("Before you say yes")
    assert desk.service.made == desk.service.paid == desk.service.uploads == [] and all(body["model"] == SPOKEN for body in desk.service.quotes)
    assert "before you ask for the yes" in out["did"]


def test_the_voice_is_heard_and_checked_before_the_film_is_paid(desk):
    asked = desk.call()
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "look" and agent_tools.code(out) == 3 and desk.service.films == [] and len(desk.service.paid) == 1
    assert [Path(path).suffix for path in out["files"]] == [".wav"] and "Play this voice to the person" in out["next"]["why"] and "All 9 words" in out["next"]["why"]
    assert "until the person has seen or heard it" in out["did"] and "the film is not paid yet" in out["did"] and out["next"]["command"].endswith("--proof good")
    assert desk.call()["state"] == "look" and desk.service.films == []   # the same line without the word never goes on
    done = desk.call(proof="good")
    assert done["state"] == "done" and len(desk.service.films) == 1 and len(desk.service.of(SPOKEN)) == 1


def test_one_yes_makes_the_film_to_the_voice_and_puts_a_cover_beside_it(desk, voice):
    out = desk.buy()
    assert out["state"] == "done" and agent_tools.code(out) == 0, out
    assert [Path(path).name for path in out["files"]] == ["katharina-speaks.mp4", "katharina-speaks.jpg"]
    (said,), (body,), (heard,) = desk.service.of(SPOKEN), desk.service.films, desk.service.paid
    assert said["prompt"] == SCRIPT and said["params"]["voiceName"] == "Alice" and said["params"]["tone"] == "testimonial" and "de" in said["params"].values()
    assert body["model"] == FILM and body["prompt"] == "" and body["params"] == {"resolution": "1080p", "motionExpressiveness": "less"} and len(body["images"]) == len(body["audioUrls"]) == 1
    assert heard["language"] == "de" and "All 9 words of the script came back" in out["did"] and "for 3 steps" in out["did"]
    assert any(blob[:4] == b"RIFF" and talking_head._lasts(blob) == pytest.approx(2.65, abs=0.1) for blob in desk.service.uploads if blob)   # with its short silence at both ends
    assert out["measured"]["lufs"] == pytest.approx(-14, abs=1) and out["measured"]["true_peak_db"] < -1 and not any("not the voice" in one for one in out["warnings"])
    assert cv2.imread(out["files"][1]).shape[:2] == (480, 384)
    again = desk.call()
    assert again["state"] == "done" and "nothing was charged now" in again["did"] and len(desk.service.made) == 2 and len(desk.service.paid) == 1


def test_a_word_that_the_voice_lost_stops_the_work_before_the_film(desk, tmp_path):
    desk.service.words = spoken("Hallo, ich bin Katharina. Ein Tisch achtunddreißig Stunden.")
    digest = desk.call()["estimate"]["digest"]
    out = desk.call(approve=digest, said=YES)
    assert out["state"] == "look" and 'lacks "braucht"' in out["warnings"][0]
    no = desk.call(proof="good")   # not without a reason
    assert no["state"] == "stopped" and no["errors"][0]["field"] == "because" and desk.service.films == []
    desk.service.words = spoken("Hallo, ich bin Katharina. Ein Tisch braucht achtunddreißig Stunden.")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=210:sample_rate=44100,volume=0.4", "-t", "1.9", tmp_path / "again.mp3")
    desk.service.gives[SPOKEN] = (tmp_path / "again.mp3").read_bytes()
    out = desk.call(proof="again", because="the word braucht is missing")
    assert out["state"] == "look" and out["warnings"] == [] and len(desk.service.of(SPOKEN)) == len(desk.service.paid) == 2 and desk.service.films == []
    done = desk.call(proof="good")
    assert done["state"] == "done" and "All 9 words" in done["did"] and len(desk.service.films) == 1   # all of it under the first yes


def test_a_third_reading_needs_a_new_yes(desk, tmp_path):
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    for n, words in enumerate(("too fast", "still too fast")):
        ffmpeg("-f", "lavfi", "-i", f"sine=frequency={200 + n}:sample_rate=44100,volume=0.4", "-t", "1.9", tmp_path / f"{n}.mp3")
        desk.service.gives[SPOKEN] = (tmp_path / f"{n}.mp3").read_bytes()
        out = desk.call(proof="again", because=words)
        assert out["state"] == ("look", "estimate")[n], out
    assert "The yes covers 2 tries at the voice, and they are made" in out["did"] and len(desk.service.of(SPOKEN)) == 2 and desk.service.films == []


@pytest.mark.parametrize("sure", [0.0, 12.0])
def test_a_transcript_that_was_turned_away_holds_nothing_up(desk, monkeypatch, sure):
    """It leaves nothing in the library, so nobody looks there for it, and the call ends also when the library cannot be read."""
    monkeypatch.setattr(agent_tools, "SURE_S", sure)
    desk.service.deaf = desk.service.unread = True
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "look" and len(desk.service.of(SPOKEN)) == 1, out
    began = time.process_time()   # the work, and not the clock on the wall
    done = desk.call(proof="good", because="she listened, and it is right")
    assert done["state"] == "done" and len(desk.service.films) == 1 and time.process_time() - began < 60, done


def test_a_good_is_heard_while_the_transcript_never_ends(desk, monkeypatch):
    desk.service.endless = True
    monkeypatch.setattr(agent_tools, "EXTRA_S", -1.0)
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "look", out
    done = desk.call(proof="good", because="she listened, and it is right")
    assert done["state"] == "done" and len(desk.service.films) == 1, done


def test_a_film_that_was_turned_away_and_taken_all_the_same_is_not_sent_twice(desk, monkeypatch):
    desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    desk.service.busy = True
    monkeypatch.setattr(agent_tools, "SURE_S", 0.0)
    out = desk.call(proof="good", wait=3.0)
    for _ in range(60):   # the workers are processes of their own. Here they run only while something sleeps
        if desk.service.refused:
            break
        agent_tools.time.sleep(0)
    assert out["state"] == "running" and desk.service.refused, out
    body = desk.service.turned   # it had said that it was busy, and it makes the film all the same
    desk.service.made.append(body)
    desk.service.stands = [{"id": 900 + len(desk.service.made), "createdAt": workspace.now(), "actionStatus": "processing",
                            "requestJson": {"modelId": FILM, "images": body["images"], "audioUrls": body["audioUrls"], "params": body["params"]}}]   # as the service really keeps it, without words
    desk.service.busy = False
    out = desk.call()
    assert out["state"] == "done" and len(desk.service.films) == 1, out


def test_a_word_for_the_light_never_passes_a_voice_that_is_shown_in_the_same_moment(desk, monkeypatch):
    """Two calls at once: the other one shows the voice while this one still holds its `good` for the light."""
    desk.service.fails = True
    desk.call(light="side", approve=desk.call(light="side")["estimate"]["digest"], said=YES)
    real, shown = agent_tools._Several._waiting, []

    def beside(self):
        waits = real(self)
        for step, job in waits:
            if step["id"] == "voice" and not self._said_of(job).get("shown"):
                self.looks[job["id"]] = {"shown": True}
                shown.append(job["id"])
        return waits
    monkeypatch.setattr(agent_tools._Several, "_waiting", beside)
    out = desk.call(light="side", proof="good")
    assert out["state"] == "look" and shown and desk.service.films == [] and Path(out["files"][0]).suffix == ".wav"


def test_again_is_heard_as_long_as_the_film_is_not_paid(desk, tmp_path):
    desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    desk.service.film_fails = True
    assert "was not made" in desk.call(proof="good")["did"]
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=215:sample_rate=44100,volume=0.4", "-t", "1.9", tmp_path / "again.mp3")
    desk.service.gives[SPOKEN], desk.service.film_fails = (tmp_path / "again.mp3").read_bytes(), False
    asked = desk.call(proof="again", because="she sounds sad")
    assert asked["state"] == "estimate" and [row["take"] for row in asked["estimate"]["rows"]][0] == "voice-t2", asked
    out = desk.on(desk.call(approve=asked["estimate"]["digest"], said=YES))
    assert out["state"] == "done" and len(desk.service.of(SPOKEN)) == 2
    late = desk.call(proof="again", because="too fast")
    assert late["state"] == "stopped" and "once the next step is paid" in late["errors"][0]["rule"] and "the words" in late["errors"][0]["fix"]


@pytest.mark.parametrize("because", ["9:30 is read as nine thirty", "0:03: the name is wrong"])
def test_a_time_in_the_reason_is_no_number_of_a_file(desk, because):
    desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    out = desk.call(proof="again", because=because)
    assert out["state"] == "look" and len(desk.service.of(SPOKEN)) == 2, out["errors"]


def test_a_very_short_voice_is_filled_up_to_what_the_model_takes(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100,volume=0.4", "-t", "1.1", tmp_path / "short.wav")
    least = data.model("openclips-avatar-6")["makes"]["min_seconds"]
    lasts = talking_head._lasts(talking_head.ready("voice", (tmp_path / "short.wav").read_bytes(), {}))
    assert least == talking_head.SHORTEST and least <= lasts < least + 0.01


def test_a_voice_that_is_longer_than_the_guess_gets_a_new_price_with_its_own_length(desk, tmp_path):
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100,volume=0.4", "-t", "9.3", tmp_path / "long.mp3")
    desk.service.gives[SPOKEN], desk.service.seconds = (tmp_path / "long.mp3").read_bytes(), 10
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "look" and "costs more than the yes" in out["next"]["why"] and "under the same yes" not in out["next"]["why"]
    asked = desk.call(proof="good")
    assert asked["state"] == "estimate" and "for a film of 10 seconds, as long as the voice that is made" in asked["next"]["ask"] and asked["estimate"]["rows"][0]["credits"] == 21 * 10
    assert desk.service.films == []


def test_an_accent_that_cannot_be_chosen_is_said(desk):
    assert any("You asked for en-GB. The accent comes with the voice" in one for one in desk.call(script="Hello, I am Kate.", language="en-GB")["warnings"])


def test_the_ground_behind_a_turned_face_says_nothing_of_its_light(maker):
    one = talking_head._faces(maker)[0]
    x, y, w, h = (int(v) for v in one["box"])
    turned = {**one, "marks": one["marks"].copy()}
    turned["marks"][2, 0] += 0.2 * (one["marks"][1, 0] - one["marks"][0, 0])
    dark, bright = maker.copy(), maker.copy()
    right = int(one["marks"][1, 0] + 0.12 * (one["marks"][1, 0] - one["marks"][0, 0]))
    dark[:, right:], bright[:, right:] = 0, 255
    assert abs(talking_head._light(dark, turned) - talking_head._light(bright, turned)) < 0.1


def test_a_flat_photo_is_said_and_gets_its_light_before_anything_else_is_paid(desk, maker):
    plain = desk.call()
    assert any("The light on this face is flat" in one for one in plain["warnings"]) and "For one picture more" in plain["next"]["ask"]
    asked = desk.call(light="side")
    assert [row["take"] for row in asked["estimate"]["rows"]][:2] == ["light-t1", "light-t2"] and not any("is flat" in one for one in asked["warnings"])
    assert "First the photo gets daylight from one side, and you see it" in asked["next"]["ask"]
    out = desk.call(light="side", approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "look" and len(out["files"]) == 2 and "whether this is still them" in out["next"]["why"] and out["warnings"] == [] and len(desk.service.made) == 1
    drawn = desk.service.made[0]
    assert drawn["prompt"].startswith("Change only the light") and tuple(map(int, drawn["params"]["size"].split("x"))) == (1232, 1536) and len(drawn["images"]) == 1
    done = desk.on(out, light="side")
    assert done["state"] == "done" and [body["model"] for body in desk.service.made] == [LIT, SPOKEN, FILM]
    assert encoded(side_lit(maker)) in desk.service.uploads   # the film is made from the picture that the person has seen


def test_two_people_are_not_one(maker):
    near = [talking_head._laid(picture, talking_head._faces(picture)[0]["marks"], 3) for picture in (
        cv2.imread(str(ROOT / "packs" / "styles" / name / "moodboard" / file)) for name, file in (
            ("saas-product-demo", "ref-01-studio-presenter.jpg"), ("youtube-editorial", "ref-01-presenter-full.jpg")) if (ROOT / "packs" / "styles" / name / "moodboard" / file).is_file())]
    if len(near) < 2:
        pytest.skip("the pictures of the two Style Packs are not here")
    assert talking_head._same_face(*near) < talking_head.SAME


def test_another_person_or_the_same_flat_light_is_doubted(maker):
    ready = taken(maker, light="side")
    said = {"script": SCRIPT, **VOICE, **LOOK, "light": "side"}
    assert "doubt" not in talking_head.compare("light", ready, encoded(side_lit(maker)), said)
    assert "as flat as before" in talking_head.compare("light", ready, encoded(maker), said)["doubt"]
    assert "not the face" in talking_head.compare("light", ready, encoded(cv2.flip(side_lit(maker), 0)), said)["doubt"]


def test_a_draft_takes_the_simpler_model_and_costs_less(desk):
    asked, dear = desk.call(quality="draft"), desk.call()
    assert asked["estimate"]["total_usd"] < 0.55 * dear["estimate"]["total_usd"] and "as a draft" in asked["next"]["ask"] and "768 x 960" in asked["next"]["ask"]
    out = desk.buy(quality="draft")
    (body,) = desk.service.films
    assert out["state"] == "done" and body["model"] == DRAFT and body["prompt"] == "" and body["audioUrls"] and body["params"]["resolution"] == "768p" and "voice" not in body["params"]
    assert "videoPrompt" not in body["params"]   # beside a finished voice, words for the movement keep the mouth shut


def test_the_seconds_of_the_voice_and_not_of_the_guess_are_paid(desk):
    out = desk.buy()
    film = next(job for job in agent_tools.records(desk.ws) if job["take"] == "film-t1")
    assert out["state"] == "done" and film["request"]["billable_seconds"] == 3 and film["usd"] == pytest.approx(63 * 0.0125)


@pytest.mark.parametrize("lasts, whole", [(1.9, 2.7), (2.35, 3.0), (2.45, 3.0), (2.9, 3.7), (2.6, 3.4)])
def test_a_voice_gets_its_silence_and_not_a_second_more_than_it_needs(tmp_path, lasts, whole):
    path = tmp_path / "voice.wav"
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=44100:duration={lasts},volume=0.4", "-af", "adelay=700,apad=pad_dur=1", path)
    ready = talking_head.ready("voice", path.read_bytes(), {})
    assert talking_head._lasts(ready) == pytest.approx(whole, abs=0.08) and ready == talking_head.ready("voice", path.read_bytes(), {})
    (tmp_path / "ready.wav").write_bytes(ready)
    begins, ends = talking_head._speech(talking_head._level(tmp_path / "ready.wav"))
    assert 0.12 <= begins <= 0.32 and talking_head._lasts(ready) - ends >= 0.2


def test_a_script_and_a_recording_are_found_from_the_folder_of_the_call(desk, tmp_path, monkeypatch):
    """The work beside the call runs in another folder, where the same name can be another file."""
    here, elsewhere = tmp_path / "here", tmp_path / "elsewhere"
    for folder, words in ((here, SCRIPT), (elsewhere, "Etwas ganz anderes.")):
        folder.mkdir()
        (folder / "script.txt").write_text(words, encoding="utf-8")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=200:sample_rate=44100", "-t", "2.5", here / "voice.wav")
    monkeypatch.chdir(here)
    from core import local_work
    real = local_work.run

    def away(*args):
        monkeypatch.chdir(elsewhere)
        try:
            return real(*args)
        finally:
            monkeypatch.chdir(here)
    monkeypatch.setattr(local_work, "run", away)
    out = desk.buy(script="script.txt")
    assert out["state"] == "done" and desk.service.of(SPOKEN)[0]["prompt"] == SCRIPT and "All 9 words" in out["did"], out
    out = desk.buy(script=None, voice=None, language=None, recording="voice.wav")
    assert out["state"] == "done" and len(desk.service.films) == 2, out


def test_a_film_that_is_long_to_finish_is_gone_on_with_by_the_same_call(desk, monkeypatch):
    from core import local_work
    real = local_work.done
    first = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)

    def late(ws, scope, work, module, what, args, until):
        return real(ws, scope, work, module, what, args, -1.0 if what == "finish" else until)
    monkeypatch.setattr(local_work, "done", late)
    out = desk.on(first)
    assert out["state"] == "running" and "still finishing it" in out["did"] and agent_tools.code(out) == 3
    monkeypatch.setattr(local_work, "done", real)
    out = desk.call()
    assert out["state"] == "done" and len(desk.service.films) == len(desk.service.paid) == 1


def test_a_transcript_that_fails_holds_the_film_back_no_longer(desk):
    desk.service.fails = True
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "look" and "nobody has checked" in out["next"]["why"] and out["warnings"] == []
    out = desk.on(out)
    assert out["state"] == "done" and Path(out["files"][0]).is_file() and "nobody has checked" in " ".join(out["warnings"]) and len(desk.service.films) == 1
    again = desk.call()
    assert again["state"] == "done" and len(desk.service.paid) == 1 and len(desk.service.films) == 1   # neither is asked for again


def test_a_transcript_whose_answer_was_lost_does_not_hold_the_film(desk, monkeypatch):
    real = Studio.__call__

    def lost(self, method, url, **more):
        out = real(self, method, url, **more)
        if method == "POST" and url.endswith("/transcripts/"):
            raise TimeoutError("the line went dead")
        return out
    monkeypatch.setattr(Studio, "__call__", lost)
    out = desk.buy()
    assert out["state"] == "done" and len(desk.service.paid) == 1 and "nobody has checked" in " ".join(out["warnings"])


def test_a_film_that_is_gone_is_made_again_to_the_same_voice(desk):
    desk.buy()
    next(desk.ws.root.glob("agent-tools/*/made/film-t1.mp4")).unlink()
    asked = desk.call()
    assert [row["take"] for row in asked["estimate"]["rows"]] == ["film-t2"]
    out = desk.on(desk.call(approve=asked["estimate"]["digest"], said=YES))
    assert out["state"] == "done" and len(desk.service.of(SPOKEN)) == len(desk.service.paid) == 1 and "All 9 words" in out["did"]


def test_a_film_with_another_sound_than_the_voice_is_doubted(desk, tmp_path, maker):
    (tmp_path / "other").mkdir()
    desk.service.gives[FILM] = filmed(tmp_path / "other", maker, sound="0.3,0.8;1.5,1.7;2.4,2.8")
    out = desk.buy()
    assert out["state"] == "done" and "is not the voice that was heard before" in out["warnings"][1], out["warnings"]


def test_a_film_that_fails_keeps_the_voice(desk):
    desk.service.film_fails = True
    out = desk.buy()
    assert agent_tools.code(out) == 1 and "the film was not made, and nothing after it was started" in out["did"]
    desk.service.film_fails = False
    asked = desk.call()
    assert asked["state"] == "estimate" and [row["take"] for row in asked["estimate"]["rows"]] == ["film-t2"]


def test_a_call_that_ran_out_of_time_goes_on_with_the_same_yes(desk):
    from tests import corekit
    asked = desk.call()
    first = desk.call(approve=asked["estimate"]["digest"], said=YES, wait=-1.0)
    assert first["state"] == "running" and agent_tools.code(first) == 3
    corekit.work(desk.ws)
    out = desk.on(desk.call())
    assert out["state"] == "done" and out["measured"]["words_checked"] and len(desk.service.films) == 1


def test_the_way_the_script_comes_in_makes_no_second_film(desk):
    desk.buy()
    page = desk.home / "script.txt"
    page.write_text(SCRIPT + "\n", encoding="utf-8")
    for same in ({"script": str(page)}, {"script": f"  {SCRIPT}  "}, {"voice": "alice"}, {"language": "DE"}, {"language": "de-AT"}, {"quality": "1080p"}):
        assert desk.call(**same)["state"] == "done", same
    for other in ({"script": SCRIPT + " Danke."}, {"voice": "woman"}, {"language": "es"}, {"quality": "2k"}, {"quality": "draft"}, {"light": "side"}, {"shape": "9:16"}, {"say": "38=achtunddreißig"}, {"delivery": "calm"}):
        assert desk.call(**other)["state"] == "estimate", other
    assert len(desk.service.films) == 1


# --- a recording in the place of a script ---------------------------------------------------------------------

def test_a_recording_is_priced_by_its_length_and_leaves_only_after_the_yes(desk, tmp_path):
    voice, desk.service.seconds = tmp_path / "voice.m4a", 4
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=200:sample_rate=48000", "-t", "3.2", voice)
    said = {"script": None, "voice": None, "language": None, "recording": str(voice)}
    out = desk.call(**said)
    assert [row["credits"] for row in out["estimate"]["rows"]] == [21 * 4] and "as long as the recording" in out["next"]["ask"], out
    assert "transcript" not in out["next"]["ask"].split("Before you say yes")[0] and desk.service.uploads == []
    done = desk.call(approve=out["estimate"]["digest"], said=YES, **said)
    (body,) = desk.service.films
    assert done["state"] == "done" and body["prompt"] == "" and body["audioUrls"] and desk.service.paid == desk.service.of(SPOKEN) == []
    assert not any("nobody has checked" in one for one in done["warnings"])


def test_a_silent_recording_is_refused_and_the_same_one_is_always_the_same_file(desk, tmp_path):
    silent, voice, turned = (tmp_path / f"{name}.wav" for name in ("silent", "voice", "turned"))
    ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100", "-t", "30", silent)
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=200:sample_rate=44100", "-t", "2", "-ac", "1", voice)
    ffmpeg("-i", voice, "-af", "pan=stereo|c0=c0|c1=-1*c0", turned)
    out = desk.call(script=None, voice=None, language=None, recording=str(silent))
    assert "this one is silent" in out["errors"][0]["rule"] and desk.service.quotes == []
    takes = limits()
    one, two = (talking_head._recording({"recording": str(path)}, takes) for path in (voice, turned))   # two sides that cancel each other out are no silence
    assert len(one["blob"]) == 44 + 2 * 88200 and one["seconds"] == two["seconds"] == 2.0 and np.abs(np.frombuffer(two["blob"][44:], "<i2")).max() > 1000


def test_a_recording_that_the_service_still_measures_is_waited_for(desk, tmp_path, monkeypatch):
    voice, desk.service.measuring = tmp_path / "voice.wav", 2
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=200:sample_rate=44100", "-t", "2.5", voice)
    said = {"script": None, "voice": None, "language": None, "recording": str(voice)}
    digest = desk.call(**said)["estimate"]["digest"]
    out = desk.call(approve=digest, said=YES, **said)
    assert out["state"] == "done" and len(desk.service.films) == 1 and desk.service.measuring == 0


@pytest.mark.parametrize("args, words", [
    ({"script": None}, "a script, or a finished recording"), ({"recording": "voice.mp3"}, "a script, or a finished recording"),
    ({"script": None, "recording": "nothing.mp3"}, "leave this option out"), ({"script": None, "voice": None, "language": None, "recording": "nothing.mp3"}, "is a file that exists"),
    ({"voice": None}, "a voice that fits"), ({"voice": "robot"}, "a voice of the model"), ({"language": None}, "the language of the script"),
    ({"language": "sr"}, "no other language"), ({"language": "cnr"}, "no other language"), ({"quality": "4k"}, "one of"), ({"delivery": "slowly"}, "one of"),
    ({"script": "Dobar dan, ja sam Marko i ovo je moja radionica. Kod nas se sve radi ručno, i to se vidi."}, "Serbian, Croatian, Bosnian or Montenegrin"),
    ({"script": "Здравствуйте, меня зовут Анна"}, "letters of its language"), ({"script": "Hallo, ik ben Jan en dit is mijn winkel."}, "is Dutch"),
    ({"script": "Hallo (kurze Pause) da."}, '"(kurze Pause)"'), ({"script": "Hallo --- cut to product ---"}, "cut to product"), ({"script": "   "}, "at least one word"), ({"script": "🎉"}, "at least one word"),
    ({"script": "[lächelt] Hallo, ich bin Anna."}, '"[lächelt]"'), ({"script": "HOOK: Hallo, ich bin Anna."}, '"HOOK:"'), ({"script": "(lacht) Hallo!"}, '"(lacht)"'),
    ({"script": "text.txt"}, "with the script exists"), ({"script": "text.docx"}, "plain text"),
    ({"script": " ".join(["Holz"] * 500)}, "this script has 500 words, which can take"), ({"say": "Quiroga=Kiroga"}, "stands in the script"), ({"say": "38"}, "an equals sign"),
    ({"shape": "3:2"}, "one of"), ({"output": "film.mov"}, "MP4"),
])
def test_what_cannot_be_said_is_refused_before_any_price(desk, args, words):
    out = desk.call(**args)
    error = out["errors"][0]
    assert agent_tools.code(out) == 1 and words.casefold() in f"{error['rule']} {error['fix']}".casefold(), error
    assert error["fix"] and "nothing was paid" in out["did"] and desk.service.quotes == desk.service.uploads == []


# --- the words ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("wrote, said, silent", [
    ("Hallo 🎉👩🏽‍🍳, ich bin **Anna**!", "Hallo, ich bin Anna!", ["🎉", "👩", "🏽", "🍳", "**"]),
    ("Eins.\r\n\r\n\r\nZwei.", "Eins.\n\nZwei.", []), ("- Brot\n- Kaffee", "Brot\nKaffee", ["-"]), ("# Neu\nHeute", "Neu\nHeute", ["#"]),
    ('Sie sagt: "Komm!" (auch samstags)', 'Sie sagt: "Komm!" (auch samstags)', []), ("2*2 sind 4, my_shop", "2*2 sind 4, my_shop", []), ("−5 °C", "−5 °C", []),
    ("Unsere Preise 2026: alles neu", "Unsere Preise 2026: alles neu", []), ("Save now\u2028Call today", "Save now\nCall today", []), ("Now only .99 dollars", "Now only .99 dollars", []),
    ("Our .NET team", "Our .NET team", []), ("- 5 degrees\n> 50 people\n5 * 3", "- 5 degrees\n> 50 people\n5 * 3", []), ("50㎡、3㎏、㈱カナ", "50㎡、3㎏、㈱カナ", []),
    ("5 < 10 and 20 > 3 (we smile back)", "5 < 10 and 20 > 3 (we smile back)", []), ("one\x0btwo\x00three", "one\ntwo three", []), ("Brot → Kaffee", "Brot Kaffee", ["→"]), ("Kom\u00adma\u200b", "Komma", []),
])
def test_only_signs_without_a_sound_go_and_each_is_named(wrote, said, silent):
    assert talking_words.plain(wrote) == (said, silent)


def test_no_word_of_a_script_is_ever_lost():
    text = "Am 24.12. um 9:30 kostet er 1.299,00 € (statt 1.499 €), z. B. bei Dr. Weiß & Sohn; mehr auf www.kora-linen.com/eiche?x=1!\n„Ja\", sagt sie – und nickt."
    assert talking_words.plain(text)[0] == text


def test_the_signs_that_go_are_named_before_the_price(desk):
    ask = desk.call(script="Hallo 🎉, ich bin *Katharina*.")["next"]["ask"]
    assert "These signs have no sound, so they are not said: 🎉 *" in ask and desk.service.quotes[-1]["prompt"] == "Hallo, ich bin Katharina."


def test_a_few_words_of_another_language_are_a_warning_and_many_are_a_refusal(desk):
    few, many = (desk.call(script=script, language="en") for script in ("Ovo je za vas, to je od nas.", "Ovo je za vas i za sve koji su kod nas, a to je od nas ili od njih."))
    assert few["state"] == "estimate" and "could be Serbian, Croatian, Bosnian or Montenegrin" in " ".join(few["warnings"]), few["errors"]
    assert many["state"] == "stopped" and "is Serbian, Croatian, Bosnian or Montenegrin" in many["errors"][0]["rule"]


def test_a_label_and_a_word_from_elsewhere_are_doubted_and_not_refused(desk):
    warned = " ".join(desk.call(script="Anna: Meet Михаил!\nTom: He bakes the bread.", language="en")["warnings"])
    assert '"Anna:", "Tom:"' in warned and "because English does not have their letters: Михаил." in warned


@pytest.mark.parametrize("script, language", [("Hi! We do nails. We do hair. We do it all, and we do it well.", "en-US"), ("Na ja. Na gut. Da ist er.", "de"), ("Si te da igual, ven.", "es"),
                                              ("OpenClips AI をどうぞ", "ja"), ("안녕하세요 OpenClips 입니다", "ko"), ("Meet our chef Иван. He bakes the bread.", "en-US")])
def test_a_short_script_is_not_taken_for_another_language(desk, script, language):
    out = desk.call(script=script, language=language)
    assert out["state"] == "estimate" and not any("could be" in one or "is Polish" in one for one in out["warnings"]), out["errors"]


@pytest.mark.parametrize("script, say, sent", [
    ("Open at 9 and at 9:30, for 9.99 or 1,9.", "9=nine", "Open at nine and at 9:30, for 9.99 or 1,9."), ("5€ at 5kg", "€=euros; kg=kilos", "5 euros at 5 kilos"),
    ("From kora to kora-linen.com", "kora=KOH-rah", "From KOH-rah to kora-linen.com"), ("Kora sells Kora\nLinen", "Kora=KOH-rah; Kora Linen=Kora Linnen", "KOH-rah sells Kora Linnen"),
    ("Ann and Bob", "Ann=Bob; Bob=Rob", "Bob and Rob")])
def test_only_a_piece_that_stands_by_itself_is_said_another_way(script, say, sent):
    assert talking_words.spoken_as(script, say)[0] == sent


@pytest.mark.parametrize("say, words", [("30=thirty", "by itself"), ("Kora=[pause] Kora", '"[pause]"'), ("Kora=Kora 🎉", "holds only words"), ("Kora=Кора", "letters of the language")])
def test_how_something_is_said_is_held_to_the_same_rules_as_the_script(desk, say, words):
    out = desk.call(script="Kora is open from 9:30.", language="en", say=say)
    error = out["errors"][0]
    assert words in error["rule"] and error["field"] == "say" and error["got"] == say and desk.service.quotes == []


def test_what_a_voice_reads_in_its_own_way_is_named_before_the_price(desk):
    out = desk.call(script="Von 9:30 bis 18 Uhr, auf www.kora-linen.com, für 1.299,00 €. Seit 2009, 38 Stunden.")
    told = next(one for one in out["warnings"] if "decides by itself" in one)
    assert "how to say 9:30, www.kora-linen.com, 1.299,00 €. If" in told and "2009" not in told and "38" not in told
    assert "how to say $7.50, 8:30." in desk.call(script="The rye is $7.50 at 8:30.", language="en")["next"]["ask"]
    assert told in out["next"]["ask"]
    sure = desk.call(script="Wir öffnen um 9:30.", say="9:30=halb zehn")
    assert not any("decides by itself" in one for one in sure["warnings"]) and "In the place of 9:30 it is given halb zehn" in sure["next"]["ask"]


def test_a_name_spelled_by_ear_goes_to_the_voice_and_may_come_back_as_it_is_written(desk):
    desk.service.words = spoken("Hola, soy Mateo Quiroga y arreglo tu bicicleta.")
    out = desk.buy(script="Hola, soy Mateo Quiroga y arreglo tu bicicleta.", language="es", voice="man", say="Quiroga=Kiroga")
    assert desk.service.of(SPOKEN)[0]["prompt"] == "Hola, soy Mateo Kiroga y arreglo tu bicicleta." and "All 8 words" in out["did"]
    assert not any("Listen to how" in one for one in out["warnings"])


def test_a_script_in_another_language_than_the_voice_is_doubted(desk):
    out = desk.call(script="Hola, soy Mateo y en nuestro taller arreglamos la bicicleta que tú quieras, por poco dinero.")
    assert any("is Spanish, and the voice was told de" in one for one in out["warnings"]) and "is Spanish" in out["next"]["ask"]


def heard(script: str, transcript: str, language: str = "de") -> dict:
    return talking_words.heard(script, spoken(transcript), language)


def test_a_word_that_is_missing_wrong_or_added_is_found_with_its_second():
    script = "Ein Tisch braucht bei mir achtunddreißig Stunden und das spürt man sofort"
    assert heard(script, "Ein Tisch braucht bei mir 38 Stunden, und das spürt man sofort.")["lost"] == 0
    lost = heard(script, "Ein Tisch braucht bei mir Stunden und das spürt man sofort")
    assert [one["script"] for one in lost["missing"]] == ["achtunddreißig"] and "lacks \"achtunddreißig\" near 0:01" in talking_words.told(lost)[1][0]
    other = heard(script, "Ein Tisch kostet bei mir 38 Stunden und das spürt man sofort")
    assert other["other"][0] == {"script": "braucht", "heard": "kostet", "at": "0:00"} and "something else at 0:00" in talking_words.told(other)[1][0]
    more = heard(script, "Ein Tisch braucht bei mir 38 Stunden Pause und das spürt man sofort")
    assert more["added"][0]["heard"] == "Pause" and "does not have" in talking_words.told(more)[1][0]
    name = heard("Wir sind Pulseboard", "Wir sind Pulsboard")
    assert name["close"] and talking_words.told(name)[0] == \
        "2 of the 3 words of the script came back word for word in a transcript of the voice, and the other one in another spelling."


def test_the_words_that_a_voice_adds_to_a_number_are_no_fault():
    """The voice said "9:30 Uhr" and "1299 Euro" in the trial of 25 December 2026, and the address in five pieces."""
    found = heard("Wir öffnen um 9:30. Der Tisch kostet 1.299 €, 20 % weniger. Mehr auf www.kora-linen.com.",
                  "Wir öffnen um 9:30 Uhr. Der Tisch kostet 1299 Euro. 20 % weniger. Mehr auf www. Kora -Linen. com.")
    said, warnings = talking_words.told(found)
    assert found["added"] == found["missing"] == found["other"] == found["close"] == warnings == [] and said.startswith("All 13 words")   # a "€" alone is no word


NEARLY = [("en", "This is not OK today", "This is okay today", "not"), ("de", "Der Kuchen enthält kein Ei", "Der Kuchen enthält ein Ei", "kein"),
          ("en", "The table costs 1,299 dollars", "The table costs 1,199 dollars", "1,299"), ("en", "You can't lose here", "You can lose here", "can't"),
          ("en", "I work at NASA with Dr. Fox and her team", "I work at home", "NASA with Dr. Fox and her team"), ("en", "Our shop is not open before 9:30", "Our shop is open from 8", "not"),
          ("de", "Wir liefern nicht nach Köln und z. B. Bonn", "Wir liefern gern überall hin", "nicht nach Köln und z. B. Bonn"), ("en", "It costs 1.50 today", "It costs 150 today", "1.50"),
          ("en", "Call 030 1234567 today", "Call 030 123 45 87 today", "1234567"), ("en", "Call us at 9:30, never later", "Call us at 9:30 or later", "never"), ("en", "We open at 9:30 today", "We open at noon today", "9:30"),
          ("de", "Wir haben keinen Ruhetag", "Wir haben einen Ruhetag", "keinen")]


@pytest.mark.parametrize("language, script, transcript, lost", NEARLY)
def test_a_word_beside_a_number_a_name_or_an_address_is_no_less_lost(language, script, transcript, lost):
    """Each of these was called "All words came back" or passed as a spelling, in the review of 25 December 2026."""
    found = heard(script, transcript, language)
    said, warnings = talking_words.told(found)
    assert not said.startswith("All") and lost in [one["script"].rstrip(",") for one in found["missing"] + found["other"]] and lost in " ".join(warnings), (said, warnings)


@pytest.mark.parametrize("language, script, transcript", [
    ("en", "I'm Kate and we're here", "I am Kate and we are here"), ("en", "Save 20% & more", "Save 20 percent and more"), ("en", "Call 030 1234567 today", "Call 030 123 45 67 today"),
    ("de", "Er kostet 1.499,50 € im Laden", "Er kostet 1499 Euro 50 im Laden"), ("de", "Wir haben zehn Tische", "Wir haben 10 Tische"), ("en", "It isn't cheap", "It is not cheap"),
    ("en", "Call 1234567", "Call 1 2 3 4 5 6 7"), ("es", "El 24/12 abrimos a las 9:30", "El 24 del 12 abrimos a las 9:30 horas")])
def test_the_same_words_in_other_signs_are_proven(language, script, transcript):
    said, warnings = talking_words.told(heard(script, transcript, language))
    assert said.startswith("All") and warnings == [], (said, warnings)


@pytest.mark.parametrize("language, script, transcript, close", [
    ("en", "It takes one hundred and twenty hours", "It takes 120 hours", "one hundred and twenty"), ("it", "Costa trentotto euro", "Costa 38 euro", "trentotto"),
    ("de", "Das ist schön", "Das ist schon", "schön"), ("es", "Tel. en la Av. Colón", "Teléfono en la avenida Colón", "Tel."), ("en", "Ask Dr. Fox", "Ask Doctor Fox", "Dr.")])
def test_what_a_machine_cannot_tell_is_left_to_the_ear(language, script, transcript, close):
    said, warnings = talking_words.told(heard(script, transcript, language))
    assert "in another spelling" in said and "All" not in said and warnings[0].startswith("The transcript spells these in another way") and close in warnings[0]


def test_a_language_without_spaces_is_compared_by_its_signs():
    same = talking_words.heard("こんにちは、パン屋です。", [{"word": c, "start": 0.1 * n, "end": 0.1 * n + 0.1} for n, c in enumerate("こんにちはパン屋です")], "ja")
    assert talking_words.told(same, True) == ("All 10 signs of the script came back in a transcript of the voice, in their order.", [])
    script = "パン屋です。土曜日は休みです。お待ちしています。"
    said, warnings = talking_words.told(talking_words.heard(script, [{"word": script.replace("土曜日は休みです。", ""), "start": 1, "end": 2}], "ja"), True)
    assert said.startswith("13 of the 21 signs") and 'lacks "土曜日は休みです"' in warnings[0]
    assert "let somebody who reads the language" in talking_words.told(talking_words.heard(script, [{"word": script.replace("土", "日", 1), "start": 1, "end": 2}], "ja"), True)[1][0]


@pytest.mark.parametrize("word, seconds", [("kora-linen", 40), ("www.kora-linen.com", 80), ("a&b", 40), ("5kg", 40), ("B2B", 60), ("it's", 20), ("z.B.", 40), ("20 %", 40), ("हूँ", 20), ("No.5", 40)])
def test_joined_words_are_counted_as_the_service_counted_them(word, seconds):
    assert openclips_api.script_seconds(data.model("p-video-2-pro-avatar")["takes"]["script"]["per_second"], " ".join([word] * 50)) == seconds


@pytest.mark.parametrize("language, script, took", [
    ("en", "I fix what the big shops send away. Bring it in, and I'll have a look at it.", 4.24), ("en", "Every bowl here is thrown by hand. Come in and pick yours.", 4.32),
    ("de", "Guten Morgen, ich bin Meryem. Unser Sauerteig ruht zwei Tage, und das schmeckt man.", 5.94)])
def test_the_range_of_seconds_holds_every_film_that_was_paid_for(language, script, took):
    words = talking_head._words({"script": script, "voice": "man", "language": language}, limits())
    assert words["quickest"] <= took <= words["slowest"] and words["slowest"] - words["quickest"] <= 1.2 * took, (words["quickest"], words["slowest"])


@pytest.mark.parametrize("script, seconds", [(" ".join(["word"] * 10), 4), (" ".join(["letters"] * 50), 24), (" ".join(["1299"] * 50), 80), (" ".join(["🎉"] * 50), 1),
                                             ("こんにちは、私は東京でパン屋をしています。毎朝五時に起きます。" * 5, 28), ("안녕하세요 저는 서울에서 빵집을 하고 있습니다 " * 5, 20)])
def test_the_seconds_are_counted_as_the_service_counted_them(script, seconds):
    """Each of these was asked of the live service on 25 December 2026, with a free preview."""
    assert openclips_api.script_seconds(data.model("p-video-2-pro-avatar")["takes"]["script"]["per_second"], script) == seconds


@pytest.mark.parametrize("seconds, size, credits", [(28, "768p", 229), (12, "768p", 98), (120, "768p", 978), (180, "768p", 1467), (28, "1080p", 343), (5, "1080p", 62), (32, "768p", 261), (32, "1080p", 391)])
def test_the_rates_of_the_record_give_the_live_prices(seconds, size, credits):
    record = data.model("p-video-2-pro-avatar")
    assert openclips_api.cost(record, {"params": {"resolution": size}, "billable_seconds": seconds, "prompt": ""})["credits"] == credits


def test_the_skill_names_every_voice_and_language_of_the_record():
    tool, takes = __import__("yaml").safe_load(FILE.read_text(encoding="utf-8")), limits()["steps"]["voice"]
    says = {option["name"]: option for option in tool["options"]}
    assert all(kind in says["voice"]["what"] for kind in takes["voices"]) and set(takes["languages"]) <= set(__import__("re").findall(r"\b[a-z]{2}\b", says["language"]["what"]))
    assert set(takes["voices"].values()) <= set(takes["voice_names"]) and set(says["delivery"]["allowed"]) == set(talking_head.TONES) and set(says["quality"]["allowed"]) == set(talking_head.SHORT) == set(talking_head.RATES)
    assert set(talking_head.TONES.values()) <= openclips_api.VOICEOVER_TONES


# --- the photo ------------------------------------------------------------------------------------------------

def taken(picture: np.ndarray | bytes, **options) -> dict:
    blob = picture if isinstance(picture, bytes) else encoded(picture)
    return talking_head.take(blob, {"script": SCRIPT, **VOICE, **LOOK} | options, limits())


def on_ground(maker: np.ndarray, scale: float, size: tuple[int, int], *at: tuple[int, int]) -> np.ndarray:
    """She stands on a plain ground, small or more than once."""
    ground, small = np.full((size[1], size[0], 3), (150, 160, 165), np.uint8), cv2.resize(maker, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    for x, y in at:
        ground[y:y + small.shape[0], x:x + small.shape[1]] = small
    return ground


def test_a_photo_that_cannot_speak_is_refused_with_what_to_do(maker):
    high, wide = maker.shape[:2]
    clear = np.dstack([maker, np.full((high, wide), 255, np.uint8)])
    clear[:, :60, 3] = 0
    big = cv2.resize(maker, None, fx=3, fy=3)
    x, y, w, h = (int(v) for v in talking_head._faces(maker)[0]["box"])
    for picture, words in ((np.full((600, 480, 3), 120, np.uint8), "no face can be seen"), (np.hstack([maker, maker]), "2 faces of about the same size"),
                           (cv2.rotate(maker, cv2.ROTATE_90_CLOCKWISE), "lies on its side"), (cv2.rotate(maker, cv2.ROTATE_180), "stands on its head"),
                           (maker[:, x + w // 3:], "cut off at its edge"), (maker[:y + int(0.7 * h)], "cut off at its edge"), (maker[y + h // 5:], "cut off at its edge"),
                           (cv2.resize(maker, None, fx=0.3, fy=0.3), "large enough to speak"), (on_ground(big, 0.2, (2000, 3000), (800, 600)), "large enough to speak"),
                           (clear, "transparent parts"), (b"\x00\x00\x00\x18ftypmp42" + b"\0" * 40, "takes a photo"), (b"GIF89a" + b"\0" * 40, "opened as a picture")):
        with pytest.raises(given.Unusable) as no:
            taken(picture)
        assert words in no.value.rule and no.value.fix, (words, no.value.rule)


def test_a_small_face_gets_the_cut_that_would_work(maker):
    far = on_ground(cv2.resize(maker, None, fx=3, fy=3), 0.2, (2000, 3000), (800, 600))
    with pytest.raises(given.Unusable) as no:
        taken(far)
    wide, high, left, top = (int(n) for n in __import__("re").search(r"(\d+) x (\d+) pixels that start (\d+) from the left and (\d+) from the top", no.value.fix).groups())
    assert taken(far[top:top + high, left:left + wide])["short"]


def test_a_face_from_the_side_is_told_by_where_its_nose_stands(maker, monkeypatch):
    one = talking_head._faces(maker)[0]
    marks = one["marks"].copy()
    marks[2, 0] += 0.8 * (marks[1, 0] - marks[0, 0])
    monkeypatch.setattr(talking_head, "_faces", lambda *_: [{**one, "marks": marks}])
    with pytest.raises(given.Unusable, match="seen from the side"):
        taken(maker)


@pytest.mark.parametrize("shape, ratio", [("own", 0.8), ("9:16", 9 / 16), ("1:1", 1.0), ("4:5", 0.8), ("16:9", None)])
def test_a_shape_is_cut_around_the_whole_head_and_never_squeezed(maker, shape, ratio):
    before = talking_head._faces(maker)[0]["box"]
    if ratio is None:   # the head is higher than the cut would be
        with pytest.raises(given.Unusable, match="whole head"):
            taken(maker, shape=shape)
        return
    cut = given.opened(taken(maker, shape=shape)["blob"])
    after = talking_head._faces(cut)[0]["box"]
    assert cut.shape[1] / cut.shape[0] == pytest.approx(ratio, abs=0.005) and after[2:] == pytest.approx(before[2:], rel=0.08)
    assert after[0] > 0.1 * after[2] and after[1] > 0.1 * after[3]


def test_a_very_wide_or_tall_photo_gets_the_nearest_shape_that_apps_show(maker):
    wide = given.opened(taken(on_ground(maker, 1, (2000, 600), (900, 0)))["blob"])
    tall = given.opened(taken(on_ground(maker, 1, (480, 1500), (0, 400)))["blob"])
    assert wide.shape[1] / wide.shape[0] == pytest.approx(16 / 9, abs=0.01) and tall.shape[1] / tall.shape[0] == pytest.approx(9 / 16, abs=0.01)
    assert "without" in taken(on_ground(maker, 1, (2000, 600), (900, 0)))["short"]["makes"]


def test_a_phone_photo_that_was_held_sideways_and_a_heavy_one_leave_upright_and_small(maker):
    import io

    from PIL import Image
    exif, out = Image.Exif(), io.BytesIO()
    exif[0x0112] = 6
    Image.fromarray(cv2.cvtColor(cv2.rotate(maker, cv2.ROTATE_90_COUNTERCLOCKWISE), cv2.COLOR_BGR2RGB)).save(out, "JPEG", exif=exif, quality=95)
    assert given.opened(taken(out.getvalue())["blob"]).shape == maker.shape
    most = limits()["pictures"]
    noise = np.random.default_rng(1).integers(-14, 14, (3600, 2880, 3))
    heavy = taken(np.clip(cv2.resize(maker, (2880, 3600)).astype(int) + noise, 0, 255).astype(np.uint8))
    assert max(given.opened(heavy["blob"]).shape) == most["side"] and len(heavy["blob"]) <= most["bytes"] and list(heavy["files"])[0] == f"photo.{heavy['ending']}"


# --- the film ---------------------------------------------------------------------------------------------------

def finished(film: bytes, maker: np.ndarray, words: str | None = None) -> dict:
    heard_ = json.dumps({"words": spoken(words or SCRIPT)}).encode()
    return talking_head.finish(encoded(maker), {"film": film, "heard": heard_}, {"script": SCRIPT, **VOICE, **LOOK}, "mp4")


def seen(blob: bytes, folder: Path, name: str = "out.mp4") -> tuple[Path, list[np.ndarray]]:
    path = folder / name
    path.write_bytes(blob)
    reader, out = cv2.VideoCapture(str(path)), []
    while (got := reader.read())[0]:
        out.append(got[1])
    return path, out


def test_the_skin_gets_the_photos_colour_again_and_the_light_stays(film, maker, tmp_path):
    out = finished(film, maker)
    _, before = seen(film, tmp_path, "film.mp4")
    path, after = seen(out["blob"], tmp_path)
    photo = cv2.resize(maker, (384, 480), interpolation=cv2.INTER_AREA)
    x, y, w, h = (int(v) for v in talking_head._faces(photo)[0]["box"])
    brow = np.s_[y + h // 8:y + h // 4, x + w // 3:x + 2 * w // 3]
    gone = len(before) - len(after)   # frames without a word at the start

    def tone(picture):
        return talking_head._yuv(picture[brow]).mean(axis=(0, 1)) * 255
    off, left = [], []
    for n in range(0, len(after), 6):
        off.append(tone(before[n + gone]) - tone(photo))
        left.append(tone(after[n]) - tone(photo))
    assert np.abs(np.mean(off, axis=0)[1:]).max() > 5 > 2.5 > np.abs(np.mean(left, axis=0)[1:]).max()
    assert np.abs(np.mean(off, axis=0)[0] - np.mean(left, axis=0)[0]) < 1.5 and np.std(left, axis=0)[1:].max() < 0.8   # the light stays, and nothing flickers
    told = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,pix_fmt,color_space,sample_rate", "-of", "csv", str(path)], capture_output=True, text=True).stdout
    assert "h264,yuv420p,bt709" in told and "aac,48000" in told and out["blob"].index(b"moov") < out["blob"].index(b"mdat")


def test_long_silence_at_the_ends_goes_and_no_frame_between_them(maker, tmp_path):
    (tmp_path / "a").mkdir()
    slow = filmed(tmp_path / "a", maker, frames=144, sound="1.5,3.5")
    out = finished(slow, maker)
    path, after = seen(out["blob"], tmp_path)
    facts = given.measured(path)
    assert 0.05 <= out["measured"]["speech_from"] <= 0.55 and facts["seconds"] - out["measured"]["speech_to"] <= 0.75
    assert facts["steady"] and facts["fps"] == 24 and len(after) == out["measured"]["frames"]
    begins = talking_head._speech(talking_head._level(path))[0]   # the sound went back by as much as the picture did
    assert begins == pytest.approx(out["measured"]["speech_from"], abs=0.05)


def test_the_film_has_the_very_size_that_an_app_shows(maker, tmp_path):
    """The model gave 1088 x 1904 pixels for an upright photo. What is a few pixels off is cut and never squeezed."""
    assert talking_head._size(1296, 2304, "1080p") == (1080, 1920, True) and talking_head._size(1856, 2304, "1080p") == (1080, 1350, True)
    assert talking_head._size(3000, 4000, "1080p") == (1080, 1440, False) and talking_head._size(1000, 1000, "draft") == (768, 768, True)
    tall = np.dstack([cv2.resize(maker[:, 70:408], (1296, 2304))[..., n] for n in range(3)])
    path = tmp_path / "tall.mp4"
    cv2.imwrite(str(tmp_path / "one.png"), talking_head._middle(tall, 1088, 1904))
    ffmpeg("-loop", "1", "-i", tmp_path / "one.png", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=32000", "-t", "1", "-r", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", path)
    out = talking_head.finish(encoded(tall), {"film": path.read_bytes()}, {"script": SCRIPT, **VOICE, **LOOK, "shape": "9:16"}, "mp4")
    before, after = talking_head._faces(tall)[0]["box"], talking_head._faces(cv2.imdecode(np.frombuffer(out["beside"]["jpg"], np.uint8), 1))[0]["box"]
    assert (out["measured"]["width"], out["measured"]["height"]) == (1080, 1920) and before[2] / before[3] == pytest.approx(after[2] / after[3], rel=0.04)
    assert any("nobody has checked" in one for one in out["warnings"])


@pytest.mark.parametrize("how, words", [({"talks": False}, "hardly moves"), ({"sound": "0.4,9"}, "very end"), ({"other": True}, "less like the one in the photo")])
def test_what_looks_wrong_is_said_with_the_film(maker, tmp_path, how, words):
    (tmp_path / "b").mkdir()
    if how.get("other"):
        stranger = cv2.flip(cv2.resize(maker, (384, 480), interpolation=cv2.INTER_AREA), 1)
        eyes = talking_head._faces(stranger)[0]["marks"]
        for eye in eyes[:2]:
            cv2.circle(stranger, tuple(int(v) for v in eye), 22, (235, 235, 235), -1)
            cv2.circle(stranger, tuple(int(v) for v in eye), 7, (20, 20, 20), -1)
        cv2.rectangle(stranger, (120, 120), (300, 165), (20, 20, 25), -1)
        how = {"other": stranger}
    out = finished(filmed(tmp_path / "b", maker, **how), maker)
    assert any(words in one for one in out["warnings"]), out["warnings"]


def test_a_film_without_a_voice_is_no_success_and_a_missing_word_is_said(maker, film, tmp_path):
    (tmp_path / "c").mkdir()
    with pytest.raises(given.Unusable, match="nobody speaks"):
        finished(filmed(tmp_path / "c", maker, frames=30, sound="8,9"), maker)
    mute = tmp_path / "mute.mp4"
    (tmp_path / "film.mp4").write_bytes(film)
    ffmpeg("-i", tmp_path / "film.mp4", "-an", "-c", "copy", mute)
    with pytest.raises(given.Unusable, match="no sound"):
        finished(mute.read_bytes(), maker)
    out = finished(film, maker, "Hallo, ich bin Katharina. Ein Tisch 38 Stunden.")
    assert out["warnings"][0].startswith('The transcript lacks "braucht"') and "8 of the 9 words" in " ".join(out["said"])


def test_a_photo_that_is_small_or_out_of_focus_is_doubted_before_the_price(maker):
    small, sharp = cv2.resize(maker, (204, 255), interpolation=cv2.INTER_AREA), cv2.resize(maker, (960, 1200), interpolation=cv2.INTER_CUBIC)
    assert "only 204 x 255 pixels, so the face comes out soft" in taken(small)["warnings"][0]
    assert "out of focus" in " ".join(taken(cv2.GaussianBlur(sharp, (0, 0), 12))["warnings"]) and all("is flat" in one for one in taken(sharp)["warnings"])


def test_a_small_face_and_a_face_behind_are_said_where_the_film_shows_them(maker):
    large = cv2.resize(maker, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    far = on_ground(large, 0.35, (1600, 1600), (500, 300))
    assert any("its lips are small" in one for one in taken(far)["warnings"]) and not any("its lips are small" in one for one in taken(large)["warnings"])
    two = on_ground(large, 0.8, (3000, 1500), (100, 0))
    two[300:900, 2300:2780] = cv2.resize(cv2.flip(maker, 1), (480, 600))
    assert any("other faces" in one for one in taken(two)["warnings"]) and not any("other faces" in one for one in taken(two, shape="9:16")["warnings"])


def test_the_transcript_is_priced_at_the_longest_that_the_film_can_be(maker):
    ready = taken(maker, script=" ".join(["Holz"] * 100))
    assert ready["facts"]["words"]["seconds"] == 40 and all(talking_head.request(step, ready, LOOK)["seconds"] == ready["facts"]["words"]["slowest"] == 41 for step in ("heard", "film"))


def test_the_longest_film_of_the_data_file_is_the_one_of_the_model():
    takes, tool = limits(), __import__("yaml").safe_load(FILE.read_text(encoding="utf-8"))
    assert tool["limits"]["longest"]["seconds"] == takes["steps"]["voice"]["script"]["longest_seconds"] == takes["audio"]["max_seconds"] == data.model("openclips-avatar-6")["makes"]["max_seconds"]


def test_a_film_begins_awake_and_its_cover_is_the_frame_most_like_the_photo(maker, tmp_path):
    out = finished(filmed(tmp_path, maker, asleep=5), maker)
    path, frames = seen(out["blob"], tmp_path)
    large = talking_head._laid(cv2.resize(maker, (384, 480), interpolation=cv2.INTER_AREA), talking_head._faces(cv2.resize(maker, (384, 480), interpolation=cv2.INTER_AREA))[0]["marks"], 3)
    assert len(frames) <= 67 and talking_head._awake(talking_head._laid(frames[0], talking_head._faces(frames[0])[0]["marks"], 3), large) > 0.8
    cover = cv2.imdecode(np.frombuffer(out["beside"]["jpg"], np.uint8), 1)
    near = talking_head._laid(cover, talking_head._faces(cover)[0]["marks"], 3)
    assert talking_head._shut(near, large) > 0.9 and talking_head._awake(near, large) > 0.8
    open_ = near.copy()   # a mouth that is open is told apart also when it is not quite in its place
    cv2.ellipse(open_, (244, 388), (45, 20), 0, 0, 360, (30, 25, 60), -1)
    assert talking_head._shut(open_, large) < 0.8 and talking_head._shut(np.roll(near, 9, axis=0), large) > 0.9
    lasts = [float(one) for one in subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.split()]
    assert lasts[0] == pytest.approx(lasts[1], abs=0.05)   # the sound is as long as the picture


def test_a_recording_keeps_its_silence_and_the_wait_before_a_word_is_not_held_in_memory(maker, tmp_path, monkeypatch):
    slow, held, real = filmed(tmp_path, maker, frames=240, sound="6,8"), [], talking_head._looks
    monkeypatch.setattr(talking_head, "_looks", lambda film, wanted: held.append(len(wanted)) or real(film, wanted))
    out = talking_head.finish(encoded(maker), {"film": slow}, {"recording": "voice.wav", **LOOK}, "mp4")
    assert out["measured"]["frames"] == 240 and out["measured"]["speech_from"] == pytest.approx(6, abs=0.1) and not any("pause" in one for one in out["warnings"])
    cut = finished(slow, maker)
    assert cut["measured"]["speech_from"] <= 0.55 and max(held) < 80


def test_a_skin_that_came_back_cooler_is_not_called_warmer_and_another_picture_is_not_mended(maker, tmp_path):
    (tmp_path / "cool").mkdir()
    (tmp_path / "gray").mkdir()
    cool = finished(filmed(tmp_path / "cool", maker, warmer=(10, 0, -10)), maker)
    assert any("another tone" in one for one in cool["said"]) and "warmer" not in " ".join(cool["said"])
    gray = cv2.cvtColor(cv2.cvtColor(maker, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    out = finished(filmed(tmp_path / "gray", maker), gray)
    assert "other colors than the photo" in out["warnings"][0] and not any("tone" in one for one in out["said"])


def test_a_pause_a_film_without_a_face_and_another_shape_are_said(maker, tmp_path):
    for name in ("pause", "empty", "shape"):
        (tmp_path / name).mkdir()
    out = finished(filmed(tmp_path / "pause", maker, frames=120, sound="0.4,1;3.6,4.6"), maker)
    assert any("pause of 2." in one for one in out["warnings"]), out["warnings"]
    out = finished(filmed(tmp_path / "empty", maker, other=np.full((480, 384, 3), 90, np.uint8)), maker)
    assert any("no face can be seen" in one for one in out["warnings"]), out["warnings"]
    out = finished(filmed(tmp_path / "shape", maker), maker[60:540])
    assert any("another shape" in one for one in out["warnings"]), out["warnings"]


ALL_LETTERS = {
    "de": "Zwölf Boxkämpfer jagen Viktor quer über den großen Sylter Deich. Weiß, schließen, LINDENSTRAẞE, ÄÖÜ.", "en-US": "The quick brown fox jumps over the lazy dog, in a naïve café façade.",
    "en-GB": "Pack my box with five dozen liquor jugs, Zoë.", "fr": "Portez ce vieux whisky au juge blond qui fume. Dès Noël, où un zéphyr haï me vêt de glaçons, l'île exiguë, l'œuvre, là, bœuf, dû, ÇA.",
    "es": "El pingüino Wenceslao hizo kilómetros bajo exhaustiva lluvia y frío, añoraba a su querido cachorro. ÁÉÍÓÚ, la 1.ª y el n.º 2.",
    "it": "Quel vituperabile xenofobo zelante assaggia il whisky ed esclama: alleluja! Perché, città, lunedì, però, più, È, la 1ª.",
    "pt-BR": "Luís argüia à Júlia que brações, fé, chá, óxido, pôr, zângão eram palavras do português. AVÔ, CORAÇÃO, ÍNDIO, 1.ª."}


@pytest.mark.parametrize("language", ALL_LETTERS)
def test_a_text_with_all_letters_of_its_language_is_not_called_strange(language):
    assert talking_words.strange(ALL_LETTERS[language], language) == [] == talking_words.strange(ALL_LETTERS[language].upper(), language)


@pytest.mark.parametrize("language, script, transcript, proven", [
    ("de", "Wir öffnen um 8:30 Uhr und schließen um 18 Uhr", "Wir öffnen um 8:30 und schließen um 18 Uhr", True), ("de", "Wir schließen um 18 Uhr", "Wir schließen um 18:00", True),
    ("de", "Es kostet 49 Euro", "Es kostet €49", True), ("en", "It is 20 percent off", "It is 20% off", True), ("de", "Wir schließen um 18 Uhr", "Wir schließen um 18", False),
    ("en", "We open at 9 am today", "We open at 9:00 today", False), ("de", "Es kostet 49 Euro", "Es kostet 49", False), ("de", "Die Uhr kostet 49 Euro", "Die kostet 49 Euro", False)])
def test_a_unit_beside_a_number_counts_when_the_transcript_shows_it(language, script, transcript, proven):
    """A transcript of 25 December 2026 wrote "um 8:30 und" for "um 8:30 Uhr und", and the word was said."""
    said, warnings = talking_words.told(heard(script, transcript, language))
    assert said.startswith("All") == proven and bool(warnings) != proven, (said, warnings)


def lettered(maker: np.ndarray, words: str) -> np.ndarray:
    """She stands beside a sign."""
    ground = cv2.resize(maker, (1200, 1500), interpolation=cv2.INTER_CUBIC)
    cv2.rectangle(ground, (640, 1290), (1180, 1400), (235, 235, 230), -1)
    cv2.putText(ground, words, (660, 1365), cv2.FONT_HERSHEY_DUPLEX, 1.9, (30, 30, 30), 3, cv2.LINE_AA)
    return ground


def test_writing_in_the_photo_is_named_before_the_price_and_when_it_changes(maker, tmp_path):
    sign, other = lettered(maker, "OCT 14 1969 BREAD"), lettered(maker, "OCT 74 1989 BREAD")
    ready = taken(sign)
    assert any("has writing at the lower right" in one for one in ready["warnings"]) and ready["knows"]["writing"] and not any("writing" in one for one in taken(maker)["warnings"])
    options = {"script": SCRIPT, **VOICE, **LOOK, "writing": ready["knows"]["writing"]}
    told = {}
    for name, later in (("same", sign), ("changed", other)):
        (tmp_path / name).mkdir()
        reel = [cv2.resize(sign if n < 40 else later, (640, 800), interpolation=cv2.INTER_AREA) for n in range(72)]
        for n, frame in enumerate(reel):
            cv2.imwrite(str(tmp_path / name / f"{n:03d}.png"), frame)
        ffmpeg("-framerate", "24", "-i", tmp_path / name / "%03d.png", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=32000", "-t", "3", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p",
               "-c:a", "aac", tmp_path / f"{name}.mp4")
        told[name] = " ".join(talking_head.finish(encoded(sign), {"film": (tmp_path / f"{name}.mp4").read_bytes()}, options, "mp4")["warnings"])
    assert "no longer the same from about 0:01 on" in told["changed"] and "no longer the same" not in told["same"] and "Look there before you publish" in told["same"]


def test_the_question_says_when_a_film_is_longer_or_softer_than_what_was_tried(desk):
    ask = desk.call(script=" ".join(["Holz"] * 90), quality="draft")["next"]["ask"]
    assert f"Nobody has run this command yet for a draft or for a film of more than {talking_head.TRIED_S} seconds." in ask and "as a draft" in ask and len(ask.split()) <= 215


def test_what_was_never_run_is_said_before_the_yes_and_only_where_it_applies(desk, tmp_path):
    never = "Nobody has run this command yet"
    assert never not in desk.call()["next"]["ask"]
    assert f"{never} in 2k. So look at the film" in desk.call(quality="2k")["next"]["ask"]
    track = tmp_path / "mine.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100,volume=0.4", "-t", "14", track)
    ask = desk.call(script=None, voice=None, language=None, recording=str(track), quality="2k")["next"]["ask"]
    assert f"{never} with a person's own recording, in 2k or for a film of more than 10 seconds." in ask


def test_the_page_never_speaks_of_an_answer():
    limits = __import__("yaml").safe_load(FILE.read_text(encoding="utf-8"))["limits"]
    assert not any("the answer" in one.casefold() for one in limits["said"]) and "Watch the film to the end" in limits["with_price"]


def test_the_longest_usual_question_is_read_in_one_go(desk):
    """A price in the script, writing in the photo and the smaller size, all at once."""
    (desk.home / "sign.png").write_bytes(encoded(lettered(cv2.imread(str(PHOTO)), "OCT 14 1969 BREAD")))
    ask = desk.call(input=str(desk.home / "sign.png"), script="Good morning. The rye is $7.50, and it is gone by ten.", language="en", quality="draft")["next"]["ask"]
    assert "$7.50" in ask and "This photo has writing at the lower right" in ask and "as a draft" in ask and len(ask.split()) <= 215, (len(ask.split()), ask)


@pytest.mark.parametrize("speaks", [0.3, 0.9, 1.25])
def test_a_short_voice_is_never_billed_as_a_second_more(tmp_path, speaks):
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100,volume=0.4", "-t", str(speaks), tmp_path / "short.wav")
    assert talking_head._lasts(talking_head.ready("voice", (tmp_path / "short.wav").read_bytes(), {})) == talking_head.SHORTEST
