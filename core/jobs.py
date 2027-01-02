"""The one gate that every paid request passes, and the record of each paid job.

A paid call has two halves. `quote` says what the requests cost and which files leave the
workspace, and it sends none of them. The price is the provider's own for the exact request where
the provider can say it, and else a snapshot of the registry that says its date. `pay` takes a
person's yes, which names that estimate by its digest, saves one record for each request and hands
it to the host to run. `run` takes a record to its end: the record is saved as `sent` before the
request leaves, and with the provider's handle before anyone waits. A request whose answer was
lost is `uncertain`: the provider may have accepted it, so it is never sent again by itself.

A record is one file, `<scope>/jobs/<job>.json`, where the scope is the board, the run or the use of
an Agent Tool that asked. The records are the one home of money and of what was sent where.

| State | Meaning | The money |
|---|---|---|
| `reserved` | Saved. Nothing is sent | Held |
| `sent` | The one request left. No answer is saved | Held |
| `accepted` | The handle is saved. Anyone may wait | Held |
| `done` | The file is in the workspace | What it cost |
| `refused` | A clear no. Nothing started. Its yes is used up | Released |
| `failed` | It started, then failed | What the provider billed |
| `uncertain` | The provider may have accepted it, or it ran and nobody can know what it billed | Held until a person settles it |

A job leaves `uncertain` only by a person's word (`settle`). When they found its task at the
provider and give the task's own id, the job goes on as `accepted`: what it made is fetched, and
its cost is the provider's count. A worker that cannot go on ends its job where the truth allows
an end: before the send, as `failed` at no cost. After the provider accepted it, the job stays
to be fetched for `STUCK_S` and then stops for a person, because the provider may bill it.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from adapters import pictures, providers
from core import accounts, data, files, media, shape, workspace, yes
from core.answer import Refused, fault
from core.workspace import Workspace

VERSION = 1
OPEN = ("reserved", "sent", "accepted")   # a worker still has something to do
HELD = (*OPEN, "uncertain")               # the estimate is held
RUN_S = 3600.0                            # the longest a worker may hold one job
UNTESTED = "untested"                     # what a record says where nobody has tried a thing on the model
FACES = ("any", UNTESTED)                 # what a record may say of faces for a request with one to be sent
LOST = "The answer to the one request was lost, so nobody knows whether the provider accepted it."
STUCK_S = 600.0     # how long a task may stand where nobody can read it (a state that the adapter does not know, a fetch that fails) before its job stops for a person
POLL_S = 5.0        # how often a worker that stays with its job asks the provider for a task that still runs
TAKE_UPS = 3        # how many workers are started for a job that none of them held, before it ends
TAKE_UP_S = 30.0    # how long a worker that was started is given to hold its job before another one is started
ASK_S = 15.0        # how long one call may ask for live prices in all: a call answers within 30 seconds
FRESH_S = 600.0     # how long a live price stands in for an answer that does not come. The job's own last look is before the money
PRICES = "prices.json"   # in a scope: the last answer about the price of each of its requests, for calls that ask nobody
PRICES_KEPT = 200
SCOPES = ("boards", "runs", "agent-tools")   # the kinds of scope that ask for paid work, by their folders
BUDGET = "budget"        # the lease under which a call looks at the budget of its Account and takes from it
BESIDE = "spent"         # in an Account: what was paid without a job, such as a model's look at a finished film, one file each
RUNNING, UNKNOWN, UNREAD = "running", "unknown", "unread"   # what the last look at a task of the provider showed
COPY = pictures.COPY
AS_IS = pictures.AS_IS   # what an estimate says of a bound picture that leaves as the approved file, byte for byte

_TEXT, _SUM = {"type": "string"}, {"type": "number"}
_RECORD = {"type": "object", "additionalProperties": False,
           "required": ["version", "id", "scope", "item", "take", "kind", "key", "approval", "provider", "model", "state",
                        "held_usd", "usd", "basis", "prompt", "request", "leaves", "makes", "handle", "files", "error", "at"],
           "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": r"j_[0-9a-f]{8}"},
                          "scope": _TEXT, "item": _TEXT, "take": _TEXT, "kind": _TEXT, "key": _TEXT, "provider": _TEXT,
                          "model": _TEXT, "prompt": _TEXT, "makes": _TEXT,
                          "state": {"type": "string", "enum": [*HELD, "done", "refused", "failed"]},
                          "approval": {"type": "object"},
                          "held_usd": _SUM, "usd": {}, "basis": {}, "handle": {}, "error": {},   # empty until the job has them
                          "request": {"type": "object"}, "leaves": {"type": "array"}, "files": {"type": "array"},
                          "at": {"type": "object"},
                          "quote": {"type": "object"},      # the price that the yes named, where the provider can say what a request costs
                          "price_now": {"type": "object"},  # what it asked instead when the request was about to leave: nothing was sent
                          "settled": {"type": "object"},    # what a person found, when the job was uncertain or never sent
                          "task": {"type": "object"},       # what the last look at the provider's task showed, and since when
                          "sent": {"type": "object"},       # what a request held that the provider turned away as busy
                          "adopted": {"type": "object"},    # the task that it had taken all the same, and when it was found
                          "taken_up": {"type": "object"}}}  # the workers that were started for it and did not hold it yet


def dollars(usd: float) -> str:
    """A sum as a person reads it, always shown with two decimal places (e.g. `$2.36`, `$0.40`)."""
    return f"${Decimal(str(round(float(usd), 6))).quantize(Decimal('0.01'), ROUND_HALF_UP)}"   # 0.175 is $0.18, before a yes and on the bill


def size(count: int) -> str:
    """A number of bytes as a person reads it."""
    return f"{count / 1_000_000:.1f} MB" if count >= 1_000_000 else f"{max(1, round(count / 1000))} kB"


def mint() -> str:
    """A new job's id. It holds no words."""
    return f"j_{workspace.token()}"


# --- the estimate ------------------------------------------------------------------------------

class Asking:
    """The live prices that one call may read: `until` when it may ask, and the `answers` that it has.
    One call asks each question once. With `apart` nobody is asked while a lock is held: `quote`
    stops with `Unpriced`, and `priced` asks outside of the lock and starts again. While it is only
    `looking` for what to ask, no lock is held and `quote` always stops, so nothing after it runs."""

    def __init__(self, apart: bool = False):
        self.until, self.apart, self.looking, self.answers = time.monotonic() + ASK_S, apart, apart, {}
        self.payers: dict[str, dict | None] = {}   # by provider: the workspace that pays there, when it could be found

    def hold(self, ws: Workspace, name: str):
        """The lock on a board or a run, once the prices are there."""
        return contextlib.nullcontext() if self.looking else ws.lease(name)

    def read(self, wanted: dict[str, dict], payers: dict[str, tuple] | None = None) -> None:
        """Ask who pays at the providers of `payers` (each with its adapter and the workspace that the last
        answer named), and then the questions of `wanted`, the first ones first. A question that is out
        of time is answered with that."""
        for provider, (adapter, before) in (payers or {}).items():
            self.payers[provider] = adapter.payer(self.until, before)
        for adapter in {id(one["adapter"]): one["adapter"] for one in wanted.values()}.values():
            mine = [question for question, one in wanted.items() if one["adapter"] is adapter]
            pairs = [(wanted[question]["record"], wanted[question]["request"]) for question in mine]
            self.answers.update(zip(mine, adapter.live_quotes(pairs, self.until), strict=True))


class Unpriced(Exception):
    """An estimate needs live prices (`wanted`) or who pays (`payers`), and its caller holds a lock that others wait for."""

    def __init__(self, wanted: dict[str, dict], payers: dict[str, tuple] | None = None):
        super().__init__("live prices are read outside of a lock")
        self.wanted, self.payers = wanted, payers or {}


def priced(do):
    """What `do(live)` returns: a function that takes a lock with `live.hold` and makes an estimate
    with `live`. It runs twice. First it looks for the prices that it needs, with no lock, and stops
    at its estimate: before that it only reads. The prices are read, and then it runs under the
    lock, once and with all that it needs. A look beside somebody who writes can see half of
    their work, so whatever is wrong with it is left for the run under the lock to say. That run
    stops for a price only when the board changed in between."""
    live = Asking(apart=True)
    try:
        do(live)
    except Unpriced as need:
        live.read(need.wanted, need.payers)
    except Exception:   # the run under the lock finds it again, if it is there
        pass
    live.looking = False
    while True:
        try:
            return do(live)
        except Unpriced as need:
            live.read(need.wanted, need.payers)


