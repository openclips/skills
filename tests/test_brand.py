"""The brand once, then in every film: what of a page is the brand, the door that keeps a browser off private addresses, the one yes
of a person, and the Boards and films that wear it without a question."""
from __future__ import annotations

import _socket
import html
import http.server
import json
import re
import shutil
import socket
import threading
import urllib.request

import cv2
import numpy as np
import pytest

from adapters import network, pictures, video_engine
from adapters.research import brand_colours, brand_crawl, brand_look, public_door
from core import accounts, brand, catalog, data, films, files, fonts, frames, outputs, timeline
from tests.test_starter_films import bring, call, cutout, film, shop, swap, theirs  # noqa: F401  (`shop` is a fixture)

GREEN, NAVY, CREAM = "#1f7a3d", "#10233f", "#fbf7ef"


# --- what of a page is the brand --------------------------------------------------------------------------

def mark(**more) -> dict:
    return {"n": 0, "kind": "img", "src": "", "x": 40, "y": 20, "w": 160, "h": 40, "own": "", "said": "", "named": False, "near": False, "leads": None, "head": False, "foot": False,
            "button": False, "crowd": 0, "text": "", "link": "", **more}


def page(**more) -> dict:
    return {"url": "https://www.harborloaf.example/", "title": "Harbor Loaf | Bread at five", "name": "", "declared": [], "logos": [], "grounds": [{CREAM: 600, GREEN: 40}], "theme": "", "mask": "", "vars": {},
            "texts": {f"{NAVY} head": 9000, NAVY: 20000, "#777777 link": 900}, "buttons": [{"ground": GREEN, "y": 300, "foot": False}], **more}


OWN = mark(n=1, kind="svg", leads="home", head=True, named=True, said="Harbor Loaf home")


def test_the_owners_logo_wins_over_a_row_of_customers():
    customers = [mark(n=10 + n, src=f"https://x.example/logo-{name}.svg", named=True, said=f"{name} logo", y=700, x=200 * n, crowd=6) for n, name in enumerate(("Acme", "Globex", "Initech"))]
    [first, *_] = brand_look.logo_of(page(logos=[*customers, OWN]))
    assert first["n"] == 1 and first["sure"] == "high" and "leads home" in first["from"]
    assert all(one["n"] == 1 for one in brand_look.logo_of(page(logos=[*customers, OWN])))


@pytest.mark.parametrize("logos, found", [
    ([mark(n=1, kind="text", leads="home", head=True, text="Harbor Loaf", link="Harbor Loaf"), mark(n=2, kind="svg", x=1300, w=24, h=24, own="icon search", head=True)], 1),     # a name in letters
    ([mark(n=1, kind="mixed", leads="home", head=True, text="HOME", link="HOME", h=60)], None),                                                                                  # a word of the menu
    ([mark(n=1, kind="svg", w=36, h=36, leads="home", head=True, link="Home"), mark(n=2, named=True, said="Harbor Loaf", w=90, h=30)], 2),                                       # a little house
    ([mark(n=1, kind="mixed", leads="home", head=True, text="Shop in the United States", link="Shop in the United States", y=200, w=268), mark(n=2, kind="svg", named=True, head=True)], 2),   # a door to a country
    ([mark(n=1, src="https://pay.example/visa-logo.png", named=True, leads="away", crowd=5, y=3000)], None),
])
def test_a_thing_that_only_looks_like_the_logo_is_not_taken(logos, found):
    assert next((one["n"] for one in brand_look.logo_of(page(logos=logos))), None) == found


def test_the_colours_are_those_that_are_seen():
    got = brand_colours.colours_of(page(), {NAVY: .6, GREEN: .4})
    assert (got["accent"]["is"], got["paper"]["is"], got["ink"]["is"]) == (GREEN, CREAM, NAVY)
    assert "the logo" in got["accent"]["from"] and "the buttons" in got["accent"]["from"] and got["accent"]["or"]["is"] == NAVY, "both stand in the logo, so the person hears of both"
    assert brand_colours.colours_of(page(), {GREEN: 1.0})["accent"]["sure"] == "high"


def test_a_colour_that_only_the_style_sheet_names_is_not_seen_on_the_page():
    got = brand_colours.colours_of(page(vars={"--link-primary": "#0075de"}, theme="#0075de", buttons=[{"ground": "#000000", "y": 300, "foot": False}], texts={"#000000": 9000}, grounds=[{"#ffffff": 600}]), {"#000000": 1.0})
    assert got["accent"]["is"] is None and got["others"] == []


def test_the_logo_and_the_buttons_can_disagree_and_both_are_named():
    blue = {"ground": "#0061ef", "y": 300, "foot": False}
    got = brand_colours.colours_of(page(buttons=[blue, blue], texts={"#2d2c2b": 9000}, grounds=[{"#ffffff": 600}]), {"#ff7e1d": .52, "#3a3938": .47})
    assert got["accent"] == {"is": "#ff7e1d", "sure": "fair", "from": "the logo", "or": {"is": "#0061ef", "from": "the buttons"}} and got["others"][0] == "#0061ef"
    same = brand_colours.colours_of(page(buttons=[{**blue, "ground": "#ff7e1d"}] * 2, texts={"#2d2c2b": 9000}, grounds=[{"#ffffff": 600}]), {"#ff7e1d": .52, "#3a3938": .47})
    assert "or" not in same["accent"] and same["accent"]["sure"] == "high"
    assert (brand_colours.word("#ff7e1d"), brand_colours.word("#0061ef"), brand_colours.word("#111111")) == ("orange", "blue", "black")


@pytest.mark.parametrize("logo, one", [({"#0058ab": .21, "#ffdb00": .45, "#0058a3": .33}, "#0058a3"), ({"#fbdd6d": .12, "#f9eeb8": .25, "#e5ca79": .14, "#cfaa56": .11, "#f9c929": .38}, None),     # two colours, and gold in the light
                                       ({"#ff7237": .25, "#24cb71": .2, "#00b6ff": .2, "#874fff": .2}, None), ({"#e42a21": .05, "#ffffff": .95}, None), ({"#0d0031": .86, "#ffffff": .11}, None)])
def test_a_logo_names_one_colour_or_none(logo, one):
    assert brand_colours.own_colour(logo) == one


def test_what_nobody_would_miss_is_not_the_main_colour():
    facts = page(buttons=[{"ground": "#111111", "y": 300, "foot": False}], texts={"#111111": 9000}, grounds=[{"#ffffff": 600, "#fbcccc": 4}])
    assert brand_colours.colours_of(facts, {"#111111": 1.0})["accent"]["is"] is None


def test_the_logo_says_which_shade_it_is_and_the_other_shades_can_be_named():
    got = brand_colours.colours_of(page(buttons=[{"ground": "#0e7e4e", "y": 300, "foot": False}], grounds=[{"#ffffff": 600}]), {"#3ecf8e": .4, "#111111": .6})
    assert got["accent"]["is"] == "#3ecf8e" and "#0e7e4e" in got["others"]


