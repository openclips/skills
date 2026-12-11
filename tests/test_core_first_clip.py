"""The first real clip is prepared (fix 06): a clip that needs what nobody has tried on its
model meets the short test before any yes to the long clip, one command writes the test's result
into the model's record, a clip goes to the account's own id of its model when the host names
one, and a bound picture leaves no larger than the model's record allows. Every provider here is
made up, and the registry is a copy in a scratch folder."""
from __future__ import annotations

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import yaml

from adapters import pictures
from core import data, tools
from tests import corekit
from tests.test_core_clip import MARA, SHOP, SHOTS, TRIED, UNTRIED, YES, _job, clip, plan, spent, still, wait_all  # noqa: F401

import model_test  # the operator's command, from tools/

TEST = {"seconds": 4, "resolution": "480p"}   # the shortest clip of the made-up model, at its lowest quality


def draw(s, asset: dict) -> None:
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **asset})["estimate"]
    out = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset["asset"],
                                    "approve": {"estimate": estimate["digest"], "said": YES}})
    assert out["ok"], out["errors"]
    corekit.work(s.ws)
    item = next(i for i in tools.call(s.ws, "style", {"action": "show", "board": s.board})["items"] if i["id"] == asset["asset"])
    out = tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": asset["asset"], "decision": "approve",
                                     "seen": item["candidates"][-1]["seen"], "said": "to je to"})
    assert out["ok"], out["errors"]


def _set(tmp_path, monkeypatch, faces: str):
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    corekit.figure_layout(tmp_path / "packs")
    assert UNTRIED in corekit.REGISTRY
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.REGISTRY.replace(UNTRIED, faces).replace(
        "takes: {text: {}, pictures: {max: 2}}", "takes: {text: {}, pictures: {max: 2}, faces: any}").replace(
        'makes: {sizes: {"1:1": 1024x1024}, format: png}', 'makes: {sizes: {"1:1": 1024x1024, "16:9": 1024x576}, format: png}'))
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Mara's shop"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, registry=tmp_path / "registry" / "models.yaml")
    draw(s, MARA)
    draw(s, SHOP)
    s.sheets = {name: f"boards/{board}/assets/{name}/default-r1-a.png" for name in ("mara", "shop")}
    easel.sent.clear()
    easel.fetched.clear()
    return s


@pytest.fixture
def set_(tmp_path, monkeypatch):
    return _set(tmp_path, monkeypatch, TRIED)


@pytest.fixture
def untried(tmp_path, monkeypatch):
    return _set(tmp_path, monkeypatch, UNTRIED)


def check(s, plan_: dict, **more) -> dict:
    return tools.call(s.ws, "plan", {"action": "check", "plan": plan_, **more})


def start(s, run: str, estimate: str | None = None, **more) -> dict:
    return tools.call(s.ws, "generate", {"run": run, **({"approve": {"estimate": estimate, "said": YES}} if estimate else {}), **more})


def follow(s, step: dict) -> dict:
    return tools.call(s.ws, step["tool"], step["args"])


def record(s, run: str, *more: str) -> tuple[int, str]:
    """Run the operator's command on the scratch registry. Returns its exit code."""
    return model_test.main(["--workspace", str(s.ws.root), "record", "--run", run, *more])


def faces(s) -> dict:
    return yaml.safe_load(s.registry.read_text())["models"]["loom-1"]


# --- the short test stands before the long clip ----------------------------------------------------------

def test_next_after_the_plan_check_names_the_short_test_first_with_its_own_estimate(untried):
    out = check(untried, plan(untried))

    assert out["ok"] and out["estimate"]["to_pay_usd"] == 5.0
    step = out["next"]
    assert (step["who"], step["tool"]) == ("agent", "plan") and step["args"]["action"] == "check", "no yes is asked for the long clip"
    assert "Nobody has tried a picture of a face as a reference on loom-1" in step["why"]
    assert "4 s" in step["why"] and "480p" in step["why"] and "$0.4" in step["why"] and "$5" in step["why"], "its own estimate, beside the long one"
    short = step["args"]["plan"]
    (item,) = short["items"]
    assert (item["seconds"], item["resolution"], item["assets"]) == (4, "480p", ["mara", "shop"]) and short["sizes"] == ["854x480"]
    assert item["shots"] == [{**SHOTS[0], "seconds": 4}], "one shot that shows what the first shot shows"
    assert "run" not in step["args"], "the test is a run of its own"
    assert untried.easel.sent == [] and spent(untried) == 0

    made = follow(untried, step)

    assert made["ok"] and made["run"]["id"] != out["run"]["id"] and made["estimate"]["to_pay_usd"] == 0.4
    ask = made["next"]
    assert (ask["who"], ask["tool"]) == ("person", "generate") and "short test" in ask["ask"] and "$0.4" in ask["ask"]
    assert any("This clip is the short test" in w for w in made["warnings"])
    long = tools.call(untried.ws, "context", {"run": out["run"]["id"]})["next"]
    assert long["who"] == "person" and long["args"]["run"] == made["run"]["id"], "the long run's step is now the test's own step"
    assert f"It is the run {made['run']['id']}" in long["ask"]


