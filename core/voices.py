"""One voice for one character: the Voice Sample that a Cast member owns, what of it goes with a clip, and
the check of a finished film for places where one speaker starts to sound like another one.

A Voice Sample is a short recording kept beside the member's asset (`voice.json` and its WAV). It says how
the voice sounds and never what it says: the words of a clip come from its `says`. That is what sets it
apart from an `audio_source`, which is a performance that the clip follows word for word.

The voice of an invented member comes from a line that a Run read: in a ready voice, or in one that a model made up from a
person's words (`describe`). A made-up voice exists only as that one recording. A clip speaks in it at once. For new words
without a picture the service makes a voice of it (`clone`), after a yes, because the recording leaves for that.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

from adapters import audio, caption_times, library, providers, voice_measure
from core import cast, data, files, frames, jobs, speech_time, status, workspace
from core.answer import Refused, agent, answer, fault, person
from core.workspace import Workspace

LEAST_S, MOST_S = 2.0, 15.0   # how long a sample is: every model of the registry that takes a voice accepts this much
GIVEN = ("file", "run", "item", "take", "start_s", "end_s", "voice_id")
MADE = ("describe", "line", "language", "takes")   # what a call says of a voice that is still to be made up
CLONED = ("clone", "language")
LINE = "a line that takes 11 to 14 seconds to say, about 35 to 40 words in English"
MAKE, CLONE = "voice.make", "voice.clone"          # the tasks of the registry that make a voice up, and that make a recording into one that reads
SPOKEN = ("voice", "video", "presenter")   # the jobs whose takes hold a voice
PERSON, READER = "person:", "voice:"      # begins the name of a real person, and of a speaker of whom only the voice is known
NARRATOR_WITHIN = 5.0         # semitones: a voice-over farther than this from the person on camera is somebody else


# --- keeping a sample ------------------------------------------------------------------------------

def _given(raw: object) -> dict:
    """What a call says of the sample: a path alone, or an object with the names of `GIVEN`."""
    voice = {"file": raw} if isinstance(raw, str) else raw
    why = None
    if isinstance(voice, dict) and set(voice) & {"describe", "line", "clone"}:
        return _asked(voice)
    if not isinstance(voice, dict) or not voice:
        why = "`payload.voice` names the recording"
    elif (other := sorted(set(voice) - set(GIVEN))):
        why = f"`payload.voice` holds only {', '.join(GIVEN)}, and not {', '.join(other)}"
    elif bool(voice.get("file")) == bool(voice.get("run") or voice.get("item")) or bool(voice.get("run")) != bool(voice.get("item")):
        why = "`payload.voice` names either `run` and `item`, or `file`"
    elif any(not isinstance(voice.get(k), str) for k in ("file", "run", "item", "take", "voice_id") if k in voice) or any(
            isinstance(voice.get(k), bool) or not isinstance(voice.get(k), (int, float)) for k in ("start_s", "end_s") if k in voice):
        why = "`payload.voice` holds texts, and `start_s` and `end_s` are seconds"
    if why:
        raise Refused(fault("shape", "payload.voice", why, raw,
                            "Pass `{\"run\": \"r_xxxxxxxx\", \"item\": \"<voice item>\"}` for a line that a Run read, or `{\"file\": \"<path>\"}` "
                            "for a recording. `start_s` and `end_s` cut a part out of it. `{\"describe\": \"<how it sounds>\", \"line\": \"<what it says>\"}` "
                            "makes a voice up."))
    return voice


def _asked(voice: dict) -> dict:
    """A voice that is still to be made up from words, or a kept sample that shall read new words."""
    why, known = None, CLONED if "clone" in voice else MADE
    if (other := sorted(set(voice) - set(known))):
        why = f"with `{known[0]}`, `payload.voice` holds only {', '.join(known)}, and not {', '.join(other)}"
    elif "clone" in voice and voice["clone"] is not True:
        why = "`clone` is `true`"
    elif known is MADE and any(not isinstance(voice.get(k), str) or not voice[k].strip() for k in ("describe", "line")):
        why = "a voice from words has `describe`, how it sounds, and `line`, what it says"
    elif not isinstance(voice.get("language", ""), str):
        why = "`language` is a code such as `en`"
    elif not isinstance(voice.get("takes", 1), int) or isinstance(voice.get("takes"), bool) or not 1 <= voice.get("takes", 1) <= files.MOST_TAKES:
        why = f"`takes` is how many voices are made from the same words, 1 to {files.MOST_TAKES}"
    if why:
        raise Refused(fault("shape", "payload.voice", why, voice, "Pass `{\"describe\": \"a warm low voice, about sixty, slightly hoarse\", \"line\": \"<" + LINE
                            + ">\"}` to make a voice up, or `{\"clone\": true}` to let a kept one read new words."))
    return voice


def _take(ws: Workspace, run_id: str, item_id: str, take: str | None = None) -> dict | None:
    """The take of an item in which somebody speaks: the one that is named, else the picked one, else the last one. None when there is none."""
    rows = [row for row in files.manifest(ws, run_id)["rows"] if row.get("item") == item_id and row.get("job") in SPOKEN]
    if take:
        return next((row for row in rows if row["id"] in (take, f"{item_id}-{take}")), None)
    picked = (files.run(ws, run_id).get("picks") or {}).get(item_id) or {}
    return next((row for row in rows if row["id"] == picked.get("row")), rows[-1] if rows else None)


def _from_run(ws: Workspace, run_id: str, item_id: str, take: str | None = None) -> tuple[Path, dict]:
    """The file that an item of a run made, and its row."""
    if run_id not in files.run_ids(ws):
        raise Refused(fault("reference", "payload.voice.run", "a sample comes from a run of this Account", run_id, "Pass the id of the run that read the line."))
    item = next((one for one in files.plan(ws, run_id)["items"] if one["id"] == item_id), {})
    made = [row["id"] for row in files.manifest(ws, run_id)["rows"] if row.get("item") == item_id and row.get("job") in SPOKEN]
    if made and (take and not _take(ws, run_id, item_id, take) or not take and item.get("job") == "voice" and item.get("describe") and len(made) > 1):
        raise Refused(fault("reference", "payload.voice.take", "each take of a voice from words is another voice, and the person says which one is kept", take,
                            f"Let them listen, and name one of: {', '.join(made)}.", allowed=made))
    row = _take(ws, run_id, item_id, take)
    path = ws.path("runs", run_id, row["file"]) if row else None
    if path is None or not path.is_file():
        raise Refused(fault("reference", "payload.voice.item", f"a sample is a take of the run in which somebody speaks: {', '.join(SPOKEN)}", item_id,
                            f"Run `generate` for `{run_id}` first, or name an item whose take is there."))
    return path, row


def as_made(ws: Workspace, board_id: str, item: dict) -> dict:
    """An item as the digest of its take holds it (`core/plans.py`): its samples and its photos by their bytes, and a voice
    item with the voice of its speaker. A clip that follows a recording is not told here, because `_in_it` stops at the recording."""
    if item["job"] == "voice":
        return reader(ws, {"id": board_id}, item)
    out = {**item}
    if item["job"] == "video" and item.get("speakers") and not item.get("describe"):
        out["speakers"] = [{"id": name, "sha256": (files.voice(ws, board_id, name) or {}).get("sha256")} for name in item["speakers"]]
    for field in ("frame", "end_frame") if item["job"] == "video" else ():
        if isinstance(item.get(field), str) and re.fullmatch(files.PHOTO, item[field]) and ws.path(item[field]).is_file():
            out[field] = {"file": ws.rel(ws.path(item[field])), "sha256": files.sha256(ws.path(item[field]))}
    return out


def _ready(voice_id: str) -> bool:
    """Whether a voice is one that a model of the registry has ready for everybody. Any other may be the clone of a person."""
    known: set[str] = set()
    for name in data.models("voice"):
        record = data.model(name) or {}
        for listed in (record.get("voices"), record.get("voice_aliases"), record.get("voice_names"), record.get("voice_replacements")):
            known |= {str(one) for one in (listed or ())} | {str(one) for one in (listed.values() if isinstance(listed, dict) else ())}
    return voice_id.casefold() in {one.casefold() for one in known}


def _made_up(row: dict) -> bool:
    """Whether a take was read by a model that has no ready voices and makes one up from words."""
    return bool(((data.model(str(row.get("model") or "")) or {}).get("takes") or {}).get("described_voice"))


def _made_of(ws: Workspace, run_id: str, row: dict) -> dict:
    """The words that a voice was made up from, and the language that it was made to speak. A plan that says other words by now tells nothing of the take."""
    plan = files.plan(ws, run_id)
    item = next((one for one in plan["items"] if one["id"] == row["item"] and one.get("describe")), None)
    try:
        asked = str(ws.read_json(ws.path("runs", run_id, row["record"]))["request"]["prompt"])
    except (OSError, ValueError, KeyError, TypeError):   # no job of this run made it
        asked = item["describe"] if item and (row.get("from") or {}).get("item") == files.digest(as_made(ws, plan["board"], item)) else ""
    if item is None or item["describe"].strip().rstrip(".") not in asked:
        return {}
    language = item.get("language") or plan.get("language")
    return {"described": item["describe"], **({"language": language} if language else {})}


def _read_by(ws: Workspace, run_id: str, row: dict, item: dict | None) -> tuple[str | None, bool, bool]:
    """The voice that read a take, whether it was asked for as a clone, and whether the request that was sent says so. Without that
    request the plan says it, and only while its item is what the take was made from."""
    try:
        return *providers.read_by(ws.read_json(ws.path("runs", run_id, row["record"]))["request"]), True
    except (OSError, ValueError, KeyError, TypeError, AttributeError):   # a take that no job of this run made
        pass
    if item is None or (row.get("from") or {}).get("item") != files.digest(item):
        return None, False, False
    account = ws.top.read_json(ws.top.path("accounts", ws.account_id, "account.json")) if ws.account_id else {}
    return item.get("voice_id") or (account.get("voice") or {}).get("voice_id"), False, False


def _source(ws: Workspace, row: dict) -> tuple[str, dict] | None:
    """The take of another run that a take was reused from, with that run, or None when it is not there any more."""
    old = row["reused_from"]
    found = files.manifest(ws, old["run"])["rows"] if old["run"] in files.run_ids(ws) else ()
    return next(((old["run"], one) for one in found if one["id"] == old["row"] and one["sha256"] == old["sha256"]), None)


def _own_voice(ws: Workspace, run_id: str, row: dict) -> str | None:
    """The voice that read a take, which reads the voice-over to come."""
    if row.get("reused_from"):
        before = _source(ws, row)
        return _own_voice(ws, *before) if before else None
    plan = files.plan(ws, run_id)
    item = next((one for one in plan["items"] if one["id"] == row["item"] and one["job"] == "voice"), None)
    return _read_by(ws, run_id, row, as_made(ws, plan["board"], item) if item else None)[0]


def _in_it(ws: Workspace, run_id: str, row: dict, passed: tuple = ()) -> tuple[set[str], str | None]:
    """The real people whose voice may be in a take, and why nobody here can know whose else it is (None when it is known).

    A take is what went into it: a Presenter Take has the voice that drives it and not the person in its picture, a reused
    take is the one of the other run, and a clip that followed a recording is that recording. An item that is gone, or that
    says something else than when the take was made, tells nothing of the take. What it names now still counts as a person."""
    if (run_id, row["id"]) in passed:
        return set(), "it is made from itself"
    passed = (*passed, (run_id, row["id"]))
    plan, rows = files.plan(ws, run_id), {one["id"]: one for one in files.manifest(ws, run_id)["rows"]}
    board_id, made = plan["board"], row.get("from") or {}
    items = {one["id"]: one for one in plan["items"]}
    item = items.get(row["item"])
    named: list[str] = []   # the Cast members in it
    people: set[str] = set()
    doubt = None
    if item is None:
        doubt = "the Plan of its Run does not hold this item any more"
    elif made.get("item") != files.digest(as_made(ws, board_id, item)):
        doubt = "the Plan of its Run, or a voice in it, was changed after it was made"
    if row["job"] == "video":   # the model makes the voice for the person that it shows
        named += made.get("assets") or ()
        shown, still = item, set()
        while shown and shown["id"] not in still:   # the still that the clip starts on, and the one that this was edited from
            still.add(shown["id"])
            named += shown.get("assets") or ()
            shown = items.get(shown.get("frame") or shown.get("source_image"))
        named += [name for one in made.get("rows") or () for name in ((rows.get(one) or {}).get("from") or {}).get("assets") or ()]
        named += (item or {}).get("speakers") or ()
        if (item or {}).get("audio_source") or (item or {}).get("motion_guide") or (item or {}).get("element_refs"):
            doubt = "it follows a recording, a filmed person or somebody from the Library, and nobody said whose voice that is"
    elif row["job"] == "presenter":
        used = [rows[one] for one in made.get("rows") or () if one in rows]
        drives = [one for one in used if one["job"] == "voice"]
        if drives:
            doubt = None   # the take itself says which voice drove it, whatever the plan says by now
        elif (item or {}).get("audio_source"):
            doubt = "it speaks a recording, and nobody said whose voice that is"
        else:   # a clip among them may be the one that it was filmed after (`reference_video`), and not its voice
            ref = (item or {}).get("audio_ref") or ""
            drives = [one for one in used if one["item"] == ref] or [one for one in [_take(ws, run_id, ref)] if one]
            doubt = doubt or (None if drives else "the voice that drives it is gone")
        for one in drives:
            more, why = _in_it(ws, run_id, one, passed)
            people, doubt = people | more, doubt or why
    else:
        item = as_made(ws, board_id, item) if item and item["job"] == "voice" else None
        named += [item["speaker"]] if item and item.get("speaker") else []
        people |= {item["person"]} if item and item.get("person") else set()
    if row.get("reused_from"):
        before = _source(ws, row)
        more, why = _in_it(ws, *before, passed) if before else (set(), "the Run that it was reused from is gone")
        people, doubt = people | more, why
    elif row["job"] == "voice":
        voice_id, cloned, sent = _read_by(ws, run_id, row, item)
        if cloned or voice_id and not _ready(voice_id):
            owners = [name for name in files.asset_ids(ws, board_id) if voice_id and (files.voice(ws, board_id, name) or {}).get("voice_id") == voice_id]
            named += owners   # somebody has said already whose voice this is, when they kept it
            if not people and not owners:
                doubt = doubt or f"it was read by the voice `{voice_id}`, which no model has ready, so it may be the voice of a real person"
        elif sent and (voice_id or _made_up(row)):
            doubt = None   # the request that was sent names a voice that is there for everybody, or none at all, whatever the plan says by now
    people |= {who.removeprefix(PERSON) for name in named if (who := _member(ws, board_id, name)) and who.startswith(PERSON)}
    return people, doubt


def _whose(ws: Workspace, asset: dict, args: dict, people: set[str], doubt: str | None) -> dict:
    """Whose voice the sample is: the `person` of a real voice, whose Consent covers it, or nobody's. `people` are the real
    people who are known to be in the recording, and `doubt` says why there may be others: then somebody has to say it."""
    given = asset.get("person") if asset.get("real") else args.get("person")
    if len(people) > 1 or given and people - {given}:
        raise Refused(fault("rights", "person", "a Voice Sample is the voice of one real person, and it stands under their name", sorted(people),
                            (f"This is not the voice of `{given}`. " if given else "") + "Take a line in which only one person speaks, and keep it for that person."))
    rights = {"rights": args["rights"]} if args.get("rights") in ("mine", "licensed") else {}
    if doubt and not given and (people or args.get("real") is not False or not rights):
        raise Refused(fault("rights", "person", "a recording from outside says whose voice it is", sorted(people) or None,
                            f"{doubt[0].upper()}{doubt[1:]}. Pass `person` with the id of their Consent that covers `voice`. When the voice belongs to no "
                            "real person, pass `real: false` and `rights` (`mine` or `licensed`)."))
    who = given or next(iter(people), None)
    if who or asset.get("real"):
        if (no := cast.voice_consent(ws, who)):
            raise Refused(*no)
        return {"person": who, **(rights if doubt else {})}
    if doubt:
        return rights
    if files.exact(asset) and args.get("real") is not False:
        raise Refused(fault("rights", "person", "a kept photo does not say whether it shows a real person", None,
                            "Pass `person` with the id of their Consent that covers `voice`, or `real: false` for an invented figure."))
    return {}


def _from_file(ws: Workspace, given: str) -> Path:
    """A recording that the person has as a file. One that another Account holds, that was brought to study, or that a Run made is
    refused: its place answers for whose it is. Places are compared as the disk does, so neither a link nor another case hides one."""
    field = "payload.voice.file"
    try:
        path = Path(given).expanduser()
        path = (path if path.is_absolute() else ws.path(given)).resolve()
        if not path.is_file():
            raise ValueError(given)
    except (ValueError, OSError, RuntimeError):   # a path that leaves the Account, or that names nobody's home
        raise Refused(fault("file", field, "the recording is a file that can be read", given, "Give the full path of the file, or its path in the Account.")) from None
    top = next((folder for folder in path.parents if os.path.samefile(folder, ws.top.root)), None)
    inside = [part.casefold() for part in path.relative_to(top).parts] if top else []
    if inside[:1] == ["accounts"]:
        if len(inside) < 3 or inside[1] != str(ws.account_id or "").casefold():
            raise Refused(fault("rights", field, "a recording of another Account stays there", given, "Give a recording that this Account owns, or a line that its Run read."))
        inside = inside[2:]
    if inside[:1] in (["boards"], ["video_lab"]):
        raise Refused(fault("rights", field, "a file that was brought to study is somebody else's voice", given, "Use a line that a Run read, or a recording that the person owns."))
    if inside[:1] == ["runs"]:
        raise Refused(fault("rights", field, "a take of a Run is not a recording from outside", given, "Name it by its `run` and `item`: the Run knows what it was made from."))
    return path


def keep(ws: Workspace, args: dict) -> dict:
    """Keep the Voice Sample of a Cast member, as a WAV under the hash of its bytes. Another one replaces it, and
    the clips made with the old one stay as they are: the sample is part of what a clip is made from."""
    voice, board_id, asset_id = _given(args["voice"]), args["board"], args["asset"]
    files.board(ws, board_id)
    asset = files.asset(ws, board_id, asset_id)
    if asset is None:
        known = files.asset_ids(ws, board_id)
        raise Refused(fault("reference", "asset", "a voice belongs to a Cast member of the board", asset_id,
                            f"Name one of: {', '.join(known)}." if known else "Draw the member first with `cast` (`action: draw`).", allowed=known))
    if "describe" in voice:
        return _invent(ws, board_id, asset, voice, args)
    if "clone" in voice:
        return _clone(ws, board_id, asset, voice, args)
    kind, model, voice_id, made_of = "", None, voice.get("voice_id"), {}
    if voice.get("file"):
        path = _from_file(ws, voice["file"])
        people, doubt, source = set(), "it is a file", f"file: {path.name}"
    else:
        path, row = _from_run(ws, voice["run"], voice["item"], voice.get("take"))
        made_of = _made_of(ws, voice["run"], row)
        (people, doubt), kind, source = _in_it(ws, voice["run"], row), row["job"], f"run: {voice['run']}/{voice['item']}"
        if kind == "voice" and not voice_id and (voice_id := _own_voice(ws, voice["run"], row)):
            model = row.get("model")   # a voice is this voice on its own model
        if voice.get("voice_id") and not people and not _ready(voice["voice_id"]):
            doubt = doubt or f"no model has the voice `{voice['voice_id']}` ready, so it may be the voice of a real person"
    whose = _whose(ws, asset, args, people, doubt)
    blob, heard = _cut(path, voice)
    name = f"voice-{hashlib.sha256(blob).hexdigest()[:16]}.wav"
    with ws.lease(status.scope(board_id)):
        before = files.voice(ws, board_id, asset_id)
        wav = ws.write(ws.path("boards", board_id, "assets", asset_id, name), blob)
        record = {"version": files.VOICE_VERSION, "asset": asset_id, "file": name, "sha256": files.sha256(wav),
                  "seconds": heard["seconds"], "pitch_hz": heard["pitch_hz"], "source": source, **whose,
                  **({"voice_id": str(voice_id)} if voice_id else {}), **({"model": model} if model else {}),
                  **({} if whose.get("person") else made_of),
                  "by": ws.who()["user"], "at": workspace.now()}
        written = [ws.rel(wav), ws.rel(files.save_voice(ws, board_id, record))]
    warnings, offer = [], None
    if not voice_id:
        invented = not record.get("person") and not asset.get("real")
        offer = _offer(ws, board_id, asset, record) if invented and library.configured() and not _length(record["seconds"]) else None
        if not offer:
            warnings.append("The sample names no voice for a voice-over. A clip can speak in it. " + (
                f"{_length(record['seconds'])} " if _length(record["seconds"]) else
                "The service can make a voice of it for free: `payload: {voice: {clone: true}}`. ") +
                f"Or set `voice_id` of a `voice` item to the voice that reads as {asset['name']}.")
    if before and before["sha256"] != record["sha256"]:
        warnings.append(f"{asset['name']} had another voice until now. A clip that was made with it keeps it, and beside new clips it sounds like another person.")
    can = [name for name in data.models("video") if takes(data.model(name) or {})]
    step = agent("plan", f"Name `{asset_id}` in `speakers` of each clip in which {asset['name']} speaks, and in `speaker` of each `voice` item that "
                         f"{asset['name']} reads. These models speak in a sample: {', '.join(can)}.", args={"action": "check", "board": board_id}, fill=["plan"])
    did = f"cast keep: kept the voice of {asset_id}, {heard['seconds']:g} s at about {heard['pitch_hz']:.0f} Hz"
    if offer:
        return answer(f"{did}. Nothing left this computer", _ask(board_id, asset, record, offer, {}), warnings=warnings, files=written, voice=record, estimate=offer)
    return answer(did, step, warnings=warnings, files=written, voice=record)


def _cut(path: Path, voice: dict) -> tuple[bytes, dict]:
    """The recording, or the part of it that was asked for, as a mono WAV with nothing of the phone that made it."""
    start, end = float(voice.get("start_s") or 0.0), voice.get("end_s")
    whole = audio.probe_duration(path)
    if not whole:
        raise Refused(fault("file", "payload.voice", "the recording holds sound that can be read", path.name, "Save it as WAV, MP3 or M4A and give that file."))
    seconds = round(min(float(end) if end is not None else whole, whole) - start, 3)
    if not LEAST_S <= seconds <= MOST_S + 0.05 or start < 0:
        raise Refused(fault("shape", "payload.voice", f"a Voice Sample lasts {LEAST_S:g} to {MOST_S:g} seconds", max(0.0, seconds),
                            f"Take a part in which only this person speaks: `start_s` and `end_s` cut it out of the {whole:g} s."
                            if whole > MOST_S else "Give a longer recording of the same person."))
    with tempfile.TemporaryDirectory() as folder:
        wav = audio.slice_wav(path, Path(folder) / "voice.wav", start_s=start, duration_s=seconds, channels=1)
        sound = voice_measure.track(wav)
        no = voice_measure.speech(sound) or ("it holds music" if caption_times.only_music(wav) else None)   # of 562 real voices none was taken for music
        if no:
            raise Refused(fault("file", "payload.voice", "somebody speaks in a Voice Sample", path.name,
                                f"This recording cannot be used: {no}. Give a clean recording of one person, with no music and nobody else in it."))
        return wav.read_bytes(), {**voice_measure.hear(sound), "seconds": sound["seconds"]}


# --- a voice from words, and one that reads new words --------------------------------------------------

def _language(ws: Workspace, voice: dict) -> str:
    """The language in which a voice speaks: what the call says, else the Account's."""
    account = ws.top.read_json(ws.top.path("accounts", ws.account_id, "account.json")) if ws.account_id else {}
    return str(voice.get("language") or account.get("language") or "en").strip().lower()


