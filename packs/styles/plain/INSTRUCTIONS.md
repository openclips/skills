# Plain Documentary Playbook

## Audience & Goal
Broad, unstyled starting point for any brand, subject, or channel that has not yet adopted a specialized aesthetic. Prioritize clarity, truthfulness, and natural photographic realism over heavy stylization.

## Hook & Structure
- Open with one concrete, immediately recognizable subject or real-world moment in the first two seconds.
- Follow a clear setup, demonstration, and takeaway arc without forced hype or artificial drama.
- Close with a calm, direct conclusion or call to action on a clean laid-out end sheet.

## Visual & Composition
- Keep frames grounded in natural lighting, authentic materials, and realistic camera depth of field.
- Compose subjects with clean negative space inside platform safe zones so headlines or captions never collide with faces or key objects.
- Keep lighting and location coherent across consecutive shots in the same sequence.
- Set a four- or five-word headline on two balanced lines with no word alone, keep at least 32 px of padding around words inside a box, and set a name title as two lines: name and surname, then position and company (`packs/guides/direct.md` rule 8c).

## Editing & Pacing
- Favor clean hard cuts on natural phrasing rather than flashy transitions.
- Hold each shot long enough for the viewer to read the scene (3 to 7 seconds) while trimming dead silences beyond 0.35 seconds.
- Keep captions legible in short, sentence-case blocks inside the lower safe zone and master audio cleanly to -14 LUFS.

## Guardrails
- Never inject synthetic filters, neon overlays, or exaggerated stylistic clichés.
- Avoid static unstyled screenshots; show products in real context or rebuild interface callouts cleanly.
- Never place text or logos outside platform safe areas or over a face, a hand or a prop.
- Generated frames never show a readable document, form or screen that the model drew: keep it closed, edge-on or out of focus (rule 8e).
- Carry out the Pre-Verdict Critic's instructions before a person sees a film, list any left out, and pass speech in a language other than English through the per-clip speech gate (rule 8b); a person who speaks inside a generated clip gets the model of rule 8a, and music follows the primary reference (rule 8g).
- Match each run's `shape` and `sizes` to the target channel aspect ratio (`defaults.aspect` in `style.yaml`, e.g. `9:16` / `instagram/reel` for vertical, `16:9` / `youtube/thumbnail` for horizontal) unless the user requests another size.
