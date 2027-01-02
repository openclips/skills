"""Account scope resolution for all 9 v2 tools.

Every v2 tool accepts an optional `account` id. When present, all Board/Run/Cast operations
execute inside `ws.for_account(account_id)` so Accounts remain strictly isolated under one
Workspace. When omitted:
- If `require_account=True`: auto-selects when the Workspace has exactly one Account; refuses
  when zero or multiple Accounts exist.
- If `require_account=False`: locates an explicit `board` or `run` across top-level legacy folders
  or Accounts, auto-selects a sole Account when no top-level legacy state exists, or falls back to
  the top Workspace for flat workspaces.
"""
from __future__ import annotations

from core import accounts, files, jobs, workspace
from core.answer import Refused, fault
from core.workspace import Workspace


def resolve(ws: Workspace, args: dict | None = None, *, require_account: bool = False) -> tuple[Workspace, str | None]:
    """Return `(scoped_workspace, account_id)` for a v2 tool call."""
    args = args or {}
    top = ws.top
    explicit = args.get("account")
    if explicit:
        accounts.get(top, explicit)
        return top.for_account(explicit), explicit

    if ws.account_id:
        return ws, ws.account_id

    known = accounts.ids(top)

    # If the caller named a board or run id, locate it if it lives in exactly one place.
    board_id = args.get("board")
    if isinstance(board_id, str) and board_id:
        if board_id in files.board_ids(top):
            return top, None
        hits = [aid for aid in known if board_id in accounts.board_ids(top, aid)]
        if len(hits) == 1:
            return top.for_account(hits[0]), hits[0]

    run_id = args.get("run")
    if isinstance(run_id, str) and run_id:
        if run_id in files.run_ids(top):
            return top, None
        hits = [aid for aid in known if run_id in accounts.run_ids(top, aid)]
        if len(hits) == 1:
            return top.for_account(hits[0]), hits[0]

    # Check if the plan names a board id inside an account.
    plan = args.get("plan")
    if isinstance(plan, dict) and isinstance(plan.get("board"), str):
        p_board = plan["board"]
        if p_board in files.board_ids(top):
            return top, None
        hits = [aid for aid in known if p_board in accounts.board_ids(top, aid)]
        if len(hits) == 1:
            return top.for_account(hits[0]), hits[0]

    if require_account:
        if len(known) == 1:
            return top.for_account(known[0]), known[0]
        if not known:
            raise Refused(fault("reference", "account", "this action runs inside an account", None,
                                "Create an account first with `account` (`action: create`)."))
        raise Refused(fault("reference", "account", "this workspace has several accounts: name one", None,
                            f"Set `account` to one of: {', '.join(known)}.", allowed=known))

    # Flat legacy workspace boards/runs take precedence when no account is named.
    if files.board_ids(top) or files.run_ids(top):
        return top, None
    if len(known) == 1:
        return top.for_account(known[0]), known[0]
    return top, None


def auto_approve(ws: Workspace, account_id: str | None, estimate: dict, approve: dict | None, *, film: str = "", again: bool = False, scope: str = "") -> tuple[dict | None, list[str]]:
    """Apply Account `budget_ceiling` and optional `auto_approve_under` (default 0.0).

    Never overrides an explicit approval, never spends above `budget_ceiling` with all that the Account
    paid and holds (`jobs.check_budget`, which the payment itself asks once more), and only auto-approves
    when `account.auto_approve_under > 0` and `0 < to_pay_usd <= auto_approve_under`. A sum that
    holds a snapshot, because the live price could not be read, always waits for a person. `film` is
    the sentence about where a finished film goes (`keep.told`), which no question shows here. `again`
    says that this very estimate was paid before and is only shown once more, so it adds nothing. `scope`
    is the Run whose own approved rest this estimate is, which is not counted twice.
    """
    if not account_id:
        return approve, []
    rec = accounts.get(ws.top, account_id)
    cost = float(estimate.get("to_pay_usd", estimate.get("total_usd", 0.0)) or 0.0)
    mine = ws.top.for_account(account_id)
    jobs.check_budget(mine, 0.0 if again else cost, jobs.rest_of(mine, scope, "") if scope else None)
    if approve is not None:
        return approve, []
    threshold = float(rec.get("auto_approve_under", 0.0) or 0.0)
    if threshold > 0.0 and 0.0 < cost <= threshold and estimate.get("digest"):
        if unread := jobs.unread(estimate):
            return None, [f"Not auto-approved: the live price of {', '.join(unread)} could not be read, so a person says yes to "
                          "the snapshot price or waits."]
        if jobs.undecided(estimate):
            return None, ["Not auto-approved: it is open which workspace pays for this, so a person says yes to the one that is named."]
        auto = {
            "estimate": estimate["digest"],
            "said": f"auto-approved under account threshold (${threshold:.2f})",
            "ceiling_usd": threshold,
            "how": "auto", "by": ws.who()["user"], "at": workspace.now(),   # nobody said these words, so nobody reads them as a yes
        }
        # Nobody was asked, so what the question would have said of the finished film is said here.
        warn = [f"Auto-approved ${cost:.2f} under account `{account_id}` threshold (${threshold:.2f}).{film}"]
        return auto, warn
    return None, []