def quote(ws: Workspace, scope: str, asks: list[dict], live: Asking | None = None, keep: bool = True) -> tuple[dict, list[dict]]:
    """The estimate of some paid requests, and each request as it would be sent, with its ask.
    No request is sent and no file leaves. An ask names its `item`, `take` and `kind`, the `model`, the
    `job` (the prompt, the shape and the bound pictures) and where its file goes (`makes`).

    With `live` a provider that can say what a request costs is asked, and its answers are kept in
    the scope unless `keep` is false. Without it nobody is asked: the last live price stands, and
    else the snapshot of the registry (`_prices`). An ask may bring the job that already holds its
    request (`paid`), whose price is settled, and the one that was stopped because its price had
    changed (`stopped`).

    The digest covers the scope, every request, every price and every file that leaves. So a
    yes that names it names all of them, and a change to one of them makes it another estimate.
    A live price and a snapshot are two prices, also when the sums are the same, and so are a
    snapshot before anyone asked and one after nobody answered. The day on which a live price was
    read is left out, so the same price on the next day is the same estimate.

    An ask whose prompt waits for the answer of an earlier one (its `prompt` is None) brings its
    `plan` instead: the fixed things that its request is built from. It is priced from its
    request with no words, so its model must price a request by what it makes, as a picture
    model does. The digest covers its plan, with or without the prompt, so one yes covers the
    request that is built later; it can be paid only once it has its prompt. A bound picture
    that is `study` goes only with an ask that says it may carry one (`study`).
    """
    rows, leaves, sends, made = [], [], [], []
    for ask in asks:
        record = fit(ask)
        adapter = data.adapter(record)
        waits = ask["job"]["prompt"] is None
        request = adapter.prepare(record, {**ask["job"], "prompt": ""} if waits else ask["job"])
        bound = ask["job"].get("pictures") or ()
        if (study := [p["file"] for p in bound if p.get("rights") == "study"]) and not ask.get("study"):
            raise Refused(fault("rights", "pictures", "a `study` reference, someone else's picture, goes only to a style round",
                                study, "Leave the picture out, or add it again with `rights` that make it yours."))
        try:   # how large the request is as it leaves, where the adapter can say: a picture leaves no larger than the record allows
            weight = adapter.weigh(record, request, ws.root) if hasattr(adapter, "weigh") else None
        except pictures.TooLarge as no:
            raise Refused(fault("model", "pictures", f"a picture goes to {record['name']} no larger than its record allows", str(no),
                                "Bind a smaller picture, or use a model that takes it.")) from None
        except (OSError, ValueError) as no:   # a bound file that is gone, or is no longer the file that was approved
            raise Refused(fault("file", "pictures", "a picture that goes with a request is in the workspace, as it was approved",
                                str(no), "Put the file back as it was, or draw or add the picture again.")) from None
        frame = [ask["job"]["frame"]] if isinstance(ask["job"].get("frame"), dict) and ask["job"]["frame"].get("file") else []   # the picture that a clip starts on leaves too
        end_frame = [ask["job"]["end_frame"]] if isinstance(ask["job"].get("end_frame"), dict) and ask["job"]["end_frame"].get("file") else []
        audio_in = [ask["job"]["audio"]] if isinstance(ask["job"].get("audio"), dict) and ask["job"]["audio"].get("file") else []
        audio_in += [{"file": one["file"], "sha256": one["sha256"]} for one in ask["job"].get("voices") or ()]   # how each speaker sounds
        video_in = [ask["job"]["video"]] if isinstance(ask["job"].get("video"), dict) and ask["job"]["video"].get("file") else []
        sent = {p["file"]: {key: p[key] for key in ("bytes", "px", "as")} for p in (weight or {}).get("pictures", ())}
        gone = [{"file": p["file"], "sha256": p["sha256"], "to": record["provider"],
                 **({"sent": sent[p["file"]]} if p["file"] in sent else {})} for p in [*bound, *frame, *end_frame, *audio_in, *video_in]]
        leaves += gone
        made.append({"ask": ask, "record": record, "adapter": adapter, "request": request, "waits": waits, "weight": weight,
                     "leaves": gone})
    prices, payers = _prices(ws, scope, made, live, keep)
    if live is not None and live.looking:
        raise Unpriced({})
    for one, price in zip(made, prices, strict=True):
        ask, record, request, waits = one["ask"], one["record"], one["request"], one["waits"]
        if price.get("snapshot") != "no_key" and "workspace" not in price and payers.get(record["provider"]):
            price = {**price, "workspace": payers[record["provider"]]}
        rows.append({"item": ask["item"], "take": ask["take"], "kind": ask["kind"], "model": record["name"],
                     "provider": record["provider"], "usd": price["usd"], "basis": price["basis"], "price_read": price.get("read"),
                     **{key: price[key] for key in ("credits", "snapshot", "said", "workspace") if key in price},
                     **({"request_bytes": one["weight"]["bytes"]} if one["weight"] else {})})
        key = None if waits else \
            files.digest({"scope": scope, "item": ask["item"], "take": ask["take"], "model": record["name"], "request": request})
        part = files.digest({"scope": scope, "item": ask["item"], "take": ask["take"], "model": record["name"],
                             "plan": ask["plan"]}) if "plan" in ask else key
        sends.append({"ask": ask, "record": record, "request": None if waits else request, "usd": price["usd"],
                      "leaves": one["leaves"], "key": key, "part": part,
                      **({"quote": price} if hasattr(one["adapter"], "live_quotes") else {})})
    body = {"scope": scope, "total_usd": round(sum(row["usd"] for row in rows), 4), "rows": rows, "leaves": leaves}
    named = {**body, "rows": [_named(row) for row in rows], "keys": [send["part"] for send in sends]}
    return {"digest": files.digest(named)[:16], **body, **({"note": said} if (said := note(rows)) else {})}, sends


def _named(row: dict) -> dict:
    """A row of an estimate as its digest holds it: without what a failed look said, without the day of
    a live price, and with the workspace that pays by its id alone."""
    named = _without(row, "said", *(["price_read"] if str(row["basis"]).startswith("live") else []))
    return {**named, "workspace": str(row["workspace"]["id"])} if row.get("workspace") else named


def _prices(ws: Workspace, scope: str, made: list[dict], live: Asking | None, keep: bool) -> tuple[list[dict], dict]:
    """What each request costs, and by provider the workspace that pays there. A price holds `usd`, its
    `basis` and the day on which it was `read`. Where the
    provider can say what a request costs, also `credits`, and either a live `basis` or why the
    price is only a `snapshot` of the registry, with what was `said`:

    - `no_key`: there is no key to ask with. Nothing opens the network.
    - `unreachable`: the provider was asked, and gave no price. When it did not answer at all, a
      live price of the very same question that is younger than `FRESH_S` stands instead, so a slow
      service does not take back what it has just said. A clear no counts at once.
    - `files`: the price hangs on a file that leaves only after a yes. It is worked out here, and
      the provider is asked once the file is there, before anything is paid.
    - `not_asked`: this call asks nobody, and no live price was read for the request before.

    A request that a job already holds keeps the price and the workspace that its yes named. Who
    pays is asked like a price, and the last answer stands where nobody is asked or none came."""
    found, asked, paying = [], {}, {}
    for n, one in enumerate(made):
        ask, record, adapter, request = one["ask"], one["record"], one["adapter"], one["request"]
        if not hasattr(adapter, "live_quotes"):
            cost = adapter.cost(record, request)
            found.append({"usd": cost["usd"], "basis": cost["basis"], "read": cost.get("read")})
            continue
        if settled := (ask.get("paid") or {}).get("quote"):
            found.append(settled)
            continue
        why, stopped = adapter.unquoted(record, request), ask.get("stopped") or {}
        if why != "no_key" and hasattr(adapter, "payer"):
            paying[record["provider"]] = adapter
        if why != "no_key" and one["leaves"] and stopped.get("price_now") \
                and files.digest(_without(stopped["request"], "take")) == files.digest(_without(request, "take")):
            found.append(stopped["price_now"])   # read for this very request with its files, which a preview does not hold
            continue
        if why is None:
            asked[n] = adapter.price_key(record, request)
        found.append(_snapshot(one, why or "not_asked"))
    if not asked and not paying:
        return found, {}
    path = ws.path(scope, PRICES)
    kept = ws.read_json(path) if path.is_file() else {}
    known = kept.get("prices") or {}   # by the mark of the question
    payers = kept.get("payers") or {}
    if live is not None:
        def fresh(question: str) -> bool:
            was = known.get(question)
            return bool(was) and "why" not in was["price"] and workspace.age(was["at"]) <= FRESH_S

        # A request with no fresh price is asked about first: when the time is short, it is the one that needs it.
        missing = {question: made[n] for n, question in sorted(asked.items(), key=lambda ask: fresh(ask[1]))
                   if question not in live.answers}
        nobody_yet = {provider: (adapter, (payers.get(provider) or {}).get("id") or None)
                      for provider, adapter in paying.items() if provider not in live.payers}
        if (missing or nobody_yet) and live.apart:
            raise Unpriced(missing, nobody_yet)
        live.read(missing, nobody_yet)
        payers = {**payers, **{provider: who for provider, who in live.payers.items()
                               if who and (who["id"] or provider not in payers)}}   # one that was found stands until another one is
        now, read = workspace.now(), {}
        for question in asked.values():
            price = live.answers[question]
            if "why" in price and not price.get("refused") and fresh(question):
                read[question] = known[question]   # with its own time, so it does not grow older than it may
            else:
                read[question] = {"at": now, "price": price if "why" in price else {**price, "read": now[:10]}}
        known = {**_without(known, *read), **read}
        if keep:
            ws.write_json(path, {"version": VERSION, "prices": dict(list(known.items())[-PRICES_KEPT:]),
                                 **({"payers": payers} if payers else {})})
    for n, question in asked.items():
        if question in known:
            price = known[question]["price"]
            found[n] = _snapshot(made[n], price["why"], price.get("said")) if "why" in price else price
    return found, payers


def _snapshot(one: dict, why: str, said: str | None = None) -> dict:
    """The price of a request by the registry, with why it is no live one."""
    cost = one["adapter"].cost(one["record"], one["request"])
    return {"usd": cost["usd"], "credits": cost["credits"], "basis": cost["basis"], "read": cost.get("read"), "snapshot": why,
            **({"said": said} if said else {})}


def price_said(row: dict) -> str:
    """How a price is known, as a person reads it beside the sum."""
    credits = f"⚡{row['credits']:g}, " if row.get("credits") is not None else ""
    if str(row["basis"]).startswith("live"):
        return f"{credits}live price{', at most' if row['basis'] != 'live' else ''}"
    if row.get("snapshot"):
        return f"{credits}{'worked out from rates' if row['snapshot'] == 'files' else 'snapshot price'} of {row['price_read']}"
    return f"{row['basis']} price{', read on ' + row['price_read'] if row.get('price_read') else ''}"


