# ADR-0017: Agent Tools Run from the Command Line, Beside the Nine Tools

**Status:** Accepted  
**Date:** 2026-12-25  
**Amends:** [ADR-0001](0001-four-level-tenant-hierarchy.md) (one kind of work now stands at the top of the Workspace) and [ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md) (the command line has more commands than the nine tools; MCP does not)  

## Context

People ask an agent for one small job on one file: cut out this product, make this clip sharper, add captions. The nine tools ([ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md)) are built for a **Run**: an **Account**, a **Board**, a plan, picks and a **Verdict**. For one file that is a long road, and an agent that reads the list of nine tools cannot see that the job is possible at all.

Three facts limit the answer:

- The nine-tool MCP list measures 9,997 characters, and `tests/test_core_interfaces.py` allows fewer than 10,000. A tenth tool does not fit, and ADR-0006 decided against more tools.
- Most people without a shell use the hosted server at `https://mcp.openclips.ai`, which has its own tools.
- `core/jobs.py` is the only place that spends, and a paid request there belongs to a scope (`boards/<id>` or `runs/<id>`).

## Decision

### 1. The word is Agent Tool

An **Agent Tool** does one named thing to a file or link that a person already has, and gives back a finished file, with no **Board** and no **Run**. "Job" already names a paid request (`job`, `core/jobs.py`), "Run" is a production, and "recipe" and "skill" are taken or forbidden. The site calls the same thing a tool, so the word stays close. In this repository it is always written with "Agent", and "the nine tools" stay the nine tools. `GLOSSARY.md` holds the entry.

### 2. One data file each, in `packs/agent-tools/<slug>.yaml`

The file holds everything that is said about the tool anywhere: names, words, options, models with reasons, the hosted calls, the limits, the errors, the checks. The command, `SKILL.md`, `tools.generated.json` and the site are made from it. A price is never in it. `tools/agent_tools.py` writes the generated files, and `tools/validate.py` fails when one is out of date.

A tool that has not passed its live test does not ship. Its file lies in `drafts/agent-tools/` with the status `draft`, or `held` with the reason. The public export, the package and the generated files never read that folder, so there is no command, no skill and no row for it. Whoever builds or tests it sets `OPENCLIPS_DRAFT_TOOLS=1`. When it passes, the file moves to `packs/agent-tools/` with the status `tested`. The gate refuses any other status in either folder.

### 3. A command for the command line only

`core/cli.py` looks for a command first in the nine tools and then in `packs/agent-tools/`. `core/tools.yaml` does not change, so the MCP list, its size and its parity tests stay as they are. An agent with a shell uses the command. An agent without one uses the hosted calls that the skill names.

`context` names the commands under `capabilities.agent_tools`, so an agent on the local MCP server learns that they exist.

### 4. The code

- `core/agent_tools.py` is the shared runner: read the data file, check the input, make the **Estimate**, take the yes, wait, finish the file, answer. It stands at level 0, under `core/cli.py`.
- What a tool does on this computer is one module in `adapters/` with `take` (check and prepare the input) and `finish` (make the file that the person gets). The data file names it in `work`, and the gate checks that it is there. It is loaded when its tool is called, so the public tree leaves out the code of a tool that is held (`DEV_ONLY_PATHS` in `tools/publish_public.py`).
- `adapters/providers/openclips_api.py` gets a third proxy route, `enhance_proxy`, with its own request body and its own preview body. A record says whether its price is the same for every file (`flat_price: true`). Every other record on this route is priced by the file: worked out here from its measured size or length, and asked again once the file is there. Upscaling brings that measurement with it.
- Model names, limits and rates stay in `config/models.yaml`.

### 5. Money: a third kind of scope, and no new gate

A use of an Agent Tool is a scope `agent-tools/<use>` at the top of the **Workspace**. Its id is a digest of the tool, the bytes of every input file and the options that change the paid request (`paid_options` in the data file), with their values as they count: naming a default is the same call as leaving it out. The model is not in it, so an upgrade that changes the model still finds the work that was paid for. A module can say with `settled` what is paid for in one spelling, so that a second space, or the size that a default stands for, makes no second use. Inputs are stored under fixed names, so a renamed copy of a photo is the same photo.

Under the scope's lease the runner reads the scope's jobs before it makes an Estimate:

| The last job | What the call does |
|---|---|
| none | Makes an Estimate, or pays the one that the yes names |
| open | Waits for it. Nothing is paid again |
| done | Makes the finished file from it. Nothing is paid |
| failed or refused | Makes a new take with a new Estimate, and says why the last one ended. After a changed price, the new Estimate holds the price that the service asked |
| uncertain | Stops. A person settles it with `job` |

