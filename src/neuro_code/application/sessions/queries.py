"""Unified read-only session query facade over a single ``SessionStore``.

聚合只读会话查询能力,避免会话控制器与调用方重复按次实例化多个单方法查询服务.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.sessions.event_queries import (
    LoadSessionEventsRequest,
    SessionEventQueryService,
)
from neuro_code.application.sessions.execution_queries import (
    LoadExecutionRecordRequest,
    LoadExecutionRecordsRequest,
    SessionExecutionQueryService,
)
from neuro_code.application.sessions.item_queries import (
    LoadSessionItemsRequest,
    SessionItemQueryService,
)
from neuro_code.application.sessions.summary import (
    GetSessionSummaryRequest,
    SessionSummaryQueryService,
)
from neuro_code.application.sessions.task_queries import (
    GetSessionTaskRequest,
    ListSessionTasksRequest,
    SessionTaskQueryService,
)
from neuro_code.domain.conversation.messages import SessionItem
from neuro_code.domain.execution import SessionExecutionRecord
from neuro_code.domain.session_tasks import SessionTask
from neuro_code.domain.sessions import SessionSummary


class SessionQueryService:
    """Reusable read-only query bundle backed by one ``SessionStore``."""

    __slots__ = (
        "_events",
        "_execution",
        "_items",
        "_summary",
        "_tasks",
    )

    def __init__(
        self,
        store: SessionStore,
        *,
        redaction_values: Sequence[str] = (),
    ) -> None:
        self._summary = SessionSummaryQueryService(store)
        self._items = SessionItemQueryService(store, redaction_values=redaction_values)
        self._events = SessionEventQueryService(store)
        self._execution = SessionExecutionQueryService(store)
        self._tasks = SessionTaskQueryService(store)

    async def get_session_summary(self, session_id: str) -> SessionSummary:
        return await self._summary.get_session_summary(GetSessionSummaryRequest(session_id))

    async def load_session_items(self, session_id: str) -> tuple[SessionItem, ...]:
        return await self._items.load_session_items(LoadSessionItemsRequest(session_id))

    async def load_session_events(self, session_id: str) -> tuple[Mapping[str, Any], ...]:
        return await self._events.load_session_events(LoadSessionEventsRequest(session_id))

    async def load_execution_record(self, session_id: str) -> SessionExecutionRecord | None:
        return await self._execution.load_execution_record(LoadExecutionRecordRequest(session_id))

    async def load_execution_records(
        self,
        session_ids: tuple[str, ...],
    ) -> tuple[SessionExecutionRecord | None, ...]:
        return await self._execution.load_execution_records(
            LoadExecutionRecordsRequest(session_ids)
        )

    async def list_session_tasks(
        self,
        session_id: str,
        *,
        limit: int = 50,
    ) -> tuple[SessionTask, ...]:
        return await self._tasks.list_session_tasks(
            ListSessionTasksRequest(session_id, limit=limit)
        )

    async def get_session_task(
        self,
        session_id: str,
        task_id: str,
    ) -> SessionTask | None:
        return await self._tasks.get_session_task(GetSessionTaskRequest(session_id, task_id))


__all__ = ["SessionQueryService"]
