"""Offline tests for ADR-0014 Phase 2: Explicit Cross-Run Artifact Reuse & $0 Money Gate."""
from __future__ import annotations

import struct
import sys
import wave
from io import BytesIO

import pytest

from core import accounts, files, perf, plans, runs, tools, workspace
from tests import corekit


def _wav_bytes(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack("<h", 0) * int(rate * seconds))
    return buf.getvalue()


def _seed_source_run(ws, board_id: str) -> tuple[str, dict[str, dict]]:
    """Create a completed source Run with voice, image (still), and video (body) manifest rows."""
    run_id = "r_00000001"
    raw_dir = ws.path("runs", run_id, "raw")
    raw_dir.mkdir(parents=True, exist_ok=True)

    voice_path = raw_dir / "vo-r1-a.wav"
    still_path = raw_dir / "still-r1-b.png"
    body_path = raw_dir / "body-r1-a.mp4"

    voice_path.write_bytes(_wav_bytes(2.0))
    still_path.write_bytes(corekit.png((30, 120, 210), size=16))
    body_path.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64)

    base_from = {"item": "a" * 64, "style": "s1", "assets": {}, "rows": []}
    rows = [
        {
            "id": "vo-r1-a",
            "item": "vo",
            "job": "voice",
            "source": "generated",
            "file": "raw/vo-r1-a.wav",
            "sha256": files.sha256(voice_path),
            "bytes": voice_path.stat().st_size,
            "width": None,
            "height": None,
            "seconds": 2.0,
            "model": "eleven-v3",
            "usd": 0.04,
            "record": "jobs/j_vo000001.json",
            "from": base_from,
            "at": workspace.now(),
        },
        {
            "id": "still-r1-a",
            "item": "still",
            "job": "image",
            "source": "generated",
            "file": "raw/still-r1-b.png",
            "sha256": files.sha256(still_path),
            "bytes": still_path.stat().st_size,
            "width": 16,
            "height": 16,
            "model": "nano-banana-pro",
            "usd": 0.08,
            "record": "jobs/j_st000001.json",
            "from": base_from,
            "at": workspace.now(),
        },
        {
            "id": "still-r1-b",
            "item": "still",
            "job": "image",
            "source": "generated",
            "file": "raw/still-r1-b.png",
            "sha256": files.sha256(still_path),
            "bytes": still_path.stat().st_size,
            "width": 16,
            "height": 16,
            "model": "nano-banana-pro",
            "usd": 0.08,
            "record": "jobs/j_st000002.json",
            "from": base_from,
            "at": workspace.now(),
        },
        {
            "id": "body-r1-a",
            "item": "body",
            "job": "video",
            "source": "generated",
            "file": "raw/body-r1-a.mp4",
            "sha256": files.sha256(body_path),
            "bytes": body_path.stat().st_size,
            "width": 1080,
            "height": 1920,
            "seconds": 5.0,
            "model": "veo-3-1",
            "usd": 0.60,
            "record": "jobs/j_bd000001.json",
            "from": base_from,
            "at": workspace.now(),
        },
    ]
    files.save_manifest(ws, run_id, {"version": files.MANIFEST_VERSION, "rows": rows})
    files.save_run(
        ws,
        {
            "version": files.RUN_VERSION,
            "id": run_id,
            "estimate": {
                "digest": "0123456789abcdef",
                "plan": "b" * 64,
                "board": {},
                "total_usd": 0.80,
                "to_pay_usd": 0.0,
                "rows": [],
                "leaves": [],
            },
            "takes": [],
            "picks": {
                "still": {
                    "row": "still-r1-b",
                    "sha256": rows[2]["sha256"],
                    "said": "picked b",
                    "how": "told",
                    "by": "tester",
                    "at": workspace.now(),
                }
            },
            "by": "tester",
            "at": workspace.now(),
        },
    )
    return run_id, {r["id"]: r for r in rows}


def _make_board(ws, account: str) -> str:
    res = tools.call(ws, "style", {"account": account, "action": "new", "name": "Reuse Board"})
    return res["board"]["id"]