- An option that is applied on this computer, such as the colour behind a cut-out, is not in the id. A second colour costs nothing.
- `core/jobs.py` still holds the only paid call. `find` and the check for a task that two jobs claim look in the third kind of scope too. `job` finds such a job at the top of the Workspace before it looks at any Account, and its `next` is the tool's own command, because the raw file is not the finished one.
- `context` adds this money to its totals, with one Account and with many, and lists the uses that are open or uncertain.
- There is no **Account** here, so `auto_approve_under` never applies, and no `budget_ceiling` counts it: a person says yes to every Estimate. No Account is made in silence either, because it would show up as a brand that nobody created.
- One use may need several paid requests. Section 8 says how one yes covers them.

### 6. The answer and the exit code

The answer has the same six keys, and `state`: `estimate`, `running`, `done` or `stopped`. An answer that waits for a yes also has `estimate`, and `next.command` with the exact line to run, where the person's words are left open.

| Exit code | Meaning |
|---|---|
| 0 | The finished file is on disk |
| 1 | Refused or failed. `errors` says what to change |
| 3 | Not finished: it waits for a person's yes or for the agent's look, or the work still runs. `next` says which |

What a person has to know of every result of a tool stands in its data file as `limits.with_price`. The command itself says it with the price and again with the file, because an agent that only reads it in the skill forgets it.

Work on this computer can take minutes too, such as making a long 4K clip ready or finishing it. A module that says `SLOW` is run by a worker beside the call (`core/local_work.py`). The call waits for it within the same 100 seconds, answers `running` with code 3 when it is not done, and the next call goes on with the same work. What came of it stays in the use, so it is done once.

`ok` is true with code 3, because nothing is wrong. The code is not 0, so `openclips upscale-image ... && next-step` never goes on without a file. The nine tools keep their two codes. One call waits at most 100 seconds, because agents often stop a command after 120, and the same line goes on waiting.

### 7. Where files go

The copy of the input and the paid answer stay in the Workspace. The finished file goes beside the input as `<name>-<suffix>.<ending>`, or to `--output`.

- A path in `--output` that is taken is refused before the Estimate, because a script would read the old file as the result.
- A name that this tool chose itself gets a number when it is taken.
- A tool can give a second file with the first, such as the SRT of a captioned video (`beside`). Both have one name, and neither replaces a file of the person.
- A tool can send only a part of its file, such as the sound of a clip (`sends`). The question before the yes says which part.
- `use.json` keeps the path and the checksum of each file that was handed over. The same call finds its own unchanged file again and may replace it.

Only the command line does this, and only at a path that the person's own command gives.

### 8. One yes for several paid requests

An ad from a link needs a picture, then a clip that starts on it. New openings for a finished ad need more than one request as well. A tool that needs only one request has no `steps`, and nothing here touches it.