_SNAPSHOT_SAID = {
    "unreachable": "{are} a snapshot of {read}, because the live price could not be read{said}. The real price may be different.",
    "no_key": "{are} a snapshot of {read}, because no API key is set. With a key, the live price is read before anything is paid.",
    "files": "{are} worked out from rates of {read}, because the service prices this work by its files, and no file leaves "
             "before a yes. The service is asked again once the files are there, and a higher price stops the job before "
             "anything is paid.",
    "not_asked": "{are} a snapshot of {read}. The live price is read before anything is paid.",
}


def note(rows: list[dict]) -> str:
    """What a person is told about the prices of an estimate: which are live, which are a snapshot
    and why, and which balance pays. Empty when no provider of the rows can say what a request costs."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("credits") is not None and (row.get("pays", True) or row.get("waits")):
            groups.setdefault(row.get("snapshot") or "live", []).append(row)
    said = []
    for why, mine in groups.items():
        items = list(dict.fromkeys(f"`{row['item']}`" for row in mine))
        of = f" of {', '.join(items)}" if len(groups) > 1 else ""
        are = f"The price{of} is" if len(items) == 1 else f"The prices{of} are"
        read = " and ".join(sorted({str(row["price_read"]) for row in mine}))
        if why == "live":
            said.append(f"{are} live, read from the service on {read} for exactly {'this request' if len(mine) == 1 else 'these requests'}.")
        else:
            words = next((f" ({row['said']})" for row in mine if row.get("said")), "")
            said.append(_SNAPSHOT_SAID[why].format(are=are, read=read, said=words))
    records = [data.model(row["model"]) for mine in groups.values() for row in mine]
    said += dict.fromkeys(data.adapter(data.model(row["model"])).payer_said(row["workspace"])
                          for mine in groups.values() for row in mine if row.get("workspace"))
    said += dict.fromkeys(getattr(data.adapter(record), "SPEND_NOTE", "") for record in records if record)
    return " ".join(part for part in said if part)


def told_already(rows: list[dict]) -> str:
    """What has left the computer before the yes, as a sentence for the question: the words of a request
    whose live price was asked for. Its files have not, unless an earlier yes sent them."""
    gone = [row for row in rows if str(row["basis"]).startswith("live") or row.get("snapshot") == "unreachable"]
    if not gone:
        return ""
    items = ", ".join(dict.fromkeys(f"`{row['item']}`" for row in gone))
    return f"To read the price, the words of {items} have already gone to {', '.join(dict.fromkeys(row['provider'] for row in gone))}. "


def unread(estimate: dict) -> list[str]:
    """The items that a yes would start now and whose live price was asked for and could not be read.
    Only a person's own yes to this very estimate pays them: no earlier yes and no threshold does."""
    return list(dict.fromkeys(row["item"] for row in estimate.get("rows") or ()
                              if row.get("snapshot") == "unreachable" and row.get("pays", True) and not row.get("waits")))


def undecided(estimate: dict) -> bool:
    """Whether it is open which workspace would pay for what a yes starts: several can and nobody chose
    one, a balance did not answer, or none was found. The question says so, and only a person's own
    yes to it pays: no threshold does."""
    return any(at.get("or") or at.get("unsure") or not at.get("id") for row in estimate.get("rows") or ()
               if row.get("pays", True) and (at := row.get("workspace")))


def fit(ask: dict) -> dict:
    """The record of the model that an ask names, when the model can do what is asked. What the
    provider would reject is refused here, before any estimate, with every reason at once and the
    models whose records say that they can do it all (`fits`). An ask whose pictures show a
    person's face says so (`faces`): its model's record must take a face as it is (`takes.faces: any`)."""
    if (errors := faults(ask)):
        raise Refused(*(bare(e) for e in errors))
    return data.model(ask["model"])


FOR_CALLER = ("need", "own", "also")   # what `faults` adds to an error for its caller, and no answer shows


def bare(error: dict) -> dict:
    """An error of `faults` as an answer shows it."""
    return {k: v for k, v in error.items() if k not in FOR_CALLER}


def faults(ask: dict) -> list[dict]:
    """Every error of `fit`, each with `need`: the part of the ask that it is about (`model`,
    `shape`, `seconds`, `resolution`, `pictures`, `faces`, `frame` or `frame_faces`), so that a
    caller can give the repair that its own flow allows; with `own`, the fix of the fault alone,
    and `also`, the sentence about the other models that `fix` ends with. The fixes here name
    only what the ask itself can change. Empty when the model can do it."""
    record = data.model(ask["model"])
    able = data.models(ask["kind"])
    if record is None or ask["kind"] not in (record.get("does") or ()):
        return [{**fault("model", "model", f"the model does `{ask['kind']}` jobs, by its record in the registry", ask["model"],
                         f"Use one of: {', '.join(able)}." if able else "Add a record for such a model to the registry.",
                         allowed=able), "need": "model", "own": "", "also": ""}]
    no = _unfit(record, ask)
    if not no:
        return []
    # A longer voice track must not steer a Presenter Take to another wallet.
    if ask["kind"] == "presenter":
        able = [name for name in able if data.model(name)["provider"] == record["provider"]]
    fits = [name for name in able if name != record["name"] and not _unfit(data.model(name), ask)]
    also = f" Or use a model that fits: {', '.join(fits)}." if fits else " No other suggested model fits it."
    return [{**fault(e["class"], e["field"], e["rule"], e["got"], e["fix"] + also, allowed=e.get("allowed"), fits=fits),
             "need": e["need"], "own": e["fix"], "also": also} for e in no]


def _unfit(record: dict, ask: dict) -> list[dict]:
    """Every reason why a model cannot take an ask, by its record; empty when it can.

    A clip's job holds its length (`seconds`), its quality (`resolution`) and the picture that it
    starts on (`frame`, empty while that picture is not picked). A face is taken where the record
    says `any`, and also where it says `untested`: nobody has tried it, so the plan check warns,
    and a short test at the lowest quality tells. Anything else is a no."""
    job, takes, makes = ask["job"], record.get("takes") or {}, record.get("makes") or {}
    found = []

    def refuse(need: str, field: str, rule: str, got, fix: str, allowed=None) -> None:
        found.append({**fault("model", field, rule, got, fix, allowed=allowed), "need": need})

    shapes = sorted((makes.get("sizes") or {}) or makes.get("shapes") or ())
    # A model of words makes no shape, and a picture with a `size` of its own (an Agent Tool that lays the answer on the input) names none.
    if ((shapes and ask["kind"] != "presenter" and "size" not in job) or "shape" in job) and job.get("shape") not in shapes:
        refuse("shape", "shape", f"{record['name']} makes its work in one of its own shapes", job.get("shape"),
           f"Ask for one of: {', '.join(shapes)}.", shapes)
    lengths = sorted(makes.get("seconds") or ())
    if "seconds" in job and (ask["kind"] == "video" or lengths):
        if job["seconds"] not in lengths:
            span = lengths_said(lengths)
            refuse("seconds", "seconds", f"{record['name']} makes a clip of {span}", job["seconds"],
               f"Set the length to one of the lengths that it makes ({span}), and let the shots fill it." if lengths else
               "Use a model that makes clips.", lengths)
    min_s, max_s = makes.get("min_seconds"), makes.get("max_seconds")
    if "seconds" in job and (min_s is not None or max_s is not None):
        sec = float(job["seconds"])
        if (min_s is not None and sec < float(min_s)) or (max_s is not None and sec > float(max_s)):
            fix = f"Set `seconds` between {min_s} and {max_s}."
            if ask["kind"] == "presenter" and min_s is not None and max_s is not None:
                fix = (f"Use {min_s}–{max_s} s of audio per Presenter Take. Split longer speech at sentence boundaries. "
                       "Changing `seconds` does not trim the recording.")
            refuse("seconds", "seconds", f"{record['name']} supports durations from {min_s} to {max_s} s", sec, fix)
    qualities = list(makes.get("resolutions") or ())
    if "resolution" in job and job["resolution"] not in qualities:
        refuse("resolution", "resolution", f"{record['name']} renders a clip at one of its own qualities", job["resolution"],
           f"Ask for one of: {', '.join(qualities)}.", qualities)
    most, bound = files.most_pictures(record), len(job.get("pictures") or ())
    if bound > most:
        refuse("pictures", "pictures", f"{record['name']} takes at most {most} picture(s) with one request", bound,
           f"Bind at most {most}: name fewer assets in the item, or use a model that takes more.", list(range(most + 1)))
    if ask.get("faces") and takes.get("faces") not in FACES:
        refuse("faces", "pictures", f"{record['name']} takes a picture of a person's face as it is, by its record",
           takes.get("faces"), "Draw the figure from its words alone.")
    if ask.get("speaks") and not makes.get("sound"):
        refuse("sound", "says", f"{record['name']} makes a clip with its own sound, by its record, for words said on camera",
           None, "Use a model that films speech, or leave `says` out and speak the words in a `voice` item.")
    if "frame" in job and ask["kind"] != "presenter":
        rules = files.first_frame(record)
        if rules is None:
            refuse("frame", "frame", f"{record['name']} starts a clip on a picture, by its record", None,
               "Leave `frame` out: the clip then follows the sheets of its assets.")
        else:
            if bound and not rules["pictures"]:
                refuse("frame", "frame", f"{record['name']} takes a first frame or reference pictures, and never both in one "
                   "request", bound, "Leave `frame` out to bind the sheets, or keep `frame`: the still then holds the assets.")
            if ask.get("frame_faces") and rules["faces"] not in FACES:
                refuse("frame_faces", "frame", f"{record['name']} starts a clip on a picture of a person's face, by its record",
                   rules["faces"], "Start the clip on a picture with nobody in it, or leave `frame` out.")
    if "end_frame" in job and ask["kind"] != "presenter":
        last_rules = files.last_frame(record)
        if last_rules is None:
            refuse("end_frame", "end_frame", f"{record['name']} supports First+Last Frame animation (`takes.last_frame`), by its record",
               None, "Leave `end_frame` out, or switch to a model whose record declares `takes.last_frame`.")
        else:
            if "frame" not in job:
                refuse("end_frame", "end_frame", "an `end_frame` requires an opening `frame` on the same clip",
                   None, "Set both `frame` and `end_frame` on the video item.")
            most_s = ((takes.get("last_frame") or {}) if isinstance(takes.get("last_frame"), dict) else {}).get("max_seconds")
            if most_s is not None and "seconds" in job and float(job["seconds"]) > float(most_s):
                refuse("seconds", "seconds", f"{record['name']} makes a clip between an opening and an ending frame of at most "
                   f"{most_s} s", job["seconds"], f"Set `seconds` to {most_s} or less, or leave `end_frame` out.")
            if bound and not last_rules["pictures"]:
                refuse("end_frame", "end_frame", f"{record['name']} takes a first+last frame pair without extra reference pictures",
                   bound, "Leave `assets` out when binding both `frame` and `end_frame`.")
            if ask.get("end_frame_faces") and last_rules["faces"] not in FACES:
                refuse("end_frame_faces", "end_frame", f"{record['name']} lands a clip on a picture of a person's face, by its record",
                   last_rules["faces"], "End the clip on a picture with nobody in it, or leave `end_frame` out.")
    return found


