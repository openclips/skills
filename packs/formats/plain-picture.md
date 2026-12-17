---
format: plain-picture
kind: static
title: One picture with no words
panels: [1, 1]
words: {max: 0}
evidence: >-
  Defined by the platform static-output architecture (docs/architecture.md): a plain picture is a
  static output with one panel (`panels: [1, 1]`) and no text overlays (`words: {max: 0}`). The
  unreadable-document line follows standing quality rule 8e of the `direct` guide.
---
One picture, made from a board: its assets in a scene, in the board's style. No words stand on it.

Write the plan as two items.

1. An `image` item. `seen` says in plain words what is in the frame: who or what, where, doing
   what, and from where it is looked at. Name each thing of the board that is in the picture in
   `assets`, by its id, and call it in `seen` by the name that the person uses for it. Never
   describe an asset: the platform writes its own line into the prompt, and binds its approved
   sheet as a reference. Say nothing about the look, the light or the finish: the board's style
   says that. `shape` is the ratio of the picture, one that the picture model makes. A document,
   form or screen in the picture stays unreadable: closed, edge-on or out of focus (rule 8e of
   `plan` `action: guide`, `topic: direct`).
2. A `panel` item whose `refs` names the image item. It has no `words`.

`sizes` holds the size of the finished picture in pixels, in the same ratio as `shape`.

```json
{"version": 1, "kind": "static", "format": "plain-picture", "board": "<the board's id>",
 "sizes": ["2048x2048"],
 "items": [
  {"id": "bg", "job": "image", "shape": "1:1", "assets": ["mug"],
   "seen": "The red mug stands on a bare wooden table, seen from slightly above."},
  {"id": "p1", "job": "panel", "refs": ["bg"]}]}
```
