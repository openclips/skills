"""The storyboard: one page that a person reads before the film is made. Each spoken line is a row, with a
still of the film at that moment, the words and pictures on the screen, and the sounds. Where nobody speaks, each
change of picture is a row, and in a scene that never cuts each of its screens. A person says what to change by the
number of the row, and only that row changes.

The page is one file with its pictures inside. It opens from disk with the network off, loads nothing and
sends nothing: its one script gathers the notes that a person types, so that they can be copied to the agent.
Every text that a user gave is escaped before it is set."""
from __future__ import annotations

import re
from html import escape
from pathlib import Path

from core import files, lengths, swaps, timeline

LINE_WORDS, SHORT_LINE = 18, 5      # the longest line before it is parted, and the shortest that a part may be
SILENCE_S = 0.9                     # a stretch with no word that gets a row of its own
SETTLE_S = 0.9                      # how long a beat takes to stand still, so that its still shows it whole
MOST_ROWS = 200                     # a longer page is not read
_STOP = re.compile(r"[.!?…][\"”’)]*$")


def rows(tl: dict, words: list[dict], unread: list[tuple[float, float]] = (), *, pages: dict[str, str] | None = None) -> list[dict]:
    """The film in rows: a spoken line each, and each long stretch without words. `start_s` and `end_s` are seconds
    of the film. `edit_s` is where the same moment lies for the plan, whose `beats`, `visuals` and `sfx` count the
    seconds before `tight_cut`. `unread` is speech that the transcript has no words for, and `pages` holds the text of each scene."""
    tracks, film_s, cuts = tl["tracks"], float(tl["duration_s"]), tl.get("tight_cuts") or []
    screens = [one for one in tl.get("scenes") or lengths.scenes(tl)] if any(beat.get("screens") for beat in tracks.get("beats") or ()) else []
    spans = _lines(words, [float(p["at"]) for p in tl.get("recording") or ()])
    if spans:
        spans = _with_silence(spans, film_s)
    else:
        spans = [(one["start"], one["end"], "") for one in screens] or [(a, b, "") for a, b in _scenes(tracks, film_s)]
    out = []
    for n, (start, end, said) in enumerate(spans, 1):
        speaks = not said and any(min(b, end) - max(a, start) > 0.4 for a, b in unread)
        row = {"row": n, "start_s": round(start, 2), "end_s": round(end, 2),
               "edit_s": [timeline.time_before_cuts(start, cuts), timeline.time_before_cuts(end, cuts, ending=True)], "said": said,
               **({"unread": True} if speaks else {}),
               "on_screen": [*_card(tl, start, end), *_on_screen(tracks, start, end, tall=_tall(tl), screens=screens, pages=pages or {})], "sounds": _sounds(tracks.get("audio") or {}, start, end),
               "still_s": next((round(sum(one["rests"]) / 2, 3) for one in screens if not said and "rests" in one and one["start"] == start), None) or _still_at(tracks, start, end, film_s)}
        row["is"] = files.digest([said, row["on_screen"], row["sounds"], _looks(tracks, start, end)])[:12]
        out.append(row)
    return out


def _lines(words: list[dict], cuts: list[float]) -> list[tuple[float, float, str]]:
    """Spoken lines: a sentence each. A long one is parted where it breathes. A transcript that hardly has a full
    stop is broken at pauses, and where the recording was cut."""
    if not words:
        return []
    stops = {i for i, w in enumerate(words) if _STOP.search(_text(w))}
    bare = len(stops) * 40 < len(words) and len(words) > SHORT_LINE
    ends, since = [], 0
    for i, w in enumerate(words):
        after = words[i + 1] if i + 1 < len(words) else None
        end = after is None or i in stops
        if not end and bare and i + 1 - since >= SHORT_LINE:
            end = float(after["start"]) - float(w["end"]) >= 0.45 or any(
                float(w["end"]) - 0.12 <= at <= float(after["start"]) + 0.12 for at in cuts)
        if end:
            ends.append((since, i))
            since = i + 1
    lines: list[tuple[int, int]] = []
    for a, b in ends:
        last = lines[-1] if lines else None
        if (last and last[1] - last[0] + 1 < SHORT_LINE and b - last[0] + 1 <= LINE_WORDS
                and float(words[a]["start"]) - float(words[last[1]]["end"]) < 0.6):   # "One page. Five answers." is one moment
            lines[-1] = (last[0], b)
        else:
            lines += _parted(words, a, b)
    return [(float(words[a]["start"]), float(words[b]["end"]), " ".join(_text(w) for w in words[a:b + 1])) for a, b in lines]


