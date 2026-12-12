# 0196. Bind desktop sessions to managed Git worktrees

Accepted

## Context

The desktop daemon serves a single source checkout. Concurrent conversations need independent tool roots, instructions, Git views, checkpoints and terminal directories. An arbitrary path supplied by the renderer must never grant workspace access.

## Decision

The authenticated v1 worktree resource exposes create, list, inspect and remove operations for the current repository. Session creation defaults to local execution. Worktree mode creates a managed branch or attaches an unbound managed checkout. A session summary, including the summary in session detail, identifies the execution mode, checkout, branch, path and lifecycle state. Terminal creation accepts a session ID or a worktree ID.

The existing SQLite session alias namespace `desktop-worktree` stores the managed ID alongside the session and its effective cwd in one transaction. The alias constraints allow one session per checkout. The managed worktree database remains authoritative for ownership and branch identity. Session deletion releases the alias by cascade. A worktree session cannot be forked into a second writer on the same checkout.

Before execution the server checks the registered source, managed path and linked Git repository. A missing or removed checkout leaves the transcript readable and prevents execution. The daemon derives a binding configuration from the authorized root without mutating the shared configuration or adding the source directory to its roots. The existing sandbox profile applies. With OS sandboxing disabled, arbitrary shell programs still have the host user's OS permissions.

Each session coordinates turns with maintenance operations. Each checkout serializes attachment, terminal startup and removal. The application service serializes Git lifecycle changes per repository. These locks do not span independent agent runs. Turn protection is scoped to the owning daemon.

Removal retains the branch. An active turn, Git lock or uncertain identity blocks removal even with force. Only an explicit retry with `force=true` may discard dirty files after a second desktop confirmation. An interrupted create can leave an unattached checkout, which the desktop can reattach or remove through the managed list.
