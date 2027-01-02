# ADR-0016: Finished Films Are Saved to the Library

**Status:** Accepted  
**Date:** 2026-12-23  

## Context

The clips of a film are made by the service, so they stand in the Library of the person's workspace. The film is cut and drawn on their own computer ([ADR-0007](0007-openclips-cloud-mapping-and-dual-renderer.md)) and stood only there. A tester who made three reels on v0.6.2 opened the Library, found the pieces and asked whether the missing film was meant. It was not: no decision said so. A second cut also replaced the first one on disk.

## Decision

1. A film that holds its measured rows (`render`, `action: verify` or `both`, status `ready`) is saved to the Library by itself, when its **Run** paid for work of a provider that has one. It goes to the workspace that paid.
2. The question before that money says so. Nobody finds out afterwards.
3. An **Account** says no once: `account` (`action: update`, `payload: {save_to_library: false}`).
4. A film whose Run paid for nothing leaves the computer only when a person asks for it: `render` (`action: save`). Local work keeps the promise that it sends nothing out. The same call saves a film of an Account that said no, and tries again one that failed.
5. Every cut is a version of its own in the Library, by the checksum of its bytes. On disk the cut before a new one moves to `out/history/<output>.v<N>.mp4`. The ten newest stay, and each one that a person judged.
6. Saving is free, runs after the call in a worker (`save-<run>`), and never fails a Run. `runs/<run>/library.json` says where each film stands.

## Consequences

- The Library shows the film under **Uploads**, because it is a file that was sent there. The clips stand under Creations. Showing it beside them needs a change in the backend.
- A Run that was approved before this version did not hear the sentence of point 2. Its film goes to the workspace that paid all the same, and the answer says so.
- One more kind of file leaves the computer by default. It goes to the same workspace that already holds the clips of the film.
- Statics, carousels and thumbnails still stand on disk alone.
- A film above 500 MB is not sent, and the answer says so.
