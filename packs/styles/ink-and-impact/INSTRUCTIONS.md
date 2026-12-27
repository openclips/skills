# Ink and Impact Playbook

## Audience & Goal

For audiences who stop at an impossible scale difference and stay to find out how one small movement could matter. Use original action animation in a 16:9 short film or compose a separate 9:16 shot for a Reel. Follow `packs/guides/direct.md`. Default to `footage_only`. Choose one small action that expresses the Account’s idea. A tailor can pull a loose thread and unravel a storm.

## Hook & Structure

Frame zero shows the danger, the adult protagonist and a tool within reach. Establish where the danger is headed before changing the camera angle. Reuse the sequence by replacing all three subjects, the physical verb, the location and the consequence.

| Time in an 8 s sketch | Direction | Sound |
| --- | --- | --- |
| 0–2 | A huge moving shape crosses the horizon. A small figure braces. | Approach grows louder. |
| 2–3 | A close view shows the tool under tension. A loose detail hangs. | Cut the score. Isolate the click. |
| 3–5 | Return wide on the same axis. One gesture turns the threat aside. | Short crack at contact, then the sound of the material giving way. |
| 5–8 | Show what became of the threat. Rest on the tiny new shape. | Leave a quiet beat for a rustle. |

For a 28–29 s story, let the threat dive out of sight by 2 s. Track its wake and re-establish scale by 7 s. At 8–12 s, alternate a close detail with the approach. Let a deliberate small gesture reverse the movement around 13–15 s. Follow the resulting flight, leave a quiet reaction near 20 s and delay the distant impact until the last quarter. Preserve time for the second, smaller consequence. A musician can catch a pendulum, stop a charging machine in midair, release it and hear a tiny answering tick.

## Visual & Composition

Lock the adult's silhouette, prop, costume, travel direction and light before breaking the action into shots. Choose three scales. An extreme wide frame shows who is in danger. A macro view makes the instrument readable. A return to the original axis proves what changed. Keep secondary motion in fabric, suspended spray or dust through the pauses. For vertical delivery protect both figures with a new composition or a motivated change of crop at a cut. Keep text out of generated art. Use `minimal_overlay` for a closing line or destination when the Account needs one. Use the Board accent for the closing mark. Preserve the sky and the moving clue’s original colours. Leave captions off for a wordless film.

## Editing & Pacing

**Route A** uses moving clips the Account can publish. Start by trimming in the local Kit. Cut on travel and changes of scale, with a target near 44 cuts per minute for a long action sequence. Let the reaction run longer. With `native_audio: preserve`, use `audio_pre_s` and `audio_post_s` for the approach or tail when joining clips. Keep the instant of contact isolated. Match sound to the observed frame. Use `diegetic_only` effects and mix to −14 LUFS.

**Route B** produces missing motion from original keyframes. Draw the opening while the danger is still coming. Make the closing frame in that same world. Confirm the prop and contact hand survive the change. Use `frame` and optionally `end_frame`. The adapter sets `imageRole` for supported inputs. Keep `include_moodboard: false` and omit extra assets on a keyframe-only route.

For Kling, select the exact model in the Plan and read the current Estimate. Use `direction.prompt` set to `authored`, `audio_mode` set to `native` and one `shots` entry per physical change. State the camera position, verb, visible outcome and sound. Put the stable visual rules at the beginning and the landing at the end. Shot seconds must sum to the item duration. See the checked example in `plan guide` under `direct`. Use 720p or 1080p for final footage. A 480p motion test is optional only where supported. Changing resolution generates a new take and requires a new Estimate.

## Guardrails

Use owned, original or licensed material for production. Measure third-party References locally and keep their pixels, characters, music and dialogue out of prompts and exports. Confirm the approach, contact, reversal and landing frame by frame. A planned cut time is a direction to the model, so trim the actual output before placing a sound cue. Reject mismatched hands, disappearing props, empty frames and repeated flashes. End on a real moving shot. Review sound and image together with the person before recording a Verdict.