def lengths_said(lengths: list[int]) -> str:
    """The lengths of clip that a model makes, as a rule and the guide say them."""
    if not lengths:
        return "no clip"
    if lengths == list(range(lengths[0], lengths[-1] + 1)):
        return f"{lengths[0]} to {lengths[-1]} s"
    return ", ".join(f"{n} s" for n in lengths)


# What a record may say `untested` of, by its place under `takes`, in the words of a warning.
UNTRIED = {
    "faces": "a picture of a face as a reference",
    "first_frame.faces": "a first frame with a face in it",
    "last_frame.faces": "a last frame with a face in it",
}


def untried(record: dict, ask: dict) -> list[str]:
    """What nobody has tried on this model and the ask needs, each by its place under `takes` of
    the record: a face as a reference picture (`faces`), a face in the picture that a clip
    starts on (`first_frame.faces`), or a face in the picture that a clip lands on (`last_frame.faces`)."""
    takes, first, last = record.get("takes") or {}, files.first_frame(record) or {}, files.last_frame(record) or {}
    found = ["faces"] if ask.get("faces") and takes.get("faces") == UNTESTED else []
    if ask.get("frame_faces") and first.get("faces") == UNTESTED:
        found.append("first_frame.faces")
    if ask.get("end_frame_faces") and last.get("faces") == UNTESTED:
        found.append("last_frame.faces")
    return found


def unproven(record: dict, ask: dict) -> list[str]:
    """What nobody has tried on this model and the ask needs, in words."""
    return [UNTRIED[field] for field in untried(record, ask)]


# --- the yes -----------------------------------------------------------------------------------

def wrong_yes(got: str, digest: str) -> dict:
    """The error of a yes that names another estimate than the one that would be paid now."""
    return fault("approval", "approve.estimate", "a yes pays only the estimate that it names", got,
                 "Show the person the estimate of this answer and ask again.", allowed=[digest])


_NO_YES = {   # what the caller does next, by why the words are no yes (`core/yes.py`)
    yes.REFUSED: "Pay nothing. Stop and ask the person for an explicit yes after showing the current estimate; never pass a refusal or unrelated command in `approve.said`.",
    yes.DEPENDS: "This yes hangs on a condition, so it pays nothing. Show the person the current estimate and ask for a clear yes or no.",
    yes.FREE: "They ask for what costs nothing, so nothing is paid. Take the free way when there is one, or say that this one costs money and ask again.",
    yes.LOOK: "They want to see something before anything is paid. Show it, then ask for a clear yes.",
    yes.UNKNOWN: "These words hold more than a yes, or are in a language that is not read here, so they were not understood. If the person does say yes with them, make the "
                 "same call again with the same words and their meaning behind them in brackets, such as `da, ali bez muzike (yes, do it)`. The person is not asked again for "
                 "that. If they ask for something else, do that first and show the new estimate. Never add a yes that the person did not give.",
}


def check_approval_said(said: object, estimate: dict | None = None) -> None:
    """Let only words that say yes pass as `approve.said`. A refusal, a question, a condition or a wish pays nothing. A sum
    that the words name is the most that they pay, so an `estimate` above it needs another yes."""
    if (why := yes.why_not(said)):
        raise Refused(fault("approval", "approve.said", "an approval `said` must contain the person's explicit affirmative confirmation",
                            str(said or "").strip(), _NO_YES[why]))
    if estimate is not None:
        _check_sum(said, estimate)


def _check_sum(said: object, estimate: dict, paid: float = 0.0) -> None:
    """Refuse what would cost more than the sum in the words of a yes. `paid` is what the same words have paid before, outside of this Estimate."""
    sums = yes.sums(said)
    usd, credits, parts = _asked(estimate)
    parts, paid = (parts, 0.0) if sums.get("each") else (1, paid)
    more = f", together with {dollars(paid)} that was already paid under the same words" if paid else ""
    if "credits" in sums and (credits is None or round(credits * (1 + (paid / usd if usd else 0.0))) > sums["credits"] * parts):
        named, asked = f"{sums['credits']:g} credits", f"{credits:g} credits ({dollars(usd)})" if credits is not None else f"{dollars(usd)}, in dollars and not in credits"
    elif "usd" in sums and round(usd + paid, 2) > round(sums["usd"] * parts, 2):
        named, asked = dollars(sums["usd"]), dollars(usd)
    else:
        return
    raise Refused(fault("approval", "approve.said", f"the person named {named}, and this Estimate is {asked}{more}: a yes pays no more than the sum in it", str(said).strip(),
                        f"Pay nothing. Tell the person both numbers and ask for a yes to {asked}, or make an Estimate for less."))


def _asked(estimate: dict, later: bool = False) -> tuple[float, float | None, int]:
    """What a yes to an Estimate pays: dollars, credits where it is counted in them, and how many parts. What waits for a pick is no part of it, unless `later`."""
    rows = [row for row in estimate.get("rows") or () if row.get("usd") and (row.get("pays", True) or later and row.get("waits"))]
    credits = sum(row["credits"] for row in rows) if rows and all(row.get("credits") is not None for row in rows) else estimate.get("credits")
    return float(estimate.get("to_pay_usd", estimate.get("total_usd") or 0.0) or 0.0), credits, max(1, len(rows))


def most_said(said: object, estimate: dict) -> float | None:
    """The sum in the words of a yes, in dollars, for all the work of this Estimate and what follows it. None when they name none."""
    sums, (_, credits, parts) = yes.sums(said), _asked(estimate, later=True)
    usd = sum(row["usd"] for row in estimate.get("rows") or () if row.get("pays", True) or row.get("waits"))
    found = [sums["usd"]] if "usd" in sums else []
    if "credits" in sums:
        found.append(sums["credits"] * usd / credits if credits else 0.0)
    return round(min(found) * (parts if sums.get("each") else 1), 4) if found else None


def under_words(found: list[dict], said: object) -> float:
    """What the jobs that these words paid cost, hold or may still be billed."""
    return sum(money([record for record in found if record["approval"].get("said") == said]).values())


def pay(ws: Workspace, scope: str, estimate: dict, sends: list[dict], approve: dict) -> list[dict]:
    """Start each request of an approved estimate once, and return its job. The caller holds
    the scope's lease.

    `sends` are some or all of the estimate's, each with its request: a request that waits for an
    earlier answer is paid by a later call with the same yes. A yes that is already stored (it
    has `how`) is kept as it was given.

    The yes names the estimate by its digest: another digest pays nothing. A request whose key
    a job of this scope already has is not started again: that job is returned, whatever its
    state, and nothing is paid. For each new request the money is held and the record is saved
    before the host is asked to run it, so nothing that a later call cannot find was ever
    started. An ask may bring the id that its job gets (`id`). What would take an Account over its
    `budget_ceiling` pays nothing, whoever said yes to it.
    """
    if approve["estimate"] != estimate["digest"]:
        raise Refused(wrong_yes(approve["estimate"], estimate["digest"]))
    if "how" not in approve:
        check_approval_said(approve.get("said"))
    ceiling = approve.get("ceiling_usd")
    if ceiling is not None and not (isinstance(ceiling, int) and not isinstance(ceiling, bool)) \
            and not (isinstance(ceiling, float) and math.isfinite(ceiling)):
        # A ceiling that is no number is under no estimate and over none: it would pay as no ceiling does.
        raise Refused(fault("approval", "approve.ceiling_usd", "the ceiling of a yes is a finite number of dollars", str(ceiling),
                            f"Leave the ceiling out, or set it to {estimate['total_usd']} or more."))
    if ceiling is not None and ceiling < estimate["total_usd"]:
        raise Refused(fault("approval", "approve.ceiling_usd", "the ceiling of a yes covers its estimate", ceiling,
                            f"Leave the ceiling out, or set it to {estimate['total_usd']} or more."))
    if any(send["request"] is None for send in sends):
        raise ValueError("a request that waits for an earlier answer is paid once it has its prompt")
    told = approve if "how" in approve else {"estimate": estimate["digest"], "ceiling_usd": ceiling, "said": approve["said"],
                                            "how": "told", "by": ws.who()["user"], "at": workspace.now()}
    known = {record["key"]: record for record in records(ws, scope)}
    new = [{**send, "id": send["ask"].get("id") or mint()} for send in sends if send["key"] not in known]
    begun, starts = sum(money([record for record in known.values() if record["approval"].get("estimate") == estimate["digest"]]).values()), sum(send["usd"] for send in new)
    if approve.get("how") != "auto":   # a sum that a person named holds for all that their words pay, also wave by wave
        _check_sum(approve["said"], estimate, max(0.0, round(under_words([*known.values()], approve["said"]) + starts - _asked(estimate)[0], 4)))
    # The whole estimate has to fit, also what a later call pays under this yes, so that no work stops halfway for it.
    whole = max(estimate.get("whole_usd", estimate["total_usd"] - begun), starts) if new else 0.0
    rest = rest_of(ws, scope, estimate["digest"]) if new and ws.account_id else None
    with _in_budget(ws, whole, rest):
        for i, send in enumerate(new):   # all the money is held before one record says so
            if _file(ws, scope, send["id"]).exists():
                raise RuntimeError(f"the job id {send['id']} is taken: make the call again")
            if (no := ws.host.hold(send["id"], send["usd"])):
                for held in new[:i]:
                    ws.host.settle(held["id"], 0.0)
                raise Refused(fault("money", "approve", "the host holds the money of a job before it is sent", no,
                                    "Raise the limit that refused, or ask for less."))
        for send in new:
            ask = send["ask"]
            known[send["key"]] = _write(ws, {
                "version": VERSION, "id": send["id"], "scope": scope, "item": ask["item"], "take": ask["take"],
                "kind": ask["kind"], "key": send["key"], "approval": told, "provider": send["record"]["provider"],
                "model": send["record"]["name"], "state": "reserved", "held_usd": send["usd"], "usd": None, "basis": None,
                "prompt": ask["job"]["prompt"], "request": send["request"], "leaves": send["leaves"], "makes": ask["makes"],
                "handle": None, "files": [], "error": None, "at": {"reserved": told["at"]},
                **({"quote": send["quote"]} if "quote" in send else {})})
        if rest:
            _keep(ws, rest, scope, whole - starts)
    for send in new:
        ws.spawn(send["id"])
    return [known[send["key"]] for send in sends]