def _parted(words: list[dict], a: int, b: int) -> list[tuple[int, int]]:
    """A sentence of up to `LINE_WORDS` words whole, and a longer one in two parts or more: at a comma or a breath
    near the middle, never so that a few words are left over."""
    count = b - a + 1
    if count <= LINE_WORDS:
        return [(a, b)]

    def worth(i: int) -> float:
        breath = min(0.5, float(words[i + 1]["start"]) - float(words[i]["end"]))
        return abs((i - a + 1) / count - 0.5) - (0.35 if _text(words[i])[-1:] in ",;:" else 0.0) - 0.5 * max(0.0, breath)

    at = min(range(a + SHORT_LINE - 1, b - SHORT_LINE + 1), key=worth)
    return [*_parted(words, a, at), *_parted(words, at + 1, b)]


def _with_silence(lines: list[tuple[float, float, str]], film_s: float) -> list[tuple[float, float, str]]:
    """Each line lasts until the next one, unless nobody speaks for long: then that stretch is a row too."""
    out: list[tuple[float, float, str]] = []
    if lines[0][0] >= SILENCE_S:
        out.append((0.0, lines[0][0], ""))
    for i, (start, end, said) in enumerate(lines):
        until = lines[i + 1][0] if i + 1 < len(lines) else film_s
        start = 0.0 if i == 0 and not out else start
        if until - end >= SILENCE_S:
            out += [(start, end, said), (end, until, "")]
        else:
            out.append((start, until, said))
    return out


def _scenes(tracks: dict, film_s: float) -> list[tuple[float, float]]:
    """A film in which nobody speaks: a row for each change of picture."""
    card = tracks.get("end_card") or {}
    starts = sorted({0.0, *(float(x["start"]) for name in ("visuals", "beats") for x in tracks.get(name) or ()),
                     *([float(card["start"])] if card.get("enabled") else [])})
    kept = [starts[0]]
    for t in starts[1:]:
        if t - kept[-1] >= 0.6 and film_s - t >= 0.3:
            kept.append(t)
    return list(zip(kept, [*kept[1:], film_s]))


def _during(items, start: float, end: float) -> list[dict]:
    """What is on for long enough to be seen in the row: a seventh of it, or all that there is of the thing."""
    least, out = max(0.2, (end - start) / 7.0), []
    for x in items or ():
        a, b = float(x["start"]), float(x.get("end", x["start"]))
        if min(b, end) - max(a, start) >= min(least, max(0.01, (b - a) * 0.9)):
            out.append(x)
    return out


def _tall(tl: dict) -> bool:
    return int(tl["canvas"]["height"]) > int(tl["canvas"]["width"])


def _card(tl: dict, start: float, end: float) -> list[dict]:
    """The person of a wide film, who stands beside the graphics and is on no track: a framing span makes them
    fill the frame or leave it."""
    who = tl.get("presenter") or {}
    if _tall(tl) or not who.get("source"):
        return []
    card = tl["tracks"].get("end_card") or {}
    if card.get("enabled") and card.get("mode") in ("sheet", "fade_black", "kinetic_poster_close"):
        end = min(end, float(card["start"]))
    seen = {span["presenter"]: min(end, float(span["end"])) - max(start, float(span["start"])) for span in who.get("framing") or ()}
    if end - start < 0.4 or seen.get("off", 0.0) > (end - start) * 0.85:
        return []
    name = "Your recording" if tl.get("recording") else "The presenter"
    return [{"what": f"{name}, {'filling the screen' if seen.get('full', 0.0) > (end - start) / 2 else 'on the right'}", "text": ""}]


