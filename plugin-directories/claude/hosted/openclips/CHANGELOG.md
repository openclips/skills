# Changelog

The version of the OpenClips plugin listed in the Claude plugin directory. It is Markdown skills plus the hosted OpenClips MCP server. The local OpenClips engine is a separate package, on the `main` branch of the same repository.

## 0.8.0

- The skills use the server's current tools: preset looks for image ads, one price check for every request, uploads from your device, reframing and trimming for images and videos, and listing sets for marketplaces.
- Talking reels start from a script you approve.
- Real estate gains the property looks and floor-plan renders. The separate 30-second property video format is gone; property videos are now animated from the listing's own photos.
- Ad copy is written by the ad-craft skill in the chat, and is no longer attached to a creative.
- The API skill covers routes through the connected server only; writing code against the REST API is left to the API reference.
- The plugin folder holds only what Claude loads: no scripts, tests or manifests for other tools.
