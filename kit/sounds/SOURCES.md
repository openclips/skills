# Where the sounds come from

Core studio SFX takes (`chime`, `click`, `impact`, `pass`, `riser`, `swipe`, `tap`, `type`, `whoosh`) are ElevenLabs SFX v2 takes normalized through the kit audio filter as mono 48 kHz WAVs, with active loud parts (10 ms blocks within 30 dB of peak) at -20 dBFS RMS and peak under 0.9. Audio mixdown gains in `adapters/audio.py` alone set how loud each kind sits in the mix.

The tuned takes (`tap`, `chime`) are in F major pentatonic, as the kit's key says: a composed bed is asked for
in F major or D minor.

A kind with several takes (`whoosh-1.wav`, `whoosh-2.wav`...) plays them in turn, so a sound never repeats twice
in a row.

## Where a sound hits

Many takes have a lead-in, so the start of the file is not the moment that the ear puts on the picture. `CATALOG.json` holds `hit_s` for each take, the seconds into the file at which it hits, measured by `adapters.audio.hit_point`. `lands` says which moment that is:

- `full`: the sound reaches full strength (a tap, a pop, the middle of a whoosh)
- `first`: the first stroke of a run (typing, scribbling, pages, gears)
- `end`: a rise breaks off (`riser`)

An effect placed with `hit_at` or `hit_moment` uses it. `tools/sfx_library.py catalog` measures every take again, and `add --lands` sets the kind for a new one.

## Permanent Seed Audio 1.5 Storytelling & Motion SFX Pack

Added 20 permanent pleasant storytelling, camera-transition, paper, cartoon, and mechanism SFX generated via BytePlus Seed Audio 1.5 (`dola-seed-audio-1-5-261128`) using `tools/sfx_library.py build-core` and normalized to the identical studio kit spec (48 kHz mono 16-bit PCM WAV, 45 Hz high-pass, trimmed dead air, active 10 ms loud-part RMS at `-20 dBFS`, peak `< 0.88`):

- **Camera & Transitions:** `whip-1`, `whip-2`, `plunge-1`, `crane-up-1`, `zoom-in-1`, `zoom-out-1`, `card-slide-1`, `sub-reveal-1`
- **Cartoon & Paper:** `pop-1`, `pop-2`, `scroll-1`, `page-flip-1`, `scribble-1`, `pencil-glide-1`
- **Objects, Magic & Mechanisms:** `clock-tick-1`, `wipe-flash-1`, `lamp-off-1`, `trapdoor-1`, `sparkle-1`, `gears-1`
- **Editorial Appear / Disappear & Kinetic Zoom Pairs:** `reveal-in-1`, `dismiss-out-1`, `card-out-1`, `data-pop-1`, `zoom-text-in-1`, `zoom-text-out-1`

See `kit/sounds/CATALOG.json` for full per-sound metadata and triggers. To add new pleasant sounds permanently when a story requires something new, run:
`.venv/bin/python tools/sfx_library.py add --name <stem> --category <cat> --use "<trigger>" --prompt "<clean studio prompt>"`
