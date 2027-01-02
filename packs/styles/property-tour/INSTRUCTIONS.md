# Property Tour Playbook

## Audience & Goal
A 15–30 s vertical film for a flat, a house or a holiday rental, made from the photos of its listing. It is for somebody who scrolls past listings on a phone and should know after one watch what the home is like, where it is and what it costs. Default to `footage_only`: no presenter and no voice. Sizes: `instagram/reel`, `tiktok/video` or `youtube/shorts`.

**Ask the person one question first: filmed rooms or a slideshow?** Say what each one costs for their photos and let them pick one for the whole film.

| Way | What the viewer sees | Cost |
| --- | --- | --- |
| **Filmed** (default, **Route B**) | The camera walks into each room, with real depth | One clip a room on `openclips-p-video-2-pro`: 11 credits at `480p`, 26 at `768p`, 46 at `1080p` (price of 2026-12-27). Five rooms at `480p` are 55 credits |
| **Slideshow** (**Route A**) | The real photo, moved as if a hand held it | $0.00, no key, nothing leaves the computer |

## Hook & Structure
**Sort the photos before anything else.** Put them in the Account's `inbox/`, look at every one, then write the order in the plan (`"brief": {"order": "living, kitchen, bedroom"}`) and show it in a few lines.

1. Name the room in each photo. Drop floor plans, photos with a person, dark or blurred ones, and the second photo of the same corner. A hand or the photographer's shadow at one side may be cropped away; in the middle it ends the photo.
2. Put the rest in the order in which a visitor walks: building, entrance, living room, kitchen, bedrooms, bathroom, and the strongest thing last (terrace, view, garden, pool). Two photos of one room stand next to each other.
3. Keep four to nine. With fewer ask for more photos: a film of three says less than the listing does. The best one may open the film and come back as its room.
4. Count the rooms against the listing. A home with one bedroom never gets two labels that say "Bedroom".

| Part | Seconds | What it holds |
| --- | --- | --- |
| Open | 2.2 | What it is in two to five words, the place, size and rooms, the price. The best photo stands below. Keep the title short enough for one line, or let it break into two even ones |
| Rooms | 2.5 each | One photo or clip, and one label with the room and one fact |
| Close | 4 | The price again, one line, one ask, the reference number, over the first room |

Facts that belong to no room (the lift, the garage, the way to the sea, the year it was built) go into the second line of the first labels or into the close. Pick the two that a buyer asks about first.

## Visual & Composition
- Crop each photo to `9:16` around what sells the room: the window with the view, the fireplace, the bed. For the slideshow `"framing": {"shape": "full", "focus": [0.6, 0.5]}` keeps a point in sight, counted from the left and the top.
- A clip needs its photo cut to that shape and at least 720 px wide before `plan check`: `ffmpeg -i inbox/living.jpg -vf "crop=ih*9/16:ih:(iw-ow)*0.6:0,scale=1080:1920" inbox/living-tall.jpg`, where `0` keeps the left edge of the photo and `1` the right one.
- Labels sit at the upper left inside the safe box, the same place in every shot, so the eye reads the room and not the layout.
- `look.accent` is the portal's or the agency's own colour. It carries the price, the ask and the second line of each label, and nothing else.
- **Every word comes from the listing or is plainly visible in that photo.** The size of the flat is never the size of a room. A pool in the picture is not "your pool" until the listing says so. When the photos show furniture and the home is let empty, say so on the picture.

## Editing & Pacing
**Slideshow.** Leave `items` empty and give each photo 2.5 s in `edit.visuals`: `{"source": "inbox/living.jpg", "kind": "image", "start": 2.2, "end": 4.7, "camera": "handheld"}`, with its `framing.focus`.

**Filmed.** One `video` item a room, 5 s, with one opening picture and one move forward:

```json
{"id": "living", "job": "video", "model": "openclips-p-video-2-pro", "frame": "inbox/living-tall.jpg", "seconds": 5, "shape": "9:16", "resolution": "480p", "audio_mode": "silent", "include_moodboard": false,
 "shots": [{"seconds": 5, "seen": "An unoccupied living room. The armchair slides past closer on frame left as the window comes nearer. The sofa, the curtains and the walls keep their exact shape and place.", "camera": "moves slowly forward at chest height toward the window, with a light natural sway, and settles"}]}
```

- The camera moves, nobody walks: "a person walks forward" draws a person into the flat.
- Name what stands in the room and nothing else. "Toward the kitchen wall" fitted a whole kitchen on a bare wall.
- Give the opening picture alone; this model knows no `imageRole` for it. With an `end_frame` cut from the same photo the clip turns into the flat slide of the slideshow.
- In the film play 4 s of the clip in 2.5 s: `{"item": "living", "start": 2.2, "end": 4.7, "speed": 1.6}`.
- **These photos stay photos, also in a filmed tour:** a view or a facade, a mirror or glass that takes more than a third of the frame, a bare wall where a kitchen will stand, and every picture with a watermark. They move with `camera: "handheld"` and cost nothing. A room with an ordinary window is filmed.

**Look at every clip before it goes in.** Put its last frame beside its photo. A window, door, cupboard, piece of furniture or view that is in one and not in the other ends that clip: use the photo in its place, and make no second clip unless the person asks. In the test 3 of 27 clips failed here.