def test_the_yes_to_the_long_clip_is_asked_only_after_the_tests_result_is_in_the_models_record(untried, capsys):
    out = check(untried, plan(untried))
    long = out["run"]["id"]
    made = follow(untried, out["next"])
    short = made["run"]["id"]
    start(untried, short, made["estimate"]["digest"])
    wait_all(untried)

    after = start(untried, short)
    step = after["next"]
    assert step["who"] == "person" and "tools/model_test.py record" in step["ask"] and f"--run {short}" in step["ask"]
    assert f"runs/{short}/raw/walk-r1-a.mp4" in step["ask"] and step["tool"] == "verdict", \
        "the person who watches the test's clip is told how its result gets into the record"
    still_waits = tools.call(untried.ws, "context", {"run": long})["next"]
    assert "tools/model_test.py record" in still_waits["ask"] and still_waits.get("tool") != "generate", "no yes for the long clip yet"
    said = "Mara je tu."
    tools.call(untried.ws, "verdict", {**step["args"], "status": "accepted", "said": said})
    judged_first = tools.call(untried.ws, "context", {"run": long})["next"]
    assert judged_first["who"] == "none" and "tools/model_test.py record" in judged_first["why"], \
        "a verdict on the test's clip is no result in the model's record: the long clip still waits for the command"
    assert faces(untried)["takes"]["faces"] == "untested"

    assert record(untried, short) == 0

    assert "loom-1 now says `any` at takes.faces" in capsys.readouterr().out
    now = tools.call(untried.ws, "context", {"run": long})
    assert now["next"]["who"] == "person" and now["next"]["tool"] == "generate" and "$5" in now["next"]["ask"], \
        "now the person is asked for the yes to the long clip"
    assert not any("Nobody has tried" in w for w in now["warnings"])
    assert "tools/model_test.py" not in json.dumps(tools.call(untried.ws, "context", {"run": short})["next"]), "the test's run says no more of it"
    assert len([r for r in untried.easel.sent if "duration" in r]) == 1 and spent(untried) == 1, "only the test was paid"


def test_a_clip_that_starts_on_a_still_of_a_figure_meets_the_short_test_of_that_too(untried):
    out = check(untried, plan(untried, still(), clip(frame="first")))

    step = out["next"]
    assert step["tool"] == "plan" and step["args"]["action"] == "check" and "a first frame with a face in it" in step["why"]
    kept = {item["id"]: item for item in step["args"]["plan"]["items"]}
    assert kept["first"] == still() and (kept["walk"]["seconds"], kept["walk"]["resolution"], kept["walk"]["frame"]) == (4, "480p", "first")
    assert follow(untried, step)["ok"]


def test_a_model_whose_record_says_that_it_takes_the_sheet_is_asked_for_the_yes_at_once(set_):
    out = check(set_, plan(set_))

    assert (out["next"]["who"], out["next"]["tool"]) == ("person", "generate")
    assert not any("Nobody has tried" in w for w in out["warnings"])


# --- one command writes the result into the model's record ---------------------------------------------------

