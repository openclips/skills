"""A board that exists and shows itself: `board new`, `board add`, `board show` and `status`,
each through the one door that the command line and the MCP server also use."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from html.parser import HTMLParser

import pytest

from core import answer, files, tools
from core.answer import KEYS, WHO
from tests import corekit
from tests.corekit import HEIC, JPEG, WEBP, png, put


@pytest.fixture
def ws(tmp_path):
    return corekit.workspace(tmp_path / "ws")


def new_board(ws, name="Evening kitchen") -> str:
    return tools.call(ws, "style", {"action": "new", "name": name})["board"]["id"]


# --- board new -------------------------------------------------------------------------------

def test_a_new_board_has_an_id_without_words_and_its_name_as_a_field(ws):
    out = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})

    assert out["ok"] and re.fullmatch(r"b_[0-9a-f]{8}", out["board"]["id"])
    stored = corekit.board_json(ws, out["board"]["id"])
    assert stored["name"] == "Evening kitchen" and stored["id"] == out["board"]["id"]
    assert out["files"] == [f"boards/{stored['id']}/board.json"]


def test_a_new_board_starts_with_the_plain_style_as_its_approved_style(ws):
    out = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})

    stored = corekit.board_json(ws, out["board"]["id"])
    assert stored["style"] == "plain"
    assert [(d["item"], d["decision"], d["how"], d["by"]) for d in stored["decisions"]] == [("style", "approve", "default", "local")]
    assert out["board"]["state"] == "approved"
    assert [(i["id"], i["state"]) for i in out["items"]] == [("style", "approved")]


def test_board_json_names_its_version(ws):
    assert corekit.board_json(ws, new_board(ws))["version"] == 1


def test_a_board_of_another_version_is_refused_by_its_version(ws):
    board = new_board(ws)
    path = ws.root / "boards" / board / "board.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "version": 2}))

    out = tools.call(ws, "style", {"action": "show", "board": board})

    assert not out["ok"] and out["errors"][0]["class"] == "version"
    assert out["errors"][0]["got"] == 2 and out["errors"][0]["allowed"] == [1]


# --- board add -------------------------------------------------------------------------------

def test_a_reference_is_kept_under_the_hash_of_its_content(ws, tmp_path):
    board, picture = new_board(ws), png((10, 20, 30))
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path / "in", "pass at night.png", picture)]})

    sha = hashlib.sha256(picture).hexdigest()
    assert out["ok"] and [r["file"] for r in out["kept"]] == [f"references/{sha}.png"]
    assert (ws.root / "boards" / board / "references" / f"{sha}.png").read_bytes() == picture
    row = corekit.board_json(ws, board)["references"][0]
    assert row["sha256"] == sha and row["source"] == "file: pass at night.png" and row["kind"] == "picture"


def test_a_reference_is_study_when_nothing_is_said_and_keeps_what_was_said(ws, tmp_path):
    board, inbox = new_board(ws), tmp_path / "in"
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(inbox, "a.png", png((1, 1, 1)))]})
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(inbox, "b.jpg", JPEG)], "rights": "mine"})
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(inbox, "c.heic", HEIC)], "rights": "licensed",
                            "note": "agency contract, 2026-03"})

    rows = {r["source"]: r for r in corekit.board_json(ws, board)["references"]}
    assert [rows[f"file: {n}"]["rights"] for n in ("a.png", "b.jpg", "c.heic")] == ["study", "mine", "licensed"]
    assert rows["file: c.heic"]["note"] == "agency contract, 2026-03"
    assert all(r["by"] == "local" and r["at"] for r in rows.values())


def test_rights_outside_the_three_are_refused_with_the_allowed_values(ws, tmp_path):
    board = new_board(ws)
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())], "rights": "borrowed"})
    assert not out["ok"] and out["errors"][0]["field"] == "rights"
    assert corekit.board_json(ws, board)["references"] == []

    # `reference` is valid for `cast keep`, not for `cast add_ref`: board_ops.add refuses with the 3 reference rights
    wrong_action = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "b.png", png())], "rights": "reference"})
    assert not wrong_action["ok"] and wrong_action["errors"][0]["field"] == "rights"
    assert sorted(wrong_action["errors"][0]["allowed"]) == ["licensed", "mine", "study"]
    assert corekit.board_json(ws, board)["references"] == []


def test_the_tool_table_and_the_board_file_name_the_same_rights():
    row = next(r for r in tools.rows() if r["name"] == "cast")
    expected = sorted(set(files.RIGHTS) | set(files.EXACT_RIGHTS) | {"publisher"})
    assert sorted(row["arguments"]["rights"]["enum"]) == expected and files.RIGHTS[0] == "study"


def test_a_file_added_twice_is_kept_once(ws, tmp_path):
    board, path = new_board(ws), put(tmp_path, "a.webp", WEBP)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [path]})
    again = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [path, put(tmp_path, "copy.webp", WEBP)]})

    assert again["ok"] and again["kept"] == [] and len(again["already"]) == 2
    assert len(corekit.board_json(ws, board)["references"]) == 1
    assert len(list((ws.root / "boards" / board / "references").iterdir())) == 1


def test_saying_again_whose_a_kept_file_is_changes_the_claim_and_says_so(ws, tmp_path):
    board, path = new_board(ws), put(tmp_path, "a.png", png())
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [path]})
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [path], "rights": "mine"})

    rows = corekit.board_json(ws, board)["references"]
    assert len(rows) == 1 and rows[0]["rights"] == "mine"
    assert out["ok"] and out["warnings"] == [f"The claim on {rows[0]['id']} changed: it was `study` and is now `mine`."]


def test_board_add_is_safe_to_repeat(ws, tmp_path, monkeypatch):
    board, path = new_board(ws), put(tmp_path, "a.png", png())
    call = {"action": "add_ref", "board": board, "files": [path], "rights": "licensed", "note": "agency contract"}
    tools.call(ws, "cast", call)
    tools.call(ws, "style", {"action": "show", "board": board})
    before = corekit.tree(ws.root / "boards")
    monkeypatch.setattr("core.workspace.now", lambda: "2031-01-01T00:00:00Z")

    again = tools.call(ws, "cast", call)
    silent = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [path]})

    assert again["ok"] and again["warnings"] == [] and silent["warnings"] == []
    assert corekit.tree(ws.root / "boards") == before, "a later repeat, and one that says nothing, change no byte"
    assert (again["next"]["who"], again["next"]["tool"], again["next"]["args"].get("action")) == ("agent", "style", "learn")


def test_a_file_that_is_no_picture_by_its_bytes_is_refused_with_the_rule_and_the_fix(ws, tmp_path):
    board = new_board(ws)
    text_file = put(tmp_path, "notes.jpg", b"These are words, not a picture.")
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png()), text_file]})

    assert not out["ok"] and len(out["kept"]) == 1, "the picture beside it is still kept"
    (error,) = out["errors"]
    assert error["class"] == "file" and error["field"] == "files[1]" and error["got"] == text_file
    assert "picture by its bytes" in error["rule"] and error["allowed"] == ["JPEG", "PNG", "WebP", "HEIC"]
    assert "Save the picture as one of JPEG, PNG, WebP, HEIC" in error["fix"]
    assert len(corekit.board_json(ws, board)["references"]) == 1


def test_a_file_that_cannot_be_read_is_refused_as_a_file_and_the_others_are_kept(ws, tmp_path):
    board = new_board(ws)
    locked = tmp_path / "locked.png"
    locked.write_bytes(png())
    locked.chmod(0)

    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png((5, 5, 5))), str(locked), str(tmp_path)]})

    assert [(e["class"], e["field"]) for e in out["errors"]] == [("file", "files[1]"), ("file", "files[2]")]
    assert len(out["kept"]) == 1 and len(corekit.board_json(ws, board)["references"]) == 1


def test_a_file_that_is_not_there_is_refused_and_nothing_changes(ws, tmp_path):
    board = new_board(ws)
    before = corekit.tree(ws.root / "boards")
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [str(tmp_path / "missing.png")]})

    assert not out["ok"] and out["errors"][0]["field"] == "files[0]" and out["errors"][0]["class"] == "file"
    assert corekit.tree(ws.root / "boards") == before


# --- board show and the page -----------------------------------------------------------------

class Page(HTMLParser):
    """What a browser would read: the tags with their attributes, and the text between them."""

    def __init__(self, html: str):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.words: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.words.append(data)

    def text(self) -> str:
        return " ".join(" ".join(self.words).split())


def shown(ws, board) -> tuple[dict, Page]:
    out = tools.call(ws, "style", {"action": "show", "board": board})
    return out, Page((ws.root / out["page"]).read_text())


def test_board_show_returns_the_board_as_json_and_writes_one_page(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())], "rights": "mine"})

    out = tools.call(ws, "style", {"action": "show", "board": board})

    assert out["ok"] and out["page"] == f"boards/{board}/page/index.html" and out["files"] == [out["page"]]
    assert out["board"] == {"id": board, "name": "Evening kitchen", "state": "approved", "references": 1}
    assert [(r["source"], r["rights"]) for r in out["references"]] == [("file: a.png", "mine")]
    assert [(i["id"], i["state"]) for i in out["items"]] == [("style", "approved")]
    assert (ws.root / out["page"]).is_file()


def test_the_page_shows_each_reference_and_the_state_of_each_item(ws, tmp_path):
    board = new_board(ws)
    pictures = [png((200, 0, 0)), png((0, 200, 0)), png((0, 0, 200))]
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, f"{i}.png", p) for i, p in enumerate(pictures)]})

    out, page = shown(ws, board)

    sources = sorted(a["src"] for tag, a in page.tags if tag == "img")
    assert sources == sorted(f"../references/{hashlib.sha256(p).hexdigest()}.png" for p in pictures)
    assert all((ws.root / "boards" / board / "page" / src).resolve().is_file() for src in sources)
    assert "style approved" in page.text() and "References (3)" in page.text()
    assert all(f"file: {i}.png" in page.text() for i in range(3))


def test_the_page_is_read_only_and_loads_nothing_from_outside(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})

    _, page = shown(ws, board)

    used = {tag for tag, _ in page.tags}
    assert not used & {"script", "form", "input", "button", "textarea", "select", "a", "link", "iframe", "object", "embed"}
    assert not [name for _, attrs in page.tags for name in attrs if name.startswith("on")]
    html = (ws.root / "boards" / board / "page" / "index.html").read_text()
    assert "http://" not in html and "https://" not in html and "//" not in html.replace("../", "")
    policy = next(a["content"] for tag, a in page.tags if tag == "meta" and a.get("http-equiv") == "Content-Security-Policy")
    assert "default-src 'none'" in policy and "script" not in policy


def test_the_page_escapes_every_text_that_a_user_gave(ws, tmp_path):
    name = '<script>alert("name")</script> & co'
    source = 'x"><img src=x onerror=alert(1)>.png'
    note = "</p><script>alert('note')</script>"
    board = new_board(ws, name)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, source, png())], "rights": "licensed", "note": note})

    _, page = shown(ws, board)

    assert "script" not in {tag for tag, _ in page.tags}
    images = [a for tag, a in page.tags if tag == "img"]
    assert len(images) == 1 and set(images[0]) == {"src", "alt", "loading"}, "the file's name made no tag and no attribute"
    assert images[0]["alt"] == f"file: {source}"
    assert name in page.text() and f"file: {source}" in page.text() and note in page.text()


def test_a_heic_photo_is_kept_as_a_jpeg_that_the_page_shows(ws, tmp_path):
    board = new_board(ws)
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "pass.heic", HEIC)]})
    assert out["kept"][0]["file"].endswith(".jpg") and out["kept"][0]["source"] == "file: pass.heic"

    _, page = shown(ws, board)

    assert [tag for tag, _ in page.tags].count("img") == 1 and "file: pass.heic" in page.text()


def test_a_picture_that_a_browser_cannot_show_is_named_on_the_page(ws, tmp_path):
    """A Board that an older version filled may hold a HEIC."""
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "pass.heic", HEIC)]})
    record = files.board(ws, board)
    row = record["references"][0]
    put(ws.path("boards", board), row["file"].replace(".jpg", ".heic"), HEIC)
    record["references"] = [{**row, "file": row["file"].replace(".jpg", ".heic")}]
    files.save_board(ws, record)

    _, page = shown(ws, board)

    assert not [tag for tag, _ in page.tags if tag == "img"] and "file: pass.heic" in page.text()


def test_board_show_is_safe_to_repeat(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})
    first, _ = shown(ws, board)
    before = corekit.tree(ws.root / "boards")

    second = tools.call(ws, "style", {"action": "show", "board": board})

    assert corekit.tree(ws.root / "boards") == before
    assert {k: v for k, v in second.items() if k != "did"} == {k: v for k, v in first.items() if k != "did"}


# --- no stored state: draft, approved and stale are computed -----------------------------------

def test_board_json_stores_no_state(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})
    tools.call(ws, "style", {"action": "show", "board": board})

    def walk(node):
        if isinstance(node, dict):
            assert "state" not in node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        else:
            assert node not in ("draft", "approved", "stale")
    walk(corekit.board_json(ws, board))


@pytest.mark.parametrize("decisions, seen, state", [
    ([], "aaaa1111", "draft"),
    ([("approve", "aaaa1111")], "aaaa1111", "approved"),
    ([("approve", "aaaa1111")], "bbbb2222", "stale"),
    ([("approve", "aaaa1111"), ("redo", "aaaa1111")], "aaaa1111", "draft"),
    ([("redo", "aaaa1111"), ("approve", "bbbb2222")], "bbbb2222", "approved"),
])
def test_the_state_comes_from_the_last_decision_and_the_fingerprint(decisions, seen, state):
    rows = [{"item": "mara", "decision": d, "seen": s} for d, s in decisions] + \
           [{"item": "kitchen", "decision": "approve", "seen": "cccc3333"}]
    assert files.state(rows, "mara", seen) == state


def test_a_fingerprint_follows_the_content_and_nothing_else():
    assert files.fingerprint({"words": "a", "pictures": []}) == files.fingerprint({"pictures": [], "words": "a"})
    assert files.fingerprint({"words": "a", "pictures": []}) != files.fingerprint({"words": "b", "pictures": []})
    assert re.fullmatch(r"[0-9a-f]{8}", files.fingerprint("anything"))


def test_a_style_that_changed_after_it_was_approved_is_stale_and_no_file_says_so(ws, tmp_path, monkeypatch):
    style = corekit.made_up_style(monkeypatch, tmp_path / "packs")
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})
    stored = corekit.tree(ws.root / "boards" / board)
    assert tools.call(ws, "context", {"board": board})["board"]["state"] == "approved"

    style.write_text(style.read_text().replace("felt.", "wool."))
    out = tools.call(ws, "context", {"board": board})

    assert out["board"]["state"] == "stale" and out["stale"] == ["style"]
    assert [(i["state"], i["why"]) for i in out["items"]] == [("stale", "it changed after it was approved")]
    assert corekit.tree(ws.root / "boards" / board) == stored, "the state changed and no stored file did"


def test_a_redo_as_the_last_decision_makes_the_item_and_the_board_draft(ws):
    board = new_board(ws)
    path = ws.root / "boards" / board / "board.json"
    stored = json.loads(path.read_text())
    stored["decisions"].append({"item": "style", "decision": "redo", "seen": stored["decisions"][0]["seen"],
                                "said": "too plain", "how": "told", "by": "local", "at": "2026-11-24T10:00:00Z"})
    path.write_text(json.dumps(stored))

    out = tools.call(ws, "context", {"board": board})

    assert out["board"]["state"] == "draft" and out["items"][0]["state"] == "draft" and out["stale"] == []


# --- status ----------------------------------------------------------------------------------

def test_status_with_no_argument_lists_every_board(ws, tmp_path):
    first, second = new_board(ws, "Evening kitchen"), new_board(ws, "Neon arcade")
    tools.call(ws, "cast", {"action": "add_ref", "board": second, "files": [put(tmp_path, "a.png", png())]})

    out = tools.call(ws, "context", {})

    assert out["ok"] and out["files"] == []
    rows = {b["id"]: b for b in out["boards"]}
    assert set(rows) == {first, second}
    assert (rows[first]["name"], rows[first]["references"], rows[first]["state"]) == ("Evening kitchen", 0, "approved")
    assert (rows[second]["name"], rows[second]["references"]) == ("Neon arcade", 1)
    assert (rows[first]["next"]["tool"], rows[first]["next"]["args"].get("action")) == ("cast", "add_ref")
    assert (rows[second]["next"]["tool"], rows[second]["next"]["args"].get("action")) == ("style", "show")


def test_status_with_a_board_returns_its_items_what_is_stale_and_next(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})

    out = tools.call(ws, "context", {"board": board})

    assert out["board"] == {"id": board, "name": "Evening kitchen", "state": "approved", "references": 1}
    assert [(i["id"], i["state"]) for i in out["items"]] == [("style", "approved")] and out["stale"] == []
    assert out["next"] == {"who": "agent", "tool": "style", "args": {"action": "show", "board": board}, "fill": [],
                           "why": "The board changed after its page was written."}


def test_status_changes_nothing(ws, tmp_path):
    board = new_board(ws)
    before = corekit.tree(ws.root)
    tools.call(ws, "context", {})
    tools.call(ws, "context", {"board": board})
    assert corekit.tree(ws.root) == before


def test_status_of_an_empty_workspace_asks_for_a_board_and_makes_no_folder(ws):
    out = tools.call(ws, "context", {})

    assert out["boards"] == [] and out["next"]["who"] == "agent"
    assert (out["next"]["tool"], out["next"]["args"], out["next"]["fill"]) == ("account", {"action": "create"}, ["name"])
    assert not ws.root.exists()


# --- next: one step, and who takes it ----------------------------------------------------------

def test_next_leads_from_an_empty_workspace_to_a_shown_board_and_the_estimate_of_its_style(ws, tmp_path):
    files_of_the_person = [put(tmp_path, f"{i}.png", png((i, i, i))) for i in range(3)]
    given = {"name": "Evening kitchen", "files": files_of_the_person}
    out, calls = tools.call(ws, "plan", {"action": "guide", "topic": "start"}), []
    while out["next"]["who"] == "agent":
        step = out["next"]
        calls.append((step["tool"], step["args"].get("action")))
        out = tools.call(ws, step["tool"], {**step["args"], **{name: given[name] for name in step["fill"]}})
        assert out["ok"], out["errors"]

    assert calls == [("style", "new"), ("cast", "add_ref"), ("style", "show"), ("style", "learn")]
    assert out["next"]["who"] == "person" and out["next"]["tool"] == "style" and out["next"]["args"]["action"] == "learn"
    assert out["estimate"]["digest"]
    assert not list((ws.root / "boards").glob("*/jobs/*.json")), "the estimate is the first stop: nothing is paid"
    again = tools.call(ws, "context", {"board": out["next"]["args"]["board"]})["next"]
    assert (again["who"], again["tool"], again["args"].get("action")) == ("agent", "style", "learn"), "an estimate writes nothing, so the files say: ask for it"


def test_a_stale_board_stops_for_a_person(ws, tmp_path, monkeypatch):
    style = corekit.made_up_style(monkeypatch, tmp_path / "packs")
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})
    style.write_text(style.read_text().replace("felt.", "wool."))

    out = tools.call(ws, "style", {"action": "show", "board": board})

    assert out["next"]["who"] == "person" and "style" in out["next"]["ask"] and out["page"] in out["next"]["ask"]


def every_answer(ws, tmp_path) -> list[dict]:
    board = new_board(ws)
    picture = put(tmp_path, "a.png", png())
    return [tools.call(ws, name, args) for name, args in [
        ("context", {}), ("style", {"action": "new", "name": "Second"}), ("context", {"board": board}),
        ("cast", {"action": "add_ref", "board": board, "files": [picture]}), ("style", {"action": "show", "board": board}),
        ("context", {"board": board}), ("context", {}),
        ("cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "notes.jpg", b"words")]}),
        ("cast", {"action": "add_ref", "board": "b_00000000", "files": [picture]}), ("style", {"action": "show"}),
        ("style", {"action": "new", "name": "x", "colour": "red"}), ("style", {"action": "new", "name": "   "}), ("no_such_tool", {}),
        ("context", {"board": 7}),
    ]]


def test_every_answer_has_the_six_keys_and_one_next(ws, tmp_path):
    names = {r["name"]: r for r in tools.rows()}
    for out in every_answer(ws, tmp_path):
        assert list(out)[:2] == ["ok", "did"] and list(out)[-4:] == ["errors", "warnings", "files", "next"]
        assert set(KEYS) <= set(out) and isinstance(out["did"], str) and out["did"]
        assert out["ok"] is (out["errors"] == [])
        for error in out["errors"]:
            assert {"class", "field", "rule", "got", "fix"} <= set(error) and error["rule"] and error["fix"]
        step = out["next"]
        assert step["who"] in WHO
        if step["who"] == "agent":
            row = names[step["tool"]]
            assert set(step["args"]) | set(step["fill"]) <= set(row["arguments"])
            assert set(row["required"]) <= set(step["args"]) | set(step["fill"]), "the step can be made as it stands"
        if step["who"] == "person":
            assert step["ask"]
        json.dumps(out)


# --- a weak client is protected ----------------------------------------------------------------

def test_an_unknown_argument_is_refused_with_the_names_that_are_allowed(ws, tmp_path):
    board = new_board(ws)
    before = corekit.tree(ws.root)
    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())], "whose": "mine"})

    (error,) = out["errors"]
    allowed = list(next(r for r in tools.rows() if r["name"] == "cast")["arguments"])
    assert not out["ok"] and error["class"] == "shape" and error["field"] == "whose" and error["got"] == "whose"
    assert error["allowed"] == allowed
    assert ", ".join(allowed) in error["fix"]
    assert corekit.tree(ws.root) == before


def test_a_missing_argument_is_named_with_what_it_is_for(ws):
    out = tools.call(ws, "style", {"action": "new"})

    (error,) = out["errors"]
    assert error["field"] == "name" and "`name`" in error["rule"] and "name for the board" in error["fix"]
    assert not (ws.root / "boards").exists()


def test_an_unknown_tool_is_refused_with_the_tools_that_exist(ws):
    out = tools.call(ws, "board_paint", {})
    assert not out["ok"] and out["errors"][0]["allowed"] == [row["name"] for row in tools.rows()]
    assert out["errors"][0]["allowed"][:4] == ["context", "account", "style", "cast"]


def test_a_call_for_a_board_that_does_not_exist_changes_nothing_and_says_what_is_next(ws, tmp_path):
    picture = put(tmp_path, "a.png", png())
    for name, args in [("cast", {"action": "add_ref", "board": "b_00000000", "files": [picture]}),
                       ("style", {"action": "show", "board": "b_00000000"}),
                       ("cast", {"action": "add_ref", "board": "../../outside", "files": [picture]})]:
        out = tools.call(ws, name, args)
        assert not out["ok"] and out["errors"][0]["class"] == "reference" and out["errors"][0]["field"] == "board"
        assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "new"), "with no board, the next step is to make one"
        assert not ws.root.exists() and not (tmp_path / "outside").exists()

    board = new_board(ws)
    before = corekit.tree(ws.root)
    out = tools.call(ws, "style", {"action": "show", "board": "b_00000000"})
    assert out["errors"][0]["allowed"] == [board] and out["next"]["tool"] == "context"
    assert corekit.tree(ws.root) == before


def test_a_call_with_only_refused_files_leaves_the_board_as_it_was_and_keeps_its_next(ws, tmp_path):
    board = new_board(ws)
    before = corekit.tree(ws.root / "boards")

    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "notes.jpg", b"words")]})

    assert not out["ok"] and corekit.tree(ws.root / "boards") == before
    assert out["next"] == tools.call(ws, "context", {"board": board})["next"]
    assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("cast", "add_ref")


def test_a_board_folder_that_was_copied_by_hand_is_refused_and_the_first_board_stays_whole(ws, tmp_path):
    board = new_board(ws)
    shutil.copytree(ws.root / "boards" / board, ws.root / "boards" / "b_00000001")
    before = corekit.tree(ws.root / "boards")

    out = tools.call(ws, "cast", {"action": "add_ref", "board": "b_00000001", "files": [put(tmp_path, "a.png", png())]})

    assert not out["ok"] and out["errors"][0]["got"] == board and "b_00000001" in out["errors"][0]["fix"]
    assert corekit.tree(ws.root / "boards") == before


def test_a_fault_of_the_platform_still_answers_in_the_one_shape(ws, monkeypatch):
    def broken(ws, args):
        raise OSError("the disk is full")
    monkeypatch.setattr("core.board_ops.new", broken)

    out = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})

    assert list(out) == ["ok", "did", "errors", "warnings", "files", "next"] and not out["ok"]
    assert out["errors"][0]["class"] == "internal" and "the disk is full" in out["errors"][0]["got"]
    assert out["next"]["who"] == "none"


def test_a_page_that_is_no_text_does_not_break_a_refused_call(ws, tmp_path):
    board = new_board(ws)
    tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})
    (ws.root / "boards" / board / "page").mkdir()
    (ws.root / "boards" / board / "page" / "index.html").write_bytes(b"\xff\xfe\x00 not text")

    out = tools.call(ws, "style", {"action": "show", "board": board, "open": True})

    assert out["errors"][0]["class"] == "shape" and (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "show")


def test_the_lock_lies_in_the_workspace_however_its_folder_was_written(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ws = corekit.workspace("~/boards-of-mine")
    board = new_board(ws)
    monkeypatch.chdir(tmp_path)

    assert tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})["ok"]

    assert ws.root == (tmp_path / "home" / "boards-of-mine").resolve()
    assert [p.name for p in (ws.root / ".locks").iterdir()] == [f"boards-{board}.lock"]
    assert not (tmp_path / "~").exists()


def test_a_step_for_a_person_can_carry_the_call_that_follows_their_answer():
    assert answer.person("Keep this style?") == {"who": "person", "ask": "Keep this style?"}
    assert answer.person("Keep this style?", tool="style", args={"action": "show", "board": "b_00000000"}, fill=["said"]) == {
        "who": "person", "ask": "Keep this style?", "tool": "style", "args": {"action": "show", "board": "b_00000000"}, "fill": ["said"]}


def test_one_writer_holds_a_board_and_a_second_one_is_refused(tmp_path):
    ws = corekit.workspace(tmp_path / "ws", wait_s=0)
    board = new_board(ws)
    held = ws.host.lease(f"boards/{board}", 30)
    before = corekit.tree(ws.root / "boards")

    out = tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})

    assert not out["ok"] and out["errors"][0]["class"] == "busy" and corekit.tree(ws.root / "boards") == before
    held.release()
    assert tools.call(ws, "cast", {"action": "add_ref", "board": board, "files": [put(tmp_path, "a.png", png())]})["ok"]


def test_no_path_of_the_workspace_leaves_its_folder(ws):
    for unsafe in ("../x", "/etc/passwd", "boards/../../x", ""):
        with pytest.raises(ValueError):
            ws.path("boards", unsafe)
    assert ws.rel(ws.path("boards", "b_00000000", "board.json")) == "boards/b_00000000/board.json"
