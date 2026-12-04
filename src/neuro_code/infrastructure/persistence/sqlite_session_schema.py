"""SQLite persistence schema owner for the clean baseline v1 schema.

定义干净的基线 v1 SQLite 会话存储模式。
"""

from __future__ import annotations

import sqlite3

from neuro_code.infrastructure.persistence.sqlite_session_constants import SCHEMA_VERSION
from neuro_code.shared.errors import SessionError

_EXPECTED_SESSIONS_V1_COLUMNS = frozenset(
    {
        "id",
        "cwd",
        "provider",
        "model",
        "created_at",
        "updated_at",
        "messages_json",
        "context_affinity",
        "sandbox_profile",
        "title",
        "plan_json",
        "project_id",
        "context_generation",
        "context_generation_start_index",
        "context_generation_pending_turn_id",
        "context_generation_pending_item_boundary",
    }
)


def _ensure_v1_schema(connection: sqlite3.Connection) -> None:
    """Create all baseline v1 tables, indexes, and FTS5 sync triggers."""

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            version INTEGER NOT NULL
        )
        """
    )
    connection.execute(
        "INSERT OR IGNORE INTO schema_meta(singleton, version) VALUES (1, ?)",
        (SCHEMA_VERSION,),
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            cwd TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS session_projects_by_name
        ON session_projects(name)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            cwd TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            messages_json TEXT NOT NULL DEFAULT '[]',
            context_affinity TEXT,
            sandbox_profile TEXT,
            title TEXT NOT NULL DEFAULT '',
            plan_json TEXT NOT NULL DEFAULT '',
            project_id TEXT,
            context_generation INTEGER NOT NULL DEFAULT 0 CHECK (context_generation >= 0),
            context_generation_start_index INTEGER NOT NULL DEFAULT 0
                CHECK (context_generation_start_index >= 0),
            context_generation_pending_turn_id TEXT,
            context_generation_pending_item_boundary INTEGER
                CHECK (context_generation_pending_item_boundary >= 0)
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS sessions_by_project
        ON sessions(project_id, updated_at DESC, id DESC)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS events (
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            kind TEXT NOT NULL,
            created_at TEXT NOT NULL,
            data_json TEXT NOT NULL,
            PRIMARY KEY (session_id, sequence),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    _ensure_search_schema(connection)
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_aliases (
            namespace TEXT NOT NULL,
            external_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (namespace, external_id),
            UNIQUE (namespace, session_id),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_tasks (
            task_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            plan_snapshot_json TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS session_tasks_by_session_started
        ON session_tasks(session_id, started_at DESC, task_id DESC)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_plan_comments (
            comment_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            plan_fingerprint TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS session_plan_comments_by_current_plan
        ON session_plan_comments(session_id, plan_fingerprint, created_at, comment_id)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_execution_records (
            session_id TEXT PRIMARY KEY,
            event_sequence INTEGER NOT NULL CHECK (event_sequence > 0),
            status TEXT NOT NULL,
            reason_code TEXT,
            finalized INTEGER NOT NULL CHECK (finalized IN (0, 1)),
            recoverable INTEGER NOT NULL CHECK (recoverable IN (0, 1)),
            completed_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_background_wake_state (
            session_id TEXT PRIMARY KEY,
            announced_task_ids_json TEXT NOT NULL,
            pending_task_ids_json TEXT NOT NULL,
            wake_count INTEGER NOT NULL CHECK (wake_count >= 0),
            last_wake_at TEXT,
            wake_in_flight INTEGER NOT NULL CHECK (wake_in_flight IN (0, 1)),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS subagent_links (
            parent_session_id TEXT NOT NULL,
            parent_task_id TEXT NOT NULL,
            child_session_id TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            PRIMARY KEY (parent_session_id, parent_task_id),
            FOREIGN KEY (parent_session_id) REFERENCES sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (parent_task_id) REFERENCES session_tasks(task_id) ON DELETE CASCADE,
            FOREIGN KEY (child_session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS subagent_links_by_child
        ON subagent_links(child_session_id)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_compaction_items (
            compaction_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            provider_name TEXT NOT NULL,
            model_name TEXT NOT NULL,
            capacity_tokens INTEGER NOT NULL CHECK (capacity_tokens > 0),
            context_affinity TEXT,
            source_item_count INTEGER NOT NULL CHECK (source_item_count > 0),
            protected_item_count INTEGER NOT NULL CHECK (protected_item_count >= 0),
            recent_item_count INTEGER NOT NULL CHECK (recent_item_count >= 0),
            candidate_start INTEGER NOT NULL CHECK (candidate_start >= 0),
            candidate_end INTEGER NOT NULL CHECK (candidate_end > candidate_start),
            target_tokens INTEGER NOT NULL CHECK (target_tokens > 0),
            summary_tokens INTEGER NOT NULL CHECK (summary_tokens > 0),
            source_fingerprint TEXT NOT NULL,
            summary TEXT NOT NULL,
            summary_redacted INTEGER NOT NULL CHECK (summary_redacted = 1),
            summary_truncated INTEGER NOT NULL CHECK (summary_truncated IN (0, 1)),
            created_at TEXT NOT NULL,
            UNIQUE(session_id, source_fingerprint, candidate_start, candidate_end),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS session_compaction_items_by_session
        ON session_compaction_items(session_id, created_at ASC, compaction_id ASC)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_turn_attempts (
            turn_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            source TEXT NOT NULL,
            task_id TEXT,
            input_json TEXT NOT NULL DEFAULT '',
            input_fingerprint TEXT NOT NULL,
            input_reconstructable INTEGER NOT NULL CHECK (input_reconstructable IN (0, 1)),
            accepted_at TEXT NOT NULL,
            resolution TEXT,
            resolution_at TEXT,
            request_started_count INTEGER NOT NULL DEFAULT 0 CHECK (request_started_count >= 0),
            request_id TEXT,
            step INTEGER,
            provider TEXT,
            model TEXT,
            output_started INTEGER NOT NULL DEFAULT 0 CHECK (output_started IN (0, 1)),
            tool_started_count INTEGER NOT NULL DEFAULT 0 CHECK (tool_started_count >= 0),
            side_effecting_tool_started INTEGER NOT NULL DEFAULT 0
                CHECK (side_effecting_tool_started IN (0, 1)),
            last_tool_id TEXT,
            last_tool_name TEXT,
            last_stage TEXT NOT NULL DEFAULT 'accepted',
            last_stage_at TEXT,
            fact_conflict INTEGER NOT NULL DEFAULT 0 CHECK (fact_conflict IN (0, 1)),
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS session_turn_attempts_by_session_status
        ON session_turn_attempts(session_id, resolution, accepted_at DESC, turn_id DESC)
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS session_working_sets (
            session_id TEXT PRIMARY KEY,
            revision INTEGER NOT NULL CHECK (revision >= 0),
            snapshot_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        )
        """
    )


def _ensure_search_schema(connection: sqlite3.Connection) -> None:
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS session_search_documents (
                session_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS session_search_fts USING fts5(
                title,
                content,
                content = 'session_search_documents',
                content_rowid = 'rowid',
                tokenize = 'unicode61 remove_diacritics 2'
            )
            """
        )
        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS session_search_documents_ai
            AFTER INSERT ON session_search_documents BEGIN
                INSERT INTO session_search_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END
            """
        )
        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS session_search_documents_ad
            AFTER DELETE ON session_search_documents BEGIN
                INSERT INTO session_search_fts(session_search_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
            END
            """
        )
        connection.execute(
            """
            CREATE TRIGGER IF NOT EXISTS session_search_documents_au
            AFTER UPDATE OF title, content ON session_search_documents BEGIN
                INSERT INTO session_search_fts(session_search_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
                INSERT INTO session_search_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END
            """
        )
    except sqlite3.OperationalError as error:
        if "fts5" in str(error).casefold():
            raise SessionError("the installed SQLite build does not support FTS5") from error
        raise


__all__ = ["_EXPECTED_SESSIONS_V1_COLUMNS", "_ensure_v1_schema"]
