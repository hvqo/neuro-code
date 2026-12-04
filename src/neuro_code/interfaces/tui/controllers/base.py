"""Shared typing surface for cohesive TUI controller mixins.

为内聚 TUI 控制器 mixin 提供共享的类型表面.

The concrete ``NeuroCodeApp`` owns the live Textual state.  Controller mixins
only contribute one reason-to-change worth of handlers and deliberately do
not create a second application object or service locator.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypeVar

from textual.widget import Widget

_WidgetType = TypeVar("_WidgetType", bound=Widget)

if TYPE_CHECKING:
    from collections import deque
    from collections.abc import Awaitable, Callable, Mapping, Sequence
    from pathlib import Path

    from rich.console import RenderableType
    from rich.text import Text
    from textual.app import App
    from textual.worker import Worker

    from neuro_code.application.ports.agent_preferences import (
        AgentPreferenceResolution,
        AgentPreferences,
    )
    from neuro_code.application.ports.provider_catalog import ProviderCatalog
    from neuro_code.application.ports.provider_settings import (
        ManagedProviderSettings,
        ProviderSettingsStore,
    )
    from neuro_code.application.ports.ui_preferences import UiPreferencesStore
    from neuro_code.application.runtime.agent import AgentRunResult
    from neuro_code.application.sessions.attachments import Attachment
    from neuro_code.application.sessions.selection import (
        SessionSelectionService,
    )
    from neuro_code.application.sessions.subagent_lifecycle import (
        SubagentRelationshipLifecycleController,
    )
    from neuro_code.application.sessions.subagent_queries import (
        SubagentRelationshipQueryController,
    )
    from neuro_code.application.sessions.turns import SessionTurnService
    from neuro_code.application.tools.service import (
        SessionToolOutputArtifactApplicationService,
    )
    from neuro_code.application.trace.collector import TraceCollector
    from neuro_code.application.workflows.plan_execution import (
        PlanExecutionService,
    )
    from neuro_code.application.workflows.plan_scheduling import (
        PlanSchedulingService,
    )
    from neuro_code.application.workflows.session_task_execution import (
        QueuedPlanExecutionService,
    )
    from neuro_code.application.workflows.subagent import (
        ReadOnlySubagentApplicationService,
    )
    from neuro_code.application.workflows.subagent_capabilities import (
        SubagentCapabilitySet,
    )
    from neuro_code.domain.background_tasks.models import (
        BackgroundTaskSnapshot,
        BackgroundTaskWakePolicy,
        BackgroundWakeLimits,
        BackgroundWakeState,
    )
    from neuro_code.domain.conversation.events import AgentEvent
    from neuro_code.domain.conversation.interaction_mode import InteractionMode
    from neuro_code.domain.conversation.messages import SessionItem
    from neuro_code.domain.conversation.reasoning import ReasoningEffort
    from neuro_code.domain.execution import SessionExecutionRecord, SupervisorReasonCode
    from neuro_code.domain.plans import PlanComment, SessionPlan
    from neuro_code.domain.session_tasks import SessionTask
    from neuro_code.domain.ultracode import UltracodeDelegationDecision
    from neuro_code.interfaces.tui.clipboard import (
        ClipboardImageReader,
        ClipboardWriter,
        ClipboardWriteResult,
    )
    from neuro_code.interfaces.tui.commands import SlashCompletion
    from neuro_code.interfaces.tui.contracts import (
        ApprovalController,
        ConversationRunner,
        InteractionModeController,
        PlanController,
        ProviderController,
        ReasoningController,
        SessionController,
        SessionLibraryController,
        SessionTaskController,
        TaskController,
    )
    from neuro_code.interfaces.tui.execution import BudgetUsageProjection
    from neuro_code.interfaces.tui.interaction import TuiUserInteraction
    from neuro_code.interfaces.tui.state import (
        CollapsingPulseAnimation,
        ToolActivityGroupState,
        ToolFeedbackState,
        TranscriptEntry,
        _ActiveToolInspector,
    )
    from neuro_code.interfaces.tui.tool_activity.models import ToolInspectorPresentation
    from neuro_code.interfaces.tui.widgets import ConversationMessage, ToolFeedbackMessage
    from neuro_code.shared.syntax_theme import SyntaxTheme
    from neuro_code.shared.ui_language import UiLanguage

    class _TuiAppMixinBase(App[None]):
        pass
else:

    class _TuiAppMixinBase:
        pass


class TuiAppControllerMixin(_TuiAppMixinBase):
    """Type-checking surface for methods mixed into ``NeuroCodeApp``."""

    # These declarations describe state and cross-mixin contracts owned by the
    # concrete app.  They make controller mixins statically composable under
    # strict mypy without moving live state into a second object.
    if TYPE_CHECKING:
        theme: str
        _runner: ConversationRunner
        _trace_collector: TraceCollector
        _attached_terminal_session_ids: tuple[str, ...]
        _attached_terminal_selected_id: str | None
        _attached_terminal_offsets: dict[str, int]
        _attached_terminal_output: dict[str, str]
        _attached_terminal_focused: bool
        _attached_terminal_polling: bool
        _user_interaction: TuiUserInteraction | None
        _turn_service: SessionTurnService | None
        _approval_controller: ApprovalController | None
        _provider_controller: ProviderController | None
        _reasoning_controller: ReasoningController | None
        _interaction_mode_controller: InteractionModeController | None
        _session_controller: SessionController | None
        _session_selection_service: SessionSelectionService | None
        _session_library_service: SessionLibraryController | None
        _task_controller: TaskController | None
        _session_task_controller: SessionTaskController | None
        _plan_controller: PlanController | None
        _plan_execution_service: PlanExecutionService | None
        _plan_scheduling_service: PlanSchedulingService | None
        _queued_plan_execution_service: QueuedPlanExecutionService | None
        _ui_preferences: UiPreferencesStore | None
        _syntax_theme: SyntaxTheme
        _provider_settings_store: ProviderSettingsStore | None
        _provider_catalog: ProviderCatalog | None
        _managed_provider_settings: ManagedProviderSettings | None
        _socks_supported: bool
        _background_task_wake_policy_override: BackgroundTaskWakePolicy | None
        _background_task_wake_policy: BackgroundTaskWakePolicy
        _agent_preferences: AgentPreferences
        _agent_preference_resolution: AgentPreferenceResolution
        _runtime_reload_session_id: str | None
        _background_wake_limits: BackgroundWakeLimits
        _language: UiLanguage
        _initial_items: tuple[SessionItem, ...]
        _tool_output_artifact_service: SessionToolOutputArtifactApplicationService | None
        _read_only_subagent_service: ReadOnlySubagentApplicationService | None
        _subagent_parent_capability_provider: Callable[[], SubagentCapabilitySet] | None
        _subagent_relationship_query: SubagentRelationshipQueryController | None
        _subagent_relationship_lifecycle: SubagentRelationshipLifecycleController | None
        _execution_record: SessionExecutionRecord | None
        _provider_name: str
        _model_name: str
        _reasoning_effort: ReasoningEffort
        _effective_reasoning_effort: ReasoningEffort
        _interaction_mode: InteractionMode
        _ultracode_decision: UltracodeDelegationDecision | None
        _auto_mode_unrestricted: bool
        _cwd: Path
        _context_window_tokens: int | None
        _context_used_tokens: int
        _context_usage_estimated: bool
        _context_preflight_status: str | None
        _context_preflight_capacity_tokens: int | None
        _context_preflight_total_tokens: bool
        _context_preflight_notice: str | None
        _plan: SessionPlan | None
        _plan_comments: tuple[PlanComment, ...]
        _plan_entry_index: int | None
        _entries: list[TranscriptEntry]
        _entry_widgets: list[ConversationMessage]
        _tool_feedback_by_call: dict[tuple[bool, str], ToolFeedbackState]
        _tool_feedback_by_entry: dict[int, ToolFeedbackState]
        _tool_activity_groups: list[ToolActivityGroupState]
        _tool_activity_group_by_entry: dict[int, ToolActivityGroupState]
        _active_tool_activity_group: ToolActivityGroupState | None
        _active_tool_inspector: _ActiveToolInspector | None
        _assistant_parts: list[str]
        _first_token_seen: bool
        _queued_interjections: deque[str]
        _active_prompt: str | None
        _active_prompt_entry_index: int | None
        _pending_attachment_paths: tuple[str, ...]
        _pending_attachments: tuple[Attachment, ...]
        _submitted_attachment_paths: tuple[str, ...]
        _clipboard_image_reader: ClipboardImageReader
        _clipboard_temp_paths: set[Path]
        _turn_pristine_rewound: bool
        _pending_assistant: ConversationMessage | None
        _reasoning_announced: bool
        _turn_completion: tuple[str, int] | None
        _terminal_execution_status: str | None
        _terminal_execution_recoverable: bool
        _terminal_execution_reason: SupervisorReasonCode | None
        _terminal_budget_usage: BudgetUsageProjection | None
        _finalizing: bool
        _turn_usage_reported: bool
        _turn_worker: Worker[None] | None
        _model_loading: bool
        _loading_animation: CollapsingPulseAnimation
        _loading_animation_elapsed: float
        _turn_activity_started_at: float | None
        _turn_activity_kind: str
        _turn_activity_tool_name: str | None
        _turn_activity_tool_started_at: float | None
        _announced_terminal_tasks: set[str]
        _pending_auto_wake_tasks: set[str]
        _background_wake_state: BackgroundWakeState
        _persisted_background_wake_state: BackgroundWakeState | None
        _background_wake_state_loaded: bool
        _background_wake_active: bool
        _background_wake_task_ids: tuple[str, ...]
        _task_polling: bool
        _pending_interaction_request_id: str | None
        _clipboard_writer: ClipboardWriter
        _last_clipboard_write: ClipboardWriteResult

        def _main_screen_query_one(
            self,
            selector: str,
            expect_type: type[_WidgetType],
        ) -> _WidgetType: ...

        def _main_screen_query_optional(
            self,
            selector: str,
            expect_type: type[_WidgetType],
        ) -> _WidgetType | None: ...

        def _render_plan(
            self,
            plan: SessionPlan,
            comments: tuple[PlanComment, ...],
        ) -> Text: ...

        def copy_text_to_clipboard(self, text: str) -> ClipboardWriteResult: ...

        def _refresh_header(self) -> None: ...

        async def _add_attachments(self, paths: Sequence[str]) -> bool: ...

        async def _add_plan_comment(self, arguments: str) -> None: ...

        async def _announce_recovery_state(self, *, verbose: bool = False) -> None: ...

        async def _apply_interaction_mode(
            self,
            mode: InteractionMode,
            *,
            unrestricted_auto: bool = False,
        ) -> None: ...

        async def _apply_session_selection(self, session_id: str) -> None: ...

        def _begin_pending_assistant(self) -> None: ...

        async def _complete_background_wake(self) -> None: ...

        def _configure_tool_feedback_widget(
            self,
            widget: ToolFeedbackMessage,
            state: ToolFeedbackState,
        ) -> None: ...

        def _context_usage_summary(self) -> str: ...

        async def _discard_pending_assistant(self) -> None: ...

        async def _dispatch_slash_command(self, raw: str) -> None: ...

        async def _ensure_background_wake_state(self) -> None: ...

        @classmethod
        def _event_duration(cls, data: Mapping[str, Any]) -> str: ...

        @staticmethod
        def _event_duration_seconds(data: Mapping[str, Any]) -> float | None: ...

        async def _execute_plan(self) -> None: ...

        def _field(self, data: Mapping[str, Any], name: str) -> str: ...

        def _finish_streamed_assistant_response(
            self,
            result: AgentRunResult,
            *,
            fallback: str,
        ) -> None: ...

        async def _handle_event(self, event: AgentEvent) -> None: ...

        def _handle_tool_feedback_event(self, event: AgentEvent) -> None: ...

        def _interaction_mode_summary(self) -> str: ...

        async def _open_session_library(
            self,
            *,
            query: str | None = None,
            view: str = "sessions",
        ) -> None: ...

        def _open_tool_inspector(self, group: ToolActivityGroupState) -> None: ...

        async def _persist_background_wake_state(self) -> None: ...

        async def _poll_background_tasks(self) -> None: ...

        @staticmethod
        def _positive_int(value: object, *, fallback: int) -> int: ...

        def _reasoning_effort_summary(self) -> str: ...

        def _rebuild_tool_activity_indexes(self) -> None: ...

        def _record_ultracode_decision(self, raw_decision: str) -> None: ...

        def _refresh_active_tool_inspector(self, state: ToolFeedbackState) -> None: ...

        def _refresh_active_tool_inspector_group(self, group: ToolActivityGroupState) -> None: ...

        def _refresh_command_hints(self, value: str) -> None: ...

        def _refresh_localized_interface(self) -> None: ...

        def _refresh_runtime_bar(self) -> None: ...

        def _refresh_tool_activity_group(self, group: ToolActivityGroupState) -> None: ...

        def _refresh_tool_feedback(self, state: ToolFeedbackState) -> None: ...

        def _refresh_turn_activity(self) -> None: ...

        async def _remove_transcript_entry(self, index: int) -> None: ...

        async def _rename_session(self, title: str) -> None: ...

        def _render_entry(
            self,
            category: str,
            content: str,
            *,
            ui_key: str | None = None,
            ui_values: tuple[tuple[str, object], ...] = (),
        ) -> RenderableType: ...

        def _render_tool_activity_group(self, group: ToolActivityGroupState) -> RenderableType: ...

        def _render_tool_feedback(
            self,
            state: ToolFeedbackState,
            *,
            body: Text | None = None,
        ) -> RenderableType: ...

        def _replace_transcript(self, items: Sequence[SessionItem]) -> None: ...

        def _reset_background_task_tracking(self) -> None: ...

        async def _run_agent_turn(
            self,
            run: Callable[[], Awaitable[AgentRunResult]],
        ) -> None: ...

        async def _run_background_wake(self) -> None: ...

        async def _run_plan_execution(self) -> None: ...

        async def _run_queued_plan(self, task_id: str) -> None: ...

        async def _run_queued_task(self, task_id: str) -> None: ...

        async def _run_subagent_relationship_action(self, arguments: str) -> None: ...

        @staticmethod
        def _safe_tool_text(value: str) -> str: ...

        async def _schedule_plan(self) -> None: ...

        def _seal_pending_assistant(self) -> bool: ...

        async def _select_provider(self, requested: str | None) -> None: ...

        async def _select_reasoning_effort(
            self,
            requested: ReasoningEffort | None,
            *,
            return_to_settings: bool = False,
        ) -> None: ...

        async def _select_session(
            self,
            requested: str | None,
            *,
            query: str | None = None,
        ) -> None: ...

        def _session_execution_record(self) -> SessionExecutionRecord | None: ...

        def _session_selection_owner(self) -> SessionController | None: ...

        def _session_task_summary(self, task: SessionTask) -> str: ...

        async def _show_plan(self) -> None: ...

        async def _show_session_task(self, task_id: str) -> None: ...

        async def _show_subagent_relationships(self) -> None: ...

        async def _show_tasks(self) -> None: ...

        def _slash_completions(self, value: str) -> tuple[SlashCompletion, ...]: ...

        def _start_model_loading(self) -> None: ...

        def _stop_model_loading(self) -> None: ...

        def _stopped_task_note(self, count: int) -> str: ...

        def _submit_prompt(self, prompt: str) -> None: ...

        def _task_summary(self, snapshot: BackgroundTaskSnapshot) -> str: ...

        def _tool_activity_text(self, group: ToolActivityGroupState) -> str: ...

        def _tool_inspector_presentation(
            self,
            state: ToolFeedbackState,
            group: ToolActivityGroupState,
        ) -> ToolInspectorPresentation: ...

        def _tool_summary_line(self, state: ToolFeedbackState) -> str: ...

        def _update_pending_assistant(self, content: str) -> None: ...

        def _upsert_plan_entry(
            self,
            plan: SessionPlan,
            comments: Sequence[PlanComment] = (),
        ) -> None: ...

        def _write_entry(
            self,
            category: str,
            content: str,
            *,
            ui_key: str | None = None,
            ui_values: tuple[tuple[str, object], ...] = (),
            tool_state: ToolFeedbackState | None = None,
        ) -> None: ...

        def _write_recoverable_resume_notice(
            self,
            record: SessionExecutionRecord | None,
        ) -> None: ...

        def _write_ui_entry(self, category: str, key: str, **values: object) -> None: ...

        async def action_open_settings(self) -> None: ...


__all__ = ["TuiAppControllerMixin"]