def _on_screen(tracks: dict, start: float, end: float, *, tall: bool, screens: list[dict], pages: dict[str, str]) -> list[dict]:
    """The pictures, then the words that are set over them, in the words of somebody who does not edit films."""
    out = []
    for v in _during(tracks.get("visuals"), start, end):
        framing = v.get("framing") if isinstance(v.get("framing"), dict) else {"shape": v.get("framing")}
        where = {"split": "above the graphic" if tall else "beside the graphic", "card": "in a small frame"}.get(str(framing.get("shape") or ""), "")
        scale = framing.get("scale")
        close = f"closer, {float(scale):g}x" if isinstance(scale, (int, float)) and abs(float(scale) - 1.0) > 0.01 else ""
        name = "Your recording" if v.get("recording") else f"{'Picture' if v.get('kind') == 'image' else 'Clip'} {Path(str(v.get('spoken_part') or v.get('source') or v['id'])).name}"
        out.append({"what": ", ".join(x for x in (name, where, close) if x), "text": ""})
    for b in _during(tracks.get("beats"), start, end):
        what = "Title" if b.get("device") in ("hook", "title") and not b.get("widget") else "Graphic"
        out.append({"what": f"Scene {Path(str(b['scene'])).stem.replace('-', ' ')}" if b.get("scene") else what,
                    "text": _beat_text(b) or _on_page(b, _during([one for one in screens if one["beats"][:1] == [b["id"]]], start, end), pages.get(b.get("scene") or "", ""))})
    card = tracks.get("end_card") or {}
    if card.get("enabled") and min(end, float(card["start"]) + float(card.get("duration_s") or 0.0)) - max(start, float(card["start"])) > 0.2:
        out.append({"what": "Closing screen", "text": " / ".join(str(card[k]) for k in ("headline", "cta", "address") if card.get(k))})
    return out


def _beat_text(beat: dict) -> str:
    """The words of a beat: its own fields, else what its widget was given to show."""
    said = [beat.get("kicker"), beat.get("headline"), beat.get("body"),
            *(i.get("text") or i.get("title") or i.get("label") if isinstance(i, dict) else i for i in beat.get("items") or ())]
    if not any(said):
        def strings(x):
            if isinstance(x, str):
                yield x
            elif isinstance(x, dict):
                for key, value in x.items():
                    if key not in ("mode", "theme", "variant", "silhouette", "align", "position", "accent", "color", "colour"):
                        yield from strings(value)
            elif isinstance(x, list):
                for value in x:
                    yield from strings(value)
            elif isinstance(x, (int, float)) and not isinstance(x, bool):
                yield f"{x:g}"
        said = list(strings(beat.get("widget_vars") or {}))
    return " / ".join(str(s).strip() for s in said if s and str(s).strip())


def _on_page(beat: dict, on: list[dict], page: str) -> str:
    """The words of a scene as its page holds them: all of them, or those of the screens that are `on` when it names its screens."""
    if not beat.get("screens"):
        return " / ".join(swaps.lines_shown(page))
    named, shows = swaps.named(page), {one["id"]: one["shows"] for one in beat["screens"]}
    return " / ".join(dict.fromkeys(words for one in on for name in shows.get(one["id"], ()) if name in named and (words := named[name][2])))


def _sounds(audio: dict, start: float, end: float) -> list[dict]:
    out = [{"at_s": round(at, 2), "what": re.sub(r"\s*\d+$", "", str(cue.get("kind") or Path(str(cue.get("file") or "sound")).stem).replace("-", " "))}
           for cue in audio.get("sfx") or () if start <= (at := float(cue.get("hit_at") if cue.get("hit_at") is not None else cue.get("at") or 0.0)) < end]
    if start == 0.0 and (audio.get("music_file") or audio.get("music_cues")):
        out.insert(0, {"at_s": 0.0, "what": "music starts"})
    return out


def _looks(tracks: dict, start: float, end: float) -> list:
    """What decides how the row looks, in seconds from its own start: a row that only moved in the film is the same."""
    kept = []
    for name in ("visuals", "beats"):
        for x in _during(tracks.get(name), start, end):
            kept.append({k: v for k, v in x.items() if k not in ("id", "start", "end", "duration_s", "in_s", "out_s", "anchor", "sha256", "screens", "clock")}
                        | {"from": round(max(0.0, float(x["start"]) - start), 1), "to": round(min(end, float(x["end"])) - start, 1)})
    return kept


def _still_at(tracks: dict, start: float, end: float, film_s: float) -> float:
    """The moment that shows the row best: when the last graphic that comes in has settled, else the middle."""
    inside = [float(b["start"]) for b in _during(tracks.get("beats"), start, end) if float(b["start"]) >= start - 0.05]
    at = max(inside) + SETTLE_S if inside else (start + end) / 2.0
    for b in _during(tracks.get("beats"), start, end):   # never after it has left again
        at = min(at, max(start, float(b["end"]) - 0.25)) if float(b["start"]) <= at else at
    return round(min(max(at, start + 0.05), end - 0.05, film_s - 0.05), 3)


