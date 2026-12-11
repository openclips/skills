---
status: accepted
---

# Four-Level Tenant Hierarchy (Workspace → Account → Board → Run)

To support massive vertical scaling where a single user or agency operates multiple channels, brands, or clients under one billing boundary, we adopt a four-level hierarchy: `Workspace → Account → Board → Run`. This replaces the earlier flat `Workspace → Board` v1 model so each Account owns isolated Memory, voice, Cast, and one or more Boards (e.g., long-form YouTube vs short-form Reels) while sharing Workspace credits and membership.

## Considered Options

- **Flat Workspace (`Workspace → Board → Run`)**: Simpler for a solo single-channel user, but mixes Memory, Cast, and Verdicts across distinct channels or agency clients.
- **Four-level hierarchy (`Workspace → Account → Board → Run`)**: Aligns 1:1 with `openclips.ai`'s Workspace credit boundary while giving every channel/brand an isolated vertical container.

## Consequences

- Memory, Profiles, and episodic Verdict history are scoped to an `Account` (with user-wide working preferences in `USER.md`).
- Storage adapters (local filesystem and cloud object store/database) key all tenant paths under `workspaces/<ws>/accounts/<account>/`.