def _reads_s(line: str, language: str) -> float:
    """About how long a line takes: by its syllables where the language was measured, else by its letters and signs."""
    signs = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", line))
    return speech_time.seconds(speech_time.said_words(line), language) or round(signs / 5 + (len(line) - signs) / 14, 1)


def _length(seconds: float) -> str:
    """Why the service makes no voice of a sample of this length, or nothing when it does."""
    task = data.task(CLONE)
    if task["min_seconds"] <= seconds <= task["max_seconds"]:
        return ""
    return (f"A voice that reads new words is made of {task['min_seconds']} to {task['max_seconds']} s, and this sample has {seconds:g} s: "
            f"keep a longer part, or make it again with {LINE}.")


def invented(ws: Workspace, board_id: str, item: dict) -> list[dict]:
    """Why an item cannot be read in a voice made up from words (`describe`), with the field of the item: it is nobody's voice, so
    no ready voice, no recording and no real person stands beside it."""
    faults, named = [], [item["speaker"]] if item.get("speaker") else item.get("speakers") or []
    if (other := [k for k in ("voice_id", "person", "audio_source") if item.get(k)]):
        faults.append(fault("shape", "describe", "a voice from words is no other voice at the same time", other, f"Remove `describe`, or {' and '.join(f'`{k}`' for k in other)}."))
    if item["job"] == "video" and not item.get("says"):
        faults.append(fault("shape", "describe", "a voice from words says something", None, "Give the words in `says`, or remove `describe`."))
    for name in named:
        if (files.asset(ws, board_id, name) or {}).get("real"):
            faults.append(fault("rights", "describe", "a real person has a voice of their own", name,
                                f"Keep a recording of `{name}` with `cast` (`action: keep`, `payload: {{voice: {{file}}}}`): their Consent has to cover `voice`."))
    if (who := _somebody(ws, item["describe"])):
        faults.append(fault("rights", "describe", "a voice from words is nobody's voice", who, "Say how it sounds: high or low, how old, how fast, warm or dry. Leave the name out."))
    return faults