def test_cross_run_reuse_zero_dollar_estimate_downstream_refs_and_materialization(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Brand A")[0]["id"]
    scoped = ws.for_account(acct)
    board_id = _make_board(ws, acct)
    src_run, src_rows = _seed_source_run(scoped, board_id)

    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["720x1280"],
        "items": [
            {
                "id": "vo",
                "job": "voice",
                "text": "Reused voiceover body.",
                "reuse_from": {"run": src_run},
            },
            {
                "id": "still",
                "job": "image",
                "shape": "9:16",
                "seen": "Opening studio desk frame.",
                "reuse_from": {"run": src_run},
            },
            {
                "id": "body",
                "job": "video",
                "shape": "9:16",
                "seconds": 5,
                "resolution": "720p",
                "shots": [{"seconds": 5, "seen": "Body demo clip."}],
                "reuse_from": {"run": src_run},
            },
            {
                "id": "hook",
                "job": "video",
                "shape": "9:16",
                "seconds": 5,
                "resolution": "720p",
                "frame": "still",
                "shots": [{"seconds": 5, "seen": "Brand new scroll-stop hook."}],
            },
            {
                "id": "words",
                "job": "speech",
                "ref": "vo",
                "says": "Reused voiceover body.",
            },
        ],
    }

    res = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan})
    assert res["ok"] is True
    assert not res.get("errors")
    new_run = res["run"]["id"]
    est = res["estimate"]

    # Reused items bill $0 and report saved_usd + reused_items
    by_item = {row["item"]: row for row in est["rows"]}
    assert by_item["vo"]["usd"] == 0.0 and by_item["vo"]["pays"] is False
    assert by_item["still"]["usd"] == 0.0 and by_item["still"]["pays"] is False
    assert by_item["body"]["usd"] == 0.0 and by_item["body"]["pays"] is False
    assert by_item["still"]["reused_from"]["row"] == "still-r1-b"  # honoured source pick!
    assert est["saved_usd"] > 0.0
    assert {e["item"] for e in est["reused_items"]} == {"vo", "still", "body"}

    # Only `hook` and `words` are billed (not vo, still, or body)
    paid_items = {row["item"] for row in est["rows"] if row["pays"]}
    assert paid_items == {"hook", "words"}
    assert est["total_usd"] == est["to_pay_usd"] > 0.0

    # Manifest in new run holds materialized $0 reused rows with verified bytes
    manifest = files.manifest(scoped, new_run)
    reused_rows = {r["item"]: r for r in manifest["rows"] if r["source"] == "reused"}
    assert set(reused_rows) == {"vo", "still", "body"}
    assert reused_rows["still"]["sha256"] == src_rows["still-r1-b"]["sha256"]
    assert reused_rows["still"]["usd"] == 0.0
    assert reused_rows["still"]["record"] == f"reused:{src_run}/still-r1-b"
    assert scoped.path("runs", new_run, reused_rows["still"]["file"]).is_file()

    # Downstream `hook` (frame="still") and `words` (ref="vo") do NOT wait for pick/ref!
    shown = runs.view(scoped, new_run)
    items_by_id = {it["id"]: it for it in shown["items"]}
    assert items_by_id["still"]["state"] == "made"
    assert items_by_id["vo"]["state"] == "made"
    assert items_by_id["hook"]["waits"] is None
    assert items_by_id["words"]["waits"] is None
    assert not shown["stale"]


def test_plan_level_reuse_from_all_reused_spends_zero_at_generate(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Brand Shorthand")[0]["id"]
    scoped = ws.for_account(acct)
    board_id = _make_board(ws, acct)
    src_run, _ = _seed_source_run(scoped, board_id)

    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["720x1280"],
        "reuse_from": {"run": src_run, "items": ["vo", "body"]},
        "items": [
            {"id": "vo", "job": "voice", "text": "Reused voiceover body."},
            {"id": "body", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "720p", "shots": [{"seconds": 5, "seen": "Body clip."}]},
        ],
    }

    chk = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan})
    assert chk["ok"] is True
    assert chk["estimate"]["total_usd"] == 0.0
    assert chk["estimate"]["to_pay_usd"] == 0.0
    assert chk["estimate"]["saved_usd"] > 0.0

    # `generate` needs no approval and spends $0
    gen = tools.call(ws, "generate", {"account": acct, "run": chk["run"]["id"]})
    assert gen["ok"] is True
    assert "nothing to pay" in gen["did"]
    assert gen["money"]["spent_usd"] == 0.0


