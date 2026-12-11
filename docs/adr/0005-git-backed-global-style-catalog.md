---
status: accepted
---

# Git-Backed Global Style Catalog With Cloud and Local Sync

Platform creators author every global `Style Pack` as a single self-contained folder under `packs/styles/<slug>/` (holding `style.yaml`, `style.md`, `manner.yaml`, `INSTRUCTIONS.md`, and `moodboard/` assets) in git as the single source of truth. Deployments automatically sync this catalog to the Cloud runtime, while local installations can pull the latest global Style Packs via `catalog sync` without requiring a git pull.

## Considered Options

- **Database-first Admin CMS in the cloud**: Convenient for non-technical editing, but splits versioning from the codebase, breaks offline local usage, and prevents CI validation of Style Packs.
- **Git-only without sync**: Simple for developers, but forces local users to manually update the repo to receive new global styles.
- **Git source-of-truth with automatic cloud sync and `catalog sync`**: Keeps all global styles code-reviewed, gate-validated, and portable while enabling instant distribution to both Cloud and Local users.

## Consequences

- Adding a new global style requires zero Python changes—only adding one validated folder under `packs/styles/<slug>/`.
- A helper command can draft a new `Style Pack` folder from a reference video and/or images so creators can publish styles rapidly.
