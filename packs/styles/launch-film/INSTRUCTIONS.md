# Launch Film Playbook

## Audience & Goal
A 12–45 s film for the day a product, a feature or a release goes out: the top of a site, X, LinkedIn, and a separate 9:16 cut. One viewer who has never heard of it should be able to say what changed, in one sentence, after one watch with the sound off. Default to `footage_only`. The film is drawn in local scenes at $0 (`kit/video/README.md` holds a whole scene to start from). A voice is optional. Sizes: `youtube/video-1080p` for a wide film, on X too, and `instagram/reel` or `tiktok/video` for a tall one.

**Settle four things before you draw, in this order.** Write them in the plan's `brief` and show them to the person in a few lines.

1. **The sentence.** "Until now, … . From today, … ." Use a fact the Account can prove. If the sentence needs an "and", it is two films.
2. **The object.** One plain thing that can live through both halves of the sentence: a bar, a card, a dot, a sheet, the product's own button. It is on screen in the first frame and in the last, and what happens to it is the story. Describe it without naming the product. If that description could open any other company's film, choose again.
3. **The music.** Pick the bed before the edit, or decide on silence and effects. The Kit has effects and no music: ask for a track the person may use, or write a plain bed in code, and give it as `edit.audio.music_file`. One bar lasts 240 ÷ BPM seconds. Write the beats in bars, start every new idea on a bar, and put the turn on the strongest hit. Without a bed, let the effects set the pulse. Under 15 s only the turn has to sit on a bar: elsewhere reading time wins.
4. **The hardest second.** Name the one second that the film cannot do without, usually the turn. Build that second first, at final quality, and nothing else.

## Hook & Structure
Build the hardest second as a scene, look at it frame by frame (`render`, `action: snapshot`), then play it alone (`action: build`, `inspect: {range_s: [a, b]}`). Show it to the person. If it does not work as a silent second, change the object and not the easing. Write the other scenes only after it holds.

| Part | Share of the film | What the viewer gets |
| --- | --- | --- |
| Open | first 10% | The object, already in trouble or already moving. No logo, no "introducing". |
| Until now | to 30% | The old way, shown as something the object has to go through. One line of text at most. |
| The turn | one second | The hardest second. The object changes for good, on the hit. |
| From today | to 80% | Two or three consequences, each a different picture, each caused by the last. Real product screens and results live here. |
| Close | last 15% | The object settles into the name, one line, one address. Hold it for its reading time and stop. |

## Visual & Composition
- Two flat grounds and one accent carry the film: a dark one for the old way, a pale one from the turn on. The accent belongs to the object alone, so the eye never has to look for it.
- Fill the frame. The object or the line under discussion takes at least a third of the short side. Change scale between shots: a detail, then the whole, then a detail.
- Draw simple shapes well and stop there. Show the product itself as real captures or an exact rebuild of a real screen, never as an invented dashboard. People, food, places and packaging come as footage or photos, never as drawings.
- Set type large in one family from `kit/fonts/`, one short line at a time. A line enters where the eye already is and leaves the same way.
- Recompose for 9:16 with its own boxes. Cropping the wide film loses the object.

## Editing & Pacing
- Cut hard inside an idea. Between two ideas let the object make the cut: `edit.joins` with `kind: carry`, its box in the old shot as `from` and its box in the new one as `to`. One to three joins in a film. `page` or `aperture` only where no object can cross.
- Give each beat its reading time (`direct.md` rule 8k), then take away words until the pace feels quick.
- Let everything that moves have a cause. If nothing pushes, pulls, opens or drops it, it stays still. Follow one long move with one short stop.
- Turn on `edit.motion_blur` for the finished film when the object crosses the frame fast, and play its fastest seconds with blur first (`action: build`, `inspect: {range_s: [a, b], motion_blur: true}`).
- Land effects on contact with `hit_at`: one soft sound for each event of the object, and the heaviest one on the turn. Leave a short hush before it. End the bed on a whole bar.

## Guardrails
- Follow `packs/guides/direct.md` on every plan, and the Account's facts for every claim, name, date and price. A number that nobody can check stays out, and a made-up run or screen says on the picture that it is an example.
- The film is finished when it passes three looks: the last frame of each shot beside the first of the next, the whole film with the sound off, and the sound alone.
- Ask someone who did not make it to watch once and say the sentence back. If the answer differs from the sentence that you wrote, fix the turn first.
- Never fill time with floating shapes, a slow logo, a tour of features, or a second metaphor.
- Drawn scenes and the Account's own captures come first (**Route A**). Use **Route B**, a paid clip of the real thing from a picked keyframe (`imageRole`), only for a shot that a drawing would fake, after an Estimate and a yes. Make it at `720p` or `1080p`; `480p` is for an optional motion sketch, since a new resolution is a new take.

## Customization Boundaries
- **Safe to adapt** (`style`, `action: learn`, with `look_patch`): `look.accent`, `look.ink`, `look.paper`, `look.captions`, the display face, the length.
- **Keep locked:** one sentence, one object from the first frame to the last, the hardest second built first, and one accent that belongs to the object.
