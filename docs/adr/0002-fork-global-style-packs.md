---
status: accepted
---

# Fork Global Style Packs Into Account Boards

Platform creators publish complete global `Style Pack` folders (visual Style, mood References, editing Manner, and creative Playbook). When an Account adopts a Style Pack, the platform creates an isolated fork (`Board`) that records `derived_from: <pack>@<version>` rather than live-linking to the global pack, ensuring platform updates never silently alter an active channel's visual identity while allowing explicit opt-in updates.

## Considered Options

- **Live-linked inheritance**: Global improvements propagate automatically, but any edit to a popular Style Pack risks unexpectedly breaking visual consistency across thousands of live channels.
- **Snapshot fork with `derived_from` tracking**: Each Account freely evolves its Board, Playbook, and Manner with full isolation, while retaining lineage for optional upstream upgrades.

## Consequences

- Adding a new global style requires authoring one self-contained folder in the platform catalog with zero code changes.
- Boards are fully self-contained and portable between cloud and local environments.