1. **The steps stand in the data file:** `steps`, each with its `id`, the kind of work (`does`), the model, the earlier steps that it `needs`, and `what` it is called when a person reads of it. The tool's module says in `request` what a step asks for, and which files it takes: one that the tool found (`{"input": ...}`) or the one of an earlier step (`{"from": ...}`).
2. **One Estimate with the highest total.** It has a row for each step that is left. A step whose file is not made yet is priced by what it makes, from its request without that file, and cannot be paid before the file is there. A step whose price hangs on the size of such a file has no place here until somebody needs it.
3. **One yes, kept in `yes.json` of the use.** It holds the digest of that Estimate, its total as a ceiling, what each step asks for and which workspace pays, and it stands for a day. `core/jobs.py` still pays each request on its own, right before it is sent, after a last look at the price. Each job keeps the digest of its own request and, as `whole`, the one that the person said yes to.
4. **What ends it.** A new Estimate that is shown to the person, a step that failed, a refusal from the person, a step that would go above the ceiling, a live price that cannot be read, another workspace that would pay, or a step that asks for something else than it did. A yes pays each step once, and it counts only when it has started one: a call that was killed before that leaves nothing behind that a plain call could pay with. After its end there is an Estimate for the rest, which waits for a new yes.
5. **The ceiling is hard for what is started.** Before each step the runner adds what was charged under this yes and what the step costs now. What costs less is charged less. A service that bills more than it quoted is counted, and the answer says so.
6. **A service that is busy is asked again.** When it turns a step away with HTTP 429, it began nothing and charged nothing. That is not taken on trust. The job keeps what it had sent: the model, the words and the address of each upload, which no other upload has. Before a word is heard or anything is paid, the runner reads the newest creatives of the workspace, not sooner than twelve seconds after the busy answer. When one of them holds just that, the job goes on with it (`jobs.adopt`): it is fetched and paid once. When they cannot be read, nothing is sent, under no yes. A film that shows only later, and was made from a picture that was made again since, is said with the next price. When a later try was ordered before anybody knew of an earlier one, the two are a pair: the one that was known first counts and stays, and the other one is named with each answer, because it was charged too. All of this holds for a tool with one step too. Otherwise the yes goes on, and the same step is sent as a new take after a short wait, by the same call or by the next one. Any other refusal ends the yes.
7. **A step that fails starts nothing after it.** The answer says what was paid and where the finished files are. The next call takes the finished steps as they are, as long as their files are the ones that the service made.
8. **An `uncertain` step stops everything after it** until a person settles it.
9. **A step that `may_fail` only looks at the work of the others,** such as a transcript that proves the words of a film. It stands in the same Estimate. When it fails, gets dearer than the yes or loses its answer, the person gets the finished file without it, and the answer says what nobody has checked. It holds the finished file back for five minutes at most, and until then the answer names the file as the service made it. What it may have cost counts in the sum of the yes. It is not tried again, and no new yes is asked for it. It counts only for the file that it looked at: when that one is made anew, it stands in the new Estimate too. When `request` gives nothing for a step, these options do not need it, and it has no price.
10. **A file can be looked at before the next step is paid.** A picture is cheap and a clip that starts on it is not, and the clip repeats every fault of the picture. A step says so in the data file: `look: {most: 2, word: frame, why: because}`. `word` names an option that takes `good` or `again`, and `why` one that holds a sentence. The module says in `compare(step, taken, blob, options)` what to look at (`ask`), which files of the use lie `beside` it, and a `doubt` when it sees something itself.
   - Once the file is made, the answer has the state `look`, the exit code 3, both files and the two commands. The question is for the agent and not for the person, because the money is settled already.
   - **The same call without a word never goes on.** `good` goes on. `again` has the file made once more, and `request` finds what was wrong in `taken["again"]`. A `good` against a doubt needs its reason, which stands with the finished file.
   - **The Estimate holds the most tries.** So the sum before the yes is the most that can be charged, and a try that is not needed is not paid. One more than that needs a new yes.
   - **A word counts only for a file that an answer has shown**, and the same `again` made twice is one, as long as no other word came in between. An `again` that comes after `good` is heard while nothing after the file is paid. Whoever says that something is wrong never gets the next step paid by it, also not by a plain call later. When it is not clear which file is meant, when it is too late for that one, or when nobody can see whether the next step is in the making, all files with nothing paid after them wait for a word once more, and each answer asks which one it is. What was said stands in `looks.json` of the use, by the job that made the file.
   - **The person can be the one who looks.** With `person: true` the agent gives them the file, such as a voice that no machine can judge, or their own photo in another light. An agent that was told to go straight on looks itself.
   - **A check can come first.** `after: heard` makes the look wait for a step that may fail and only checks the file, such as the transcript of a voice. A yes then covers that check as often as the file, and `compare` finds its answer in `taken["made"]`.
   - **A file can be made ready between two steps.** `{"from": "voice", "ready": "voice.wav"}` in a request sends what `ready` of the module makes of the file on this computer. It gives the same bytes each time, so that nothing is paid twice.
   - **Several files can be looked at `together`,** such as the first pictures of three clips. All of them are made first, because a second round costs more time than a second picture. `good` counts for all that were shown, and `again` names the wrong ones by their number (`2: the lamp has two switches`). A word counts only for the files that wait at that moment, so one word never passes the next look.

