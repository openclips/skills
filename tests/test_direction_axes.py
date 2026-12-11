"""Offline tests for ADR-0014 Phase 5: Declarative direction_axes in Prompt Profiles."""
from __future__ import annotations

import yaml

from core import accounts, data, prompt, tools
from tests import corekit
from tools import validate


def test_resolve_direction_axes_priority_defaults_and_structured_warnings():
    needs = {
        "direction_axes": {
            "camera_motion": {
                "default": "static",
                "choices": {
                    "static": "Locked tripod camera.",
                    "slow_push": "Gentle optical push-in.",
                },
            },
            "gesture": {
                "default": "restrained",
                "choices": {
                    "restrained": "Minimal natural gestures.",
                    "expressive": "Open conversational gestures.",
                },
            },
        }
    }

    # 1. No direction passed -> zero cues emitted by default (backward compatibility!)
    cues_empty, warns_empty = prompt.resolve_direction_axes(needs)
    assert cues_empty == [] and warns_empty == []

    # 2. Item overrides manner; opt-in defaults fill remaining axes
    cues, warns = prompt.resolve_direction_axes(
        needs,
        manner_direction={"camera_motion": "static", "gesture": "restrained"},
        item_direction={"camera_motion": "slow_push"},
    )
    assert warns == []
    assert cues == ["Gentle optical push-in.", "Minimal natural gestures."]

    cues_def, warns_def = prompt.resolve_direction_axes(
        needs, item_direction={"camera_motion": "slow_push"}, apply_defaults=True,
    )
    assert warns_def == []
    assert cues_def == ["Gentle optical push-in.", "Minimal natural gestures."]

    # 3. Unknown axis and unknown value produce structured warnings (zero silent drops)
    cues_bad, warns_bad = prompt.resolve_direction_axes(
        needs,
        item_direction={"camera_motion": "whip_zoom", "made_up_axis": "foo"},
    )
    assert cues_bad == []
    codes = {w["code"] for w in warns_bad}
    assert codes == {"unknown_direction_value", "unknown_direction_axis"}

    # 4. Model without direction_axes warns cleanly when direction is supplied
    cues_no, warns_no = prompt.resolve_direction_axes({}, item_direction={"camera_motion": "static"})
    assert cues_no == []
    assert warns_no and warns_no[0]["code"] == "unsupported_direction_axes"


def test_plan_check_compiles_direction_axes_from_item_and_board_manner(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    acct = accounts.create(ws, name="Axis Brand")[0]["id"]
    scoped = ws.for_account(acct)

    # Fork a shipped style so the board has a valid manner.yaml, then patch `manner.direction`
    forked = tools.call(ws, "style", {"account": acct, "action": "fork", "pack": "creator-talking-reel"})
    assert forked["ok"] is True
    board_id = forked["board"]["id"]
    patched = tools.call(
        ws,
        "style",
        {
            "account": acct,
            "action": "patch",
            "board": board_id,
            "manner_patch": {"direction": {"camera_motion": "smooth_pan", "gesture": "restrained"}},
        },
    )
    assert patched["ok"] is True

    # Item overrides camera_motion -> slow_push, inherits gesture -> restrained from manner.yaml
    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["720x1280"],
        "items": [
            {
                "id": "clip1",
                "job": "video",
                "shape": "9:16",
                "seconds": 5,
                "resolution": "720p",
                "direction": {"camera_motion": "slow_push", "performance": "high_conviction"},
                "shots": [{"seconds": 5, "seen": "Presenter explaining a product metric at a desk."}],
            },
        ],
    }
    res = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": plan})
    assert res["ok"] is True
    compiled = res["prompts"]["clip1"]
    # Resolved from config/models.yaml direction_axes!
    assert "Gentle, steady optical push-in" in compiled
    assert "Minimal, unforced hand and head gestures" in compiled
    assert "Focused, decisive authority" in compiled
    assert "Controlled lateral camera glide" not in compiled  # overridden by item!

    # Unknown axis & choice surface warnings in plan check
    bad_plan = {
        **plan,
        "items": [
            {
                **plan["items"][0],
                "direction": {"camera_motion": "teleport", "nonexistent": "yes"},
            }
        ],
    }
    res_bad = tools.call(ws, "plan", {"account": acct, "action": "check", "plan": bad_plan})
    assert res_bad["ok"] is True
    joined_warns = "\n".join(str(w) for w in res_bad["warnings"])
    assert "unknown_direction_value" in joined_warns
    assert "unknown_direction_axis" in joined_warns


def test_motion_prompt_resolves_direction_axes_from_presenter_profile():
    pres_model = data.task("presenter.speak")["default"]
    needs = (data.model(pres_model) or {}).get("prompt") or {}
    assert "direction_axes" in needs
    mp = prompt.motion_prompt(
        "Speak directly to the lens.",
        needs=needs,
        direction_axes={"performance": "warm_conversational", "gesture": "expressive"},
    )
    assert "Approachable, lively conversational energy" in mp
    assert "Natural open-handed conversational gestures" in mp


def test_check_registry_validates_direction_axes_schema(tmp_path):
    assert validate.check_registry(corekit.ROOT) == []

    # Build minimal temp repo with an invalid direction_axes default
    fake_root = tmp_path / "repo"
    (fake_root / "config").mkdir(parents=True)
    (fake_root / "adapters" / "providers").mkdir(parents=True)
    (fake_root / "adapters" / "providers" / "dummy.py").write_text(
        "def prepare(): pass\ndef cost(): pass\ndef submit(): pass\ndef collect(): pass\n",
        encoding="utf-8",
    )
    bad_reg = {
        "providers": {"dummy": {"keys": ["DUMMY_KEY"]}},
        "tasks": {"clip.make": {"kind": "video", "default": "dummy-vid"}},
        "models": {
            "dummy-vid": {
                "provider": "dummy",
                "does": ["video"],
                "prompt": {
                    "direction_axes": {
                        "camera_motion": {
                            "default": "missing_choice",
                            "choices": {"static": "Locked camera."},
                        }
                    }
                },
            }
        },
    }
    (fake_root / "config" / "models.yaml").write_text(yaml.safe_dump(bad_reg), encoding="utf-8")
    fails = validate.check_registry(fake_root)
    assert any("missing_choice" in f for f in fails)