# --- the budget of an Account --------------------------------------------------------------------

def beside(ws: Workspace) -> list[dict]:
    """What an Account paid, or may be billed for, without a job: one record each, with its state (`held`, `uncertain`, `paid` or `released`)."""
    found = [ws.read_json(path) for path in sorted(ws.path(BESIDE).glob("p_*.json"))]
    looks, known = ws.path("video_lab", "ledger.json"), {one["id"] for one in found}   # a row from before these records were kept names none
    rows = ws.read_json(looks) if looks.is_file() else []
    return found + [{"id": None, "what": row.get("sub_action"), "state": "paid", "usd": float(row.get("usd") or 0.0), "at": row.get("at")}
                    for row in rows if isinstance(row, dict) and row.get("held") not in known]


def beside_money(ws: Workspace) -> dict:
    """The money of all that, as `money` counts that of jobs. Of a payment that is `uncertain`, a part can be known (`sure_usd`)."""
    found = beside(ws)
    known = sum(one["usd"] for one in found if one["state"] == "paid") + sum(one.get("sure_usd", 0.0) for one in found if one["state"] == "uncertain")
    return {"spent_usd": round(known, 4), "held_usd": round(sum(one["usd"] for one in found if one["state"] == "held"), 4),
            "uncertain_usd": round(sum(_unsettled(one) for one in found if one["state"] == "uncertain"), 4)}


def _unsettled(one: dict) -> float:
    """How much of an `uncertain` payment nobody knows to have been billed."""
    return round(one["usd"] - one.get("sure_usd", 0.0), 6)


def budget(ws: Workspace, but: Path | None = None) -> dict | None:
    """The `budget_ceiling` of an Account and what is left of it. None for an Account without one, and outside of an Account.
    What was paid counts, and so does what is held, what may still be billed (`uncertain`), and the rest of an Estimate that a
    person approved as a whole (`kept`), except the one in the file `but`."""
    ceiling = accounts.get(ws.top, ws.account_id).get("budget_ceiling") if ws.account_id else None
    if ceiling is None:
        return None
    jobs_, others = money([_read(ws, path) for kind in SCOPES for path in ws.path(kind).glob("*/jobs/j_*.json")]), beside_money(ws)
    rests = [(path.stem, ws.read_json(path)) for path in sorted(ws.path(BESIDE).glob("w_*.json")) if path != but]
    rests = [{"id": name, **one} for name, one in rests if ws.path(one["scope"]).is_dir()]   # work that is gone keeps no room
    now = {key: round(jobs_[key] + others[key], 4) for key in jobs_}
    now["kept_usd"] = round(sum(one["usd"] for one in rests), 4)
    used = round(sum(now.values()), 4)
    unsure = [{"id": one["id"], "what": one["what"], "usd": _unsettled(one), "at": one["at"]} for one in beside(ws) if one["state"] == "uncertain"]
    kept = [{key: one[key] for key in ("id", "scope", "usd", "at")} for one in rests]
    return {"ceiling_usd": ceiling, "used_usd": used, "left_usd": max(0.0, round(ceiling - used, 4)), **now,
            **({"kept": kept} if kept else {}), **({"unsure": unsure} if unsure else {})}


def check_budget(ws: Workspace, adds: float, but: Path | None = None) -> None:
    """Refuse what would take an Account over its `budget_ceiling`, together with all that it paid and holds."""
    if adds > 0 and (now := budget(ws, but)) and round(now["used_usd"] + adds, 4) > now["ceiling_usd"]:
        whole = math.ceil(round((now["used_usd"] + adds) * 100, 4)) / 100
        kept = f" ({dollars(now['kept_usd'])} of it is kept for the rest of work that was approved)" if now["kept_usd"] else ""
        rests = [f"{one['id']} ({one['scope']}, {dollars(one['usd'])})" for one in now.get("kept", ())]
        unsure = [f"{one['id']} ({one['what']}, {dollars(one['usd'])})" for one in now.get("unsure", ())]
        raise Refused(fault("budget", "budget_ceiling",
                            f"this would exceed the budget of the account: {dollars(now['used_usd'])} is paid or held{kept}, this adds {dollars(adds)}, and "
                            f"`budget_ceiling` is {dollars(now['ceiling_usd'])} for everything together", adds,
                            f"Ask the person. If they want more, raise it with `account` (`action: update`, `account: {ws.account_id}`, `budget_ceiling: {whole:.2f}` "
                            "or higher). Or ask for less." + (f" The room of approved work ends with it. When the person gives {', '.join(rests)} up, say so with `job` "
                                                              "(`action: settle`, `accepted: false`)." if rests else "") + (f" Nobody knows whether {', '.join(unsure)} was billed. When the provider's own list shows that it was not, "
                                                              "say so with `job` (`action: settle`, `accepted: false`)." if unsure else "")))


@contextlib.contextmanager
def _in_budget(ws: Workspace, adds: float, but: Path | None = None):
    """Check the budget and hold it until the payment is written down, so that two calls at once never take the same rest."""
    if adds <= 0 or budget(ws) is None:
        yield
        return
    with ws.lease(BUDGET):
        check_budget(ws, adds, but)
        yield


def rest_of(ws: Workspace, scope: str, digest: str) -> Path:
    """Where it stands how much of an approved Estimate is not started yet. The budget keeps that much free while the work can still go
    on. A Run has one approval at a time, and a Board can have several rounds and drawings."""
    return ws.path(BESIDE, f"w_{files.digest([scope] if scope.startswith('runs/') else [scope, digest])[:16]}.json")


def _keep(ws: Workspace, path: Path, scope: str, usd: float) -> None:
    if usd > 1e-6:
        ws.write_json(path, {"version": VERSION, "scope": scope, "usd": round(usd, 4), "at": workspace.now()})
    else:
        path.unlink(missing_ok=True)


def keep_at_most(ws: Workspace, scope: str, usd: float, digest: str = "") -> None:
    """Give back what the rest of approved work does not need any more: it became smaller, or it was given up."""
    path = rest_of(ws, scope, digest) if ws.account_id else None
    if path and path.is_file() and (was := ws.read_json(path))["usd"] > usd + 1e-6:
        if usd > 1e-6:
            ws.write_json(path, {**was, "usd": round(usd, 4)})
        else:
            path.unlink(missing_ok=True)


_CALLS: dict[str, object] = {}   # the leases of the payments that calls of this process are making now


def hold_beside(ws: Workspace, what: str, usd: float, mark: str = "") -> dict | None:
    """Write down a payment of an Account that no job makes, before it leaves. It counts for the budget as held until
    `settle_beside` says what it cost, and until then nobody else can settle it. `mark` is the digest of its Estimate."""
    if not ws.account_id or usd <= 0:
        return None
    with _in_budget(ws, usd):
        one = {"version": VERSION, "id": f"p_{workspace.token()}", "what": what, "mark": mark, "state": "held", "usd": round(usd, 6), "at": workspace.now()}
        _CALLS[one["id"]] = ws.host.lease(f"{BESIDE}/{one['id']}", RUN_S, wait=0)
        ws.write_json(ws.path(BESIDE, f"{one['id']}.json"), one)
    return one


def settle_beside(ws: Workspace, held: dict | None, usd: float | None, unsure: float = 0.0, **more) -> dict | None:
    """Say what such a payment cost, and how much more may still be billed (`unsure`): that part stays counted until a person says
    what the provider's own list shows (`job`, `action: settle`). With no sum at all it is the whole payment."""
    if held is None:
        return None
    usd, unsure = (0.0, held["usd"]) if usd is None else (round(float(usd), 6), round(unsure, 6))
    now = {**{key: value for key, value in held.items() if key != "sure_usd"}, **more, "usd": round(usd + unsure, 6),
           **({"state": "uncertain", "sure_usd": usd} if unsure > 0 else {"state": "paid" if usd else "released"})}
    ws.write_json(ws.path(BESIDE, f"{held['id']}.json"), now)
    if (call := _CALLS.pop(held["id"], None)):
        call.release()
    return now


def unsure_beside(one: dict | None) -> str:
    """What a person is told of a payment that may have been billed, wholly or in part."""
    return "" if one is None or one["state"] != "uncertain" else (
        f"Nobody knows whether {dollars(_unsettled(one))} for {one['what']} was billed, so it stays counted as {one['id']}. When the provider's own list shows that it was "
        f"not, say so with `job` (`action: settle`, `job: {one['id']}`, `accepted: false`).")