The words are one scene over the whole film. Save this as `scenes/tour.html`, fill in `TOUR`, and name it in one beat: `{"id": "tour", "device": "scene", "scene": "scenes/tour.html", "media": [], "placement": "overlay", "start": 0, "end": <length>}`. Set `edit.auto_hook: false` and `edit.end_card: {"enabled": false}`, and give the opening photo `"framing": {"shape": "card", "rect": [0, 860, 1080, 1060], "radius": 0}` for its 2.2 s. The warning that this card is held under 4 s is expected.

```html
<template><div data-composition-id="tour" data-width="1080" data-height="1920">
<style>
  @font-face { font-family: Jakarta; src: url("fonts/plus-jakarta-sans.ttf"); font-weight: 200 800 }
  [data-composition-id="tour"] { position: absolute; inset: 0; overflow: hidden; color: #fff; font: 500 46px/1.25 Jakarta; --a: #9be3c3; --ink: #121316 }
  .tour-label { position: absolute; left: 64px; top: 272px; max-width: 900px; padding: 30px 38px 32px; border-radius: 22px; background: #121316e8; opacity: 0 }
  .tour-label b { display: block; font-size: 62px; line-height: 1.12; font-weight: 700 }
  .tour-label i { display: block; margin-top: 10px; font-style: normal; color: var(--a) }
  #tour-open { position: absolute; inset: 0 0 auto; height: 860px; padding: 272px 72px 0; background: var(--ink) }
  #tour-open h1 { margin: 0; text-wrap: balance; font-size: 92px; line-height: 1.04; font-weight: 800; letter-spacing: -.03em }
  #tour-open p { margin: 22px 0 26px; font-size: 50px; font-weight: 600; color: var(--a) }
  .tour-pill { display: inline-block; margin-top: 36px; padding: 24px 40px 26px; border-radius: 99px; background: var(--a); color: var(--ink); font-size: 58px; line-height: 1; font-weight: 800 }
  #tour-close { position: absolute; inset: 0; padding: 600px 72px 0; background: #0c0d0fa6; opacity: 0; font-size: 50px; line-height: 1.35 }
  #tour-close h1 { margin: 0 0 28px; font-size: 128px; line-height: 1; font-weight: 800; letter-spacing: -.04em }
</style>
<div id="tour-open"></div><div id="tour-labels"></div><div id="tour-close"></div>
<script>(() => {
  const TOUR = {   // every word comes from the listing
    open: ["Two rooms by the sea", "Old Harbour", "75 m² · 1 bedroom · 1 bathroom", "€255,000"], until: 2.2,
    rooms: [["Living room", "Opens to the terrace"], ["Kitchen", "Appliances stay"], ["Bedroom", "Faces the garden"], ["Terrace", "60 m from the sea"]], each: 2.5,
    close: ["€255,000", "75 m² · Old Harbour", "Book a viewing", "Ref. 1234"], hold: 4,
  };
  const $ = (id) => document.getElementById(id), put = (el, tag, text, cls) => { const n = document.createElement(tag); n.textContent = text; if (cls) n.className = cls; el.append(n); return n; };
  const [title, place, facts, price] = TOUR.open, tl = window.OpenClipsTimeline.timeline({ paused: true });
  put($("tour-open"), "h1", title); put($("tour-open"), "p", place); put($("tour-open"), "div", facts); put($("tour-open"), "span", price, "tour-pill");
  tl.set("#tour-open", { opacity: 0 }, TOUR.until);
  TOUR.rooms.forEach(([name, fact], i) => {
    const box = put($("tour-labels"), "div", "", "tour-label"), at = TOUR.until + i * TOUR.each; box.id = `tour-label-${i}`;
    put(box, "b", name); if (fact) put(box, "i", fact);
    tl.fromTo(`#${box.id}`, { opacity: 0 }, { opacity: 1, duration: 0.2 }, at + 0.08);
    tl.set(`#${box.id}`, { opacity: 0 }, at + TOUR.each);
  });
  const end = TOUR.until + TOUR.rooms.length * TOUR.each, [sum, line, ask, ref] = TOUR.close, close = $("tour-close");
  put(close, "h1", sum); put(close, "div", line); put(close, "span", ask, "tour-pill"); put(close, "div", ref).style.marginTop = "36px";
  tl.fromTo("#tour-close", { opacity: 0 }, { opacity: 1, duration: 0.35 }, end + 0.1);
  tl.to({}, { duration: TOUR.hold }, end);
  (window.__timelines ||= {}).tour = tl;
})()</script>
</div></template>
```

Lay a calm bed of 95–110 BPM under it as `edit.audio.music_file`, one the person may use. The sound of the clips stays off.

## Guardrails
- Follow `packs/guides/direct.md`, with one exception that belongs to this Style: its photos may stand one after the other, since a listing has photos and no film.
- Use only photos that the person may use: their own home, or a listing they are allowed to advertise. Never take the watermark of an agency off a photo.
- Never furnish, tidy, repaint or relight a room, and never change what is seen from its window. A buyer comes to see this home.
- `480p` is the cheap way that this Style was approved in. It is soft on a large screen, and `plan check` says so: offer `768p` for an ad that runs with money behind it, and say that it is a new clip at a new price.
- The film is finished when somebody who did not make it can say, after one watch with the sound off, where the home is, how big it is and what it costs.
