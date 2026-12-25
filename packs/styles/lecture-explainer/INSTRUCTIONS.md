# Lecture Explainer Playbook

## Audience & Goal
Deliver crisp, memorable educational breakdowns, founder lessons, and analytical explainers that feel like a master teacher sketching live on warm archival paper.

## Hook & Structure
- Open on Frame 0 with a crisp claim, paradox, or single bold metric on warm paper — never a blank fade-in.
- Pace visual beats directly to spoken semantic anchors using mask reveals, hand-drawn vermilion accent circles, counter roll-ups, and rubber-stamp verdict beats.
- Keep every visual beat focused on one single idea; when a card reaches three lines, split into the next card.

## Visual & Composition
- Reserve the vermilion accent strictly for the single most important keyword, trend arrow, or stamp verdict per beat.
- Hold text strictly inside platform safe margins and guarantee comfortable reading time (`>= 0.55 + words/3.5` seconds) on every card.
- Inspect key transition frames via `render` (`action: snapshot`) before final master export.

## Editing & Pacing
- Favor clean card-stack pushes, subtle page turns, and hard cuts aligned to speech phrasing.
- Land the stamp with `hit_at` on the frame where it touches the paper. Start the pencil with `at` where the circle starts, and draw the circle for as long as the sound lasts.
- Use at most one `page` join from `edit.joins`, at the largest change of chapter. The sheet has the colour of the paper, so everywhere else push the card.
- Leave `edit.motion_blur` off: it wipes thin ink lines and the words of a pushed card off light paper. Turn it on only for a stamp or an object that flies in, and give that object a solid ink fill.
- Duck low-energy instrumental music to `-18 dB` under voice and keep subtle paper/stamp SFX synced tightly to visual accent frames.

## Guardrails
- Follow `packs/guides/direct.md` on every video plan: default final generated footage to `720p`/`1080p` (reserve `480p` strictly for opt-in motion sketches, as `1080p` generates fresh clips), and choose **Route A** (real supplied footage or clean deterministic HyperFrames scenes) or **Route B** (fresh keyframe-locked generative video using explicit `imageRole` Cast sheets) cleanly.
- Never use dark neon or blue-purple AI backgrounds, invented SaaS buzzword pills, fake progress checkmarks, or unverified KPI counters on this light archival Board.
- Ground every factual statistic or historical claim in a verifiable source before putting it on screen.

## Customization Boundaries
- **Safe to adapt:** `look.accent`, `look.captions`, `manner.sound`, `manner.hooks`.
- **Keep locked:** light archival paper surface polarity (`look.surface: light`), editorial vector illustration craft (`style.drawn`), and calm card-stack transition grammar.
