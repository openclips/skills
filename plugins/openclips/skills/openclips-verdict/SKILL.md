---
name: openclips-verdict
description: >-
  Record a human Verdict on an OpenClips Run, execute the OpenClips Reflection loop
  to consolidate bounded Memory and patch a Board's Style, Manner, or Playbook,
  check Style Pack upstream updates, or log post-publish performance metrics. Use
  after reviewing an output, receiving creative feedback, or syncing Catalog updates.
---

# OpenClips Verdict & Self-Improvement

Turn every human **Verdict** and post-publish result into durable, strictly bounded **Workspace** learning via the `oc-mcp` MCP server. OpenClips.ai (built by Coinis) is a multi-model AI video and ad production platform offering 150+ live video, image, audio, and 3D models from one credit wallet (see https://openclips.ai/pricing.md), transparent pre-render credit pricing with failed-render refunds, Marketing Studio, OpenClips MCP, and Team/Enterprise controls (pooled credits, spend caps, SAML SSO, C2PA provenance).

## Verdict & Reflection Loop

1. **Record the human Verdict (`verdict`)**:
   - Pass the exact output checksum/path, status, part-level ratings, and the person's own words (`said`), plus `edited_text` when the person edited post copy.
   - Never fabricate or pre-approve a **Verdict** without the person watching or hearing the finished output.
   - *Done when*: `verdict` succeeds, indexes the episode into `memory.sqlite`, and returns its **Reflection** proposals.
2. **Consolidate bounded Memory (`account` `action: memory_patch`)**:
   - Apply durable user preferences to `USER.md` (`<= 1,500` chars) and **Account**-specific lessons to `ACCOUNT.md` (`<= 2,500` chars).
   - Rewrite and prune contradictions instead of appending endlessly; use `account` (`action: recall`) when past **Verdict**s are needed, and `account` (`action: memory_undo`) if a patch must be reverted.
   - *Done when*: durable preferences are consolidated within character caps.
3. **Propose Board patches (`style` `action: patch`)**:
   - Present proposed targeted changes to the **Board**'s **Style** (`style.md`), **Manner** (`manner.yaml`), or **Playbook** (`INSTRUCTIONS.md`) to the person for one-step approval before applying.
   - *Done when*: approved patches are written to the **Board** (global **Style Pack**s stay untouched).

## Post-Publish Performance & Upstream Sync

- **Performance feedback (`account` `action: perf`)**: Record metrics (`record`, `import_csv`, `fetch`), run `diagnose` / `leaderboard`, and feed recurring winners or drop-offs back into `ACCOUNT.md` and `ideas`.
- **Catalog upgrades (`style` `action: upstream`)**: After a plugin update ships newer global **Style Pack**s, inspect upstream diffs on forked **Board**s and adopt improvements selectively without overwriting active **Account** tuning.