def test_cross_run_reuse_enforces_account_isolation_integrity_and_kind(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    acct_a = accounts.create(ws, name="Tenant A")[0]["id"]
    acct_b = accounts.create(ws, name="Tenant B")[0]["id"]
    scoped_a = ws.for_account(acct_a)
    scoped_b = ws.for_account(acct_b)

    board_a = _make_board(ws, acct_a)
    board_b = _make_board(ws, acct_b)
    src_run_a, src_rows_a = _seed_source_run(scoped_a, board_a)

    # 1. Cross-Account reuse is strictly refused
    cross_plan = {
        "version": 1,
        "board": board_b,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Steal other account voice.", "reuse_from": {"run": src_run_a}},
        ],
    }
    res_cross = tools.call(ws, "plan", {"account": acct_b, "action": "check", "plan": cross_plan})
    assert res_cross["errors"]
    assert res_cross["errors"][0]["class"] == "reference"

    # 2. Unknown item in plan.reuse_from.items is refused
    bad_shorthand = {
        "version": 1,
        "board": board_a,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["instagram/reel"],
        "reuse_from": {"run": src_run_a, "items": ["ghost_item"]},
        "items": [{"id": "vo", "job": "voice", "text": "Hello."}],
    }
    res_bad_ref = tools.call(ws, "plan", {"account": acct_a, "action": "check", "plan": bad_shorthand})
    assert res_bad_ref["errors"]
    assert any("ghost_item" in str(e.get("got")) for e in res_bad_ref["errors"])

    # 3. Mismatched job kind (reusing voice row for image item) is refused
    bad_kind = {
        "version": 1,
        "board": board_a,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "still",
                "job": "image",
                "shape": "9:16",
                "seen": "Studio frame.",
                "reuse_from": {"run": src_run_a, "item": "vo"},
            },
        ],
    }
    res_kind = tools.call(ws, "plan", {"account": acct_a, "action": "check", "plan": bad_kind})
    assert res_kind["errors"]
    assert res_kind["errors"][0]["class"] == "shape"

    # 4. Wrong explicit sha256 is refused
    bad_sha = {
        "version": 1,
        "board": board_a,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "vo",
                "job": "voice",
                "text": "Voice.",
                "reuse_from": {"run": src_run_a, "sha256": "0" * 64},
            },
        ],
    }
    res_sha = tools.call(ws, "plan", {"account": acct_a, "action": "check", "plan": bad_sha})
    assert res_sha["errors"]
    assert res_sha["errors"][0]["field"].endswith(".sha256")

    # 5. Tampered source file on disk is refused (SHA-256 mismatch vs source manifest)
    scoped_a.path("runs", src_run_a, src_rows_a["vo-r1-a"]["file"]).write_bytes(b"corrupted-bytes")
    tampered = {
        "version": 1,
        "board": board_a,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Voice.", "reuse_from": {"run": src_run_a}},
        ],
    }
    res_tampered = tools.call(ws, "plan", {"account": acct_a, "action": "check", "plan": tampered})
    assert res_tampered["errors"]
    assert res_tampered["errors"][0]["class"] == "missing"


