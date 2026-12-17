# Active V2 Models & Providers

`config/models.yaml` is the single source of truth for every active task default, model ID, list rate, limit, request parameter, and declarative **Prompt Profile** (`prompt:` block, [ADR-0010](adr/0010-prompt-profiles-and-neutral-cast-sheets.md)). No file in `core/` hardcodes a provider or model name (`tools/validate.py` enforces this on every `make check`).

> **Pricing & availability note:** USD and credit rates in `config/models.yaml` and the tables below are local `price_read` snapshots used for pre-flight **Estimate**s before spend. Live `openclips.ai` pricing and model availability are served by `/api/catalog/`, and actual provider usage replaces local estimates in the job record once a request completes.

---

## 1. Unified Media Provider

| Provider | Environment Variable | Adapter | Role |
|---|---|---|---|
| `openclips_api` | `OPENCLIPS_API_KEY` | `adapters/providers/openclips_api.py` | **Unified v2 media provider** ([ADR-0004](adr/0004-openclips-default-provider-and-single-core.md), [ADR-0007](adr/0007-openclips-cloud-mapping-and-dual-renderer.md)). Routes image, video, presenter, voiceover, music, sound-effects, and transcription models through `openclips.ai` under one OpenClips Credit wallet (`$0.0125`/credit). Create a key at [openclips.ai/settings/api/](https://openclips.ai/settings/api/). |

Interactive MCP clients (Claude Code, Codex, Antigravity, or the OpenClips Web Agent) run **Style** learning and **Reflection** agent-natively with zero extra LLM keys ([ADR-0008](adr/0008-agent-native-mcp-learning-and-zero-extra-keys.md)).

---

## 2. Active Platform Tasks

Every task in `config/models.yaml` declares a capability `kind` (`image`, `video`, `presenter`, `text`, `voice`, `music`, `speech`, or `sfx`). Any model whose `does` list includes that `kind` can serve the task. Whenever a user explicitly requests a specific capable model on an item, the engine honors that model.

| Task | Kind | OpenClips Model | Purpose |
|---|---|---|---|
| `sheet.draw` | `image` | `openclips-gpt-image-sunburst` | Draw a **Cast** reference sheet or hero portrait with maximum facial and skin fidelity (`gpt-image-2.6-sunburst` via `registry_proxy`). |
| `style.learn` | `text` | Agent-native (`style_parts`) | Read **Board** **Reference**s and words into the four **Style** parts directly from your MCP client with zero extra keys. |
| `style.draw` | `image` | `openclips-image` | Draw the three test pictures of a **Style** learning round. |
| `picture.draw` | `image` | `openclips-image` | Draw one still picture for a **Run** item in the **Board**'s **Style**. |
| `clip.make` | `video` | `openclips-video` | Generate one video clip for a **Run** item from shots and **Cast** sheets. |
| `presenter.speak` | `presenter` | `openclips-avatar-6` / `openclips-omnihuman` | Generate an audio-driven talking-head **Presenter Take** of a **Cast** figure in sync with a voice track. |
| `voice.speak` | `voice` | `openclips-voice` | Synthesize a **Run**'s spoken script into a clean 48 kHz voice track via OpenClips Media API. |
| `music.compose` | `music` | `openclips-music` | Compose an instrumental music bed aligned to a **Run**'s sections via OpenClips Media API. |
| `speech.read` | `speech` | `openclips-scribe` | Transcribe spoken audio or video into word-level timestamps via OpenClips Media API. |
| `audio.sfx` | `sfx` | `openclips-sfx` | Generate targeted sound effects and foley cues via OpenClips Media API. |

---

## 3. Declarative Prompt Profiles (Cross-Model Realism)

Every image, video, and presenter model in `config/models.yaml` declares a `prompt:` **Prompt Profile** read by `core/prompt.py` ([ADR-0010](adr/0010-prompt-profiles-and-neutral-cast-sheets.md)):

- **`order: ctlt`**: Camera/Finish + framing (`Drawn`) before Subject and `Colours` for photographic stills, keeping camera optics first while preserving stylized styles untouched.
- **`reference_lock`**: Scope-locked identity wording (`identity` and `sheet` roles) so generators preserve face, age, hair, and wardrobe without pasting a neutral sheet backdrop into the scene. A picture of a place or a thing (a **Cast** kind whose layout shows no people) never takes it.
- **`realism_tiers` (and backward-compatible `realism_cues`)**: Every photographic image and video model maps a **Board**'s declared `realism_tier` (`ugc_raw`, `documentary_studio`, `editorial_cinema`, or `none`, read from `style.md` frontmatter or `style.yaml` `defaults.realism_tier`) to tier-appropriate cues via `_profiles.image_realism_tiers` and `_profiles.video_realism_tiers` while keeping legacy single-list `realism_cues` models backward-compatible. `ugc_raw` preserves raw consumer-camera window-daylight skin realism; `documentary_studio` preserves unretouched studio/location presenter texture without handheld consumer-camera noise; `editorial_cinema` provides cinema-camera optical depth, tactile material texture, and natural unretouched human proportions under motivated light with zero UGC/dermatological pore prompts; and `none` disables photographic camera and skin cues altogether. Wide and distant human framing (`small and whole`, `middle distance`, `walks away`, `in profile`, `from behind`, `silhouette`, wide/full-body shots) suppresses close-up facial-pore directives across every tier. Skin cues also stay out when every **Cast** asset in a picture or clip (and its opening still) is a place or prop.
- **Declarative `model_bias_fix`**: Model-specific counter-bias rules support tier and scale gates (`tiers`, `omit_tiers`, `close_up_only`, `people_only`) with zero hardcoded model names in `core/`. In particular, the neutral daylight white-balance override on `openclips-gpt-image` and `openclips-gpt-image-sunburst` uses `omit_tiers: [editorial_cinema]` so golden-hour, blue-hour, and warm interior palettes stay intact, while `openclips-nano-banana-2` gates close-up candid pore retention with `close_up_only: true` and `omit_tiers: [editorial_cinema]`.
- **`avoid_policy`**: `positive_only` (Seedream, Gemini Omni Flash, Presenter models) omits `Avoid` from positive prompts; `lean` strips diffusion inverse-priming skin/CGI clichés while preserving technical exclusions such as embedded text or watermarks.
- **`video_syntax` & directed multi-shot cinema**: Flowing prose for continuous single-shot clips, explicit timed `HARD CUT.` markers for legacy multi-shot clips, and deterministic `[start–end]` timed blocks (`Camera:`, `Light:`, `Sound:`), ordered `Join <t>s (<kind>):` directives, `Continuity:` cues, scale-aware wide-framing detection (`scale: ews | ws`), and deterministic `audio_mode` (`native`, `silent`, `speech`) compilation when directed multi-shot fields are present, plus automatic locked-camera anti-statue and talking-head eye-aliveness cues.
- **Declarative `prompt_max_chars` guard**: Video models declare an optional `prompt_max_chars` character budget (for example `4500` on `openclips-video` and `openclips-omni-flash`; `2500` on `openclips-kling` and `openclips-flux-video`; `2000` on `openclips-minimax` and `openclips-wan-video`). Whenever a compiled video prompt exceeds the target model's `prompt_max_chars`, `plan check` emits a non-blocking structured `prompt_budget_exceeded` warning before any paid spend.
- **Combined opening frame + Cast references (`takes.first_frame.as_reference_with_pictures: true`)**: Multi-reference video models (`openclips-video`, `openclips-omni-flash`) keep pixel-locked `role: "first_frame"` (`imageRole: "first-frame"`) when a video item supplies only `frame` (no `assets`), and bind `frame` first as `Image 1` (`role: "reference"`, with an explicit opening-frame prompt directive) followed by **Cast** sheets as `Image 2..N` (`role: "reference"`) when a video item supplies both `frame` and `assets`. Total bound pictures (`1 + len(assets)`) are checked against `takes.pictures.max`. Models without `as_reference_with_pictures: true` preserve existing behavior.
- **`motion_prompt_cues`**: Positive-only acting/gesture/eye-gaze instructions (`<= 1,200` chars) for audio-driven **Presenter Take**s.

---

## 4. OpenClips.ai V2 Models (`openclips_api`)

### Image Models

Rates are priced at `$0.0125`/credit. Models route through `marketplace_proxy` by default, or through `registry_proxy` when a model declares `proxy: registry_proxy` in `config/models.yaml` (used by GPT Image 2.6 Sunburst and Flare for both `generate/registry_proxy/` and `generate/registry_proxy/preview_cost/`). Marketplace-only models (`seedream-5.0-flash`, `omni-flash`, `omnihuman-2.0`, etc.) remain on `marketplace_proxy`.

| Model ID | Upstream `api_id` | Kind | List Rate (`price_read`) | Key Limits & Profile Notes |
|---|---|---|---|---|
| `openclips-image` | `seedream-5.0-flash` | `image` | 4 cr / `$0.05` (`2026-11-26`) | Up to 10 refs (`<= 2048 px`, `<= 10 MB`), `faces: any`. PNG across `1:1`, `9:16`, `16:9`, `4:3`, `4:5`. CTLT + `positive_only`. |
| `openclips-image-pro` | `seedream-5.0-pro` | `image` | 19 cr / `$0.2375` (`2026-11-26`) | High-fidelity Seedream Pro tier. Same ref limits and shapes as `openclips-image`. |
| `openclips-nano-banana-pro` | `gemini-3-pro-image` | `image` | 12 cr / `$0.15` (`2026-11-27`) | Up to 8 refs, `faces: any`. CTLT + soft lens micro-contrast counter-bias + `lean` avoid. |
| `openclips-nano-banana-2` | `gemini-nano-banana-2.1` | `image` | 8 cr / `$0.10` (`2026-11-27`) | Up to 8 refs, `faces: any`. CTLT + raw candid skin retention counter-bias + `lean` avoid. |
| `openclips-gpt-image` | `gpt-image-2.6-flare` | `image` | 46 cr / `$0.575` (`2026-12-06`, `1440x2560`/`2560x1440` auto; 12 cr / `$0.15` at `quality: high`) | Routes via `proxy: registry_proxy`. Up to 8 refs (API accepts up to 16), `faces: any`. GPT Image 2.6 Flare (fast iteration); CTLT + tier-gated neutral daylight white-balance counter-bias (suppressed under `editorial_cinema`) + `lean` avoid. |
| `openclips-gpt-image-sunburst` | `gpt-image-2.6-sunburst` | `image` | 46 cr / `$0.575` (`2026-12-06`, `1440x2560`/`2560x1440` auto; 88 cr at `2048x2048`) | **Default for `sheet.draw` (character sheets & avatar generation).** Routes via `proxy: registry_proxy`. Up to 16 refs, `faces: any`. GPT Image 2.6 Sunburst (maximum fidelity & edit consistency); CTLT + tier-gated neutral daylight white-balance counter-bias (suppressed under `editorial_cinema`) + `lean` avoid. |
| `openclips-qwen-image` | `qwen-image-3.0-pro` | `image` | 6 cr / `$0.075` (`2026-11-27`) | Up to 6 refs, `faces: any`. CTLT + photographic realism cues + `lean` avoid. |
| `openclips-wan-image` | `wan-2.7-image-pro` | `image` | 8 cr / `$0.10` (`2026-11-27`) | Up to 6 refs, `faces: any`. CTLT + photographic realism cues + `lean` avoid. |

### Video, Presenter & Audio Models

| Model ID | Upstream `api_id` | Kind | List Rate (`price_read`) | Key Limits & Output |
|---|---|---|---|---|
| `openclips-video` | `seedance-2.5` | `video` | `480p`: `$0.1575`/s, `720p`: `$0.35`/s (default), `1080p`: `$0.8575`/s (`2026-11-26`) | 4–30 s MP4 across `21:9`–`9:16`. `prompt_max_chars: 4500`. Up to 10 refs (`<= 1536 px`, `<= 2 MB`), 1 pixel-locked `first_frame` (`<= 6000 px`, `<= 30 MB`, `frame`-only), First+Last Frame (`frame` + `end_frame` via `imageRoles: ["first_frame", "last_frame"]`), or combined opening `frame` (`Image 1`) + **Cast** sheets (`Image 2..N`) under unified `imageRole: "reference"` (`as_reference_with_pictures: true`, total `<= 10`). `faces: any`. |
| `openclips-kling` | `kling-3.0` | `video` | `720p`: `$0.20`/s, `1080p`: `$0.35`/s (`2026-11-27`) | 5 or 10 s MP4 in `16:9`, `9:16`, `1:1`. `prompt_max_chars: 2500`. Up to 4 refs or 1 `first_frame` (no `last_frame`), `faces: any`. |
| `openclips-omni-flash` | `omni-flash` | `video` | `360p`: `$0.10`/s, `720p`: `$0.15625`/s, `1080p`: `$0.235`/s, `4k`: `$0.46875`/s (`2026-11-28`) | Gemini Omni Flash (1.2) — 4, 6, 8, or 10 s MP4 in `16:9`, `9:16` with always-on native audio, `prompt_max_chars: 4500`, up to 6 refs, 1 pixel-locked `first_frame` (`imageRole: first-frame`, `frame`-only), First+Last Frame (`frame` + `end_frame` via `imageRole: first-last`), or combined opening `frame` (`Image 1`) + **Cast** sheets (`Image 2..N`) under unified `imageRole: "reference"` (`as_reference_with_pictures: true`, total `<= 6`), `faces: any`, `positive_only`. **Note: `veo-3.1` is retired and must never be used in workflows.** |
| `openclips-minimax` | `minimax-h3` | `video` | `768P`: `$0.20`/s, `2K`: `$0.325`/s (`2026-11-27`) | 5, 6, or 10 s MP4 in `16:9`, `9:16`, `1:1`. `prompt_max_chars: 2000`. Up to 4 refs or 1 `first_frame`, `faces: any`. |
| `openclips-wan-video` | `wan-3.0-video` | `video` | `480p`: `$0.1275`/s (10.2 cr/s), `720p`: `$0.255`/s (20.4 cr/s, default), `1080p`: `$0.51`/s (40.8 cr/s) (`2026-12-09`) | 2–15 s MP4 in `16:9`, `9:16`, `1:1`. Sends uppercase `480P`/`720P`/`1080P` and `audio` boolean (`audio_mode: silent` -> `audio: false`). Primary rigid-part First+Last Frame (`frame` + `end_frame` via `imageRoles: ["first_frame", "last_frame"]`) model for `self-assembly-reel`. `prompt_max_chars: 2000`, `faces: any`. |
| `openclips-flux-video` | `flux-3-video` | `video` | `720p`: `$0.225`/s, `1080p`: `$0.375`/s (`2026-11-27`) | 5, 8, or 10 s MP4 in `16:9`, `9:16`, `1:1`. `prompt_max_chars: 2500`. Up to 4 refs or 1 `first_frame`, `faces: any`. |
| `openclips-avatar-6` | `heygen-avatar-6` | `presenter` | `1080p`: `$0.10`/s (default), `2k`: `$0.145`/s (`2026-11-27`) | `longform_presenter: true`. Long-form talking-head presenter via OpenClips Credits. |
| `openclips-omnihuman` | `omnihuman-2.0` | `presenter` | `$0.1792`/s (`2026-11-28`, 14.33 cr/s) | `longform_presenter: false`. Short-form 2–30 s talking-head presenter via `openclips.ai` (selectable whenever explicitly requested). |
| `openclips-voice` | `openclips-voiceover` | `voice` | `$0.08` per 1,000 chars (6.4 cr/1k chars) | 48 kHz WAV voiceover via `/api/workspaces/{ws}/media/voiceovers/` with voice catalog discovery (`/api/voices/`). |
| `openclips-music` | `openclips-music` | `music` | `$0.15` per minute (12 cr/min) | Instrumental music bed (3–600 s) via `/api/workspaces/{ws}/media/music/`. |
| `openclips-scribe` | `openclips-transcript` | `speech` | `$0.22` per hour | Word-level JSON transcription via presigned creative upload + `/api/workspaces/{ws}/media/transcripts/`. |
| `openclips-sfx` | `openclips-sfx` | `sfx` | `$0.05` per clip (4 cr) | Sound effects & foley generation via `/api/workspaces/{ws}/media/sound-effects/`. |

---

## 5. How Models Are Validated & Extended

- **Zero hardcoded parameters:** Adapters and `core/prompt.py` read `models.<id>.params`, `takes`, `makes`, and `prompt` directly from `config/models.yaml`.
- **Host overrides outside git:** Account-specific endpoint IDs belong in `config/host.yaml` (git-ignored; copy `config/host.example.yaml`).
- **Adding a model:** Add its record under `models:` in `config/models.yaml` with `provider`, rates, `price_read`, `does`, `takes`, `makes`, and `prompt`.
- **Verification:** Run `make check`. `tools/validate.py` verifies every task default supports its `kind` and points to a valid adapter, and confirms no `core/` file hardcodes any model or provider name. Use `tools/model_test.py` to record capability probe outcomes (such as clearing `untested` flags).