def settle_by_word(ws: Workspace, one: str, accepted: bool, said: str, usd: float | None = None) -> dict:
    """End what is open of such a payment with what a person found at the provider, or give back the room of approved work (`w_`)."""
    path = ws.path(BESIDE, f"{one}.json") if one[2:].isalnum() else None
    if path is None or not path.is_file():
        raise Refused(fault("reference", "job", "`job` is the id of a payment of this account", one, "Use the id that the answer or `context` (`budget`) names, with the `account` that paid."))
    word = {"accepted": accepted, "said": said, "by": ws.who()["user"], "at": workspace.now()}
    if one.startswith("w_"):
        if accepted:
            raise Refused(fault("shape", "accepted", "the room of approved work is given back with `accepted: false`", accepted, "Leave it when the work goes on: it ends with the work."))
        with ws.lease(BUDGET):
            rest = ws.read_json(path)
            path.unlink()
        return {"id": one, "what": f"room for the rest of {rest['scope']}", "state": "released", "usd": 0.0, "at": word["at"], "settled": word}
    if (call := ws.host.lease(f"{BESIDE}/{one}", RUN_S, wait=0)) is None:
        raise Refused(fault("busy", "job", "a payment is settled after the call that makes it has ended", one, "That call still runs, and it says itself what it cost. Look again when it has answered."))
    try:
        with ws.lease(BUDGET):
            held = ws.read_json(path)
            if held["state"] not in ("held", "uncertain"):
                raise Refused(fault("time", "job", "a person settles a payment that nobody has settled yet", held["state"], "Nothing is to be done: its sum is known."))
            sure = held.get("sure_usd", 0.0)
            return settle_beside(ws, held, sure + ((held["usd"] - sure if usd is None else usd) if accepted else 0.0), settled=word)
    finally:
        call.release()


# --- the records -------------------------------------------------------------------------------

def _file(ws: Workspace, scope: str, job_id: str) -> Path:
    return ws.path(scope, "jobs", f"{job_id}.json")


def _write(ws: Workspace, record: dict) -> dict:
    if (errors := shape.faults(record, _RECORD, what="a job record")):
        raise ValueError(f"refusing to write a job record that fails its check: {errors}")
    ws.write_json(_file(ws, record["scope"], record["id"]), record)
    return record


def _save(ws: Workspace, record: dict, state: str, **changed) -> dict:
    """Save a record in its next state, whole, before anything else happens."""
    return _write(ws, {**record, **changed, "state": state, "at": {**record["at"], state: workspace.now()}})


def _read(ws: Workspace, path: Path) -> dict:
    record = ws.read_json(path)
    if not isinstance(record, dict) or record.get("version") != VERSION or shape.faults(record, _RECORD):
        raise Refused(fault("version", ws.rel(path), f"this version of the core reads a job record of version {VERSION}",
                            record.get("version") if isinstance(record, dict) else None,
                            "Open the workspace with the version of the core that wrote it.", allowed=[VERSION]))
    return record


def idle(ws: Workspace, job_id: str) -> bool:
    """Whether no worker holds this job now."""
    held = ws.host.lease(f"jobs/{job_id}", RUN_S, wait=0)
    if held is not None:
        held.release()
    return held is not None


def _now(ws: Workspace, path: Path) -> dict:
    """A record as it reads now. A record that is still `sent` while no worker holds it reads
    as `uncertain`: its sender is gone, and so is the answer. It is read a second time after
    the job was found free, because its worker may have ended it between the two looks."""
    record = _read(ws, path)
    if record["state"] == "sent" and idle(ws, record["id"]):
        record = _read(ws, path)
        if record["state"] == "sent":
            return {**record, "state": "uncertain", "error": LOST}
    return record


def records(ws: Workspace, scope: str) -> list[dict]:
    """Every job of a board or a run as it reads now, the oldest first."""
    found = [_now(ws, path) for path in ws.path(scope, "jobs").glob("j_*.json")]
    return sorted(found, key=lambda r: (r["at"]["reserved"], r["id"]))


def find(ws: Workspace, job_id: str) -> dict:
    """One job by its id, as it reads now, whichever board or run asked for it."""
    paths = [p for kind in SCOPES for p in ws.path(kind).glob(f"*/jobs/{job_id}.json")] if shape_ok(job_id) else []
    if not paths:
        raise Refused(fault("reference", "job", "`job` is the id of a job of this workspace", job_id,
                            "Use the id that the paying call returned, or call `status`."))
    return _now(ws, paths[0])


def shape_ok(job_id: str) -> bool:
    return not shape.faults(job_id, _RECORD["properties"]["id"])


def _handle_meta(handle: object) -> dict | None:
    """Extract safe, non-secret provider identifiers (creative/task IDs & URLs) from a job handle."""
    if not isinstance(handle, dict):
        return None
    meta: dict = {}
    for src_key, dst_key in (
        ("creative_id", "creative_id"),
        ("creativeId", "creative_id"),
        ("workspace_id", "workspace_id"),
        ("workspaceId", "workspace_id"),
        ("job_id", "provider_job_id"),
        ("id", "provider_job_id"),
        ("task_id", "provider_job_id"),
        ("video_id", "provider_job_id"),
        ("creative_url", "creative_url"),
        ("url", "creative_url"),
    ):
        val = handle.get(src_key)
        if val is not None and dst_key not in meta:
            sval = str(val).strip()
            if sval and "token" not in sval.lower() and "key=" not in sval.lower():
                meta[dst_key] = sval
    return meta or None


def brief(record: dict) -> dict:
    """A job as an answer shows it: what it is for and where it stands, without the request."""
    out = {key: record[key] for key in ("id", "item", "take", "kind", "state", "model", "provider",
                                        "held_usd", "usd", "basis", "files", "error", "at")}
    hmeta = _handle_meta(record.get("handle"))
    if hmeta:
        out["handle_meta"] = hmeta
        if hmeta.get("creative_id"):
            out["creative_id"] = hmeta["creative_id"]
    if "price_now" in record:
        out["price_now"] = record["price_now"]
    return out


def money(found: list[dict]) -> dict:
    """The money of some jobs, from their records: spent, held and uncertain."""
    def total(states: tuple, key: str) -> float:
        return round(sum(r[key] or 0 for r in found if r["state"] in states), 4)
    return {"spent_usd": total(("done", "failed"), "usd"), "held_usd": total(OPEN, "held_usd"),
            "uncertain_usd": total(("uncertain",), "held_usd")}


# --- one job, to its end -------------------------------------------------------------------------

def run(ws: Workspace, job_id: str, wait: float = 0.0, stay: float = 0.0) -> dict | None:
    """Take one job as far as it goes now. A worker calls this after the paying call returned,
    and any later call may call it again: each state is saved before the next step, and the one
    request leaves only from `reserved`. None when another worker still holds the job after
    `wait` seconds; a worker waits a little, because a reader holds a job for the moment in
    which it looks whether anyone does. A worker that outlives its call stays with a task that
    still runs for `stay` seconds, and asks the provider again every `POLL_S`.

    A worker that cannot go on, for a fault of this machine or of the platform outside the send,
    ends here and not in a log: see `_stop`."""
    held = ws.host.lease(f"jobs/{job_id}", RUN_S, wait=wait)
    if held is None:
        return None
    try:
        try:
            return _work(ws, job_id, stay)
        except Exception as e:   # also a refusal of the platform's own data, such as a host's file that cannot be read
            return _stop(ws, job_id, e)   # a record that this version cannot read is refused there again, and the caller says so
    finally:
        held.release()


def _work(ws: Workspace, job_id: str, stay: float) -> dict:
    """What the one worker that holds a job does with it."""
    record = _held(ws, job_id)
    if record["state"] not in OPEN:
        return record
    if "taken_up" in record:   # a worker holds it now
        record = _write(ws, _without(record, "taken_up"))
    model = data.model(record["model"])
    if model is None:
        gone = f"The registry has no record of the model {record['model']} any more."
        if record["state"] == "reserved":   # nothing was sent, so nothing is owed
            return _end(ws, record, "refused", 0.0, gone)
        return _unread(ws, record, gone)   # it is paid: it stays to be fetched
    adapter = data.adapter(model)
    if record["state"] == "reserved":
        record = _save(ws, record, "sent")   # on disk before the request leaves
        told = record.get("quote")   # the price that the yes named: its provider looks once more before it is paid
        try:
            handle = adapter.submit(model, record["request"], ws.root, *([told] if told else []))
        except providers.PriceChanged as no:
            return _end(ws, {**record, "price_now": {**no.price, "read": workspace.now()[:10]}}, "refused", 0.0, str(no))
        except providers.Refused as no:
            return _end(ws, {**record, **({"sent": no.sent} if no.sent else {})}, "refused", 0.0, str(no))
        except providers.PreSendError as pre:
            return _end(ws, record, "failed", 0.0, f"Failed before the paid request was sent ($0 spent): {pre}")
        except Exception as e:
            if providers.is_pre_send_network_error(e):
                return _end(ws, record, "failed", 0.0,
                            f"Failed before the paid request was sent ($0 spent): {type(e).__name__}: {e}")
            return _save(ws, record, "uncertain", error=f"{LOST} ({type(e).__name__}: {e})")
        record = _save(ws, record, "accepted", handle=handle)   # on disk before anyone waits
    record = _collect(ws, record, model, adapter)
    until = time.monotonic() + stay
    while record["state"] == "accepted" and time.monotonic() < until:   # also after a look that failed: the next one may not
        time.sleep(POLL_S)
        record = _collect(ws, record, model, adapter)
    return record


