---
name: openclips-setup
description: >-
  Set up OpenClips, connect an OPENCLIPS_API_KEY, diagnose why video generation,
  rendering, or URL analysis is unavailable, onboard a brand/channel/Account,
  register recurring characters/Cast and Consent, or choose a Style Pack and Board.
  Use on first run, when onboarding a brand or character, or whenever the user
  asks "kako da podesim OpenClips", "dodaj ključ/brend/lika", or "zašto ne radi
  render/generisanje".
---

# OpenClips Quick Setup & Onboarding

Get a user from zero to their first ready **Account**, **Board**, and **Cast** in under 60 seconds with **one single key (`OPENCLIPS_API_KEY`)** — zero extra vendor keys needed.

## 1. If `oc-mcp` Tools Are Missing

Do not copy plugin files manually or fabricate outputs. Follow `https://openclips.ai/agent-setup/prompt.md`:
- **Claude Code:** `claude plugin marketplace add openclips/skills && claude plugin install openclips@openclips` -> `/plugin configure openclips@openclips` (key from `https://openclips.ai/settings/api/`) or `/reload-plugins` for free local mode.
- **Codex CLI:** `codex plugin marketplace add openclips/skills && codex plugin add openclips@openclips`, then restart Codex CLI.
- **Zero local setup:** Hosted OpenClips MCP at `https://openclips.ai/mcp/`.

## 2. Live Readiness Triage (`context` — Never Guess)

Call `context` (`include_catalog: true`) first and show a crisp live status table from `context.capabilities`, `context.media_tools`, and `context.engines`:

| Capability | What It Needs | If Missing |
|---|---|---|
| **AI Generation** (image, video, voice, music, SFX, ASR) | **`OPENCLIPS_API_KEY` only** | Get free starter credits at `https://openclips.ai/settings/api/`. Add via `/plugin configure openclips@openclips` (Claude Code) or `~/.local/share/openclips/.env` (`chmod 600`, reloads live). Never ask users to paste secrets in plain chat if native config exists, and **never ask for `BYTEPLUS_API_KEY`**. |
| **Local Video Render** | `ffmpeg`/`ffprobe` + `HyperFrames` | Auto-installs on first launch; if `engines.hyperframes.ready` is false, surface `fix`. Note: `--version` alone does not prove a full render until the first build passes. |
| **`$0` Local Telemetry, Spectral Audio DNA & 4-fps Vision QA** | `ffmpeg` only (zero keys) | Works immediately in both free and single-key mode. |
| **Remote TikTok/YouTube/IG URLs** | Optional `yt-dlp` | Local MP4s work without it; for URLs run `brew install yt-dlp` or `pip install yt-dlp`. |
| **Optional Paid Layer-2 Review / Critic** | Optional analysis key | Not needed to start — `$0` Host-Agent 4-fps Vision QA covers visual defects without extra keys. |

## 3. Create Account & Seed Brand Memory (1 Minute)

1. **Create Account (`account` `action: create`):** Set `name`, `language`, `dialect` (e.g. `ekavian` / `ijekavian` for BHS), `presenter_mode`, and `voice`. Keep `auto_approve_under: 0` unless explicitly requested.
2. **Optional Brand Crawl (`account` `action: scout`, `sub_action: brand_crawl`):** If the user shares a website URL (or local brand deck/screenshots), crawl once and save durable positioning, offers, tone, and exact visual tokens (hexes, fonts, polarity) into `ACCOUNT.md` via `account` (`action: memory_patch`, <= 2,500 chars).

## 4. Cast, Wardrobe & Consent Checklist

1. **Inspect existing assets (`cast` `action: list`):** Check both local **Cast** and remote OpenClips Library (`elements`, `avatars`, `environments`).
2. **Keep exact files (`cast` `action: keep`):** Store real brand logos, UI screens, and product photos with explicit `rights` (`mine`, `licensed`, `reference`). Record verifiable real-person **Consent** (`cast` `action: consent`) before using any real face or voice.
3. **Recurring Character Sheet Rules (`cast` `action: draw`):**
   - Always describe **complete head-to-toe wardrobe** (explicitly including pants/skirt and footwear) inside `what` so full-body sheets never hallucinate missing clothes.
   - Put **permanent identity only** in `what`/`signature`; put sheet-only cues in `sheet_notes` and one-shot temporary details (injuries, moods, held props) in the shot's `seen`.
   - **Disclose sheet model cost before drawing:** Default `openclips-gpt-image-sunburst` (`~46 cr / $0.58`) gives maximum identity fidelity; offer cheaper alternatives upfront (`openclips-nano-banana-pro` `~12 cr / $0.15`, `openclips-image` `~4 cr / $0.05`) if the user prefers lower cost.
   - <!-- remove-when: cast-redraw-face-lock --> When redrawing a character's wardrobe after approving a face, anchor to the approved image rather than words-only redraw so the face stays consistent.
4. **Register to OpenClips Library (`cast` `action: register`):** Passing an existing local `asset` automatically infers `name` and `kind`. For real-person Seedance video characters, pass `payload: {train_avatar: true, rights_attested: true}` after approval and poll `cast` (`action: avatar_status`, `payload: {avatar_id, wait_s: 20}`) until `seedance_ready: true`.

## 5. Fork the Right Style Pack (`style` `action: fork`)

Match the **Style Pack** to the content's real lighting and genre:
- **Dark documentary / true-crime / suspense:** `dark-narrative` (16:9 & 9:16, motivated practical light, `native_audio: preserve`). Do NOT put dark stories on sunlit studio packs (`youtube-editorial`).
- **Bright talking-head / YouTube explainer:** `youtube-editorial` or `creator-talking-reel`.
- **Faceless vertical story / product / SaaS:** `faceless-story`, `product-commercial`, `saas-product-demo`, `self-assembly-reel`.
- **Want to copy a specific viral video's style?** Switch to `openclips-viral-clone` to graduate a dedicated **Board** from 1–3 **Reference** videos.

*Done when:* live readiness is verified, **Account** and **Board** exist, and you hand straight into `openclips` with one concrete next step for the user's first video.
