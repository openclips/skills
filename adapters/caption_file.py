"""An SRT file that a person has changed, taken back: its words and its lines, with the times of the words that were heard.
So any phrase can be set right, a comma as well as a name, and nothing is heard or paid again."""
from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path

from adapters import caption_words, given

KNOWN = 0.5        # the share of the words of a file that have to be the ones of this video
MOST_LINES = 3
_TIME = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})")


def read(named: str) -> list[dict]:
    """The captions of an SRT file: `start`, `end` and `lines`, each a list of words."""
    path = Path(named).expanduser()
    how = "Give the .srt file that came with the video, with the words changed and the rest as it was."
    if not path.is_file():
        raise given.Unusable(f"the file of `--words` is not there ({named})", how)
    if path.stat().st_size > 5_000_000:
        raise given.Unusable("the file of `--words` is no SRT file", how)
    try:
        text = unicodedata.normalize("NFC", path.read_bytes().decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise given.Unusable("the file of `--words` is not saved as UTF-8", "Save it again with the encoding UTF-8.") from None
    out: list[dict] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if stamp := _TIME.search(line):
            a, b = (int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000 for h, m, s, ms in (stamp.groups()[:4], stamp.groups()[4:]))
            if out and out[-1]["lines"] and len(out[-1]["lines"][-1]) == 1 and out[-1]["lines"][-1][0].isdigit() and out[-1]["open"]:
                out[-1]["lines"].pop()   # the number of this caption, which no empty line parted from the one before
            out.append({"start": a, "end": b, "lines": [], "open": True})
        elif not line.strip():
            if out:
                out[-1]["open"] = False
        elif out and (out[-1]["open"] or not line.strip().isdigit()):
            out[-1]["lines"].append(re.sub(r"</?[a-z][^>]*>|\{\\[^}]*\}", "", line).split())
    out = [{**one, "lines": [line for line in one["lines"] if line]} for one in out]
    out = [{key: one[key] for key in ("start", "end", "lines")} for one in out if one["lines"]]
    if not out:
        raise given.Unusable("the file of `--words` holds no captions", how)
    if any(b["start"] < a["start"] for a, b in zip(out, out[1:])):
        raise given.Unusable("the captions of `--words` do not follow each other in time", "Leave the times and the order as they were, and change only the words.")
    if long := next((one for one in out if len(one["lines"]) > MOST_LINES), None):
        raise given.Unusable(f"a caption of `--words` has {len(long['lines'])} lines, at {long['start']:.0f} s", f"Give it at most {MOST_LINES}, or make two captions of it.")
    return out


APART_S = 0.75     # a time in the file that is further than this from the voice was changed by a person: a caption moves less by itself


def differs(heard: list[dict], file: list[dict], language: str | None = None) -> dict:
    """What a person may not have meant when they changed a file: `gone`, the words that are said and stand in no caption any
    more, with their time, and `moved`, the captions whose times were changed, which are not used."""
    texts = [word for one in file for line in one["lines"] for word in line]
    key = lambda word: caption_words._key(word, language, True) or word   # noqa: E731
    match = difflib.SequenceMatcher(None, [key(w["word"]) for w in heard], [key(word) for word in texts], autojunk=False)
    gone = [{"at": heard[a]["start"], "words": " ".join(w["word"] for w in heard[a:b])} for tag, a, b, _, _ in match.get_opcodes() if tag == "delete" and (b - a >= 2 or any(c.isdigit() for w in heard[a:b] for c in w["word"]))]   # one small word can be meant, and a number is told
    times = {block.b + n: heard[block.a + n]["start"] for block in match.get_matching_blocks() for n in range(block.size)}
    moved, at = [], 0
    for one in file:
        if at in times and abs(one["start"] - times[at]) > APART_S:
            moved.append({"at": times[at], "file": one["start"]})
        at += sum(map(len, one["lines"]))
    return {"gone": gone, "moved": moved}


def merged(heard: list[dict], file: list[dict], language: str | None = None) -> list[dict]:
    """The captions of the file with the times of the speech. A word that was heard keeps its time, and changed or new words
    share the time between the ones around them. The lines and the captions are the file's own."""
    texts = [(word, n) for n, one in enumerate(file) for line in one["lines"] for word in line]
    key = lambda word: caption_words._key(word, language, True) or word   # noqa: E731
    match = difflib.SequenceMatcher(None, [key(w["word"]) for w in heard], [key(word) for word, _ in texts], autojunk=False)
    same = sum(block.size for block in match.get_matching_blocks())
    if same < KNOWN * min(len(texts), len(heard)) or not heard:
        raise given.Unusable("the words of `--words` are not the ones that are said in this video",
                             "Give the .srt file that came with this very video. It corrects words, and cannot hold a translation.")
    words: list[dict] = []
    for tag, a, b, c, d in match.get_opcodes():
        if tag == "equal":
            words += [{"word": word, "start": heard[a + n]["start"], "end": heard[a + n]["end"]} for n, (word, _) in enumerate(texts[c:d])]
        elif d > c:
            before, after = heard[a - 1]["end"] if a else 0.0, heard[b]["start"] if b < len(heard) else float("inf")
            if b > a:
                start, end = heard[a]["start"], heard[b - 1]["end"]
            else:   # words that nobody heard: the file says about when
                start = max(before, min(file[texts[c][1]]["start"], after))
                end = min(after, max(start, file[texts[d - 1][1]]["end"]))
            if end - start < 0.08 * (d - c):   # no room: it takes some from the words around it
                end = min(after, start + 0.2 * (d - c)) if after > start else start
            whole, done = sum(len(word) + 1 for word, _ in texts[c:d]), 0
            for word, _ in texts[c:d]:
                at = start + (end - start) * done / whole
                done += len(word) + 1
                words.append({"word": word, "start": round(at, 3), "end": round(max(at + 0.02, start + (end - start) * done / whole), 3)})
    words = caption_words.going_on(words)
    out, at = [], 0
    for one in file:
        count = sum(map(len, one["lines"]))
        mine, at = words[at:at + count], at + count
        out.append({"words": mine, "given": True, "lines": one["lines"]})
    for a, b in zip(words, words[1:]):
        b["start"] = max(a["start"], b["start"])
        b["end"] = max(b["start"] + 0.02, b["end"])
    for one in out:   # what is drawn has no comma or full stop at its end, as in every caption
        shown, k = caption_words.shown(one["words"]), 0
        lines = []
        for line in one["lines"]:
            lines.append(shown[k:k + len(line)])
            k += len(line)
        one["lines"] = lines
    return caption_words.timed(out)