def test_perf_recut_proposal_includes_reuse_from_template(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Brand Perf")[0]["id"]
    run_id = "r_abcd1234"
    rows = [
        {
            "post_id": f"ig_base_{idx}",
            "channel": "instagram",
            "run_id": f"r_0000001{idx}",
            "hook_mechanism": "pattern_interrupt",
            "duration_s": 25.0,
            "views": 10000,
            "hook_3s_rate": 0.65,
            "avg_pct_viewed": 0.60,
            "completion_rate": 0.35,
            "shares": 120,
            "saves": 150,
        }
        for idx in range(3)
    ]
    rows.append(
        {
            "post_id": "ig_weak_hook",
            "channel": "instagram",
            "run_id": run_id,
            "hook_mechanism": "slow_intro",
            "duration_s": 25.0,
            "views": 4000,
            "hook_3s_rate": 0.25,     # way below 0.65 median -> low_hook
            "avg_pct_viewed": 0.72,   # strong body retention!
            "completion_rate": 0.45,
            "shares": 80,
            "saves": 100,
        }
    )
    perf.record_posts(ws, acct, rows)
    diag = perf.diagnose_account(ws, acct)
    proposal = next(p for p in diag["recut_proposals"] if p["post_id"] == "ig_weak_hook")
    assert proposal is not None
    assert proposal["reuse_from_template"] == {"run": run_id, "items": []}
    assert run_id in proposal["reuse_hint"]


class Reader(corekit.Easel):
    """The made-up provider as a voice: it reads a text, and each reading is another file."""

    def prepare(self, record, job):
        return {"model": record["api_id"], "text": job["prompt"]}

    def cost(self, record, request, usage=None):
        return {"usd": 0.05, "basis": "list", "read": str(record["price_read"])}

    def submit(self, record, request, folder):
        self.sent.append(request)
        return {"task": f"read-{len(self.sent)}"}

    def collect(self, record, handle, dest):
        self.fetched.append(handle)
        dest.write_bytes(_wav_bytes(1.0 + len(self.fetched)))
        return {"state": "done"}


def test_a_variant_pays_for_a_new_take_and_gets_the_new_take(tmp_path, monkeypatch):
    """A Plan may name a take by its short path (`raw/<take>`). The new Run's own take has the same name, so the old
    file must not lie there first: it would be taken for the paid result."""
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    (tmp_path / "packs" / "formats" / "talk.md").write_text(
        "---\nformat: talk\nkind: video\ntitle: A voice over a card\nvideos: [0, 1]\nevidence: made up for a test\n---\nOne voice.\n")
    corekit.easel(monkeypatch, tmp_path / "registry", corekit.REGISTRY.replace("models:\n", """  voice.speak: {purpose: Read a text., kind: voice, default: reed-1}
models:
  reed-1:
    provider: easel
    api_id: reed-one-2026
    usd_per_1k_characters: 0.1
    price_read: 2026-11-01
    does: [voice]
    takes: {text: {}}
    makes: {format: wav}
"""))
    reader = Reader()
    monkeypatch.setitem(sys.modules, "adapters.providers.easel", reader)
    ws = corekit.stage(tmp_path / "ws")
    acct = accounts.create(ws, name="Brand")[0]["id"]
    scoped, board = ws.for_account(acct), _make_board(ws, acct)
    plan = {"version": 1, "kind": "video", "format": "talk", "board": board, "sizes": ["1080x1920"], "items": [{"id": "vo", "job": "voice", "text": "Fresh bread at five."}],
            "edit": {"beats": [{"id": "card", "headline": "Fresh bread", "start": 0, "end": 2}]}}

    def call(tool, **args):
        out = tools.call(ws, tool, {"account": acct, **args})
        assert out["ok"], out["errors"]
        return out

    def make(run: str) -> dict:
        digest = call("plan", action="check", run=run, plan=files.plan(scoped, run))["estimate"]["digest"]
        call("generate", run=run, approve={"estimate": digest, "said": "yes, make it"})
        corekit.work(ws)
        call("generate", run=run)
        return next(row for row in files.manifest(scoped, run)["rows"] if row["item"] == "vo")

    first = call("plan", action="check", plan=plan)["run"]["id"]
    old = make(first)
    assert old["file"] == "raw/vo-r1-a.wav"
    call("plan", action="check", run=first, plan={**plan, "edit": {**plan["edit"], "audio": {"voice_file": old["file"]}}})
    second = call("plan", action="variants", run=first, plan={"variants": [{"label": "b", "voice_text": "Warm bread at six."}]})["variants"][0]["run"]
    assert not list(scoped.path("runs", second).glob("raw/*"))
    new = make(second)
    assert [one["text"] for one in reader.sent] == ["Fresh bread at five.", "Warm bread at six."] and len(reader.fetched) == 2
    assert new["file"] == old["file"] and new["sha256"] != old["sha256"] and new["seconds"] == 3.0