def test_the_command_writes_the_result_as_a_measured_fact_with_its_date_and_changes_nothing_else(untried):
    untried.registry.write_text("# The registry of a test.\n" + untried.registry.read_text().replace(
        "  loom-1:\n", "  # Nobody has tried a sheet on this one.\n  loom-1:\n") + "  later-1:\n    provider: easel\n")
    before = untried.registry.read_text()
    made = follow(untried, check(untried, plan(untried))["next"])
    short = made["run"]["id"]
    start(untried, short, made["estimate"]["digest"])
    wait_all(untried)
    start(untried, short)

    assert record(untried, short) == 0

    after = untried.registry.read_text()
    loom = faces(untried)
    assert loom["takes"]["faces"] == "any" and loom["takes"]["first_frame"]["faces"] == "untested", "only what the test tried"
    fact = loom["tested"]["faces"]
    job = corekit.job_json(untried.ws, _job(untried, short))
    assert (fact["result"], fact["date"], fact["clip"], fact["run"]) == ("any", job["at"]["done"][:10], "4 s at 480p", short)
    assert fact["job"] == job["id"], "the date is the day on which the test's job ended, from its own record"
    changed = [(a, b) for a, b in zip(before.split("\n"), after.split("\n")) if a != b]
    assert len(after.split("\n")) == len(before.split("\n")) + 1 and after.startswith("# The registry of a test.\n")
    assert "# Nobody has tried a sheet on this one." in after and after.rstrip().endswith("later-1:\n    provider: easel")
    assert len(changed) >= 1 and "faces: any, first_frame: {pictures: false, faces: untested}" in after
    assert record(untried, short) == 1, "a second time finds nothing to write: the run is no test that waits any more"
    assert untried.registry.read_text() == after


def test_a_refusal_is_written_only_when_the_operator_says_that_its_words_are_the_result(untried, capsys):
    words = "InputImageSensitiveContentDetected.PrivacyInformation: the input image may contain real person"
    untried.easel.refuse = words
    out = check(untried, plan(untried))
    made = follow(untried, out["next"])
    short = made["run"]["id"]
    start(untried, short, made["estimate"]["digest"])
    wait_all(untried)
    step = tools.call(untried.ws, "context", {"run": short})["next"]
    assert step["who"] == "person" and words in step["ask"] and "--result refused" in step["ask"]
    before = untried.registry.read_text()

    assert record(untried, short) == 1
    assert words in capsys.readouterr().err and untried.registry.read_text() == before, "the command judges no words"

    assert record(untried, short, "--result", "refused") == 0

    loom = faces(untried)
    assert loom["takes"]["faces"] == "refused" and loom["tested"]["faces"]["said"] == words
    again = check(untried, plan(untried), run=out["run"]["id"])
    assert not again["ok"] and again["errors"][0]["class"] == "model", "the long clip is refused before any estimate"
    assert "Start the clip on a still instead" in again["errors"][0]["fix"]


def test_the_command_writes_nothing_for_a_run_that_is_no_test_or_is_not_at_its_end(untried, capsys):
    out = check(untried, plan(untried))
    made = follow(untried, out["next"])
    before = untried.registry.read_text()

    assert record(untried, out["run"]["id"]) == 1 and "no short test" in capsys.readouterr().err
    assert record(untried, made["run"]["id"]) == 1 and "not at its end" in capsys.readouterr().err
    assert record(untried, made["run"]["id"], "--result", "refused") == 1
    assert untried.registry.read_text() == before


def test_the_real_registrys_record_of_the_clip_model_can_take_a_result(tmp_path):
    """The command's edit works on the text of the registry as it ships, for a clip model whose record still calls both face fields untested."""
    text = data.REGISTRY.read_text()
    name = next(
        m for m, r in yaml.safe_load(text)["models"].items()
        if (r.get("takes") or {}).get("faces") == "untested"
        and ((r.get("takes") or {}).get("first_frame") or {}).get("faces") == "untested"
    )
    proof = {"clip": "4 s at 480p", "run": "r_00000000", "job": "j_00000000"}

    new = model_test.rewrite(text, {"model": name, "untried": ["faces", "first_frame.faces"], "result": "any", "date": "2026-11-26",
                                    "proof": proof})

    record_ = yaml.safe_load(new)["models"][name]
    assert record_["takes"]["faces"] == "any" and record_["takes"]["first_frame"]["faces"] == "any"
    assert record_["takes"]["first_frame"]["pictures"] is False
    assert record_["tested"]["first_frame.faces"]["date"] == "2026-11-26"
    assert len(new.split("\n")) == len(text.split("\n")) + 1


# --- the account's own id of a model ---------------------------------------------------------------------

ASKS_ID = "    takes: {text: {}, pictures: {max: 3}, faces: any, first_frame: {pictures: false, faces: any}}\n"


def needs_id(s) -> None:
    """The record of the made-up clip model says that nobody has sent its public id from this account."""
    assert ASKS_ID in s.registry.read_text()
    s.registry.write_text(s.registry.read_text().replace(ASKS_ID, ASKS_ID + "    account_id: untested\n"))


