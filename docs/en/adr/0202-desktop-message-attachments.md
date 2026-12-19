# 0202. Session-bound desktop attachment previews

Status: Accepted

## Context

The model receives images as data URLs and files as inline text. Desktop history
needs filenames and previews without exposing a general file reader.

## Decision

Store optional attachment metadata on content parts in existing message JSON.
Preserve the original prompt projection and keep file contents in the model input.
Recovery, forks and SQLite can carry these fields without a table migration.
Legacy inline images receive generated display names. Legacy file markers are
labels only and do not authorize reads.

Derive opaque identifiers from the session, message position, part and content.
The authenticated endpoint looks up an image in that session and serves only
the saved bytes after verifying the size, container and media type. An uploaded
image also requires its managed random key to remain available. No local path
supplied by a client is opened for preview. Return a private five-minute cache
policy. Revoke renderer blob URLs when their consumers unmount.

## Consequences

Moving a local source file does not change an existing message. Expired managed
uploads become unavailable in history even though the original input remains
in the session for model replay. A fork gets distinct attachment identifiers.
