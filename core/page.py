"""The board page: one file that a person opens in a browser, from disk, with the network off.

It is read-only: it holds no script and no form, and it loads nothing but the board's own
pictures. Every text that a user gave is escaped before it is set. The page is written from the
board's view alone, so the same board always gives the same page. A candidate stands on it with
its fingerprint, its exact prompt and its cost, and with the words that carry a decision to
the agent: the page itself writes nothing.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

from core import files, jobs
from core.workspace import Workspace

_CSS = """
:root{color-scheme:dark;--ground:#0f1114;--card:#191c21;--line:#2a2f37;--ink:#f2f3f5;--soft:#a3a9b3;
--approved:#3ecf8e;--draft:#f5b84b;--stale:#ff6b6b}
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:32px 20px 64px}
header{display:flex;flex-wrap:wrap;align-items:baseline;gap:12px;margin-bottom:8px}
h1{font-size:34px;line-height:1.15;margin:0;overflow-wrap:anywhere}
h2{font-size:14px;letter-spacing:.08em;text-transform:uppercase;color:var(--soft);margin:40px 0 14px}
.id,.code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--soft)}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;border:1px solid currentColor;font-size:13px;font-weight:600}
.approved{color:var(--approved)}.draft{color:var(--draft)}.stale{color:var(--stale)}
.rights{color:var(--soft)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
.card .text{padding:14px 16px 16px}
.card h3{font-size:18px;margin:0 0 6px;overflow-wrap:anywhere}
.card p{margin:6px 0 0;color:var(--soft);overflow-wrap:anywhere}
.card img{display:block;width:100%;aspect-ratio:4/3;object-fit:cover;background:#000}
.card.item{grid-column:1/-1}
.take{border-top:1px solid var(--line);padding:16px;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px}
.take img{aspect-ratio:1/1;object-fit:contain;border-radius:10px}
.take pre{margin:8px 0 0;padding:12px;background:var(--ground);border:1px solid var(--line);border-radius:10px;color:var(--ink);font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.take .say{color:var(--ink)}
.words h4{margin:12px 0 2px;font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:var(--soft)}
.words p{color:var(--ink);margin:0}
.trio{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:12px}
.trio figure{margin:0}.trio figcaption{font-size:13px;color:var(--soft);margin-top:4px}
.trio img{aspect-ratio:1/1;object-fit:cover;border-radius:8px}
.warn{color:var(--draft)}.fault{color:var(--stale)}
@media(max-width:700px){.trio{grid-template-columns:minmax(0,1fr)}}
@media(max-width:700px){.take{grid-template-columns:minmax(0,1fr)}}
.card .nopicture{display:flex;align-items:center;justify-content:center;aspect-ratio:4/3;background:#000;color:var(--soft);padding:16px;text-align:center}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.empty{color:var(--soft)}
footer{margin-top:48px;color:var(--soft);font-size:14px}
"""
# A browser shows these kinds from disk. Another kind gets its name and no picture.
_SHOWN = (".jpg", ".png", ".webp")


def file(ws: Workspace, board_id: str) -> Path:
    return ws.path("boards", board_id, "page", "index.html")


def current(ws: Workspace, view: dict) -> bool:
    """Whether the page on disk shows the board as it is now."""
    path = file(ws, view["board"]["id"])
    return path.is_file() and path.read_bytes() == render(view).encode()


def render(view: dict) -> str:
    """The whole page, from one board's view."""
    board = view["board"]
    items = "\n".join(_style(i, board["id"]) if i["id"] == files.STYLE and (i["rounds"] or i["learned"]) else
                      _exact(i, board["id"]) if i.get("kind") == files.EXACT else _item(i, board["id"])
                      for i in view["items"])
    references = "\n".join(_reference(r) for r in view["references"]) or \
        '<p class="empty">No reference has been added yet.</p>'
    count = len(view["references"])
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
<meta name="referrer" content="no-referrer">
<title>{escape(board["name"])}</title>
<style>{_CSS}</style>
</head>
<body>
<main>
<header>
<h1>{escape(board["name"])}</h1>
<span class="badge {escape(board["state"])}">{escape(board["state"])}</span>
</header>
<div class="id">{escape(board["id"])}</div>
{_money(view["money"])}
<h2>Items</h2>
<section class="grid">
{items}
</section>
<h2>References ({count})</h2>
<section class="grid">
{references}
</section>
<footer>This page only shows the board. A decision is given to the agent in words.</footer>
</main>
</body>
</html>
"""


def _item(item: dict, board_id: str) -> str:
    takes = "\n".join(_candidate(item, c, board_id) for c in item["candidates"])
    job = item["job"]
    waits = f"""<p>{escape(job["kind"])} {escape(job["take"])}: {escape(job["state"])}{escape(". " + job["error"] if job["error"] else "")}</p>""" if job else ""
    line = f'<p>Its line in every prompt: <span class="say">{escape(item["line"])}</span></p>' if item.get("line") else ""
    real = "" if item.get("real") is None else \
        f"<p>A real person, with the consent of {escape(item['person'] or 'nobody')}</p>" if item["real"] else "<p>An invented figure</p>"
    shown = f"<p>Identity pictures: {escape(', '.join(item['identity']))}</p>" if item.get("identity") else ""
    return f"""<article class="card{" item" if item["candidates"] else ""}"><div class="text">
<div class="row"><h3>{escape(item["id"])}</h3><span class="badge {escape(item["state"])}">{escape(item["state"])}</span><span class="code">{escape(item.get("kind", ""))}</span></div>
<p>{escape(item["title"])}</p>
<p>{escape(item["why"])}</p>{waits}{line}{real}{shown}
<p class="code">{escape(item["seen"])}</p>
</div>{takes}</article>"""


def _exact(item: dict, board_id: str) -> str:
    """An exact file: shown as it is kept, with whose it is. No model draws it."""
    src = escape("../" + item["file"].removeprefix(f"boards/{board_id}/"), quote=True)
    picture = f'<img src="{src}" alt="{escape(item["id"])}" loading="lazy">' if item["file"].endswith((*_SHOWN, ".svg")) else \
        f'<div class="nopicture">{escape(item["id"])}<br>A browser cannot show this kind of picture.</div>'
    return f"""<article class="card">{picture}<div class="text">
<div class="row"><h3>{escape(item["id"])}</h3><span class="badge {escape(item["state"])}">{escape(item["state"])}</span><span class="code">exact file</span></div>
<p>{escape(item["title"])}: {escape(item["what"])}</p>
<p>{escape(item["why"])}</p>
<div class="row"><span class="badge rights">{escape(item["rights"])}</span><span class="code">{escape(item["seen"])}</span></div>
</div></article>"""


def _candidate(item: dict, candidate: dict, board_id: str) -> str:
    """One picture that a model made, with what was sent for it, what it cost, and the words
    that carry the person's decision on it to the agent."""
    name = escape(f"{item['id']} {candidate['take']}")
    src = escape("../" + candidate["file"].removeprefix(f"boards/{board_id}/"), quote=True)
    picture = f'<img src="{src}" alt="{name}" loading="lazy">' if candidate["file"].endswith(_SHOWN) else \
        f'<div class="nopicture">{name}<br>A browser cannot show this kind of picture.</div>'
    decided = f'<span class="badge {"approved" if candidate["decision"] == "approve" else "draft"}">{escape(candidate["decision"])}</span>' \
        if candidate["decision"] else ""
    lb_info = candidate.get("letterbox") if isinstance(candidate.get("letterbox"), dict) else None
    flagged_badge = '<span class="badge stale">letterbox flagged</span>' if candidate.get("flagged") else ""
    flagged_note = f'<p class="warn">Flagged before approval: {escape(str(lb_info.get("reason") or "near-black letterbox band detected"))} — redo with border-free framing.</p>' \
        if (candidate.get("flagged") and lb_info) else ""
    target = escape(f"{item['id']}@{candidate['seen']}")
    return f"""<section class="take">{picture}<div>
<div class="row"><span class="code">{escape(candidate["take"])}</span><span class="code">{escape(candidate["seen"])}</span>{decided}{flagged_badge}</div>
{flagged_note}<p>{escape(candidate["model"])} · {escape(jobs.dollars(candidate["usd"]))} ({escape(candidate["basis"])} price) · {escape(candidate["job"])}</p>{_drawn_in(candidate)}{_sent(candidate)}
<p class="say">To decide, say to the agent: approve {target}, or: redo {target}, and what should change.</p>
<p>The prompt, as it was sent:</p>
<pre>{escape(candidate["prompt"])}</pre>
</div></section>"""


def _drawn_in(candidate: dict) -> str:
    """The style that a take was drawn in, when it kept it, and whether the board takes it now."""
    if not candidate.get("style"):
        return ""
    now = "the board's style now" if candidate["in_style_now"] else "another style than the board's now"
    return f'<p>Drawn in the style {escape(candidate["style"])}: {now}</p>'


def _sent(candidate: dict) -> str:
    """The files of the workspace that went with the request, in the order in which they were bound."""
    if not candidate.get("sent"):
        return ""
    return f"<p>Sent with it, in order: {escape(', '.join(name.rsplit('/', 1)[-1] for name in candidate['sent']))}</p>"


def _style(item: dict, board_id: str) -> str:
    """The style: the words and the pictures that the board takes now, and each round of it, the
    newest first, with what it read, what it cost and the words that carry a decision on it."""
    words = _words(item["words"])
    kept = _trio([{"subject": p["file"].rsplit("/", 1)[-1], "file": p["file"]} for p in item["pictures"]], board_id)
    rounds = "\n".join(_round(item, r, board_id) for r in reversed(item["rounds"]))
    return f"""<article class="card item"><div class="text">
<div class="row"><h3>{escape(item["id"])}</h3><span class="badge {escape(item["state"])}">{escape(item["state"])}</span></div>
<p>{escape(item["title"])}</p>
<p>{escape(item["why"])}</p>
<p class="code">{escape(item["seen"])}</p>
<div class="words">{words}</div>{kept}
</div>{rounds}</article>"""


def _round(item: dict, rnd: dict, board_id: str) -> str:
    target = escape(f"{item['id']}@{rnd['seen']}")
    decided = next((c["decision"] for c in item["candidates"] if c["round"] == rnd["round"] and c["decision"]), None)
    badge = f'<span class="badge {"approved" if decided == "approve" else "draft"}">{escape(decided)}</span>' if decided else ""
    say = f'<p class="say">To decide, say to the agent: approve {target}, or: redo {target}, and what should change.</p>' \
        if rnd["state"] == "done" else ""
    given = f"<p>The person's words: {escape(rnd['words_given'])}</p>" if rnd["words_given"] else ""
    redo = f"<p>It changes round {rnd['redo']['round']}, after the person said: {escape(rnd['redo']['said'])}</p>" if rnd["redo"] else ""
    read = rnd["reading"]
    by = f"<p>Written by {escape(read['model'])} · {escape(jobs.dollars(read['usd'] or read['held_usd']))} " \
         f"({escape(read['basis'] or 'held')}) · {escape(read['id'])}</p>" if read else ""
    notes = "".join(f'<p class="warn">{escape(w)}</p>' for w in rnd["warnings"]) + \
        "".join(f'<p class="fault">{escape(e["field"] or "style")}: {escape(e["rule"])} ({escape(str(e["got"]))}). '
                f'{escape(e["fix"])}</p>' for e in rnd["errors"])
    prompts = "".join(f"<p>The prompt of the {escape(p['subject'])}, as it was sent:</p><pre>{escape(p['prompt'])}</pre>"
                      for p in rnd["pictures"] if p["prompt"])
    return f"""<section class="take"><div>
<div class="row"><span class="code">round {rnd["round"]}</span><span class="badge {"approved" if rnd["state"] == "done" else "draft"}">{escape(rnd["state"])}</span><span class="code">{escape(rnd["seen"])}</span>{badge}</div>
<p>{escape(rnd["title"])}</p>
<p>{escape(rnd["why"])}</p>
<p>It read {len(rnd["references"])} reference(s): {escape(", ".join(rnd["references"]) or "none")} · {escape(jobs.dollars(rnd["usd"]))} in all</p>
{given}{redo}{by}{notes}{say}
<div class="words">{_words(rnd["words"])}</div>
</div><div>{_trio([p for p in rnd["pictures"] if p["file"]], board_id)}{prompts}</div></section>"""


def _words(words: str) -> str:
    """The parts of a style's words, each under its name."""
    out, name = [], None
    for line in words.splitlines():
        if line.startswith("## "):
            name = line[3:].strip()
            out.append(f"<h4>{escape(name)}</h4>")
        elif line.strip():
            out.append(f"<p>{escape(line)}</p>")
    return "".join(out)


def _trio(pictures: list[dict], board_id: str) -> str:
    if not pictures:
        return ""
    shown = "".join(f'<figure><img src="{escape("../" + p["file"].removeprefix(f"boards/{board_id}/"), quote=True)}" '
                    f'alt="{escape(p["subject"])}" loading="lazy"><figcaption>{escape(p["subject"])}'
                    f'{escape(" · " + p["model"]) if p.get("model") else ""}</figcaption></figure>' for p in pictures)
    return f'<div class="trio">{shown}</div>'


def _money(money: dict) -> str:
    """What the board has cost so far. A board that never paid says nothing."""
    if not any(money.values()):
        return ""
    held = f" · {jobs.dollars(money['held_usd'])} held" if money["held_usd"] else ""
    lost = f" · {jobs.dollars(money['uncertain_usd'])} uncertain" if money["uncertain_usd"] else ""
    return f'<div class="id">{jobs.dollars(money["spent_usd"])} spent{held}{lost}</div>'


def _reference(ref: dict) -> str:
    name = escape(ref["source"])
    src = escape("../" + ref["file"], quote=True)
    picture = f'<img src="{src}" alt="{name}" loading="lazy">' if ref["file"].endswith(_SHOWN) else \
        f'<div class="nopicture">{name}<br>A browser cannot show this kind of picture.</div>'
    note = f"<p>{escape(ref['note'])}</p>" if ref.get("note") else ""
    return f"""<article class="card">{picture}<div class="text">
<p>{name}</p>
<div class="row"><span class="badge rights">{escape(ref["rights"])}</span><span class="code">{escape(ref["id"])}</span><span class="code">shows {escape(ref["shows"])}</span></div>{note}
</div></article>"""
