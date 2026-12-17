# Contributing

Thank you for contributing to **OpenClips**.

## Before You Start

1. Read [CLAUDE.md](CLAUDE.md), [GLOSSARY.md](GLOSSARY.md), and [docs/architecture.md](docs/architecture.md) (plus relevant ADRs in `docs/adr/`).
2. Set up the local Python 3.12+ environment and run the validation gate and offline test suite:

```bash
make setup
make check
```

`make check` runs `tools/validate.py` (static architecture, pack contract, font, layout, and secret checks) followed by the full offline pytest suite (`tests/conftest.py` blocks sockets, child workers, and live renderers).

## Architecture Rules

- **Single v2 execution path:** All interfaces (CLI, local stdio MCP, Cloud Streamable HTTP MCP, and Python package) share the exact 9-tool contract in `core/tools.yaml`.
- **Layer boundaries:** In `core/`, imports go strictly downward (`core.cli`/`core.mcp` -> `core.tools` -> `core.steps.*` -> Level 0 `core/*` -> `adapters/*`). `adapters/` never imports `core/`. Only `adapters/` opens sockets or spawns subprocesses.
- **Data-driven catalog and kit:** Add new **Style Pack**s (`packs/styles/`), **Format**s (`packs/formats/`), sizes (`packs/sizes/`), **Layout**s (`kit/static/layouts/`), video widgets (`kit/video/widgets/`), or bundled desktop fonts (`kit/fonts/`) as data files before changing Python code.
- **Zero paid calls in tests:** Always mock paid providers and external renderers in tests.
- **Public-safe content:** Never commit API keys, `.env`, real-person faces/voices, client brands, or machine-local paths.

## How Releases and Pull Requests Land

The public repository (`openclips/skills`) is published from the private development repository as a clean, single-commit snapshot for each release so only the released tree is exposed. Pull requests opened on `openclips/skills` are reviewed by maintainers, ported upstream, and shipped in the next release with credit in [CHANGELOG.md](CHANGELOG.md).
