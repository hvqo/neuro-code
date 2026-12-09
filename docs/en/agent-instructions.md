# Neuro Code agent instructions

## Source of truth

- Neuro Code source code, tests, and executable behavior are the source of truth.
- Do not mechanically port external modules or synchronize files by path.
- Deliver independently designed, testable vertical user capabilities.

## Architecture

- Deliver vertical user capabilities through the canonical ports in
  `src/neuro_code/application/ports` (`neuro_code.application.ports.*`).
  New production code must use the canonical application ports paths.
- Domain/application code must not depend on UI, provider, database, or
  platform implementations.
- Preserve CLI/config/session/protocol compatibility at boundaries while using
  Python-native internals.
- Route side effects through permissions and workspace/platform adapters.
- Never weaken an explicitly requested sandbox or expose a credential.
- Only `README.md` and `docs/zh-CN/README.md` remain bilingual; keep internal
  engineering docs and ADRs in English under `docs/en/`.
- Do not add an ADR for routine changes; add a single-language English ADR
  under `docs/en/adr/` only when changing an architectural boundary,
  persistence schema, or external protocol contract.

## Completion checks

Run all of the following for implementation changes:

```bash
uv run python scripts/check_all.py
```

`scripts/check_all.py` is the single source of truth for the completion checks
(lock check, documentation consistency, Ruff, format, mypy, pytest
with coverage, and build); adding a gate means editing that script rather than
several hand-written copies. `--quick` skips the slow test run and build.

Update `docs/en/architecture.md` or add a single-language English ADR under
`docs/en/adr/` whenever an architectural boundary, persistence schema, or
external protocol contract changes.