def _stop(ws: Workspace, job_id: str, fault_: Exception) -> dict:
    """End the work of a worker that cannot go on, with the cause in the record. Where the job
    ends depends on what is true of the money. Nothing was sent (`reserved`): it failed at no
    cost, and its yes is used up. The request left and no answer is saved (`sent`): uncertain.
    The provider has it (`accepted`): it stays to be fetched, and stops for a person once nobody
    could read it for `STUCK_S`, because the provider may bill it."""
    cause = f"{type(fault_).__name__}: {fault_}"
    record = find(ws, job_id)
    if record["state"] == "reserved":
        return _end(ws, record, "failed", 0.0, f"The worker could not go on, and nothing was sent: {cause}")
    if record["state"] == "sent" or (record["state"] == "uncertain" and "uncertain" not in record["at"]):
        return _save(ws, _read(ws, _file(ws, record["scope"], job_id)), "uncertain", error=f"{LOST} ({cause})")
    if record["state"] == "accepted":
        return _unread(ws, record, cause)
    return record


def _without(record: dict, *names: str) -> dict:
    return {key: value for key, value in record.items() if key not in names}


def renders(record: dict) -> bool:
    """Whether the provider said, at the last look, that the job's task still runs."""
    return record["state"] == "accepted" and (record.get("task") or {}).get("state") == RUNNING


def _seen(ws: Workspace, record: dict, state: str, said: str | None, error: str | None, stuck: str) -> dict:
    """Keep what a look at the provider's task showed, and since when it shows that. A task
    that nobody could read for `STUCK_S` stops for a person: its job is uncertain, with `stuck`
    as the reason. The time runs over looks that follow each other: a state that the adapter
    does not know and a fetch that failed count as one stretch, and a look that comes more than
    `STUCK_S` after the last one starts the time again, because nobody looked in between."""
    was, at = record.get("task") or {}, workspace.now()
    if state == RUNNING:
        since = was["since"] if was.get("state") == RUNNING else at
        now = {**record, "task": {"state": state, "since": since, "said": said}, "error": error}
        return record if now == record else _write(ws, now)   # no write for a look that showed nothing new
    goes_on = was.get("state") in (UNKNOWN, UNREAD) and workspace.age(was["asked"]) <= STUCK_S
    since = was["since"] if goes_on else at
    now = {**record, "task": {"state": state, "since": since, "said": said, "asked": at}, "error": error}
    if workspace.age(since) > STUCK_S:
        return _save(ws, now, "uncertain", error=stuck)
    return _write(ws, now)


def _unread(ws: Workspace, record: dict, cause: str) -> dict:
    """An accepted job whose task could not be read or fetched this time. This only reads, so it is tried again."""
    return _seen(ws, record, UNREAD, cause, f"What it made is not fetched yet: {cause}",
                 f"What it made could not be fetched for {STUCK_S / 60:.0f} minutes: {cause} {record['provider']} has its task, "
                 "so it may be billed: a person looks.")