def _text(word: dict) -> str:
    return str(word.get("word") or word.get("text") or "").strip()


# --- the page -----------------------------------------------------------------------------------

LOOK = """
:root{color-scheme:light dark;--ground:#f4f3f0;--card:#fff;--line:#dedbd4;--ink:#17181b;--soft:#666a72;--hot:#b4431c;--hot-ink:#fff}
@media(prefers-color-scheme:dark){:root{--ground:#0f1114;--card:#191c21;--line:#2a2f37;--ink:#f2f3f5;--soft:#a3a9b3;--hot:#ff9466;--hot-ink:#17181b}}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font:17px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
"""   # the colours and the type of every page that a person is shown: `core/preview_page.py` has them too

_CSS = LOOK + """
main{max-width:980px;margin:0 auto;padding:40px 20px 120px}
h1{font-size:clamp(28px,5vw,40px);line-height:1.12;letter-spacing:-.02em;margin:0 0 8px;text-wrap:balance;overflow-wrap:anywhere}
.lead{margin:0 0 10px;max-width:60ch;font-size:19px}
.facts{color:var(--soft);margin:0 0 32px;max-width:62ch}
ol{list-style:none;margin:0;padding:0;display:grid;gap:16px}
li{background:var(--card);border:1px solid var(--line);border-radius:16px;display:grid;grid-template-columns:var(--shot) minmax(0,1fr);overflow:hidden}
li img{display:block;width:100%;height:auto;align-self:start;background:#000}
.body{padding:16px 22px 18px;display:flex;flex-direction:column;gap:10px;min-width:0}
.when{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:baseline;color:var(--soft);font-size:15px;font-variant-numeric:tabular-nums}
.when b{color:var(--ink);font-size:17px}
.when em{font-style:normal;color:var(--hot);font-weight:600}
.said{margin:0;font-size:clamp(20px,2.6vw,25px);line-height:1.3;letter-spacing:-.01em;font-weight:600;text-wrap:pretty;overflow-wrap:anywhere}
.said.none{color:var(--soft);font-weight:400}
dl{margin:0;display:grid;grid-template-columns:auto minmax(0,1fr);gap:4px 14px;font-size:16px}
dt{color:var(--soft)}dd{margin:0;overflow-wrap:anywhere}
dd q{quotes:none;font-weight:600}
textarea{width:100%;min-height:46px;margin-top:auto;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--ground);color:var(--ink);font:inherit;resize:vertical;field-sizing:content}
textarea:focus-visible,button:focus-visible{outline:2px solid var(--hot);outline-offset:2px}
.bar{position:fixed;inset:auto 0 0;background:var(--card);border-top:1px solid var(--line);padding:12px 20px calc(12px + env(safe-area-inset-bottom))}
.bar div{max-width:940px;margin:0 auto;display:flex;gap:16px;align-items:center;justify-content:space-between}
button{font:inherit;font-weight:600;border:0;border-radius:999px;padding:11px 22px;background:var(--hot);color:var(--hot-ink);cursor:pointer;white-space:nowrap}
button:disabled{background:var(--line);color:var(--soft);cursor:default}
@media(max-width:640px){li.tall{grid-template-columns:112px minmax(0,1fr)}li.wide{grid-template-columns:minmax(0,1fr)}.body{padding:14px 16px 16px}main{padding-top:28px}dl{grid-template-columns:minmax(0,1fr);gap:0}dt{margin-top:6px;font-size:14px}}
"""

_JS = """
const notes=[...document.querySelectorAll('textarea')],go=document.querySelector('button'),say=document.querySelector('#count');
const written=()=>notes.filter(n=>n.value.trim());
const text=()=>'Storyboard notes. Change only these rows:\\n'+written().map(n=>'Row '+n.dataset.row+' ('+n.dataset.at+'): '+n.value.trim()).join('\\n');
const show=()=>{const n=written().length;go.disabled=!n;say.textContent=n?n+(n===1?' note':' notes'):'All good? Tell your agent to make the video.'};
notes.forEach(n=>n.addEventListener('input',show));
go.addEventListener('click',async()=>{const t=text();try{await navigator.clipboard.writeText(t)}catch{const a=document.createElement('textarea');a.value=t;document.body.append(a);a.select();document.execCommand('copy');a.remove()}
go.textContent='Copied';say.textContent='Paste the notes into the chat with your agent.';setTimeout(()=>{go.textContent='Copy notes';show()},4000)});
show();
"""