# A name after words that ask for the voice of somebody: "exactly like Donald Trump", "the voice of Ana". `like a baker` names nobody.
_SOUNDS_LIKE = re.compile(r"(?i:\b(?:like|voices? of|imitat\w*|impression of|same as|kao|glas(?:om)?|poput)\s+(?:(?:that|those|the voice) of\s+)?)((?:[A-ZÀ-ÖØ-ÞĀ-Ž][\w'’.-]*)(?:\s+[A-ZÀ-ÖØ-ÞĀ-Ž][\w'’.-]*)*)")


def _somebody(ws: Workspace, describe: str) -> str | None:
    """Somebody whose voice a description asks for: a person with a record of consent whose name, or a part of it, stands in it, or
    a name after words such as `like`. A famous name in other words is not found, so the skill forbids it too."""
    if found := _SOUNDS_LIKE.search(describe):
        return found[1]
    folder = files.person_file(ws.top, "x").parent
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
        name = str((files.person(ws, path.stem) or {}).get("name") or "").strip()
        parts = [one for one in re.split(r"[\s-]+", name) if len(one) > 2 and one[:1].isupper()]
        if name and (re.search(rf"(?<!\w){re.escape(name)}(?!\w)", describe, re.IGNORECASE) or any(re.search(rf"(?<!\w){re.escape(one)}(?!\w)", describe) for one in parts)):
            return name
    return None


