"""How a shot of a Starter Film is made for a person who has one photo and no clip of their own.

A film's record says at a swap what its shot shows (`make`), and `packs/films/make.yaml` says what holds for all
of them: the models, and the words that go with every request. Here both become items of the Plan. So a made shot
is priced, approved, picked and paid as any other item, and this module pays nothing and writes no file.

- `shot`: a first picture with the person's product, which they pick, and the clip that starts on it.
- `speaker`: the person's words in a voice, spoken by an invented face or by a Cast member.
- `still`: a picture of another shot of the film: the one that it starts on.
- `photo`: the person's photo as it is.
"""
from __future__ import annotations

import functools
import math
import re

import yaml

from core import data, files, frames, swaps
from core.answer import fault

RULES = "make.yaml"
KINDS = ("shot", "speaker", "still", "photo")
NEEDS = {"shot": ("ask", "scene", "seconds"), "speaker": ("ask", "shows", "scene", "says", "voice"), "still": ("of",), "photo": ()}
MOST = 280                                        # the characters of one sentence that says what is seen
SPOKEN = 13.0                                     # the letters that a voice says in a second, as the check of a Plan counts them
_TEXT = {"type": "string", "minLength": 1}
_NAME = {"type": "string", "pattern": files.ITEM_ID, "form": "a short name in small letters, digits and dashes"}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["is"], "properties": {
    "is": {"type": "string", "enum": list(KINDS)}, **{key: _TEXT for key in ("ask", "shows", "scene", "camera", "voice", "delivery")},
    "seconds": {"type": "integer", "minimum": 1}, "says": _NAME, "of": _NAME, "set": {"type": "object"}}}


def rules() -> dict:
    """What holds for every made shot: its models and the words of its requests."""
    path = data.packs_dir() / "films" / RULES
    return _read(str(path), path.stat().st_mtime_ns)


@functools.lru_cache(maxsize=4)
def _read(path: str, changed: int) -> dict:
    with open(path, encoding="utf-8") as text:
        return yaml.safe_load(text)


_BODY = re.compile(r"\b(?:hands?|fingers?|thumbs?|palms?|arms?|foot|feet|legs?|fac(?:e|es)|somebody|someone|she|he|they|her|his|wom[ae]n|m[ae]n|person|people|child|children|girl|boy|"
                   r"wears?|wearing|worn|holds?|carr(?:y|ies)|ruk[aeu]|ruci|šak[aeu]|prst\w*|stopal\w*|nog[aeu]|žena|muškarac|osoba|neko)\b", re.I)


def _filled(words: str, **what: str) -> str:
    """Words with a film's and a person's own in their places. Theirs are data: a brace in them stands for itself."""
    return " ".join(re.sub(r"\{(\w+)\}", lambda m: what[m[1]].strip() if m[1] in what else m[0], words).split())


def items(swap: dict, *, shape: str, shows: str, photo: str | None = None, spoken: str = "", voice: str | None = None, asset: str | None = None) -> list[dict]:
    """The items of the Plan that make this shot. The last of them is the shot, under the swap's own name."""
    make, name, said = swap["make"], swap["id"], rules()
    models, wanted = said["models"], said["resolution"]
    if make["is"] == "shot":
        first, seconds = f"{name}-first", make["seconds"]
        return [{"id": first, "job": "image", "shape": shape, "model": models["still"], "source_image": photo, "pick": True,
                 "seen": _filled(said["still"], scene=make["scene"], shows=shows, body=said["hand" if _BODY.search(shows) else "nobody"])},
                {"id": name, "job": "video", "shape": shape, "model": models["clip"], "resolution": wanted["clip"], "seconds": seconds, "frame": first,
                 "shots": [{"seconds": seconds, "seen": _filled(said["clip"], shows=shows), "camera": make.get("camera", said["camera"])}]}]
    heard, face = f"{name}-voice", f"{name}-face"
    return [{"id": heard, "job": "voice", "text": spoken, "voice_id": voice or make["voice"], **({"delivery": make["delivery"]} if "delivery" in make else {})},
            *([] if asset else [{"id": face, "job": "image", "shape": shape, "model": models["face"], "pick": True, "include_moodboard": False, "seen": _filled(said["face"], scene=make["scene"], shows=shows)}]),
            {"id": name, "job": "presenter", "shape": shape, "model": models["speaker"], "resolution": wanted["speaker"], "audio_ref": heard,
             **({"asset": asset} if asset else {"frame": face}), "seconds": max(3, math.ceil(len(swaps.unmarked(spoken)) / SPOKEN)), "motion_prompt": _filled(said["speaks"])}]


