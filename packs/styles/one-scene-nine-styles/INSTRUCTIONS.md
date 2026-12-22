# One Scene, Nine Styles

## Audience & Goal
Help a creator choose how to animate one idea. Give them one direction they can try immediately and let them compare the results. A viewer should be able to identify what each technique changes with the names covered.

## Hook & Structure
Open on the first animated result. Choose one small action, the object it sets in motion and a surprising reaction. For example, an editor launches a paper plane, a cat swats at it and the plane loops back. In the last version the cat launches it. For a new topic, replace all three parts and the final reversal before writing the nine directions. Use the new subject's actual materials, joints and sounds throughout.

Keep the same trigger, path and near miss in each opening. Pick a contact at 0.25 s, release at 0.5 s, closest approach near 1.2 s and reaction at 1.77 s. Track the moving object with a gaze, a shadow or a reflection. Make every attempt readable on mute. Adapt the action when the subject changes.

## Visual & Composition
Use a portrait output. A short title and one executable direction occupy the upper third. Uncover one numbered label on the left when its example begins. A bordered portrait film fills the remaining space on the right. Keep the text and numbering in the local edit. Use the Board’s fonts and colours. Keep any Account logo outside the examples. The long direction belongs in the companion file. This is a starting set of directions for the same scene.

| Treatment | Direction to show | What to check in motion |
|---|---|---|
| Cut paper | Stack paper and offset its shadows | Each limb pivots around a joint and casts a distinct moving shadow. |
| Chalk | Draw a trail, then rub it away | The dust briefly outlives the stroke. |
| Clay | Press thumbprints into each pose | The clay compresses on contact. Hold each pose for several frames. |
| Isometric | Open a corner of the room | A high fixed camera can see both the trigger and the landing. |
| Collage | Tear the edges and pin the joints | Overlapping pieces rotate around pins at a deliberately low cadence. |
| Low poly | Light the facets as the object turns | Each rigid face catches the light at a different angle. |
| Cel animation | Hold the pose, streak the launch | One hard shadow and a silhouette carry the fastest action. |
| Flat motion | Overshoot and settle the shapes | Curved forms change speed independently. |
| Kinetic type | Let the verb hit on contact | The letters respond to the object. The final beat changes the story. |

## Editing & Pacing
Use `style show` with `timing: {"fps":30}`. The exclusive frame boundaries at the original length are 0, 58, 117, 175, 233, 292, 350, 409, 467, 584 and 701. For smoother graphics over these poses, ask for `timing: {"fps":60}` and draw the movement at 60 fps. The ninth example begins at frame 934, the comparison at 1168 and the film ends just before 1402. Keep the source pose cadence and the audio clock. For another length use the scaled `script_targets` in `plan route`. Round cumulative times once.

Turn on `edit.motion_blur` for the finished film. Draw clay, collage and cel from `tl.frameTime()`, with each pose held for 2 to 4 whole frames: their steps are the style, and cel draws its own streak. Keep the motion of the other treatments continuous, since a jump between two poses shows both in one frame. Move the cards that carry the treatments all in the same way.

At a change of material, keep one point in the same place and let the motion continue through it. A moving part can open the next view. If the part already fills the image, leave the thumbnail in its slot. Keep the index quiet until its number becomes active. Make the changing direction readable as one phrase.

At source frame 584, carry the ninth example into the last cell of a numbered 3 × 3 grid. Its own playback continues without a restart. Fill the other eight cells with short moving replays from the same episode. Compose each crop around the decisive gesture. Give the viewer a question and a real destination on its own line. Let the first eight settle over the final half second while the last reaction plays out.

The example is visual. Leave the spoken track empty. Compose new music around the transitions and vary the contact sound with the material. Give the launch, the near miss and the reaction a sound each, with `hit_at` on the frame of contact. At the comparison use a single score. Mute individual tile audio. Check movement against sound on every pass. For the next episode reuse the Board's timing with the new action and no earlier clips.

## Guardrails
**Route A** uses `plan route` with `mode: local` for owned clips, drawings or code. Keep `items: []` and arrange timed `edit.beats` or `edit.visuals`. Run `plan check` with `dry_run: true` and verify zero rows, uploads and charges for the local edit. The Pack supplies direction and timing. Bring your own scenes.

**Route B** applies only if the story actually needs new physical footage. Pick an original keyframe, check the provider's `imageRole` binding and inspect one difficult motion before commissioning the rest. Check the Estimate for the whole plan and confirm spending. A 480p sketch requires a separate generation and Estimate for 1080p. Recheck the final action at its delivery frame rate.

Watch every pair at phone size. If two styles differ only by colour, change the movement, materials or lighting. If the scene lacks an outcome, fix it before making the remaining eight. Use only cleared characters, dialogue, music and artwork. Follow `packs/guides/direct.md` for rights, Consent and spend.