def _clip_for(language: str, line_s: float) -> tuple[str, int, str]:
    """The cheapest clip that says a line in a language, as its model, its length and its quality. Only its sound is kept."""
    maker, found = data.model(data.task(MAKE)["default"]), []
    shape = data.task(MAKE)["clip"]["shape"]
    for name in data.models("video"):
        record = data.model(name)
        makes = record.get("makes") or {}
        speaks = makes.get("spoken_languages") or ()
        lengths = [one for one in sorted(makes.get("seconds") or ()) if line_s + speech_time.EASY_EDGES_S <= one <= MOST_S]
        if record["provider"] != maker["provider"] or not makes.get("sound") or not lengths or not makes.get("resolutions") \
                or not {"*", language, language.split("-")[0]} & set(speaks) or shape not in (makes.get("sizes") or makes.get("shapes") or ()):
            continue
        adapter, quality = data.adapter(record), makes["resolutions"][0]
        ask = {"prompt": "", "shape": shape, "pictures": [], "seconds": lengths[0], "resolution": quality}
        try:
            found.append((adapter.cost(record, adapter.prepare(record, ask))["usd"], name, lengths[0], quality))
        except (providers.Refused, ValueError, KeyError, TypeError):   # a model that makes no clip from words alone
            continue
    if not found:
        raise Refused(fault("model", "payload.voice.language", "a model makes a voice up in this language", language,
                            "Keep a line that a ready voice read (`{run, item}`), or a recording (`{file}`)."))
    return min(found)[1:]


