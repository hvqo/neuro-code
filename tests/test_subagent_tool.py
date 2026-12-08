from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import unittest
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from neuro_code.application.permissions.policy import PermissionEffect, PermissionRule
from neuro_code.application.ports.model import (
    ModelCapability,
    ModelCapabilitySet,
    ModelProvider,
    ModelToolPolicy,
)
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.subagent import (
    SubagentEventSink,
    SubagentToolController,
    SubagentToolRunResult,
)
from neuro_code.application.ports.tools import ToolContext
from neuro_code.application.runtime.agent import AgentRunResult, EventSink
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.trace.collector import TraceCollector, TraceKind
from neuro_code.application.workflows.subagent import (
    IsolatedSubagentExecutionService,
    IsolatedSubagentRuntime,
    IsolatedSubagentRuntimeFactory,
    ReadOnlySubagentApplicationService,
    RunSubagentRequest,
)
from neuro_code.application.workflows.subagent_capabilities import SubagentCapabilitySet
from neuro_code.bootstrap.composition import ApplicationComposition
from neuro_code.bootstrap.subagent import (
    READ_ONLY_SUBAGENT_TOOL_NAMES,
    BoundSubagentToolController,
)
from neuro_code.domain.conversation.context import ModelContext
from neuro_code.domain.conversation.events import (
    AgentEvent,
    AgentEventKind,
    ModelCompleted,
    ModelEvent,
    ModelTextDelta,
    ModelToolCall,
)
from neuro_code.domain.conversation.messages import Role, ToolCall
from neuro_code.domain.conversation.prompt_continuity import ModelRequestSource
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.domain.session_tasks import (
    SessionTask,
    SessionTaskKind,
    SessionTaskStatus,
    SubagentLink,
)
from neuro_code.domain.tools import ToolDefinition, ToolExecutionMode
from neuro_code.infrastructure.tools.registry import default_tool_registry
from neuro_code.infrastructure.tools.subagent import SubagentTool
from neuro_code.interfaces.tui.app import NeuroCodeApp
from neuro_code.interfaces.tui.tool_activity import (
    ToolCallSnapshot,
    present_tool_activity_peek,
    present_tool_inspector,
)
from neuro_code.shared.errors import (
    ConfigurationError,
    ProviderError,
    ProviderFailureKind,
    SubagentTimeoutError,
    ToolError,
)
from neuro_code.shared.ui_language import UiLanguage


def _write_test_config(state_dir: Path) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    config_text = """
[routing]
default = "fixture"

[providers.fixture]
protocol = "openai-chat"
model = "fixture-model"
base_url = "https://fixture.example/v1"
api_key_env = "FIXTURE_API_KEY"
""".strip()
    (state_dir / "config.toml").write_text(config_text + "\n", encoding="utf-8")


class _StubSubagentController:
    def __init__(
        self,
        *,
        result: SubagentToolRunResult | None = None,
        error: BaseException | None = None,
        child_events: Sequence[AgentEvent] = (),
    ) -> None:
        self.calls: list[dict[str, object]] = []
        self.result = result or SubagentToolRunResult(
            parent_session_id="parent-1",
            task_id="subagent-task-1",
            child_session_id="child-1",
            status=SessionTaskStatus.COMPLETED,
            response="Found auth handler in src/auth/login.py.",
            steps=2,
            truncated=False,
        )
        self.error = error
        self.child_events = tuple(child_events)

    async def run_subagent_tool(
        self,
        *,
        parent_session_id: str,
        prompt: str,
        focus_paths: tuple[str, ...] = (),
        max_steps: int = 8,
        sink: SubagentEventSink | None = None,
    ) -> SubagentToolRunResult:
        self.calls.append(
            {
                "parent_session_id": parent_session_id,
                "prompt": prompt,
                "focus_paths": focus_paths,
                "max_steps": max_steps,
                "sink": sink,
            }
        )
        if sink is not None:
            for event in self.child_events:
                maybe = sink(event)
                if maybe is not None:
                    await maybe
        if self.error is not None:
            raise self.error
        return self.result


class _ScriptedModelProvider:
    provider_name = "fixture"
    model_name = "fixture-model"
    context_affinity = "fixture:fixture-model"
    capabilities = ModelCapabilitySet.from_supported(ModelCapability.FUNCTION_TOOLS)

    def __init__(
        self,
        handler: Callable[
            [ModelContext, Sequence[ToolDefinition], ModelToolPolicy],
            AsyncIterator[ModelEvent],
        ],
    ) -> None:
        self._handler = handler

    async def stream(
        self,
        context: ModelContext,
        tools: Sequence[ToolDefinition],
        *,
        tool_policy: ModelToolPolicy = ModelToolPolicy.ALLOWED,
    ) -> AsyncIterator[ModelEvent]:
        async for event in self._handler(context, tools, tool_policy):
            yield event


class _ConcurrentStoreFixture:
    def __init__(self) -> None:
        self.created: list[tuple[str, SessionTask]] = []
        self.updated: list[tuple[str, SessionTask]] = []
        self.links: list[SubagentLink] = []
        self.deleted_sessions: list[str] = []

    async def create_session_task(self, session_id: str, task: SessionTask) -> None:
        self.created.append((session_id, task))

    async def update_session_task(self, session_id: str, task: SessionTask) -> None:
        self.updated.append((session_id, task))

    async def save_subagent_link(self, link: SubagentLink) -> None:
        self.links.append(link)

    async def delete_session(self, session_id: str) -> None:
        self.deleted_sessions.append(session_id)


