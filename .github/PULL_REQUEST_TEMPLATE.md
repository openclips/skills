## Summary

<!-- Describe what this PR changes and why. Link related issues or Discussions. -->

## Type of Change

- [ ] New or updated **Style Pack**, **Format**, size, **Cast** sheet, or guide (`packs/`)
- [ ] Renderer **Kit** improvement (`kit/`)
- [ ] Core platform or adapter change (`core/`, `adapters/`)
- [ ] Plugin, packaging, CI, or documentation update

## Verification Checklist

- [ ] `make check` (`tools/validate.py` + offline `pytest -q`) passes locally with zero errors
- [ ] Zero secrets, API keys, `.env` files, private client brands, or machine-local paths (`/Users/`, `/home/`, `C:\Users\`)
- [ ] Zero paid provider calls in tests (all paid providers and live renderers are mocked)
- [ ] Canonical vocabulary from `GLOSSARY.md` used consistently
- [ ] Every new or updated **Style Pack**, **Format**, size, or **Layout** includes factual `evidence` (and public-safe **Reference** images where applicable)
- [ ] Version parity maintained across manifests when bumping `core/__init__.py`
