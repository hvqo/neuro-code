# Contributing to Neuro Code

Neuro Code is a Python-native modular monolith. Follow the layer boundaries,
security invariants, and verification workflow below when making changes.

## Required checks

```bash
uv run python scripts/check_all.py
```

`scripts/check_all.py` runs the lock check, documentation consistency,
Ruff, format, mypy, pytest with coverage, and the build. It accepts `--quick` to
skip the slow test run and build, and `--no-uv` to skip uv-only steps. Adding a
gate means editing that script, not several hand-written copies.

All checks must pass on Python 3.12. Platform-sensitive work also requires the
Linux, macOS, and Windows CI matrix.

## Credential-gated live checks

The default pytest selection excludes tests marked `live`. Running them
requires both explicit marker selection and the cost/network environment gate:

```bash
export DEEPSEEK_API_KEY="provided-by-your-secret-manager"
NEURO_CODE_RUN_LIVE_TESTS=1 uv run pytest -m live tests/live
```

Never commit a populated `.env`, cassette, response dump, or failure artifact.
Live tests must use bounded tokens and timeouts, avoid destructive tools, and
must not print credentials, headers, or complete request bodies. A missing key
is a skip, not a failure. `.env.example` documents variable names only; neither
application nor test code loads `.env` implicitly.

## Code rules

- Domain and application code cannot import UI frameworks, provider SDKs,
  database drivers, or platform implementations.
- External dictionaries are validated at adapters; typed immutable objects
  cross internal module boundaries.
- Async tasks must have an owner, cancellation behavior, and shutdown path.
- Every side effect passes through permissions and the appropriate workspace or
  platform adapter.
- Never log credentials, authorization headers, raw secret files, or full HTTP
  request bodies.
- Explicit sandbox profiles fail closed.
- Every behavior change includes tests. Update `docs/en/architecture.md` or add
  a single-language English ADR under `docs/en/adr/` only when changing an
  architectural boundary, persistence schema, or external protocol contract.
- Only `README.md` and `docs/zh-CN/README.md` are maintained bilingually;
  internal engineering documentation lives in English under `docs/en/`.

## Source provenance

The upstream Apache-2.0 license permits derivative work but requires notices.
Code adapted from an upstream file must record its path and commit in the pull
request and preserve all applicable third-party attributions. Do not copy code
from a component until its entry in upstream `THIRD-PARTY-NOTICES` has been
reviewed.