def test_with_no_id_of_its_own_the_plan_check_warns_that_the_provider_may_refuse_the_public_id(set_):
    needs_id(set_)

    out = check(set_, plan(set_))

    assert out["ok"]
    (warning,) = [w for w in out["warnings"] if "public id" in w]
    assert "loom-1" in warning and "config/host.yaml" in warning and "may refuse" in warning


def test_a_clip_is_sent_to_the_accounts_own_id_when_the_host_names_one(set_, monkeypatch, tmp_path):
    needs_id(set_)
    host = tmp_path / "host.yaml"
    host.write_text("models:\n  loom-1: {api_id: ep-20261126-account}\n")
    monkeypatch.setattr(data, "HOST", host)

    out = check(set_, plan(set_))
    start(set_, out["run"]["id"], out["estimate"]["digest"])
    wait_all(set_)

    assert not any("public id" in w for w in out["warnings"])
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert sent["model"] == "ep-20261126-account"
    job = corekit.job_json(set_.ws, _job(set_, out["run"]["id"]))
    assert job["request"]["model"] == "ep-20261126-account" and job["model"] == "loom-1", "the record names the model; the request, the id it went to"
    assert data.model("loom-1")["public_id"] == "loom-one-2026"


def test_the_hosts_file_may_name_a_variable_of_the_environment_that_holds_the_id(set_, monkeypatch, tmp_path):
    needs_id(set_)
    host = tmp_path / "elsewhere.yaml"
    host.write_text("models:\n  loom-1: {api_id: {env: LOOM_ENDPOINT}}\n")
    monkeypatch.setenv(data.HOST_ENV, str(host))

    unset = check(set_, plan(set_))
    monkeypatch.setenv("LOOM_ENDPOINT", "ep-from-the-environment")
    named = check(set_, plan(set_))

    assert any("public id" in w for w in unset["warnings"]), "a variable that is not set gives no id"
    assert not any("public id" in w for w in named["warnings"]) and data.model("loom-1")["api_id"] == "ep-from-the-environment"
    assert "ep-from-the-environment" not in json.dumps(named["estimate"]), "an estimate shows no id of the account"


def test_a_hosts_file_that_cannot_be_read_is_said_with_its_fix(set_, monkeypatch, tmp_path):
    host = tmp_path / "host.yaml"
    host.write_text("models:\n  loom-1: ep-123\n")
    monkeypatch.setattr(data, "HOST", host)

    out = check(set_, plan(set_))

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"], error["got"]) == ("machine", "host", "host.yaml")
    assert "api_id" in error["rule"] and "config/host.example.yaml" in error["fix"]


def test_the_hosts_file_is_outside_git_and_the_registry_says_what_nobody_has_tried_of_the_public_id():
    ignored = (corekit.ROOT / ".gitignore").read_text().split("\n")
    models = yaml.safe_load((corekit.ROOT / "config" / "models.yaml").read_text())["models"]
    example = yaml.safe_load((corekit.ROOT / "config" / "host.example.yaml").read_text())

    assert "config/host.yaml" in ignored, "git never takes the host's file"
    assert models["seedance-2.5"]["account_id"] == "untested"
    assert set(example["models"]) <= set(models)


# --- a bound picture leaves no larger than the model's record allows -------------------------------------------

def big(path, side: int = 1600) -> None:
    """Put a large, detailed picture in a file's place: a PNG of noise, which no codec makes small."""
    noise = np.random.default_rng(7).integers(0, 255, (side, side, 3), dtype=np.uint8)
    path.write_bytes(cv2.imencode(".png", noise)[1].tobytes())


LIMITS = ASKS_ID.replace("pictures: {max: 3}", "pictures: {max: 3, side: 512, bytes: 200000}")


def limited(s) -> None:
    s.registry.write_text(s.registry.read_text().replace(ASKS_ID, LIMITS))


def sheet_made_big(s, name: str = "mara") -> int:
    """A sheet that was approved as a large file: drawn large, then approved on the page."""
    s.easel.picture = cv2.imencode(".png", np.random.default_rng(7).integers(0, 255, (1600, 1600, 3), dtype=np.uint8))[1].tobytes()
    draw(s, {**MARA, "asset": "mara2", "name": "Mara again"})
    s.easel.sent.clear()
    return len(s.easel.picture)


