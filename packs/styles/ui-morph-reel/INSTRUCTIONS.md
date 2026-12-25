# UI Morph Reel Playbook

## Audience & Goal
Showcase software workflows, AI features, and product launches with unmistakable tactile craft using deterministic HTML/CSS/SVG rebuilds instead of blurry screen recordings.

## Hook & Structure
- Start Frame 0 on an inviting, already-sharp hero UI state (prompt pill, toggle, or command bar) — zero empty intro frames.
- Choreograph every state transition through ONE persistent hero container using physically damped spring easing (single-shape morphs, sliding tab indicators, motivated cursor glide + press feedback).
- Close on the final 0.45s by morphing cleanly back to the exact Frame-0 box so the reel loops effortlessly on social feeds.

## Visual & Composition
- Rebuild product screens in crisp HTML/CSS using bundled `kit/fonts/` (`inter-variable`, `jetbrains-mono`) at `>= 30px` phone display size strictly grounded in supplied real product screens and verified data (never invented placeholder SaaS dashboards, fake progress checkmarks, or floating buzzword pills); never scale up raw blurry screen captures.
- Never set `will-change: transform` on an element whose scale changes smoothly (prevents Chromium texture rasterization blur).
- Inspect key morph midpoints and loop-closure frames with `render` (`action: snapshot`) before running full master renders.

## Editing & Pacing
- Snap every cursor click, container morph, and tab swap onto the music beat cadence so motion feels tactile and musical.
- Sync subtle click/whoosh SFX from `kit/sounds/` to the exact UI interaction frames with `hit_at`: the click on the press, the whoosh 0.08 s later, when the shape is fastest.
- Turn on `edit.motion_blur` for the finished film: the cursor and the morph are the fastest things in it. Words inside the container blur with it, so move each state's words against the container by the same amount and with the same ease: they stand still and stay sharp while the shape opens around them.
- No `edit.joins`: the film is one scene and has no cut to cover.

## Guardrails
- Follow `packs/guides/direct.md` on every video plan: default final generated footage to `720p`/`1080p` (reserve `480p` strictly for opt-in motion sketches, as `1080p` generates fresh clips), preferring **Route A** (deterministic HTML/CSS/SVG HyperFrames scenes) and reserving **Route B** (generative video with explicit `imageRole` reference frames) strictly for real lifestyle cutaways when requested.
- Keep at most one focal UI card active at a time; never crowd three dashboard panels onto a vertical 9:16 screen.
- Avoid dark-mode blue-purple neon aesthetics on this crisp light-studio Board.

## Customization Boundaries
- **Safe to adapt:** `look.accent`, `look.captions`, `look.panel`, `manner.sound`.
- **Keep locked:** crisp light-stone surface polarity (`look.surface: light`), minimalist persistent-shape UI craft (`style.drawn`), and shape-morph transition grammar.
