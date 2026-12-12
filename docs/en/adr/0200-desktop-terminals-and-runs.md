# 0200. Desktop terminal ownership and session runs

Status: Accepted

## Context

A workbench view can disappear while a shell or a tool still runs. Child sessions
have durable relationships, while live subprocess handles belong to individual
bindings and cannot be reconstructed safely from process IDs.

## Decision

The authenticated v1 terminal collection owns desktop PTYs independently of
WebSocket attachments. Serialize admission through registration, limit the server
to eight live terminals, and trim exited history to 32 entries on admission.
Keep the existing platform manager responsible for workspace validation,
sandboxing and process-tree teardown. Delete closes just the selected session
and its sockets. Worktree cleanup and shutdown also close their respective sets.

Expose session runs through two collections. Query linked children through the
relationship service and delegate resume and local fork to the existing lifecycle.
Only offer cancellation for a matching live child coroutine. The isolated
executor remains responsible for cleanup and the final durable task status.
Retain up to 256 redacted prompt and result previews in memory. Do not load
child transcripts to supply missing previews.

List and cancel background commands through the existing binding scope, without
opening a binding on a read. Redact before limiting output to its final 4096
characters. Never accept client-supplied process IDs or expose artifact paths.

## Consequences

Reloaded clients can reattach to a live shell and replay its bounded output.
Process restart retains durable relationships but loses in-memory previews and
cancellation handles. A stale active record does not grant control of a process.