An input of the type `link` is read once and kept, so the yes counts for what the person was shown, also when the page changes before it.
What was read is shared by every use that names the same link, so trying other options does not ask the shop again. Which use a call belongs to is then told by what it would ask the service for (`paid`, from the tool's `take`), and not by how its options were typed: naming the default, or one space more, is the same request. A use that something was paid for is looked for first, with the page that it was made from, so a shop that changes its page or packs its photos anew makes no paid film another one. After a day the link is read anew, unless a yes names what was shown. What only the person knows, such as a name that the page lacks, is asked in the same answer as the price (`doubt`), and no yes counts before it is said (`open`). A refusal ends every yes that was given for the link. Options of the types `file` and `files` beside a link are what the person gives in the place of the page, such as their own photos; they count by their bytes. A shop that refuses a program is left alone: no other name, no second try. The refusal is then a question to the person (`ask`) with the exact next command.

A module can say with `settled` what is paid for in one spelling, so that a script in a file and the same script typed out are one use.

A question to a person has to be understood in one reading. A tool that gives `short` says in a few words what it makes and what leaves this computer. The runner then leaves out where each price was read and the parts of the sum, and says who pays only when a key has more than one workspace. All of it stays in `estimate`.

A tool that decides something before the price says what it will make: `shown` are sentences that stand in the question to the person, and `plan` is the same as data for the agent. The files that it found are in the Workspace and named in `files`, so that both can be looked at before the yes.

A tool that needs an idea first, such as what a new opening shows, answers a call without one with `idea`: the state is `look`, there is no price, and `files` hold what the agent has to see before it writes. Files in `looks` are only for that and never leave the computer. Files of the person in an option (`file`, `files`) reach the module as bytes in the place of their paths, beside a link and beside a file, and count by their bytes.

### 9. A tool that costs nothing, and one that gives several files

Some work needs no model at all, such as cutting a film to other shapes. Its data file says `price: {free: true, basis: ...}` and `models: {first: null}`. The call then does the work at once: no key, no **Estimate**, no yes and no network. There is nothing to approve, so `--approve` and `--said` are refused. What it made on the way is cleared when the file is handed over, because it can be made again for nothing.

`finish` of any tool, free or paid, can give `files` in the place of one file: a list, each with its own `suffix`, `ending` and `blob`. All are named after the input and get one number together when any name is taken. `--output` is then an option of the type `folder`.

### 10. A free way and a paid one in the same tool

Added on 26 December 2026, after the decision that work on a person's own file is free.

An open model can do the work of a paid one on this computer, a little less well. The tool then has two ways, and the free one is the default. Its data file says `price: {free: true}` and `models: {first: null}` like any free tool, and holds the paid way whole in `price.paid`: the line that asks the price, the line after the yes, the model, its options and its steps. `here` says what the free way fetches once, which computers can run it, and which options make another result.

- **One option chooses: `--where auto|computer|service`.** `auto` works here. `service` is the paid way with its Estimate and its yes, as in sections 5 to 8. A call that carries `--approve` is the paid way too, so the printed command works as it is.
- **What was paid for stays the person's.** A call that names no way first looks whether this very request was paid for before, and then uses that. The id of a paid use did not change.
- **A computer that cannot run the model** gets the Estimate of the paid way, with the reason in front. It never pays by itself, because every payment needs a yes that names its Estimate. When the model could not be fetched, the call stops and says so, and asks for no money.
- **What a model needs is fetched on first use** (`adapters/engines.py`), from a list with addresses, sizes and checksums (`kit/models/engines.yaml`), as the installer does it with ffmpeg. A program comes as its wheel, which is only unpacked into a folder of ours: there is no `pip` in many of the places where the command runs, and the person's own Python stays as it was. An optional extra of the package was turned down, because nobody finds it at the moment when they need it.
- **What the model made is kept in the use,** so that another look at the same file costs no second wait.
- A module that works on long films gets their paths and not their bytes (`PATHS`, the class `_Files`), so that no film lies in the memory of the computer. Such a use counts by the path, the size and the last change of the file.

## Considered Options

- **A tenth MCP tool `run_tool` with a name inside.** It breaks the size limit and hides the jobs behind one more level.
- **Fifteen MCP tools.** This undoes ADR-0006.
- **A hidden Account, Board and Run for each use.** It reuses the most code, but every `context` would list Runs that nobody made, and memory and **Reflection** would learn from them.
- **`packs/jobs/`.** The word means a paid request in 40 places of this code.
- **Exit code 0 when an Estimate waits.** It is what the nine tools do, but a shell chain would then go on with no file.

## Tests that change

- `tests/test_unified_plugins.py`: `EXPECTED_SKILLS` gets one name for each tool.
- `tests/test_agent_tools.py` is new: an Estimate spends nothing and sends no file, a bad input is refused before the price, the yes runs once, the same call again is free, the exit codes, no overwrite, `job` reaches such a job in a Workspace with one Account, and the generated files are current.
- `tests/test_core_interfaces.py` does **not** change. If it has to, this decision was broken.

## Consequences

- An agent on the local MCP server without a shell cannot run these commands. It is told so and pointed to the hosted server.
- The Workspace grows by a copy of the input and one paid file for each use, also when the person says no. Nothing deletes them yet.
- A new take of the same request carries its number to the service, so that the service cannot answer it with the failed one.
- Two kinds of things are called tools. The glossary and the word "Agent" keep them apart.
- The hosted server returns what the model returns. What the command does afterwards on this computer (the size, the ground, the shadow) is missing there until the hosted server has the tool under its own name, and the skill says so.