class _ConcurrentRuntimeFixture:
    def __init__(
        self,
        child_session_id: str,
        capability_fingerprint: str,
        on_run: Callable[[str, EventSink | None], asyncio.Future[str] | Any],
    ) -> None:
        self._child_session_id = child_session_id
        self._capability_fingerprint = capability_fingerprint
        self._on_run = on_run
        self.prompts: list[str] = []
        self.closed = 0

    @property
    def child_session_id(self) -> str:
        return self._child_session_id

    @property
    def capability_fingerprint(self) -> str:
        return self._capability_fingerprint

    async def run(self, prompt: str, *, sink: EventSink | None = None) -> AgentRunResult:
        self.prompts.append(prompt)
        response = await self._on_run(prompt, sink)
        return AgentRunResult(self._child_session_id, response, (), (), (), 1)

    async def close(self) -> None:
        self.closed += 1


class _ConcurrentRuntimeFactoryFixture:
    def __init__(
        self,
        on_run: Callable[[str, EventSink | None], Any],
    ) -> None:
        self._on_run = on_run
        self.counter = 0
        self.runtimes: list[_ConcurrentRuntimeFixture] = []

    def requested_capabilities(
        self,
        request: RunSubagentRequest,
        *,
        parent_capabilities: SubagentCapabilitySet,
    ) -> SubagentCapabilitySet:
        return SubagentCapabilitySet.from_runtime(
            tool_names=("read_file",),
            cwd=parent_capabilities.cwd,
            additional_workspace_roots=parent_capabilities.workspace_roots[1:],
            sandbox_profile=parent_capabilities.sandbox_profile,
            enable_background_tasks=False,
            max_steps=min(request.max_steps, parent_capabilities.max_steps),
        )

    async def create(
        self,
        request: RunSubagentRequest,
        *,
        parent_task_id: str,
        capabilities: SubagentCapabilitySet,
    ) -> IsolatedSubagentRuntime:
        del request, parent_task_id
        self.counter += 1
        runtime = _ConcurrentRuntimeFixture(
            f"child-{self.counter}",
            capabilities.fingerprint,
            self._on_run,
        )
        self.runtimes.append(runtime)
        return runtime


