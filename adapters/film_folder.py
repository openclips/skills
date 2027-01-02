"""A finished film as a folder that needs nothing of ours: the film, the page that it was drawn from with its scenes, fonts,
scripts, pictures and clips, its sound, and a small page that plays it in a browser.

The page is the one that the renderer draws. Three things change, because the folder goes to other people: what the page
knows of the Account is left out of it, photos and clips lose what a phone wrote into them, and no text names a folder of
this computer. Which files may go along is not decided here (`core/take_along.py`): `keep` answers that for each one."""
from __future__ import annotations

import html
import json
import re
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from adapters import audio, paths, personal, renderer, video_engine

PAGE, PLAYER, FILM, SOUND = "index.html", "play.html", "film.mp4", "sound.m4a"
_TEXTS = (".html", ".js", ".json", ".svg", ".css")

# It plays the page with the engine's own player. A browser gives a page no file of its own folder unless a server does.
_PLAY = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Film</title>
<style>
  html, body { margin: 0; height: 100%; overflow: hidden; background: #16181d; color: #fff; font: 16px/1.5 system-ui, sans-serif }
  iframe { position: absolute; top: 0; border: 0; transform-origin: 0 0 }
  form { position: fixed; inset: auto 0 0; height: 60px; display: flex; gap: 16px; align-items: center; padding: 0 20px; background: #16181d }
  button { font: inherit; padding: 6px 18px } input { flex: 1 } p { padding: 40px; max-width: 34em }
</style>
<iframe id="film" title="The film" width="{w}" height="{h}" allow="autoplay"></iframe>
<form onsubmit="return false"><button id="go" disabled>Play</button><input id="at" type="range" aria-label="Second" min="0" max="{lasts}" step="0.01" value="0"></form>
<script>
  const film = document.getElementById("film"), go = document.getElementById("go"), at = document.getElementById("at");
  const fit = () => { const k = Math.min(innerWidth / {w}, (innerHeight - 60) / {h}); film.style.transform = `scale(${k})`; film.style.left = (innerWidth - {w} * k) / 2 + "px"; };
  addEventListener("resize", fit); fit();
  fetch("index.html").then((r) => r.text()).then((page) => { film.srcdoc = page.replace("<head>", '<head><script src="player/player.js"><\\/script>'); }, () => {
    document.body.innerHTML = "<p>A browser shows this page only from a server. Open a terminal in this folder, run<br><b>python3 -m http.server 8000</b><br>and open http://localhost:8000/play.html</p>"; });
  const wait = setInterval(() => {
    const seen = film.contentWindow, player = seen && seen.__playerReady && seen.__renderReady && seen.__player;
    if (!player) return;
    clearInterval(wait); go.disabled = false; player.seek(0);
    go.onclick = () => { if (player.isPlaying()) player.pause(); else { if (player.getTime() > {lasts} - 0.1) player.seek(0); player.play(); } };
    at.oninput = () => { player.pause(); player.seek(Number(at.value)); };
    setInterval(() => { go.textContent = player.isPlaying() ? "Stop" : "Play"; if (player.isPlaying()) at.value = player.getTime(); }, 100);
  }, 100);
</script>
"""


def lay(timeline: dict, dest: Path, *, film: Path, keep: Callable[[Path], bool]) -> dict:
    """Write the folder. Answers with the files that `keep` left out, by their names in the page (`out`), and whether the film has a sound."""
    canvas, lasts = timeline["canvas"], float(timeline["duration_s"])
    wide, high = int(canvas["width"]), int(canvas["height"])
    out: list[str] = []
    with tempfile.TemporaryDirectory() as work:
        try:
            comp, player = video_engine.stage_page(timeline, Path(work)), renderer.player_script()
        except renderer.Failed as no:
            raise video_engine.EngineError(str(no), no.fix) from None
        for path in sorted((comp / "media").glob("*")):
            if not keep(path):
                out.append(path.relative_to(comp).as_posix())
                path.unlink()
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(comp, dest)     # copies, never links: whoever changes a file here changes no other
    for path in (dest / "media").glob("*"):
        if personal.says_where(path):
            path.write_bytes(personal.clip(path)[0])
    shutil.copyfile(film, dest / FILM)
    try:
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-vn", "-map_metadata", "-1", "-c:a", "copy", str(dest / SOUND)])
    except RuntimeError:                # a film without a sound
        (dest / SOUND).unlink(missing_ok=True)
    heard = (dest / SOUND).is_file()

    page = (dest / PAGE).read_text(encoding="utf-8")
    told = json.dumps({"canvas": {"safe": canvas.get("safe") or [0, 0, wide, high]}})     # all that the page itself reads of the timeline
    page = re.sub(r'(<script id="timeline-data" type="application/json">).*?(</script>)', lambda m: m[1] + told + m[2], page, count=1, flags=re.S)
    if heard:
        sound = f'<audio id="film-sound" src="{SOUND}" data-start="0" data-duration="{lasts:.4f}" data-track-index="90"></audio>'
        page = re.sub(r'<div id="composition"[^>]*>', lambda m: f"{m[0]}\n    {sound}", page, count=1)
    (dest / PAGE).write_text(page, encoding="utf-8")
    (dest / PLAYER).write_text(_PLAY.replace("{w}", str(wide)).replace("{h}", str(high)).replace("{lasts}", f"{lasts:.2f}"), encoding="utf-8")
    (dest / "player").mkdir()
    shutil.copyfile(player, dest / "player" / "player.js")
    _licences(dest)
    for path in (*dest.glob("*.html"), *dest.glob("scenes/*"), *dest.glob("media/*")):
        if path.suffix.lower() in _TEXTS:
            path.write_text(_nowhere(path.read_text(encoding="utf-8"), str(timeline.get("_media_root") or "")), encoding="utf-8")
    return {"out": out, "sound": heard}


def _nowhere(text: str, root: str) -> str:
    """A text without the folders of this computer."""
    for folder in filter(None, (root, str(Path.home()))):
        for one in {folder, html.escape(folder), json.dumps(folder)[1:-1]}:
            text = text.replace(one, "...")
    return text


def _licences(dest: Path) -> None:
    """The licences of what goes along and is not the person's: each font, Three.js and the engine's player."""
    folder = dest / "licences"
    folder.mkdir()
    fonts = {p.name.split("-")[0].lower() for p in (dest / "fonts").glob("*")}
    for text in paths.fonts_dir().glob("*-OFL.txt"):
        if any(text.name.lower().startswith(name) for name in fonts):
            shutil.copyfile(text, folder / text.name)
    shutil.copyfile(paths.vendor_dir() / "THREE-LICENSE.txt", folder / "three.js.txt")
    (folder / "README.txt").write_text(
        f"player/player.js is part of HyperFrames {renderer.VERSION} (https://github.com/heygen-com/hyperframes), under the Apache License 2.0: https://www.apache.org/licenses/LICENSE-2.0\n"
        "vendor/timeline.js, vendor/moves.js and vendor/three_scene_runtime.js are part of OpenClips Skills (https://github.com/openclips/skills), under the MIT License.\n"
        "The fonts are under the SIL Open Font License, and vendor/three.min.js is under the MIT License. Their texts lie beside this file.\n", encoding="utf-8")