def _invent(ws: Workspace, board_id: str, asset: dict, voice: dict, args: dict) -> dict:
    """The plan of a Run that reads one line in a voice made up from a person's words, for a member who is nobody real. It is the
    cheapest item that speaks the language. `plan` prices it and `generate` asks for the yes, as for everything that costs."""
    task, language, line, takes = data.task(MAKE), _language(ws, voice), voice["line"].strip(), voice.get("takes", 1)
    head = {"describe": voice["describe"].strip(), "language": language}
    if (no := invented(ws, board_id, {**head, "job": "voice", "speaker": asset["id"], "person": args.get("person")})):
        raise Refused(*({**one, "field": f"payload.voice.{one['field']}"} for one in no))
    _whose(ws, asset, args, set(), None)   # a kept photo says first whether it shows a real person
    seconds, best = _reads_s(line, language), data.task(CLONE)["min_seconds"]
    if not LEAST_S <= seconds <= MOST_S - speech_time.EASY_EDGES_S:
        raise Refused(fault("shape", "payload.voice.line", f"a Voice Sample lasts {LEAST_S:g} to {MOST_S:g} seconds, and this line takes about {seconds:g}", line,
                            f"Give a {'longer' if seconds < LEAST_S else 'shorter'} one: {LINE}."))
    name, plan = f"{asset['id'][:30].rstrip('-')}-voice", {**task["plan"], "board": board_id, "language": language}
    if language.split("-")[0] in data.model(task["default"])["takes"]["described_voice"]["languages"]:
        items = [{"id": name, "job": "voice", "speaker": asset["id"], **head, "text": line, **({"takes": takes} if takes > 1 else {})}]
    else:
        model, length, quality = _clip_for(language, seconds)
        look = task["clip"]
        plan["sizes"] = [frames.clip_size(look["shape"], quality)]   # nobody watches it, so it is no larger than the clip
        items = [{"id": name if takes == 1 else f"{name}-{n + 1}", "job": "video", "model": model, "speakers": [asset["id"]], **head, "says": line, "audio_mode": "speech",
                  "seconds": length, "resolution": quality, "shape": look["shape"], "include_moodboard": look["include_moodboard"],
                  "shots": [{"seconds": length, "seen": look["seen"].format(framing=task["framings"][n])}]} for n in range(takes)]
    plan["items"] = items
    warnings = [] if seconds >= best + 1 else [
        f"This line takes about {seconds:g} s. That is enough for clips. A voice-over in the same voice needs {best} s of it or more. For that give {LINE}."]
    what = "one voice" if takes == 1 else f"{takes} voices"
    return answer(f"cast keep: a plan that makes {what} for {asset['id']} from your words. Nothing is paid yet, and nothing is kept",
                  agent("plan", f"This call shows what {what} for {asset['name']} costs. After the yes and `generate` the person listens, and the one that they "
                                "choose is kept.", args={"action": "check", "board": board_id, "plan": plan}), warnings=warnings)


def _offer(ws: Workspace, board_id: str, asset: dict, record: dict) -> dict:
    """What it takes to have the service make a voice of a kept sample: no money, and one file that leaves."""
    path = files.asset_file(ws, board_id, asset["id"]).parent / record["file"]
    task = data.model(data.task(CLONE)["default"])
    leaves = [{"file": ws.rel(path), "sha256": record["sha256"], "bytes": path.stat().st_size, "to": task["provider"]}]
    rows = [{"item": asset["id"], "action": "voice_clone", "usd": 0.0, "credits": 0, "basis": "list"}]
    return {"digest": files.digest({"op": "voice_clone", "asset": asset["id"], "name": _voice_name(asset, record), "leaves": leaves, "rows": rows})[:16],
            "total_usd": 0.0, "to_pay_usd": 0.0, "credits": 0, "rows": rows, "leaves": leaves,
            "note": "The service makes it for free. It is asked for at no price, so should it cost something by now, nothing is made."}


def _voice_name(asset: dict, record: dict) -> str:
    """The name of the voice in the workspace. It holds the mark of the sample, so the same sample never makes a second voice."""
    return f"{asset['name']} {record['sha256'][:8]}"


def _ask(board_id: str, asset: dict, record: dict, offer: dict, more: dict) -> dict:
    gone, who = offer["leaves"][0], record.get("person") or (asset.get("person") if asset.get("real") else None)
    mine = (f"The Consent of `{who}` covers their voice, and with a yes the person says that they may have a copy of it made." if who else
            "With a yes the person says that this is the voice of nobody real, and that they may use it.")
    return person(f"{asset['name']} can also read new words in this voice, such as a voice-over. For that the service makes a voice of the sample. It is free, and one "
                  f"file leaves for it: {gone['file']} ({gone['bytes'] / 1_000_000:.1f} MB). Let the person listen to it first. {mine} Without it nothing is lost: "
                  f"clips that name `{asset['id']}` in `speakers` speak in the sample as it is.", tool="cast",
                  args={"action": "keep", "board": board_id, "asset": asset["id"], "payload": {"voice": {"clone": True, **more}}}, fill=["approve"])