def _collect(ws: Workspace, record: dict, model: dict, adapter) -> dict:
    """Fetch what an accepted job made. This only reads, so it may be tried again."""
    there = sorted(ws.path(record["makes"]).parent.glob(f"{Path(record['makes']).name}.*"))
    if there:   # an earlier worker of this job put it there and died before it said so. A take's name is never used twice
        cost = _billed(record, model, adapter)
        return _end(ws, {**record, "files": [_made(ws, there[0])]}, "done", cost["usd"], None, cost["basis"])
    part = _file(ws, record["scope"], record["id"]).with_suffix(".part")
    try:
        got = adapter.collect(model, record["handle"], part)
    except Exception as e:
        return _unread(ws, record, f"{type(e).__name__}: {e}")
    if got["state"] == RUNNING:   # the provider says that it runs: nothing is wrong
        return _seen(ws, record, RUNNING, got.get("said"), None, "")
    if got["state"] == UNKNOWN:   # a state that the adapter does not know: it may pass, so it is asked again for a stated time
        said = got.get("said")
        return _seen(ws, record, UNKNOWN, said,
                     f"{record['provider']} says `{said}` of the task, which its adapter does not know. It is asked again for "
                     f"{STUCK_S / 60:.0f} minutes, then a person looks.",
                     f"{record['provider']} said `{said}` of the task for {STUCK_S / 60:.0f} minutes, and its adapter does not know "
                     "that state. Nobody knows what it billed: a person looks.")
    if got["state"] == "uncertain":   # it ran, and nobody can know what it billed: its estimate stays held, and a person looks
        return _save(ws, record, "uncertain", error=got.get("error") or LOST)
    cost = _billed(record, model, adapter, got.get("usage"))
    if got["state"] == "failed":
        return _end(ws, record, "failed", cost["usd"], got.get("error") or "The provider says that the job failed.", cost["basis"])
    usage = got.get("usage") if isinstance(got.get("usage"), dict) else {}
    if float(cost["usd"]) <= 0.0 and float(record.get("held_usd") or 0.0) > 0.0 and not usage.get("free_grant"):
        # Never record $0.00 on a completed paid job when provider usage returned an unpopulated 0
        # without flagging an explicit free grant; fall back to list price / held estimate.
        fallback_cost = _billed(record, model, adapter)
        if float(fallback_cost["usd"]) > 0.0:
            cost = fallback_cost
        else:
            cost = {"usd": float(record["held_usd"]), "basis": "list"}
    ending = _ending(part, model)
    if ending is None:
        part.unlink()
        what = "JSON object" if _makes_json(model) else "audio file" if _makes_audio(model) else "clip" if _makes_clip(model) else "picture"
        return _end(ws, record, "failed", cost["usd"], f"The provider's file is no {what} by its bytes.", cost["basis"])
    dest = ws.path(f"{record['makes']}.{ending}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, dest)   # the name was free a moment ago, and this worker alone holds the job
    return _end(ws, {**record, "files": [_made(ws, dest)]}, "done", cost["usd"], None, cost["basis"])


def _billed(record: dict, model: dict, adapter, usage: dict | None = None) -> dict:
    """What a job cost: by the provider's own count, else the live price that its yes named, else the registry."""
    cost, told = adapter.cost(model, record["request"], usage), record.get("quote") or {}
    if cost["basis"] != "metered" and str(told.get("basis")).startswith("live"):
        return {"usd": told["usd"], "basis": told["basis"]}
    return cost


def _makes_json(model: dict) -> bool:
    """Whether a model makes words, one JSON object, rather than a picture."""
    return (model.get("makes") or {}).get("format") == "json"


def _makes_audio(model: dict) -> bool:
    """Whether a model makes an audio file (WAV or MP3), by its record."""
    return (model.get("makes") or {}).get("format") in ("wav", "mp3")


def _makes_clip(model: dict) -> bool:
    """Whether a model makes video clips, by its record: lengths list or mp4 format."""
    makes = model.get("makes") or {}
    return bool(makes.get("seconds")) or makes.get("format") == "mp4"


def _ending(part: Path, model: dict) -> str | None:
    """The ending of a made file, when its bytes are what the model makes: one JSON object for a
    model whose record says `json`, a valid audio container for `wav`/`mp3`, a whole clip for a
    model that makes clips, else a picture. None when they are not."""
    if _makes_json(model):
        try:
            return "json" if isinstance(json.loads(part.read_text()), dict) else None
        except (UnicodeDecodeError, ValueError):
            return None
    if _makes_audio(model):
        blob = part.read_bytes()
        kind = media.audio(blob[:16])
        return media.AUDIO[kind] if kind and media.measure_audio(blob) else None
    if _makes_clip(model):
        blob = part.read_bytes()
        return media.CLIPS[media.clip(blob[:16])] if media.measure(blob) else None
    kind = media.picture(part.read_bytes()[:16])
    return media.PICTURES[kind] if kind else None


def _made(ws: Workspace, path: Path) -> dict:
    return {"file": ws.rel(path), "sha256": files.sha256(path), "bytes": path.stat().st_size}


def _end(ws: Workspace, record: dict, state: str, usd: float, error: str | None, basis: str | None = None) -> dict:
    """End a job: save what it cost and why it ended, then let the host settle its hold."""
    ended = _save(ws, _without(record, "task", "taken_up"), state, usd=usd, basis=basis, error=error)
    ws.host.settle(record["id"], usd)
    return ended


def settle(ws: Workspace, job_id: str, accepted: bool, said: str, usd: float | None = None, task: str | None = None) -> dict:
    """End a job with what a person found, or let it go on with the task that they found.

    An uncertain job whose answer was lost. Not accepted: nothing started, and its hold is
    released. Accepted, with the provider's own id of its task (`task`): the job goes on as
    `accepted`, so what it made is fetched and its cost is the provider's count. Accepted, with no
    id: it is billed and its file is lost, so it failed at its estimate.

    An uncertain job that ran to an end on record, and whose cost nobody could know (a job that
    ended with an error, a task that nobody could read), keeps its own words: it
    failed, at nothing when the person found that it billed nothing, and else at the sum that
    they found (`usd`), or at its estimate when they give none. With the id of the task that it
    holds, it is looked at again instead.

    A job that was never sent (`reserved`, with no worker at it) is ended by a person with
    `accepted` false: its hold is released, and its yes is used up."""
    record = _settle(ws, job_id, accepted, said, usd, task)
    if record["state"] == "accepted":   # it goes on: a worker fetches what it made
        ws.spawn(job_id)
    return record


def _settle(ws: Workspace, job_id: str, accepted: bool, said: str, usd: float | None, task: str | None) -> dict:
    held = ws.host.lease(f"jobs/{job_id}", RUN_S, wait=0)
    try:
        record = _held(ws, job_id) if held is not None else find(ws, job_id)
        unsent = record["state"] == "reserved" and held is not None
        if held is None or not (record["state"] == "uncertain" or unsent):
            raise Refused(fault("time", "job", "a person settles a job that is uncertain, or ends one that was never sent",
                                record["state"], "Call `job_wait` to see where the job stands."))
        ran = record["handle"] is not None   # it ran to an end that is on record: its own words stay with it
        found = {"accepted": accepted, "said": said, "by": ws.who()["user"], "at": workspace.now()}
        if unsent:
            if accepted or usd is not None or task is not None:
                raise Refused(fault("time", "accepted", "a job that was never sent was not accepted by anyone", accepted,
                                    "Set `accepted` to false, with no `usd` and no `task`, to end it; or call `job_wait` to let it go on."))
            return _end(ws, {**record, "settled": found}, "refused", 0.0, "A person ended it before anything was sent.")
        if task is not None:
            return _go_on(ws, {**record, "settled": {**found, "task": task}}, record.get("settled"), accepted, usd, task)
        if usd is not None and not (ran and accepted and 0 <= usd < float("inf")):
            raise Refused(fault("shape", "usd", "`usd` is the sum that a person found for a job that ran and billed", usd,
                                "Leave `usd` out, or give it with `accepted` true for a step of a skill that ran."))
        record = {**record, "settled": {**found, **({"usd": usd} if usd is not None else {})}}
        if accepted and usd is not None:
            return _end(ws, record, "failed", round(float(usd), 4), f"A person found what it billed. {record['error']}",
                        "found by a person")
        if accepted:
            return _end(ws, record, "failed", record["held_usd"], f"A person found that it billed. {record['error']}" if ran else
                        "A person found it at the provider: it was accepted, and its answer was lost.", "list")
        return _end(ws, record, "refused" if not ran else "failed", 0.0, f"A person found that it billed nothing. {record['error']}"
                    if ran else "A person found that the provider did not accept it.", "found by a person" if ran else None)
    finally:
        if held is not None:
            held.release()


def adopt(ws: Workspace, job_id: str, task: str, marks: dict | None = None) -> dict | None:
    """A job that its provider turned away as busy, and took all the same, goes on with the `task` that was found there. So what
    it made is fetched and paid once, by the provider's own count. None when another job holds that task: then it is not this one's.
    `marks` are the caller's own, such as which other jobs were ordered before this one was known."""
    held = ws.host.lease(f"jobs/{job_id}", RUN_S, wait=0)
    if held is None:   # another call does the same now
        return find(ws, job_id)
    try:
        record = _held(ws, job_id)
        if record["state"] != "refused" or record["usd"]:
            return record
        model = data.model(record["model"])
        handle = _found(data.adapter(model), model, record, task)
        if handle is None:
            raise ValueError(f"{record['provider']} gives a {record['kind']} job no task that can be named by its id")
        for path in (p for kind in SCOPES for p in ws.path(kind).glob("*/jobs/j_*.json")):
            other = _read(ws, path)
            if other["id"] != record["id"] and other["handle"] and all(other["handle"].get(key) == value for key, value in handle.items()):
                return None
        ws.host.hold(record["id"], record["held_usd"])   # the provider has begun already, so a limit cannot stop it any more
        record = _save(ws, {**record, "adopted": {"task": task, "at": workspace.now(), **(marks or {})}}, "accepted", handle=handle, usd=None, basis=None, error=None)
    finally:
        held.release()
    ws.spawn(job_id)
    return record


def unsure(ws: Workspace, job_id: str) -> str:
    """What a person is asked about an uncertain job, from its record: what is not known, what
    stays held, and what they can say after a look at the provider's own list."""
    record = find(ws, job_id)
    held = f"It is not sent again, and {dollars(record['held_usd'])} stays held."
    if record["handle"] is None:   # the answer to the one send was lost
        saves = (" When it is there, give the task's own id in `task` with `accepted` true: the job then goes on, what it made "
                 "is fetched, and its cost is the provider's count.") if adopts(record) else ""
        return (f"The job {record['id']} for {record['item']} may have been accepted by {record['provider']}: its answer was "
                f"lost. {held} Look at the provider's own list of jobs and say whether it is there.{saves}")
    again = (f" The job holds the task {_task_id(record)}. When that task is there, give its id in `task` with `accepted` true: "
             "it is looked at again. When the id was mistyped by a person, give the right one.") if adopts(record) else ""
    return (f"{record['provider']} has the job {record['id']} for {record['item']}, and nobody can say how it ended: "
            f"{record['error']} {held} Look at the provider's own list of jobs.{again} When it ended, say whether it billed "
            "(`accepted`), with the sum in `usd` when the list shows it.")


def adopts(record: dict) -> bool:
    """Whether a person can give the provider's own id of this job's task: its adapter can make
    the handle from an id (`found`), for a request of this kind."""
    model = data.model(record["model"])
    adapter = data.adapter(model) if model else None
    return bool(adapter and hasattr(adapter, "found") and adapter.found(model, record["request"], "") is not None)


def _found(adapter, model: dict, record: dict, task: str) -> dict | None:
    """The handle of a task that is named by its id. Where a workspace pays, it is looked for in the one
    that the job's yes named, because the credits of the others can have moved since."""
    if not hasattr(adapter, "payer"):
        return adapter.found(model, record["request"], task)
    return adapter.found(model, record["request"], task, record.get("quote"))


def _ids(record: dict) -> list[str]:
    """The words of the handle that a job holds: its task's id, and what else the adapter keeps with it."""
    return [value for value in (record["handle"] or {}).values() if isinstance(value, str)]


def _task_id(record: dict) -> str:
    """The provider's id of the task that a job holds, as a person reads it. An adapter may keep more
    than the id in its handle, so the id is the word from which it makes a part of that same handle."""
    model = data.model(record["model"])
    adapter = data.adapter(model) if model else None
    for value in _ids(record) if adapter and hasattr(adapter, "found") else ():
        same = _found(adapter, model, record, value)
        if same and all(record["handle"].get(key) == word for key, word in same.items()):
            return value
    return ", ".join(_ids(record)) or "none"


def _go_on(ws: Workspace, record: dict, was: dict | None, accepted: bool, usd: float | None, task: str) -> dict:
    """An uncertain job goes on as accepted, with the task that a person found at the provider.
    The caller holds the job. The handle is saved before anyone waits, as after a send. One
    task belongs to one job: an id that another job holds is refused."""
    if not accepted or usd is not None:
        raise Refused(fault("shape", "task", "`task` is the provider's own id of the task that a person found", task,
                            "Give `task` with `accepted` true and no `usd`; or leave `task` out."))
    if not task.strip():
        raise Refused(fault("shape", "task", "`task` is not empty", task, "Give the id as the provider's list shows it."))
    model = data.model(record["model"])
    adapter = data.adapter(model) if model else None
    if record["handle"] is not None and task.strip() in (*_ids(record), _task_id(record)):
        handle = record["handle"]   # the task that it holds already, with all that the adapter keeps of it: it is looked at again
    else:
        handle = _found(adapter, model, record, task.strip()) if adapter and hasattr(adapter, "found") else None
    if handle is None:
        raise Refused(fault("model", "task", f"{record['provider']} gives a {record['kind']} job a task that a person can name by its id",
                            task, "Leave `task` out, and say with `accepted` whether the provider has the job."))
    # The handle that the provider gave in its answer stays. One that a person gave may be corrected by a person:
    # a mistyped id is fetched by nobody, and the right one must still save what was paid for.
    given = (was or {}).get("task") is not None
    if record["handle"] is not None and record["handle"] != handle and not given:
        raise Refused(fault("reference", "task", "a job keeps the one task that the provider gave it", task,
                            f"Give the id of the task that the job holds ({_task_id(record)}), to look at it again; or leave `task` out."))
    for path in (p for kind in SCOPES for p in ws.path(kind).glob("*/jobs/j_*.json")):
        other = _read(ws, path)
        if other["id"] != record["id"] and other["handle"] == handle:
            raise Refused(fault("reference", "task", "one task of the provider belongs to one job", task,
                                f"The job {other['id']} for {other['item']} holds this task. Look for the task that has this "
                                "job's prompt and time; when there is none, set `accepted` to false."))
    return _save(ws, _without(record, "task"), "accepted", handle=handle, error=None)


def take_up(ws: Workspace, job_id: str) -> tuple[dict, str]:
    """Start a worker again for a job that waits and that no worker holds, and say what was done:
    `again` (a worker was started), `starting` (one was started a moment ago and has not held the
    job yet), `ended` (`TAKE_UPS` workers were started and none held it, so it has an end), or
    `held` (a worker holds it after all, or it is at an end).

    The end is the true one for the money: a job that was never sent failed at no cost, and one
    that the provider has stops for a person."""
    held = ws.host.lease(f"jobs/{job_id}", RUN_S, wait=0)
    if held is None:
        return find(ws, job_id), "held"
    try:
        record = _held(ws, job_id)
        if record["state"] not in OPEN:
            return record, "held"
        was = record.get("taken_up") or {"n": 0, "at": None}
        if was["at"] and workspace.age(was["at"]) < TAKE_UP_S:
            return record, "starting"
        if was["n"] >= TAKE_UPS:
            why = f"No worker could take the job on: {TAKE_UPS} were started, and none held it. The host's log of its workers says why."
            if record["state"] == "reserved":
                return _end(ws, record, "failed", 0.0, f"{why} Nothing was sent."), "ended"
            return _save(ws, _without(record, "taken_up"), "uncertain",
                         error=f"{why} {record['provider']} has its task, so it may be billed: a person looks."), "ended"
        record = _write(ws, {**record, "taken_up": {"n": was["n"] + 1, "at": workspace.now()}})
    finally:
        held.release()
    ws.spawn(job_id)
    return record, "again"


def _held(ws: Workspace, job_id: str) -> dict:
    """A job's record, read by the one worker that holds it. A record that is still `sent` has
    lost its sender, and so its answer: it is saved as `uncertain` before anything else."""
    record = find(ws, job_id)
    return _save(ws, record, "uncertain", error=LOST) if record["state"] == "sent" else record
