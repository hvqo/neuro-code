"""Focused regression tests for Phase 6 shared primitives, queries, and TUI fixes."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from textual.screen import ModalScreen

from neuro_code.application.sessions.queries import SessionQueryService
from neuro_code.domain.conversation.events import AgentEvent, AgentEventKind
from neuro_code.domain.conversation.messages import ContentPart, Message, Role
from neuro_code.domain.execution import TurnCancellationPolicy
from neuro_code.infrastructure.persistence.sqlite_session import SqliteSessionStore
from neuro_code.interfaces.tui import empty_state_reveal
from neuro_code.interfaces.tui.app import NeuroCodeApp
from neuro_code.interfaces.tui.commands import (
    canonical_slash_command,
    slash_completions,
)
from neuro_code.interfaces.tui.screens import TraceScreen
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


class LazyVortexRevealTests(unittest.TestCase):
    def test_lazy_getattr_and_unknown_attribute(self) -> None:
        self.assertGreater(empty_state_reveal.FRAME_RATE, 0)
        self.assertGreater(empty_state_reveal.TOTAL_DURATION_MS, 0)
        self.assertEqual(empty_state_reveal.VORTEX_FRAMES, empty_state_reveal.vortex_frames())
        self.assertEqual(
            empty_state_reveal.FRAME_DEADLINES,
            empty_state_reveal.frame_deadlines(),
        )
        with self.assertRaises(AttributeError):
            empty_state_reveal.__getattr__("DOES_NOT_EXIST")


class SlashCommandSingleSourceTests(unittest.TestCase):
    def test_aliases_resolve_canonically_and_complete(self) -> None:
        self.assertEqual(canonical_slash_command("show-plan"), "view-plan")
        self.assertEqual(canonical_slash_command("EXIT"), "quit")
        self.assertEqual(canonical_slash_command("autowake"), "auto-wake")
        self.assertEqual(canonical_slash_command("attach"), "attach")
        self.assertEqual(canonical_slash_command("recover"), "recover")
        self.assertIsNone(canonical_slash_command("not-a-command"))
        self.assertEqual(slash_completions("/att")[0].value, "/attach")
        self.assertEqual(slash_completions("/rec")[0].value, "/recover")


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


class _BlockingRewindRunner:
    session_id: str | None = "session-1"
    items: tuple[Message, ...] = ()

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def run(
        self,
        prompt: str,
        *,
        sink=None,
        content_parts: tuple[ContentPart, ...] = (),
        cancellation_policy: TurnCancellationPolicy = TurnCancellationPolicy.RETAIN,
    ):
        del prompt, content_parts, cancellation_policy
        self.started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            if sink is not None:
                await sink(
                    AgentEvent.create(
                        1,
                        AgentEventKind.TURN_FAILED,
                        {"cancelled": True, "pristine_rewound": True},
                    )
                )
            raise


class _GenericModal(ModalScreen[None]):
    pass


class TuiPhase6RegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_ctrl_c_dismisses_trace_screen_and_generic_modal(self) -> None:
        runner = _BlockingRewindRunner()
        app = NeuroCodeApp(
            runner,  # type: ignore[arg-type]
            provider_name="fixture",
            model_name="fixture-model",
            cwd=Path("/workspace"),
        )
        async with app.run_test(size=(110, 35)) as pilot:
            app.push_screen(TraceScreen(app._trace_collector, language=app._language))
            await pilot.pause()
            self.assertIsInstance(app.screen, TraceScreen)
            app.action_cancel_turn()
            await pilot.pause()
            self.assertNotIsInstance(app.screen, ModalScreen)

            app.push_screen(_GenericModal())
            await pilot.pause()
            self.assertIsInstance(app.screen, _GenericModal)
            app.action_cancel_turn()
            await pilot.pause()
            self.assertNotIsInstance(app.screen, ModalScreen)

    async def test_pristine_rewind_with_attachment_removes_user_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            attached = workspace / "note.txt"
            attached.write_text("hello attachment", encoding="utf-8")
            runner = _BlockingRewindRunner()
            app = NeuroCodeApp(
                runner,  # type: ignore[arg-type]
                provider_name="fixture",
                model_name="fixture-model",
                cwd=workspace,
            )
            async with app.run_test(size=(110, 35)) as pilot:
                added = await app._add_attachments([str(attached)])
                self.assertTrue(added)
                app._submit_prompt("inspect attached note")
                await asyncio.wait_for(runner.started.wait(), timeout=10.0)
                user_entries = [entry for entry in app.entries if entry.category == "user"]
                self.assertEqual(len(user_entries), 1)
                self.assertIn("note.txt", user_entries[0].text)

                app.action_cancel_turn()
                for _ in range(30):
                    await pilot.pause(0.01)
                    if app._turn_worker is None or not app._turn_worker.is_running:
                        break
                # Original user entry with attachment marker must be removed
                # instead of leaving a duplicate entry behind when restored.
                self.assertEqual(
                    [entry for entry in app.entries if entry.category == "user"],
                    [],
                )
                self.assertEqual(app._pending_attachment_paths, (str(attached),))

    def test_settings_screen_caches_entries_during_search(self) -> None:
        from neuro_code.interfaces.tui.screens.settings import SettingsScreen
        from neuro_code.shared.ui_language import UiLanguage

        screen = SettingsScreen(
            UiLanguage.ENGLISH,
            language=UiLanguage.ENGLISH,
            provider_settings_available=True,
        )
        with patch.object(
            screen,
            "_search_status_summary",
            wraps=screen._search_status_summary,
        ) as summary_mock:
            first = screen._entries()
            second = screen._entries()
            self.assertIs(first, second)
            self.assertEqual(summary_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
