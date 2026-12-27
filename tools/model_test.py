#!/usr/bin/env python3
"""The short test of a clip model, for the people who keep the registry: write its result into
the model's record, as a measured fact with its date.

    .venv/bin/python tools/model_test.py record --workspace <folder> --run <run> [--result refused]

A model's record may say `untested` of what nobody has tried on it: a drawn figure's sheet as a
reference (`takes.faces`), or a figure in the picture that a clip starts on
(`takes.first_frame.faces`). The plan check then warns, and the run's `next` names the short
test first: the shortest clip at the lowest quality, as a run of its own. This command reads that
run from its workspace and writes what it showed into `config/models.yaml`:

- The test's clip is made: the provider took it, so the record says `any`.
- The provider refused the test, and its words refuse that very thing: the record says
  `refused`, which the plan check reads as a no. This needs `--result refused`: the command
  prints the provider's words and judges none of them, because a no for another reason (a key, an
  id, a limit) is no result of the test.

Beside the value it writes the evidence under `tested`: the result, the date on which the test's
job ended (from the job's own record, never the day of this command), the clip that was asked
for, the job and the run, and the provider's words of a refusal. It changes nothing else of
the file: the same text with those lines changed, checked by reading both versions as data. It
is no row of the table of tools: the registry is platform data, and no call of a user writes it.
"""
from __future__ import annotations

import argparse
import copy
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from adapters import host  # noqa: E402
from core import data, jobs, runs  # noqa: E402
from core.answer import Refused  # noqa: E402
from core.workspace import ENV, Workspace, folder_in  # noqa: E402

RESULTS = {"any": "the provider took it", "refused": "the provider refused it"}


class Stop(Exception):
    """The command changes nothing, and says why."""


def result(ws: Workspace, run_id: str, said: str | None) -> dict:
    """What a short test's run showed: the model, each thing that it tried (by its place under
    `takes`), the result, and the evidence. `said` is the result that the operator gave, if any."""
    shown = runs.view(ws, run_id)
    if shown["errors"]:
        raise Stop(f"the plan of the run {run_id} does not pass its check: {shown['errors'][0]['rule']}")
    if len(shown["trial"]) != 1:
        raise Stop(f"the run {run_id} is no short test that waits for its result: its plan holds no clip of the shortest length "
                   "at the lowest quality that needs what the model's record calls `untested`")
    trial = shown["trial"][0]
    item = next(item for item in shown["items"] if item["id"] == trial["item"])
    clip = next(i for i in ws.read_json(ws.path(runs.scope(run_id), "plan.json"))["items"] if i["id"] == trial["item"])
    proof = {"clip": f"{clip['seconds']} s at {clip['resolution']}", "run": run_id}
    row = next((row for row in shown["rows"] if row["id"] == item["row"]), None)
    if item["state"] == "made" and row is not None:
        if said not in (None, "any"):
            raise Stop(f"the test's clip is made ({runs.scope(run_id)}/{row['file']}): the provider took it, so the result is `any`")
        job = jobs.find(ws, row["record"].removeprefix("jobs/").removesuffix(".json"))
        return {"model": trial["model"], "untried": trial["untried"], "result": "any", "date": job["at"]["done"][:10],
                "proof": {**proof, "job": job["id"]}}
    no = next((no for no in shown["no"] if no["item"] == trial["item"]), None)
    if no is None:
        raise Stop(f"the test of the run {run_id} is not at its end ({item['state']}): make it first, as the run's `next` says")
    if said != "refused":
        raise Stop(f"the test was not made ({no['state']}), and {no['provider']} said: {no['error']}\n"
                   f"When these words refuse {' and '.join(jobs.UNTRIED[p] for p in trial['untried'])}, give `--result refused`. "
                   "When they name another fault, that is no result of the test: repair it and make the test again.")
    return {"model": trial["model"], "untried": trial["untried"], "result": "refused", "date": no["at"][no["state"]][:10],
            "proof": {**proof, "job": no["id"], "said": " ".join(str(no["error"]).split())}}