def _clone(ws: Workspace, board_id: str, asset: dict, voice: dict, args: dict) -> dict:
    """Have the service make a voice of a kept sample, so that `speaker` reads new words in it. The recording leaves, so it is named
    first and asked for each time. An Account's own threshold for small sums is no word about whose voice this is."""
    field, record = "payload.voice.clone", files.voice(ws, board_id, asset["id"])
    instead = (f"Without it: name `{asset['id']}` in `speakers` of a clip, which speaks in the sample as it is, or read voice-overs in a preset voice (`voice_id` of a "
               "`voice` item, with no `speaker`).")
    if record is None:
        raise Refused(_no_sample({"id": board_id}, asset, field))
    if record.get("voice_id"):
        raise Refused(fault("shape", field, f"`{asset['id']}` has no voice for new words yet", record["voice_id"],
                            f"Nothing is to be made: a `voice` item with `speaker: {asset['id']}` is read by the voice `{record['voice_id']}`."))
    path = files.asset_file(ws, board_id, asset["id"]).parent / record["file"]
    if not path.is_file() or files.sha256(path) != record["sha256"]:
        raise Refused(fault("file", field, "a Voice Sample is the file that was kept", record["file"], f"Keep the voice of `{asset['id']}` again."))
    who = record.get("person") or (asset.get("person") if asset.get("real") else None)
    if (who or asset.get("real")) and (no := cast.voice_consent(ws, who)):
        raise Refused(*no)
    if (short := _length(record["seconds"])):
        raise Refused(fault("shape", field, "the sample is long enough for a voice", record["seconds"], f"{short} {instead}"))
    if not library.configured():
        raise Refused(fault("auth", field, "the service makes the voice, and it needs an API key", None, f"Set the API key and call again. {instead}"))
    offer, approve = _offer(ws, board_id, asset, record), args.get("approve")
    if not approve or approve.get("estimate") != offer["digest"]:
        return answer("cast keep: nothing left this computer; a yes is needed", _ask(board_id, asset, record, offer, {k: voice[k] for k in ("language",) if k in voice}),
                      errors=[jobs.wrong_yes(approve.get("estimate", ""), offer["digest"])] if approve else [], estimate=offer)
    jobs.check_approval_said(approve.get("said"), offer)
    try:
        made = library.clone_voice(path, sha256=record["sha256"], name=_voice_name(asset, record), language=_language(ws, {"language": record.get("language"), **voice}).split("-")[0], description=record.get("described"))
    except providers.Refused as exc:
        raise Refused(fault("provider", field, "the service makes a voice of the sample", str(exc), f"Tell the person what it said. {instead}")) from None
    except Exception as exc:   # the line went dead, or a 5xx: it may have made the voice, and the next call finds it by its name
        raise Refused(fault("provider", field, "the service answers whether it made the voice", type(exc).__name__,
                            f"Send the same call again with the same yes: a voice that is there already is taken, and none is made twice. {instead}")) from None
    with ws.lease(status.scope(board_id)):
        now = files.voice(ws, board_id, asset["id"])
        if not now or now["sha256"] != record["sha256"]:
            raise Refused(fault("reference", field, "the sample stayed the same while the voice was made", None, "Another sample was kept meanwhile. Look at `cast` (`action: list`) and call again."))
        now = {**now, "voice_id": made["voice_id"], "model": data.task(CLONE)["default"],
               "clone": {"workspace": str(made["workspace"]), "said": str(approve["said"]), "by": ws.who()["user"], "at": workspace.now()}}
        written = [ws.rel(files.save_voice(ws, board_id, now))]
    return answer(f"cast keep: {asset['id']} reads new words in the voice {made['voice_id']} of the workspace {made['workspace']}" + ("" if made["made"] else ", which was there already"),
                  agent("plan", f"Set `speaker: {asset['id']}` in each `voice` item that {asset['name']} reads. Let the person hear one line first: the made voice is close to "
                                "the sample and not the same.", args={"action": "check", "board": board_id}, fill=["plan"]), files=written, voice=now)


def strangers(ws: Workspace, plan: dict, checked: dict) -> tuple[list[dict], list]:
    """Whose voice each `voice` item is read in, when its `voice_id` is no ready one and the plan does not say it: a question as a
    warning, and a fault when the item names somebody else than the one whose voice it is."""
    items, errors, open_ = {one["id"]: (i, one) for i, one in enumerate(plan["items"])}, [], {}
    for entry in checked["paid"]:
        voice_id = entry["job"].get("voice_id") if entry["kind"] == "voice" and not entry.get("reused") else None
        i, item = items.get(entry["item"], (0, {}))
        if not voice_id or _ready(voice_id):
            continue
        reads = item.get("speaker")
        named = {f"{PERSON}{item['person']}"} if item.get("person") else {_member(ws, plan["board"], reads)} if reads else set()
        owner = next((name for name in files.asset_ids(ws, plan["board"]) if (files.voice(ws, plan["board"], name) or {}).get("voice_id") == voice_id), None)
        if owner is None and not any(str(one).startswith(PERSON) for one in named):   # a real person who is named has their Consent checked elsewhere
            open_.setdefault(voice_id, []).append((i, entry["model"]))
        elif owner and (theirs := _member(ws, plan["board"], owner) or "").startswith(PERSON) and theirs not in named:
            errors.append({**fault("rights", f"items[{i}].voice_id", "the voice of a real person is read under their name", voice_id, f"Set `items[{i}].speaker` to `{owner}`, whose voice this is."),
                           "item": item["id"]})
    if not open_:
        return errors, []
    fix = ("Is it a real person? Set `person` to the id of their Consent that covers `voice`. Is it nobody's? Keep a line of it for a Cast member with `cast` (`action: keep`, "
           "`payload: {voice: {file, voice_id}}`, `real: false`, `rights`), and set `speaker` to that member.")
    ours = data.model(data.task(CLONE)["default"])["provider"]   # only a voice's own provider knows whose it is
    elsewhere = {voice_id for voice_id, places in open_.items() if any(data.model(model)["provider"] != ours for _, model in places)}
    known, asked = {}, [voice_id for voice_id in open_ if voice_id not in elsewhere]
    if asked and library.configured():
        try:
            known, asked = library.cloned(asked), []
        except Exception:   # a voice that nobody could look up stays a question, and stops no plan
            pass
    warnings = [{"code": "voice_of_whom", "field": f"items[{i}].voice_id", "message": f"Whose voice is `{voice_id}`? No model has it ready, so it may be the clone of a person. {fix}"}
                for voice_id, places in open_.items() for i, _ in places[:1] if voice_id in elsewhere or voice_id in asked]
    # The person said that the voice is theirs to use when the service made it, so a plan that worked yesterday goes on. It is asked all the same.
    warnings += [{"code": "voice_of_whom", "field": f"items[{places[0][0]}].voice_id", "message": f"Whose voice is `{known[voice_id]}`? It is a clone of this workspace, and the plan names nobody. {fix}"}
                 for voice_id, places in open_.items() if voice_id in known and not any(plan["items"][i].get("speaker") for i, _ in places)]
    errors += [{**fault("rights", f"items[{i}].voice_id", f"`{plan['items'][i]['speaker']}` does not speak in `{known[voice_id]}`, a clone of this workspace", voice_id, fix), "item": plan["items"][i]["id"]}
               for voice_id, places in open_.items() if voice_id in known for i, _ in places if plan["items"][i].get("speaker")]
    return errors, warnings


# --- what goes with a clip ---------------------------------------------------------------------------

def takes(record: dict) -> dict:
    """What a model says of the voices that a clip may speak in: how many (`max`), and how many seconds of each and of all."""
    return (record.get("takes") or {}).get("voice_reference") or {}


def no_voice(record: dict, language: str) -> tuple[str, list[str]]:
    """What to do when a model cannot speak in a sample, and the models that can, in this language."""
    def speaks(name: str) -> bool:
        listed = ((data.model(name) or {}).get("makes") or {}).get("spoken_languages")
        return not listed or not language or "*" in listed or language in listed
    can = [name for name in data.models("video") if takes(data.model(name) or {}) and speaks(name)]
    return ((f"Set `model` to one of: {', '.join(can)}. " if can else "") +
            "Or keep the model and let a `voice` item with this `speaker` read the words, for a Presenter Take (`audio_ref`). "
            f"Without `speakers`, {record['name']} gives every clip a voice of its own."), can