def test_a_picture_is_sent_no_larger_than_the_record_allows_and_the_estimate_says_how_large_the_request_is(set_):
    limited(set_)
    size = sheet_made_big(set_)
    assert size > 5_000_000

    out = check(set_, plan(set_, clip(assets=["mara2", "shop"])))

    assert out["ok"], out["errors"]
    (row,) = out["estimate"]["rows"]
    leaves = {gone["file"]: gone for gone in out["estimate"]["leaves"]}
    large, small = leaves[f"boards/{set_.board}/assets/mara2/default-r1-a.png"], leaves[set_.sheets["shop"]]
    assert large["sent"]["as"] == "a smaller JPEG copy" and large["sent"]["bytes"] <= 200_000 and max(large["sent"]["px"]) <= 512
    assert small["sent"] == {"bytes": (set_.ws.root / set_.sheets["shop"]).stat().st_size, "px": [16, 16], "as": "the file itself"}
    assert large["sent"]["bytes"] < row["request_bytes"] < 400_000, "the request is said as it leaves: far under the 5 MB of the file"
    ask = out["next"]["ask"]
    assert f"in a request of {round(row['request_bytes'] / 1000)} kB" in ask, "the person reads how large the request is before the yes"
    assert "1 of them as a smaller copy" in ask and f"boards/{set_.board}/assets/mara2/default-r1-a.png)" in ask

    start(set_, out["run"]["id"], out["estimate"]["digest"])
    wait_all(set_)

    (left,) = set_.easel.left
    assert len(left[0]) == large["sent"]["bytes"] and left[0][:3] == b"\xff\xd8\xff", "what left is the copy that the estimate named"
    assert left[1] == (set_.ws.root / set_.sheets["shop"]).read_bytes(), "a picture inside the limits leaves as the approved file"
    job = corekit.job_json(set_.ws, _job(set_, out["run"]["id"]))
    assert job["leaves"][0]["sha256"] and job["leaves"][0]["sent"] == large["sent"], "the record names the approved file and what left in its place"


def test_the_same_picture_gives_the_same_copy_and_a_picture_that_cannot_be_made_small_enough_is_refused(tmp_path):
    big(tmp_path / "ref.png", 900)
    bound = {"file": "ref.png", "sha256": __import__("hashlib").sha256((tmp_path / "ref.png").read_bytes()).hexdigest()}

    first = pictures.read(tmp_path, bound, (512, 200_000))
    second = pictures.read(tmp_path, bound, (512, 200_000))
    whole = pictures.read(tmp_path, bound, (None, None))

    assert first[0] == second[0] and first[1] == "image/jpeg" and first[2]["px"] == [512, 512]
    assert whole[0] == (tmp_path / "ref.png").read_bytes() and whole[1] == "image/png" and whole[2]["as"] == "the file itself"
    with pytest.raises(pictures.TooLarge, match="ref.png cannot be sent"):
        pictures.read(tmp_path, bound, (512, 2_000))
    (tmp_path / "ref.png").write_bytes(corekit.png())
    with pytest.raises(ValueError, match="changed after its estimate was approved"):
        pictures.read(tmp_path, bound, (512, 200_000))


def test_the_real_clip_model_says_how_large_a_picture_may_be_sent_and_its_adapter_holds_to_it(tmp_path):
    name = data.task("clip.make")["default"]
    record_, adapter = data.model(name), data.adapter(data.model(name))
    side, most = pictures.limits(record_)
    big(tmp_path / "sheet.png", 2048)
    bound = {"file": "sheet.png", "sha256": __import__("hashlib").sha256((tmp_path / "sheet.png").read_bytes()).hexdigest()}
    job = {"prompt": "Shot 1, 0 to 4 s: a walk.", "shape": "16:9", "seconds": 4, "resolution": "480p", "pictures": [bound] * 5}

    request = adapter.prepare(record_, job)
    weight = adapter.weigh(record_, request, tmp_path)

    assert side and most and side <= 2048, "the record says the longest side and the most bytes of a picture as it is sent"
    assert all(max(p["px"]) <= side and p["bytes"] <= most for p in weight["pictures"])
    assert weight["bytes"] < 5 * most * 4 / 3 + 10_000 < (tmp_path / "sheet.png").stat().st_size * 5, "five sheets, far under their files"
    assert request[adapter.SENT]["side"] == side, "the limits stand in the request on record: another limit is another estimate"


