"""Focused unit tests for TUI CommandControllerMixin branches."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from textual.screen import ModalScreen

from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionCommandResult,
    ContextCompactionCommandStatus,
)
from neuro_code.application.ports.runtime_capabilities import (
    RuntimeWebCapabilityInspection,
    WebSearchAvailability,
    WebSearchUnavailableReason,
)
from neuro_code.application.ports.web_fetch import WebFetchExecutionPath
from neuro_code.application.ports.web_search import WebSearchExecutionPath
from neuro_code.application.trace.collector import TraceCollector
from neuro_code.domain.background_tasks.models import BackgroundTaskWakePolicy
from neuro_code.domain.conversation.interaction_mode import InteractionMode
from neuro_code.domain.conversation.messages import ContentPart, Message, Role
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.execution import (
    AgentExecutionOutcome,
    AgentExecutionStatus,
    SupervisorReasonCode,
    TurnInput,
    TurnRecoveryAttempt,
    TurnRecoveryStage,
    TurnSource,
)
from neuro_code.domain.session_tasks import SessionTaskStatus
from neuro_code.domain.workspace_undo import (
    WorkspaceUndoReason,
    WorkspaceUndoResult,
    WorkspaceUndoState,
)
from neuro_code.interfaces.tui.commands import SlashCompletion, slash_completions
from neuro_code.interfaces.tui.controllers.commands import CommandControllerMixin
from neuro_code.interfaces.tui.screens import (
    BackgroundWakeSettingsScreen,
    PermissionApprovalScreen,
    ProviderSelectionScreen,
    ReasoningEffortScreen,
    SessionSelectionScreen,
    TraceScreen,
    TranscriptCopyScreen,
)
from neuro_code.interfaces.tui.state import ToolActivityGroupState, TranscriptEntry
from neuro_code.interfaces.tui.tool_activity import ToolDisclosureLevel, ToolInspectorScreen
from neuro_code.shared.ui_language import UiLanguage


class _FakeWorker:
    def __init__(self, *, running: bool = True) -> None:
        self.is_running = running
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _FakeScreen:
    def __init__(self) -> None:
        self.focus_next_calls = 0

    def focus_next(self) -> None:
        self.focus_next_calls += 1


class _FakePrompt:
    def __init__(
        self,
        *,
        value: str = "",
        has_focus: bool = True,
        selected_text: str = "",
    ) -> None:
        self.value = value
        self.has_focus = has_focus
        self.selected_text = selected_text
        self.cursor_position = len(value)
        self.keyboard_help_key = "keyboard.status.standard"
        self.copied = False

    def action_copy(self) -> None:
        self.copied = True


@dataclass
class _FakeRecoveryInspection:
    attempt: TurnRecoveryAttempt


class _FakeRecoveryOwner:
    def __init__(
        self,
        *,
        inspections: tuple[_FakeRecoveryInspection, ...] = (),
        inspect_error: Exception | None = None,
        abandon_error: Exception | None = None,
    ) -> None:
        self._inspections = inspections
        self._inspect_error = inspect_error
        self._abandon_error = abandon_error
        self.abandoned: list[str] = []
        self.retried: list[str] = []

    async def inspect_recovery(self) -> tuple[_FakeRecoveryInspection, ...]:
        if self._inspect_error is not None:
            raise self._inspect_error
        return self._inspections

    async def abandon_recovery(self, turn_id: str) -> Any:
        if self._abandon_error is not None:
            raise self._abandon_error
        self.abandoned.append(turn_id)
        return SimpleNamespace(attempt=SimpleNamespace(turn_id=turn_id))

    async def retry_recovery(self, turn_id: str, *, sink: Any = None) -> Any:
        self.retried.append(turn_id)
        return SimpleNamespace(response="retried")


class _FakeSubagentService:
    def __init__(
        self,
        *,
        projection: Any = None,
        error: BaseException | None = None,
    ) -> None:
        self._projection = projection
        self._error = error

    async def run_subagent(self, request: Any, *, parent_capabilities: Any) -> Any:
        _ = (request, parent_capabilities)
        if self._error is not None:
            raise self._error
        return self._projection


class _CommandHarness(CommandControllerMixin):
    def __init__(self) -> None:
        self._language = UiLanguage.ENGLISH
        self._provider_controller: Any = None
        self._provider_name = "primary"
        self._model_name = "fixture-model"
        self._cwd = "/workspace"
        self._interaction_mode = InteractionMode.NORMAL
        self._trace_collector = TraceCollector()
        self._turn_worker: Any = None
        self._assistant_parts: list[str] = []
        self._first_token_seen = False
        self._turn_completion: Any = None
        self._terminal_execution_status: Any = None
        self._terminal_execution_recoverable = False
        self._terminal_execution_reason: Any = None
        self._terminal_budget_usage: Any = None
        self._finalizing = False
        self._pending_assistant: Any = None
        self._pending_interaction_request_id: str | None = None
        self._user_interaction: Any = None
        self._context_used_tokens = 0
        self._context_usage_estimated = False
        self._read_only_subagent_service: Any = None
        self._subagent_parent_capability_provider: Any = None
        self._background_task_wake_policy = BackgroundTaskWakePolicy.DISABLED
        self._background_task_wake_policy_override: BackgroundTaskWakePolicy | None = None
        self._entries: list[TranscriptEntry] = []
        self._entry_widgets: list[Any] = []
        self._tool_feedback_by_call: dict[str, Any] = {}
        self._tool_feedback_by_entry: dict[int, Any] = {}
        self._tool_activity_groups: list[ToolActivityGroupState] = []
        self._tool_activity_group_by_entry: dict[int, ToolActivityGroupState] = {}
        self._active_tool_activity_group: ToolActivityGroupState | None = None
        self._plan_entry_index: int | None = None
        self._plan_comments: tuple[Any, ...] = ()
        self._queued_interjections: list[Any] = []

        self.screen: Any = _FakeScreen()
        self.prompt = _FakePrompt()
        self.ui_entries: list[tuple[str, str, dict[str, Any]]] = []
        self.raw_entries: list[tuple[str, str]] = []
        self.pushed_screens: list[Any] = []
        self.calls: list[tuple[str, Any]] = []
        self.recovery_owner: Any = None
        self.completions: list[SlashCompletion] = []
        self.scheduled_coros: list[Awaitable[Any]] = []
        self._runner: Any = SimpleNamespace(
            session_id="sess-1",
            items=(Message(Role.USER, "hello"),),
            compact_now=self._default_compact_now,
            undo_workspace=self._default_undo_workspace,
        )
        self.compact_outcome: Any = ContextCompactionCommandResult(
            status=ContextCompactionCommandStatus.COMPLETED,
            triggered=True,
            compaction_id="cmp-1",
            source_item_count=2,
            candidate_item_count=1,
            summary_tokens=20,
            summary_truncated=False,
        )
        self.compact_error: BaseException | None = None
        self.undo_outcome: WorkspaceUndoResult = WorkspaceUndoResult(
            state=WorkspaceUndoState.ROLLED_BACK,
            restored=True,
        )
        self.undo_error: BaseException | None = None

    async def _default_compact_now(self) -> ContextCompactionCommandResult:
        if self.compact_error is not None:
            raise self.compact_error
        return cast(ContextCompactionCommandResult, self.compact_outcome)

    async def _default_undo_workspace(self) -> WorkspaceUndoResult:
        if self.undo_error is not None:
            raise self.undo_error
        return self.undo_outcome

    def _main_screen_query_one(self, selector: str, expect_type: Any = None) -> Any:
        _ = expect_type
        if selector == "#prompt":
            return self.prompt
        return SimpleNamespace(
            remove_children=lambda widgets: self.calls.append(("clear", widgets))
        )

    def _slash_completions(self, raw: str) -> tuple[SlashCompletion, ...]:
        _ = raw
        return tuple(self.completions)

    def _write_ui_entry(self, category: str, key: str, **kwargs: Any) -> None:
        self.ui_entries.append((category, key, kwargs))

    def _write_entry(self, category: str, text: str) -> None:
        self.raw_entries.append((category, text))

    def _safe_tool_text(self, text: str) -> str:
        return text

    def push_screen(self, screen: Any, *args: Any, **kwargs: Any) -> Any:
        _ = (args, kwargs)
        self.pushed_screens.append(screen)
        return None

    def exit(self, *args: Any, **kwargs: Any) -> None:
        _ = (args, kwargs)
        self.calls.append(("exit", None))

    def run_worker(self, coro: Any, **kwargs: Any) -> Any:
        self.scheduled_coros.append(coro)
        self.calls.append(("run_worker", kwargs.get("name")))
        return _FakeWorker(running=True)

    def _session_selection_owner(self) -> Any:
        return self.recovery_owner

    def _begin_pending_assistant(self) -> None:
        self.calls.append(("begin_pending_assistant", None))

    def _refresh_runtime_bar(self) -> None:
        self.calls.append(("refresh_runtime_bar", None))

    def _refresh_tool_activity_group(self, group: ToolActivityGroupState) -> None:
        self.calls.append(("refresh_tool_activity_group", group.disclosure))

    def _tool_activity_text(self, group: ToolActivityGroupState) -> str:
        return f"GROUP:{group.entry_index}"

    async def _apply_interaction_mode(self, mode: InteractionMode) -> None:
        self._interaction_mode = mode
        self.calls.append(("mode", mode))

    async def _select_reasoning_effort(self, effort: ReasoningEffort | None) -> None:
        self.calls.append(("effort", effort))

    async def _select_provider(self, query: str | None) -> None:
        self.calls.append(("provider", query))

    async def _open_session_library(self, *, query: str | None = None) -> None:
        self.calls.append(("sessions", query))

    async def _select_session(self, query: str | None) -> None:
        self.calls.append(("resume", query))

    async def _add_attachments(self, paths: list[str]) -> None:
        self.calls.append(("attach", paths))

    async def _show_plan(self) -> None:
        self.calls.append(("show_plan", None))

    async def _add_plan_comment(self, arguments: str) -> None:
        self.calls.append(("comment_plan", arguments))

    async def _execute_plan(self) -> None:
        self.calls.append(("execute_plan", None))

    async def _schedule_plan(self) -> None:
        self.calls.append(("schedule_plan", None))

    async def _rename_session(self, arguments: str) -> None:
        self.calls.append(("rename", arguments))

    async def _show_tasks(self) -> None:
        self.calls.append(("tasks", None))

    async def _show_subagent_relationships(self) -> None:
        self.calls.append(("subagents", None))

    async def _run_subagent_relationship_action(self, arguments: str) -> None:
        self.calls.append(("subagents_action", arguments))

    async def _show_session_task(self, task_id: str) -> None:
        self.calls.append(("view_task", task_id))

    async def _run_queued_task(self, task_id: str) -> None:
        self.calls.append(("run_task", task_id))

    async def action_open_settings(self) -> None:
        self.calls.append(("settings", None))

    async def _poll_background_tasks(self) -> None:
        self.calls.append(("poll_bg", None))

    async def _run_agent_turn(self, action: Callable[[], Awaitable[Any]]) -> None:
        await action()

    async def _handle_event(self, event: Any) -> None:
        _ = event

    def _submit_prompt(self, text: str) -> None:
        self.calls.append(("submit", text))

    def _reasoning_effort_summary(self) -> str:
        return "medium"

    def _context_usage_summary(self) -> str:
        return "10 / 1000"

    def _interaction_mode_summary(self) -> str:
        return self._interaction_mode.value


class TuiCommandControllerTests(unittest.IsolatedAsyncioTestCase):
    def test_runtime_web_status_formats_profile_model_fallback_and_reasons(self) -> None:
        harness = _CommandHarness()
        search_txt, fetch_txt = harness._runtime_web_status()
        self.assertTrue(search_txt)
        self.assertTrue(fetch_txt)

        harness._provider_controller = SimpleNamespace(
            selected_profile="primary",
            runtime_web_capabilities=RuntimeWebCapabilityInspection(
                search_availability=WebSearchAvailability.AVAILABLE,
                search_path=WebSearchExecutionPath.SIDECAR_HOSTED,
                search_profile="search-prof",
                search_model="gpt-5-mini",
                search_fallback="duckduckgo",
                fetch_path=WebFetchExecutionPath.LOCAL,
            ),
        )
        search_txt, _fetch_txt = harness._runtime_web_status()
        self.assertIn("search-prof/gpt-5-mini", search_txt)
        self.assertIn("duckduckgo", search_txt)

        harness._provider_controller = SimpleNamespace(
            selected_profile="primary",
            runtime_web_capabilities=RuntimeWebCapabilityInspection(
                search_availability=WebSearchAvailability.UNAVAILABLE,
                search_path=WebSearchExecutionPath.UNAVAILABLE,
                search_reason=WebSearchUnavailableReason.NO_COMPATIBLE_PROVIDER,
                fetch_path=WebFetchExecutionPath.UNAVAILABLE,
            ),
        )
        unavail_txt, _ = harness._runtime_web_status()
        self.assertTrue(unavail_txt)

    def test_complete_slash_command_focus_and_edge_branches(self) -> None:
        harness = _CommandHarness()
        # Prompt unfocused -> focus_next
        harness.prompt = _FakePrompt(value="/he", has_focus=False)
        harness.action_complete_slash_command()
        self.assertEqual(harness.screen.focus_next_calls, 1)

        # Not a slash prefix -> focus_next
        harness.prompt = _FakePrompt(value="hello", has_focus=True)
        harness.action_complete_slash_command()
        self.assertEqual(harness.screen.focus_next_calls, 2)

        # No completions -> no-op
        harness.prompt = _FakePrompt(value="/zzz", has_focus=True)
        harness.completions = []
        harness.action_complete_slash_command()
        self.assertEqual(harness.prompt.value, "/zzz")

        # Already completed -> no-op
        harness.prompt = _FakePrompt(value="/help", has_focus=True)
        harness.completions = [SlashCompletion("/help", "Help")]
        harness.action_complete_slash_command()
        self.assertEqual(harness.prompt.value, "/help")

        # Completes and moves cursor
        harness.prompt = _FakePrompt(value="/he", has_focus=True)
        harness.action_complete_slash_command()
        self.assertEqual(harness.prompt.value, "/help")
        self.assertEqual(harness.prompt.cursor_position, 5)

    async def test_dispatch_slash_commands_cover_trace_mode_effort_validation_and_unknown(
        self,
    ) -> None:
        harness = _CommandHarness()
        # /trace variants
        await harness._dispatch_slash_command("/trace")
        self.assertIsInstance(harness.pushed_screens[-1], TraceScreen)

        await harness._dispatch_slash_command("/trace export")
        self.assertIsInstance(harness.pushed_screens[-1], TranscriptCopyScreen)

        await harness._dispatch_slash_command("/trace export jsonl")
        self.assertIsInstance(harness.pushed_screens[-1], TranscriptCopyScreen)

        await harness._dispatch_slash_command("/trace export xml")
        self.assertEqual(harness.ui_entries[-1][1], "trace.usage")

        await harness._dispatch_slash_command("/trace bogus extra words")
        self.assertEqual(harness.ui_entries[-1][1], "trace.usage")

        harness._trace_collector = cast(
            TraceCollector,
            SimpleNamespace(
                export_json=lambda *, jsonl=False: (_ for _ in ()).throw(ValueError("big"))
            ),
        )
        await harness._dispatch_slash_command("/trace export")
        self.assertEqual(harness.ui_entries[-1][1], "trace.export_too_large")

        # Unexpected argument rejections
        for raw in (
            "/view-plan extra",
            "/execute-plan extra",
            "/schedule-plan extra",
            "/undo extra",
            "/settings extra",
            "/help extra",
        ):
            await harness._dispatch_slash_command(raw)
            self.assertEqual(harness.ui_entries[-1][1], "command.arguments")

        # /mode empty + invalid + valid
        await harness._dispatch_slash_command("/mode")
        self.assertEqual(harness.ui_entries[-1][1], "mode.current")
        await harness._dispatch_slash_command("/mode nonexistent")
        self.assertEqual(harness.ui_entries[-1][1], "mode.invalid")
        await harness._dispatch_slash_command("/mode plan")
        self.assertEqual(harness._interaction_mode, InteractionMode.PLAN)

        # /effort empty + invalid
        await harness._dispatch_slash_command("/effort")
        self.assertEqual(harness.calls[-1], ("effort", None))
        await harness._dispatch_slash_command("/effort bogus")
        self.assertEqual(harness.ui_entries[-1][1], "effort.invalid")

        # /attach empty, /run-task invalid, /unknown
        await harness._dispatch_slash_command("/attach")
        self.assertEqual(harness.ui_entries[-1][1], "attachment.usage")
        await harness._dispatch_slash_command("/run-task")
        self.assertEqual(harness.ui_entries[-1][1], "tasks.run.usage")
        await harness._dispatch_slash_command("/run-task a b")
        self.assertEqual(harness.ui_entries[-1][1], "tasks.run.usage")
        await harness._dispatch_slash_command("/nonexistent")
        self.assertEqual(harness.ui_entries[-1][1], "command.unknown")

    async def test_recovery_commands_and_announcements(self) -> None:
        harness = _CommandHarness()
        # Bad usage
        await harness._dispatch_slash_command("/recover inspect extra")
        self.assertEqual(harness.ui_entries[-1][1], "recovery.usage")
        await harness._dispatch_slash_command("/recover bogus id1")
        self.assertEqual(harness.ui_entries[-1][1], "recovery.usage")
        # Unavailable owner
        await harness._dispatch_slash_command("/recover abandon turn-1")
        self.assertEqual(harness.ui_entries[-1][1], "recovery.unavailable")
        await harness._announce_recovery_state(verbose=True)

        # Owner with empty list
        harness.recovery_owner = _FakeRecoveryOwner()
        await harness._dispatch_slash_command("/recover")
        self.assertEqual(harness.ui_entries[-1][1], "recovery.none")

        # Owner throwing error during inspect is safely ignored
        harness.recovery_owner = _FakeRecoveryOwner(inspect_error=RuntimeError("boom"))
        await harness._announce_recovery_state(verbose=True)

        # Owner with safe-retryable (reconstructable & non-reconstructable) and indeterminate
        now = datetime.now(UTC)
        safe_retry = TurnRecoveryAttempt.create(
            turn_id="t-safe",
            session_id="sess-1",
            input=TurnInput("hello", (ContentPart.from_text("hello"),)),
            accepted_at=now,
        )
        plan_input = TurnInput(
            "run plan",
            (ContentPart.from_text("run plan"),),
            plan_execution_requested=True,
        )
        safe_no_retry = TurnRecoveryAttempt.create(
            turn_id="t-noretry",
            session_id="sess-1",
            input=plan_input,
            accepted_at=now,
            task_id="task-1",
        )
        indet_input = TurnInput("hi", (ContentPart.from_text("hi"),))
        indet = TurnRecoveryAttempt(
            turn_id="t-indet",
            session_id="sess-1",
            source=TurnSource.USER,
            task_id=None,
            input_fingerprint=indet_input.fingerprint,
            input=indet_input,
            input_reconstructable=True,
            accepted_at=now,
            tool_started_count=1,
            side_effecting_tool_started=True,
            last_stage=TurnRecoveryStage.TOOL_STARTED,
        )
        owner = _FakeRecoveryOwner(
            inspections=(
                _FakeRecoveryInspection(safe_retry),
                _FakeRecoveryInspection(safe_no_retry),
                _FakeRecoveryInspection(indet),
            )
        )
        harness.recovery_owner = owner
        await harness._announce_recovery_state(verbose=True)
        self.assertEqual(
            [key for _, key, _ in harness.ui_entries[-3:]],
            ["recovery.item", "recovery.item", "recovery.item"],
        )
        await harness._announce_recovery_state(verbose=False)
        self.assertEqual(
            [key for _, key, _ in harness.ui_entries[-3:]],
            [
                "session.recovery.safe",
                "session.recovery.retry_unavailable",
                "session.recovery.indeterminate",
            ],
        )

        # Running turn blocks abandon/retry
        harness._turn_worker = _FakeWorker(running=True)
        await harness._dispatch_slash_command("/recover abandon t-safe")
        self.assertEqual(harness.ui_entries[-1][1], "turn.running")
        harness._turn_worker = None

        # Abandon success and failure
        await harness._dispatch_slash_command("/recover abandon t-safe")
        self.assertEqual(harness.ui_entries[-1][1], "session.recovery.abandoned")
        harness.recovery_owner = _FakeRecoveryOwner(abandon_error=RuntimeError("nope"))
        await harness._dispatch_slash_command("/recover abandon t-safe")
        self.assertIn("RuntimeError: nope", harness.raw_entries[-1][1])

        # Retry schedules worker and executes coroutine
        harness.recovery_owner = owner
        await harness._dispatch_slash_command("/recover retry t-safe")
        self.assertEqual(harness.calls[-1], ("run_worker", "agent-recovery-retry"))
        await harness.scheduled_coros[-1]
        self.assertEqual(owner.retried, ["t-safe"])

    async def test_compaction_undo_subagent_and_background_wake_paths(self) -> None:
        harness = _CommandHarness()
        # Compaction: running turn, success, CancelledError
        harness._turn_worker = _FakeWorker(running=True)
        await harness._run_context_compaction()
        self.assertEqual(harness.ui_entries[-1][1], "turn.running")
        harness._turn_worker = None

        await harness._run_context_compaction()
        self.assertEqual(harness.ui_entries[-1][1], "context.compaction_result")
        self.assertTrue(harness._context_usage_estimated)

        # Completed compaction uses runner's active compacted estimate when available
        harness._runner.active_context_tokens_estimate = 42
        await harness._run_context_compaction()
        self.assertEqual(harness._context_used_tokens, 42)
        self.assertTrue(harness._context_usage_estimated)
        self.assertEqual(harness.ui_entries[-1][1], "context.compaction_result")

        # Not-needed compaction shows dedicated notice without clobbering reported usage
        harness._context_used_tokens = 1_234
        harness._context_usage_estimated = False
        harness.compact_outcome = ContextCompactionCommandResult(
            status=ContextCompactionCommandStatus.NOT_NEEDED,
            triggered=False,
        )
        await harness._run_context_compaction()
        self.assertEqual(harness._context_used_tokens, 1_234)
        self.assertFalse(harness._context_usage_estimated)
        self.assertEqual(harness.ui_entries[-1][1], "context.compaction_not_needed")

        # Controlled timeout compaction shows timeout notice
        harness.compact_outcome = ContextCompactionCommandResult(
            status=ContextCompactionCommandStatus.BUDGET_LIMITED,
            triggered=False,
            outcome=AgentExecutionOutcome(
                status=AgentExecutionStatus.BUDGET_LIMITED,
                reason_code=SupervisorReasonCode.WALL_TIME_BUDGET,
                finalized=False,
                recoverable=True,
            ),
        )
        await harness._run_context_compaction()
        self.assertEqual(harness.ui_entries[-1][1], "context.compaction_budget_limited")

        harness.compact_error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await harness._run_context_compaction()
        harness.compact_error = None

        # Undo: running turn, LIVE_MUTATOR, NO_CHECKPOINT, HEAD_CHANGED, error, CancelledError
        harness._turn_worker = _FakeWorker(running=True)
        await harness._undo_workspace()
        self.assertEqual(harness.ui_entries[-1][1], "turn.running")
        harness._turn_worker = None

        for reason, expected_key in (
            (WorkspaceUndoReason.LIVE_MUTATOR, "workspace_undo.live"),
            (WorkspaceUndoReason.NO_CHECKPOINT, "workspace_undo.none"),
            (WorkspaceUndoReason.HEAD_CHANGED, "workspace_undo.unavailable"),
        ):
            harness.undo_outcome = WorkspaceUndoResult(
                state=WorkspaceUndoState.UNAVAILABLE,
                reason=reason,
            )
            await harness._undo_workspace()
            self.assertEqual(harness.ui_entries[-1][1], expected_key)

        harness.undo_error = RuntimeError("git boom")
        await harness._undo_workspace()
        self.assertIn("RuntimeError: git boom", harness.raw_entries[-1][1])
        harness.undo_error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await harness._undo_workspace()
        harness.undo_error = None

        # Read-only subagent guards & task error/cancel/non-completed/truncated paths
        await harness._run_read_only_subagent("   ")
        self.assertEqual(harness.ui_entries[-1][1], "subagent.usage")

        await harness._run_read_only_subagent("inspect")
        self.assertEqual(harness.ui_entries[-1][1], "subagent.unavailable")

        harness._read_only_subagent_service = _FakeSubagentService()
        harness._runner.session_id = None
        await harness._run_read_only_subagent("inspect")
        self.assertEqual(harness.ui_entries[-1][1], "subagent.session_required")
        harness._runner.session_id = "sess-1"

        harness._turn_worker = _FakeWorker(running=True)
        await harness._run_read_only_subagent("inspect")
        self.assertEqual(harness.ui_entries[-1][1], "turn.running")
        harness._turn_worker = None

        # Task when service is None returns cleanly
        harness._read_only_subagent_service = None
        await harness._run_read_only_subagent_task("sess-1", "inspect")

        # Missing capability provider -> failed
        harness._read_only_subagent_service = _FakeSubagentService()
        harness._subagent_parent_capability_provider = None
        await harness._run_read_only_subagent_task("sess-1", "inspect")
        self.assertEqual(harness.ui_entries[-1][1], "subagent.failed")

        # CancelledError -> cancelled + reraised
        harness._subagent_parent_capability_provider = lambda: object()
        harness._read_only_subagent_service = _FakeSubagentService(error=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await harness._run_read_only_subagent_task("sess-1", "inspect")
        self.assertEqual(harness.ui_entries[-1][1], "subagent.cancelled")

        # Non-completed + truncated projection
        harness._read_only_subagent_service = _FakeSubagentService(
            projection=SimpleNamespace(
                status=SessionTaskStatus.FAILED,
                steps=2,
                task_id="task-1",
                child_session_id="child-1",
                truncated=True,
                response="partial result",
            )
        )
        await harness._run_read_only_subagent_task("sess-1", "inspect")
        self.assertEqual(
            [key for _, key, _ in harness.ui_entries[-2:]],
            ["subagent.finished", "subagent.truncated"],
        )
        self.assertEqual(harness.raw_entries[-1], ("assistant", "partial result"))

        # Background task wake policy
        await harness._apply_background_task_wake_policy("")
        self.assertEqual(harness.ui_entries[-1][1], "background_wake.current")
        await harness._apply_background_task_wake_policy("bogus")
        self.assertEqual(harness.ui_entries[-1][1], "background_wake.invalid")
        await harness._apply_background_task_wake_policy("on")
        self.assertEqual(harness.ui_entries[-1][1], "background_wake.changed")
        self.assertEqual(harness.calls[-1], ("poll_bg", None))
        await harness._apply_background_task_wake_policy("enabled")
        self.assertEqual(harness.ui_entries[-1][1], "background_wake.already_selected")

    def test_modal_copy_collapse_help_and_cancel_actions(self) -> None:
        harness = _CommandHarness()

        class _DummyModal(ModalScreen[None]):
            pass

        # Collapse & help ignored on ModalScreen
        harness.screen = _DummyModal()
        harness.action_collapse_active_tool_peek()
        harness.action_show_help()
        self.assertEqual(harness.ui_entries, [])

        # Collapse skips SUMMARY and collapses PEEK
        harness.screen = _FakeScreen()
        group_summary = ToolActivityGroupState(disclosure=ToolDisclosureLevel.SUMMARY)
        group_peek = ToolActivityGroupState(disclosure=ToolDisclosureLevel.PEEK)
        harness._tool_activity_groups = [group_summary, group_peek]
        harness.action_collapse_active_tool_peek()
        self.assertIs(group_peek.disclosure, ToolDisclosureLevel.SUMMARY)

        # Copyable transcript includes pending assistant text
        harness._pending_assistant = object()
        harness._assistant_parts = ["hello ", "world"]
        self.assertIn("hello world", harness._copyable_transcript())

        # Copy prompt falls back to copy_transcript when no selection
        harness.prompt = _FakePrompt(value="abc", has_focus=False)
        harness.action_copy_prompt()
        self.assertIsInstance(harness.pushed_screens[-1], TranscriptCopyScreen)

        # action_copy_prompt / action_copy_transcript on active modal screens
        copy_screen = TranscriptCopyScreen("body", language=UiLanguage.ENGLISH)
        copied_flags: list[str] = []
        cast(Any, copy_screen).action_copy_selection = lambda: copied_flags.append("copy")
        harness.screen = copy_screen
        harness.action_copy_prompt()
        harness.action_copy_transcript()
        self.assertEqual(copied_flags, ["copy"])

        inspector_screen = ToolInspectorScreen.__new__(ToolInspectorScreen)
        cast(Any, inspector_screen).action_copy_current = lambda: copied_flags.append("inspect")
        harness.screen = inspector_screen
        harness.action_copy_prompt()
        self.assertEqual(copied_flags, ["copy", "inspect"])

        # action_cancel_turn across modal screens
        for cls, attr in (
            (ReasoningEffortScreen, "action_cancel"),
            (BackgroundWakeSettingsScreen, "action_cancel"),
            (PermissionApprovalScreen, "action_deny"),
            (ProviderSelectionScreen, "action_cancel"),
            (SessionSelectionScreen, "action_cancel"),
        ):
            screen_obj = cls.__new__(cls)
            hit: list[str] = []
            setattr(screen_obj, attr, lambda h=hit, a=attr: h.append(a))
            harness.screen = screen_obj
            harness.action_cancel_turn()
            self.assertEqual(hit, [attr])

        # action_cancel_turn with running worker + pending interaction
        harness.screen = _FakeScreen()
        harness.prompt = _FakePrompt(value="draft", has_focus=False)
        worker = _FakeWorker(running=True)
        harness._turn_worker = worker
        cancelled_reqs: list[str] = []
        harness._pending_interaction_request_id = "req-9"
        harness._user_interaction = SimpleNamespace(cancel=lambda rid: cancelled_reqs.append(rid))
        harness.action_cancel_turn()
        self.assertTrue(worker.cancelled)
        self.assertEqual(cancelled_reqs, ["req-9"])

        # action_cancel_turn clears non-empty draft, then reports none running
        harness._turn_worker = None
        harness.prompt = _FakePrompt(value="some draft", has_focus=False)
        harness.action_cancel_turn()
        self.assertEqual(harness.prompt.value, "")
        self.assertEqual(harness.ui_entries[-1][1], "turn.draft_cleared")

        harness.action_cancel_turn()
        self.assertEqual(harness.ui_entries[-1][1], "turn.none_running")


class SlashCompletionTests(unittest.TestCase):
    def test_command_prefix_completes_command_before_its_first_parameter(self) -> None:
        self.assertEqual(slash_completions("/eff")[0].value, "/effort")
        self.assertEqual(slash_completions("/effort")[0].value, "/effort low")
        self.assertEqual(slash_completions("/effort h")[0].value, "/effort high")
        self.assertEqual(slash_completions("/mode")[0].value, "/mode normal")
        self.assertEqual(slash_completions("/mode p")[0].value, "/mode plan")
        self.assertEqual(slash_completions("/plan")[0].value, "/plan ")
        self.assertEqual(slash_completions("/view-")[0].value, "/view-plan")
        self.assertEqual(slash_completions("/comment-")[0].value, "/comment-plan")
        self.assertEqual(slash_completions("/comment-plan")[0].value, "/comment-plan ")
        self.assertEqual(slash_completions("/execute-")[0].value, "/execute-plan")
        self.assertEqual(slash_completions("/schedule-")[0].value, "/schedule-plan")
        self.assertEqual(slash_completions("/run-t")[0].value, "/run-task")
        self.assertEqual(slash_completions("/run-task")[0].value, "/run-task ")
        self.assertEqual(slash_completions("/view-t")[0].value, "/view-task")
        self.assertEqual(slash_completions("/view-task")[0].value, "/view-task ")
        self.assertEqual(
            [item.value for item in slash_completions("/subagents")],
            [
                "/subagents resume",
                "/subagents fork",
                "/subagents delete",
            ],
        )
        self.assertEqual(slash_completions("/trace")[0].value, "/trace export")

    def test_provider_choices_and_free_form_parameter_syntax_are_exposed(self) -> None:
        provider = slash_completions(
            "/provider",
            provider_names=("deepseek", "fallback"),
        )
        resume = slash_completions("/resume")

        self.assertEqual(
            [item.value for item in provider],
            [
                "/provider deepseek",
                "/provider fallback",
            ],
        )
        self.assertEqual(resume[0].value, "/resume ")
        self.assertEqual(resume[0].display, "/resume SESSION_ID")
        self.assertEqual(slash_completions("ordinary prompt"), ())


if __name__ == "__main__":
    unittest.main()
