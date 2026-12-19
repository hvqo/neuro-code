# 0203. Local desktop diagnostics

Status: Accepted

## Context

Support needs a reproducible environment summary without exporting conversations,
configuration files, credentials or raw trace events.

## Decision

The authenticated GET endpoint at `/api/v1/diagnostics` projects an allowlist of
runtime fields. An optional `session_id` selects only the latest in-memory turn
metrics. Missing traces are null. Extension lists are capped at 100 per kind.
Provider URLs retain the origin and simple version paths only.

The desktop adds bounded sanitized process logs and selected UI facts. Export
requires a local save dialog or browser download and never sends the bundle
to a support service.

## Consequences

Bundles can identify a workspace and its configured integrations. Users can
inspect the JSON before sharing. Restarting the server loses historical logs
and traces. The bundle is not a backup.