# --- what the review of this change asked for: the real adapter, and the place where the keys lie -----------

def test_the_id_may_lie_where_the_hosts_keys_lie(set_, monkeypatch, tmp_path):
    """The file names a variable; its value is read as a key is read: from the environment, else
    from the project's own settings file, which no test reads."""
    from adapters import env
    needs_id(set_)
    host = tmp_path / "host.yaml"
    host.write_text("models:\n  loom-1: {api_id: {env: LOOM_ENDPOINT}}\n")
    monkeypatch.setattr(data, "HOST", host)
    monkeypatch.setattr(env, "_file", {**env._file, "LOOM_ENDPOINT": "ep-from-the-settings-file"})

    out = check(set_, plan(set_))

    assert data.model("loom-1")["api_id"] == "ep-from-the-settings-file" and not any("public id" in w for w in out["warnings"])


def test_the_real_adapter_sends_a_clip_to_the_accounts_own_id_and_a_large_sheet_as_the_smaller_copy(monkeypatch, tmp_path):
    import base64
    import hashlib
    from tests.corekit import Wire
    name = "seedance-2.5"
    host = tmp_path / "host.yaml"
    host.write_text(f"models:\n  {name}: {{api_id: ep-20261126-account}}\n")
    monkeypatch.setattr(data, "HOST", host)
    record_, adapter = data.model(name), data.adapter(data.model(name))
    side, most = pictures.limits(record_)
    big(tmp_path / "sheet.png", 2048)
    (tmp_path / "small.png").write_bytes(corekit.png((10, 120, 60), 320))
    bound = [{"file": f, "sha256": hashlib.sha256((tmp_path / f).read_bytes()).hexdigest()} for f in ("sheet.png", "small.png")]
    sent = Wire(monkeypatch, {("POST", "/contents/generations/tasks"): {"id": "cgt-1"}})

    request = adapter.prepare(record_, {"prompt": "Shot 1, 0 to 4 s: a walk.", "shape": "16:9", "seconds": 4, "resolution": "480p",
                                        "pictures": bound})
    said = adapter.weigh(record_, request, tmp_path)
    handle = adapter.submit(record_, request, tmp_path)

    body = json.loads(sent.sent[0]["data"])
    assert handle == {"task_id": "cgt-1"} and body["model"] == "ep-20261126-account" != record_["public_id"]
    assert adapter.SENT not in body, "the limits stand in the record of the request, and no word of them is sent"
    large, small = (part["image_url"]["url"] for part in body["content"][1:])
    copy = base64.b64decode(large.split(",", 1)[1])
    assert large.startswith("data:image/jpeg;base64,") and len(copy) <= most and len(copy) == said["pictures"][0]["bytes"]
    height, width = cv2.imdecode(np.frombuffer(copy, np.uint8), cv2.IMREAD_COLOR).shape[:2]
    assert max(width, height) == side, "what left is the copy that the estimate weighed, at the record's longest side"
    assert small.startswith("data:image/png;base64,") and base64.b64decode(small.split(",", 1)[1]) == (tmp_path / "small.png").read_bytes()
    assert said["bytes"] == sum(len(url.split(",", 1)[1]) for url in (large, small)), "the estimate's size is the size of what carries the pictures"


def test_a_picture_that_cannot_be_made_ready_is_a_clear_no_because_nothing_left(monkeypatch, tmp_path):
    import hashlib
    from adapters import providers
    from tests.corekit import Wire
    name = "seedance-2.5"
    record_, adapter = data.model(name), data.adapter(data.model(name))
    big(tmp_path / "sheet.png", 2048)
    bound = [{"file": "sheet.png", "sha256": hashlib.sha256((tmp_path / "sheet.png").read_bytes()).hexdigest()}]
    request = adapter.prepare(record_, {"prompt": "x", "shape": "16:9", "seconds": 4, "resolution": "480p", "pictures": bound})
    sent = Wire(monkeypatch, {("POST", "/contents/generations/tasks"): {"id": "cgt-1"}})

    def breaks(*args, **kwargs):
        raise MemoryError("no room to make the copy")
    monkeypatch.setattr(pictures, "_fitted", breaks)

    with pytest.raises(providers.Refused, match="MemoryError"):
        adapter.submit(record_, request, tmp_path)
    assert sent.sent == [], "nothing left, so nothing is uncertain"