def block(lines: list[str], model: str) -> tuple[int, int]:
    """The lines of one model's record in the registry's text: from its name to the line before
    the next record, without the comments and the blank lines that stand before that one."""
    start = next((i for i, line in enumerate(lines) if line.rstrip() == f"  {model}:"), None)
    if start is None:
        raise Stop(f"the registry holds no record that starts with the line `  {model}:`")
    end = next((i for i in range(start + 1, len(lines)) if re.match(r" {0,2}\S", lines[i]) and not lines[i].lstrip().startswith("#")),
               len(lines))
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return start, end


def rewrite(text: str, found: dict) -> str:
    """The registry's text with one test's result in the model's record: each `untested` that
    was tried gets the result, and `tested` gets the evidence. Nothing else changes: the two
    versions are read as data and compared before the new one is returned."""
    lines = text.split("\n")
    start, end = block(lines, found["model"])
    body = "\n".join(lines[start:end])
    frame = re.compile(r"(first_frame:\s*\{[^}\n]*?\bfaces:\s*)" + jobs.UNTESTED + r"\b")
    for place in found["untried"]:
        if place == "first_frame.faces":
            body, n = frame.subn(lambda m: m.group(1) + found["result"], body, count=1)
        else:   # the `faces` of the record itself: the one that does not stand inside `first_frame`
            masked = frame.sub(lambda m: "\0" * len(m.group(0)), body)
            hit = re.search(r"(?<![\w.])faces:\s*" + jobs.UNTESTED + r"\b", masked)
            n = 1 if hit else 0
            body = body if not hit else body[:hit.start()] + body[hit.start():hit.end()].replace(jobs.UNTESTED, found["result"]) + body[hit.end():]
        if not n:
            raise Stop(f"the record of {found['model']} does not say `{place}: {jobs.UNTESTED}` in a form that this command can "
                       "change: write the result into config/models.yaml by hand, with its date and the job under `tested`")
    was = yaml.safe_load(text)
    tested = dict((was["models"][found["model"]].get("tested") or {}))
    for place in found["untried"]:
        tested[place] = {"result": found["result"], "date": found["date"], **found["proof"]}
    line = "    tested: " + yaml.safe_dump(tested, default_flow_style=True, width=10_000, allow_unicode=True).strip()
    kept = [one for one in body.split("\n") if not one.startswith("    tested:")]
    new = "\n".join(lines[:start] + kept + [line] + lines[end:])
    want = copy.deepcopy(was)
    record = want["models"][found["model"]]
    for place in found["untried"]:
        at = record["takes"]
        *path, last = place.split(".")
        for part in path:
            at = at[part]
        at[last] = found["result"]
    record["tested"] = tested
    if _plain(yaml.safe_load(new)) != _plain(want):
        raise Stop("the change would alter more of the registry than the result: nothing was written. Write it by hand.")
    return new


def _plain(value):
    """Data with every date as text: the registry's dates are read as dates, and a new one as text."""
    if isinstance(value, dict):
        return {key: _plain(one) for key, one in value.items()}
    if isinstance(value, list):
        return [_plain(one) for one in value]
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)


def record(folder: str, run_id: str, said: str | None) -> str:
    """Write one short test's result into the model's record, and say what was written."""
    ws = Workspace(folder, host.Local(folder))
    try:
        found = result(ws, run_id, said)
    except Refused as no:
        raise Stop(f"the run {run_id} cannot be read: {no}") from None
    path = data.REGISTRY
    path.write_text(rewrite(path.read_text(), found))
    places = ", ".join(f"takes.{place}" for place in found["untried"])
    return (f"{path.name}: {found['model']} now says `{found['result']}` at {places} ({RESULTS[found['result']]}; measured {found['date']}, "
            f"{found['proof']['clip']}, the job {found['proof']['job']} of the run {run_id}). Check the plan of the long clip again.")


def main(argv: list[str] | None = None) -> int:
    folder, words = folder_in(list(sys.argv[1:] if argv is None else argv))
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["record"])
    parser.add_argument("--run", required=True, help="the run of the short test")
    parser.add_argument("--result", choices=sorted(RESULTS), help="needed for a refusal: the provider's words are yours to read")
    args = parser.parse_args(words)
    if not folder:
        print(f"model_test: name the workspace with --workspace <folder>, or set {ENV}", file=sys.stderr)
        return 2
    try:
        print("model_test: " + record(folder, args.run, args.result))
    except Stop as no:
        print(f"model_test: nothing written. {no}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
