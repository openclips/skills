"""What a colleague's test of three reels on v0.6.2 found (22 December 2026), each fault as it was
before its fix: the wrong workspace, a project's `.env` that a job never saw, captions in another
dialect than the script, words under the interface of the platform, and a film that nobody could find."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import corekit
import pytest

from adapters import audio, env, face, host, network, providers, video_engine
from adapters.providers import openclips_api
from core import data, frames, jobs, timeline, tools, video_verify

BASE = "https://api.example.com"
YES = "Yes, do it."
REAL_RUN = subprocess.run
LOCAL_SPAWN = host.Local.spawn   # the real one: every test runs with one that refuses to start a worker


class Hosted:
    """The service with several workspaces: `credits` is what a key can spend in each, by its id."""

    def __init__(self, credits: dict[int, int], balance: dict[int, int] | None = None, meta: int | None = None):
        self.credits, self.balance, self.meta = credits, balance or credits, meta
        self.calls: list[tuple[str, str]] = []
        self.silent: set[int] = set()

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        path = url.removeprefix(BASE)
        self.calls.append((method, path))
        if path == "/api/auth/me/":
            return self._say({"workspaces": [{"id": n, "name": f"Team {n}", "tokenBalance": self.balance[n],
                                              "hasAccessToken": n == self.meta} for n in self.credits]})
        if path.endswith("/tokens/balance/"):
            n = int(path.split("/")[3])
            if n in self.silent:
                raise TimeoutError("timed out")
            return self._say({"workspaceId": n, "tokenBalance": self.balance[n], "apiSpendable": self.credits[n]})
        if path.endswith("/preview_cost/"):
            return self._say({"tokenCost": 16, "currentBalance": 900, "sufficient": True})
        if "/generate/" in path:
            return self._say({"id": 7, "actionStatus": "processing"})
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()

    def asked(self, part: str) -> list[str]:
        return [path for _, path in self.calls if part in path]


@pytest.fixture
def hosted(monkeypatch, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": BASE})
    openclips_api.clear_cache()

    def start(*args, **kwargs):
        openclips_api.clear_cache()
        fake = Hosted(*args, **kwargs)
        monkeypatch.setattr(network, "request", fake)
        return fake
    yield start
    openclips_api.clear_cache()


def _picked() -> str:
    base, headers = openclips_api._auth()
    return openclips_api.discover_workspace(headers, base)


# --- the workspace that pays ---------------------------------------------------------------------

def test_a_linked_meta_account_does_not_make_an_empty_workspace_pay(hosted):
    hosted({1: 0, 2: 5000, 3: 0}, meta=1)
    assert _picked() == "2"


def test_what_a_key_can_spend_beats_a_larger_balance_that_it_cannot(hosted):
    fake = hosted({1: 0, 2: 40}, balance={1: 9000, 2: 40})
    assert _picked() == "2" and len(fake.asked("/tokens/balance/")) == 2
    _picked()
    assert len(fake.asked("/auth/me/")) == 1                   # found once


def test_one_workspace_with_credits_needs_no_look_at_the_others(hosted):
    fake = hosted({1: 0, 2: 40, 3: 0})
    assert _picked() == "2" and not fake.asked("/tokens/balance/")


def test_a_balance_that_did_not_answer_is_looked_at_again_soon(hosted, monkeypatch):
    fake = hosted({1: 10, 2: 700}, balance={1: 10, 2: 700})
    fake.silent = {2}
    assert _picked() == "1"                                    # the only one that is known to pay
    fake.silent = set()
    assert _picked() == "1"                                    # it stands for a minute
    monkeypatch.setattr(openclips_api, "PICK_AGAIN_S", 0.0)
    openclips_api.clear_cache()
    fake.silent = {2}
    assert _picked() == "1"
    fake.silent = set()
    assert _picked() == "2"


def test_a_403_that_waits_for_a_payment_names_the_workspace_and_the_others(hosted):
    hosted({1: 0, 2: 5000}, balance={1: 900, 2: 5000})
    _picked()
    base, headers = openclips_api._auth()
    locked = network.HttpError(403, f"{BASE}/x", json.dumps(
        {"detail": "This model unlocks with your first purchase.", "code": "plan_feature_required"}))
    said = str(openclips_api._refused(locked, base, headers, "1"))
    assert 'the OpenClips workspace "Team 1" (1), where an API key can spend 0 credits' in said
    assert '"Team 1" (1)' in said and "OPENCLIPS_WORKSPACE_ID" in said
    other = str(openclips_api._refused(network.HttpError(403, f"{BASE}/x", '{"detail": "no permission"}'), base, headers, "1"))
    assert "workspace" not in other.replace(BASE, "")          # another 403 stays in the service's own words


# --- the question before money, and the job after it ---------------------------------------------

ITEM = {"id": "img1", "job": "image", "shape": "1:1", "model": "openclips-image", "seen": "A ceramic mug on an oak table."}


class Desk:
    def __init__(self, folder: Path, **account):
        self.top = corekit.stage(folder)
        self.account = self.call("account", action="create", name="Report", language="en", **account)["account"]
        self.board = self.call("style", action="fork", account=self.account, pack="plain")["board"]["id"]
        self.ws = self.top.for_account(self.account)

    def call(self, tool, /, **args):
        return tools.call(self.top, tool, args)

    def picture(self):
        out = self.call("plan", action="check", account=self.account, plan={
            "version": 1, "kind": "static", "format": "plain-picture", "board": self.board, "sizes": ["instagram/post-square"],
            "items": [ITEM, {"id": "p1", "job": "panel", "refs": ["img1"]}]})
        assert out["ok"], out["errors"]
        return out

    def pay(self, out, **more):
        return self.call("generate", account=self.account, run=out["run"]["id"],
                         approve={"estimate": out["estimate"]["digest"], "said": YES, **more})


@pytest.mark.live_prices
def test_the_question_names_the_workspace_and_the_others_that_can_pay(hosted, tmp_path):
    hosted({1: 300, 2: 5000, 3: 0}, balance={1: 300, 2: 5000, 3: 80})
    out = Desk(tmp_path / "ws").picture()
    asked = out["next"]["ask"]
    assert 'It is paid from the OpenClips workspace "Team 2" (2).' in asked
    assert 'can also pay from "Team 1" (1)' in asked and "Team 3" not in asked


@pytest.mark.live_prices
def test_another_workspace_makes_another_estimate_and_needs_another_yes(hosted, tmp_path, monkeypatch):
    fake = hosted({1: 300, 2: 5000})
    desk = Desk(tmp_path / "ws")
    first = desk.picture()
    monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "1")
    refused = desk.pay(first)
    assert not refused["ok"] and not fake.asked("/generate/registry_proxy/7") and "workspace 1." in refused["next"]["ask"]
    assert not [path for path in fake.asked("/generate/") if "preview_cost" not in path]


@pytest.mark.live_prices
def test_a_job_pays_from_the_workspace_of_its_yes(hosted, tmp_path, monkeypatch):
    fake = hosted({1: 300, 2: 5000})
    desk = Desk(tmp_path / "ws")
    out = desk.picture()
    assert desk.pay(out)["ok"]
    (job,) = jobs.records(desk.ws, f"runs/{out['run']['id']}")
    assert job["quote"]["workspace"]["id"] == "2"
    # The worker is a process of its own: it finds nothing in its cache, and the credits have moved since.
    openclips_api.clear_cache()
    fake.credits, fake.calls = {1: 9000, 2: 10}, []
    openclips_api.submit(data.model(job["model"]), job["request"], desk.ws.root, job["quote"])
    paid = [path for path in fake.asked("/generate/") if "preview_cost" not in path]
    assert paid and all(path.startswith("/api/workspaces/2/") for path in fake.asked("/generate/"))
    with pytest.raises(providers.Refused, match="names no valid workspace"):
        openclips_api._payer_id({"workspace": {"id": "2/../1"}}, {}, BASE)


@pytest.mark.live_prices
def test_a_threshold_does_not_choose_between_workspaces(hosted, tmp_path):
    hosted({1: 300, 2: 5000})
    desk = Desk(tmp_path / "ws", auto_approve_under=5.0)
    out = desk.call("generate", account=desk.account, run=desk.picture()["run"]["id"])
    assert any("it is open which workspace pays" in str(said) for said in out["warnings"])
    hosted({1: 0, 2: 5000})
    desk = Desk(tmp_path / "one", auto_approve_under=5.0)
    out = desk.call("generate", account=desk.account, run=desk.picture()["run"]["id"])
    assert any("Auto-approved" in str(said) for said in out["warnings"])


@pytest.mark.live_prices
def test_without_a_key_no_workspace_is_looked_for(monkeypatch, only_keys, tmp_path):
    only_keys({})
    monkeypatch.setattr(network, "request", lambda *_, **__: pytest.fail("the network was opened"))
    ask = {"item": "img1", "take": "r1-a", "kind": "image", "model": "openclips-image", "makes": "runs/r_1/raw/img1",
           "job": {"prompt": "A mug.", "shape": "1:1"}}
    estimate, _ = jobs.quote(corekit.stage(tmp_path / "ws"), "runs/r_00000001", [ask], jobs.Asking())
    assert "workspace" not in estimate["rows"][0]


@pytest.mark.live_prices
def test_a_workspace_that_could_not_be_found_pays_nothing(hosted, tmp_path, monkeypatch):
    fake = hosted({1: 300, 2: 5000})
    desk = Desk(tmp_path / "ws", auto_approve_under=5.0)
    monkeypatch.setattr(openclips_api, "discover_workspace", lambda *_, **__: (_ for _ in ()).throw(TimeoutError("timed out")))
    out = desk.picture()
    assert "could not be found, so nothing can be paid yet" in out["next"]["ask"] and out["estimate"]["rows"][0]["workspace"] == {"id": ""}
    assert not [job for job in jobs.records(desk.ws, f"runs/{out['run']['id']}")], "no threshold pays it"
    told = {"credits": 16, "workspace": {"id": ""}}
    with pytest.raises(providers.Refused, match="nothing was sent and nothing was spent"):
        openclips_api._payer_id(told, {}, BASE)
    assert not [path for path in fake.asked("/generate/") if "preview_cost" not in path]


@pytest.mark.live_prices
def test_the_workspace_of_the_last_answer_stays_while_it_can_pay(hosted, tmp_path):
    fake = hosted({1: 290, 2: 300})
    desk = Desk(tmp_path / "ws")
    out = desk.picture()
    assert out["estimate"]["rows"][0]["workspace"]["id"] == "2"
    openclips_api.clear_cache()                       # another process, such as the next command in a shell
    fake.credits = {1: 290, 2: 284}                   # the run's own first job was paid
    fake.balance = dict(fake.credits)
    assert desk.pay(out)["ok"], "the same yes still fits"
    openclips_api.clear_cache()
    fake.credits = {1: 290, 2: 0}
    fake.balance = {1: 290, 2: 50}
    assert openclips_api.payer(openclips_api.time.monotonic() + 5, "2")["id"] == "1", "it does not stay when it cannot pay any more"


@pytest.mark.live_prices
def test_a_balance_that_did_not_answer_leaves_it_open_who_pays(hosted):
    fake = hosted({1: 300, 2: 5000})
    fake.silent = {2}
    who = openclips_api.payer(openclips_api.time.monotonic() + 5)
    assert who["id"] == "1" and who["unsure"] and "Not every workspace of the key answered" in openclips_api.payer_said(who)
    assert jobs.undecided({"rows": [{"pays": True, "workspace": who}]})
    assert not jobs.undecided({"rows": [{"pays": True, "workspace": {"id": "1"}}, {"pays": False, "workspace": who}]})


def test_every_workspace_with_credits_is_asked(hosted):
    hosted({n: 0 for n in range(1, 11)} | {11: 7}, balance={n: 1000 - n for n in range(1, 12)})
    assert _picked() == "11"


@pytest.mark.live_prices
def test_a_locked_model_says_where_it_was_asked_in_the_question_and_in_the_worker(hosted, tmp_path, monkeypatch):
    fake = hosted({1: 300, 2: 5000})
    body = {"detail": "This model unlocks with your first purchase.", "code": "plan_feature_required"}
    answer = fake.__class__.__call__

    def locked(self, method, url, **more):
        return self._say(body, 403) if "/generate/" in url else answer(self, method, url, **more)
    monkeypatch.setattr(Hosted, "__call__", locked)
    ask = Desk(tmp_path / "ws").picture()["next"]["ask"]
    assert "the service answered 403: This model unlocks with your first purchase." in ask and '"Team 2" (2), where an API key can spend 5000' in ask
    openclips_api.clear_cache()                       # the worker has looked for no workspace
    told = {"workspace": {"id": "2", "name": "Team 2", "or": [{"id": "1", "name": "Team 1"}]}}
    base, headers = openclips_api._auth()
    said = str(openclips_api._refused(network.HttpError(403, f"{BASE}/x", json.dumps(body)), base, headers, "2", told))
    assert '"Team 2" (2)' in said and '"Team 1" (1)' in said


@pytest.mark.live_prices
def test_the_training_of_an_avatar_is_paid_from_the_workspace_of_its_yes(hosted, tmp_path, monkeypatch):
    from adapters import library
    hosted({1: 300, 2: 5000})
    monkeypatch.setattr(openclips_api, "avatar_training_price", lambda **_: {"credits": 25, "usd": 0.3125, "basis": "live"})
    photo = tmp_path / "ana.png"
    photo.write_bytes(corekit.png((40, 80, 120), size=600))
    wanted = {"name": "Ana", "element_type": "character", "files": [str(photo)], "train_avatar": True, "rights_attested": True}
    first = library.preview_register(**wanted)
    assert 'paid from the OpenClips workspace "Team 2" (2)' in first["note"] and '"Team 1" (1)' in first["note"] and jobs.undecided(first)
    monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "1")
    assert library.preview_register(**wanted)["digest"] != first["digest"]
    went = []

    def stop(base, headers, ws_id, *_):
        went.append(ws_id)
        raise RuntimeError("far enough")
    monkeypatch.setattr(openclips_api, "upload_creative", stop)
    with pytest.raises(RuntimeError, match="far enough"):
        library.register_asset(**wanted, told=first["rows"][0])
    assert went == ["2"]


def test_a_task_that_a_person_found_is_looked_for_where_it_was_paid(hosted):
    hosted({1: 300, 2: 10})
    _picked()
    model = data.model("openclips-image")
    record = {"model": "openclips-image", "request": {}, "handle": None, "quote": {"workspace": {"id": "2"}}}
    assert jobs._found(openclips_api, model, record, "101") == {"creative_id": "101", "workspace_id": "2"}
    assert jobs._found(openclips_api, model, record, "9:101") == {"creative_id": "101", "workspace_id": "9"}


# --- a job reads the settings of the project that it came from -----------------------------------

def test_no_and_is_not_stay_two_words(tmp_path):
    items = [{"id": "take", "job": "video", "says": "On nije zna."}, {"id": "words", "job": "speech", "ref": "take"}]
    assert _shown(tmp_path, "on ne zna", items).split()[1] == "ne"


def test_a_worker_reads_the_env_file_of_the_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    (project / ".env").write_text("OPENCLIPS_WORKSPACE_ID=777\n")
    started = {}
    monkeypatch.setattr(host, "subprocess", type("Quiet", (), {"DEVNULL": subprocess.DEVNULL, "Popen": staticmethod(
        lambda args, **kwargs: started.update(kwargs))}))
    monkeypatch.setattr(env, "ROOT", env._DEFAULT_ROOT)
    monkeypatch.chdir(project)
    monkeypatch.setenv("OPENCLIPS_ENV_FILE", "settings/keys.env")
    LOCAL_SPAWN(host.Local(tmp_path / "ws"), "j_00000001")
    assert started["env"]["OPENCLIPS_ENV_FILE"] == str(project / "settings" / "keys.env")
    assert started["cwd"] == host.HOME and '"777"' not in json.dumps({k: v for k, v in started["env"].items() if k not in os.environ})
    # Only what the parent handed over, and no file of the developer's own: neither their home, nor the checkout's `.env`.
    told = {k: v for k, v in started["env"].items() if k in (env.PROJECT_ENV, env.STARTED_ENV, "PATH")}
    clean = {**told, "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)}
    got = REAL_RUN([sys.executable, "-c", "from adapters import env; env._DEFAULT_ROOT = env.ROOT = env.Path('/nowhere'); "
                    "print(env.get('OPENCLIPS_WORKSPACE_ID'))"], cwd=host.HOME, env=clean, capture_output=True, text=True)
    assert got.stdout.strip() == "777", got.stderr


# --- the words of a caption ----------------------------------------------------------------------

def _heard(text: str) -> list[dict]:
    return [{"word": word, "start": round(n * 0.4, 2), "end": round(n * 0.4 + 0.3, 2)} for n, word in enumerate(text.split())]


def _shown(tmp_path, heard: str, items: list[dict], **spec) -> str:
    ws = corekit.stage(tmp_path / "ws")
    path = ws.path("runs", "r_00000001", "raw", "words.json")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"words": _heard(heard)}))
    rows = {"words": {"job": "speech", "file": "raw/words.json"}}
    words, _, _ = timeline._resolve_speech_and_anchors(ws, "r_00000001", {"items": items, **spec}, rows)
    assert words == timeline._load_speech_words(ws, "r_00000001", {"items": items, **spec}, rows)[0]
    return " ".join(word["word"] for word in words)


LINE = "Stabilna patika drži cijelom dužinom stopala."


@pytest.mark.parametrize("line, heard", [
    (LINE, "Stabilna patika drži celom dužinom stopala"),
    ("Ovo je mlijeko za vrijeme ljeta.", "Ovo je mleko za vreme leta"),      # two in a row used to drop the whole line
    ("Uvijek lijepo i bijelo.", "Uvek lepo i belo"),
    ("I love Maybelline mascara today.", "I love maybe lean mascara today"),
])
def test_captions_of_a_generated_voice_show_the_words_of_the_script(tmp_path, line, heard):
    items = [{"id": "vo", "job": "voice", "text": line}, {"id": "words", "job": "speech", "ref": "vo"}]
    assert _shown(tmp_path, heard, items) == line


def test_a_presenter_that_a_voice_drives_says_that_line_too(tmp_path):
    items = [{"id": "vo", "job": "voice", "text": LINE}, {"id": "host", "job": "presenter", "audio_ref": "vo"},
             {"id": "words", "job": "speech", "ref": "host"}]
    assert _shown(tmp_path, "Stabilna patika drži celom dužinom stopala", items) == LINE


def test_a_filmed_line_keeps_what_was_said_and_the_dialect_of_the_script(tmp_path):
    items = [{"id": "take", "job": "video", "says": LINE}, {"id": "words", "job": "speech", "ref": "take"}]
    assert _shown(tmp_path / "a", "Stabilna patika drži celom dužinom stopala", items) == LINE
    said = _shown(tmp_path / "b", "Stabilna čarapa drži celom dužinom stopala", items)
    assert said == LINE.replace("patika", "čarapa")            # another word is another word
    ad_lib = "Free shipping on every order you make today with us"
    items[0]["says"] = "A surprise offer on every order you make today with us."
    assert "surprise" not in _shown(tmp_path / "c", ad_lib, items)


def test_a_part_that_was_trimmed_out_stays_out(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    path = ws.path("runs", "r_00000001", "raw", "words.json")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"words": _heard("Prva recenica ostaje Druga recenica je otsecena Treca recenica ostaje")}))
    items = [{"id": "vo", "job": "voice", "text": "Prva rečenica ostaje. Druga rečenica je odsječena. Treća rečenica ostaje."},
             {"id": "words", "job": "speech", "ref": "vo"}]
    cuts = [{"source": "vo.wav", "src_in": 0.0, "src_out": 1.2, "at": 0.0, "duration_s": 1.2},
            {"source": "vo.wav", "src_in": 2.8, "src_out": 4.0, "at": 1.2, "duration_s": 1.2}]
    words, _, _ = timeline._resolve_speech_and_anchors(ws, "r_00000001", {"items": items}, {"words": {"job": "speech", "file": "raw/words.json"}}, trim_cuts=cuts)
    assert " ".join(word["word"] for word in words) == "Prva rečenica ostaje. Treća rečenica ostaje."


def test_a_direction_to_the_voice_is_no_caption(tmp_path):
    items = [{"id": "vo", "job": "voice", "text": "[whispers] Come closer. [short pause] Now look at [2026]."}, {"id": "words", "job": "speech", "ref": "vo"}]
    assert _shown(tmp_path, "Come closer now look at 2026", items) == "Come closer. Now look at [2026]."


def test_words_given_by_hand_stay_as_they_are(tmp_path):
    items = [{"id": "vo", "job": "voice", "text": LINE}, {"id": "words", "job": "speech", "ref": "vo"}]
    own = _heard("Moje riječi")
    assert _shown(tmp_path, "celom", items, words=own) == "Moje riječi"


# --- where the words of a film stand, and how they look ------------------------------------------

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


@pytest.mark.parametrize("name", ["720x1280", "1080x1920", "480x854"])
def test_a_tall_film_in_bare_pixels_keeps_its_words_where_every_channel_is_free(name):
    size = frames.video_size(name)
    width, height = size["px"]
    left, top, right, bottom = size["safe"]
    feeds = [data.size(one) for one in data.sizes() if data.size(one)["shape"] == "9:16"]
    assert feeds and left == width - right
    for feed in feeds:
        w, h, (l, t, r, b) = *feed["px"], feed["safe"]
        assert left / width >= l / w - 0.002 and right / width <= r / w + 0.002
        assert top / height >= t / h - 0.002 and bottom / height <= b / h + 0.002
    assert size["visual_stage"][3] - size["visual_stage"][1] > bottom - top     # a chart may use more room than words


def test_other_sizes_stay_as_they_are():
    for name in ("instagram/reel", "tiktok/video", "720x720", "1280x720"):
        assert frames.video_size(name) == frames.size(name)
    assert frames.size("720x1280")["safe"] == [36, 36, 684, 1244]                # a still picture keeps the kit's margin
    assert frames.video_size("no/such") is None


def _captions(**more) -> list[dict]:
    manner = {"captions": {"enabled": True, "words_per_block": 3, "position": "upper-safe"}}
    return timeline._compile_captions({"words": _heard("Prva linija je ovdje a druga linija je tamo")}, manner, {}, width=720, height=1280,
                                      safe=[113, 180, 607, 833], **more)


def test_a_caption_gives_way_to_the_hook_at_the_top():
    first, *_, last = _captions(top_words=[(0.0, 1.5)])
    assert first["position"]["anchor"] == "lower-safe" and first["position"]["y"] > 700
    assert last["position"]["anchor"] == "upper-safe" and last["position"]["y"] < 300
    assert {cue["position"]["anchor"] for cue in _captions()} == {"upper-safe"}


@pytest.mark.parametrize("style, lone", [("italic", True), ("normal", False)])
def test_a_caption_with_no_keyword_is_not_set_in_a_thin_italic(tmp_path, style, lone):
    face_ = {"family": "Baskervville", "style": style, "file": "baskervville-italic.ttf"}
    doc = {"canvas": {"width": 720, "height": 1280, "fps": 30}, "duration_s": 2.0, "fonts": {"display": face_},
           "tracks": {"visuals": [], "beats": [], "captions": [{"text": "drzi cijelom", "start": 0.0, "end": 1.5, "ground": "none",
                                                                "stress": "accent", "weight": 760, "font_px": 43}]}}
    page = video_engine._build_hyperframes_html(doc)
    assert ('.cap.bare:not([data-motion="calm"]):not(:has(.cap-stress-accent)):not(:has(.cap-stress-chip)) > span { font-family: "Inter"' in page) is lone


# --- a file that an answer names, the products, and a silent track -------------------------------

def test_review_finds_the_film_by_the_path_that_render_gives(tmp_path, monkeypatch):
    from core.steps import account
    top = corekit.stage(tmp_path / "ws")
    acc = tools.call(top, "account", {"action": "create", "name": "Report", "language": "en"})["account"]
    film = top.for_account(acc).path("runs", "r_1", "out", "film.mp4")
    film.parent.mkdir(parents=True)
    film.write_bytes(b"film")
    read = []

    def reads(source, *, reference_path=None, **_):
        read.append((source, reference_path))
        raise RuntimeError("far enough")
    monkeypatch.setattr(account.adapter_video_lab, "review_video", reads)
    for named in ("runs/r_1/out/film.mp4", f"accounts/{acc}/runs/r_1/out/film.mp4", str(film)):
        out = tools.call(top, "account", {"action": "scout", "sub_action": "review", "account": acc,
                                          "payload": {"source": named, "reference": named, "telemetry_only": True}})
        assert out["errors"][0]["rule"] == "far enough", out["errors"]
        assert all(Path(one).samefile(film) for one in read.pop())
    outside = tools.call(top, "account", {"action": "scout", "sub_action": "review", "account": acc,
                                          "payload": {"source": "../secret.mp4", "telemetry_only": True}})
    assert outside["errors"][0]["rule"] == "video file not found" and not read


def test_the_products_of_the_workspace_are_listed_and_one_that_fails_says_so(monkeypatch, only_keys, tmp_path):
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": BASE})
    openclips_api.clear_cache()
    asked, broken = [], []

    def service(method, url, **_):
        asked.append(url)
        if "/products/" in url and broken:
            return 500, {}, b'{"detail": "down"}'
        body = {"workspaces": [{"id": 7}]} if url.endswith("/auth/me/") else {"items": [], "total": 0}
        if "/products/" in url:
            body = {"total": 31, "items": [{"id": 5, "name": "Dropset 4", "imageUrls": ["https://cdn.example.com/1.jpg"] * 9}]}
        return 200, {}, json.dumps(body).encode()
    monkeypatch.setattr(network, "request", service)
    top = corekit.stage(tmp_path / "ws")
    out = tools.call(top, "cast", {"action": "list", "payload": {"search": "Dropset 4"}})
    assert out["ok"] and "31 product(s)" in out["did"] and out["remote"]["products"][0]["name"] == "Dropset 4"
    assert len(out["remote"]["products"][0]["image_urls"]) == 3 and "image_urls" in out["next"]["why"]
    assert any("/products/" in url and "search=Dropset%204" in url for url in asked)
    broken.append(True)
    out = tools.call(top, "cast", {"action": "list"})
    assert out["ok"] and any("products could not be read" in str(said) for said in out["warnings"])
    openclips_api.clear_cache()


@needs_ffmpeg
def test_a_silent_track_does_not_stop_a_film(tmp_path):
    with wave.open(str(tmp_path / "quiet.wav"), "wb") as quiet:
        quiet.setnchannels(2), quiet.setsampwidth(2), quiet.setframerate(48000), quiet.writeframes(b"\0" * 4 * 48000)
    made = audio.loudnorm(tmp_path / "quiet.wav", tmp_path / "out" / "mix.wav")
    assert made["measured_i"] is None
    with wave.open(made["file"]) as out:
        assert out.getframerate() == audio.SR and out.getnframes() / out.getframerate() == pytest.approx(1.0, abs=0.05)


# --- what verify says of a finished film ---------------------------------------------------------

def _film(path: Path, ground: str) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={ground}:s=360x640:d=2:r=10", "-pix_fmt", "yuv420p",
                    str(path)], check=True, capture_output=True, stdin=subprocess.DEVNULL)
    return path


def _doc(y=400, **cue) -> dict:
    return {"canvas": {"width": 360, "height": 640, "safe": [56, 90, 304, 416]},
            "tracks": {"captions": [{"text": "cijelom", "start": 0.2, "end": 1.4, "font_px": 21, "ground": "none", "position": {"y": y}, **cue}]}}


@needs_ffmpeg
def test_verify_names_captions_that_are_lost_over_the_picture(tmp_path):
    bright, dark = _film(tmp_path / "bright.mp4", "0xf0eee8"), _film(tmp_path / "dark.mp4", "0x202020")
    (said,) = video_verify.words_out_of_reach_warnings("film", bright, _doc())
    assert "hard to read" in said and "0.8 s" in said and "caption_ground" in said
    assert not video_verify.words_out_of_reach_warnings("film", dark, _doc())
    assert not video_verify.words_out_of_reach_warnings("film", bright, _doc(ground="outline"))
    assert not video_verify.words_out_of_reach_warnings("film", bright, {**_doc(), "surface": "light"})
    (said,) = video_verify.words_out_of_reach_warnings("film", dark, _doc(y=560))
    assert "outside of the safe box" in said


def test_verify_measures_the_eyes_of_a_filmed_speaker_and_asks_about_the_takes(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    items = [{"id": "one", "job": "video", "says": "Hi."}, {"id": "two", "job": "video", "says": "Bye."}, {"id": "macro", "job": "video"}]
    monkeypatch.setattr(video_verify.files, "plan", lambda *_: {"items": items})
    monkeypatch.setattr(video_verify.files, "manifest", lambda *_: {"rows": [{"item": i["id"], "file": f"raw/{i['id']}.mp4"} for i in items]})
    doc = {"tracks": {"visuals": [{"source": f"runs/r_1/raw/{name}.mp4", "start": at, "end": at + 4.0}
                                  for name, at in (("one", 0.0), ("macro", 4.0), ("two", 8.0))]}}
    seen = {}

    def audit(path, *, framing_spans):
        seen["modes"] = [face._span_mode_at(at, framing_spans, default="full") for at in (1.0, 5.0, 9.0, 13.0)]
        return {"eye_ratios": seen["ratios"]}
    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "audit_video_eyes", audit)
    seen["ratios"] = [0.41, 0.41, 0.42, 0.75, 0.40]                # one frame is a macro of an eye
    (said,) = video_verify.speaking_eyes_warnings(ws, "r_1", "film", tmp_path / "film.mp4", doc)
    assert seen["modes"] == ["full", "off", "full", "off"] and "41%" in said and "higher in the frame" in said
    seen["ratios"] = [0.32, 0.33, 0.33, 0.75, 0.32]
    assert not video_verify.speaking_eyes_warnings(ws, "r_1", "film", tmp_path / "film.mp4", doc)
    assert "Between the takes" in video_verify.takes_question(ws, "r_1", "film", doc)
    doc["tracks"]["visuals"] = doc["tracks"]["visuals"][:1]
    assert "Between the takes" not in video_verify.takes_question(ws, "r_1", "film", doc)
    items.clear()
    assert video_verify.takes_question(ws, "r_1", "film", doc) is None