def test_the_colour_under_a_white_logo_is_the_brands_and_a_photo_under_it_is_not():
    facts = page(buttons=[], texts={"#222222": 9000}, grounds=[{"#ffffff": 500, "#00a200": 40}])
    assert brand_colours.colours_of(facts, {"#ffffff": 1.0}, "#02a003")["accent"]["is"] == "#00a200"
    assert brand_colours.colours_of({**facts, "grounds": [{"#ffffff": 500}]}, {"#ffffff": 1.0}, "#311609")["accent"]["is"] is None


def test_a_dark_page_keeps_its_dark_ground():
    got = brand_colours.colours_of(page(grounds=[{"#0b0c0e": 600}], texts={"#f7f8f8": 9000}, buttons=[{"ground": "#e5e5e6", "y": 300, "foot": False}]), {"#ffffff": 1.0})
    assert got["paper"]["is"] == "#0b0c0e" and got["ink"]["is"] == "#f7f8f8" and got["accent"]["is"] is None, "the white of a button on a dark page is no main colour"


def test_a_page_without_a_strong_colour_is_not_given_its_grey():
    grey = page(buttons=[], texts={"#3c3c43": 9000}, grounds=[{"#f2f1ed": 600}])
    assert brand_colours.colours_of(grey, {"#000000": 1.0})["accent"]["is"] is None
    icon = brand_colours.colours_of(grey, {"#000000": 1.0}, "#ffffff", [("#7f0019", "its icon"), ("#800020", "its preview picture"), ("#0b2ded", "its style sheet")])["accent"]
    assert icon["is"] == "#7f0019" and icon["sure"] == "fair" and "its icon and its preview picture" in icon["from"]
    black = {**grey, "buttons": [{"ground": "#111111", "y": 300, "foot": False}]}
    assert brand_colours.colours_of(black, {"#111111": 1.0})["accent"]["is"] is None, "black buttons are no answer: the person says so when black is the brand"
    many = brand_colours.colours_of(black, {"#ff7237": .25, "#24cb71": .2, "#00b6ff": .2, "#874fff": .2})["accent"]
    assert many["is"] == "#ff7237" and many["sure"] == "low", "one of many colours is only a guess"


def test_a_colour_that_covers_the_head_or_half_of_the_logo_is_named_too():
    head = page(buttons=[{"ground": "#ffd203", "y": 3000, "foot": False}], texts={"#5f504d": 9000}, grounds=[{"#ffffff": 300, "#ffd203": 90}], head={"#ffd203": 60, "other": 40})
    got = brand_colours.colours_of(head, {"#da1d35": 1.0}, "#ffd203")["accent"]
    assert (got["is"], got["or"]["is"], got["sure"]) == ("#da1d35", "#ffd203", "fair")
    two = brand_colours.colours_of(page(buttons=[], texts={"#1e2124": 9000}, grounds=[{"#ffffff": 300, "#0050aa": 42}], head={"#0050aa": 32, "other": 90}), {"#0050aa": .35, "#fff000": .5, "#e60a14": .1})["accent"]
    assert (two["is"], two["or"]["is"]) == ("#0050aa", "#fff000"), "of two colours in the logo the one that carries the page leads"


def test_an_icon_gives_its_flat_colour_and_a_photo_gives_none():
    icon = np.full((180, 180, 3), (25, 0, 127), np.uint8)
    icon[60:120, 60:120] = 255
    photo = np.random.default_rng(1).integers(0, 255, (180, 180, 3), np.uint8)
    assert brand_colours.apart(brand_colours.flat_colour(cv2.imencode(".png", icon)[1].tobytes()), "#7f0019") < .03
    assert brand_colours.flat_colour(cv2.imencode(".png", photo)[1].tobytes()) is None and brand_colours.flat_colour(b"") is None


def shape(**more) -> dict:
    return {"wide": .94, "x": .71, "cap": .73, "stem": .21, "thin": .82, "serif": 0, "slant": 0, "mono": False, **more}


def test_the_nearest_font_is_chosen_by_its_shape_and_both_are_named():
    upright, italic = [{"style": "normal"}], [{"style": "italic"}]
    ours = [{"font": "sans", "family": "Our Sans", "covers": ["0020-024F"], "styles": upright, "shape": shape()}, {"font": "narrow", "family": "Our Narrow", "covers": ["0020-024F"], "styles": upright, "shape": shape(wide=.72)},
            {"font": "serif", "family": "Our Serif", "covers": ["0020-04FF"], "styles": upright, "shape": shape(thin=.5, wide=1.1)}, {"font": "leaning", "family": "Our Italic", "covers": ["0020-04FF"], "styles": italic, "shape": shape(thin=.4, slant=.3)}]
    head = {"style": "normal", "family": '"Brand Condensed", sans-serif', "font": "BrandCond", "loaded": True, "weight": 700, "sample": "Bread at five", "shape": shape(wide=.74)}
    got = brand_look.type_of({"heads": [head]}, ours)
    assert (got["theirs"], got["ours"], got["width"], got["serif"]) == ("Brand Condensed", "narrow", "narrow", False)
    assert brand_look.type_of({"heads": [{**head, "shape": shape(thin=.35)}]}, ours)["ours"] == "serif", "an upright serif gets no italic, however near its shape is"
    assert brand_look.type_of({"heads": [{**head, "style": "italic", "shape": shape(thin=.35, slant=.3)}]}, ours)["ours"] == "leaning"
    assert brand_look.type_of({"heads": [{**head, "sample": "Хлеб у пет"}]}, ours)["ours"] == "serif", "a font without the letters of the page is no use"


@pytest.mark.parametrize("family, file, ours", [("Inter", "Inter", "inter-variable"), ("__Inter_a1b2c3, __Inter_Fallback_a1b2c3", "Inter", "inter-variable"), ("brand-sans", "Inter Display SemiBold", "inter-variable"),
                                                ("InterVariable", "", "inter-variable"), ("tiktokSans-Bold", "", "tiktok-sans"), ("Inter Tight", "Inter Tight", "plus-jakarta-sans"), ("Interstate", "Interstate", "plus-jakarta-sans")])
def test_a_typeface_of_our_own_shelf_is_itself_whatever_its_shape(family, file, ours):
    """The same font has other shapes in another cut, so the name that the site or its file gives comes before the measure."""
    shapes = {"inter-variable": shape(x=.71), "tiktok-sans": shape(x=.74), "plus-jakarta-sans": shape(x=.749)}
    head = {"family": family, "font": file, "loaded": True, "weight": 700, "style": "normal", "sample": "Find a trend", "shape": shape(x=.75)}
    got = brand_look.type_of({"heads": [head]}, [{**one, "shape": shapes.get(one["font"])} for one in brand_look.shelf()])
    assert (got["ours"], got["same"]) == (ours, ours != "plus-jakarta-sans")


def test_the_shelf_has_a_bold_upright_serif_with_our_letters():
    serif = data.font("lora")
    assert serif["styles"] == [{"style": "normal", "weight": [400, 700]}] and not fonts.lacks(serif, "Šećer, žega, čaša i đak. ¿Mañana, señor?")


@pytest.mark.parametrize("svg, fine", [('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h9v9z"/></svg>', True), ('<svg><script>1</script></svg>', False), ('<svg onload="x()"><path/></svg>', False),
                                       ('<svg><image href="https://x.example/a.png"/></svg>', False), ('<svg><use href="#a"/></svg>', True), ('<svg><style>@import "//x.example"</style></svg>', False),
                                       ('<svg><text>Name</text></svg>', False), ("<html></html>", False)])
