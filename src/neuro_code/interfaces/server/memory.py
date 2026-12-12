"""Project-scoped desktop edits share the extraction and project deletion lock."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from neuro_code.application.ports.project_memory import (
    ProjectMemoryLifecycleCoordinator,
    ProjectMemoryStore,
)
from neuro_code.application.sessions.library import SessionLibraryStore
from neuro_code.domain.memory.project import ProjectMemory, ProjectMemoryMetadata, ProjectMemoryType
from neuro_code.interfaces.server.schemas import (
    CreateMemoryRequest,
    MemoryDetailResponse,
    MemoryListResponse,
    MemoryProjectSchema,
    MemorySummarySchema,
    UpdateMemoryRequest,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import SessionError


def _summary(meta: ProjectMemoryMetadata) -> MemorySummarySchema:
    return MemorySummarySchema(
        id=meta.memory_id,
        name=meta.name,
        type=meta.type.value,
        description=meta.description,
        created_at=meta.created_at.isoformat(),
        updated_at=meta.updated_at.isoformat(),
    )


class DesktopMemory:
    def __init__(
        self,
        root: Path,
        library: SessionLibraryStore,
        store: ProjectMemoryStore,
        lifecycle: ProjectMemoryLifecycleCoordinator,
    ):
        self.root = root
        self.library = library
        self.store = store
        self.lifecycle = lifecycle
        self._creation_lock = asyncio.Lock()

    async def _projects(self) -> list[MemoryProjectSchema]:
        return [
            MemoryProjectSchema(id=item.id, name=item.name)
            for item in await self.library.list_projects()
            if Path(item.cwd) == self.root
        ]

    async def list(self, selected: str | None) -> MemoryListResponse:
        projects = await self._projects()
        if not selected and projects:
            selected = projects[0].id
        result = MemoryListResponse(projects=projects, project_id=selected, memories=[], index="")
        if selected is not None:
            async with self.lifecycle.project_lock(selected):
                await self._require_project(selected)
                snapshot = await run_blocking(self.store.load_snapshot, selected)
                result.memories = [_summary(m) for m in snapshot.memories]
                result.index = await run_blocking(self.store.load_index, selected)
        return result

    async def _require_project(self, selected: str) -> None:
        if not any(p.id == selected for p in await self._projects()):
            raise SessionError("Workspace project not found")

    async def _select(self, selected: str | None, *, create: bool) -> str:
        if selected is not None:
            return selected
        async with self._creation_lock:
            projects = await self._projects()
            if len(projects) > 1:
                raise ValueError("Select a workspace project")
            if projects:
                return projects[0].id
            if not create:
                raise SessionError("Workspace project not found")
            project = await self.library.create_project(
                self.root.name or "Workspace", str(self.root)
            )
            return project.id

    async def entry(
        self,
        selected: str | None,
        mid: str | None,
        body: CreateMemoryRequest | UpdateMemoryRequest | None,
    ) -> MemoryDetailResponse:
        now = datetime.now(UTC)
        if isinstance(body, CreateMemoryRequest):
            memory = ProjectMemory(
                ProjectMemoryMetadata(
                    memory_id="mem-" + uuid4().hex,
                    name=body.name,
                    description=body.description,
                    type=ProjectMemoryType(body.type),
                    created_at=now,
                    updated_at=now,
                    origin_session_id="desktop",
                ),
                body.content,
            )
        pid = await self._select(selected, create=isinstance(body, CreateMemoryRequest))
        async with self.lifecycle.project_lock(pid):
            await self._require_project(pid)
            if not isinstance(body, CreateMemoryRequest):
                assert mid is not None
                memory = await run_blocking(self._read, pid, mid)
                if body:
                    fields = body.model_dump(exclude_none=True, exclude={"content"})
                    if body.type:
                        fields["type"] = ProjectMemoryType(body.type)
                    memory = ProjectMemory(
                        replace(
                            memory.metadata, **fields, updated_at=now, updated_session_id="desktop"
                        ),
                        body.content if body.content is not None else memory.content,
                    )
            if body:
                await run_blocking(self.store.upsert_memory, pid, memory)
            return MemoryDetailResponse(
                **_summary(memory.metadata).model_dump(),
                content=memory.content,
                origin_session_id=memory.metadata.origin_session_id,
                updated_session_id=memory.metadata.updated_session_id,
            )

    def _read(self, pid: str, mid: str) -> ProjectMemory:
        if not any(m.memory_id == mid for m in self.store.load_snapshot(pid).memories):
            raise SessionError("Memory not found")
        return self.store.read_memory(pid, mid)

    async def delete(self, selected: str | None, mid: str | None) -> None:
        pid = await self._select(selected, create=False)
        async with self.lifecycle.project_lock(pid):
            await self._require_project(pid)
            if mid is not None:
                if not await run_blocking(self.store.delete_memory, pid, mid):
                    raise SessionError("Memory not found")
            else:
                # Retain extraction cursors so past turns are not re-imported.
                snapshot = await run_blocking(self.store.load_snapshot, pid)
                for item in snapshot.memories:
                    await run_blocking(self.store.delete_memory, pid, item.memory_id)