def answer(swap: dict, value: dict, at: str, *, shape: str, photo: str | None, spoken: str | None) -> tuple[dict | None, dict | None]:
    """A person's answer for a shot that is made, as `swaps.swapped` takes it, or the fault that asks for what is missing.

    `value` is what they gave for this one: `shows` (what is seen in it), and for a speaker `voice` or `asset`. `photo` is
    their photo in the Account folder, and `spoken` the words of the speaker."""
    make, name, speaker = swap["make"], swap["id"], swap["make"]["is"] == "speaker"
    known = ("shows", "voice", "asset") if speaker else ("make", "shows")
    if speaker and "make" in value:
        return None, fault("rights", at, "a photo of a real person speaks only with their Consent", value["make"],
                           "Leave `make` out for an invented speaker. For the person's own face record their Consent with `cast` (`action: consent`), make them a Cast member of this film's "
                           f"Board, and give {{\"asset\": \"<their id>\"}}. Or let them film themselves: {swap['ask']}")
    shows = value.get("shows", make.get("shows"))
    if (odd := set(value) - set(known)) or any(not isinstance(one, str) or not one.strip() for one in value.values()) or not shows:
        return None, fault("shape", at, f"`{name}` is made from what is seen in it" + (f" ({', '.join(sorted(odd))} is none of {', '.join(known)})" if odd else ", in one sentence"), value or None,
                           f"{make['ask']} Give it as {{\"shows\": \"...\"}}. Or give a file of their own: {swap['ask']}")
    if len(shows) > MOST:
        return None, fault("shape", at, f"what is seen fits in one sentence of at most {MOST} characters, and this has {len(shows)}", shows, "Say one thing that happens, and leave the rest out.")
    if not speaker and not photo:
        return None, fault("missing", at, f"`{name}` is made from a photo of the product, and none is given", value,
                           "Give the path of the person's photo as `make_from` beside `swap`, for every shot, or as `make` in this one.")
    if speaker and not spoken:
        return None, fault("missing", at, f"the speaker says what `{make['says']}` holds, and nothing is given there", None, f"Give `{make['says']}` too.")
    built = items(swap, shape=shape, shows=shows.strip(), photo=photo, spoken=spoken or "", voice=value.get("voice"), asset=value.get("asset"))
    return {**({} if speaker else {"make": photo}), "shows": shows.strip(), **{k: value[k] for k in ("voice", "asset") if k in value},
            "name": name, "items": built, **({"heard": built[0]["id"]} if speaker else {}), **({"set": make["set"]} if "set" in make else {})}, None


def usd(made: list[dict]) -> float | None:
    """What these items cost by the price tables, before there is a Plan. The Estimate reads the live prices. None where a host's own
    registry does not have one of the models: a film is listed without a price then."""
    whole = 0.0
    for item in made:
        record = data.model(item.get("model") or ((data.registry().get("tasks") or {}).get("voice.speak") or {}).get("default", ""))
        if record is None:
            return None
        adapter = data.adapter(record)
        job = {"prompt": swaps.unmarked(item.get("text", "")), "pictures": [], **{k: item[k] for k in ("shape", "seconds", "resolution") if k in item}, **({"pending_pictures": 1} if item.get("source_image") else {})}
        whole += adapter.cost(record, adapter.prepare(record, job))["usd"]
    return round(whole, 4)


def about(swap: dict, film: dict) -> float | None:
    """What a made shot costs by the price tables, for the list of questions. None when it costs nothing of its own."""
    make = swap["make"]
    if make["is"] not in ("shot", "speaker"):
        return None
    words = next((swaps.now(film["plan"], one) for one in film["record"]["swap"] if one["id"] == make.get("says")), "")
    return usd(items(swap, shape=shape_of(film["plan"]), shows=make.get("shows", ""), photo="x.jpg", spoken=str(words)))