def _no_sample(board: dict, asset: dict, field: str) -> dict:
    return {**fault("missing", field, "a member who speaks owns a Voice Sample", asset["id"],
                    f"Ask how {asset['name']} sounds, and make that voice up: `cast` (`action: keep`, `asset: {asset['id']}`, `payload: {{voice: {{describe, line}}}}`). Or keep "
                    f"a line that a ready voice read (`{{voice: {{run, item}}}}`), or a recording of theirs (`{{voice: {{file}}}}`)."),
            "step": {"tool": "cast", "args": {"action": "keep", "board": board["id"], "asset": asset["id"]}}}


def bind(ws: Workspace, board: dict, item: dict, record: dict, language: str) -> tuple[list[dict], list[dict]]:
    """The Voice Samples that go with a clip, one for each of its `speakers`, and why they cannot: faults whose
    `field` is a field of the item. A sample goes only with a model whose record takes a voice (`voice_reference`)."""
    rules, out, faults = takes(record), [], []
    if not rules:
        fix, can = no_voice(record, language)
        return [], [fault("model", "speakers", f"{record['name']} cannot take a voice: it makes one up from the words in each clip", record["name"], fix, fits=can)]
    if len(item["speakers"]) > rules["max"]:
        return [], [fault("model", "speakers", f"{record['name']} takes at most {rules['max']} voices with one clip", len(item["speakers"]),
                          "Split the talk into clips with fewer speakers.")]
    for n, name in enumerate(item["speakers"]):
        asset, voice = files.asset(ws, board["id"], name), files.voice(ws, board["id"], name)
        field = f"speakers[{n}]"
        if voice is None:
            faults.append(_no_sample(board, asset, field))
            continue
        path = files.asset_file(ws, board["id"], name).parent / voice["file"]
        if not path.is_file() or files.sha256(path) != voice["sha256"]:
            faults.append(fault("file", field, "a Voice Sample is the file that was kept", voice["file"], f"Keep the voice of `{name}` again with `cast` (`action: keep`)."))
            continue
        who = voice.get("person") or (asset.get("person") if asset.get("real") else None)
        if who or asset.get("real"):
            faults += [{**no, "field": field} for no in cast.voice_consent(ws, who)]
        low, high = rules.get("min_seconds", 0), rules.get("max_seconds", MOST_S)
        if not low <= voice["seconds"] <= high + 0.05:
            faults.append(fault("model", field, f"{record['name']} takes a voice of {low:g} to {high:g} seconds", voice["seconds"],
                                f"Keep another part of the recording of `{name}` with `start_s` and `end_s`."))
        out.append({"file": ws.rel(path), "sha256": voice["sha256"], "name": asset["name"], "seconds": voice["seconds"]})
    if not faults and sum(one["seconds"] for one in out) > rules.get("total_seconds", 1e9) + 0.05:
        faults.append(fault("model", "speakers", f"{record['name']} takes {rules['total_seconds']:g} seconds of voices with one clip",
                            round(sum(one["seconds"] for one in out), 1), "Keep a shorter sample of each speaker."))
    return ([] if faults else out), faults


def reader(ws: Workspace, board: dict, item: dict) -> dict:
    """A `voice` item that names its `speaker`, with the voice that read the member's sample. What the item says itself stands."""
    voice = files.voice(ws, board["id"], item["speaker"]) if item.get("speaker") and not item.get("voice_id") and not item.get("describe") else None
    return {**item, **{key: voice[key] for key in ("voice_id", "person") if voice.get(key)}} if voice else item


def reader_faults(ws: Workspace, board: dict, item: dict) -> list[dict]:
    """Why a `voice` item cannot be read as its `speaker`, with the field of the item."""
    asset, voice = files.asset(ws, board["id"], item["speaker"]), files.voice(ws, board["id"], item["speaker"])
    own = item.get("voice_id")   # a voice that the item names itself: a real member is still who speaks
    who = asset.get("person") if asset.get("real") else voice.get("person") if voice and own in (None, voice.get("voice_id")) else None
    if (asset.get("real") or who) and (no := cast.voice_consent(ws, who)):
        return [{**one, "field": "speaker"} for one in no]
    if own:
        return []
    if voice is None:
        return [_no_sample(board, asset, "speaker")]
    if not voice.get("voice_id"):
        return [fault("missing", "voice_id", f"the Voice Sample of `{item['speaker']}` names no voice that can read new words", None,
                      f"Let the service make one of the sample, for free: `cast` (`action: keep`, `asset: {item['speaker']}`, `payload: {{voice: {{clone: true}}}}`). Or set "
                      "`voice_id` to the voice of this person.")]
    return []


# --- the finished film ---------------------------------------------------------------------------------

def _member(ws: Workspace, board_id: str, asset_id: str) -> str | None:
    """One name for one speaker: the real person behind an asset, else the asset."""
    asset = files.asset(ws, board_id, asset_id)
    if asset is None:
        return None
    who = asset.get("person") or (files.voice(ws, board_id, asset_id) or {}).get("person")
    return f"{PERSON}{who}" if who else f"cast:{asset_id}"


def _shown(ws: Workspace, board_id: str, items: dict[str, dict], item: dict) -> str | None:
    """Who is in the picture of an item, when the plan says one person: by the assets that it names, or by the still that it
    starts on. A still with nobody named in it stands for itself: two clips that start on it show the same person."""
    still, passed = None, set()
    while True:
        names = [item["asset"]] if item.get("asset") else list(item.get("assets") or ())
        people = [name for name in names if (asset := files.asset(ws, board_id, name)) and cast.people(asset["kind"])]
        if people:
            return _member(ws, board_id, people[0]) if len(people) == 1 else None
        after = item.get("frame") or item.get("source_image")
        still = after or still
        if after not in items or after in passed:
            return f"still:{still}" if still else None
        passed.add(after)
        item = items[after]


def speaker(ws: Workspace, board_id: str, items: dict[str, dict], item: dict) -> str | None:
    """Whose voice an item holds, by one name for one person. None when the plan says several, or nobody. A voice-over that
    names no member stands for the voice that reads it (`READER`), unless a member's sample was read by that voice."""
    if item["job"] == "voice":
        if item.get("speaker"):
            return _member(ws, board_id, item["speaker"])
        if item.get("person"):
            return f"{PERSON}{item['person']}"
        drives = [one for one in items.values() if one["job"] == "presenter" and one.get("audio_ref") == item["id"]]
        if len(drives) == 1:
            return _shown(ws, board_id, items, drives[0])
        own = [name for name in files.asset_ids(ws, board_id) if item.get("voice_id") and (files.voice(ws, board_id, name) or {}).get("voice_id") == item["voice_id"]]
        return _member(ws, board_id, own[0]) if len(own) == 1 else f"{READER}{item.get('voice_id') or ''}"
    if item.get("speakers"):
        return _member(ws, board_id, item["speakers"][0]) if len(item["speakers"]) == 1 else None
    return _shown(ws, board_id, items, item)


