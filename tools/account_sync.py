#!/usr/bin/env python3
"""CLI for portable Local <-> Cloud Account export, diff, and import sync.

Examples:
    .venv/bin/python tools/account_sync.py export --workspace <dir> --account <a_id> --out <bundle.zip> [--include-runs] [--include-user-memory]
    .venv/bin/python tools/account_sync.py diff --workspace <dir> --bundle <bundle.zip> [--account <a_id>]
    .venv/bin/python tools/account_sync.py import --workspace <dir> --bundle <bundle.zip> [--policy skip|rename|merge] [--name <new_name>] [--restore-user-memory]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import host  # noqa: E402
from core import sync  # noqa: E402
from core.answer import Refused  # noqa: E402
from core.workspace import Workspace  # noqa: E402


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export, diff, and import portable OpenClips Account bundles across local and cloud workspaces."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_export = subparsers.add_parser("export", help="Export an Account into a portable `.zip` bundle.")
    p_export.add_argument("--workspace", required=True, help="Source workspace directory.")
    p_export.add_argument("--account", required=True, help="Account id to export (e.g. a_12345678).")
    p_export.add_argument("--out", required=True, help="Destination `.zip` bundle file path.")
    p_export.add_argument("--include-runs", action="store_true", help="Include account runs/ history in the bundle.")
    p_export.add_argument(
        "--include-user-memory",
        action="store_true",
        help="Include workspace USER.md as user_memory.md in the bundle.",
    )

    p_import = subparsers.add_parser("import", help="Import a verified Account bundle into a workspace.")
    p_import.add_argument("--workspace", required=True, help="Target workspace directory.")
    p_import.add_argument("--bundle", required=True, help="Path to the `.zip` account bundle.")
    p_import.add_argument(
        "--policy",
        choices=list(sync.CONFLICT_POLICIES),
        default="skip",
        help="Conflict policy when the account id already exists (default: skip).",
    )
    p_import.add_argument("--name", default=None, help="Optional replacement name for the imported/renamed account.")
    p_import.add_argument(
        "--restore-user-memory",
        action="store_true",
        help="Restore bundled user_memory.md into USER.md if target USER.md is missing or empty.",
    )

    p_diff = subparsers.add_parser("diff", help="Inspect and diff a bundle against a target workspace (read-only).")
    p_diff.add_argument("--workspace", required=True, help="Target workspace directory.")
    p_diff.add_argument("--bundle", required=True, help="Path to the `.zip` account bundle.")
    p_diff.add_argument("--account", default=None, help="Optional target account id to compare against.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    ws = Workspace(args.workspace, host.Local(args.workspace))

    try:
        if args.command == "export":
            result = sync.export_account(
                ws,
                args.account,
                args.out,
                include_runs=bool(args.include_runs),
                include_user_memory=bool(args.include_user_memory),
            )
        elif args.command == "import":
            result = sync.import_account(
                ws,
                args.bundle,
                conflict_policy=args.policy,
                new_name=args.name,
                restore_user_memory=bool(args.restore_user_memory),
            )
        else:
            diff_report = sync.diff_account(ws, args.bundle, account_id=args.account)
            result = {"ok": True, **diff_report}
    except Refused as exc:
        err_out = {
            "ok": False,
            "command": args.command,
            "errors": exc.errors,
        }
        print(json.dumps(err_out, indent=2, ensure_ascii=False))
        return 1
    except Exception as exc:
        err_out = {
            "ok": False,
            "command": args.command,
            "errors": [
                {
                    "class": "internal",
                    "field": "",
                    "rule": str(exc),
                    "got": type(exc).__name__,
                    "fix": "Check arguments and workspace permissions, then retry.",
                }
            ],
        }
        print(json.dumps(err_out, indent=2, ensure_ascii=False))
        return 1

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
