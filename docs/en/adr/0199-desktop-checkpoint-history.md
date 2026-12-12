# 0199. Restore an earlier desktop turn from its source projection

Status: Accepted

## Context

Single-step undo protects a sealed post-turn fingerprint. Applying the same test to an
older turn would reject subsequent legitimate edits. Using only the newest fingerprint
would silently discard changes made outside the session between turns.

## Decision

- Fold the existing undo events by turn identity, retaining capture order. The v1
  checkpoint list returns newest first. New events also carry the pre-turn session
  item count and the paths changed at seal time. A legacy event can identify a
  conversation boundary only when its prompt resolves unambiguously.
- Resolve the session checkout again for every request. Validate artifact integrity,
  repository identity, canonical path, HEAD and branch. Starting from the live projection,
  compare each sealed post-turn fingerprint to the next pre-turn fingerprint. An unsafe
  transition blocks that point and all earlier points. Consumed entries remain visible.
- Serialize restoration with turn admission. Reserve the SQLite writer and check the
  event sequence, item count and open attempts before running the existing checkpoint
  engine against the verified checkout. Only after final projection verification can
  the transaction record consumed checkpoints and optionally truncate conversation
  items, refresh search and invalidate derived execution and compaction state.
- Keep the event and recovery audit trail. Conversation restore is not secure erasure.
  The response includes the original prompt with normal desktop credential redaction.
  Drop the live conversation binding after truncation so the next turn reloads the prefix.

## Consequences

The existing undo API stays one-shot. Git and SQLite cannot share a crash-atomic commit.
An interrupted restore cannot commit a premature history deletion. A mismatch on a
subsequent attempt fails closed. The session database writer is held during explicit
restoration, so concurrent persistence can briefly wait.
