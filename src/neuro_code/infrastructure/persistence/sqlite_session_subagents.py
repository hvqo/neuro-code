"""SQLite persistence subagents owner.

This module owns durable parent/child subagent session linkage.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime

from neuro_code.domain.session_tasks import SessionTaskKind, SessionTaskStatus, SubagentLink
from neuro_code.infrastructure.persistence.sqlite_session_connection import (
    _SqliteSessionPersistenceContext,
)
from neuro_code.infrastructure.persistence.sqlite_session_plans import _validated_session_task_id
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import SessionError


class SubagentsMixin(_SqliteSessionPersistenceContext):
    """Mixin owning parent/child subagent link persistence."""

    async def save_subagent_link(self, link: SubagentLink) -> None:
        if not isinstance(link, SubagentLink):
            raise TypeError("subagent link must be a SubagentLink")

        def save() -> None:
            try:
                with closing(self._connect()) as connection, connection:
                    parent = connection.execute(
                        """
                        SELECT kind, status
                        FROM session_tasks
                        WHERE session_id = ? AND task_id = ?
                        """,
                        (link.parent_session_id, link.parent_task_id),
                    ).fetchone()
                    if parent is None:
                        raise SessionError(f"unknown parent subagent task: {link.parent_task_id}")
                    if parent[0] != SessionTaskKind.SUBAGENT.value:
                        raise SessionError("subagent link parent task must have subagent kind")
                    if parent[1] != SessionTaskStatus.RUNNING.value:
                        raise SessionError("subagent link parent task must be running")
                    child = connection.execute(
                        "SELECT 1 FROM sessions WHERE id = ?",
                        (link.child_session_id,),
                    ).fetchone()
                    if child is None:
                        raise SessionError(
                            f"unknown child subagent session: {link.child_session_id}"
                        )
                    connection.execute(
                        """
                        INSERT INTO subagent_links(
                            parent_session_id, parent_task_id, child_session_id, created_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            link.parent_session_id,
                            link.parent_task_id,
                            link.child_session_id,
                            link.created_at.isoformat(),
                        ),
                    )
                    connection.execute(
                        "UPDATE sessions SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (link.parent_session_id,),
                    )
            except sqlite3.IntegrityError as error:
                raise SessionError(
                    f"subagent link already exists for task: {link.parent_task_id}"
                ) from error

        async with self._write_lock:
            await run_blocking(save)

    async def load_subagent_link(
        self,
        parent_session_id: str,
        parent_task_id: str,
    ) -> SubagentLink | None:
        _validated_session_task_id(parent_task_id)

        def load() -> SubagentLink | None:
            with closing(self._connect()) as connection:
                session = connection.execute(
                    "SELECT 1 FROM sessions WHERE id = ?",
                    (parent_session_id,),
                ).fetchone()
                if session is None:
                    raise SessionError(f"unknown session: {parent_session_id}")
                row = connection.execute(
                    """
                    SELECT parent_session_id, parent_task_id, child_session_id, created_at
                    FROM subagent_links
                    WHERE parent_session_id = ? AND parent_task_id = ?
                    """,
                    (parent_session_id, parent_task_id),
                ).fetchone()
            return _subagent_link_from_row(row) if row is not None else None

        return await run_blocking(load)

    async def list_subagent_links(
        self,
        parent_session_id: str,
        *,
        limit: int = 50,
    ) -> list[SubagentLink]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("subagent link limit must be between 1 and 1000")

        def load() -> list[SubagentLink]:
            with closing(self._connect()) as connection:
                session = connection.execute(
                    "SELECT 1 FROM sessions WHERE id = ?",
                    (parent_session_id,),
                ).fetchone()
                if session is None:
                    raise SessionError(f"unknown session: {parent_session_id}")
                rows = connection.execute(
                    """
                    SELECT parent_session_id, parent_task_id, child_session_id, created_at
                    FROM subagent_links
                    WHERE parent_session_id = ?
                    ORDER BY created_at DESC, parent_task_id DESC
                    LIMIT ?
                    """,
                    (parent_session_id, limit),
                ).fetchall()
            return [_subagent_link_from_row(row) for row in rows]

        return await run_blocking(load)


def _subagent_link_from_row(row: Sequence[object]) -> SubagentLink:
    try:
        parent_session_id, parent_task_id, child_session_id, raw_created_at = row
        return SubagentLink(
            str(parent_session_id),
            str(parent_task_id),
            str(child_session_id),
            datetime.fromisoformat(str(raw_created_at)),
        )
    except (TypeError, ValueError) as error:
        raise SessionError("subagent link contains invalid data") from error
