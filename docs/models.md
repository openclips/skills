# Active V2 Models & Providers

`config/models.yaml` is the single source of truth for every active task default, model ID, list rate, limit, request parameter, and declarative **Prompt Profile** (`prompt:` block, [ADR-0010](adr/0010-prompt-profiles-and-neutral-cast-sheets.md)). No file in `core/` hardcodes a provider or model name (`tools/validate.py` enforces this on every `make check`).

> **Pricing & availability note:** USD and credit rates in `config/models.yaml` and the tables below are local `price_read` snapshots. They compare models, and they stand in where no live price can be read. With `OPENCLIPS_API_KEY` set, an **Estimate** reads the live price of each exact request (`preview_cost`, free: the words of the request are sent, and no file) and says `live`. Without a key, or when the service does not answer, it says that the price is a snapshot, why, and of which date. A service that does not answer takes back no live price that it gave for the same question in the last 10 minutes. The price is read once more just before a job is sent, with its files, and another price stops the job at no cost. Live pricing and model availability are also served by `/api/catalog/`, and the provider's own count replaces the approved price in the job record once a request completes.
>
> **Which balance pays:** An API key spends top-up credits only. Plan credits and the `⚡30` from signup work through the hosted server at `https://mcp.openclips.ai`. Dollar figures here and in every **Estimate** are the price without a plan, at `$0.0125` a credit.

---

## 1. Unified Media Provider

