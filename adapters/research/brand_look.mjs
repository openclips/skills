#!/usr/bin/env node
/* Opens one page in a browser and says what is seen on it: `adapters/research/brand_look.py` starts this and decides.
 *
 * One JSON object a line comes in on stdin, and one goes out on stdout for it: `open` measures a page, `take` cuts one
 * thing out of it as a picture (and as a drawing when it is one), `fonts` measures font files, `end` closes everything.
 * The browser knows no way to the network but the proxy it is given (`public_door.py`), keeps nothing, and clicks nothing.
 */
import { createRequire } from "node:module";
import readline from "node:readline";

const [, , puppeteerPath, chromePath, door] = process.argv;
const puppeteer = createRequire(import.meta.url)(puppeteerPath);
const WIDE = 1440, HIGH = 900;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const within = (work, ms, other) => Promise.race([work, wait(ms).then(() => other)]);

/* --- what runs inside the page ------------------------------------------------------------------------------------ */

/* Tools that every look at the page needs. They are put on `window` once, under one name. */
function tools() {
  const pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  pen.canvas.width = pen.canvas.height = 1;
  const known = new Map();
  const colour = (text) => {      // any colour that CSS can write, as [r, g, b, a]
    if (!known.has(text)) {
      pen.clearRect(0, 0, 1, 1);
      pen.fillStyle = "#000";
      pen.fillStyle = text;
      pen.fillRect(0, 0, 1, 1);
      known.set(text, [...pen.getImageData(0, 0, 1, 1).data]);
    }
    return known.get(text);
  };
  const hex = ([r, g, b]) => "#" + [r, g, b].map((n) => n.toString(16).padStart(2, "0")).join("");
  function* all(root = document) {
    for (const el of root.querySelectorAll("*")) {
      yield el;
      if (el.shadowRoot) yield* all(el.shadowRoot);
    }
  }
  const up = (el) => el.parentElement || (el.getRootNode() instanceof ShadowRoot ? el.getRootNode().host : null);
  const seen = (el) => {
    const box = el.getBoundingClientRect();
    return box.width >= 2 && box.height >= 2 && box.right > 0 && box.left < innerWidth
      && (!el.checkVisibility || el.checkVisibility({ opacityProperty: true, visibilityProperty: true }));
  };
  const words = (el) => (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim();
  const hint = (el) => ["class", "id", "alt", "title", "aria-label", "data-testid", "data-test", "src", "itemprop", "name"].map((k) => el.getAttribute?.(k) || "").join(" ");
  const CONSENT = /cookie|consent|gdpr|onetrust|didomi|usercentrics|cookiebot|trustarc|privacy-?(?:banner|notice|popup)|kolačić|kolacic|datenschutz/i;
  function clear() {              // what lies over the page is hidden, and nothing is clicked
    for (const el of all()) {
      const style = getComputedStyle(el);
      if (style.display === "none") continue;
      const over = style.position === "fixed" || style.position === "sticky";
      const asks = el.matches("dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]");
      const said = CONSENT.test(`${el.id} ${el.getAttribute("class") || ""}`) && !el.matches("html, body, main, header, a, button, script");
      if (!over && !asks && !said) continue;
      const box = el.getBoundingClientRect();
      const much = Math.min(box.width, innerWidth) * Math.min(box.height, innerHeight) / (innerWidth * innerHeight);
      const top = el.matches("header, nav") || el.querySelector("header, nav, h1") || (box.top <= 4 && box.height < 220);
      const about = over && CONSENT.test(words(el).slice(0, 600));
      if ((said && (over || box.height < 500)) || (asks && !top) || about || (over && much > .3 && !top)) el.style.setProperty("display", "none", "important");
    }
    for (const el of [document.documentElement, document.body]) el?.style.setProperty("overflow", "visible", "important");
  }
  if (window.__look?.sheet) {     // a second look at the same page begins with all of it to be seen
    window.__look.sheet.disabled = true;
    window.__look.shown?.forEach((one) => one.style.removeProperty("visibility"));
  }
  window.__look = { colour, hex, all, up, seen, words, hint, clear, picks: [] };
}

/* What stands behind points of the window: a colour, the colours between which one runs, or a picture. The caller holds each against what is seen there. */
function ground() {
  const { colour, hex, up } = window.__look;
  const hit = new CSSStyleSheet(), out = [], sheets = document.adoptedStyleSheets;
  hit.replaceSync("*{pointer-events:auto!important}");
  document.adoptedStyleSheets = [...sheets, hit];
  const stays = (el) => { for (; el; el = up(el)) if (/fixed|sticky/.test(getComputedStyle(el).position)) return true; return false; };
  for (let x = 20; x < innerWidth; x += innerWidth / 32) {
    for (let y = 12; y < innerHeight; y += innerHeight / 20) {
      let found = null, stops;
      const under = document.elementsFromPoint(x, y);
      if (under[0]?.closest("footer, [role=contentinfo]") || (scrollY > 0 && stays(under[0]))) continue;   // a bar that goes along was counted at the top
      for (const at of under.flatMap((el) => el.shadowRoot ? [...el.shadowRoot.elementsFromPoint(x, y).filter((one) => one !== el), el] : [el])) {
        const style = getComputedStyle(at);
        if (at.matches("img, video, canvas, iframe, object, svg *") || /url\(/.test(style.backgroundImage)) found = "picture";
        else if (/gradient/.test(style.backgroundImage) && (stops = [...style.backgroundImage.matchAll(/(?:rgb|hsl|color|lab|lch|oklab|oklch)a?\([^()]*\)/g)].map((one) => colour(one[0]))).length && stops.every((one) => one[3] > 242)) found = [...new Set(stops.map(hex))].join(" ");
        else if (colour(style.backgroundColor)[3] > 242) found = hex(colour(style.backgroundColor));
        if (found) break;
      }
      const head = !!under[0]?.closest('header, nav, [role=banner], [role=navigation], [class*="header" i], [id*="header" i], [class*="navbar" i], [class*="masthead" i]') && !under[0].closest("main");
      out.push([Math.round(x), Math.round(y), found || "#ffffff", head]);
    }
  }
  document.adoptedStyleSheets = sheets;
  return out;
}

/* The things of the page: what can be its logo (`first`), and later its words and buttons, once all of it came into view. */
function measure(first) {
  const L = window.__look, { colour, hex, all, up, seen, words, hint } = L;
  const here = new URL(location.href), site = here.hostname.replace(/^www\./, "");
  const NAMED = /logo|word-?mark|brand(?![a-z]*(?:s\b|ing))|site-?(?:title|name|branding)/i;
  const at = (box) => ({ x: Math.round(box.left + scrollX), y: Math.round(box.top + scrollY), w: Math.round(box.width), h: Math.round(box.height) });
  const leads = (el) => {         // where a link goes: home, elsewhere on the site, or away
    const link = el.closest("a[href]");
    if (!link) return null;
    let to;
    try { to = new URL(link.href, here); } catch { return null; }
    if (!/^https?:$/.test(to.protocol)) return null;
    const host = to.hostname.replace(/^www\./, "");
    if (host !== site) return host.endsWith("." + site) || site.endsWith("." + host) ? "site" : "away";
    const path = to.pathname.replace(/\/(?:index|home|default)(?:\.\w+)?\/?$/i, "/");
    return /^\/(?:[a-z]{2}(?:[-_][a-z]{2,4})?(?:\/[a-z]{2})?\/?)?$/i.test(path) || path.replace(/\/$/, "") === here.pathname.replace(/\/$/, "") ? "home" : "site";
  };
  const above = (el, most, test) => { for (let n = 0; el && n < most; n++, el = up(el)) if (test(el)) return el; return null; };
  const headOf = (el) => above(el, 30, (one) => one.matches?.("header, nav, [role=banner], [role=navigation]") || /(?:^|[\s_-])(?:header|navbar|topbar|masthead|navigation)(?:$|[\s_-])/i.test(`${one.id} ${one.getAttribute?.("class") || ""}`) && one.getBoundingClientRect().height < 400);
  const footOf = (el) => above(el, 30, (one) => one.matches?.("footer, [role=contentinfo]") || /(?:^|[\s_-])footer(?:$|[\s_-])/i.test(`${one.id} ${one.getAttribute?.("class") || ""}`));
  const drawn = (style) => /url\(/.test(style.backgroundImage) ? ["background", style.backgroundImage] : /url\(/.test(style.maskImage || "") ? ["mask", style.maskImage] : null;

  function meta(name) { return document.querySelector(`meta[name="${name}" i], meta[property="${name}" i]`)?.content?.slice(0, 500) || ""; }
  function declared() {    // what the site tells a search engine of itself
    const out = [];
    for (const one of document.querySelectorAll('script[type="application/ld+json"]')) {
      const dig = (value, deep = 0) => {
        if (!value || typeof value !== "object" || deep > 6) return;
        if (/Organization|LocalBusiness|Store|Restaurant|Corporation|Brand|WebSite|Dentist|Clinic|Business/.test(String(value["@type"])) && (value.logo || value.name)) {
          const logo = Array.isArray(value.logo) ? value.logo[0] : value.logo;
          out.push({ name: String(value.name || "").slice(0, 80), logo: String(logo?.url || logo?.contentUrl || (typeof logo === "string" ? logo : "")).slice(0, 500) });
        }
        for (const inner of Object.values(value)) dig(inner, deep + 1);
      };
      try { dig(JSON.parse(one.textContent)); } catch { /* a page can hold broken data */ }
    }
    return out.slice(0, 6);
  }
  if (first) return things();
  function things() {      // what can be the logo
  const marks = [];
  for (const el of all()) {
    if (marks.length > 400) break;
    let kind = null, src = "";
    if (el.localName === "img") { kind = "img"; src = el.currentSrc || el.src; }
    else if (el.localName === "svg" && !el.parentElement?.closest("svg")) kind = "svg";
    else if (el instanceof HTMLElement) {
      const [own] = [drawn(getComputedStyle(el)), drawn(getComputedStyle(el, "::before")), drawn(getComputedStyle(el, "::after"))].filter(Boolean);
      if (own) { kind = own[0]; src = (own[1].match(/url\("?([^")]*)"?\)/) || [])[1] || ""; }
    }
    if (!kind || !seen(el) || (kind === "img" && el.complete && el.naturalWidth < 5)) continue;     // a stand-in for a picture that comes later is none
    const box = el.getBoundingClientRect();
    if (box.width > 700 || box.height > 420 || box.width < 12 || box.height < 8 || box.bottom + scrollY <= 0) continue;
    marks.push({ el, kind, src });
  }
  // A small tile under a logo, in a colour or drawn, is a part of it, such as the square of a white letter. A bar across the page is none.
  const tile = (el) => {
    const inner = el.getBoundingClientRect(), text = words(el), many = marks.filter((one) => el === one.el || el.contains(one.el)).length;
    for (let n = 0, one = up(el); one && n < 5; n++, one = up(one)) {
      const box = one.getBoundingClientRect(), style = getComputedStyle(one), own = colour(style.backgroundColor);
      if (box.width > Math.max(2.6 * inner.width, inner.width + 90) || box.height > Math.max(3 * inner.height, inner.height + 90) || box.width > 420 || words(one) !== text || marks.filter((other) => other.el !== one && one.contains(other.el)).length > Math.max(1, many)) return null;
      if (box.width < inner.width + 4 && box.height < inner.height + 4) continue;
      if (own[3] < 242 && /url\(/.test(style.backgroundImage)) return { n: L.picks.push(one) - 1, ...at(box) };
      if (own[3] < 242) continue;
      let out = up(one);
      while (out && colour(getComputedStyle(out).backgroundColor)[3] < 242) out = up(out);
      const beside = out ? colour(getComputedStyle(out).backgroundColor) : [255, 255, 255, 255], far = Math.hypot(...[0, 1, 2].map((k) => own[k] - beside[k]));
      return far > 60 && Math.min(own[0], own[1], own[2]) < 235 ? { n: L.picks.push(one) - 1, ...at(box) } : null;
    }
    return null;
  };
  // The same picture in a larger size: what a page keeps for a finer screen, and the file that a picture service makes it from.
  const larger = (el, src) => {
    const sets = [el.srcset, ...[...(el.closest("picture")?.querySelectorAll("source") || [])].map((one) => one.srcset)].filter(Boolean).flatMap((set) => set.split(/,\s+/)).map((one) => one.trim().split(/\s+/));
    const first = sets.sort((a, b) => parseFloat(b[1] || 1) - parseFloat(a[1] || 1))[0]?.[0], out = [];
    for (const one of [first, src]) {
      try {
        const whole = new URL(one, here), inner = whole.searchParams.get("url") || whole.searchParams.get("src");
        if (inner) out.push(new URL(inner, here).href);
        if (/[?&](?:w|width|h|height|size|sz|wid|hei)=\d+/i.test(whole.search)) { for (const key of ["w", "width", "h", "height", "size", "sz", "wid", "hei"]) whole.searchParams.delete(key); out.push(whole.href); }
      } catch { /* no address */ }
    }
    if (first) out.push(new URL(first, here).href);
    return [...new Set(out)].filter((one) => /^https?:/.test(one) && one !== src).slice(0, 4);
  };
  const mark = (el, kind, src) => {
    const link = el.closest("a[href]"), names = [];
    for (let n = 0, one = el; one && n < 5; n++, one = up(one)) if (!one.matches("body, html, main")) names.push(hint(one));
    const inner = el.localName === "svg" ? [...el.querySelectorAll("title, desc")].map((one) => one.textContent).join(" ") : "";
    let crowd = 0;
    for (let n = 0, one = up(el); one && n < 7; n++, one = up(one)) {   // how many alike stand beside it: customers come in rows
      const many = marks.filter((other) => one.contains(other.el) && other.el.getBoundingClientRect().height < 160).length;
      if (many >= 4) { crowd = many; break; }
    }
    return { n: L.picks.push(el) - 1, kind, src: src.slice(0, 2000), ...at(el.getBoundingClientRect()), larger: kind === "img" ? larger(el, src) : [],
      own: `${hint(el)} ${inner}`.trim().slice(0, 300), named: NAMED.test(names.slice(0, 3).join(" ") + inner), near: NAMED.test(names.join(" ")), said: `${el.getAttribute("alt") || el.getAttribute("aria-label") || inner} ${link?.getAttribute("aria-label") || link?.title || ""}`.trim().slice(0, 200),
      leads: leads(el), head: !!headOf(el), foot: !!footOf(el), button: !!el.closest("button, [role=button], input, select"), crowd, text: words(el).slice(0, 80), link: link ? words(link).slice(0, 80) : "" };
  };
  const logos = marks.map(({ el, kind, src }) => mark(el, kind, src));
  for (const link of all()) {     // a link home is one thing when words or several drawings stand in it together
    if (link.localName !== "a" || leads(link) !== "home" || !seen(link)) continue;
    const box = link.getBoundingClientRect(), inside = marks.filter((one) => link.contains(one.el)), text = words(link);
    if (box.width > 700 || box.height > 260 || (box.top + scrollY > 500 && !footOf(link))) continue;
    if (text && text.length <= 60) logos.push({ ...mark(link, inside.length ? "mixed" : "text", ""), inside: inside.length });
    else if (!text && inside.length > 1) logos.push({ ...mark(link, "mixed", ""), inside: inside.length });
  }
  for (const el of all()) {       // a name in letters that leads nowhere, as on a small site
    if (logos.length > 460 || !NAMED.test(hint(el)) || el.closest("a[href], svg") || el.children.length > 3 || !seen(el)) continue;
    const text = words(el), box = el.getBoundingClientRect();
    if (text && text.length <= 40 && box.height < 160 && box.top + scrollY < 400 && !el.querySelector("img, svg")) logos.push(mark(el, "text", ""));
  }

  for (const one of logos) if (NAMED.test(one.own) || one.leads === "home" || one.head) one.tile = tile(L.picks[one.n]);
  // a head that slides in later, or a banner that was put away, holds the logo too: it is named here, and not measured
  const hidden = [...document.images].filter((el) => !marks.some((one) => one.el === el) && NAMED.test(hint(el)) && /^https?:/.test(el.currentSrc || el.src))
    .map((el) => ({ src: el.currentSrc || el.src, said: `${el.alt} ${el.title} ${(el.currentSrc || el.src).split(/[?#]/)[0].split("/").pop()}`.slice(0, 300), wide: el.naturalWidth })).slice(0, 30);
  return { url: location.href, title: document.title.slice(0, 300), name: meta("og:site_name") || meta("application-name"), language: document.documentElement.lang, chars: (document.body?.innerText || "").replace(/\s+/g, " ").trim().length, logos, hidden, declared: declared(),
    icons: [...document.querySelectorAll('link[rel~="apple-touch-icon" i], link[rel~="icon" i], link[rel="apple-touch-icon-precomposed" i]')].sort((a, b) => /apple/i.test(b.rel) - /apple/i.test(a.rel) || (parseInt(b.sizes?.value) || 0) - (parseInt(a.sizes?.value) || 0)).map((one) => one.href).slice(0, 3),
    preview: meta("og:image") };
  }

  // --- the words, by how much of them is seen
  const texts = {}, heads = {};
  const reader = (root) => {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walk.nextNode(); node; node = walk.nextNode()) {
      const said = node.data.replace(/\s+/g, " ").trim(), el = node.parentElement;
      if (!said || !el || el.closest("script, style, noscript, template") || !seen(el)) continue;
      const style = getComputedStyle(el), px = parseFloat(style.fontSize), [r, g, b, a] = colour(style.webkitTextFillColor || style.color);
      const top = el.getBoundingClientRect().top + scrollY;
      if (a < 100 || top > 6000) continue;
      const link = el.closest("a, button, [role=button]");
      const key = hex([r, g, b]) + (link ? " link" : px >= 28 ? " head" : "");
      texts[key] = (texts[key] || 0) + Math.min(said.length, 200) * px * (px >= 28 ? 1.6 : 1);
      if (px >= 18 && said.length > 1 && !link?.closest("header, nav")) {
        const face = [style.fontFamily, style.fontWeight, style.fontStyle].join("|"), title = el.closest("h1, h2, [role=heading]");
        const one = (heads[face] ||= { family: style.fontFamily, weight: +style.fontWeight || 400, style: style.fontStyle, stretch: style.fontStretch, capitals: 0, share: 0, px: 0, sample: "", n: -1 });
        const share = px ** 1.5 * Math.min(said.length, 40) * (title ? 2.2 : 1) * (top < 1800 ? 1.4 : 1);
        if (share > (one.best || 0)) Object.assign(one, { best: share, sample: words(title || el).slice(0, 80), px, n: L.picks.push(el) - 1 });
        one.share += share;
        one.capitals += style.textTransform === "uppercase" ? share : 0;
      }
    }
    for (const el of root.querySelectorAll?.("*") || []) if (el.shadowRoot) reader(el.shadowRoot);
  };
  reader(document.body);

  // --- what a person is asked to press: the coloured part itself, which is often a piece inside a larger link
  const buttons = [];
  for (const el of all()) {
    const press = el.closest("a, button, input[type=submit], input[type=button], [role=button]");
    if (!press || !seen(el)) continue;
    const under = [null, "::before", "::after"].map((part) => getComputedStyle(el, part)).filter((one, k) => !k || one.content !== "none");
    const style = under.find((one) => colour(one.backgroundColor)[3] > 230) || under[0], flat = colour(style.backgroundColor), box = el.getBoundingClientRect();
    const mixed = (style.backgroundImage.match(/gradient.*?((?:rgba?|oklch|oklab|hsla?|color|lab|lch)\([^()]*\)|#[0-9a-f]{3,8})/i) || [])[1];
    if (flat[3] < 230 && !mixed) continue;
    const text = words(el) || el.value || "";
    if (el !== press && text !== words(press)) continue;      // a small tag on a card that is a link is no button
    if (!text || text.length > 45 || box.top + scrollY < 0 || box.width < 48 || box.height < 28 || box.height > 110 || box.width > 620 || buttons.some((one) => one.press === press)) continue;
    buttons.push({ press, ground: hex(flat[3] > 230 ? flat : colour(mixed)), text: text.slice(0, 45), ...at(box), foot: !!footOf(el) });
  }

  // --- what the site says of its own colours
  const vars = {};
  for (const root of [document.documentElement, document.body]) {
    const style = getComputedStyle(root), names = style.length ? [...style].filter((one) => one.startsWith("--")) : [];
    const rules = names.length ? names : [...document.styleSheets].flatMap((sheet) => { try { return [...sheet.cssRules]; } catch { return []; } })
      .filter((rule) => /^(?::root|html|body)\b/.test(rule.selectorText || "")).flatMap((rule) => [...rule.style].filter((one) => one.startsWith("--")));
    for (const name of new Set(rules)) {
      const value = style.getPropertyValue(name).trim();
      if (/(?:^|-)(?:primary|brand|accent|theme|main)(?:-|$)/i.test(name) && value && CSS.supports("color", value) && colour(value)[3] > 230 && Object.keys(vars).length < 40) vars[name] = hex(colour(value));
    }
  }
  const large = Object.values(heads).filter((one) => one.px >= 24);
  return { theme: meta("theme-color"), mask: document.querySelector('link[rel="mask-icon"]')?.getAttribute("color") || "", texts, heads: large.length ? large : Object.values(heads), buttons: buttons.slice(0, 80).map(({ press, ...one }) => one), vars };
}

/* The shape of a font as it stands on a page: how wide, how heavy, how tall its small letters are, and whether it has serifs. */
function shapes(faces) {
  const EM = 200, pen = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  pen.canvas.width = pen.canvas.height = 2 * EM;
  const runs = (row) => { const out = []; let start = -1; for (let x = 0; x <= row.length; x++) { const on = x < row.length && row[x]; if (on && start < 0) start = x; if (!on && start >= 0) { out.push(x - start); start = -1; } } return out; };
  const print = (letter) => {
    pen.clearRect(0, 0, 2 * EM, 2 * EM);
    pen.fillText(letter, EM / 2, 1.5 * EM);
    const data = pen.getImageData(0, 0, 2 * EM, 2 * EM).data, rows = [];
    for (let y = 0; y < 2 * EM; y++) { const row = new Uint8Array(2 * EM); let any = 0; for (let x = 0; x < 2 * EM; x++) any |= (row[x] = data[(y * 2 * EM + x) * 4 + 3] > 127 ? 1 : 0); if (any) rows.push(row); }
    return rows;
  };
  const first = (rows, share) => runs(rows[Math.min(rows.length - 1, Math.floor(rows.length * share))])[0] || 0;
  const left = (rows, share) => rows[Math.min(rows.length - 1, Math.floor(rows.length * share))].indexOf(1);
  return faces.map(({ family, weight, style }) => {
    pen.font = `${style} ${weight} ${EM}px ${family}`;
    pen.textBaseline = "alphabetic";
    const line = "Hamburgefonstiv quick brown fox jumps";
    const x = pen.measureText("x").actualBoundingBoxAscent / EM, cap = pen.measureText("H").actualBoundingBoxAscent / EM;
    const letters = ["H", "n", "h", "m", "i"].map(print).filter((rows) => rows.length > 20), H = print("H"), o = print("o");
    if (H.length < 20 || o.length < 10) return null;
    const stem = first(H, .3), foot = letters.map((rows) => first(rows, .985) / Math.max(1, first(rows, .72)));
    const middle = Math.max(0, o[Math.floor(o.length / 2)].indexOf(1) + Math.floor((o[Math.floor(o.length / 2)].lastIndexOf(1) - o[Math.floor(o.length / 2)].indexOf(1)) / 2));
    const thin = runs(Uint8Array.from(o, (row) => row[middle]))[0] || 0;
    return { wide: pen.measureText(line).width / EM / line.length / (x || .5), x: x / (cap || .7), cap, stem: stem / EM / (x || .5), thin: thin / Math.max(1, runs(o[Math.floor(o.length / 2)])[0] || 1),
      serif: foot.filter((one) => one > 1.4).length / Math.max(1, foot.length), slant: (left(H, .1) - left(H, .9)) / (H.length * .8), mono: Math.abs(pen.measureText("i").width - pen.measureText("m").width) < 2 };
  });
}

/* A drawing that stands in the page, as a file of its own: what the page's styles gave it is written into it. */
function drawing(n) {
  const svg = window.__look.picks[n], box = svg.getBoundingClientRect(), NS = "http://www.w3.org/2000/svg";
  const copy = svg.cloneNode(true), was = [svg, ...svg.querySelectorAll("*")], now = [copy, ...copy.querySelectorAll("*")];
  const { colour, hex } = window.__look;
  const paint = (value) => /^(?:none|url|context)/.test(value) ? value.replace(/url\("?[^"#)]*#([^")]+)"?\)/, "url(#$1)") : hex(colour(value));
  was.forEach((el, k) => {
    const style = getComputedStyle(el), to = now[k];
    for (const { name } of [...to.attributes]) if (/^on/i.test(name) || ["class", "style", "id"].includes(name) && name !== "id") to.removeAttribute(name);
    if (el.closest("defs, symbol, clipPath, mask") && k) { if (/^(?:stop)$/.test(el.localName)) { to.setAttribute("stop-color", hex(colour(style.stopColor))); to.setAttribute("stop-opacity", style.stopOpacity); } return; }
    if (style.display === "none" || style.visibility === "hidden") { to.setAttribute("display", "none"); return; }
    to.setAttribute("fill", paint(style.fill));
    to.setAttribute("stroke", paint(style.stroke));
    for (const [key, value] of [["fill-opacity", style.fillOpacity], ["stroke-opacity", style.strokeOpacity], ["opacity", style.opacity], ["stroke-width", style.strokeWidth], ["fill-rule", style.fillRule], ["clip-rule", style.clipRule],
      ["stroke-linecap", style.strokeLinecap], ["stroke-linejoin", style.strokeLinejoin]]) if (value && !(value === "1" && /opacity/.test(key))) to.setAttribute(key, value);
    if (style.transform !== "none" && k && !el.hasAttribute("transform")) to.setAttribute("transform", style.transform);
  });
  const more = document.createElementNS(NS, "defs");
  for (let round = 0; round < 3; round++) {    // what it takes from another drawing of the page, such as a sheet of symbols
    const text = new XMLSerializer().serializeToString(copy) + new XMLSerializer().serializeToString(more);
    for (const id of new Set([...text.matchAll(/(?:url\(#|href="#)([^")]+)/g)].map((one) => one[1]))) {
      if (copy.querySelector(`[id="${CSS.escape(id)}"]`) || more.querySelector(`[id="${CSS.escape(id)}"]`)) continue;
      const found = document.getElementById(id);
      if (found) more.append(found.cloneNode(true));
    }
  }
  if (more.childNodes.length) copy.prepend(more);
  copy.setAttribute("xmlns", NS);
  if (!copy.getAttribute("viewBox")) copy.setAttribute("viewBox", `0 0 ${svg.width.baseVal.value || box.width} ${svg.height.baseVal.value || box.height}`);
  copy.setAttribute("width", String(+box.width.toFixed(2)));
  copy.setAttribute("height", String(+box.height.toFixed(2)));
  copy.setAttribute("color", hex(colour(getComputedStyle(svg).color)));
  return new XMLSerializer().serializeToString(copy);
}

/* --- the browser ---------------------------------------------------------------------------------------------------- */

const bare = /headless-shell/.test(chromePath);
const browser = await puppeteer.launch({
  executablePath: chromePath, headless: bare ? "shell" : true, defaultViewport: { width: WIDE, height: HIGH, deviceScaleFactor: 1 }, acceptInsecureCerts: false, pipe: true,     // no port of this computer listens for orders to it
  args: [
    // the door is the only way out: also for this computer's own names, and without a look at a name beside it
    `--proxy-server=${door}`, "--proxy-bypass-list=<-loopback>", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
    "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--disable-background-networking", "--disable-component-update", "--disable-sync", "--no-pings", "--mute-audio", "--hide-scrollbars",
  ],
});
const context = await browser.createBrowserContext({ downloadBehavior: { policy: "deny" } });
const page = await context.newPage();
const lines = await page.createCDPSession();
const files = new Map();
let busy = 0;

page.on("dialog", (one) => one.dismiss().catch(() => {}));
page.on("popup", (one) => one?.close().catch(() => {}));
page.on("request", () => busy++);
page.on("requestfailed", () => busy--);
page.on("requestfinished", async (one) => {
  busy--;
  const answer = one.response(), kind = answer?.headers()["content-type"] || "";
  if (/svg/.test(kind) || /\.svg(?:$|\?)/i.test(one.url())) { const blob = await answer.buffer().catch(() => null); if (blob && blob.length < 1_000_000) files.set(one.url(), blob); }
});

async function quiet(most) {
  const end = Date.now() + most;
  let still = 0;
  while (Date.now() < end && still < 500) { await wait(100); still = busy <= 2 ? still + 100 : 0; }
}

const does = {
  async open({ url, seconds, late }) {      // without `url` the page is only measured anew: some load themselves a second time, and some write their words `late`
    const end = Date.now() + seconds * 1000, left = () => Math.max(500, end - Date.now());
    if (url) await page.setUserAgent({ userAgent: (await browser.userAgent()).replace("Headless", "") });
    let status = url ? 0 : 200;
    if (url) try { status = (await page.goto(url, { waitUntil: "domcontentloaded", timeout: Math.min(14_000, left()) }))?.status() || 0; }
    catch (no) { if (page.url() === "about:blank") throw no; }
    if (late) await page.waitForFunction(() => (document.body?.innerText || "").trim().length > 40, { timeout: Math.min(6000, left() * .6) }).catch(() => 0);
    await quiet(Math.min(5000, left() * .5));
    await within(page.evaluate(() => document.fonts.ready.then(() => 1)).catch(() => 0), Math.min(2000, left()));
    for (let n = 0; ; n++) try {      // a page can send the browser on by itself
      await page.evaluate(tools);
      await page.evaluate(() => window.__look.clear());
      await wait(60);
      return { ...await page.evaluate(measure, true), status, picture: await page.screenshot({ type: "jpeg", quality: 82, encoding: "base64" }) };
    } catch (no) { if (n > 2) throw no; await wait(700); await quiet(2500); }
  },

  async look({ seconds }) {     // the rest of the page, screen after screen: many things show themselves only then
    const end = Date.now() + seconds * 1000, screens = [];
    if (!await page.evaluate(() => !!window.__look)) await page.evaluate(tools);
    await page.evaluate(() => { window.__look.shown?.forEach((one) => one.style.removeProperty("visibility")); if (window.__look.sheet) window.__look.sheet.disabled = true; });
    const tall = await page.evaluate(() => document.documentElement.scrollHeight);
    for (let n = 0; n < 5 && n * HIGH < tall && (n < 2 || Date.now() < end); n++) {
      await page.evaluate((y) => window.scrollTo({ top: y, behavior: "instant" }), n * HIGH);
      await wait(n ? 220 : 60);
      if (n) await page.evaluate(() => window.__look.clear());
      screens.push({ points: await page.evaluate(ground), picture: await page.screenshot({ type: "jpeg", quality: 70, encoding: "base64" }) });
    }
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: "instant" }));
    await wait(200);
    const facts = await page.evaluate(measure, false);
    facts.heads = facts.heads.sort((a, b) => b.share - a.share).slice(0, 5);
    await lines.send("DOM.enable");
    await lines.send("CSS.enable");
    await lines.send("DOM.getDocument");
    for (const one of facts.heads) {      // the font that the letters really stand in, not the first name of a list
      const { result } = await lines.send("Runtime.evaluate", { expression: `window.__look.picks[${one.n}]` });
      const { nodeId } = await lines.send("DOM.requestNode", { objectId: result.objectId }).catch(() => ({}));
      const { fonts } = nodeId ? await lines.send("CSS.getPlatformFontsForNode", { nodeId }).catch(() => ({ fonts: [] })) : { fonts: [] };
      const [main] = fonts.sort((a, b) => b.glyphCount - a.glyphCount);
      Object.assign(one, { font: main?.familyName || "", loaded: !!main?.isCustomFont });
    }
    const measured = await page.evaluate(shapes, facts.heads.map(({ family, weight, style }) => ({ family, weight, style })));
    facts.heads.forEach((one, k) => { one.shape = measured[k]; });
    return { ...facts, screens, html: (await page.content()).slice(0, 2_000_000) };
  },

  async take({ n, src, whole }) {      // one thing alone, on clear ground, and as large as a film needs it: `whole` keeps to its own edge
    const spot = await page.evaluate((k) => {
      const el = window.__look.picks[k], box = el.getBoundingClientRect();
      if (!window.__look.sheet) {
        window.__look.sheet = new CSSStyleSheet();
        window.__look.sheet.replaceSync("*{visibility:hidden!important;transition:none!important} html,body{background:transparent!important}");
        document.adoptedStyleSheets = [...document.adoptedStyleSheets, window.__look.sheet];
      }
      window.__look.shown?.forEach((one) => one.style.removeProperty("visibility"));
      window.__look.sheet.disabled = true;
      const parts = [el, ...el.querySelectorAll("*")];
      for (let round = 0; round < 3; round++) for (const one of [...parts]) if (one.localName === "use") {     // what it draws lies elsewhere in the page
        const from = document.getElementById((one.getAttribute("href") || one.getAttribute("xlink:href") || "").replace(/^#/, ""));
        if (from && !parts.includes(from)) parts.push(from, ...from.querySelectorAll("*"));
      }
      window.__look.shown = parts.filter((one) => one.style && getComputedStyle(one).visibility === "visible");
      window.__look.sheet.disabled = false;
      window.__look.shown.forEach((one) => one.style.setProperty("visibility", "visible", "important"));
      return { x: box.left + scrollX, y: box.top + scrollY, w: box.width, h: box.height };
    }, n);
    const natural = src && !/^data:image\/svg|\.svg(?:[?#]|$)/i.test(src) ? await within(page.evaluate(async (one) => { const picture = new Image(); picture.src = one; await picture.decode(); return [picture.naturalWidth, picture.naturalHeight]; }, src).catch(() => [0, 0]), 1500, [0, 0]) : [0, 0];
    const pad = whole ? 0 : Math.max(3, Math.min(spot.w, spot.h) * .12), x = Math.max(0, spot.x - pad), y = Math.max(0, spot.y - pad);
    const clip = { x, y, width: spot.w + spot.x - x + pad, height: spot.h + spot.y - y + pad, scale: Math.min(10, Math.max(1, 1200 / spot.w)) };
    await wait(60);
    const png = await page.screenshot({ clip, omitBackground: true, encoding: "base64", captureBeyondViewport: true });
    let svg = "";
    if (whole) svg = "";
    else if (src) svg = src.startsWith("data:image/svg+xml") ? await page.evaluate(async (one) => { const [head, ...rest] = one.split(","); return /;base64/i.test(head) ? new TextDecoder().decode(Uint8Array.from(atob(rest.join(",")), (c) => c.charCodeAt(0))) : decodeURIComponent(rest.join(",")); }, src).catch(() => "")
      : files.get(src.split("#")[0])?.toString("utf8") || "";
    else svg = await page.evaluate(drawing, n).catch(() => "");
    return { png, svg, clip, natural };
  },

  async draw({ svg, width, height }) {   // a drawing alone, as any other program will show it
    const other = await context.newPage();
    try {
      const scale = Math.min(10, Math.max(1, 1200 / width));
      await other.setContent(`<!doctype html><style>*{margin:0}html,body{background:transparent}img{display:block;width:${width}px;height:${height}px}</style><img src="data:image/svg+xml;base64,${Buffer.from(svg).toString("base64")}">`, { waitUntil: "load", timeout: 5000 });
      return { png: await other.screenshot({ clip: { x: 0, y: 0, width, height, scale }, omitBackground: true, encoding: "base64" }) };
    } finally { await other.close(); }
  },

  async image({ url, seconds }) {        // a picture that the page only names
    const other = await context.newPage();
    try {
      const answer = await other.goto(url, { timeout: seconds * 1000 });
      const blob = await answer.buffer();
      return { blob: blob.length < 8_000_000 && answer.ok() ? blob.toString("base64") : "", kind: answer.headers()["content-type"] || "" };
    } finally { await other.close(); }
  },

  async fonts({ faces }) {               // the shapes of our own fonts, measured the same way
    const other = await context.newPage();
    try {
      return { shapes: await other.evaluate(async (list, how) => {
        for (const [k, one] of list.entries()) document.fonts.add(await new FontFace(`f${k}`, Uint8Array.from(atob(one.blob), (c) => c.charCodeAt(0)), { weight: one.range, style: one.style }).load());
        return (0, eval)(`(${how})`)(list.map((one, k) => ({ family: `f${k}`, weight: one.weight, style: one.style })));
      }, faces, shapes.toString()) };
    } finally { await other.close(); }
  },
};

const say = (what) => process.stdout.write(JSON.stringify(what) + "\n");
say({ ready: true });
for await (const line of readline.createInterface({ input: process.stdin })) {
  const { does: name, ...rest } = JSON.parse(line);
  if (name === "end") break;
  try { say(await does[name](rest)); } catch (no) { say({ failed: String(no?.message || no).split("\n")[0].slice(0, 300) }); }
}
await within(browser.close(), 3000);
process.exit(0);
