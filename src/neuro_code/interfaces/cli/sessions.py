"""Canonical execution boundary for the parsed CLI sessions command.

CLI sessions 命令已解析输入的规范执行边界.

This module owns request validation, application-service selection, command
execution, and presentation for the existing sessions command. Parser grammar
and top-level dispatch live in ``neuro_code.interfaces.cli.parser`` and
``neuro_code.interfaces.cli.dispatch``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from neuro_code.application.memory.compaction_runtime import (
    ContextCompactionCommandResult,
)
from neuro_code.application.ports.storage import SessionStore
from neuro_code.application.ports.tools import MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
from neuro_code.application.runtime.agent import AgentRunResult
from neuro_code.application.sessions.catalog import (
    ListSessionsRequest,
    SearchSessionsRequest,
    SessionCatalogApplicationService,
)
from neuro_code.application.sessions.lifecycle import (
    RenameSessionRequest,
    SessionLifecycleService,
)
from neuro_code.application.sessions.recovery import TurnRecoveryService
from neuro_code.application.settings import ApplicationSettings
from neuro_code.application.tools.service import (
    ListSessionToolOutputArtifactsRequest,
    ReadSessionToolOutputArtifactRequest,
    SessionToolOutputArtifactApplicationService,
)
from neuro_code.domain.workspace_undo import WorkspaceUndoReason, WorkspaceUndoResult
from neuro_code.interfaces.cli.serialization import (
    serialize_execution_record,
    serialize_session_search_page,
    serialize_tool_output_artifact,
    serialize_tool_output_artifact_read,
)
from neuro_code.shared.errors import ConfigurationError

if TYPE_CHECKING:
    from neuro_code.application.ports.configuration import AppConfig


class SessionCliRunner(Protocol):
    """Minimum runner surface required by compact and recovery retry."""

    async def compact_now(self) -> ContextCompactionCommandResult: ...

    async def retry_recovery(self, turn_id: str) -> AgentRunResult: ...


class SessionCliBinding(Protocol):
    """Minimum binding surface required by the sessions command."""

    @property
    def runner(self) -> SessionCliRunner: ...

    async def undo_workspace(self) -> WorkspaceUndoResult: ...


class SessionCliApplication(Protocol):
    """Minimum opened-application surface required by sessions commands."""

    async def config_for_session_resume(self, session_id: str) -> object: ...

    async def create_binding(
        self,
        *,
        resume_id: str | None = None,
    ) -> SessionCliBinding: ...

    async def close(self) -> None: ...


class SessionCliServices(Protocol):
    """Narrow bootstrap-provided service contract for session commands."""

    def load_config(self, cwd: Path | None) -> AppConfig: ...

    async def create_session_store(self, config: AppConfig) -> SessionStore: ...

    def create_tool_output_artifact_service(
        self,
        config: AppConfig,
        store: SessionStore,
    ) -> SessionToolOutputArtifactApplicationService: ...

    async def open_application(self, settings: ApplicationSettings) -> SessionCliApplication: ...


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False))


async def _open_store(
    args: argparse.Namespace,
    services: SessionCliServices,
) -> tuple[AppConfig, SessionStore]:
    config = services.load_config(args.cwd)
    return config, await services.create_session_store(config)


@asynccontextmanager
async def _open_resumed_binding(
    args: argparse.Namespace,
    services: SessionCliServices,
    session_id: str,
) -> AsyncIterator[SessionCliBinding]:
    application = await services.open_application(
        ApplicationSettings(cwd=args.cwd, resume_id=session_id)
    )
    try:
        await application.config_for_session_resume(session_id)
        yield await application.create_binding(resume_id=session_id)
    finally:
        await asyncio.shield(application.close())


async def _run_undo(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions undo requires a session ID")
    if (
        args.title is not None
        or args.action != "inspect"
        or args.limit != 50
        or args.offset != 0
        or args.include_content
        or args.max_bytes != MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
        or args.prune
        or args.reason != "explicit_user_resolution"
    ):
        raise ConfigurationError("sessions undo accepts only a session ID")
    async with _open_resumed_binding(args, services, args.query) as binding:
        result = await binding.undo_workspace()
    if args.json:
        _print_json(result.to_dict())
    elif result.restored:
        print("Workspace restored to the state before the latest turn.")
    elif result.reason is WorkspaceUndoReason.LIVE_MUTATOR:
        print("Workspace undo is unavailable while a live mutator is running.")
    elif result.reason is WorkspaceUndoReason.NO_CHECKPOINT:
        print("No workspace undo is available.")
    else:
        reason = result.reason.value if result.reason is not None else "unknown"
        print(f"Workspace undo is unavailable: {reason}.")
    return 0


async def _run_recover(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions recover requires a session ID")
    if (
        args.limit != 50
        or args.offset != 0
        or args.include_content
        or args.prune
        or args.max_bytes != MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
    ):
        raise ConfigurationError("sessions recover accepts only a session ID and recovery options")
    if args.action == "inspect":
        if args.title is not None:
            raise ConfigurationError("sessions recover inspect does not accept a turn ID")
        _, store = await _open_store(args, services)
        inspections = await TurnRecoveryService(store).inspect(args.query)
        rows = [inspection.to_dict() for inspection in inspections]
        if args.json:
            _print_json(rows)
        elif not rows:
            print("No turn recovery attempts found.")
        else:
            for row in rows:
                print(
                    f"{row['turn_id']}\t{row['status']}\t{row['last_stage']}\t"
                    f"input_reconstructable={str(row['input_reconstructable']).lower()}\t"
                    f"retry_available={str(row['retry_available']).lower()}\t"
                    f"abandon_available={str(row['abandon_available']).lower()}\t"
                    f"reason={row['reason']}"
                )
        return 0
    if args.title is None or not args.title.strip():
        raise ConfigurationError("sessions recover action requires a turn ID")
    if args.action == "abandon":
        _, store = await _open_store(args, services)
        abandoned = await TurnRecoveryService(store).abandon(
            args.query, args.title, reason=args.reason
        )
        payload = abandoned.to_dict()
        if args.json:
            _print_json(payload)
        else:
            print(f"Turn {args.title} is now {payload['status']}.")
        return 0
    if args.action == "retry":
        async with _open_resumed_binding(args, services, args.query) as binding:
            retry_result = await binding.runner.retry_recovery(args.title)
        payload = {
            "status": "retried",
            "session_id": retry_result.session_id,
            "steps": retry_result.steps,
        }
        if args.json:
            _print_json(payload)
        else:
            print(f"Turn {args.title} was explicitly retried.")
        return 0
    raise ConfigurationError(f"unsupported recovery action: {args.action}")


async def _run_compact(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions compact requires a session ID")
    if (
        args.title is not None
        or args.prune
        or args.include_content
        or args.offset != 0
        or args.limit != 50
        or args.action != "inspect"
        or args.max_bytes != MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
        or args.reason != "explicit_user_resolution"
    ):
        raise ConfigurationError("sessions compact accepts only a session ID")
    async with _open_resumed_binding(args, services, args.query) as binding:
        result = await binding.runner.compact_now()
    payload = {
        "status": result.status.value,
        "triggered": result.triggered,
        "compaction_id": result.compaction_id,
        "source_item_count": result.source_item_count,
        "candidate_item_count": result.candidate_item_count,
        "summary_tokens": result.summary_tokens,
        "summary_truncated": result.summary_truncated,
    }
    if args.json:
        _print_json(payload)
    else:
        suffix = f" ({result.compaction_id})" if result.compaction_id is not None else ""
        print(f"Context compaction: {result.status.value}{suffix}")
    return 0


async def _run_artifacts(args: argparse.Namespace, services: SessionCliServices) -> int:
    config, store = await _open_store(args, services)
    artifact_service = services.create_tool_output_artifact_service(config, store)
    if args.prune:
        if args.query is not None or args.title is not None:
            raise ConfigurationError("--prune cannot be combined with a session or artifact ID")
        if (
            args.limit != 50
            or args.offset != 0
            or args.include_content
            or args.max_bytes != MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
        ):
            raise ConfigurationError(
                "--limit, --offset, --include-content and --max-bytes are not valid with --prune"
            )
        prune_result = await artifact_service.prune_unreferenced()
        payload = {
            "deleted": prune_result.deleted_count,
            "preserved": prune_result.preserved_count,
        }
        if args.json:
            _print_json(payload)
        else:
            print(
                f"Pruned {prune_result.deleted_count} artifact(s); "
                f"preserved {prune_result.preserved_count}."
            )
        return 0
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions artifacts requires a session ID")
    if args.offset != 0 or args.include_content:
        raise ConfigurationError(
            "--offset and --include-content are not valid for sessions artifacts"
        )
    if args.title is None:
        references = await artifact_service.list(
            ListSessionToolOutputArtifactsRequest(args.query, limit=args.limit)
        )
        if args.max_bytes != MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES:
            raise ConfigurationError("--max-bytes requires an artifact ID for sessions artifacts")
        if args.json:
            _print_json([serialize_tool_output_artifact(reference) for reference in references])
        elif not references:
            print("No tool output artifacts found.")
        else:
            for reference in references:
                artifact = reference.artifact
                print(
                    f"{artifact.artifact_id}\t{artifact.byte_count} bytes\t"
                    f"truncated={str(artifact.truncated).lower()}\t"
                    f"event={reference.event_sequence}"
                )
        return 0

    if args.limit != 50:
        raise ConfigurationError("--limit is not valid when an artifact ID is provided")
    artifact_result = await artifact_service.read(
        ReadSessionToolOutputArtifactRequest(
            args.query,
            args.title,
            max_bytes=args.max_bytes,
        )
    )
    if args.json:
        _print_json(
            serialize_tool_output_artifact_read(
                artifact_result.artifact.artifact_id,
                artifact_result.content,
                artifact_result.read_truncated,
            )
        )
    else:
        print(
            artifact_result.content,
            end="" if artifact_result.content.endswith("\n") else "\n",
        )
        if artifact_result.read_truncated:
            print("[output truncated at the requested read limit]")
    return 0


async def _run_search(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.prune:
        raise ConfigurationError("--prune is only valid for sessions artifacts")
    if args.title is not None:
        raise ConfigurationError("sessions search accepts exactly one query")
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions search requires a non-empty query")
    _, store = await _open_store(args, services)
    page = await SessionCatalogApplicationService(store).search_sessions(
        SearchSessionsRequest(
            args.query,
            limit=args.limit,
            offset=args.offset,
            include_content=args.include_content,
        )
    )
    if args.json:
        _print_json(await serialize_session_search_page(page))
    elif not page.results:
        print("No matching sessions found.")
    else:
        for inspection in page.results:
            hit = inspection.hit
            session = hit.summary
            title = session.title or "New session"
            fields = ",".join(hit.matched_fields)
            print(
                f"{session.id}\t{session.updated_at.isoformat()}\t"
                f"{session.provider}/{session.model}\t{title}\tmatch={fields}"
            )
            if hit.snippet is not None:
                print(f"  {hit.snippet}")
    return 0


async def _run_rename(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.prune:
        raise ConfigurationError("--prune is only valid for sessions artifacts")
    if args.query is None or not args.query.strip():
        raise ConfigurationError("sessions rename requires a session ID")
    if args.title is None or not args.title.strip():
        raise ConfigurationError("sessions rename requires a non-empty title")
    if args.limit != 50 or args.offset != 0 or args.include_content:
        raise ConfigurationError(
            "--limit, --offset and --include-content are not valid for sessions rename"
        )
    _, store = await _open_store(args, services)
    summary = await SessionLifecycleService(store).rename_session(
        RenameSessionRequest(args.query, args.title)
    )
    if args.json:
        _print_json(summary.to_dict())
    else:
        print(f"Renamed session {summary.id} to {summary.title!r}.")
    return 0


async def _run_list(args: argparse.Namespace, services: SessionCliServices) -> int:
    if args.prune:
        raise ConfigurationError("--prune is only valid for sessions artifacts")
    if args.query is not None:
        raise ConfigurationError("sessions list does not accept a query")
    if args.title is not None:
        raise ConfigurationError("sessions list does not accept a title")
    if args.offset != 0 or args.include_content:
        raise ConfigurationError(
            "--offset and --include-content are only valid for sessions search"
        )
    _, store = await _open_store(args, services)
    inspections = await SessionCatalogApplicationService(store).list_sessions(
        ListSessionsRequest(args.limit)
    )
    if args.json:
        rows = [
            {
                **inspection.summary.to_dict(),
                "last_execution": serialize_execution_record(inspection.execution_record),
            }
            for inspection in inspections
        ]
        _print_json(rows)
    elif not inspections:
        print("No sessions found.")
    else:
        for inspection in inspections:
            session = inspection.summary
            print(
                f"{session.id}\t{session.updated_at.isoformat()}\t"
                f"{session.provider}/{session.model}\t"
                f"sandbox={session.sandbox_profile.value if session.sandbox_profile else 'legacy'}"
                f"\t{session.title or 'New session'}\t{session.cwd}"
            )
    return 0


_SessionActionHandler = Callable[[argparse.Namespace, SessionCliServices], Awaitable[int]]
_SESSION_ACTION_HANDLERS: dict[str, _SessionActionHandler] = {
    "undo": _run_undo,
    "recover": _run_recover,
    "compact": _run_compact,
    "artifacts": _run_artifacts,
    "search": _run_search,
    "rename": _run_rename,
    "list": _run_list,
}


async def run_sessions_command(args: argparse.Namespace, services: SessionCliServices) -> int:
    """Execute the already-parsed sessions command without owning parser state."""

    handler = _SESSION_ACTION_HANDLERS.get(args.session_action, _run_list)
    return await handler(args, services)


__all__ = [
    "SessionCliApplication",
    "SessionCliBinding",
    "SessionCliRunner",
    "SessionCliServices",
    "run_sessions_command",
]
