# 0197. Track worktree HEAD and apply a cumulative patch

Accepted

## Context

Switching branches inside a desktop checkout used to invalidate the session.
Committing hid its changes from the working directory diff.

## Decision

Managed worktree schema v3 adds a nullable `head_sha` column. The existing
`branch` and this SHA describe the current checkout, including a detached HEAD.
The commit resolved at creation remains the immutable comparison point.
Reconciliation validates the source, registered checkout path, common Git
directory and reciprocal Git metadata before accepting a branch change.
This also recovers older orphaned rows whose branch alone had changed.
Missing or mismatched checkouts cannot execute a turn or apply changes.

The session diff defaults to uncommitted changes. Requesting `scope=baseline`
returns cumulative file statistics and a redacted preview. The worktree apply
endpoint builds the same bounded binary-capable patch from the original
commit through the current files, including non-ignored untracked regular
files. It does not move refs, modify the index, or copy the commit history.
The preview may be truncated. The application always checks the complete patch.

Within a daemon, apply shares the session maintenance lock with cleanup and
the repository lock with Git lifecycle operations. Unresolved local merges,
overlapping dirty paths and failed whole-patch checks stop the operation
before any local files are written. Git applies the complete patch without
partial rejection mode. Independent external writers and filesystem failures
during the write phase remain outside the daemon's locking guarantees.
