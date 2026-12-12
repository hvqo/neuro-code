"""Derive restore points from the durable undo events, newest first."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from neuro_code.application.checkpoints.service import WorkspaceCheckpointApplicationService
from neuro_code.application.ports.checkpoints import WorkspaceCheckpointError
from neuro_code.application.ports.storage import SessionStore
from neuro_code.domain.checkpoints import (
    CheckpointFingerprint,
    RollbackAttemptId,
    RollbackState,
    SourceWorkspaceCheckpointGrant,
    WorkspaceProjection,
    workspace_projection_fingerprint,
)
from neuro_code.domain.conversation.messages import Message, Role
from neuro_code.domain.workspace_undo import WorkspaceUndoAssociation, WorkspaceUndoState


class RestoreConflict(Exception):
    """A precondition changed or a verified rollback could not be completed."""


@dataclass(frozen=True, slots=True)
class TurnCheckpoint:
    association: WorkspaceUndoAssociation
    created_at: datetime
    prompt: str
    user_ordinal: int | None
    reason: str | None
    turns: int


@dataclass(frozen=True, slots=True)
class CheckpointTimeline:
    entries: tuple[TurnCheckpoint, ...]
    sequence: int
    current: CheckpointFingerprint | None
    item_count: int


def changed_paths(before: WorkspaceProjection, after: WorkspaceProjection) -> tuple[str, ...]:
    old = {entry.path: entry for entry in before.entries}
    new = {entry.path: entry for entry in after.entries}
    return tuple(sorted(path for path in old.keys() | new.keys() if old.get(path) != new.get(path)))


async def build_timeline(
    session_id: str,
    store: SessionStore,
    service: WorkspaceCheckpointApplicationService,
    grant: SourceWorkspaceCheckpointGrant | None,
    history: Sequence[WorkspaceUndoAssociation],
    sequence: int,
) -> CheckpointTimeline:
    if not history:
        return CheckpointTimeline((), sequence, None, 0)
    items = await store.load_session_items(session_id)
    users = [
        (i, m.content)
        for i, m in enumerate(items)
        if isinstance(m, Message) and m.role is Role.USER and m.synthetic_reason is None
    ]
    attempts = await store.load_turn_attempts(session_id)
    prompts = {a.turn_id: a.input.prompt for a in attempts if a.input is not None}
    states: dict[str, WorkspaceUndoAssociation] = {}
    dates: dict[str, datetime] = {}
    invalidated: set[str] = set()
    for event in history:
        dates.setdefault(event.turn_id, event.updated_at)
        previous = states.get(event.turn_id)
        if previous and previous.checkpoint_id:
            if event.checkpoint_id is None:
                invalidated.add(event.turn_id)
                continue
            event = replace(
                event,
                changed_files=event.changed_files or previous.changed_files,
                item_boundary=previous.item_boundary,
            )
        states[event.turn_id] = event

    barrier = None
    current = None
    live = None
    if not grant:
        barrier = "capability_unavailable"
    elif await store.load_open_turn_attempts(session_id):
        barrier = "active_turn"
    else:
        try:
            live = await service.inspect(grant)
            current = workspace_projection_fingerprint(grant, live)
        except WorkspaceCheckpointError:
            barrier = "workspace_changed"
    expected = current
    result: list[TurnCheckpoint] = []
    depth = 0
    for entry in reversed(states.values()):
        cid = entry.checkpoint_id
        if cid is None:
            barrier = "unsafe_turn"
            continue
        prompt = prompts.get(entry.turn_id, "")
        boundary = entry.item_boundary
        # A first turn can also persist a new system prefix before its user item.
        ordinal = next(
            (idx for idx, (i, _) in enumerate(users) if boundary is not None and i >= boundary),
            None,
        )
        if ordinal is not None and users[ordinal][1] != prompt:
            ordinal = None
        if boundary is None and prompt:
            # For older events, never guess between duplicate prompts.
            matches = [idx for idx, (_, text) in enumerate(users) if text == prompt]
            if len(matches) == 1:
                ordinal = matches[0]
                entry = replace(entry, item_boundary=users[ordinal][0])
        if entry.state is WorkspaceUndoState.ROLLED_BACK:
            result.append(
                TurnCheckpoint(entry, dates[entry.turn_id], prompt, None, "already_rolled_back", 0)
            )
            continue
        if entry.turn_id in invalidated:
            barrier = "unsafe_turn"
        depth += 1
        if (
            entry.state is not WorkspaceUndoState.AVAILABLE
            or not entry.expected_current_fingerprint
        ):
            barrier = "unsealed"
        try:
            checkpoint = await service.get(cid)
            if not checkpoint:
                barrier = "snapshot_missing"
            elif SourceWorkspaceCheckpointGrant.from_checkpoint(checkpoint) != grant:
                barrier = "workspace_changed"
            else:
                projection = await service.load_projection(cid)
                if expected != entry.expected_current_fingerprint:
                    barrier = barrier or "workspace_changed"
                if not barrier and live and not entry.changed_files:
                    entry = replace(entry, changed_files=changed_paths(projection, live))
                live = projection
                expected = checkpoint.source_fingerprint
        except (WorkspaceCheckpointError, ValueError, OSError):
            barrier = "snapshot_missing"
        turns = len(users) - ordinal if ordinal is not None else depth
        result.append(TurnCheckpoint(entry, dates[entry.turn_id], prompt, ordinal, barrier, turns))
    return CheckpointTimeline(tuple(result), sequence, current, len(items))


async def restore_target(
    timeline: CheckpointTimeline,
    checkpoint_id: str,
    truncate: bool,
    store: SessionStore,
    service: WorkspaceCheckpointApplicationService,
    grant: SourceWorkspaceCheckpointGrant | None,
    attempt_factory: Callable[[], RollbackAttemptId],
) -> tuple[tuple[str, ...], int, str | None]:
    affected = []
    for node in timeline.entries:
        if not node.reason:
            affected.append(node.association)
        if str(node.association.checkpoint_id) == checkpoint_id:
            break
    else:
        raise LookupError("Checkpoint not found")
    if node.reason or not grant or not timeline.current:
        raise RestoreConflict(node.reason or "workspace_changed")
    association = node.association
    cid = association.checkpoint_id
    assert cid is not None
    if truncate and node.user_ordinal is None:
        raise RestoreConflict("conversation_boundary_missing")
    checkpoint = await service.get(cid)
    if not checkpoint:
        raise RestoreConflict("snapshot_missing")
    attempt_id = attempt_factory()

    async def restore_code() -> None:
        attempt = await service.rollback(
            cid, target=grant, attempt_id=attempt_id, expected_current_fingerprint=timeline.current
        )
        final = await service.inspect(grant)
        if (
            attempt.state is not RollbackState.COMPLETED
            or workspace_projection_fingerprint(grant, final) != checkpoint.source_fingerprint
        ):
            raise RestoreConflict("rollback_failed")

    # Commit the target last for the one-shot undo and verification handoff projections.
    rolled = tuple(
        replace(
            a,
            state=WorkspaceUndoState.ROLLED_BACK,
            updated_at=datetime.now(UTC),
            verification_mutation_id=f"undo-{attempt_id.value}",
            rollback_attempt_id=attempt_id,
        )
        for a in affected
    )
    if not await store.restore_checkpoint(
        rolled,
        sequence=timeline.sequence,
        item_count=timeline.item_count,
        truncate_at=association.item_boundary if truncate else None,
        restore_code=restore_code,
    ):
        raise RestoreConflict("session_changed")
    paths = tuple(sorted({p for a in affected for p in a.changed_files}))
    return paths, node.turns, node.prompt if truncate else None
