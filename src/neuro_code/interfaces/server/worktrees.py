"""Desktop session routing. Persist identifiers, never accept a client-supplied root."""

from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path

from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.worktree import WorktreeError, WorktreeFailureKind
from neuro_code.application.worktrees.service import WorktreeApplicationService
from neuro_code.domain.worktree import (
    WorktreeCreateRequest,
    WorktreeKind,
    WorktreeOwnership,
    WorktreeSnapshot,
    WorktreeState,
)
from neuro_code.interfaces.server.schemas import (
    CreateWorktreeRequest,
    SessionSummarySchema,
    WorktreeListResponse,
    WorktreeSummarySchema,
)

SESSION_NAMESPACE = "desktop-worktree"


class DesktopWorktrees:
    def __init__(
        self, service: WorktreeApplicationService, sessions: SessionStore, workspace: Path
    ) -> None:
        self.service = service
        self._sessions = sessions
        self.workspace = workspace
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._locks: dict[str, asyncio.Lock] = {}

    def lock(self, identifier: str) -> asyncio.Lock:
        """Coordinate binding, PTY startup and cleanup for just this checkout."""
        return self._locks.setdefault(identifier, asyncio.Lock())

    async def initialize(self) -> None:
        async with self._init_lock:
            if not self._initialized:
                await self.service.initialize()
                self._initialized = True

    async def aliases(self) -> dict[str, str]:
        return await self._sessions.session_aliases(SESSION_NAMESPACE)

    def _owned(self, snapshot: WorktreeSnapshot) -> bool:
        expected = (
            self.service.managed_root
            / snapshot.repository.repository_id
            / snapshot.worktree_id.value
        )
        return (
            snapshot.managed
            and snapshot.ownership is WorktreeOwnership.MANAGED
            and snapshot.repository.source_worktree == self.workspace
            and snapshot.canonical_path == expected
        )

    async def record(self, identifier: str) -> WorktreeSnapshot:
        await self.initialize()
        snapshot = await self.service.record(identifier)
        if not self._owned(snapshot):
            raise WorktreeError(
                "Worktree does not belong to this workspace", kind=WorktreeFailureKind.UNMANAGED
            )
        return snapshot

    async def inspect(self, identifier: str) -> WorktreeSnapshot:
        await self.record(identifier)
        return await self.service.inspect(identifier)

    async def root(self, identifier: str) -> Path:
        snapshot = await self.record(identifier)
        binding = await self.service.workspace_binding(identifier)
        linked = await self.service.repository_identity(binding.primary_root)
        if (
            binding.primary_root != snapshot.canonical_path
            or linked.source_worktree != binding.primary_root
            or linked.common_dir != snapshot.repository.common_dir
        ):
            raise WorktreeError("Worktree path changed", kind=WorktreeFailureKind.IDENTITY_MISMATCH)
        return binding.primary_root

    async def session_root(self, session_id: str) -> Path:
        summary = await self._sessions.get_session(session_id)
        identifier = (await self.aliases()).get(session_id)
        root = await self.root(identifier) if identifier else self.workspace
        if Path(summary.cwd) != root:
            raise WorktreeError(
                "Session belongs to a different workspace",
                kind=WorktreeFailureKind.IDENTITY_MISMATCH,
            )
        return root

    async def annotate(self, sessions: list[SessionSummarySchema], *, live: bool = False) -> None:
        aliases = await self.aliases()
        for session in sessions:
            identifier = aliases.get(session.id)
            if not identifier:
                continue
            session.execution_mode = "worktree"
            session.worktree_id = identifier
            session.worktree_path = session.cwd
            try:
                snapshot = await self.inspect(identifier) if live else await self.record(identifier)
            except WorktreeError:
                session.worktree_state = "orphaned"
                continue
            session.worktree_branch = snapshot.branch
            session.worktree_state = snapshot.state.value

    async def create(self, body: CreateWorktreeRequest) -> WorktreeSnapshot:
        await self.initialize()
        slug = re.sub("[^a-z0-9]+", "-", (body.label or "").lower()).strip("-")[:40] or "task"
        if (
            await self.service.repository_identity(self.workspace)
        ).source_worktree != self.workspace:
            raise WorktreeError(
                "Open the repository root to create a worktree",
                kind=WorktreeFailureKind.NOT_REPOSITORY,
            )
        return await self.service.create(
            WorktreeCreateRequest(
                repository_path=self.workspace,
                kind=WorktreeKind.MANAGED_BRANCH,
                branch=body.branch or f"neuro/{slug}-{uuid.uuid4().hex[:8]}",
                base_revision=body.base_revision or "HEAD",
            )
        )

    @staticmethod
    def project(snapshot: WorktreeSnapshot, aliases: dict[str, str]) -> WorktreeSummarySchema:
        status = snapshot.status
        identifier = snapshot.worktree_id.value
        return WorktreeSummarySchema(
            worktree_id=identifier,
            path=str(snapshot.canonical_path),
            branch=snapshot.branch,
            head_sha=status.head_sha if status else snapshot.base_commit_sha,
            state=snapshot.state.value,
            is_dirty=bool(status and status.dirty),
            changed_files=status.changed_file_count if status else 0,
            session_id=next((key for key, value in aliases.items() if value == identifier), None),
            created_at=snapshot.created_at.isoformat(),
        )

    async def list_current(self) -> WorktreeListResponse:
        try:
            await self.initialize()
            repo = await self.service.repository_identity(self.workspace)
        except WorktreeError as error:
            if error.kind not in {
                WorktreeFailureKind.NOT_REPOSITORY,
                WorktreeFailureKind.NOT_AVAILABLE,
                WorktreeFailureKind.REPOSITORY_MISSING,
                WorktreeFailureKind.INVALID_REVISION,
            }:
                raise
            return WorktreeListResponse(git_available=False, worktrees=[])
        if repo.source_worktree != self.workspace:
            return WorktreeListResponse(git_available=False, worktrees=[])
        aliases = await self.aliases()
        trees = []
        for record in await self.service.list_managed(reconcile=False):
            if self._owned(record) and record.repository.repository_id == repo.repository_id:
                current = await self.service.inspect(record.worktree_id.value)
                if current.state is not WorktreeState.REMOVED:
                    trees.append(self.project(current, aliases))
        return WorktreeListResponse(git_available=True, worktrees=trees)