| Provider | Environment Variable | Adapter | Role |
|---|---|---|---|
| `openclips_api` | `OPENCLIPS_API_KEY` | `adapters/providers/openclips_api.py` | **Unified v2 media provider** ([ADR-0004](adr/0004-openclips-default-provider-and-single-core.md), [ADR-0007](adr/0007-openclips-cloud-mapping-and-dual-renderer.md)). Routes image, video, presenter, voiceover, music, sound-effects, and transcription models through `openclips.ai` under one OpenClips Credit wallet (`$0.0125`/credit). Create a key at [openclips.ai/settings/api](https://openclips.ai/settings/api). |

Media defaults never switch wallets when another vendor credential is present. A fresh user needs only `OPENCLIPS_API_KEY`. Offline rendering, Reference measurements, and agent-native analysis require no provider key. Records for direct adapters remain available only as deliberate overrides.

Interactive MCP clients (Claude Code, Codex, Antigravity, or the OpenClips Web Agent) run **Style** learning and **Reflection** agent-natively with zero extra LLM keys ([ADR-0008](adr/0008-agent-native-mcp-learning-and-zero-extra-keys.md)).

---

## 2. Active Platform Tasks

Every task in `config/models.yaml` declares a capability `kind` (`image`, `video`, `presenter`, `text`, `voice`, `music`, `speech`, or `sfx`). Any model whose `does` list includes that `kind` can serve the task. Whenever a user explicitly requests a specific capable model on an item, the engine honors that model.

| Task | Kind | OpenClips Model | Purpose |
|---|---|---|---|
| `sheet.draw` | `image` | `openclips-gpt-image-sunburst` | Draw a **Cast** reference sheet or hero portrait with maximum facial and skin fidelity (`gpt-image-2.6-sunburst` via `registry_proxy`). |
| `style.learn` | `text` | Host-agent-native (`style_parts`) | Read **Board** **Reference**s and words into the four **Style** parts directly from your MCP client with zero extra keys. `style` (`action: learn`) with no `style_parts` and no reading-model key answers with the files to look at and the call to make (`host_native`). |
| `static.verify` | `text` | Host-agent-native (`host_review`) | Check a finished static for verbatim copy, native diacritics, logo, anatomy and framing. `render` (`action: verify`, `critic: true`) with no reading-model key returns the files and the checklist for the calling agent to answer itself at `$0.00`. |
| `style.draw` | `image` | `openclips-image` | Draw the three test pictures of a **Style** learning round. |
| `picture.draw` | `image` | `openclips-image` | Draw one still picture for a **Run** item in the **Board**'s **Style**. |
| `clip.make` | `video` | `openclips-video` | Generate one video clip for a **Run** item from shots and **Cast** sheets. |
| `presenter.speak` | `presenter` | `openclips-avatar-6` | Generate an audio-driven talking-head **Presenter Take** of a **Cast** figure in sync with a voice track. |
| `voice.speak` | `voice` | `openclips-voice` | Synthesize a **Run**'s spoken script into a clean 48 kHz voice track through OpenClips. |
| `voice.make` | `voice` | `openclips-voice-maker` | Make up a voice from a person's words and read one line in it, for the **Voice Sample** of an invented character. |
| `voice.clone` | `voice` | `openclips-voice` | Make a **Voice Sample** into a voice that reads new words. The service does it for free, and this model reads with it. |
| `music.compose` | `music` | `openclips-music` | Compose an instrumental music bed aligned to a **Run**'s sections through OpenClips. |
| `speech.read` | `speech` | `openclips-scribe` | Transcribe spoken audio or video into word-level timestamps through OpenClips. |
| `audio.sfx` | `sfx` | `openclips-sfx` | Generate targeted sound effects and foley cues through OpenClips. |

---

## 3. Declarative Prompt Profiles (Cross-Model Realism)

Every image, video, and presenter model in `config/models.yaml` declares a `prompt:` **Prompt Profile** read by `core/prompt.py` ([ADR-0010](adr/0010-prompt-profiles-and-neutral-cast-sheets.md)):

- **`order: ctlt`**: Camera/Finish + framing (`Drawn`) before Subject and `Colours` for photographic stills, keeping camera optics first while preserving stylized styles untouched.
- **`reference_lock`**: Scope-locked identity wording (`identity` and `sheet` roles) so generators preserve face, age, hair, and wardrobe without pasting a neutral sheet backdrop into the scene. A picture of a place or a thing (a **Cast** kind whose layout shows no people) never takes it.
- **`realism_tiers` (and backward-compatible `realism_cues`)**: Every photographic image and video model maps a **Board**'s declared `realism_tier` (`ugc_raw`, `documentary_studio`, `editorial_cinema`, or `none`, read from `style.md` frontmatter or `style.yaml` `defaults.realism_tier`) to tier-appropriate cues via `_profiles.image_realism_tiers` and `_profiles.video_realism_tiers` while keeping legacy single-list `realism_cues` models backward-compatible. `ugc_raw` preserves raw consumer-camera window-daylight skin realism; `documentary_studio` preserves unretouched studio/location presenter texture without handheld consumer-camera noise; `editorial_cinema` provides cinema-camera optical depth, tactile material texture, and natural unretouched human proportions under motivated light with zero UGC/dermatological pore prompts; and `none` disables photographic camera and skin cues altogether. Wide and distant human framing (`small and whole`, `middle distance`, `walks away`, `in profile`, `from behind`, `silhouette`, wide/full-body shots) suppresses close-up facial-pore directives across every tier. Skin cues also stay out when every **Cast** asset in a picture or clip (and its opening still) is a place or prop.
- **Declarative `model_bias_fix`**: Model-specific counter-bias rules support tier and scale gates (`tiers`, `omit_tiers`, `close_up_only`, `people_only`) with zero hardcoded model names in `core/`. In particular, the neutral daylight white-balance override on `openclips-gpt-image` and `openclips-gpt-image-sunburst` uses `omit_tiers: [editorial_cinema]` so golden-hour, blue-hour, and warm interior palettes stay intact, while `openclips-nano-banana-2` gates close-up candid pore retention with `close_up_only: true` and `omit_tiers: [editorial_cinema]`.
- **`avoid_policy`**: `positive_only` (Seedream, Gemini Omni Flash, Presenter models) omits `Avoid` from positive prompts; `lean` strips diffusion inverse-priming skin/CGI clichés while preserving technical exclusions such as embedded text or watermarks.
- **`video_syntax` & directed multi-shot cinema**: Flowing prose for continuous single-shot clips, explicit timed `HARD CUT.` markers for legacy multi-shot clips, and deterministic `[start–end]` timed blocks (`Camera:`, `Light:`, `Sound:`), ordered `Join <t>s (<kind>):` directives, `Continuity:` cues, scale-aware wide-framing detection (`scale: ews | ws`), and deterministic `audio_mode` (`native`, `silent`, `speech`) compilation when directed multi-shot fields are present, plus automatic locked-camera anti-statue and talking-head eye-aliveness cues.
- **Prompt length** is measured after compilation. When a video exceeds `prompt_max_chars`, `plan check` normally emits a non-blocking `prompt_budget_exceeded` warning. A model with `strict_inputs: true` rejects an oversized prompt before an Estimate.
- **Combined opening frame + Cast references (`takes.first_frame.as_reference_with_pictures: true`)**: Multi-reference video models (`openclips-video`, `openclips-omni-flash`) keep pixel-locked `role: "first_frame"` (`imageRole: "first-frame"`) when a video item supplies only `frame` (no `assets`), and bind `frame` first as `Image 1` (`role: "reference"`, with an explicit opening-frame prompt directive) followed by **Cast** sheets as `Image 2..N` (`role: "reference"`) when a video item supplies both `frame` and `assets`. Total bound pictures (`1 + len(assets)`) are checked against `takes.pictures.max`. Models without `as_reference_with_pictures: true` preserve existing behavior.
- **`motion_prompt_cues`**: Positive-only acting/gesture/eye-gaze instructions (`<= 1,200` chars) for audio-driven **Presenter Take**s.

---

## 4. OpenClips.ai V2 Models (`openclips_api`)

### Image Models

Rates are priced at `$0.0125`/credit. Models route through `marketplace_proxy` by default, or through `registry_proxy` when a model declares `proxy: registry_proxy` in `config/models.yaml` (used by Muse Video 2, Seedance 2.6, Gemini Omni 1.2 Flash, HeyGen Avatar 6, GPT Image 2.6 Sunburst and Flare, and the hosted voice, music and effects models, for both `generate/registry_proxy/` and `generate/registry_proxy/preview_cost/`). Marketplace-only models (`seedream-5.0-flash`, `omnihuman-2.0`, etc.) remain on `marketplace_proxy`. The registry route takes reference clips as a list (`videoUrls`); the marketplace route takes one (`videoUrl`).

| Model ID | Upstream `api_id` | Kind | List Rate (`price_read`) | Key Limits & Profile Notes |
|---|---|---|---|---|
| `openclips-image` | `seedream-5.0-flash` | `image` | 4 cr / `$0.05` (`2026-11-26`) | Up to 10 refs (`<= 2048 px`, `<= 10 MB`), `faces: any`. PNG across `1:1`, `9:16`, `16:9`, `4:3`, `4:5`. CTLT + `positive_only`. |
| `openclips-image-pro` | `seedream-5.0-pro` | `image` | 19 cr / `$0.2375` (`2026-11-26`) | High-fidelity Seedream Pro tier. Same ref limits and shapes as `openclips-image`. |
| `openclips-nano-banana-pro` | `gemini-3-pro-image` | `image` | 11 cr / `$0.1375` at 2K (`2026-12-23`) | Up to 8 refs, `faces: any`. CTLT + soft lens micro-contrast counter-bias + `lean` avoid. |
| `openclips-nano-banana-2` | `gemini-nano-banana-2.1` | `image` | 11 cr / `$0.1375` at 2K (`2026-12-23`) | Up to 8 refs, `faces: any`. CTLT + raw candid skin retention counter-bias + `lean` avoid. |
| `openclips-gpt-image` | `gpt-image-2.6-flare` | `image` | 46 credits for 9:16 or 16:9 without inputs, 47 with one input | Registry proxy. Up to 8 direct references. Fast iteration with tier-gated white balance. |
| `openclips-gpt-image-sunburst` | `gpt-image-2.6-sunburst` | `image` | Same size and input pricing as Flare | Default for `sheet.draw`. Registry proxy. Up to 16 direct references. High fidelity with tier-gated white balance. |
| `openclips-qwen-image` | `qwen-image-3.0-pro` | `image` | 18 cr / `$0.225` (`2026-12-23`) | Up to 6 refs, `faces: any`. CTLT + photographic realism cues + `lean` avoid. |
| `openclips-wan-image` | `wan-2.7-image-pro` | `image` | 16 cr / `$0.20` (`2026-12-23`) | Up to 6 refs, `faces: any`. CTLT + photographic realism cues + `lean` avoid. |

**GPT Image 2.6 Estimates** use the output dimensions, quality and number of input pictures. The service rounds up once per request. These default-quality credit totals match registry previews from 2026-12-20.

| Output pixels | No inputs | One input | Two inputs | Eight inputs |
|---|---:|---:|---:|---:|
| 1440×2560 or 2560×1440 | 46 | 47 | 49 | 59 |
| 2048×2048 | 88 | 89 | 91 | 101 |
| 2368×1776 | 66 | 68 | 69 | 80 |
| 1792×2240 | 68 | 70 | 72 | 82 |

Count each edit source, Cast sheet and Style picture sent on that request. An edit waiting on a generated still includes one future input in the full Estimate. Its file appears in `leaves` once available. Each `avatar:` reference uses one cover. An `element:` reference can expand on the service, so the offline Estimate uses the 16-image service limit and labels the amount `list_upper_bound`. Metered usage takes precedence.

With local or pending inputs, `preview_cost` returns `local_estimate` or `local_upper_bound` without uploading anything. Balance and sufficiency stay unknown. Remote-only references can be resolved by the live preview endpoint. The **Estimate** then says that the price is worked out from rates of a date, as it does for a **Presenter Take**, a transcript and a clip with a reference video, which the service prices by their length. Once the files are uploaded, after the yes, the live price of the finished request is read, and a higher one stops the job before anything is paid.

### Video, Presenter & Audio Models

For a product interface, data chart or animated type, use the Kit and HyperFrames at $0.00. For a face, decide whether the voice or the performance must be exact. A Presenter Take follows supplied audio. Native speech generates picture and voice together and can vary between clips. Compare the total for all clips, including voice or portrait generation when needed. The [public catalog](https://openclips.ai/api/catalog) lists the limits and rates. For Muse with no video input, live previews on 2026-12-20 quoted 66, 343 and 489 credits for 4, 21 and 30 seconds. Use the live `preview_cost` response for a binding credit amount. The December 20 catalog describes sound while its generated rate sheet says silent. Check the delivered audio stream before assembly.

| Model ID | Upstream `api_id` | Kind | List Rate (`price_read`) | Key Limits & Output |
|---|---|---|---|---|
| `openclips-video` | `seedance-2.5` | `video` | `480p`: `$0.1575`/s, `720p`: `$0.35`/s (default), `1080p`: `$0.8575`/s (`2026-11-26`) | 4–30 s MP4 across `21:9`–`9:16`. `prompt_max_chars: 4500`. Up to 10 refs (`<= 1536 px`, `<= 2 MB`), 1 pixel-locked `first_frame` (`<= 6000 px`, `<= 30 MB`, `frame`-only), First+Last Frame (`frame` + `end_frame` via `imageRoles: ["first_frame", "last_frame"]`), or combined opening `frame` (`Image 1`) + **Cast** sheets (`Image 2..N`) under unified `imageRole: "reference"` (`as_reference_with_pictures: true`, total `<= 10`). `faces: any`. |
| `openclips-seedance-2.6` | `seedance-2.6` | `video` | `720p`: 31.08837 (default), `1080p`: 76.525218, `4K`: 124.353479 credits/s; with a reference clip 18.599879 / 46.034702 / 76.525218 credits/s over the output's seconds plus the clip's (the clip counts for at least 2/3 of the output); rounded up per request (`2026-12-21`) | Seedance 2.6 via `registry_proxy`: whole seconds 4–30 MP4 across `21:9`–`9:16`, sound only when asked (`generateAudio`). Up to 30 refs, a `motion_guide` clip and `audio_source` of up to 30 s each, First+Last Frame. One request holds frames or references, never both, so a `frame` beside a clip or audio is sent as a reference. `1080p` and `4K` need a plan that includes them. Explicit choice (`model: openclips-seedance-2.6`); `clip.make` still defaults to `openclips-video`. |
| `openclips-kling` | `kling-3.0` | `video` | `720p`: 15.2, `1080p`: 20.26 credits/s, rounded up per clip: 76 or 102 credits for 5 s (`2026-12-23`) | 5 or 10 s MP4 in `16:9`, `9:16`, `1:1`. Sound goes out as `native` or `off` (`audio_values`), the two words that the service takes. `prompt_max_chars: 2500`. Up to 4 refs or 1 `first_frame` (no `last_frame`), `faces: any`. |
| `openclips-kling-4.0` | `kling-4.0` | `video` | 32 credits/s at 720p or approx. 47.953 at 1080p, rounded up per clip | Marketplace proxy. 3–30 whole seconds. Required text with optional first frame or first and last frames. |
| `openclips-happywan` | `happywan` | `video` | Five seconds cost 51 credits at 480p, 102 at 720p or 204 at 1080p in preview | Registry proxy. 2–45 whole seconds, text or keyframes, optional native sound. |
| `openclips-happywan-prime` | `happywan-prime` | `video` | Five seconds cost 70 credits at 480p, 143 at 720p or 286 at 1080p in preview | **Untested generation.** Explicit requests only. Cost previews provide no evidence of speed or successful output. |
| `openclips-omni-flash` | `gemini-omni-flash-1.2` | `video` | `360p`: 3, `720p`: 9 (default), `1080p`: 13, `4k`: 26 credits/s, rounded up per request (`2026-12-21`) | Gemini Omni 1.2 Flash via `registry_proxy`: whole seconds 3–15 MP4 in `16:9`, `9:16` with always-on native audio, `prompt_max_chars: 4500`, up to 6 refs, 1 pixel-locked `first_frame` (`imageRole: first-frame`, `frame`-only), First+Last Frame (`frame` + `end_frame` via `imageRole: first-last`, at most 10 s), or combined opening `frame` (`Image 1`) + **Cast** sheets (`Image 2..N`) under unified `imageRole: "reference"` (`as_reference_with_pictures: true`, total `<= 6`), `faces: any`, `positive_only`. The model for on-camera speech in every language that `openclips-video` does not speak. **Note: `veo-3.1` is retired and must never be used in workflows.** |
| `openclips-minimax` | `minimax-h3` | `video` | `768P`: 9.66, `2K`: 15.68 credits/s, rounded up per clip: 97 or 157 credits for 10 s (`2026-12-23`) | 5, 6, or 10 s MP4 in `16:9`, `9:16`, `1:1`. `prompt_max_chars: 2000`. Up to 4 refs or 1 `first_frame`, `faces: any`. |
| `openclips-wan-video` | `wan-3.0-video` | `video` | `480p`: `$0.1275`/s (10.2 cr/s), `720p`: `$0.255`/s (20.4 cr/s, default), `1080p`: `$0.51`/s (40.8 cr/s) (`2026-12-09`) | 2–15 s MP4 in `16:9`, `9:16`, `1:1`. Sends uppercase `480P`/`720P`/`1080P` and `audio` boolean (`audio_mode: silent` -> `audio: false`). Primary rigid-part First+Last Frame (`frame` + `end_frame` via `imageRoles: ["first_frame", "last_frame"]`) model for `self-assembly-reel`. `prompt_max_chars: 2000`, `faces: any`. |
| `openclips-flux-video` | `flux-3-video` | `video` | `720p`: `$0.225`/s, `1080p`: `$0.375`/s (`2026-11-27`) | 5, 8, or 10 s MP4 in `16:9`, `9:16`, `1:1`. `prompt_max_chars: 2500`. Up to 4 refs or 1 `first_frame`, `faces: any`. |
| `openclips-p-video-2-pro` | `p-video-2-pro` | `video` | `480p`: 2.03625 (default), `768p`: 5.090625, `1080p`: 9.163125 credits/s at `mode: cost`, rounded up per clip: 11, 26 or 46 credits for 5 s (`2026-12-27`) | 5–15 whole seconds MP4 from text, a first frame, or a first and last frame. No reference pictures. It always lays a sound under the clip and has no switch for it. The model of `property-tour`: the camera walks into a room from one photo. |
| `openclips-muse-video-2` | `muse-video-2` | `video` | Estimated 66–489 credits per 4–30 s generated clip with no input video | [Registry contract](https://openclips.ai/models/muse-video-2/openapi.json). 720p with native dialogue. Use `says`, a first frame or up to 20 reference images. Verify pronunciation, voice and seams on every take. |
| `openclips-avatar-6` | `heygen-avatar-6` | `presenter` | 21 cr/s at 1080p or 30 cr/s at 2K | [Input schema](https://openclips.ai/models/heygen-avatar-6/openapi.json). [Avatar 6](https://openclips.ai/models/heygen-avatar-6) takes one portrait and 2–120 s of speech. [Credit rates](https://openclips.ai/models/heygen-avatar-6/llms.txt). |
| `openclips-avatar-6-turbo` | `heygen-avatar-6-turbo` | `presenter` | 11 cr/s at 1080p or 18 cr/s at 2K | [Avatar 6 Turbo](https://openclips.ai/models/heygen-avatar-6-turbo) has the same 2–120 s audio limit. |
| `openclips-omnihuman` | `omnihuman-2.0` | `presenter` | `$0.1792`/s (`2026-11-28`, 14.33 cr/s) | `longform_presenter: false`. Short-form 2–30 s talking-head presenter via `openclips.ai` (selectable whenever explicitly requested). |
| `openclips-voice` | `eleven-v4` | `voice` | 16,290 credits per million characters, rounded up per request | Registry voice. `voice_id` is one of the 20 preset names, `male`/`female`, an OpenClips voice id such as `288` (looked up as the voice's own id when the request is priced live or sent; a workspace clone is read as a clone), or an ElevenLabs id verbatim. `person` marks a cloned voice. The plan's language is mapped into the model's own list (`cnr`, `bhs`, `me` read as `sr`) and left out when the model does not list it. When the live service refuses the field's name, the adapter sends the other name it has had (`param_spellings`), at no charge. Free-text `delivery` maps onto the model's tones. The adapter converts to mono 48 kHz WAV and applies speed locally. |
| `openclips-voice-maker` | `seed-audio-1.0` | `voice` | 33,937 credits per million characters of the whole prompt, rounded up: about 15 credits for a line of 12 s (`2026-12-30`) | Makes a voice up from words (`describe` of a `voice` item). It has no ready voices and no language setting. Each request makes another voice. |
| `openclips-music` | `eleven-music-v2.5` | `music` | 1.273 credits/s, rounded up per request | Instrumental music bed (10–300 whole seconds) via the registry. `energy` and `sections` are said in the prompt. |
| `openclips-scribe` | `openclips-transcript` | `speech` | `$0.22` per hour | Word-level JSON transcription via presigned creative upload + `/api/workspaces/{ws}/media/transcripts/`. |
| `openclips-film-reader` | `review-creative` | `review` | `$0.15` per film | Reads stills of a finished film and the words of its voice, via `/api/workspaces/{ws}/media/review/`. |
| `openclips-sfx` | `eleven-sound-effects-v2` | `sfx` | 1.019 credits/s, rounded up per request | Custom cues (1–22 whole seconds). Check bundled Kit sounds first. |

---

## 5. How Models Are Validated & Extended

- **Zero hardcoded parameters:** Adapters and `core/prompt.py` read `models.<id>.params`, `takes`, `makes`, and `prompt` directly from `config/models.yaml`.
- **Host overrides outside git:** Account-specific endpoint IDs belong in `config/host.yaml` (git-ignored; copy `config/host.example.yaml`).
- **Adding a model:** Add its record under `models:` in `config/models.yaml` with `provider`, rates, `price_read`, `does`, `takes`, `makes`, and `prompt`.
- **Verification:** Run `make check`. `tools/validate.py` verifies every task default supports its `kind` and points to a valid adapter, and confirms no `core/` file hardcodes any model or provider name. Use `tools/model_test.py` to record capability probe outcomes (such as clearing `untested` flags).

### Compare an animated shot before requesting footage

Use the existing `plan` tool. This comparison is local and creates no Run. It filters for one shot at a shared duration, resolution, aspect ratio and sound mode. Add `frame` and `end_frame` when comparing an existing pair of stills.

```json
{"action":"route","plan":{"mode":"animation","seconds":8,"resolution":"720p","shape":"16:9","audio_mode":"native"}}
```

Read `options[].price_read` and `options[].runtime` separately. On 20 December 2026 HappyWan and Kling 4.0 both generated an 8 s clip at 720p with native sound from the same pair of drawings. They cost 163 and 256 credits respectively. These observations apply to that test Workspace.

Kling 4.5 Preview is unavailable. All five generation attempts returned `invalid_input` despite successful cost previews. Its model record and route have been removed. An old plan naming it must stop before upload or spend. Changing models requires a new selection and Estimate.

Run `plan check` with `dry_run: true` for the chosen plan, including still creation, narration and other assets. Existing footage, motion graphics and text favor a local edit with `items: []`. The comparison never chooses or buys a model.

### Choose HappyWan for a new shot

For a new moving scene or a transition between two picked stills, start with `openclips-happywan`. Only compare `openclips-happywan-prime` when explicitly requested by name in `plan.model`. Its generation status is `untested`. An explicit video item using it returns an `untested_generation` warning at `plan check`. Both models use `OPENCLIPS_API_KEY`. Keep product UI, titles and changes to existing footage in the local Kit when they only need editing.

Use this video item in a `short-edit` plan with `"sizes": ["1280x720"]`. The shot durations add up to five seconds. With `direction.prompt` set to `authored`, write the action, camera and sound directly in `shots`. Check the compiled text in `prompts` before spending.

```json
{
  "id": "flight", "job": "video", "model": "openclips-happywan",
  "seconds": 5, "resolution": "720p", "shape": "16:9",
  "audio_mode": "native", "direction": {"prompt": "authored"},
  "shots": [
    {"seconds": 2, "seen": "A single folded paper bird lifts off the roof."},
    {"seconds": 3, "seen": "Follow it into the sun.", "sound": "Paper rustles."}
  ]
}
```

- For text alone, omit both frames. To fix the opening, add `"frame": "inbox/roof.jpg"`. To fix the landing too, add `"end_frame": "inbox/sky.jpg"`. Match both to the plan ratio. These fields also accept picked image item IDs.
- Set `shape` to `16:9`, `9:16`, `1:1`, `4:3`, `3:4` or `21:9`. The adapter sends `adaptive` with keyframes and maps the plan's lowercase resolutions to the API's uppercase values. The compiled prompt limit is 25,000 characters.
- Use `audio_mode: native` for generated sound or `audio_mode: silent` to disable it. Set `edit.audio.native_audio.enabled` to `true` to preserve native sound in assembly.
- This integration excludes additional image references, `element_refs`, motion guides, input audio and source video. Source clips have separate input-second charges. Edit and extend use separate upstream models and are outside this route.

On 2026-12-20, OpenClips cost previews for five seconds at 720p returned 102 credits for base and 143 for Prime with text, silent text, the opening frame or both frames. Eight seconds at 720p returned 163 credits for base. These are cost checks. Validate generation and inspect the returned frames and audio separately. Run `plan check` with `dry_run: true` for a free Estimate and inspect `leaves` before approving the actual Run.

### Choose Kling 4.0 explicitly

An eight-second 720p take with both opening and closing frames completed on 2026-12-20. See **Kling 4.0 action promo** in the [Creative Director guide](../packs/guides/direct.md) or call `plan` with `{"action":"guide","topic":"direct"}` for a timed `short-edit` example.

To use `openclips-kling-4.0`, set the item model, choose 720p or 1080p, and run `plan check` again. The Estimate matches 20 marketplace cost previews from 2026-12-20. For example, five seconds at 720p cost 160 credits in preview.

Use `21:9`, `16:9`, `9:16` or `1:1` for the plan shape. Write the action and sound even when adding frames. The same `direction.prompt` setting of `authored` preserves shot timing and wording. With `frame` and optionally `end_frame`, the adapter sends `imageRoles` in image order using `first_frame` and `last_frame`. Each image needs at least 300 px on each side and an aspect ratio of 0.4–2.5. This route excludes extra image references, middle frames, audio inputs and video inputs. Input video has a different billing formula.

### Plan a long episode with Presenter Takes

The 120 s limit applies to each **Presenter Take**. A five-minute script could use three 100 s parts, with each cut placed at a sentence boundary. Keep the voice and picked portrait consistent. Use a separate `audio_ref` for each part or supply a WAV or MP3 under 15 MB via `audio_source`. Measure the final audio, including pauses. The Estimate uses the supplied recording’s duration rounded up to whole seconds. A `seconds` hint cannot shorten it. Check the Estimate for each part and listen across the joins.

### Direct a performance with original speech

For `openclips-muse-video-2`, a video item can name `audio_source` (an Account WAV or MP3 that fits the clip) alongside `says` and an optional portrait `frame`. The portrait becomes an identity reference when the audio is present. In the shot, direct `@Image1` to follow `@Audio1`. A normal frame without audio remains the opening frame. The Estimate binds the audio checksum and discloses both files. Use only original or authorized performances. Compare speech, sync and identity across the join before delivering. For exact speech use a Presenter Take.

### Voices that ElevenLabs switched off

ElevenLabs ended its Default voices, such as Eric and Sarah, on 31 December 2026. The direct records `eleven-v4` and `eleven-v3` use their replacements, and an old id in a plan or an Account is read by the voice that replaced it (`voice_replacements` in `config/models.yaml`). The new voice is not the same one, so listen before you go on with a film in the old voice. The preset names of `openclips-voice` stay as they are.

### Give a character one voice

A video model makes up a new voice for each clip, unless it gets one. A Cast member can own a **Voice Sample** of 2 to 15 seconds. It goes along with each clip in which the member speaks, and it says only how the voice sounds. The words come from `says`. A recording that the clip should follow word for word is a performance (`audio_source`, above), and one clip takes one or the other.

1. Say how the character sounds, and give one line: `cast` with `{"action": "keep", "asset": "mira", "payload": {"voice": {"describe": "a warm low voice, about sixty, slightly hoarse", "line": "..."}}}`. The answer holds the whole plan for the next call. Approve its Estimate as always. Add `"takes": 3` only when the person wants to choose among several, because each take is another voice with its own price.
2. Let the person listen, and keep the one that they choose: `{"voice": {"run": "r_1a2b3c4d", "item": "mira-voice", "take": "r1-b"}}`.
3. Say yes or no to a voice for new words (below).
4. Name the character in every part: `"speakers": ["mira"]` on a `video` item, and `"speaker": "mira"` on a `voice` item, which is then read by the same voice.

A line of 11 to 14 seconds, about 35 to 40 words in English, is long enough for everything. English, Spanish, German, French, Japanese, Korean, Chinese, Indonesian, Thai and Vietnamese are read by `openclips-voice-maker`, at about 15 credits a voice. For any other language `cast` writes the plan of a short clip on the cheapest model that speaks it, about 42 credits for 14 seconds, and keeps only its sound. A description is never the name of a person.

**New words in the same voice.** A video model speaks in the sample as it is, and a `voice` item needs a voice that a model can read with. So `cast` offers to have the service make one of a sample of 10 to 15 seconds: `{"voice": {"clone": true}}`. It is free, and it needs a yes of its own, because the recording leaves the computer and the person says that they may use the voice. An Account's own threshold for small sums does not give this yes. Afterwards `speaker` reads each `voice` item in that voice. When the service refuses, the sample still works in clips, and a preset voice can read the voice-over.

A line that a ready voice read works too: plan a `voice` item with a `voice_id` such as `Jessica`, and keep it with `{"voice": {"run", "item"}}`. The same ready voice then reads the voice-over, and other people's films can have it as well.

So does a recording: `{"voice": {"file": "inbox/memo.m4a", "start_s": 3, "end_s": 12}}`. For a real person their Consent has to cover `voice`, and `voice_id` names their cloned voice for the voice-over, or `clone` makes one. For a voice that belongs to nobody, pass `real: false` and `rights`.

A take of a Run is traced to what it was made from. `cast` asks whose voice it is, as it does for a file, when the take followed a recording, a filmed person or somebody from the Library, when the voice is none that a model has ready, or when the Plan does not tell any more what made it. A real person who is in the take needs Consent, and their voice is kept under nobody else's name.

`plan check` also asks, with the warning `voice_of_whom`, whose voice a `voice` item is read in when its `voice_id` is a cloned voice and the item names neither a `person` nor a `speaker` whose voice it is.

| Model | Voices with one clip |
|---|---|
| `openclips-video`, `openclips-seedance-2.6` | up to 10, 30 s of recordings in all |
| `openclips-muse-video-2` | up to 5 |

The live catalog of 2026-12-29 shows new words in the voice of a recording for these three. It does so for `minimax-h3` and `wan-3.0-video` too, but the registry does not use those two for speech. `plan check` says when a model cannot take a voice. The Estimate lists each sample among the files that leave the computer. A new sample makes a new job, so a Run does not take its old clip for one in the new voice. With a voice, a `frame` goes as a reference, so the clip opens close to that picture and not exactly on it. An `end_frame` cannot go with a voice.

`render` (`action: verify`) then compares the parts of one speaker. It warns when the pitch or the tone of two parts is farther apart than one voice moves by itself. Listen to that place before you decide. Very short parts, a mix that was made elsewhere (`mix_file`) and a change of room alone are not judged.

### Compare a short film before spending

`plan` with `action: route` is a free draft. It creates no Run and sends no files. Pass the Board id and a `plan` object. For example, ask for the video-only costs with `{"mode":"auto","seconds":60}`. The response lists the chosen model, resolution, segment lengths, credits and tradeoff for each available mode.

| Mode | Inputs | Result |
|---|---|---|
| `local` | Timed `edit.beats` with Kit widgets or local scenes, or `edit.visuals` with existing files | Zero generated items and direct handoff to local rendering |
| `performance` | Vertical portrait path and script, optionally a matching list of authorized audio clips | Up to two Muse Video 2 clips with the same identity, a suggested spoken cut and ordered visuals |
| `precise` | Portrait path, script or a recorded `audio_source` | Avatar 6 with one voice track |
| `economy` | Same inputs as precise | Avatar 6 Turbo |

A code-animation Board, `faceless: true`, or `brief.clone_mode: motion_graphics_clone` selects the local route in auto mode. Without a motion brief, auto returns choices and waits for a selection. Send the returned draft to `plan check` with `dry_run: true`. A duration is a planning target. Verify word timing after synthesis and use the refreshed Estimate for any dependent wave. A new video is a new generation. Reuse existing footage when the needed change is an edit.
