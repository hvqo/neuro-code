# 0201. Desktop composer discovery, clipboard images and scope selection

Status: Accepted

## Context

File suggestions and repository commands must resolve against the same checkout
as the next turn. Clipboard images have no stable file name. The desktop needs
to select a session grant without letting a renderer invent permission patterns.

## Decision

Resolve optional session IDs through the existing worktree binding. Bound directory
enumeration and command reads, reject linked paths and expand templates only as
editable text. Never dispatch a template as an application action.

Accept authenticated base64 images up to the session image limit. Check container
signatures and declared types and create a random file exclusively under the
state directory. The regular attachment reader enforces aggregate turn limits.
Prune files after seven days and cap the directory at 128 MiB. Draft storage
holds paths and labels, excluding image bytes.

The session controller owns an in-memory approval broker. Candidate identifiers
are specific to one pending approval. Only typed candidates from policy can be
selected. An invalid selection applies once. Clients omitting the identifier can
still request an identical-action grant when an exact key exists.

## Consequences

Temporary files survive a restart for draft recovery but may expire before a
draft is sent. Closing a session controller discards its grants. Retrying a
message appends a new turn and never implicitly restores a checkpoint.