def _speaks(item: dict) -> bool:
    return item["job"] == "presenter" or item["job"] == "video" and bool(item.get("says") or item.get("speakers") or item.get("audio_mode") == "speech")


def _parts(run_id: str, plan: dict, doc: dict, items: dict[str, dict], made: dict[str, dict], start: float, shared: bool) -> list[dict]:
    """The parts of a film in which somebody speaks: the file that is heard, the seconds of it, and where they stand in the
    film. `start` is where this chapter begins, and `shared` says that one voice track runs through all chapters."""
    tracks = doc.get("tracks") or {}
    sound = tracks.get("audio") or {}
    if sound.get("mix_file"):   # a mix that was made elsewhere: nobody knows here what is in it
        return []
    own, voice, parts = bool((sound.get("native_audio") or {}).get("enabled")), sound.get("voice_file"), []
    voices = [item for item in items.values() if item["job"] == "voice"]
    asked = ((plan.get("edit") or {}).get("audio") or {}).get("voice_file")
    reads = made.get(str(voice)) or made.get(f"runs/{run_id}/{asked}")
    if reads is None and not asked and voices and voice:   # the voice of the run, with its pauses cut
        reads = voices[0]
    for shown in tracks.get("visuals") or ():
        # A clip whose pauses were cut is another file, and still what its item says
        item = made.get(str(shown.get("source"))) or items.get(str(shown.get("spoken_part"))) if isinstance(shown, dict) else None
        if item is None or not _speaks(item) or shown.get("kind") == "image":
            continue
        a, b, into = float(shown["start"]), float(shown["end"]), float(shown.get("in_s") or 0.0)
        if own and not shown.get("audio_mute"):
            parts.append({"item": item, "file": shown["source"], "spans": [(into, into + b - a)], "at": [start + a], "camera": True, "film": (a, b)})
        elif voice and reads is None:   # somebody joined the voices by hand, and this clip's own words lie under its picture
            parts.append({"item": item, "file": voice, "spans": [(a + start, b + start) if shared else (a, b)], "at": [start + a], "camera": True, "film": (a, b)})
    item = reads or (voices[0] if len(voices) == 1 else None)
    if voice and item is not None:
        free, at = [], 0.0
        for a, b in sorted(part["film"] for part in parts):
            free += [(at, a)] if a - at > 0.2 else []
            at = max(at, b)
        free.append((at, float(doc.get("duration_s") or sound.get("voice_seconds") or 1e6)))
        late = start if shared else 0.0   # where this chapter begins in the voice track
        shows = item["job"] == "presenter" or any(one["job"] == "presenter" and one.get("audio_ref") == item["id"] for one in items.values())
        parts.append({"item": item, "file": voice, "spans": [(a + late, b + late) for a, b in free], "at": None, "from": start - late, "camera": shows})
    return parts


def _named(part: dict) -> str:
    return f"{ {'voice': 'the voice-over', 'presenter': 'the Presenter Take'}.get(part['item']['job'], 'the clip')} `{part['item']['id']}`"


def film(ws: Workspace, run_id: str, out_id: str, doc: dict | None) -> tuple[list[str], list[str]]:
    """Where one speaker of a film starts to sound like another one: a warning for each two parts that the plan gives
    to one person, and a question for a voice-over of which nobody said whose it is. Two parts are measured from
    their own files, before the music. Nothing here fails a film, because only a person who listens can tell."""
    chapters = [(float(one.get("start_s") or 0.0), one["timeline"]) for one in (doc or {}).get("chapters") or () if one.get("timeline")] or [(0.0, doc or {})]
    parts: list[dict] = []
    try:
        plan = files.plan(ws, run_id)
        items = {item["id"]: item for item in plan.get("items") or () if item.get("id") and item.get("job")}
        made = {f"runs/{run_id}/{row['file']}": items[row["item"]] for row in files.manifest(ws, run_id)["rows"] if row.get("item") in items and row.get("file")}
        for start, one in chapters:
            parts += [{**part, "who": speaker(ws, plan["board"], items, part["item"])} for part in _parts(run_id, plan, one, items, made, start, bool((doc or {}).get("shared_voice")))]
    except (Refused, OSError, ValueError, KeyError):   # a film with no plan of its own, such as a chapter that is measured alone
        return [], []
    if len({part["item"]["id"] for part in parts}) < 2:
        return [], []
    sounds = {file: voice_measure.track(ws.path(file)) for file in dict.fromkeys(part["file"] for part in parts)}
    turns = []   # each time that a part begins to speak in the film
    for part in parts:
        starts = part["at"] or [part["from"] + at for span in part["spans"] if (at := voice_measure.begins(sounds[part["file"]], span)) is not None]
        turns += [(at, part) for at in starts]
    alone = len({part["who"] for part in parts if part["camera"]}) == 1   # one person speaks on camera
    warnings, questions, told = [], [], set()
    heard: dict[str, dict | None] = {}
    for part in parts:   # all that one item says in the film is one voice
        name = part["item"]["id"]
        if name not in heard:
            heard[name] = voice_measure.hear(sounds[part["file"]], [span for one in parts if one["item"]["id"] == name and one["file"] == part["file"] for span in one["spans"]])
    last: dict[str, dict] = {}   # the part in which each speaker was heard last, the one on camera, and a voice-over that names nobody
    for at, part in sorted(turns, key=lambda turn: turn[0]):
        who, name = part["who"], part["item"]["id"]
        unnamed = bool(who) and who.startswith(READER)
        before = last.get(who) if who else None
        guess = before is None and alone and (unnamed or part["camera"])
        if guess:
            before = last.get("camera" if unnamed else "reader")
        last.update({**({who: part} if who else {}), **({"camera": part} if part["camera"] else {"reader": part} if unnamed else {})})
        if before is None or before["item"]["id"] == name or frozenset((name, before["item"]["id"])) in told:
            continue
        told.add(frozenset((name, before["item"]["id"])))
        one, two = heard[before["item"]["id"]], heard[name]
        found = voice_measure.compare(one, two)
        if not found or not found["differs"]:
            continue
        differs = f"{_named(part)} is {voice_measure.said(one, two, found)} than {_named(before)}"
        if not guess:
            warnings.append(
                f"One person sounds like two at {at:.1f} s of {out_id}: {differs}. Listen there. If it is not on purpose, make one of the two again in the "
                "voice of the other: keep a Voice Sample of this Cast member (`cast`, `action: keep`), and name the member in `speakers` of the clip and in "
                "`speaker` of the `voice` item.")
        elif abs(found["semitones"]) <= NARRATOR_WITHIN:
            questions.append(
                f"Is the voice-over of {out_id} the person on camera? At {at:.1f} s {differs}. If they are two people, nothing is wrong. If they are one, "
                "viewers hear two: name the Cast member in `speaker` of the `voice` item and in `speakers` of the clip, and make one of them again.")
    return warnings, questions
