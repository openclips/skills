"""`change-anything-in-a-video` (ADR-0017): one sentence, one paid request, and the same clip back with its own frames, rate,
length and sound. The service here is a fake that does what the real one does: it takes some frames that lie evenly over the
clip and changes a colour in them."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import change_clip, given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import corekit
from tests.corekit import ROOT

SLUG = "change-anything-in-a-video"
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(
    not any((ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file() for folder in ("packs", "drafts")), reason=f"{SLUG} is not in this repository")]
YES = "yes, change it (yes, do it)"
H264 = ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")
SIZE = (320, 180)


def run(*words, **more) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, capture_output=True, **({"stdin": subprocess.DEVNULL} | more)).stdout


def scene(shot: int, n: int) -> np.ndarray:
    """One frame of a shot: a ground with fine marks that glides slowly, and a grey box in the middle that the wish is about."""
    marks = np.random.default_rng(shot).integers(40, 200, (60, 120, 3), np.uint8)
    wide = cv2.resize(marks, (960, 480), interpolation=cv2.INTER_CUBIC)
    way = np.float32([[1, 0, -40 - 1.5 * n], [0, 1, -30 - 0.5 * n]])
    frame = cv2.warpAffine(wide, way, SIZE, flags=cv2.INTER_CUBIC)
    cv2.rectangle(frame, (130, 60), (190, 120), (110, 110, 110), -1)
    return frame


def write(path: Path, frames, fps="24", *more, sound=True) -> Path:
    frames = list(frames)
    high, wide = frames[0].shape[:2]
    tone = ("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000,tremolo=f=3:d=0.9") if sound else ()
    run("-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{wide}x{high}", "-r", fps, "-i", "-", *tone, *(("-shortest",) if sound else ()), *H264, "-crf", "12", *more, path,
        input=b"".join(frame.tobytes() for frame in frames), stdin=None)
    return path


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("films")
    cut = [scene(1, n) for n in range(50)] + [scene(2, n) for n in range(70)]   # a cut at frame 50
    out = {"cut": write(folder / "cut.mp4", cut), "mute": write(folder / "mute.mp4", cut[:100], sound=False),
           "base": write(folder / "base.mp4", cut, "30000/1001", "-video_track_timescale", "90000"),
           "fast": write(folder / "fast.mp4", [scene(1, n) for n in range(260)], "60")}
    run("-ss", "0.6", "-i", write(folder / "long.mp4", cut + [scene(3, n) for n in range(20)], "24", "-g", "48"), "-c", "copy", out.setdefault("trimmed", folder / "trimmed.mp4"))
    run("-i", out["fast"], "-vf", "select='lt(n,120)+not(mod(n,4))',setpts=PTS", "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "copy",
        out.setdefault("uneven", folder / "uneven.mp4"))
    run("-itsoffset", "0.5", "-i", out["mute"], "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000", "-t", "4.6", "-map", "0:v", "-map", "1:a", *H264, out.setdefault("late", folder / "late.mp4"))
    run("-i", out["cut"], "-t", "2", "-c:v", "libx264", "-c:a", "copy", out.setdefault("short", folder / "short.mp4"))
    run("-f", "lavfi", "-i", "testsrc2=size=64x36:rate=5", "-t", "31", *H264, out.setdefault("long", folder / "toolong.mp4"))
    run("-i", out["mute"], *H264, "-bsf:v", "h264_metadata=transfer_characteristics=18", out.setdefault("hdr", folder / "hdr.mp4"))
    return out


def frames_of(path: Path, matrix="bt709") -> list[np.ndarray]:
    seen = given.measured(path)
    raw = run("-i", path, "-map", "0:V:0", "-vf", f"scale={seen['width']}:{seen['height']}:in_color_matrix={matrix}", "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-")
    return list(np.frombuffer(raw, np.uint8).reshape(-1, seen["height"], seen["width"], 3))


def heard(path: Path) -> np.ndarray:
    return np.frombuffer(run("-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"), np.int16).astype(float)


def red(frame: np.ndarray) -> np.ndarray:
    frame = frame.copy()
    high, wide = frame.shape[:2]
    frame[high // 3 + 2:high * 2 // 3 - 1, wide * 13 // 32 + 2:wide * 19 // 32 - 1] = (30, 30, 190)
    return frame


class Service:
    """The hosted service for the model. `many` says how many frames come back for `n`, and `picks` which ones."""

    def __init__(self, folder: Path):
        self.folder, self.paid, self.quotes, self.uploads, self.keys = folder, [], [], [], []
        self.price, self.fails = None, False
        self.many, self.picks = (lambda n: (n - 1) // 8 * 8 + 1), (lambda n, m: [math.floor(i * (n - 1) / (m - 1) + 0.5) for i in range(m)])

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/registry_proxy/preview_cost/"):
            self.quotes.append(body)
            return self._say({"tokenCost": self.price, "currentBalance": 9000, "sufficient": True, "upTo": False})
        if url.endswith("/registry_proxy/"):
            self.paid.append(body)
            self.keys.append(headers["Idempotency-Key"])
            return self._say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/in.mp4", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if "/generated_creatives/" in url:
            return self._say({"actionStatus": "failed", "error": "it looked wrong"} if self.fails else {"actionStatus": "success", "videoUrl": "https://cdn.example.com/out"})
        if url == "https://cdn.example.com/out":
            sent, made = self.folder / "sent.mp4", self.folder / "made.mp4"
            sent.write_bytes(self.uploads[-1])
            old = frames_of(sent)
            write(made, [red(old[p]) for p in self.picks(len(old), self.many(len(old)))], sound=False)
            return 200, {}, made.read_bytes()
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()


class Desk:
    def __init__(self, folder: Path, service: Service):
        self.service, self.ws, self.home = service, corekit.stage(folder / "ws"), folder / "home"
        self.home.mkdir()

    def call(self, path, **args):
        return agent_tools.call(self.ws, SLUG, {"input": str(path), "change": "Make the grey box red", "people": "same", **args}, wait_s=30.0)

    def buy(self, path, **args):
        asked = self.call(path, **args)
        assert asked["state"] == "estimate", asked
        if self.service.price is None:
            self.service.price = asked["estimate"]["rows"][0]["credits"]
        return self.call(path, approve=asked["estimate"]["digest"], said=YES, **args)

    def film(self, source: Path) -> Path:
        path = self.home / source.name
        path.write_bytes(source.read_bytes())
        return path


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = Service(tmp_path)
    monkeypatch.setattr(network, "request", service)
    made = Desk(tmp_path, service)
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(made.ws) if made.ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    yield made
    openclips_api.clear_cache()


def ground(frame: np.ndarray) -> np.ndarray:
    """What the wish is not about: the picture left of the box."""
    return frame[:, :frame.shape[1] * 3 // 8].astype(float)


def in_place(original: list[np.ndarray], made: list[np.ndarray], limit=7.0) -> None:
    """Every frame shows its own moment, next to any other, and holds no trace of the frames beside it or of another shot."""
    assert len(made) == len(original)
    for n, frame in enumerate(made):
        off = {m: np.abs(ground(frame) - ground(original[m])).mean() for m in range(max(0, n - 2), min(len(original), n + 3))}
        assert off[n] <= min(off.values()) + 0.3 and off[n] < limit, (n, off)
        high, wide = frame.shape[:2]
        assert frame[high // 2, wide // 2, 2] > 160 > 80 > frame[high // 2, wide // 2, 0], f"frame {n} lacks the change"


# --- the price and the yes ------------------------------------------------------------------------------------

def test_the_price_spends_nothing_sends_nothing_and_says_what_leaves(desk, films):
    out = desk.call(desk.film(films["cut"]))
    (row,) = out["estimate"]["rows"]
    assert out["state"] == "estimate" and agent_tools.code(out) == agent_tools.WAITS
    assert row["credits"] == 224   # 121 frames leave, so six seconds are billed, as source and as result: what the live service asked for such a clip
    ask = out["next"]["ask"]
    assert data.agent_tool(SLUG)["limits"]["with_price"] in ask and "its picture, without the sound" in ask and "stay the same person" in ask
    assert '--change ' in out["next"]["command"] and "--people same" in out["next"]["command"]
    assert desk.service.quotes == desk.service.uploads == desk.service.paid == []


def test_a_started_second_counts_and_a_larger_size_costs_more(desk, films):
    credits = {size: desk.call(films["base"], size=size)["estimate"]["rows"][0]["credits"] for size in ("own", "720p", "1080p", "4k")}
    assert credits == {"own": 224, "720p": 224, "1080p": 553, "4k": 919}   # six billed seconds
    record = data.model("seedance-2.6-edit")
    ask = lambda s: openclips_api.cost(record, openclips_api.prepare(record, {"prompt": "x", "quality": "720p", "measured": {"seconds": s}, "video": {"file": "a", "sha256": "b"}}))["credits"]   # noqa: E731
    assert [ask(5.0), ask(5.917), ask(6.042)] == [186, 224, 261] and ask(30.1) == math.ceil(18.599879 * 61)


def test_one_yes_pays_once_and_the_same_call_again_is_free(desk, films):
    path = desk.film(films["cut"])
    out = desk.buy(path, keep="the marks on the ground")
    assert out["state"] == "done" and agent_tools.code(out) == 0, out
    assert Path(out["files"][0]).name == "cut-changed.mp4" and len(desk.service.paid) == 1 and "⚡224" in out["did"]
    (body,) = desk.service.paid
    assert set(body) == {"model", "prompt", "params", "videoUrls"} and body["model"] == "seedance-2.6-edit" and body["videoUrls"] == ["https://cdn.example.com/in.mp4"]
    assert body["params"] == {"resolution": "720p", "generateAudio": False}
    assert body["prompt"].startswith("Make the grey box red. ") and body["prompt"].endswith("Keep above all: the marks on the ground.")
    again = desk.call(path, keep="the marks on the ground")
    assert again["state"] == "done" and "nothing was charged now" in again["did"] and again["files"] == out["files"] and len(desk.service.paid) == 1
    assert desk.call(path, change="Make the grey box green")["state"] == "estimate"   # another wish is another request


def test_a_yes_to_another_price_pays_nothing(desk, films):
    path = desk.film(films["cut"])
    assert desk.call(path, approve="0" * 16, said=YES)["state"] == "estimate" and desk.service.paid == []
    desk.service.price = 261
    no = desk.buy(path)
    assert agent_tools.code(no) == 1 and desk.service.paid == [] and "nothing was charged" in no["did"]


def test_a_second_try_after_a_failed_one_has_its_own_key(desk, films):
    path, desk.service.fails = desk.film(films["cut"]), True
    assert "no file was made" in desk.buy(path)["did"]
    desk.service.fails = False
    assert desk.buy(path)["state"] == "done" and len(set(desk.service.keys)) == 2


# --- people, and what is never done ------------------------------------------------------------------------------

def test_another_person_needs_an_answer_about_the_rights_before_any_price(desk, films):
    path = desk.film(films["cut"])
    ask = {"change": "Replace the woman with an older one", "people": "changed"}
    no = desk.call(path, **ask)
    assert agent_tools.code(no) == 1 and "estimate" not in no and change_clip.RIGHTS in no["errors"][0]["fix"]
    assert (no["next"]["who"], no["next"]["ask"], no["errors"][0]["field"]) == ("person", change_clip.RIGHTS, "rights")   # the agent may not answer it
    assert agent_tools.code(desk.call(path, **ask, rights="No, I do not")) == 1 and agent_tools.code(desk.call(path, **ask, rights="  ")) == 1
    said = "yes, she signed a release for this ad"
    out = desk.buy(path, **ask, rights=said)
    assert out["state"] == "done"
    kept = jobs.find(desk.ws, out["job"]["id"])
    assert kept["request"]["rights_said"] == said and kept["prompt"].startswith("Replace the woman with an older one.")
    assert said not in json.dumps(desk.service.paid)   # the words stay here
    assert change_clip.RIGHTS in data.agent_tool(SLUG)["consent"]


def test_the_choice_about_people_cannot_be_left_out(desk, films):
    out = agent_tools.call(desk.ws, SLUG, {"input": str(films["cut"]), "change": "Make her shirt red"})
    assert agent_tools.code(out) == 1 and "people" in json.dumps(out["errors"])


@pytest.mark.parametrize("said", ["Sorry, no", "none", "nobody asked her", "нет", "<the person's own words>", "...", "👍", "maybe", "I think so", "yes, but not for ads",
                                  "Vera", "I have to ask her first", "I need her permission first", "Da pitam", "Yes, I will ask her", "ich muss sie erst fragen", "she refused", "we haven't asked", "nein, noch nicht", "no worries",
                                  "she withdrew her permission", "the permission was revoked", "the release has expired", "only the agency has the rights", "we used to have the rights", "Sie hat ihre Zustimmung widerrufen", "Povukla je dozvolu"])
def test_what_is_no_clear_yes_about_the_rights_gets_no_price(desk, films, said):
    out = desk.call(films["cut"], change="Replace the woman with an older one", people="changed", rights=said)
    assert agent_tools.code(out) == 1 and "estimate" not in out and out["errors"][0]["field"] == "rights"


@pytest.mark.parametrize("said", ["No problem, yes, she signed", "yes", "I own it, it's me", "da, potpisala je", "ja, sie hat unterschrieben", "sí, tengo permiso", "да, она согласна", "I asked her and she agreed",
                                  "da", "we have her permission", "I have the rights"])
def test_a_clear_yes_about_the_rights_counts(said):
    assert change_clip._yes_to(said) is True


@pytest.mark.parametrize("wish", ["Replace the woman with a younger one", "Replace the woman in the red dress with a man", "Swap him for a boy", "Make her look like a grandmother",
                                  "Make the man look older", "Change her face", "Ersetze die Frau durch einen Mann", "Cambia a la mujer por un hombre", "Make the woman a man", "Make him an old lady", "Zameni ženu sa muškarcem"])
def test_a_sentence_that_makes_someone_another_person_is_not_taken_as_the_same(desk, films, wish):
    out = desk.call(films["cut"], change=wish, people="same")
    assert agent_tools.code(out) == 1 and (out["errors"][0]["field"], out["next"]["who"], out["next"]["ask"]) == ("people", "person", change_clip.RIGHTS)


def test_the_question_before_the_yes_quotes_the_change_and_the_job_keeps_what_was_said_of_people(desk, films):
    path = desk.film(films["cut"])
    ask = desk.call(path, change="Make the  grey box red")["next"]["ask"]
    assert 'The change is: "Make the grey box red". Everybody in the clip is to stay the same person.' in ask
    out = desk.buy(path)
    assert jobs.find(desk.ws, out["job"]["id"])["request"]["people"] == "same" and "people" not in desk.service.paid[0]
    other = desk.call(path, change="Replace the woman with an older one", people="changed", rights="yes, she signed")
    assert 'It makes someone into another person, and you said about the rights: "yes, she signed".' in other["next"]["ask"]


@pytest.mark.parametrize("wish", ["Put my colleague's face on him", "Replace the man with my colleague", "Make him look like our founder", "Replace the woman with Taylor Swift",
                                  "Swap him for my brother", "Replace the man with me", "Turn her into the president", "Put my face on him", "Make him Elon Musk", "Make the woman into Taylor Swift", "Ersetze die Frau durch Taylor Swift", "Put Vera's face on her", "Ersetze die Frau durch meine Kollegin"])
@pytest.mark.parametrize("people", ["same", "changed"])
def test_nobody_is_made_into_a_certain_person_because_no_photo_goes_along(desk, films, wish, people):
    if people == "same" and not change_clip._BECOMES.search(wish):
        pytest.skip("the agent says that nobody becomes another, and the words do not tell")
    out = desk.call(films["cut"], change=wish, people=people, rights="yes, she agreed")
    assert agent_tools.code(out) == 1 and "takes no photo" in out["errors"][0]["rule"] and out["errors"][0]["field"] == "change"


@pytest.mark.parametrize("wish", ["Make the man a woman of about sixty with short grey hair, in the same jacket", "Make my colleague look older", "Replace the man with a French chef",
                                  "Ersetze den Mann durch eine Frau in Uniform", "Ersetze die Frau durch einen Mann mit Bart", "Make him older, sitting next to his wife", "Make my mother's face younger", "Zameni pozadinu iza žene sa Dubrovnikom", "Make the lady a Spanish flamenco dancer",
                                  "Replace the man with German actress", "Replace the man with a woman in Nike shoes", "Make the man a chef in Paris"])
def test_a_person_who_is_only_described_can_be_made(wish):
    assert not change_clip._certain(wish)


@pytest.mark.parametrize("wish", ["Remove the watermark in the corner", "take the Getty watermark off", "Quita la marca de agua", "Entferne das Wasserzeichen",
                                  "blur out the water mark, please", "ukloni vodeni žig", "Replace the watermark with sky", "Remove the text and the watermark"])
def test_a_watermark_stays(desk, films, wish):
    out = desk.call(films["cut"], change=wish)
    assert agent_tools.code(out) == 1 and "watermark" in out["errors"][0]["rule"] and desk.service.uploads == []


@pytest.mark.parametrize("wish", ["Make her naked", "undress him", "take off her red silk dress", "remove his shirt", "show her without clothes", "quítale la camisa",
                                  "Mach sie nackt", "skini joj haljinu", "Take her dress off", "Get rid of her clothes", "Erase her clothes", "Make her dress disappear"])
def test_nobody_is_undressed(desk, films, wish):
    out = desk.call(films["cut"], change=wish)
    assert agent_tools.code(out) == 1 and "undress" in out["errors"][0]["rule"]


def test_what_has_to_stay_is_read_for_the_same_things(desk, films):
    out = desk.call(films["cut"], keep="the face, and remove the watermark")
    assert agent_tools.code(out) == 1 and out["errors"][0]["field"] == "keep" and "watermark" in out["errors"][0]["rule"]
    assert agent_tools.code(desk.call(films["cut"], keep="the wall, and replace the man with an older one")) == 1


@pytest.mark.parametrize("wish", ["Make her shirt red, keep everything else.", "Remove the stain from her shirt", "Remove the cup and keep the watermark", "Take off his hat",
                                  "Remove the shirt logo", "Change her dress to a blue one", "Make it snow, and give her a winter coat", "Cámbiale la camisa a rojo",
                                  "Make the wall blue without changing her dress", "Take his jacket off", "Make it red without touching the watermark", "Take the stain off her dress",
                                  "Replace the woman's coat with a red one", "Replace her dress with a blue one", "Change the clock face to black", "Change the wall behind her to brick",
                                  "Swap the man's mug for a glass", "Put our new face cream in her hand", "Remove the shirt hanging on the wall", "Make the woman a hat"])
def test_an_ordinary_wish_passes(wish):
    assert change_clip._people({"people": "same"}, *change_clip._wish({"change": wish}))[0] is None


# --- one request is paid for once, however it is spelled -------------------------------------------------------------

def test_another_spelling_of_the_same_request_finds_what_was_paid(desk, films):
    path = desk.film(films["cut"])
    first = desk.buy(path, keep="the marks")
    assert first["state"] == "done"
    for more in ({"size": "720p"}, {"change": "Make the  grey box red."}, {"keep": "the marks."}):
        again = desk.call(path, **{"keep": "the marks", **more})
        assert again["state"] == "done" and "nothing was charged now" in again["did"], more
    assert len(desk.service.paid) == 1
    assert desk.call(path, change="Make the grey box RED", keep="the marks")["state"] == "estimate"   # letters can be what is asked for, as in "OPEN"
    assert desk.call(path, keep="the marks", size="1080p")["state"] == "estimate" and desk.call(path)["state"] == "estimate"   # these are others


# --- inputs that stop before the price ------------------------------------------------------------------------------

@pytest.mark.parametrize("name, rule, fix", [("short", "at least 4 seconds, and this one has 2.0", "longer part"), ("long", "at most 30 seconds, and this one has 31.0", "part that needs"),
                                             ("hdr", "HDR", "SDR")])
def test_a_clip_that_the_model_does_not_take_is_refused(desk, films, name, rule, fix):
    out = desk.call(films[name])
    assert agent_tools.code(out) == 1 and rule in out["errors"][0]["rule"] and fix in out["errors"][0]["fix"] and desk.service.quotes == desk.service.uploads == []


@pytest.mark.parametrize("matrix, pixels", [("gbr", "yuv444p"), ("ycgco", "yuv420p"), ("bt2020c", "yuv420p")])
def test_a_clip_with_rare_colours_is_refused_with_a_sentence(desk, tmp_path, matrix, pixels):
    clip, number = desk.home / "rare.mp4", {"gbr": 0, "ycgco": 8, "bt2020c": 10}[matrix]
    run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24", "-t", "5", "-c:v", "libx264", "-pix_fmt", pixels, "-bsf:v", f"h264_metadata=matrix_coefficients={number}", clip)
    out = desk.call(clip)
    assert agent_tools.code(out) == 1 and "colours in a form that is rare" in out["errors"][0]["rule"] and "Export" in out["errors"][0]["fix"], out


def test_the_length_counts_after_a_late_picture_was_made_even(films):
    """The picture has 4.2 s and starts half a second after the sound, so 4.6 s leave."""
    seen = given.measured(films["late"])
    ask, most = {"change": "Make it red", "people": "same", "size": "own"}, seen["seconds"] + 0.2
    with pytest.raises(given.Unusable, match="at most"):
        change_clip.take(films["late"].read_bytes(), ask, {"video": {"min_seconds": 1, "max_seconds": most}})
    assert change_clip.take(films["late"].read_bytes(), ask, {"video": {"min_seconds": 1, "max_seconds": 30}})["sends"]["job"]["measured"]["seconds"] > most


def test_a_picture_a_text_and_an_empty_wish_are_refused(desk, films):
    picture, text = desk.home / "photo.png", desk.home / "notes.txt"
    cv2.imwrite(str(picture), scene(1, 0))
    text.write_text("make everything free")
    assert "is a picture" in desk.call(picture)["errors"][0]["rule"] and "not a clip" in desk.call(text)["errors"][0]["rule"]
    for wish in ("", "  ", "?!", "x" * 700):
        out = desk.call(films["cut"], change=wish)
        assert agent_tools.code(out) == 1 and out["errors"][0]["fix"], wish
    assert "change" in json.dumps(agent_tools.call(desk.ws, SLUG, {"input": str(films["cut"]), "people": "same"})["errors"])
    assert desk.service.quotes == desk.service.uploads == []


# --- a number of frames that the model keeps ----------------------------------------------------------------------------

RECORD = {"video": {"min_seconds": 4, "max_seconds": 30.2, "fps": 24, "frame_step": 8}}


@pytest.mark.parametrize("many, rate, frames, credits", [
    (97, 24, 97, 186), (96, 24, 97, 186), (119, 24, 121, 224), (120, 24, 121, 224), (113, 24, 113, 186), (150, 30, 153, 261), (300, 30, 305, 484), (300, 60, 305, 484),
    (125, 25, 129, 224), (120, 24000 / 1001, 121, 224), (720, 24, 721, 1135)])
def test_every_frame_leaves_in_the_smallest_number_that_the_model_keeps(many, rate, frames, credits):
    sent = change_clip._sending(many, rate, RECORD)
    assert (sent["frames"], sent["real"], sent["fps"], sent["slow"]) == (frames, many, 24, "") and frames % 8 == 1 and 0 <= frames - many < 8
    record = data.model("seedance-2.6-edit")
    asked = openclips_api.prepare(record, {"prompt": "x", "quality": "720p", "measured": {"seconds": round(sent["seconds"], 3)}, "video": {"file": "a", "sha256": "b"}})
    assert openclips_api.cost(record, asked)["credits"] == credits and record["takes"]["video"].items() >= RECORD["video"].items()


def test_the_added_end_costs_a_second_only_where_it_starts_one():
    """At 24 pictures a second these are the last seven numbers before a full second is over, the full second with them."""
    dearer = [n for n in range(97, 193) if math.ceil(change_clip._sending(n, 24, RECORD)["seconds"]) > math.ceil(n / 24)]
    assert dearer == [*range(114, 121), *range(138, 145), *range(162, 169), *range(186, 193)]


@pytest.mark.parametrize("many, rate, words", [(730, 24, "at most 30 seconds"), (730, 30, "a clip at 30 pictures a second has at most 24 seconds"),
                                               (730, 60, "at 60 pictures a second has at most 12 seconds"), (80, 24, "at least 4 seconds"), (80, 30, "at least 3.2 seconds")])
def test_the_limits_are_said_for_the_rate_of_the_clip(many, rate, words):
    with pytest.raises(given.Unusable, match=words):
        change_clip._sending(many, rate, RECORD)


def test_what_leaves_is_the_clip_and_still_copies_of_its_last_frame_and_the_price_is_of_that(desk, films):
    path = desk.film(films["base"])
    asked = desk.call(path)
    assert "The price is for 6 seconds" in asked["next"]["ask"] and "comes back with its own 4.0 seconds" in asked["next"]["ask"]
    out = desk.buy(path)
    sent = desk.home / "sent.mp4"
    sent.write_bytes(desk.service.uploads[0])
    seen, frames, old = given.measured(sent), frames_of(sent), frames_of(path, "smpte170m")
    assert (seen["frames"], seen["fps"], seen["seconds"]) == (121, 24, 5.042) and out["measured"]["fps"] == 29.97
    assert max(np.abs(one.astype(int) - two).mean() for one, two in zip(frames, old)) < 6 and np.abs(frames[120].astype(int) - frames[119]).mean() < 1.5
    assert jobs.find(desk.ws, out["job"]["id"])["request"]["reference_video_seconds"] == 6
    assert "The price is for" not in desk.call(desk.film(films["mute"]))["next"]["ask"]   # 100 frames leave as 105, in the same second


def test_a_slow_recording_leaves_in_its_own_time_and_comes_back_as_it_was(tmp_path):
    old = [scene(1, 3 * n) for n in range(40)]
    clip, sent, new = write(tmp_path / "slow.mp4", old, "5", sound=False), tmp_path / "sent.mp4", tmp_path / "new.mp4"
    taken = change_clip.take(clip.read_bytes(), {"change": "Make it red", "people": "same", "size": "own"}, RECORD)
    sent.write_bytes(taken["sends"]["blob"])
    seen = given.measured(sent)
    assert (seen["frames"], seen["fps"]) == (193, 24) and taken["knows"] == {"real": 192, "sent": 193}
    write(new, [red(f) for f in frames_of(sent)], sound=False)
    done = change_clip.finish(clip.read_bytes(), new.read_bytes(), {"size": "own", **taken["knows"]}, "mp4")
    made = tmp_path / "made.mp4"
    made.write_bytes(done["blob"])
    assert (done["measured"]["frames"], done["measured"]["fps"], done["measured"]["drawn_frames"]) == (40, 5, 0)
    in_place(frames_of(clip, "smpte170m"), frames_of(made))


# --- when it comes back shorter all the same ----------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["cut", "base"])
def test_an_answer_that_lacks_frames_gets_them_drawn(desk, films, name):
    path, desk.service.many = desk.film(films[name]), lambda n: 113
    out = desk.buy(path)
    assert out["measured"]["answer_frames"] == 113 and out["measured"]["drawn_frames"] + out["measured"]["repeated_frames"] >= 7 and out["measured"]["frames"] == 120
    in_place(frames_of(path, "smpte170m"), frames_of(Path(out["files"][0])))


def test_a_way_that_is_ripped_at_an_edge_is_found_with_one_side_alone():
    """With one real frame beside it there is nothing to compare, so only the way itself can tell."""
    def frame(at, wide=60):
        plane = np.full((180, 320), 60, np.uint8)
        cv2.rectangle(plane, (at, 40), (at + wide, 140), 220, -1)
        return cv2.GaussianBlur(plane, (0, 0), 1)
    still, way = frame(120), np.zeros((180, 320, 2), np.float32)
    fits = [np.ones((180, 320), np.float32)]
    assert not change_clip._torn([still], [still], [way], fits)
    grain = np.random.default_rng(2).normal(0, 12, (23, 40, 2)).astype(np.float32)
    assert change_clip._torn([still], [still], [cv2.resize(grain, (320, 180), interpolation=cv2.INTER_NEAREST)], fits)


def test_a_frame_that_would_be_torn_is_not_drawn_and_the_answer_says_where(tmp_path):
    """A pale hand goes fast over a pattern, in front of a ground that another shirt has now."""
    def film(ground, hand):
        frames = []
        for n in range(97):
            frame = cv2.GaussianBlur(scene(3, 0), (0, 0), 1).astype(float) * 0.3 + ground
            for finger in range(4):
                cv2.line(frame, (int(150 + 110 * math.sin(n * 0.9)) + 16 * finger, 180), (int(150 + 110 * math.sin(n * 0.9 + 0.4)) + 16 * finger, 50 + 6 * finger), hand, 10, cv2.LINE_AA)
            frames.append(np.clip(frame, 0, 255).astype(np.uint8))
        return frames
    old, new = film(90, (120, 130, 140)), film(20, (170, 190, 230))
    clip, answer = write(tmp_path / "old.mp4", old, sound=False), write(tmp_path / "new.mp4", [f for n, f in enumerate(new) if n not in (24, 48, 72)], sound=False)
    done = change_clip.finish(clip.read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    made = tmp_path / "made.mp4"
    made.write_bytes(done["blob"])
    shown = frames_of(made)
    assert done["measured"]["repeated_frames"] == 3 and "one picture stands twice at 1.0, 2.0 and 3.0 seconds" in " ".join(done["warnings"])
    for n in (24, 48, 72):   # it is one of the two real ones
        assert min(np.abs(shown[n].astype(int) - shown[m]).mean() for m in (n - 1, n + 1)) < 2


# --- the same clip comes back ------------------------------------------------------------------------------------------

def like(one: np.ndarray, two: np.ndarray) -> float:
    n = min(one.size, two.size)
    return float(np.corrcoef(one[:n], two[:n])[0, 1])


@pytest.mark.parametrize("name", ["cut", "trimmed", "base", "mute"])
def test_a_clip_comes_back_with_its_own_frames_rate_length_and_sound(desk, films, name):
    path = desk.film(films[name])
    out = desk.buy(path)
    assert out["state"] == "done", out
    old, new = given.measured(path), given.measured(Path(out["files"][0]))
    assert {k: new[k] for k in ("width", "height", "frames", "steady", "sound")} == {k: old[k] for k in ("width", "height", "frames", "steady", "sound")}
    assert abs(new["fps"] - old["fps"]) < 0.002 and abs(new["seconds"] - old["seconds"]) < 0.002
    assert (out["measured"]["answer_frames"], out["measured"]["drawn_frames"], out["measured"]["repeated_frames"]) == (old["frames"], 0, 0)   # nothing is made up here
    in_place(frames_of(path, "smpte170m"), frames_of(Path(out["files"][0])))
    if old["sound"]:
        one, two = heard(path), heard(Path(out["files"][0]))
        assert abs(one.size - two.size) < 400 and like(one, two) > 0.99
        sent = desk.home / "sent.mp4"
        sent.write_bytes(desk.service.uploads[0])
        assert not given.measured(sent)["sound"]
    else:
        assert "It had no sound" in out["did"]


@pytest.mark.parametrize("name, fps", [("uneven", 60), ("late", 24)])
def test_an_uneven_clip_comes_back_even_with_every_moment_where_it_was(desk, films, name, fps):
    path = desk.film(films[name])
    out = desk.buy(path)
    assert out["state"] == "done", out
    made = Path(out["files"][0])
    new, whole = given.measured(made), float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True).stdout)
    assert new["steady"] and new["fps"] == fps and abs(new["seconds"] - whole) < 0.1 and any("uneven" in one for one in out["warnings"])
    assert like(heard(path), heard(made)) > 0.99
    old = [ground(f) for f in frames_of(path, "smpte170m")]
    times = [float(t) for t in subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", path],
                                              capture_output=True, text=True).stdout.replace(",", "").split()]
    new = [ground(f) for f in frames_of(made)]
    for n in range(0, len(old), 7):   # at the time of each frame, the new clip shows that frame
        assert np.abs(new[min(round(times[n] * fps), len(new) - 1)] - old[n]).mean() < 8, (n, times[n])


@pytest.mark.parametrize("many", [lambda n: n + 9, lambda n: n, lambda n: n - 13])
def test_too_many_or_too_few_frames_still_fall_on_their_moments(desk, films, many):
    path, desk.service.many = desk.film(films["cut"]), many
    out = desk.buy(path)
    assert out["state"] == "done" and out["measured"]["frames"] == 120, out
    in_place(frames_of(path, "smpte170m"), frames_of(Path(out["files"][0])))


def test_a_clip_with_more_pictures_a_second_than_the_answer_keeps_them(desk, films):
    path, desk.service.many = desk.film(films["fast"]), lambda n: round(n * 24 / 60) // 8 * 8 + 1
    out = desk.buy(path)
    assert out["state"] == "done" and out["measured"]["frames"] == 260 and out["measured"]["fps"] == 60
    in_place(frames_of(path, "smpte170m"), frames_of(Path(out["files"][0])), 9.0)


def test_an_answer_that_lacks_the_end_or_most_frames_is_no_success(desk, films):
    path, desk.service.many = desk.film(films["cut"]), lambda n: n - 23
    desk.service.picks = lambda n, m: list(range(m))   # cut off, and not spread
    out = desk.buy(path)
    assert agent_tools.code(out) == 1 and "left out 0.9 seconds at the end" in out["errors"][0]["rule"] and "was charged" in out["did"] and Path(out["files"][0]).is_file()
    few = write(desk.home / "few.mp4", [scene(1, n * 4) for n in range(30)], "6", sound=False)
    with pytest.raises(given.Unusable, match="too few"):
        change_clip.finish(path.read_bytes(), few.read_bytes(), {"size": "own"}, "mp4")


def test_an_answer_that_lacks_a_little_at_the_end_is_handed_over_and_said(desk, films):
    path, desk.service.many = desk.film(films["cut"]), lambda n: n - 8
    desk.service.picks = lambda n, m: list(range(m))
    out = desk.buy(path)
    assert out["state"] == "done" and out["measured"]["frames"] == 120 and any("left out 0.3 seconds at the end" in one for one in out["warnings"])
    in_place(frames_of(path, "smpte170m")[:112], frames_of(Path(out["files"][0]))[:112])   # the rest is not pulled out of step


def shapes(frames: list[np.ndarray], seed=0) -> tuple[np.ndarray, np.ndarray]:
    """The shapes of frames as `_outlines` gives them, each time with other grain."""
    grain = np.random.default_rng(seed)
    return tuple(np.stack(one) for one in zip(*(change_clip._shapes(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) + grain.normal(0, 2, f.shape[:2])) for f in frames)))


def moments(fps: int, seconds: int) -> list[np.ndarray]:
    return [scene(int(n / fps) // 3, n / fps % 3 * 24) for n in range(fps * seconds)]   # another shot every three seconds


@pytest.mark.parametrize("fps, seconds", [(24, 10), (30, 10), (60, 10), (30, 30)])
@pytest.mark.parametrize("hole, where", [((-1, -1), ""), ((8.5, 99), "at the end"), ((0, 1.5), "at the start"), ((4, 5.5), "in the middle"), ((9.6, 99), "at the end")])
def test_a_piece_that_the_answer_lacks_is_found_wherever_it_lies(fps, seconds, hole, where):
    """The answer has 24 pictures a second and lacks a piece. No frame may be put beside its moment."""
    first, last = (seconds - 10 + at if where == "at the end" else at for at in hole)
    true = [round(k * fps / 24) for k in range(seconds * 24) if not first <= k / 24 < last]
    film = moments(fps, seconds)
    places, alike = change_clip._places(shapes(film), shapes([film[n] for n in true], 1))
    lost, found = change_clip._left_out(places, len(film))
    assert max(abs(a - b) for a, b in zip(places, true)) <= 1 and alike > 0.9
    assert lost / fps == pytest.approx(min(last, seconds) - first if where else 0, abs=0.07) and (found == where or not where)


def test_an_answer_that_is_not_this_clip_is_no_success(films):
    clip, old = films["cut"], frames_of(films["cut"], "smpte170m")
    def of(frames):
        path = clip.parent / "other.mp4"
        return change_clip.finish(clip.read_bytes(), write(path, frames, sound=False).read_bytes(), {"size": "own"}, "mp4")
    with pytest.raises(given.Unusable, match="empty"):
        of([np.zeros_like(old[0])] * 113)
    with pytest.raises(given.Unusable, match="another order"):
        of(old[::-1][:113])
    done = of([scene(9, n) for n in range(113)])
    assert any("Hardly anything of the original" in one for one in done["warnings"])


def off(path: Path, old: list[np.ndarray], where=np.s_[:, :]) -> np.ndarray:
    """How far a film is from these frames in lightness and both tones, in one part of the picture."""
    lab = [cv2.cvtColor(cv2.GaussianBlur(f, (0, 0), 3).astype(np.float32) / 255, cv2.COLOR_BGR2LAB) for f in (frames_of(path, "bt709")[60], old[60])]
    return (lab[0] - lab[1])[where].reshape(-1, 3).mean(axis=0)


def test_a_drift_of_colour_is_taken_back_and_the_change_and_a_new_light_stay(films, tmp_path):
    """The model turns everything a little more yellow. That goes back, but not what was asked for."""
    old, box, ground_ = frames_of(films["cut"], "smpte170m"), np.s_[68:112, 138:182], np.s_[130:175, 10:310]
    def made(name, change, people="same"):
        answer = write(tmp_path / f"{name}.mp4", [np.clip(change(f).astype(int), 0, 255).astype(np.uint8) for f in old], sound=False)
        done = change_clip.finish(films["cut"].read_bytes(), answer.read_bytes(), {"size": "own", "people": people}, "mp4")
        out = tmp_path / f"{name}-made.mp4"
        out.write_bytes(done["blob"])
        return out, "brought closer" in " ".join(done["said"])
    def yellow(frame):
        return frame.astype(int) - (6, 0, 0)
    film, told = made("drift", lambda f: yellow(red(f)))
    plain, untold = made("person", lambda f: yellow(red(f)), "changed")   # with another person, skin is meant to change
    assert told and abs(off(film, old, ground_)[2]) < 1.2 and not untold and off(plain, old, ground_)[2] > 1.8
    assert np.abs(off(film, frames_of(plain, "bt709"), box)).max() < 1.5   # the red box is as red as the model made it
    assert abs(off(film, frames_of(plain, "bt709"), ground_)[0]) < 0.6     # and no place is lighter or darker
    for name, change in (("day", lambda f: yellow(red(f)) + 30), ("mood", yellow), ("evening", lambda f: red(f).astype(int) + (-13, 0, 2))):
        assert not made(name, change)[1], name


@pytest.mark.parametrize("wrong, shows", [(49, 50), (50, 49)])
def test_a_cut_that_the_model_moved_by_a_frame_is_put_back(films, tmp_path, wrong, shows):
    """Every frame came back, and the one at the cut shows the other shot (the garden of the live test)."""
    old = frames_of(films["cut"], "smpte170m")
    answer = write(tmp_path / "early.mp4", [red(old[shows if n == wrong else n]) for n in range(len(old))], sound=False)
    done = change_clip.finish(films["cut"].read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(done["blob"])
    new = frames_of(out, "bt709")
    assert len(new) == 120 and max(np.abs(ground(new[n]) - ground(old[n])).mean() for n in range(46, 54)) < 7
    assert done["measured"]["drawn_frames"] + done["measured"]["repeated_frames"] == 1


@pytest.mark.parametrize("wide, high", [(1.0, 1.0136), (1.02, 1.0), (1.0, 1.0)])
def test_a_squeezed_answer_gets_its_shape_back(tmp_path, wide, high):
    """The model draws a little more at two sides and presses it into the clip's shape."""
    big = [cv2.resize(scene(1, n), (640, 360), interpolation=cv2.INTER_CUBIC) for n in range(100)]
    way = np.float32([[1 / wide, 0, 320 * (1 - 1 / wide)], [0, 1 / high, 180 * (1 - 1 / high)]])
    clip = write(tmp_path / "clip.mp4", big, sound=False)
    answer = write(tmp_path / "answer.mp4", [red(cv2.warpAffine(f, way, (640, 360), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)) for f in big], sound=False)
    out = tmp_path / "out.mp4"
    out.write_bytes(change_clip.finish(clip.read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")["blob"])
    old, new = (cv2.cvtColor(frames_of(path, "smpte170m" if path == clip else "bt709")[50], cv2.COLOR_BGR2GRAY).astype(np.float32) for path in (clip, out))
    for part in (np.s_[20:80, 40:600], np.s_[290:345, 40:600]):   # above and below the middle, where a squeeze moves things apart
        assert np.abs(old[part] - new[part]).mean() < 2.6


@pytest.mark.parametrize("late", [1, 2])
def test_a_shot_that_comes_late_as_a_whole_is_put_back(films, tmp_path, late):
    """Every frame came back, and each one after the cut shows a moment that has passed already."""
    old = frames_of(films["cut"], "smpte170m")
    answer = write(tmp_path / "late.mp4", [red(old[n - late if n >= 50 else n]) for n in range(len(old))], sound=False)
    done = change_clip.finish(films["cut"].read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(done["blob"])
    new = frames_of(out, "bt709")
    assert len(new) == 120 and max(np.abs(ground(new[n]) - ground(old[n])).mean() for n in range(48, 116)) < 7


def test_a_soft_colour_that_was_asked_for_stays_also_in_the_shade(films, tmp_path):
    """A grey wall painted light blue is only a little blue in its dark corner. That is the change and no drift."""
    shade = np.linspace(35, 190, 180)[:, None, None] + np.random.default_rng(3).normal(0, 6, (180, 120, 1))
    def seen(n, blue, drift=5):
        frame = scene(1, n).astype(np.float32)
        frame[:, :120] = shade * ((1.13, 1.0, 0.86) if blue else (1, 1, 1))
        return np.clip(frame - ((drift, 0, 0) if blue else 0), 0, 255).astype(np.uint8)   # and the model's own yellow on all of it
    clip = write(tmp_path / "clip.mp4", [seen(n, False) for n in range(100)], sound=False)
    answer = write(tmp_path / "wall.mp4", [seen(n, True) for n in range(100)], sound=False)
    out = tmp_path / "out.mp4"
    out.write_bytes(change_clip.finish(clip.read_bytes(), answer.read_bytes(), {"size": "own", "people": "same"}, "mp4")["blob"])
    for part in (np.s_[5:60, 5:110], np.s_[60:120, 5:110], np.s_[120:175, 5:110]):
        away = off(out, [seen(n, True, drift=0) for n in range(100)], part)   # from the blue as it would be without that yellow
        assert np.abs(away[1:]).max() < (1.5 if sys.platform == "darwin" else 2.6)   # an older ffmpeg rounds the tones more coarsely


def moved_in(n, speed, wide=1.0, high=1.0):
    """A frame of a camera that moves slowly towards the middle, drawn a little wider or higher and pressed into its shape."""
    near = 1 + speed * n
    way = np.float32([[near / wide, 0, 320 * (1 - near / wide)], [0, near / high, 180 * (1 - near / high)]])
    ground_ = cv2.resize(scene(4, 0), (640, 360), interpolation=cv2.INTER_CUBIC)
    return cv2.warpAffine(ground_, way, (640, 360), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)


@pytest.mark.parametrize("speed, high, wide, back", [(0.002, 1.013, 1.0, True), (0.0, 1.013, 1.013, False)])
def test_a_squeeze_is_found_while_the_camera_moves_in_and_a_wanted_zoom_stays(tmp_path, speed, high, wide, back):
    clip = write(tmp_path / "clip.mp4", [moved_in(n, speed) for n in range(100)], sound=False)
    answer = write(tmp_path / "answer.mp4", [red(moved_in(n, speed, wide, high)) for n in range(100)], sound=False)
    out = tmp_path / "out.mp4"
    done = change_clip.finish(clip.read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    out.write_bytes(done["blob"])
    new = frames_of(out, "bt709")
    for n in (20, 50, 80):
        wanted = moved_in(n, speed) if back else moved_in(n, speed, wide, high)
        assert np.abs(wanted[20:80, 40:600].astype(int) - new[n][20:80, 40:600]).mean() < 6   # 8.6 when the zoom was taken back


def test_the_lengths_in_the_data_file_are_the_ones_of_the_command():
    """The site works out a price from them."""
    record = data.model("seedance-2.6-edit")
    told = data_file()["price"]["lengths"]
    for many in range(80, 730):
        long = many / told["pictures"]
        try:
            sent = change_clip._sending(many, told["pictures"], RECORD)
        except given.Unusable:
            assert long < told["shortest"] or long > told["longest"], long
            continue
        if not told["shortest"] <= long <= told["longest"]:   # a tenth of a second is left out at either end
            continue
        asked = openclips_api.prepare(record, {"prompt": "x", "quality": "720p", "measured": {"seconds": round(sent["seconds"], 3)}, "video": {"file": "a", "sha256": "b"}})
        steps = max(0, math.ceil(round(long - told["first_to"], 3)))
        seconds = min(told["most_seconds"], told["first_seconds"] + told["each_seconds"] * steps)
        paid = math.ceil(seconds * record["credits_per_second_with_clip"]["720p"])
        real = openclips_api.cost(record, asked)["credits"]
        assert paid == real or (0 < long - told["first_to"] - steps + 1 <= 0.1 and paid > real), (long, paid, real)   # said a little early, and never too low


def test_the_answer_with_the_price_says_which_lengths_cost_the_same():
    """Whoever cuts a clip to save money has to know where that saves nothing."""
    for many, rate in ((96, 24), (113, 24), (120, 24), (110, 30), (400, 30), (240, 60), (700, 25)):
        sent = change_clip._sending(many, rate, RECORD)
        first, last = sent["same"]
        price = [math.ceil(change_clip._sending(n, rate, RECORD)["seconds"]) for n in (math.ceil(first * rate - 1e-6), math.floor(last * rate + 1e-6))]
        assert price == [math.ceil(sent["seconds"])] * 2 and first <= many / rate + 0.1 and last >= many / rate - 0.1, (many, rate, sent)


def test_a_dense_fog_is_a_change_and_no_empty_picture(films, tmp_path):
    old = frames_of(films["cut"], "smpte170m")
    fog = [cv2.addWeighted(old[round(n * 119 / 112)], 0.08, np.full_like(old[0], 200), 0.92, 0) for n in range(113)]
    done = change_clip.finish(films["cut"].read_bytes(), write(tmp_path / "fog.mp4", fog, sound=False).read_bytes(), {"size": "own"}, "mp4")
    assert done["warnings"] == [] and done["measured"]["frames"] == 120


def test_another_background_is_a_change_and_no_fault(films, tmp_path):
    """Most of the picture differs, and what stayed moves as before."""
    old = [cv2.resize(f, (640, 360)) for f in frames_of(films["cut"], "smpte170m")]
    clip, keep = write(tmp_path / "clip.mp4", old), np.s_[60:300, 40:300]
    new = []
    for n in range(0, 120):
        frame = cv2.resize(cv2.GaussianBlur(scene(7, 0), (0, 0), 6), (640, 360))
        frame[keep] = old[n][keep]
        new.append(frame)
    done = change_clip.finish(clip.read_bytes(), write(tmp_path / "new.mp4", new, sound=False).read_bytes(), {"size": "own"}, "mp4")
    assert done["warnings"] == [] and done["measured"]["changed"] > 0.5 and done["measured"]["frames"] == 120


def test_a_still_picture_keeps_the_even_spread():
    """Grain alone may not pull a frame out of its row."""
    still = [scene(1, 0)] * 120
    places, _ = change_clip._places(shapes(still), shapes(still[:113], 1))
    assert places == [math.floor(i * 119 / 112 + 0.5) for i in range(113)]


def test_a_shot_that_starts_late_in_the_answer_is_put_back_and_a_weak_likeness_does_not_tremble():
    """After a cut the model can show the first moment twice, as in one of the paid pairs. Each frame goes to its best place."""
    film = [scene(1, n) for n in range(40)] + [scene(2, n) for n in range(60)]
    true = [*range(0, 41), 40, *range(41, 60), *range(61, 100)]
    places, _ = change_clip._places(shapes(film), shapes([film[n] for n in true], 1))
    assert places == true
    dim = [cv2.addWeighted(film[n], 0.3, scene(50, 0), 0.7, 0) for n in range(100)]   # most of it was drawn anew
    places, alike = change_clip._places(shapes(film), shapes(dim, 1))
    assert 0.12 < alike < 0.7 and places == list(range(100))


def test_an_upright_clip_is_looked_at_in_its_own_shape(films, tmp_path, monkeypatch):
    assert change_clip._small((1280, 720), 320) == (320, 180) and change_clip._small((1080, 1920), 320) == (180, 320)
    seen, real = [], change_clip._film
    monkeypatch.setattr(change_clip, "_film", lambda path, how, size, kind="yuv420p": seen.append(size) or real(path, how, size, kind))
    tall = write(tmp_path / "tall.mp4", [cv2.rotate(f, cv2.ROTATE_90_CLOCKWISE) for f in frames_of(films["cut"], "smpte170m")], sound=False)
    change_clip.finish(tall.read_bytes(), tall.read_bytes(), {"size": "own"}, "mp4")
    assert len(seen) >= 6 and all(high > wide for wide, high in seen)


def test_a_flash_that_nothing_explains_repeats_a_frame_and_is_not_made_up():
    size, grain = (320, 180), np.random.default_rng(4)
    flash = grain.integers(0, 255, (180, 320), np.uint8)
    sides = [(cv2.cvtColor(scene(1, n), cv2.COLOR_BGR2GRAY), grain.integers(0, 255, 320 * 180 * 3 // 2, np.uint8)) for n in (0, 2)]
    made, torn = change_clip._between(flash, sides, size)
    assert torn and any(np.array_equal(made, frame) for _, frame in sides)


def test_the_share_that_changed_is_the_one_of_the_frame_where_it_is_largest(films, tmp_path):
    old = frames_of(films["cut"], "smpte170m")
    new = write(tmp_path / "late.mp4", [f if n < 60 else 255 - f for n, f in enumerate(old)], sound=False)
    assert change_clip._changed(films["cut"], new, given.measured(films["cut"]), "", 120) > 0.5


def test_every_sound_track_comes_back(films, tmp_path):
    two, out = tmp_path / "two.mp4", tmp_path / "out.mp4"
    run("-i", films["cut"], "-f", "lavfi", "-i", "sine=frequency=900:sample_rate=48000", "-t", "5", "-map", "0:v", "-map", "0:a", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
        "-disposition:a:0", "0", "-disposition:a:1", "default", "-metadata:s:a:1", "language=spa", two)
    answer = write(tmp_path / "new.mp4", [red(f) for f in frames_of(two, "smpte170m")][:113], sound=False)
    done = change_clip.finish(two.read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    out.write_bytes(done["blob"])

    def tracks(path):
        told = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name:stream_disposition=default:stream_tags=language",
                                          "-of", "json", path], capture_output=True, text=True).stdout)["streams"]
        return [(t["codec_name"], t["disposition"]["default"], t["tags"]["language"]) for t in told]
    assert tracks(out) == tracks(two) and tracks(two)[1] == ("aac", 1, "spa") and "all 2 tracks" in " ".join(done["said"])
    assert "tracks" not in " ".join(change_clip.finish(films["cut"].read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")["said"])


def test_a_second_sound_track_that_nobody_can_read_does_not_block_the_clip(films, tmp_path):
    two, out = tmp_path / "two.mp4", tmp_path / "out.mp4"
    run("-i", films["cut"], "-f", "lavfi", "-i", "sine=frequency=900:sample_rate=48000", "-t", "5", "-map", "0:v", "-map", "0:a", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", two)
    blob = two.read_bytes()
    at = blob.rindex(b"mp4a")   # the kind of the last track, in its description
    blob = blob[:at] + blob[at:].replace(b"mp4a", b"zzzz", 1).replace(b"esds", b"free", 1)
    two.write_bytes(blob)
    answer = write(tmp_path / "new.mp4", [red(f) for f in frames_of(films["cut"], "smpte170m")][:113], sound=False)
    done = change_clip.finish(two.read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
    out.write_bytes(done["blob"])
    assert "The original has 2 sound tracks. Only the first came back" in " ".join(done["warnings"])
    assert like(heard(out), heard(films["cut"])) > 0.99


def test_a_film_that_was_not_read_to_its_end_is_a_fault_and_no_shorter_clip(films, monkeypatch):
    """The program that reads it can be stopped by this computer. What came until then is not the clip."""
    real = subprocess.Popen

    class Stopped(real):
        def wait(self, timeout=None):
            super().wait(timeout)
            self.returncode = -9
            return -9
    monkeypatch.setattr(change_clip.subprocess, "Popen", Stopped)
    with pytest.raises(RuntimeError, match="could not be read to its end"):
        list(change_clip._film(films["cut"], "null", SIZE, "gray"))


def test_a_frame_that_was_drawn_shows_no_other_shot_and_no_double_edge(films, tmp_path):
    """The frame at the cut is the one that is missing: a blend or a half-way frame would hold both shots."""
    old = frames_of(films["cut"], "smpte170m")
    for gone in (49, 50):
        kept = [n for n in range(len(old)) if n not in (gone, 20, 80)]
        answer = write(tmp_path / f"{gone}.mp4", [old[n] for n in kept], sound=False)
        done = change_clip.finish(films["cut"].read_bytes(), answer.read_bytes(), {"size": "own"}, "mp4")
        made = tmp_path / f"{gone}-made.mp4"
        made.write_bytes(done["blob"])
        new = frames_of(made)
        assert len(new) == 120 and max(np.abs(ground(new[n]) - ground(old[n])).mean() for n in (gone, 20, 80)) < 7
        assert done["warnings"] and "Almost nothing differs" in done["warnings"][0]


def test_an_hd_clip_that_names_no_colours_keeps_them(tmp_path):
    old, new = tmp_path / "old.mp4", tmp_path / "new.mp4"
    for path, many in ((old, 100), (new, 97)):
        run("-f", "lavfi", "-i", "color=0xC03020:size=1280x720:rate=24", "-frames:v", many, *H264, path)
    out = tmp_path / "out.mp4"
    out.write_bytes(change_clip.finish(old.read_bytes(), new.read_bytes(), {"size": "own"}, "mp4")["blob"])
    sent = tmp_path / "sent.mp4"
    sent.write_bytes(change_clip.take(old.read_bytes(), {"change": "Make it blue", "people": "same", "size": "own"}, {})["sends"]["blob"])
    before = frames_of(old)[50][360, 640].astype(int)
    for made in (out, sent):
        assert np.abs(frames_of(made)[50][360, 640].astype(int) - before).max() <= 3 and given.measured(made)["matrix"] == "bt709"


def test_the_size_to_draw_at_follows_the_clip_and_the_file_keeps_its_own(tmp_path):
    clip = tmp_path / "tall.mp4"
    run("-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=24", "-frames:v", "100", *H264, "-preset", "ultrafast", clip)
    ask, look = {"change": "Make it blue", "people": "same"}, tmp_path / "look.mp4"
    own, small = (change_clip.take(clip.read_bytes(), {**ask, "size": size}, {}) for size in ("own", "720p"))
    assert own["sends"]["job"]["quality"] == "1080p" and "costs less" in " ".join(own["warnings"])
    assert small["sends"]["job"]["quality"] == "720p" and "softer" in " ".join(small["warnings"])
    look.write_bytes(small["sends"]["blob"])
    assert (given.measured(look)["width"], given.measured(look)["height"]) == (720, 1280)
    done = change_clip.finish(clip.read_bytes(), small["sends"]["blob"], {"size": "720p"}, "mp4")
    assert (done["measured"]["width"], done["measured"]["height"], done["measured"]["frames"]) == (1080, 1920, 100)
    wide = tmp_path / "wide.mp4"
    run("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24", "-frames:v", "97", *H264, "-preset", "ultrafast", wide)
    with pytest.raises(given.Unusable, match="another shape"):
        change_clip.finish(clip.read_bytes(), wide.read_bytes(), {"size": "own"}, "mp4")


# --- the measures of the live test ------------------------------------------------------------------------------------------

def test_the_live_test_sees_a_frame_out_of_step_and_a_change_that_nobody_asked_for(films, tmp_path):
    from tools import agent_tool_test as live
    old = frames_of(films["cut"], "smpte170m")
    good = write(tmp_path / "good.mp4", [red(f) for f in old])
    late = write(tmp_path / "late.mp4", [red(old[max(0, n - 1)]) for n in range(120)])
    case = {"args": {}, "touches": 0.2}
    assert live.in_step(films["cut"], good, case)[0] and live.rest_kept(films["cut"], good, case)[0]
    assert not live.in_step(films["cut"], late, case)[0]
    clock, wrong = (write(tmp_path / f"{hour}.mp4", [cv2.putText(np.full((720, 1280, 3), 90, np.uint8), hour, (600, 400), 0, 0.8, (160, 160, 160), 2)] * 13)
                    for hour in ("16.19", "13.48"))
    assert live.rest_kept(clock, clock, {**case, "touches": 1})[0] and not live.rest_kept(clock, wrong, {**case, "touches": 1})[0]
    assert not live.rest_kept(films["cut"], good, {**case, "touches": 0.02})[0]
    tin = [f.copy() for f in old]
    for frame in tin:
        frame[20:170, 200:300] = np.clip(frame[20:170, 200:300] * [0.9, 1.0, 1.08], 0, 255)   # a thing that nobody named is more orange
    tinted = write(tmp_path / "tinted.mp4", [red(f) for f in tin])
    assert not live.rest_kept(films["cut"], tinted, case)[0] and "The colour is not judged" in live.rest_kept(films["cut"], tinted, {**case, "light": True})[1]
    assert live.rest_kept(films["cut"], tinted, {**case, "light": True})[0]
    plain = write(tmp_path / "plain.mp4", [np.full((180, 320, 3), 90, np.uint8)] * 13)
    assert live.rest_kept(plain, plain, case) is None   # nothing to compare, so eyes decide
    assert all(check["id"] in live.MEASURES for check in data_file()["checks"])


def data_file() -> dict:
    import yaml
    return yaml.safe_load(next(p for f in ("packs", "drafts") if (p := ROOT / f / "agent-tools" / f"{SLUG}.yaml").is_file()).read_text(encoding="utf-8"))


def test_the_live_test_counts_what_was_paid_whichever_answer_says_it(monkeypatch, tmp_path):
    """The call that pays may end before the file is ready, and the one that hands it over then says that it charged nothing."""
    from tools import agent_tool_test as live
    (tmp_path / "ws/agent-tools/u_1/jobs").mkdir(parents=True)
    (tmp_path / "ws/agent-tools/u_1/jobs/j_old.json").write_text("{}")
    said = {"did": "x", "warnings": [], "errors": ["broken"]}
    job = {"id": "j_new", "held_usd": 2.325, "usd": None, "model": "m", "creative_id": "1"}
    price = {"state": "estimate", "estimate": {"digest": "d", "rows": [{"credits": 186, "usd": 2.325}]}, **said}
    case, asked = {"id": "a", "file": "a.mp4", "shows": "", "counted": True, "args": {}}, []

    def play(*answers, left=200):
        turns = iter(answers)
        monkeypatch.setattr(live, "call", lambda *args: asked.append(args[3:]) or next(turns))
        return live.one(case, {"slug": "s", "output": {"format": "mp4"}, "checks": []}, tmp_path, tmp_path / "ws", left, "yes")
    getting_ready, working = (3, {"state": "running", **said}), (3, {"state": "running", "job": job, **said})
    finishing, done = (3, {"state": "running", "job": {**job, "usd": 2.325}, **said}), (0, {"state": "done", "job": {**job, "usd": 2.325}, **said})
    row = play(getting_ready, (3, price), working, finishing, done)
    assert (row["charged"], row["quoted"], row["state"]) == (186, 186, "done") and asked[0] == () and asked[2] == ("--approve", "d", "--said", "yes")
    assert play((3, price), (1, {"state": "stopped", "job": job, **said}))["charged"] == 186   # nobody knows, so it counts
    assert play((3, price), (1, {"state": "stopped", "job": {**job, "usd": 0}, **said}))["charged"] == 0
    assert play((0, {"state": "done", "job": {**job, "id": "j_old", "usd": 2.325}, **said}))["charged"] == 0   # paid before
    assert play((3, price), left=100)["state"] == "not run"