def test_only_a_drawing_that_does_nothing_is_kept(svg, fine):
    assert bool(brand_look.safe_drawing(svg)) == fine


def test_the_text_reading_takes_no_name_for_a_colour_and_the_owners_logo_first():
    got = brand_crawl.parse_brand_html("""<title>Harbor Loaf</title><style>#add:hover{color:#1f7a3d} a:not(#fed){background:#10233F}</style><a href="/"><img src="/harbor-logo.svg" alt="Harbor Loaf logo"></a>
        <svg><title>Cart</title></svg><img src="/customers/acme-logo.png"><img src="/customers/globex-logo.png">""", "https://harborloaf.example")
    assert got["palette_hex"] == ["#1F7A3D", "#10233F"] and got["title"] == "Harbor Loaf"
    assert got["logo_urls"][0].endswith("/harbor-logo.svg")


# --- a logo on a ground -----------------------------------------------------------------------------------

def sign(*boxes, size=(80, 300)) -> np.ndarray:
    out = np.zeros((*size, 4), np.uint8)
    for (x, y, a, b), colour in boxes:
        out[y:b, x:a] = (*colour, 255)
    return out


def test_a_logo_can_be_read_on_both_grounds():
    dark, white = (16, 17, 20), (255, 255, 255)
    black = sign(((20, 20, 280, 60), (0, 0, 0)))
    assert pictures.on_ground(black, white) is black
    assert (pictures.on_ground(black, dark)[40, 100, :3] >= 250).all(), "black letters turn white"
    boxed = sign(((20, 10, 280, 70), (40, 40, 220)), ((60, 25, 240, 55), (255, 255, 255)))
    assert (pictures.on_ground(boxed, white)[40, 100, :3] == 255).all(), "white letters in a red box stay"
    green = sign(((20, 20, 280, 60), (0, 70, 20)))
    assert (pictures.on_ground(green, dark)[40, 100, :3] == 250).all(), "a logo of one dark colour becomes white"
    ring = sign(((20, 10, 280, 70), (0, 70, 20)), ((60, 25, 240, 55), (255, 255, 255)))
    assert pictures.on_ground(ring, dark)[40, 100, 3] == 0 and (pictures.on_ground(ring, dark)[15, 100, :3] == 250).all(), "what is cut out of it stays cut out"
    pale = sign(((20, 20, 150, 60), (0, 0, 0)), ((150, 20, 280, 60), (211, 197, 152)))
    assert (pictures.on_ground(pale, dark)[40, 60, :3] >= 250).all() and tuple(pictures.on_ground(pale, dark)[40, 200, :3]) == (211, 197, 152), "a pale colour beside black letters is no grey"
    box = sign(((20, 10, 280, 70), (163, 88, 0)), ((60, 25, 240, 55), (0, 219, 255)))
    assert tuple(pictures.on_ground(box, dark)[15, 100, :3]) == (163, 88, 0), "a yellow sign on a blue box is no logo of one colour"
    two = sign(((20, 20, 150, 60), (110, 20, 30)), ((150, 20, 280, 60), (40, 40, 220)))
    plate = pictures.on_ground(two, dark)
    assert plate.shape[0] > two.shape[0] and (plate[4, 150, :3] == 255).all(), "a logo of several colours gets a plate in its own ground"


def test_a_white_logo_over_a_pale_photo_is_turned_too():
    white, light = sign(((20, 20, 280, 60), (255, 255, 255))), (255, 255, 255)
    assert (pictures.on_ground(white, light, (221, 217, 210))[40, 100, :3] < 20).all(), "it was faint at home, and it would be gone here"
    yellow = sign(((20, 20, 280, 60), (5, 203, 255)))
    assert pictures.on_ground(yellow, light, light) is yellow, "its owner shows it so on the same ground"


# --- the door ---------------------------------------------------------------------------------------------

@pytest.fixture
def web(monkeypatch):
    """A small website on this computer, which the tests call public, and nothing else is."""
    asked: list[str] = []

    class Site(http.server.BaseHTTPRequestHandler):
        pages: dict[str, tuple[str, bytes]] = {}

        def do_GET(self):
            asked.append(self.headers["Host"] + self.path)
            kind, blob = self.pages.get(self.path, ("text/plain", b""))
            self.send_response(302 if kind == "to" else 200 if blob else 404)
            self.send_header(*(("Location", blob.decode()) if kind == "to" else ("Content-Type", kind)))
            self.send_header("Content-Length", "0" if kind == "to" else str(len(blob)))
            self.end_headers()
            self.wfile.write(b"" if kind == "to" else blob)

        def log_message(self, *_):
            pass
    monkeypatch.setattr(socket.socket, "connect", _socket.socket.connect)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *_, **__: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ({"127.0.0.1": host}[host], port))])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
    port = server.server_address[1]

    def public(host, at):
        if host != "harborloaf.example":
            raise ValueError(f"host {host} resolves to non-public IP 10.0.0.7")
        return ("127.0.0.1",)
    monkeypatch.setattr(brand_crawl, "public_addresses", public)
    monkeypatch.setattr(public_door.Door.__init__, "__defaults__", (frozenset({port}),))
    yield type("Web", (), {"port": port, "asked": asked, "pages": Site.pages, "url": f"http://harborloaf.example:{port}/"})
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("where", ["127.0.0.1", "localhost", "169.254.169.254", "[::1]", "2130706433", "printer.local", "intranet.example"])
def test_the_door_opens_to_nothing_private(web, where):
    with public_door.Door() as door:
        with socket.create_connection(door.server_address) as line:
            line.sendall(f"CONNECT {where}:{web.port} HTTP/1.1\r\n\r\n".encode())
            assert b"403" in line.recv(200)
        assert door.refused and not web.asked


def test_the_door_knows_only_the_ports_of_the_web(web):
    with public_door.Door(frozenset({80, 443})) as door, socket.create_connection(door.server_address) as line:
        line.sendall(f"CONNECT harborloaf.example:{web.port} HTTP/1.1\r\n\r\n".encode())
        assert b"403" in line.recv(200) and not web.asked


def test_a_public_page_comes_through_the_door(web):
    web.pages["/"] = ("text/html", b"<h1>Bread</h1>")
    with public_door.Door() as door:
        proxy = urllib.request.build_opener(urllib.request.ProxyHandler({"http": door.url}))
        assert proxy.open(web.url, timeout=5).read() == b"<h1>Bread</h1>"
    assert web.asked == [f"harborloaf.example:{web.port}/"]


