"""Focused regression tests for Phase 6 shared primitives and session queries."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from neuro_code.application.sessions.queries import SessionQueryService
from neuro_code.domain.conversation.messages import Message, Role
from neuro_code.infrastructure.persistence.sqlite_session import SqliteSessionStore
from neuro_code.shared.primitives import (
    bounded_utf8_text,
    canonical_json,
    now_utc,
    sha256_hex,
    sha256_json,
)


class SharedPrimitivesTests(unittest.TestCase):
    def test_now_utc_is_timezone_aware(self) -> None:
        stamp = now_utc()
        self.assertIsNotNone(stamp.tzinfo)

    def test_canonical_json_and_sha256_helpers(self) -> None:
        encoded = canonical_json({"b": 1, "a": "中文"})
        self.assertEqual(encoded, '{"a":"\\u4e2d\\u6587","b":1}')
        self.assertEqual(sha256_json({"b": 1, "a": "中文"}), sha256_hex(encoded))
        self.assertEqual(
            canonical_json({"a": "中文"}, ensure_ascii=False),
            '{"a":"中文"}',
        )

    def test_bounded_utf8_text_preserves_multibyte_boundaries(self) -> None:
        text, truncated = bounded_utf8_text("hello", limit=10)
        self.assertEqual((text, truncated), ("hello", False))

        truncated_text, was_truncated = bounded_utf8_text("你好世界", limit=9, suffix="...")
        self.assertTrue(was_truncated)
        self.assertLessEqual(len(truncated_text.encode("utf-8")), 9)
        self.assertTrue(truncated_text.endswith("..."))

        tiny, tiny_truncated = bounded_utf8_text("abcdef", limit=2, suffix="...")
        self.assertTrue(tiny_truncated)
        self.assertEqual(tiny, "ab")


class SessionQueryServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_unified_query_service_reads_persisted_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = SqliteSessionStore(Path(directory) / "sessions.db")
            await store.initialize()
            session_id = await store.create_session(directory, "openai", "gpt-5")
            await store.save_session_items(session_id, (Message(Role.USER, "hello"),))
            queries = SessionQueryService(store)

            loaded_summary = await queries.get_session_summary(session_id)
            loaded_items = await queries.load_session_items(session_id)
            loaded_events = await queries.load_session_events(session_id)
            loaded_execution = await queries.load_execution_record(session_id)
            loaded_executions = await queries.load_execution_records((session_id,))
            loaded_tasks = await queries.list_session_tasks(session_id)
            missing_task = await queries.get_session_task(session_id, "missing")

            self.assertEqual(loaded_summary.id, session_id)
            self.assertEqual(len(loaded_items), 1)
            self.assertEqual(loaded_events, ())
            self.assertIsNone(loaded_execution)
            self.assertEqual(loaded_executions, (None,))
            self.assertEqual(loaded_tasks, ())
            self.assertIsNone(missing_task)


if __name__ == "__main__":
    unittest.main()