class SubagentToolUnitTests(unittest.IsolatedAsyncioTestCase):
    def test_definition_is_read_only_parallel_and_registered_only_with_controller(self) -> None:
        controller = _StubSubagentController()
        tool = SubagentTool(controller)
        self.assertEqual(tool.definition.name, "subagent")
        self.assertFalse(tool.side_effecting)
        self.assertIs(tool.definition.execution_mode, ToolExecutionMode.PARALLEL)
        self.assertEqual(tool.definition.input_schema["required"], ["prompt"])
        self.assertFalse(tool.definition.input_schema["additionalProperties"])

        without_controller = default_tool_registry(SandboxProfile.OFF)
        self.assertNotIn("subagent", without_controller.names())

        with_controller = default_tool_registry(
            SandboxProfile.OFF,
            subagent_controller=controller,
        )
        self.assertIn("subagent", with_controller.names())
        self.assertFalse(with_controller.has_synthetic_intent("subagent"))

        with self.assertRaises(TypeError):
            SubagentTool(cast(SubagentToolController, object()))

    def test_run_subagent_request_validates_focus_paths(self) -> None:
        request = RunSubagentRequest(
            "parent-1",
            "inspect auth",
            focus_paths=("src/auth", "src/auth", "tests/test_auth.py"),
        )
        self.assertEqual(request.focus_paths, ("src/auth", "tests/test_auth.py"))

        with self.assertRaises(ValueError):
            RunSubagentRequest("parent-1", "inspect", focus_paths=cast(tuple[str, ...], "src"))
        with self.assertRaises(ValueError):
            RunSubagentRequest("parent-1", "inspect", focus_paths=("",))
        with self.assertRaises(ValueError):
            RunSubagentRequest("parent-1", "inspect", focus_paths=("bad\x00path",))
        with self.assertRaises(ValueError):
            RunSubagentRequest(
                "parent-1",
                "inspect",
                focus_paths=tuple(f"p{index}" for index in range(17)),
            )

    async def test_argument_and_preflight_validation_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
            tool = SubagentTool(_StubSubagentController())
            context = ToolContext(root, session_id="parent-1")

            default_plan = tool.prepare_filesystem_targets({"prompt": "inspect"}, context)
            self.assertIsNotNone(default_plan)
            assert default_plan is not None
            self.assertEqual(default_plan.targets[0].policy_path, ".")

            focused_plan = tool.prepare_filesystem_targets(
                {"prompt": "inspect", "focus_paths": ["src/a.py"]},
                context,
            )
            self.assertIsNotNone(focused_plan)
            assert focused_plan is not None
            self.assertEqual(focused_plan.targets[0].policy_path, "src/a.py")

            with self.assertRaises(ToolError):
                tool.prepare_filesystem_targets(
                    {"prompt": "inspect", "focus_paths": ["../outside.txt"]},
                    context,
                )

            with self.assertRaisesRegex(ToolError, "unsupported"):
                await tool.execute({"prompt": "inspect", "extra": 1}, context)
            with self.assertRaisesRegex(ToolError, "prompt"):
                await tool.execute({"prompt": "   "}, context)
            with self.assertRaisesRegex(ToolError, "max_steps"):
                await tool.execute({"prompt": "inspect", "max_steps": True}, context)
            with self.assertRaisesRegex(ToolError, "max_steps"):
                await tool.execute({"prompt": "inspect", "max_steps": 13}, context)
            with self.assertRaisesRegex(ToolError, "focus_paths"):
                await tool.execute({"prompt": "inspect", "focus_paths": "src"}, context)
            with self.assertRaisesRegex(ToolError, "persisted session"):
                await tool.execute({"prompt": "inspect"}, ToolContext(root, session_id=None))

    async def test_emits_progress_trace_redacts_secrets_and_converts_bounded_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            secret = "-".join(("sk", "secret", "subagent", "value"))
            child_events = (
                AgentEvent.create(1, AgentEventKind.MODEL_STEP_STARTED, {"step": 1}),
                AgentEvent.create(
                    2,
                    AgentEventKind.TOOL_STARTED,
                    {"id": "c1", "name": "read_file"},
                ),
                AgentEvent.create(
                    3,
                    AgentEventKind.TOOL_COMPLETED,
                    {"id": "c1", "name": "read_file"},
                ),
            )
            controller = _StubSubagentController(
                result=SubagentToolRunResult(
                    parent_session_id="parent-1",
                    task_id="subagent-task-1",
                    child_session_id="child-1",
                    status=SessionTaskStatus.COMPLETED,
                    response=f"Leaked token {secret} in summary",
                    steps=1,
                    truncated=False,
                ),
                child_events=child_events,
            )
            tool = SubagentTool(controller)
            progress_events: list[dict[str, object]] = []
            trace_events: list[dict[str, object]] = []

            async def progress_sink(payload: Mapping[str, object]) -> None:
                progress_events.append(dict(payload))

            async def trace_sink(payload: Mapping[str, object]) -> None:
                trace_events.append(dict(payload))

            context = ToolContext(
                root,
                session_id="parent-1",
                redaction_values=(secret,),
                output_byte_limit=1024,
                tool_progress_sink=progress_sink,
                subagent_trace_sink=trace_sink,
            )
            result = await tool.execute(
                {"prompt": "inspect auth", "max_steps": 4},
                context,
            )
            self.assertFalse(result.is_error)
            self.assertNotIn(secret, result.content)
            self.assertIn("child-1", result.content)
            self.assertEqual(len(progress_events), 3)
            self.assertEqual(progress_events[0]["detail"], "step 1/4 · thinking")
            self.assertEqual(progress_events[1]["detail"], "step 1/4 · read_file")
            self.assertEqual(progress_events[2]["detail"], "step 1/4 · 1 read(s)")
            self.assertEqual(len(trace_events), 1)
            self.assertEqual(trace_events[0]["status"], "completed")
            self.assertEqual(trace_events[0]["child_session_id"], "child-1")

            timeout_tool = SubagentTool(
                _StubSubagentController(error=SubagentTimeoutError("exceeded 5s limit"))
            )
            timeout_result = await timeout_tool.execute({"prompt": "slow"}, context)
            self.assertTrue(timeout_result.is_error)
            self.assertIn("timed out", timeout_result.content)
            assert timeout_result.metadata is not None
            self.assertTrue(timeout_result.metadata.get("timed_out"))

            provider_error = ProviderError.classified(
                ProviderFailureKind.TIMEOUT,
                f"upstream failed with {secret}",
                provider="fixture",
            )
            failed_tool = SubagentTool(_StubSubagentController(error=provider_error))
            failed_result = await failed_tool.execute({"prompt": "broken"}, context)
            self.assertTrue(failed_result.is_error)
            self.assertNotIn(secret, failed_result.content)

    async def test_bound_controller_fails_closed_before_binding_and_rejects_rebinding(self) -> None:
        store = _ConcurrentStoreFixture()

        async def instant_run(prompt: str, sink: EventSink | None) -> str:
            del prompt, sink
            return "ok"

        factory = _ConcurrentRuntimeFactoryFixture(instant_run)
        capability = SubagentCapabilitySet.from_runtime(
            tool_names=("read_file",),
            cwd=Path("/workspace"),
            sandbox_profile=SandboxProfile.OFF,
            enable_background_tasks=False,
            max_steps=8,
        )
        service = ReadOnlySubagentApplicationService(
            IsolatedSubagentExecutionService(
                cast(SessionStore, store),
                cast(IsolatedSubagentRuntimeFactory, factory),
                global_policy=capability,
                requested_capability_factory=factory.requested_capabilities,
                timeout_seconds=5.0,
            )
        )
        bound = BoundSubagentToolController(service)
        with self.assertRaisesRegex(ConfigurationError, "unavailable"):
            await bound.run_subagent_tool(parent_session_id="parent-1", prompt="inspect")
        bound.bind_parent_capabilities(capability)
        with self.assertRaisesRegex(ConfigurationError, "already bound"):
            bound.bind_parent_capabilities(capability)

    async def test_isolated_service_supports_bounded_parallel_execution_and_focus_prompt(
        self,
    ) -> None:
        store = _ConcurrentStoreFixture()
        active = 0
        max_active = 0
        two_active = asyncio.Event()
        release = asyncio.Event()

        async def coordinated_run(prompt: str, sink: EventSink | None) -> str:
            nonlocal active, max_active
            del sink
            active += 1
            max_active = max(max_active, active)
            if active == 2:
                two_active.set()
            if active <= 2:
                await asyncio.wait_for(two_active.wait(), timeout=10.0)
                await asyncio.wait_for(release.wait(), timeout=10.0)
            active -= 1
            return f"done:{prompt}"

        factory = _ConcurrentRuntimeFactoryFixture(coordinated_run)
        capability = SubagentCapabilitySet.from_runtime(
            tool_names=("read_file",),
            cwd=Path("/workspace"),
            sandbox_profile=SandboxProfile.OFF,
            enable_background_tasks=False,
            max_steps=8,
        )
        with self.assertRaises(ValueError):
            IsolatedSubagentExecutionService(
                cast(SessionStore, store),
                cast(IsolatedSubagentRuntimeFactory, factory),
                global_policy=capability,
                requested_capability_factory=factory.requested_capabilities,
                max_concurrent=0,
            )

        service = IsolatedSubagentExecutionService(
            cast(SessionStore, store),
            cast(IsolatedSubagentRuntimeFactory, factory),
            global_policy=capability,
            requested_capability_factory=factory.requested_capabilities,
            timeout_seconds=15.0,
            max_concurrent=2,
        )
        task_a = asyncio.create_task(
            service.run_subagent(
                RunSubagentRequest("parent-1", "task A", focus_paths=("src/a.py",)),
                parent_capabilities=capability,
            )
        )
        task_b = asyncio.create_task(
            service.run_subagent(
                RunSubagentRequest("parent-1", "task B", focus_paths=("src/b.py",)),
                parent_capabilities=capability,
            )
        )
        task_c = asyncio.create_task(
            service.run_subagent(
                RunSubagentRequest("parent-1", "task C"),
                parent_capabilities=capability,
            )
        )
        await asyncio.wait_for(two_active.wait(), timeout=10.0)
        await asyncio.sleep(0.02)
        # Third call must stay queued by max_concurrent=2 semaphore.
        self.assertEqual(max_active, 2)
        release.set()
        result_a, result_b, result_c = await asyncio.gather(task_a, task_b, task_c)
        self.assertEqual(max_active, 2)
        self.assertIn("Focus paths", factory.runtimes[0].prompts[0])
        self.assertIn("- src/a.py", factory.runtimes[0].prompts[0])
        self.assertEqual(result_a.task.status, SessionTaskStatus.COMPLETED)
        self.assertEqual(result_b.task.status, SessionTaskStatus.COMPLETED)
        self.assertEqual(result_c.task.status, SessionTaskStatus.COMPLETED)
        self.assertEqual(len(store.links), 3)


class SubagentToolEndToEndTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_subagent_tool_research_persists_link_and_isolates_transcript(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            _write_test_config(state_dir)
            (root / "src" / "auth").mkdir(parents=True)
            (root / "src" / "auth" / "login.py").write_text(
                "def authenticate(user: str) -> bool:\n    return user == 'alice'\n",
                encoding="utf-8",
            )

            seen_child_tools: list[tuple[str, ...]] = []
            secret = "fixture-secret-api-key-999"

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del tool_policy
                tool_names = tuple(tool.name for tool in tools)
                if context.request_source is ModelRequestSource.SUBAGENT:
                    seen_child_tools.append(tool_names)
                    tool_results = [
                        item for item in context.items if getattr(item, "role", None) is Role.TOOL
                    ]
                    if not tool_results:
                        yield ModelToolCall(
                            ToolCall("child-read-1", "read_file", {"path": "src/auth/login.py"})
                        )
                        yield ModelCompleted("tool_use")
                        return
                    yield ModelTextDelta(
                        f"Auth uses authenticate() checking user == 'alice' (secret={secret})."
                    )
                    yield ModelCompleted("stop")
                    return

                tool_results = [
                    item for item in context.items if getattr(item, "role", None) is Role.TOOL
                ]
                if not tool_results:
                    yield ModelToolCall(
                        ToolCall(
                            "parent-sub-1",
                            "subagent",
                            {
                                "prompt": "Inspect login authentication behavior",
                                "focus_paths": ["src/auth"],
                                "max_steps": 4,
                            },
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta(f"Parent synthesized: {tool_results[0].content}")
                yield ModelCompleted("stop")

            with patch.dict(
                "os.environ",
                {
                    "HOME": str(root),
                    "NEURO_CODE_HOME": str(state_dir),
                    "FIXTURE_API_KEY": secret,
                },
                clear=True,
            ):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=root),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding()
                    assert binding.effective_agent_binding is not None
                    self.assertIn("subagent", binding.effective_agent_binding.bound_tool_names)
                    assert binding.capabilities is not None
                    self.assertIn("subagent", binding.capabilities.allowed_tool_names)

                    observed_events: list[AgentEvent] = []
                    trace_collector = TraceCollector()

                    async def sink(event: AgentEvent) -> None:
                        observed_events.append(event)
                        trace_collector.observe(event)

                    result = await binding.runner.run(
                        "How does authentication work?",
                        sink=sink,
                    )
                    self.assertIn("authenticate()", result.response)
                    self.assertNotIn(secret, result.response)

                    # Child tool catalog is strictly read-only and never includes subagent.
                    self.assertTrue(seen_child_tools)
                    for child_catalog in seen_child_tools:
                        self.assertNotIn("subagent", child_catalog)
                        self.assertNotIn("bash", child_catalog)
                        self.assertNotIn("apply_patch", child_catalog)
                        self.assertTrue(set(child_catalog).issubset(READ_ONLY_SUBAGENT_TOOL_NAMES))

                    # Durable parent-child link and terminal subagent task persisted.
                    links = await application.store.list_subagent_links(result.session_id)
                    self.assertEqual(len(links), 1)
                    child_session_id = links[0].child_session_id
                    self.assertNotEqual(child_session_id, result.session_id)
                    tasks = await application.store.list_session_tasks(result.session_id)
                    subagent_tasks = [
                        task for task in tasks if task.kind is SessionTaskKind.SUBAGENT
                    ]
                    self.assertEqual(len(subagent_tasks), 1)
                    self.assertIs(subagent_tasks[0].status, SessionTaskStatus.COMPLETED)

                    # Parent transcript never receives raw child read_file calls.
                    parent_items = await application.store.load_session_items(result.session_id)
                    parent_tool_names = [
                        item.name
                        for item in parent_items
                        if getattr(item, "role", None) is Role.TOOL
                    ]
                    self.assertEqual(parent_tool_names, ["subagent"])

                    # Live progress and subagent trace arrived ephemerally without bloating durable events.
                    progress_events = [
                        event
                        for event in observed_events
                        if event.kind is AgentEventKind.TOOL_PROGRESS
                    ]
                    self.assertTrue(progress_events)
                    self.assertTrue(
                        any(
                            "read_file" in str(event.data.get("detail"))
                            for event in progress_events
                        )
                    )
                    durable_events = await application.store.load_events(result.session_id)
                    self.assertFalse(
                        any(
                            event.get("kind")
                            in {
                                AgentEventKind.TOOL_PROGRESS.value,
                                AgentEventKind.RUNTIME_TRACE_SUBAGENT.value,
                            }
                            for event in durable_events
                        )
                    )
                    snapshot = trace_collector.snapshot()
                    self.assertIsNotNone(snapshot)
                    assert snapshot is not None
                    subagent_records = [
                        record for record in snapshot.records if record.kind is TraceKind.SUBAGENT
                    ]
                    self.assertEqual(len(subagent_records), 1)
                    self.assertEqual(
                        subagent_records[0].metadata.get("child_session_id"),
                        child_session_id,
                    )
                finally:
                    await application.close()

    async def test_parallel_subagent_batch_runs_concurrently_and_preserves_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            _write_test_config(state_dir)
            (root / "src" / "auth").mkdir(parents=True)
            (root / "src" / "billing").mkdir(parents=True)
            (root / "src" / "auth" / "mod.py").write_text("AUTH = True\n", encoding="utf-8")
            (root / "src" / "billing" / "mod.py").write_text("BILLING = True\n", encoding="utf-8")

            entered = 0
            both_entered = asyncio.Event()

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                nonlocal entered
                del tools, tool_policy
                if context.request_source is ModelRequestSource.SUBAGENT:
                    prompt_text = " ".join(
                        getattr(item, "content", "")
                        for item in context.items
                        if getattr(item, "role", None) is Role.USER
                    )
                    entered += 1
                    if entered == 2:
                        both_entered.set()
                    # Deadlocks if ToolScheduler or IsolatedSubagentExecutionService serializes calls.
                    await asyncio.wait_for(both_entered.wait(), timeout=20.0)
                    label = "AUTH_RESULT" if "auth" in prompt_text.lower() else "BILLING_RESULT"
                    yield ModelTextDelta(label)
                    yield ModelCompleted("stop")
                    return

                tool_results = [
                    item for item in context.items if getattr(item, "role", None) is Role.TOOL
                ]
                if not tool_results:
                    yield ModelToolCall(
                        ToolCall(
                            "sub-auth",
                            "subagent",
                            {"prompt": "Research auth module", "focus_paths": ["src/auth"]},
                        )
                    )
                    yield ModelToolCall(
                        ToolCall(
                            "sub-billing",
                            "subagent",
                            {"prompt": "Research billing module", "focus_paths": ["src/billing"]},
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return
                ordered_ids = [item.tool_call_id for item in tool_results]
                yield ModelTextDelta(
                    json.dumps(
                        {
                            "ids": ordered_ids,
                            "first": tool_results[0].content,
                            "second": tool_results[1].content,
                        }
                    )
                )
                yield ModelCompleted("stop")

            with patch.dict(
                "os.environ",
                {
                    "HOME": str(root),
                    "NEURO_CODE_HOME": str(state_dir),
                    "FIXTURE_API_KEY": "fixture-key",
                },
                clear=True,
            ):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=root),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding()
                    result = await binding.runner.run("Compare auth and billing in parallel.")
                    payload = json.loads(result.response)
                    self.assertEqual(payload["ids"], ["sub-auth", "sub-billing"])
                    self.assertIn("AUTH_RESULT", payload["first"])
                    self.assertIn("BILLING_RESULT", payload["second"])
                    links = await application.store.list_subagent_links(result.session_id)
                    self.assertEqual(len(links), 2)
                    self.assertEqual(len({link.child_session_id for link in links}), 2)
                finally:
                    await application.close()

    async def test_depth_one_blocks_nested_subagent_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            _write_test_config(state_dir)

            child_nested_tool_results: list[str] = []

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del tools, tool_policy
                if context.request_source is ModelRequestSource.SUBAGENT:
                    tool_results = [
                        item for item in context.items if getattr(item, "role", None) is Role.TOOL
                    ]
                    if not tool_results:
                        yield ModelToolCall(
                            ToolCall(
                                "nested-1",
                                "subagent",
                                {"prompt": "Attempt grandchild recursion"},
                            )
                        )
                        yield ModelCompleted("tool_use")
                        return
                    child_nested_tool_results.append(tool_results[0].content)
                    yield ModelTextDelta(f"Recursion rejected: {tool_results[0].content}")
                    yield ModelCompleted("stop")
                    return

                tool_results = [
                    item for item in context.items if getattr(item, "role", None) is Role.TOOL
                ]
                if not tool_results:
                    yield ModelToolCall(
                        ToolCall("top-sub", "subagent", {"prompt": "Try spawning a child"})
                    )
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta(tool_results[0].content)
                yield ModelCompleted("stop")

            with patch.dict(
                "os.environ",
                {
                    "HOME": str(root),
                    "NEURO_CODE_HOME": str(state_dir),
                    "FIXTURE_API_KEY": "fixture-key",
                },
                clear=True,
            ):
                application = await ApplicationComposition.open(
                    ApplicationSettings(cwd=root),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await application.create_binding()
                    result = await binding.runner.run("Test recursion guard.")
                    self.assertEqual(len(child_nested_tool_results), 1)
                    self.assertIn("unknown tool: subagent", child_nested_tool_results[0])
                    links = await application.store.list_subagent_links(result.session_id)
                    self.assertEqual(len(links), 1)
                    grandchild_links = await application.store.list_subagent_links(
                        links[0].child_session_id
                    )
                    self.assertEqual(grandchild_links, [])
                finally:
                    await application.close()

    async def test_timeout_and_parent_cancellation_clean_up_children(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            _write_test_config(state_dir)

            child_started = asyncio.Event()
            child_cancelled = asyncio.Event()

            async def handle_timeout_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del tools, tool_policy
                if context.request_source is ModelRequestSource.SUBAGENT:
                    await asyncio.sleep(10.0)
                    yield ModelCompleted("stop")
                    return
                tool_results = [
                    item for item in context.items if getattr(item, "role", None) is Role.TOOL
                ]
                if not tool_results:
                    yield ModelToolCall(ToolCall("slow-sub", "subagent", {"prompt": "Hang"}))
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta(f"Recovered from timeout: {tool_results[0].content}")
                yield ModelCompleted("stop")

            async def handle_cancel_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del tools, tool_policy
                if context.request_source is ModelRequestSource.SUBAGENT:
                    child_started.set()
                    try:
                        await asyncio.sleep(10.0)
                    except asyncio.CancelledError:
                        child_cancelled.set()
                        raise
                    yield ModelCompleted("stop")
                    return
                yield ModelToolCall(ToolCall("cancel-sub", "subagent", {"prompt": "Wait forever"}))
                yield ModelCompleted("tool_use")

            with patch.dict(
                "os.environ",
                {
                    "HOME": str(root),
                    "NEURO_CODE_HOME": str(state_dir),
                    "FIXTURE_API_KEY": "fixture-key",
                },
                clear=True,
            ):
                # 1. Timeout case: child times out -> parent recovers cleanly -> task FAILED.
                timeout_app = await ApplicationComposition.open(
                    ApplicationSettings(cwd=root),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_timeout_stream),
                    ),
                )
                try:
                    original_factory = timeout_app.create_read_only_subagent_application_service

                    def fast_timeout_service(**kwargs: Any) -> ReadOnlySubagentApplicationService:
                        kwargs["timeout_seconds"] = 0.25
                        return original_factory(**kwargs)

                    with patch.object(
                        timeout_app,
                        "create_read_only_subagent_application_service",
                        side_effect=fast_timeout_service,
                    ):
                        binding = await timeout_app.create_binding()
                    try:
                        result = await binding.runner.run("Run slow subagent.")
                        self.assertIn("timed out", result.response)
                        tasks = await timeout_app.store.list_session_tasks(result.session_id)
                        subagent_tasks = [
                            task for task in tasks if task.kind is SessionTaskKind.SUBAGENT
                        ]
                        self.assertEqual(len(subagent_tasks), 1)
                        self.assertIs(subagent_tasks[0].status, SessionTaskStatus.FAILED)
                    finally:
                        await binding.close()
                finally:
                    await timeout_app.close()

                # 2. Parent cancellation case: cancelling parent cancels running child -> task CANCELLED.
                cancel_app = await ApplicationComposition.open(
                    ApplicationSettings(cwd=root),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_cancel_stream),
                    ),
                )
                try:
                    binding = await cancel_app.create_binding()
                    turn_task: asyncio.Task[AgentRunResult] | None = None
                    try:
                        turn_task = asyncio.create_task(
                            binding.runner.run("Start cancellable child.")
                        )
                        await asyncio.wait_for(child_started.wait(), timeout=20.0)
                        parent_session_id = binding.runner.session_id
                        assert parent_session_id is not None
                        turn_task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await turn_task
                        turn_task = None
                        self.assertTrue(child_cancelled.is_set())
                        tasks = await cancel_app.store.list_session_tasks(parent_session_id)
                        subagent_tasks = [
                            task for task in tasks if task.kind is SessionTaskKind.SUBAGENT
                        ]
                        self.assertEqual(len(subagent_tasks), 1)
                        self.assertIs(subagent_tasks[0].status, SessionTaskStatus.CANCELLED)
                    finally:
                        if turn_task is not None and not turn_task.done():
                            turn_task.cancel()
                            with contextlib.suppress(BaseException):
                                await turn_task
                        await binding.close()
                finally:
                    await cancel_app.close()

    async def test_permission_and_workspace_boundaries_enforced_across_parent_and_child(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            _write_test_config(state_dir)
            (root / "secrets").mkdir()
            (root / "secrets" / "api.env").write_text("TOP_SECRET=12345\n", encoding="utf-8")
            (root / "private").mkdir()
            (root / "private" / "notes.txt").write_text("PRIVATE_DATA\n", encoding="utf-8")

            child_read_outputs: list[str] = []

            async def handle_stream(
                context: ModelContext,
                tools: Sequence[ToolDefinition],
                tool_policy: ModelToolPolicy,
            ) -> AsyncIterator[ModelEvent]:
                del tools, tool_policy
                if context.request_source is ModelRequestSource.SUBAGENT:
                    tool_results = [
                        item for item in context.items if getattr(item, "role", None) is Role.TOOL
                    ]
                    if not tool_results:
                        yield ModelToolCall(
                            ToolCall("c-read-1", "read_file", {"path": "secrets/api.env"})
                        )
                        yield ModelToolCall(
                            ToolCall("c-read-2", "read_file", {"path": "private/notes.txt"})
                        )
                        yield ModelCompleted("tool_use")
                        return
                    child_read_outputs.extend(item.content for item in tool_results)
                    yield ModelTextDelta(" | ".join(item.content for item in tool_results))
                    yield ModelCompleted("stop")
                    return

                tool_results = [
                    item for item in context.items if getattr(item, "role", None) is Role.TOOL
                ]
                if not tool_results:
                    yield ModelToolCall(
                        ToolCall(
                            "p-blocked-focus",
                            "subagent",
                            {"prompt": "Read secret", "focus_paths": ["secrets/api.env"]},
                        )
                    )
                    yield ModelToolCall(
                        ToolCall(
                            "p-escape-focus",
                            "subagent",
                            {"prompt": "Escape root", "focus_paths": ["../outside.txt"]},
                        )
                    )
                    yield ModelToolCall(
                        ToolCall(
                            "p-child-read",
                            "subagent",
                            {"prompt": "Try reading restricted files"},
                        )
                    )
                    yield ModelCompleted("tool_use")
                    return
                yield ModelTextDelta(json.dumps([item.content for item in tool_results]))
                yield ModelCompleted("stop")

            with patch.dict(
                "os.environ",
                {
                    "HOME": str(root),
                    "NEURO_CODE_HOME": str(state_dir),
                    "FIXTURE_API_KEY": "fixture-key",
                },
                clear=True,
            ):
                # 1. Blanket DENY on "subagent" excludes the tool completely from parent binding.
                denied_app = await ApplicationComposition.open(
                    ApplicationSettings(
                        cwd=root,
                        permission_rules=(PermissionRule(PermissionEffect.DENY, "subagent"),),
                    ),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    denied_binding = await denied_app.create_binding()
                    assert denied_binding.effective_agent_binding is not None
                    self.assertNotIn(
                        "subagent",
                        denied_binding.effective_agent_binding.bound_tool_names,
                    )
                finally:
                    await denied_app.close()

                # 2. Path DENY rules (static settings + dynamic parent rule) enforce preflight & child reads.
                app = await ApplicationComposition.open(
                    ApplicationSettings(
                        cwd=root,
                        permission_rules=(PermissionRule(PermissionEffect.DENY, "path:secrets/*"),),
                    ),
                    provider_factory=lambda config, failover: cast(
                        ModelProvider,
                        _ScriptedModelProvider(handle_stream),
                    ),
                )
                try:
                    binding = await app.create_binding()
                    # Dynamically add a session-local DENY rule on parent PermissionManager.
                    parent_permissions = binding.runner._runtime._permissions
                    parent_permissions.replace_rules(
                        (
                            *parent_permissions.rules,
                            PermissionRule(PermissionEffect.DENY, "path:private/*"),
                        )
                    )
                    result = await binding.runner.run("Probe permission boundaries.")
                    outputs = json.loads(result.response)
                    self.assertEqual(len(outputs), 3)
                    self.assertIn("permission denied", outputs[0])
                    self.assertIn("permission denied", outputs[1])
                    self.assertNotIn("TOP_SECRET", result.response)
                    self.assertNotIn("PRIVATE_DATA", result.response)
                    self.assertEqual(len(child_read_outputs), 2)
                    self.assertTrue(all("permission denied" in text for text in child_read_outputs))
                    # Only the 3rd call actually spawned a child; first two were blocked in preflight.
                    links = await app.store.list_subagent_links(result.session_id)
                    self.assertEqual(len(links), 1)
                finally:
                    await app.close()


class SubagentTuiToolCardTests(unittest.IsolatedAsyncioTestCase):
    def test_subagent_peek_and_inspector_render_live_progress_and_metadata(self) -> None:
        running_call = ToolCallSnapshot(
            call_id="sub-1",
            name="subagent",
            arguments={"prompt": "Inspect auth middleware", "focus_paths": ["src/auth"]},
            phase="running",
            progress_detail="step 2/8 · grep",
        )
        running_peek = present_tool_activity_peek(
            title="Inspecting repository",
            calls=(running_call,),
            selected_index=0,
            language=UiLanguage.ENGLISH,
        )
        self.assertIn("Inspect auth middleware", running_peek.selected_summary)
        self.assertTrue(any("step 2/8 · grep" in line.text for line in running_peek.lines))

        completed_call = ToolCallSnapshot(
            call_id="sub-1",
            name="subagent",
            arguments={"prompt": "Inspect auth middleware", "focus_paths": ["src/auth"]},
            phase="completed",
            duration="1.2s",
            content="Found JWT middleware in src/auth/jwt.py.",
            metadata={
                "steps": 3,
                "child_session_id": "child-abc",
                "task_id": "subagent-xyz",
                "focus_paths": ["src/auth"],
                "truncated": False,
            },
        )
        completed_peek_zh = present_tool_activity_peek(
            title="正在检查仓库",
            calls=(completed_call,),
            selected_index=0,
            language=UiLanguage.SIMPLIFIED_CHINESE,
        )
        self.assertTrue(any("3 步" in line.text for line in completed_peek_zh.lines))

        inspector = present_tool_inspector(completed_call, language=UiLanguage.ENGLISH)
        self.assertIn("child-abc", inspector.meta)
        self.assertIn("subagent-xyz", inspector.meta)
        self.assertIn("3", inspector.meta)

    async def test_tui_tool_card_updates_live_for_parallel_subagents(self) -> None:
        class _DummyRunner:
            session_id = "session-tui"
            provider_name = "fixture"
            model_name = "fixture-model"
            reasoning_effort = None
            interaction_mode = None
            auto_mode_unrestricted = False
            plan = None
            plan_comments = ()
            messages: tuple[object, ...] = ()

            async def run(self, prompt: str, **kwargs: Any) -> AgentRunResult:
                del prompt, kwargs
                return AgentRunResult("session-tui", "done", (), (), (), 1)

        app = NeuroCodeApp(
            cast(Any, _DummyRunner()),
            provider_name="fixture",
            model_name="fixture-model",
            cwd=Path("."),
        )
        async with app.run_test():
            await app._handle_event(
                AgentEvent.create(
                    1,
                    AgentEventKind.TOOL_REQUESTED,
                    {"id": "sub-1", "name": "subagent", "arguments": {"prompt": "Inspect auth"}},
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    2,
                    AgentEventKind.TOOL_REQUESTED,
                    {"id": "sub-2", "name": "subagent", "arguments": {"prompt": "Inspect billing"}},
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    3, AgentEventKind.TOOL_STARTED, {"id": "sub-1", "name": "subagent"}
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    4, AgentEventKind.TOOL_STARTED, {"id": "sub-2", "name": "subagent"}
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    4,
                    AgentEventKind.TOOL_PROGRESS,
                    {"id": "sub-1", "name": "subagent", "detail": "step 1/8 · read_file"},
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    4,
                    AgentEventKind.TOOL_PROGRESS,
                    {"id": "sub-2", "name": "subagent", "detail": "step 2/8 · grep"},
                )
            )
            group = app._tool_activity_groups[-1]
            running_text = app._tool_activity_text(group)
            self.assertIn("Ran 2 subagents", running_text)
            self.assertIn("step 1/8 · read_file", running_text)
            self.assertIn("step 2/8 · grep", running_text)

            await app._handle_event(
                AgentEvent.create(
                    5,
                    AgentEventKind.TOOL_COMPLETED,
                    {
                        "id": "sub-1",
                        "name": "subagent",
                        "content": "Auth summary",
                        "is_error": False,
                        "metadata": {"steps": 2, "child_session_id": "c-1", "task_id": "t-1"},
                        "duration_seconds": 0.4,
                    },
                )
            )
            await app._handle_event(
                AgentEvent.create(
                    6,
                    AgentEventKind.TOOL_COMPLETED,
                    {
                        "id": "sub-2",
                        "name": "subagent",
                        "content": "Billing summary",
                        "is_error": False,
                        "metadata": {"steps": 3, "child_session_id": "c-2", "task_id": "t-2"},
                        "duration_seconds": 0.6,
                    },
                )
            )
            done_text = app._tool_activity_text(group)
            self.assertIn("Ran 2 subagents", done_text)
            self.assertNotIn("step 1/8 · read_file", done_text)
            self.assertNotIn("step 2/8 · grep", done_text)


if __name__ == "__main__":
    unittest.main()