PAGE = """<!doctype html><title>Harbor Loaf | Bread at five</title><style>body{{margin:0;background:{cream};color:{navy};font-family:Georgia,serif}} header{{padding:20px;height:60px}}
#add{{color:{navy}}} .go{{display:inline-block;padding:14px 30px;background:{green};color:#fff}} #cookie-banner{{position:fixed;inset:0;background:#c00}}</style>
<header><a href="/" class="logo"><svg width="180" height="40" viewBox="0 0 180 40" role="img" aria-label="Harbor Loaf"><path d="M0 0h110v40H0z" fill="{green}"/><path d="M120 0h60v40h-60z" fill="{navy}"/></svg></a></header>
<h1 id="add" style="font-size:64px">Bread at five, every day</h1><a class="go" href="/order">Order now</a><p style="height:900px">We bake it at night.</p>
<div style="display:flex">{customers}</div><div id="cookie-banner">We use cookies</div>
<img src="http://127.0.0.1:{port}/inside.png"><img src="/moved.png"><script>
fetch("http://localhost:{port}/api").catch(() => 0); fetch("http://169.254.169.254/latest/meta-data").catch(() => 0); new WebSocket("ws://127.0.0.1:{port}/ws"); navigator.sendBeacon("http://127.0.0.1:{port}/beacon", "x");
window.open("http://127.0.0.1:{port}/popup"); document.cookie = "seen=1";</script>"""


def look_at(web, folder) -> dict:
    """The small page as a real browser reads it, where there is one."""
    try:
        brand_look.programs()
        return brand_look.read.__wrapped__(web.url, folder)
    except brand_look.Unread as no:
        if "on this computer" in str(no) or "did not start" in str(no):      # a sandbox can let no browser start
            pytest.skip(str(no))
        raise


def test_a_logo_that_waits_out_of_sight_is_found_by_its_name(web, tmp_path):
    web.pages["/"] = ("text/html", b"""<title>home</title><header style="position:absolute;top:-300px"><img alt="harbor logo" src="/a.png"><img alt="acme logo" src="/b.png"></header><h1>Bread at five, every day</h1><p>We bake at night.</p>""")
    web.pages["/a.png"] = ("image/png", cutout())
    got = look_at(web, tmp_path / "read")
    assert got["logo"]["file"] == "logo-named.png" and "out of sight" in got["logo"]["from"] and got["logo"]["sure"] == "fair" and got["logo"]["wide"] > 400


LETTER = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 3"><path fill="#fff" d="M1 .5h2v2h-2zM5 .5h3v2h-3z"/></svg>'