def shape_of(plan: dict) -> str:
    return _shape(plan["sizes"][0])


@functools.lru_cache(maxsize=32)
def _shape(size: str) -> str:     # the list of films asks for it at every shot, and each look reads all sizes anew
    return (frames.size(size) or {"shape": ""})["shape"]


def told(given: dict, rows: list[dict]) -> list[dict]:
    """Each made shot of an Estimate with its price: what the person says yes to, one line for each."""
    out = []
    for name, one in given.items():
        if isinstance(one, dict) and one.get("items"):
            mine = {item["id"] for item in one["items"]}
            sum_ = round(sum(float(row.get("usd") or 0.0) for row in rows if row["item"] in mine), 4)
            out.append({"swap": name, "shows": one["shows"], "items": sorted(mine), "usd": sum_, "price": f"${sum_:.2f}"})
    return out


# --- the gate --------------------------------------------------------------------------------------------

def faults(record: dict, plan: dict, texts: dict[str, str]) -> list[str]:
    """What is wrong with the way in which a film says that its shots are made."""
    out, models = [], rules()["models"]
    by_id, ids = {s["id"]: s for s in record["swap"]}, {i.get("id") for i in plan["items"]}
    lengths = data.model(models["clip"])["makes"]["seconds"]
    for swap in record["swap"]:
        if (make := swap.get("make")) is None:
            continue
        where, kind = f"`swap.{swap['id']}.make`", make["is"]
        mine = [f"{where}: a {kind} needs `{key}`" for key in NEEDS[kind] if key not in make]
        if swap["takes"] != ("clip" if kind in ("shot", "speaker") else "photo"):
            mine.append(f"{where}: `is: {kind}` stands at a swap that takes {'a clip' if kind in ('shot', 'speaker') else 'a photo'}, and this takes {swap['takes']}")
        mine += [f"{where}: `{key}` holds {found}, and only `make.yaml` has places to fill" for key, text in make.items() if isinstance(text, str) for found in re.findall(r"\{\w*\}", text)]
        if kind == "shot" and "seconds" in make:
            if make["seconds"] < swap.get("seconds", 0):
                mine.append(f"{where}: it lasts {make['seconds']} s, and the film uses {swap['seconds']:g} s of it")
            if make["seconds"] not in lengths:
                mine.append(f"{where}: {models['clip']} makes {', '.join(map(str, lengths))} s, and not {make['seconds']}")
        if kind == "still" and by_id.get(make.get("of"), {}).get("make", {}).get("is") != "shot":
            mine.append(f"{where}: `of` names a swap whose shot is made, and `{make.get('of')}` is none")
        if kind == "speaker" and by_id.get(make.get("says"), {}).get("takes") != "words":
            mine.append(f"{where}: `says` names the swap that holds the spoken words, and `{make.get('says')}` is none")
        if kind in ("shot", "speaker"):
            mine += [f"{where}: {name} shows this file by itself, and a made shot stands only in the edit" for spot in swap["at"] for name, text in texts.items() if spot.get("media", " ") in text]
            mine += [f"{where}: it can stand only at `media`" for spot in swap["at"] if "media" not in spot]
            if not mine and (taken := ids & {i["id"] for i in items(swap, shape="9:16", shows="", photo="")}):
                mine.append(f"{where}: the Plan has an item `{sorted(taken)[0]}` already, and the shot makes one of this name. Give the swap another id")
        out += mine
    return out


def invented(record: dict, plan: dict, given: dict) -> dict:
    """An answer for each shot that can be made, for a check of the places: every one is made, and none is a file."""
    out = {}
    for swap in record["swap"]:
        make = swap.get("make", {})
        if make.get("is") in ("shot", "speaker"):
            words = given.get(make.get("says"), "")
            made, _ = answer(swap, {"shows": "A hand puts it down."}, swap["id"], shape=shape_of(plan), photo="inbox/own.jpg", spoken=words)
            out[swap["id"]] = made
    return out