def page(title: str, tl: dict, board: list[dict], stills: dict[int, str], *, takes: list[dict], changed: list[int], uncut_s: float | None,
         whole: int = 0) -> str:
    """The whole page. `stills` maps a row to its picture as a data address, `changed` names the rows that are new
    since the last storyboard of this Run, and `whole` is how many rows the film has."""
    shape = "tall" if _tall(tl) else "wide"
    film_s = float(tl["duration_s"])
    facts = [f"{title}: {film_s:.0f} seconds" if film_s < 100 else f"{title}: {_clock(film_s)} minutes"]
    if uncut_s and uncut_s - film_s > 0.5:
        facts.append(f"{uncut_s:.0f} seconds of recording, without the pauses and repeated lines")
    if len(board) < whole:
        facts.append(f"this page ends at {_clock(board[-1]['end_s'])}, after {len(board)} of {whole} rows")
    if changed:
        facts.append(f"row{'s' if len(changed) > 1 else ''} {', '.join(map(str, changed))} changed since you last looked")
    body = "\n".join(_row(r, shape, stills.get(r["row"]), [t for t in takes if r["start_s"] - 0.05 <= t["at_s"] < r["end_s"]],
                          r["row"] in changed) for r in board)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<meta name="referrer" content="no-referrer">
<title>{escape(title)}: check the video</title>
<style>:root{{--shot:{'152px' if shape == 'tall' else 'minmax(0,46%)'}}}{_CSS}</style>
</head>
<body>
<main>
<h1>Check your video before it is made</h1>
<p class="lead">Write under a row what should change, press Copy notes, and paste them into the chat with your agent. Only those rows will change.</p>
<p class="facts">{escape('. '.join(f[:1].upper() + f[1:] for f in facts))}.</p>
<ol>
{body}
</ol>
</main>
<div class="bar"><div><span id="count" role="status"></span><button type="button" disabled>Copy notes</button></div></div>
<script>{_JS}</script>
</body>
</html>
"""


def _row(row: dict, shape: str, still: str | None, takes: list[dict], changed: bool) -> str:
    n, at = row["row"], f"{_clock(row['start_s'])} to {_clock(row['end_s'])}"
    seen = "<br>".join(escape(x["what"]) + (f": <q>{escape(x['text'])}</q>" if x["text"] else "") for x in row["on_screen"]) or "Nothing"
    facts = [("On screen", seen)]
    if row["sounds"]:
        facts.append(("Sound", escape(", ".join(f"{s['what']} at {_clock(s['at_s'], tenths=True)}" for s in row["sounds"]))))
    for take in takes:
        said = "twice" if len(take["kept"]) + len(take["left_out"]) == 2 else f"{len(take['kept']) + len(take['left_out'])} times"
        kept = " and ".join(_clock(t["filmed_s"], tenths=True) for t in take["kept"])
        others = "".join(f'<br>{_clock(t["filmed_s"], tenths=True)} <q>{escape(t["said"])}</q>' for t in take["left_out"])
        facts.append(("Said again", f"You said this {said}. The video has the one at {kept} of your recording and leaves out:{others}"))
    said = (f'<p class="said">{escape(row["said"])}</p>' if row["said"] else
            '<p class="said none">Somebody speaks here, and it was not written down</p>' if row.get("unread") else
            '<p class="said none">Nobody speaks</p>')
    picture = f'<img src="{still}" alt="Row {n}: {escape(row["said"] or "no words")}" loading="lazy">' if still else "<div></div>"
    return (f'<li class="{shape}" id="row-{n}">{picture}<div class="body"><div class="when"><b>{n}</b><span>{at}</span>'
            f'{"<em>Changed</em>" if changed else ""}</div>{said}<dl>'
            + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in facts)
            + f'</dl><textarea rows="1" data-row="{n}" data-at="{at}" aria-label="Note for row {n}" placeholder="What should change here?"></textarea></div></li>')


def _clock(t: float, *, tenths: bool = False) -> str:
    """Minutes and seconds, to the nearest second or tenth, so that rows that meet show one time."""
    count = int(t * 10 + 0.5) if tenths else int(t + 0.5) * 10
    return f"{count // 600}:{count // 10 % 60:02d}" + (f".{count % 10}" if tenths else "")
