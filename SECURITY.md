# Security Policy

## Reporting a Vulnerability

Report security issues privately to **security@openclips.ai**. Include the affected file or tool, a concise description, and reproduction steps where possible. Please do not open a public GitHub issue for security reports.

We aim to acknowledge reports within a few business days and coordinate a disclosure window before details are published.

## Security Model

- **Workspace & secret isolation:** All private **Account**s, **Board**s, **Cast**, **Consent** records, **Memory**, and `.env` credentials stay outside git. `tools/validate.py` fails on tracked API keys or machine-local paths, and `core/memory.py` sanitizes `USER.md` and `ACCOUNT.md` against prompt injection and secret leakage.
- **Money Gate (`core/jobs.py`):** Every paid generation call returns a free **Estimate** (cost and external file disclosure) first and never spends without explicit approval naming that **Estimate** digest (or an **Account**'s explicitly configured `auto_approve_under` ceiling, which defaults to `0`). To read a live price before your yes, `plan`, `generate`, `cast` and `style` send the words and settings of a request to OpenClips when a key is set. No file is sent before the yes.
- **Strict layer boundaries:** Only `adapters/` opens network sockets or launches subprocesses; `core/` never touches the network or executes child processes directly.

## Supported Versions

Security fixes are applied to the latest published release on `main`. Older releases are not maintained.
