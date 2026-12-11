---
format: silent-clip
kind: video
title: One clip with no speech
videos: [1, 1]
parts: [character, place, look, motion]
evidence: >-
  Defined for the initial platform video slice (docs/architecture.md): one clip of about 20 seconds
  from a checked plan, bound to Cast sheets as references and recorded in the run manifest. The
  clip has no speech; `videos: [1, 1]` enforces a single clip per plan, and `parts` covers the
  core continuity checks (character, place, look, motion). No person has judged a clip made from
  this format yet.
---
One clip, made from a board: its assets in their place, in the board's style, in a few shots.
Nobody speaks in it, and it carries no sound.

Write the plan with one `video` item.

- `seconds` is the length of the clip in whole seconds, one that the video model makes. `shots`
  lists each shot in order: `seconds` (how long it lasts), `seen` (what is in the frame and what
  happens, in plain words) and, if it matters, `camera` (how the camera moves). The `seconds` of
  the shots add up to the clip's.
- Name each thing of the board that is in the clip in `assets`, by its id: the figure and the
  place. Call each one in `seen` by the name that the person uses for it, and never describe it:
  the platform writes its own line into the prompt and binds its approved sheet or plate. Say
  nothing about the look, the light or the finish: the board's style says that.
- `shape` is the ratio of the clip and `resolution` its quality, both ones that the model makes.
  A short clip at the lowest quality costs little, and shows whether the model takes the sheets.
- When the model does not take a sheet as a reference, the clip can start on a still instead: add
  an `image` item that names the same assets and says what the first frame shows, with `takes`
  (two to four pictures to choose from) and `pick: true`, and set the clip's `frame` to its id.
  The person picks one take, and the clip starts on it.

`sizes` holds the size of the finished clip in pixels, in the same ratio as `shape`.

```json
{"version": 1, "kind": "video", "format": "silent-clip", "board": "<the board's id>",
 "sizes": ["1280x720"],
 "items": [
  {"id": "walk", "job": "video", "seconds": 20, "shape": "16:9", "resolution": "720p",
   "assets": ["mara", "shop"],
   "shots": [
    {"seconds": 6, "seen": "Mara opens the door of Mara's shop and steps in.", "camera": "slow push in"},
    {"seconds": 8, "seen": "Mara walks along the counter and turns on the lamp."},
    {"seconds": 6, "seen": "Mara looks out of the tall window and smiles.", "camera": "slow pull back"}]}]}
```