@pytest.mark.parametrize("tile, kept", [("background:#e20074;padding:14px", True), ("background:url(/tile.svg);padding:14px 0", True), ("background:#000;padding:14px", False)])     # a colour, a drawing of one, and a black square
def test_a_logo_keeps_its_coloured_tile_and_an_empty_picture_above_it_is_none(web, tmp_path, tile, kept):
    web.pages["/"] = ("text/html", f"""<title>Harbor Loaf</title><style>body{{margin:0}} header a{{position:relative;display:inline-block;{tile}}} header img{{display:block}}</style>
<header style="padding:10px"><a href="/"><img alt="Harbor Loaf logo" src="/letter.svg" width="90" height="30"><img alt="Harbor Loaf logo" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" style="position:absolute;inset:0;width:100%;height:100%"></a></header>
<h1>Bread at five, every day</h1><p style="height:900px">We bake it at night.</p>""".encode())
    web.pages["/letter.svg"] = ("image/svg+xml", LETTER)
    web.pages["/tile.svg"] = ("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg" width="90" height="58"><path fill="#cc0b26" d="M0 0h90v50l-90 8z"/></svg>')
    got = look_at(web, tmp_path / "read")["logo"]
    solid = pictures._decode_rgba((tmp_path / "read" / got["file"]).read_bytes())[:, :, 3] > 200
    assert got.get("tile", False) is kept and bool(solid.mean() > .85) is kept and "small" not in got


def test_a_second_look_at_a_page_sees_all_of_it_again(web, tmp_path):
    web.pages["/"] = ("text/html", b"""<title>Harbor Loaf</title><header><a href="/"><img alt="Harbor Loaf logo" src="/letter.svg" width="90" height="30"></a></header><h1>Bread at five, every day</h1><p>We bake it at night.</p>""")
    web.pages["/letter.svg"] = ("image/svg+xml", LETTER)
    look_at(web, tmp_path / "read")      # skips where no browser starts
    with public_door.Door() as door, brand_look.Browser(door.url, 20) as browser:
        first = browser.ask("open", url=web.url, seconds=10)
        browser.ask("take", n=first["logos"][0]["n"], src="")
        again = browser.ask("open", seconds=10)
    assert again["chars"] == first["chars"] > 40 and len(again["logos"]) == len(first["logos"]) > 0


def test_a_page_that_writes_itself_late_and_a_head_in_a_play_of_colours_are_read(web, tmp_path):
    web.pages["/"] = ("text/html", f"""<title>Harbor Loaf</title><style>body{{margin:0}}</style><body><script>setTimeout(() => {{ document.body.innerHTML = `<div style="height:300px;background:linear-gradient(90deg,{NAVY},#173260)">
<a href="/"><img alt="Harbor Loaf logo" src="/letter.svg" width="90" height="30" style="margin:20px"></a></div><h1>Bread at five, every day</h1><a href="/order" style="display:inline-block;padding:14px 30px;background:{GREEN};color:#fff">Order now</a><p style="height:900px">We bake it at night.</p>`; }}, 2500)</script>""".encode())
    web.pages["/letter.svg"] = ("image/svg+xml", LETTER)
    got = look_at(web, tmp_path / "read")
    main = got["colours"]["accent"]
    assert got["logo"]["sure"] == "high" and GREEN in (main["is"], main["or"]["is"]) and {NAVY, "#173260"} & {main["is"], main["or"]["is"]}, "the button and the head are both named"


def test_an_empty_drawing_is_not_the_logo():
    assert not brand_look._same(sign(((20, 20, 280, 60), (31, 122, 61))), np.zeros((40, 200, 4), np.uint8)) and brand_look._same(sign(((20, 20, 280, 60), (31, 122, 61))), sign(((20, 20, 280, 60), (31, 122, 61))))


def test_a_small_logo_is_exchanged_for_the_same_one_in_a_larger_size(monkeypatch):
    assert brand_look._is_small([120, 40]) and not brand_look._is_small([600, 200]) and not brand_look._is_small([300, 150]) and not brand_look._is_small([0, 0])
    large = sign(((0, 0, 200, 60), (61, 122, 31)), ((210, 0, 300, 60), (63, 35, 16)), size=(60, 300))
    other = sign(((0, 0, 300, 20), (0, 0, 200)), ((0, 40, 300, 60), (0, 0, 200)), size=(60, 300))
    kept = {"/other.png": other, "/large.png": large}
    monkeypatch.setattr(brand_look, "_fetched", lambda _, page_, src: cv2.imencode(".png", kept[src])[1].tobytes())
    browser, facts = type("B", (), {"left": lambda _: 20.0})(), page(hidden=[])
    small = cv2.resize(large, (100, 20), interpolation=cv2.INTER_AREA)
    assert brand_look._finer(browser, facts, {"larger": ["/other.png", "/large.png"]}, [], small, 100).shape[1] == 300
    assert brand_look._finer(browser, facts, {"larger": ["/other.png"]}, [], small, 100) is None, "another picture is not the logo"


def test_a_browser_reads_the_page_and_reaches_nothing_private(web, tmp_path):
    customers = "".join(f'<a href="https://{name}.example"><img class="customer-logo" alt="{name} logo" src="/{name}.svg" width="120" height="40"></a>' for name in ("acme", "globex", "initech", "umbrella"))
    web.pages["/"] = ("text/html", PAGE.format(cream=CREAM, navy=NAVY, green=GREEN, port=web.port, customers=customers).encode())
    web.pages["/moved.png"] = ("to", f"http://127.0.0.1:{web.port}/secret".encode())
    web.pages["/acme.svg"] = ("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 3"><path fill="#d00" d="M0 0h9v3z"/></svg>')
    got = look_at(web, tmp_path / "read")
    assert {one.split("/")[0] for one in web.asked} == {f"harborloaf.example:{web.port}"}, "a request reached a private address"
    assert not [one for one in web.asked if re.search("inside|api|ws|beacon|popup|secret", one)] and len(got["refused"]) >= 3
    assert (got["colours"]["accent"]["is"], got["colours"]["paper"]["is"], got["colours"]["ink"]["is"]) == (GREEN, CREAM, NAVY)
    assert got["logo"]["drawing"] == "logo.svg" and got["logo"]["sure"] == "high" and "acme" not in (tmp_path / "read" / "logo.svg").read_text()
    assert pictures._decode_rgba((tmp_path / "read" / "logo.png").read_bytes())[2, 5, 3] in (0, 255) and got["type"]["serif"]
    assert "ours" in got["type"] and got["type"]["theirs"] and "Bread at five" in got["html"]


# --- one yes ----------------------------------------------------------------------------------------------

def seen(url="https://harborloaf.example", out=None, **_) -> dict:
    """What a browser would have seen on the page of a made-up shop."""
    out.mkdir(parents=True, exist_ok=True)
    logo = sign(((0, 0, 200, 60), (61, 122, 31)), ((210, 0, 300, 60), (63, 35, 16)), size=(60, 300))
    (out / "logo.png").write_bytes(cv2.imencode(".png", logo)[1].tobytes())
    (out / "logo-2.png").write_bytes(cutout())
    (out / "page.jpg").write_bytes(b"jpg")
    found = {"sure": "high", "from": "it leads home", "kind": "img", "on": "#ffffff", "colours": {}}
    return {"url": url, "html": "<h1>Bread</h1>", "page": "page.jpg", "logo": {"file": "logo.png", **found}, "other_logos": [{"file": "logo-2.png", **found}],
            "colours": {"accent": {"is": GREEN, "sure": "high", "from": "the logo and the buttons"}, "paper": {"is": CREAM, "sure": "high", "from": "the ground"}, "ink": {"is": NAVY, "sure": "high", "from": "the words"}, "others": ["#8bc34a"]},
            "type": {"theirs": "Harbor Sans", "sample": "Bread at five", "weight": 800, "width": "normal", "serif": False, "ours": "plus-jakarta-sans", "family": "Plus Jakarta Sans", "same": False, "sure": "fair", "from": "the headlines"}}


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setattr(brand_look, "read", seen)
    monkeypatch.setattr(brand_crawl, "crawl_brand_site", lambda url, **_: {"url": url, "domain": "harborloaf.example", "pages_crawled": [url], "headlines": ["Bread at five"], "palette_hex": ["#ADD000"], "logo_urls": ["x"], "body_excerpt": "Bread. " * 60})


def read(ws) -> dict:
    return call(ws, "account", action="scout", sub_action="brand_crawl", account=ws.account, payload={"url": "https://harborloaf.example"})


def say(ws, **brand_) -> dict:
    return call(ws, "account", action="update", account=ws.account, payload={"brand": brand_})


def test_the_answer_shows_one_picture_and_asks_one_question(shop, site):
    got = read(shop)
    look = got["brand"]["look"]
    assert got["next"]["who"] == "person" and got["files"][0] in got["next"]["ask"] and got["next"]["fill"] == ["payload.brand.said"]
    picture = cv2.imread(str(shop.root / got["files"][0]))
    assert picture.shape[1] > picture.shape[0] > 400
    assert look["accent"] == {"is": GREEN, "sure": "high", "from": "the logo and the buttons"} and look["font"]["theirs"].startswith("Harbor Sans") and look["font"]["is"] == "plus-jakarta-sans"
    assert "palette_hex" not in got["brand"] and "logo_urls" not in got["brand"], "the guesses of the text reading are gone when a browser saw the page"
    assert "brand" not in accounts.get(shop, shop.account), "nothing is kept before the person said yes"


def test_two_good_answers_are_one_question_and_one_word_settles_it(shop, site, monkeypatch):
    def two(*args, **more):
        got = seen(*args, **more)
        got["colours"]["accent"]["or"] = {"is": "#0061ef", "from": "the buttons"}
        return got
    monkeypatch.setattr(brand_look, "read", two)
    ask = read(shop)["next"]
    assert f"your green ({GREEN}) or your blue (#0061ef)" in ask["ask"] and ask["fill"] == ["payload.brand.accent", "payload.brand.said"]
    assert say(shop, said="blue", accent="#0061ef")["brand"]["accent"] == "#0061ef"


@pytest.mark.parametrize("ends, says", [("https://www.sourcing.example/services", True), ("https://shop.harborloaf.example/en", False), ("https://harborloaf-bakery.example", False)])
def test_an_address_that_ends_at_another_name_is_told_first(shop, site, monkeypatch, ends, says):
    monkeypatch.setattr(brand_look, "read", lambda url, out: {**seen(url, out), "url": ends})
    got = read(shop)
    assert ("leads to sourcing.example" in got["next"]["ask"]) is says and ("led_to" in got["brand"]["look"]) is says


def test_a_logo_whose_letters_are_text_is_taken_as_a_picture(shop, monkeypatch):
    from core import tools
    monkeypatch.setattr(pictures, "rasterize_svg", lambda blob, **_: cv2.imencode(".png", np.dstack([np.full((60, 200), 40, np.uint8)] * 3 + [np.pad(np.full((40, 180), 255, np.uint8), 10)]))[1].tobytes())
    shop.write(shop.path("inbox/logo.svg"), b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 60"><text x="10" y="40">Hartwell</text></svg>')
    out = tools.call(shop, "account", {"action": "update", "account": shop.account, "payload": {"brand": {"said": "dark red", "accent": "#7a1f2b", "logo": "inbox/logo.svg"}}})
    assert out["ok"], out["errors"]
    assert "drawing" not in out["brand"]["logo"] and out["brand"]["logo"]["file"].endswith("logo.png")
    assert any("letters of this logo are text" in str(one) for one in out["warnings"])


def test_a_colour_that_the_page_never_shows_is_named_in_the_question(shop, site, monkeypatch):
    def hidden(*args, **more):
        got = seen(*args, **more)
        got["colours"]["accent"] = {"is": "#1069f9", "sure": "fair", "from": "its style sheet, because the page itself shows no strong colour", "unseen": "its style sheet"}
        return got
    monkeypatch.setattr(brand_look, "read", hidden)
    ask = read(shop)["next"]["ask"]
    assert "is blue (#1069f9) its main colour?" in ask and "only in its style sheet" in ask


def test_what_was_not_found_is_asked_for_and_not_made_up(shop, site, monkeypatch):
    def poor(*args, **more):
        got = seen(*args, **more)
        got["colours"]["accent"] = {"is": None, "sure": "low", "from": "nothing"}
        got["logo"]["small"] = True
        return got
    monkeypatch.setattr(brand_look, "read", poor)
    ask = read(shop)["next"]
    assert "what is its main colour? I found none" in ask["ask"] and "send me your logo as a file too: there it is only a small picture" in ask["ask"]
    assert ask["fill"] == ["payload.brand.logo", "payload.brand.accent", "payload.brand.said"]
    from core import tools
    out = tools.call(shop, "account", {"action": "update", "account": shop.account, "payload": {"brand": {"said": "yes"}}})
    assert not out["ok"] and out["errors"][0]["field"] == "payload.brand.accent" and "not known yet" in out["errors"][0]["rule"]
    assert say(shop, said="black, that is how we are", accent="#111111")["brand"]["accent"] == "#111111"


def test_without_a_browser_the_text_is_read_and_the_answer_says_so(shop, site, monkeypatch):
    def gone(*_, **__):
        raise brand_look.Unread("its browser is not on this computer")
    monkeypatch.setattr(brand_look, "read", gone)
    got = read(shop)
    assert got["brand"]["look"] is None and got["brand"]["palette_hex"] and "its browser is not on this computer" in got["warnings"][0]
    assert got["next"]["who"] == "person" and "payload.brand.accent" in got["next"]["fill"]


def test_a_site_that_refuses_everybody_is_answered_with_a_file_and_a_colour(shop, site, monkeypatch):
    read(shop)      # another site was read before, and nothing of it may stay

    def shut(*_, **__):
        raise brand_look.Shut("the site did not let a browser read it (403: Just a moment...)")

    def refused_(*_, **__):
        raise network.HttpError(403, "https://closed.example", "<!DOCTYPE html>Just a moment...")
    monkeypatch.setattr(brand_look, "read", shut)
    monkeypatch.setattr(brand_crawl, "crawl_brand_site", refused_)
    got = call(shop, "account", action="scout", sub_action="brand_crawl", account=shop.account, payload={"url": "https://closed.example"})
    ask = got["next"]
    assert ask["who"] == "person" and "send me your logo as a file and name your main colour" in ask["ask"] and "DOCTYPE" not in json.dumps(got)
    done = say(shop, said="here it is, our red", logo="inbox/logo.png", accent="#b3261e")
    kept = accounts.get(shop, shop.account)["brand"]
    assert (kept["accent"], kept["ink"], kept["paper"]) == ("#b3261e", "#111111", "#ffffff") and "theirs" not in kept and "url" not in kept
    assert done["files"][0] in done["next"]["why"] and cv2.imread(str(shop.root / done["files"][0])).shape == (690, 1280, 3), "the same picture"
    board = call(shop, "style", account=shop.account, action="fork", pack="plain")["board"]["id"]
    assert look_of(shop, board)["colours"]["accent"] == "#b3261e" and logo_of(shop, board)


def test_a_reading_that_fails_leaves_the_last_one(shop, site, monkeypatch):
    read(shop)

    def wall(*_, **__):
        raise brand_look.Unread("the site did not let a browser read it")
    monkeypatch.setattr(brand_look, "read", wall)
    read(shop)
    assert say(shop, said="yes")["brand"]["accent"] == GREEN


def test_a_yes_keeps_the_brand_on_the_account(shop, site):
    read(shop)
    done = say(shop, said="da, to je to (yes)")
    kept = accounts.get(shop, shop.account)["brand"]
    assert (kept["accent"], kept["ink"], kept["paper"], kept["theme"], kept["font"], kept["theirs"]) == (GREEN, NAVY, CREAM, "light", "plus-jakarta-sans", "Harbor Sans")
    assert kept["said"] == "da, to je to (yes)" and (shop.for_account(shop.account).path(kept["logo"]["file"])).is_file() and done["next"]["args"]["action"] == "memory_patch"


def test_one_thing_is_corrected_in_the_same_call(shop, site):
    read(shop)
    kept = say(shop, said="the green is the other one, and that is not our logo", accent="#8BC34A", logo=2)["brand"]
    assert kept["accent"] == "#8bc34a" and kept["ink"] == NAVY and kept["logo"]["shape"] > 5


@pytest.mark.parametrize("brand_, says", [({"said": "hm"}, "no yes"), ({}, "own words"), ({"said": "yes", "colour": "#fff"}, "corrects"), ({"said": "like this", "accent": "green"}, "hex colour"),
                                          ({"said": "like this", "ink": "#f0f0f0"}, "cannot be read"), ({"said": "like this", "font": "Harbor Sans"}, "our own shelf"), ({"said": "that one", "logo": 7}, "number of a logo")])
def test_what_is_no_answer_is_refused_and_nothing_is_kept(shop, site, brand_, says):
    read(shop)
    from core import tools
    out = tools.call(shop, "account", {"action": "update", "account": shop.account, "payload": {"brand": brand_}})
    assert not out["ok"] and says in out["errors"][0]["rule"], out["errors"]
    assert "brand" not in accounts.get(shop, shop.account)


def test_a_brand_without_a_website_is_given_by_hand(shop):
    kept = say(shop, said="our red, and this is the logo", accent="#b3261e", logo="inbox/logo.png")["brand"]
    assert kept["accent"] == "#b3261e" and kept["paper"] == "#ffffff" and kept["logo"]["shape"] > 5


# --- what wears it ----------------------------------------------------------------------------------------

def look_of(ws, board: str) -> dict:
    return timeline.load_graphics_look(ws.for_account(ws.account), board)


def logo_of(ws, board: str) -> dict | None:
    return files.asset(ws.for_account(ws.account), board, "logo")


@pytest.fixture
def branded(shop, site):
    read(shop)
    say(shop, said="yes")
    return shop


@pytest.mark.parametrize("made", [{"action": "fork", "pack": "product-commercial"}, {"action": "new", "name": "Ours"}])
def test_a_new_board_wears_the_brand(branded, made):
    board = call(branded, "style", account=branded.account, **made)["board"]["id"]
    look, mine = look_of(branded, board), branded.for_account(branded.account)
    assert (look["colours"]["accent"], look["colours"]["ink"], look["colours"]["paper"], look["captions"]["font"]) == (GREEN, NAVY, CREAM, "plus-jakarta-sans")
    card = timeline._compile_end_card(mine, "r_00000000", board, {"end_card": {"headline": "Bread at five"}}, 10.0)
    assert logo_of(branded, board)["rights"] == "mine" and card["logo_file"].endswith(logo_of(branded, board)["file"])
    assert catalog.check_upstream(branded, branded.account, board)["status"] in ("up_to_date", "detached")
    assert next(one for one in call(branded, "style", action="show", account=branded.account, board=board)["items"] if one["id"] == "style")["state"] == "approved"


@pytest.mark.parametrize("words, font", [("Bread at five", "Plus Jakarta Sans"), ("Хлеб у пет", "Inter")])
def test_captions_and_the_closing_line_stand_in_the_brands_type_when_it_has_the_letters(branded, words, font):
    board = call(branded, "style", account=branded.account, action="new", name="Ours")["board"]["id"]
    mine = branded.for_account(branded.account)
    film_ = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "language": "en", "sizes": ["1080x1920"], "items": [],
             "edit": {"duration_s": 5, "beats": [{"id": "one", "at": 0, "until": 2, "widget": "stat-counter-roll", "widget_vars": {"value": 90}}], "end_card": {"headline": words, "duration_s": 3},
                      "words": [{"word": word, "start": .3 * n, "end": .3 * n + .2} for n, word in enumerate(words.split())]}}
    made = timeline.compile_timeline(mine, "r_00000000", plan=film_, manifest_rows={}, size_record=frames.size("1080x1920"))
    page_ = video_engine._build_hyperframes_html(made)
    large = re.search(r"\.end-head, \.frame-head[^{]*#oc-captions \.cap \{ font-family: \"([^\"]+)", page_)
    assert (large[1] if large else "Inter") == font


def test_a_still_sets_its_large_words_in_the_brands_type_when_it_has_the_letters(branded):
    board = call(branded, "style", account=branded.account, action="fork", pack="plain")["board"]["id"]
    mine = branded.for_account(branded.account)
    colours, _ = frames.look(mine, board)
    assert colours["font"] == "plus-jakarta-sans" and colours["theme"] == "light"
    layout = next(name for name in data.layouts() if any(slot["type"] == "text" and slot.get("face") == frames.DISPLAY for slot in data.layout(name)["slots"].values()))
    slot = next(name for name, one in data.layout(layout)["slots"].items() if one["type"] == "text" and one.get("face") == frames.DISPLAY)
    plan = {"board": board, "language": "en", "kind": "static", "sizes": ["1080x1350"], "items": [{"id": "card", "job": "panel", "layout": layout, "words": [{"as": slot, "text": "Bread"}]}]}

    def font(text: str) -> str:
        plan["items"][0]["words"][0]["text"] = text
        return outputs.needs(mine, plan, frames.of(plan)[0], {})["fonts"][frames.DISPLAY]["set"]["font"]
    assert font("Bread") == "plus-jakarta-sans" and font("Хлеб") == data.page(data.STILL)["type"]["display"]


def test_a_board_that_was_set_up_on_purpose_keeps_its_own(shop, site):
    chosen, plain = (call(shop, "style", account=shop.account, action="fork", pack="plain", name=name)["board"]["id"] for name in ("Chosen", "Plain"))
    call(shop, "style", action="patch", account=shop.account, board=chosen, look_patch={"accent": "#aa00aa"}, reason="the person's own")
    own = call(shop, "style", account=shop.account, action="new", name="With a logo")["board"]["id"]
    call(shop, "cast", action="keep", account=shop.account, board=own, asset="logo", file="inbox/logo.png", name="Logo", what="another logo", rights="mine")
    read(shop)
    done = say(shop, said="yes")
    assert done["boards_with_it"] == [plain] and chosen in done["warnings"][0] and own in done["warnings"][0]
    assert look_of(shop, chosen)["colours"]["accent"] == "#aa00aa" and look_of(shop, plain)["colours"]["accent"] == GREEN and logo_of(shop, own)["what"] == "another logo"


def test_a_second_thought_reaches_the_boards_on_which_nothing_was_made(branded):
    board = call(branded, "style", account=branded.account, action="fork", pack="plain")["board"]["id"]
    before = logo_of(branded, board)["sha256"]
    done = say(branded, said="the other green, and the other logo", accent="#8bc34a", logo=2)
    assert done["boards_with_it"] == [board] and look_of(branded, board)["colours"]["accent"] == "#8bc34a" and logo_of(branded, board)["sha256"] != before


def test_an_account_without_a_brand_works_as_before(shop):
    board = call(shop, "style", account=shop.account, action="fork", pack="product-commercial")
    pack = catalog.load_pack("product-commercial")["look"]
    assert look_of(shop, board["board"]["id"])["colours"]["accent"] == pack["accent"] and logo_of(shop, board["board"]["id"]) is None and "with the brand" not in board["did"]
    came = bring(shop, "one-photo-three-facts")
    assert {"accent", "ink", "paper"} <= {one["id"] for one in came["swap"]} and "brand" not in came


def test_two_starter_films_in_a_row_ask_nothing_of_the_brand(branded, tmp_path, monkeypatch):
    """The second film of an Account has the logo, the colours and the type by itself, and so has the first."""
    home = films.folder()
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")

    def with_a_logo(record, plan, media):       # a film that asks for a logo as a file too
        record["swap"].append({"id": "sign", "what": "The logo", "ask": "What is your logo?", "takes": "logo", "cost": "free", "at": [{"media": "media/lamp.jpg"}]})
        record["swap"] = [one for one in record["swap"] if not (one["takes"] == "photo" and one["at"][0].get("media") == "media/lamp.jpg")]
    second = film(tmp_path / "films", change=with_a_logo).name
    shutil.copytree(home / "one-photo-three-facts", tmp_path / "films" / "one-photo-three-facts")
    mine = branded.for_account(branded.account)
    for slug in ("one-photo-three-facts", second):
        came = bring(branded, slug)
        asked = [one for one in came["swap"] if one["takes"] in ("colour", "logo")]
        assert not asked and came["brand"]["on_it"] == ["colours", *(["type"] if slug != second else []), "logo"], asked      # the made-up film sets no headline
        board = came["board"]["id"]
        assert look_of(branded, board)["colours"]["accent"] == GREEN and look_of(branded, board)["captions"]["font"] == "plus-jakarta-sans" and logo_of(branded, board)
        made = swap(branded, came["film"]["run"], theirs(came), dry_run=False)
        assert made["ok"], made["errors"]
        assert look_of(branded, board)["colours"]["accent"] == GREEN
        run = mine.path("runs", made["run"])
        scenes = " ".join(one.read_text() for one in run.glob("scenes/*.html"))
        if slug == "one-photo-three-facts":
            assert "fonts/plus-jakarta-sans.ttf" in scenes and "fonts/baskervville-italic.ttf" not in scenes, "the headlines stand in the type of the brand"
        else:
            assert json.loads((run / "run.json").read_text())["film"]["given"]["sign"]["path"] == "brand/logo.png"


def test_the_logo_stands_where_the_name_stood_alone(branded):
    mine, name = branded.for_account(branded.account), "Harbor Loaf"
    film_ = {"record": {"example": [{"says": "Noor & Pine", "is": "name"}], "swap": [{"id": "name", "takes": "words", "at": [{"scene": "scenes/end.html", "text": "Noor & Pine"}]}]}}
    face = '@font-face { font-family: TikTok; src: url("fonts/tiktok-sans.ttf"); font-weight: 300 900 }'
    for colour, ground in (("#2a1c12", "light"), ("#fff", "dark"), ("var(--ink)", "light"), ("var(--paper)", "dark")):
        pages = {"scenes/end.html": f"<style>{face} #q {{ font: 800 128px/1 TikTok; color: {colour} }}</style><div id=\"q\">{name}</div><p>By {name}</p>"}
        plan, own = {"edit": {"beats": [{"id": "end", "scene": "scenes/end.html"}]}}, {}
        brand.on_film(mine, film_, plan, pages, {"name": name}, own)
        assert own == {"media/brand-logo.png": f"brand/logo-on-{ground}.png"} and plan["edit"]["beats"][0]["media"] == ["media/brand-logo.png"]
        assert f'alt="{name}"' in pages["scenes/end.html"] and f"By {name}" in pages["scenes/end.html"] and "fonts/plus-jakarta-sans.ttf" in pages["scenes/end.html"]


def test_the_name_of_a_product_is_not_replaced_by_the_logo_of_the_brand(branded):
    mine = branded.for_account(branded.account)
    page_ = "<style>#q { font: 800 %dpx/1 Lora; color: #fff }</style><div id=\"q\">%s</div>"
    film_ = {"record": {"example": [{"says": "Noor & Pine", "is": "name"}], "swap": [{"id": "name", "takes": "words", "at": [{"scene": "scenes/end.html", "text": "Noor & Pine"}]}]}}

    def shows(name: str, px: int = 128, slot: bool = False) -> tuple[bool, bool]:
        film__ = {"record": {**film_["record"], "swap": [*film_["record"]["swap"], *([{"id": "sign", "takes": "logo", "at": [{"media": "media/sign.svg"}]}] if slot else [])]}}
        pages = {"scenes/end.html": page_ % (px, name)}
        brand.on_film(mine, film__, {}, pages, {"name": name, "sign": {"path": "brand/logo.png"}}, {})
        text = pages["scenes/end.html"]
        return "brand-logo" in text, f">{name}<" in text
    account = accounts.get(branded, branded.account)["name"]
    assert all(shows(name) == (True, False) for name in (account, account.upper(), "harborloaf.example"))
    assert all(shows(name) == (False, True) for name in (f"{account} Ovens", f"The {account}", f"{account}, the bakery", "Ovens"))
    assert shows(account, px=30) == (False, True), "in so small a line nobody can read a logo"
    assert shows(account, slot=True) == (False, False) and shows(f"{account} Ovens", slot=True) == (False, True), "where the film has a place for the logo, the product stands beside it"


@pytest.mark.parametrize("slug", films.slugs())
def test_a_starter_film_wears_what_its_answer_says(branded, slug):
    """The type of the brand on every headline, also where a scene draws its words, and the logo, or an answer that claims neither."""
    mine, film__ = branded.for_account(branded.account), films.load(slug)
    board = call(branded, "style", account=branded.account, action="fork", pack=film__["record"]["style"])["board"]["id"]      # some films fetch their clips first, and none is needed here
    came = brand.known(mine, film__, board, films.asks(film__))[1]
    assert came["on_it"] == (["colours"] if slug == "si-quieres-las-comes" else ["colours", "type", "logo"]), "chalk is chalk"
    assert ("keeps its own letters" in came["why"]) is ("type" not in came["on_it"])
    name, scenes = accounts.get(branded, branded.account)["name"], brand._scenes(film__["texts"])
    given = {swap["id"]: name for swap in film__["record"]["swap"] if any(at.get("text") for at in swap["at"])} | {swap["id"]: {"path": "brand/logo.png"} for swap in film__["record"]["swap"] if swap["takes"] == "logo"}
    pages, own = dict(scenes), {}
    for swap, spot in brand._spots(film__, scenes):
        pages[spot["scene"]] = pages[spot["scene"]].replace(html.escape(spot["text"], quote=False), name)
    brand.on_film(mine, film__, json.loads(json.dumps(film__["plan"])), pages, given, own)
    for one, was in scenes.items():
        if "type" in came["on_it"] and any(f"font-family: {family}" in was for family in brand._headline({one: was})):
            assert "fonts/plus-jakarta-sans.ttf" in pages[one], one
            if "plus-jakarta" not in was:
                assert not re.search(rf"px(?:/[\d.]+)? (?:{'|'.join(brand._headline(scenes))})\b", pages[one]) and brand.OF_THEIRS in pages[one], "no line still asks for the font of the film"
    if "logo" in came["on_it"]:
        assert "logo" in given or "brand-logo" in "".join(pages.values()) and own and all(mine.path(path).is_file() for path in own.values())


def test_a_logo_can_be_read_on_the_main_colour_too():
    orange = (0, 79, 255)      # as OpenCV has it
    logo = sign(((0, 40, 60, 60), orange), ((80, 0, 280, 60), (20, 20, 20)))
    plate = pictures.on_ground(logo, (255, 79, 0))
    assert plate.shape[0] > logo.shape[0] and tuple(plate[10, plate.shape[1] // 2, :3]) == (255, 255, 255), "the part in the very colour of the ground would be gone"
    assert pictures.on_ground(logo, (250, 250, 248)) is logo


def test_a_font_of_the_brand_that_lacks_a_letter_leaves_the_film_its_own(branded):
    pages = {"scenes/end.html": '<style>@font-face { font-family: Inter; src: url("fonts/inter-variable.ttf"); font-weight: 100 900 } p { font: 800 90px/1 Inter }</style><p>Хлеб у пет</p>'}
    before = dict(pages)
    notes = brand.on_film(branded.for_account(branded.account), {"record": {"example": [], "swap": []}}, {}, pages, {}, {})
    assert pages == before and "keeps its own letters" in notes[0]


def test_a_brand_goes_with_its_account_to_another_computer(branded, tmp_path):
    from core import sync
    from tests import corekit
    bundle = tmp_path / "account.zip"
    sync.export_account(branded, branded.account, bundle)
    there = corekit.stage(tmp_path / "there")
    sync.import_account(there, bundle)
    moved = accounts.get(there, branded.account)["brand"]
    assert moved["accent"] == GREEN and there.for_account(branded.account).path(moved["logo"]["file"]).is_file()


def test_a_pale_part_of_a_logo_is_not_thinned_out_with_the_ground():
    flat = np.full((120, 400, 3), 255, np.uint8)
    flat[30:90, 40:200], flat[30:90, 200:360] = (0, 0, 0), (211, 197, 152)
    clear = brand_look.cleared(cv2.imencode(".png", cv2.GaussianBlur(flat, (3, 3), 0))[1].tobytes())
    assert tuple(clear[clear.shape[0] // 2, clear.shape[1] * 3 // 4]) == (211, 197, 152, 255) and clear[0, 0, 3] == 0


def test_a_tile_in_the_colour_of_the_page_is_no_part_of_the_logo():
    logo = sign(((0, 0, 80, 80), (255, 255, 255)), ((20, 20, 60, 60), (254, 97, 0)), ((100, 20, 280, 60), (20, 20, 20)))
    got = brand_look.untiled(logo, (255, 255, 255))
    assert got[0, 0, 3] == 0 and got.shape[0] < 50 and tuple(got[got.shape[0] // 2, 20]) == (254, 97, 0, 255)


def test_a_picture_of_a_logo_loses_its_plain_ground():
    flat = np.full((100, 400, 3), 255, np.uint8)
    flat[30:70, 60:340] = (20, 20, 200)
    clear = brand_look.cleared(cv2.imencode(".png", flat)[1].tobytes())
    assert clear.shape[1] < 320 and clear[0, 0, 3] == 0 and tuple(clear[clear.shape[0] // 2, clear.shape[1] // 2]) == (20, 20, 200, 255)
    assert brand_look.cleared(b"no picture") is None
