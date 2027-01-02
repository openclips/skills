"""`upscale-image` (ADR-0017): a price that is worked out from the file, and the same picture back in its new size."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import given, network, upscale
from adapters.providers import openclips_api
from core import agent_tools, cli, data, jobs
from tests import corekit
from tests.corekit import ROOT

IMAGE = "upscale-image"


def there(slug: str) -> bool:
    return any((ROOT / folder / "agent-tools" / f"{slug}.yaml").is_file() for folder in ("packs", "drafts"))


pytestmark = pytest.mark.live_prices
YES = "yes, make it larger (yes, do it)"


def run(*words) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, stdin=subprocess.DEVNULL, capture_output=True)


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, Path]:
    """Small clips that move and sound: one as people have it, and one that is 1080 on its short side already."""
    folder = tmp_path_factory.mktemp("films")
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    out = {name: folder / f"{name}.mp4" for name in ("small", "mute", "large", "fast")}
    run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24", *tone, "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", out["small"])
    run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24", "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", out["mute"])
    run("-f", "lavfi", "-i", "color=gray:size=1920x1080:rate=5", "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", out["large"])
    run("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=60", "-t", "1.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", out["fast"])
    return out


class Service:
    """The hosted service for the two models. It enlarges what it gets, and says each price by its own sum."""

    def __init__(self, folder: Path):
        self.folder, self.paid, self.quotes, self.uploads, self.library = folder, [], [], [], []
        self.price, self.measuring, self.short = None, 0, 0.0

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/enhance_proxy/preview_cost/"):
            self.quotes.append(body)
            if self.measuring:
                self.measuring -= 1
                return self._say({"detail": "The source is still being measured", "code": "source_unmeasured"}, 400)
            return self._say({"tokenCost": self.price, "currentBalance": 900, "sufficient": True, "upTo": False})
        if url.endswith("/enhance_proxy/"):
            self.paid.append(body)
            return self._say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/in", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        if url.endswith("/generated_creatives/") and method == "POST":
            self.library.append(body)
            return self._say({"id": 501})
        if "/generated_creatives/" in url:
            kind = "video" if "resolution" in self.paid[-1]["params"] else "image"
            return self._say({"actionStatus": "success", f"{kind}Url": f"https://cdn.example.com/{kind}"})
        if url == "https://cdn.example.com/image":
            params = self.paid[-1]["params"]
            picture = cv2.imdecode(np.frombuffer(self.uploads[-1], np.uint8), cv2.IMREAD_COLOR)
            return 200, {}, cv2.imencode(".png", cv2.resize(picture, (params["outputWidth"], params["outputHeight"])))[1].tobytes()
        if url == "https://cdn.example.com/video":
            old, new = self.folder / "sent.mp4", self.folder / "made.mp4"
            old.write_bytes(self.uploads[-1])
            seen = given.measured(old)
            wide = round(1080 * seen["width"] / seen["height"] / 2) * 2
            run("-i", old, "-vf", f"scale={wide}:1080,drawbox=x=iw-20:y=0:w=20:h=ih:color=white:t=fill,drawbox=x=0:y=ih-20:w=iw:h=20:color=black:t=fill", *(["-t", str(self.short)] if self.short else []), "-c:v", "libx264", "-preset", "ultrafast",
                "-pix_fmt", "yuv420p", "-af", "volume=0.1", new)
            return 200, {}, new.read_bytes()
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()


class Desk:
    def __init__(self, folder: Path, service: Service):
        self.service, self.ws, self.home = service, corekit.stage(folder / "ws"), folder / "home"
        self.home.mkdir()

    def call(self, path, **args):
        slug = args.pop("slug", IMAGE)
        if not there(slug):
            pytest.skip(f"{slug} is not in this repository")
        return agent_tools.call(self.ws, slug, {"input": str(path), **args}, wait_s=20.0)

    def buy(self, path, **args):
        asked = self.call(path, **args)
        assert asked["state"] == "estimate", asked
        if self.service.price is None:
            self.service.price = asked["estimate"]["rows"][0]["credits"]
        return self.call(path, approve=asked["estimate"]["digest"], said=YES, **args)

    def photo(self, name="photo.jpg", size=(400, 300)) -> Path:
        noise = np.random.default_rng(3).integers(0, 255, (size[1] // 20, size[0] // 20, 3), np.uint8)
        path = self.home / name
        cv2.imwrite(str(path), cv2.resize(noise, size, interpolation=cv2.INTER_CUBIC))
        return path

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


# --- the price is worked out from the file, and no file leaves ---------------------------------------------


def test_the_price_of_a_picture_goes_by_its_new_size(desk):
    out = desk.call(desk.photo(), size="4k")
    assert out["estimate"]["rows"][0]["credits"] == 21
    assert out["warnings"] == [told(IMAGE)] and "stays unreadable" in out["next"]["ask"]   # said before the money, by the command and not by the agent
    record = data.model("topaz-image-enhance")
    large = {"params": {"outputWidth": 6000, "outputHeight": 4500}}
    assert openclips_api.cost(record, large)["credits"] == 41


def test_a_higher_price_with_the_file_stops_before_it_is_paid_and_is_asked_next(desk):
    path, desk.service.price = desk.photo(), 34
    out = desk.buy(path)
    assert agent_tools.code(out) == 1 and desk.service.paid == [] and "nothing was charged" in out["did"]
    again = desk.call(path)
    assert again["estimate"]["rows"][0]["credits"] == 34
    assert desk.call(path, approve=again["estimate"]["digest"], said=YES)["state"] == "done" and len(desk.service.paid) == 1


# --- a clip ------------------------------------------------------------------------------------------------


def told(slug: str) -> str:
    return data.agent_tool(slug)["limits"]["with_price"]


# --- a picture ----------------------------------------------------------------------------------------------

def test_a_picture_keeps_its_shape_and_its_kind_and_the_setting_reaches_the_model(desk):
    path = desk.photo(size=(401, 300))
    out = desk.buy(path, size="2k")
    made = cv2.imread(out["files"][0])
    assert Path(out["files"][0]).name == "photo-2k.jpg" and made.shape[0] == 1440 and abs(made.shape[1] / 1440 - 401 / 300) < 0.005
    params = desk.service.paid[0]["params"]
    assert params["model"] == "Text Refine" and params["faceEnhancement"] is False and params["cropToFill"] is True and params["outputHeight"] == 1440
    desk.buy(path, size="2k", detail="sharp")
    assert desk.service.paid[1]["params"]["model"] == "Low Resolution V2"
    assert desk.call(path, size="2k", detail="faithful")["state"] == "done" and len(desk.service.paid) == 2   # naming a default is the same call


def test_a_part_that_was_drawn_anew_is_measured(desk):
    picture = cv2.imread(str(desk.photo()))
    same = cv2.resize(picture, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    other = same.copy()
    other[400:700, 600:900] = 255 - other[400:700, 600:900]
    assert upscale.apart(picture, same) < 3 < 20 < upscale.apart(picture, other)


# --- what stops before the price --------------------------------------------------------------------------------

def test_a_file_that_is_large_enough_costs_nothing(desk):
    for path, size, words in ((desk.photo("wide.png", (1920, 1080)), "1080p", "2k or 4k"), (desk.photo("big.png", (3000, 2200)), "4k", "Use the file as it is")):
        out = desk.call(path, size=size)
        assert agent_tools.code(out) == 1 and "already" in out["errors"][0]["rule"] and words in out["errors"][0]["fix"]
    assert desk.service.quotes == [] and desk.service.uploads == []


@pytest.mark.parametrize("name, content, words", [
    ("notes.txt", b"hello there", "not a picture"), ("cut.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 200, "opened as a picture"),
])
def test_a_file_that_does_not_open_is_refused(desk, name, content, words):
    path = desk.home / name
    path.write_bytes(content)
    out = desk.call(path)
    assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"] and desk.service.quotes == []


def test_a_clip_is_refused_and_a_wrong_ending_is_named(desk, films):
    no = desk.call(desk.film(films["small"]))
    assert agent_tools.code(no) == 1 and "clip" in no["errors"][0]["rule"] and "No command here makes a clip larger" in no["errors"][0]["fix"]
    out = desk.call(desk.photo(), output=str(desk.home / "large.mp4"))
    assert out["errors"][0]["field"] == "output" and ".jpg" in out["errors"][0]["fix"] and desk.service.quotes == desk.service.uploads == []


def test_a_picture_that_moves_or_gets_too_large_is_refused_before_a_price(desk):
    from PIL import Image

    frames = [Image.new("RGB", (400, 300), colour) for colour in ("red", "blue")]
    for name in ("moves.webp", "moves.png"):
        frames[0].save(desk.home / name, save_all=True, append_images=frames[1:], duration=100)
        assert "moves" in desk.call(desk.home / name)["errors"][0]["rule"]
    assert "2160 x 72000" in desk.call(desk.photo("strip.jpg", (300, 10000)), size="4k")["errors"][0]["rule"]
    assert desk.service.quotes == desk.service.uploads == []


def test_a_file_that_is_too_heavy_is_refused_before_it_is_read(desk, monkeypatch):
    path = desk.photo()
    monkeypatch.setattr(given, "HEAVIEST", 1000)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("it was read"))
    assert "at most" in desk.call(path)["errors"][0]["rule"]


def test_another_picture_than_the_original_is_said(desk, monkeypatch):
    real = Service.__call__
    monkeypatch.setattr(Service, "__call__", lambda self, method, url, **more: (200, {}, turned(real(self, method, url, **more)[2]))
                        if url.endswith("/image") else real(self, method, url, **more))
    out = desk.buy(desk.photo())
    assert out["state"] == "done" and out["measured"]["apart"] > 20 and any("Compare the two" in one for one in out["warnings"])


def turned(blob: bytes) -> bytes:
    return cv2.imencode(".png", 255 - cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR))[1].tobytes()


def test_a_paid_file_that_cannot_be_finished_here_is_named_with_its_price(desk, monkeypatch):
    path, write, full = desk.photo(), Path.write_bytes, [True]

    def disk(self, blob):
        if full[0] and self.name.endswith(".part") and self.parent == desk.home:
            raise OSError(28, "No space left on device")
        return write(self, blob)
    monkeypatch.setattr(Path, "write_bytes", disk)
    out = desk.buy(path)
    assert agent_tools.code(out) == 1 and "⚡21" in out["did"] and "No space left" in str(out["errors"]) and Path(out["files"][0]).is_file()
    full[0] = False
    assert desk.call(path)["state"] == "done" and len(desk.service.paid) == 1


def test_a_lower_bill_is_not_said_with_the_credits_of_the_quote():
    use = object.__new__(agent_tools._Use)
    assert use._charged({"usd": 0.2625, "quote": {"credits": 21, "usd": 0.2625}}) == "⚡21, $0.26 was charged"
    assert use._charged({"usd": 0.175, "quote": {"credits": 21, "usd": 0.2625}}) == "$0.18 was charged"


@pytest.mark.parametrize("size, right", [((1440, 1080), True), ((1446, 1084), True), ((1300, 975), False), ((1440, 1000), False), ((1080, 1440), False)])
def test_only_the_size_and_the_shape_that_were_asked_for_are_handed_over(size, right):
    old = cv2.imencode(".png", np.full((300, 400, 3), 120, np.uint8))[1].tobytes()
    new = cv2.imencode(".png", np.full((size[1], size[0], 3), 120, np.uint8))[1].tobytes()
    if right:
        done = upscale.finish(old, new, {"size": "1080p"}, "png")
        assert cv2.imdecode(np.frombuffer(done["blob"], np.uint8), 1).shape[:2] == (1080, 1440)
    else:
        with pytest.raises(given.Unusable, match="1440 x 1080 were asked for"):
            upscale.finish(old, new, {"size": "1080p"}, "png")


def test_a_damaged_answer_is_not_blamed_on_the_photo(desk):
    old = desk.photo().read_bytes()
    with pytest.raises(given.Unusable, match="the service sent is damaged"):
        upscale.finish(old, b"\x89PNG broken", {"size": "1080p"}, "jpg")


def test_transparent_parts_and_a_tiny_picture_are_refused_and_a_far_step_is_said(desk):
    clear = np.dstack([np.full((300, 400, 3), 90, np.uint8), np.full((300, 400), 255, np.uint8)])
    clear[:50, :50, 3] = 0
    cv2.imwrite(str(desk.home / "clear.png"), clear)
    assert "transparent" in desk.call(desk.home / "clear.png")["errors"][0]["rule"]
    assert "too few" in desk.call(desk.photo("tiny.png", (60, 60)))["errors"][0]["rule"]
    small, large = {"width": 300, "height": 200}, {"width": 3240, "height": 2160}
    assert "10.8 times larger" in upscale.said_of(small, large, 1.0)[1][0] and upscale.said_of(small, {"width": 600, "height": 400}, 1.0)[1] == []


# --- what a stranger meets, found in the review before the first release ---------------------------------------

def test_the_released_tool_is_offered_without_any_switch(monkeypatch, capsys):
    monkeypatch.delenv(data.DRAFT_TOOLS_ENV, raising=False)
    assert IMAGE in [tool["slug"] for tool in data.agent_tools()]
    assert cli.main([IMAGE, "--help"]) == 0 and "--input" in capsys.readouterr().out
    assert (ROOT / "plugins" / "openclips" / "skills" / IMAGE / "SKILL.md").is_file()


@pytest.mark.parametrize("words", [["upscale_image", "--input", "photo.jpg"], ["upscale-image", "my photo.jpg"], ["upscale_image", "my photo.jpg"], ["upscale_image"]])
def test_a_slip_in_the_command_is_told_the_right_line_and_opens_no_board(words, capsys):
    assert cli.main(words) == 1
    out = json.loads(capsys.readouterr().out)
    assert "openclips upscale-image --input" in out["errors"][0]["fix"] and out["next"]["who"] == "none"
    assert len(words) != 2 or "'my photo.jpg'" in out["errors"][0]["fix"]


def test_the_sharp_setting_says_its_own_risk_before_the_yes_and_the_other_does_not(desk):
    path = desk.photo()
    sharp, plain = desk.call(path, detail="sharp"), desk.call(path)
    assert "can change letters and faces" in sharp["next"]["ask"] and "can change letters and faces" not in plain["next"]["ask"]
    for out in (sharp, plain):
        assert told(IMAGE) in out["next"]["ask"] and "Tell the person the price and every warning" in out["did"]
        assert out["next"]["ask"].index(told(IMAGE)) < out["next"]["ask"].index("After a yes")   # beside the price, not at the end


def test_a_missing_key_says_where_a_command_finds_it(desk, only_keys):
    only_keys({})
    openclips_api.clear_cache()
    fix = desk.call(desk.photo())["errors"][0]["fix"]
    assert "openclips/.env" in fix and "settings of a plugin does not reach" in fix


def test_a_comma_that_tears_a_hosted_call_apart_is_found():
    import yaml

    from tools import agent_tools as made

    assert made._torn([yaml.safe_load("{params: {outputWidth: <1080, 1440 or 2160>}}")]) == ["1440 or 2160>"]
    assert made._torn([step["send"] for step in data.agent_tool(IMAGE)["hosted"]["steps"]]) == []


def test_a_skill_without_its_data_file_is_found(tmp_path):
    from tools import agent_tools as made

    for folder in (made.SOURCE, made.DRAFTS, f"{made.SKILLS}/left-behind", f"{made.SKILLS}/openclips-setup", "config"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "config" / "models.yaml").write_text("models: {}\n")
    assert [fault for fault in made.faults(tmp_path) if "left-behind: this skill is made from no data file" in fault]
    assert not [fault for fault in made.faults(tmp_path) if "openclips-setup" in fault]


@pytest.mark.parametrize("note", [3, 6, 8])
def test_a_photo_that_a_phone_stored_turned_comes_out_upright_with_no_note(desk, note):
    """Its pixels stand as a person sees them, and nothing in the file tells a viewer to turn it again: Safari and Chrome read
    such a note differently."""
    from PIL import Image, ImageOps

    seen = np.zeros((400, 300, 3), np.uint8)   # upright: red above, blue below
    seen[:200], seen[200:] = (255, 0, 0), (0, 0, 255)
    back = {3: Image.Transpose.ROTATE_180, 6: Image.Transpose.ROTATE_90, 8: Image.Transpose.ROTATE_270}[note]
    stored, exif = Image.fromarray(seen).transpose(back), Image.Exif()
    exif[0x0112] = note
    path = desk.home / "phone.jpg"
    stored.save(path, quality=95, exif=exif)
    with Image.open(path) as photo:
        assert ImageOps.exif_transpose(photo).size == (300, 400)
    out = desk.buy(path, size="1080p")
    with Image.open(out["files"][0]) as made:
        assert made.size == (1080, 1440) and made.getexif().get(0x0112, 1) == 1
        assert made.getpixel((540, 200))[0] > 200 > 60 > made.getpixel((540, 200))[2] and made.getpixel((540, 1240))[2] > 200


def test_the_hosted_calls_ask_for_one_side_and_never_for_a_picture_that_lies_on_its_side():
    calls = [step["send"] for step in data.agent_tool(IMAGE)["hosted"]["steps"]] + [data.agent_tool(IMAGE)["price"]["body"]]
    asked = [params for call in calls if (params := call.get("params") if isinstance(call.get("params"), dict) else (call.get("body") or {}).get("params"))]
    assert len(asked) == 2 and all(one["outputFormat"] == "jpeg" and len({"outputWidth", "outputHeight"} & set(one)) == 1 and None not in one.values() for one in asked)

