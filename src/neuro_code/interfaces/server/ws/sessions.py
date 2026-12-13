"""WebSocket handlers for real-time session events, approvals, and user input."""

from __future__ import annotations

import json

from aiohttp import WSMsgType, web
from pydantic import ValidationError

from neuro_code.interfaces.server.routes.common import API_PREFIX, get_runtime
from neuro_code.interfaces.server.schemas import (
    CLIENT_COMMAND_ADAPTER,
    ApprovalResponseCommand,
    CancelClientCommand,
    ErrorEventPayload,
    PingClientCommand,
    PongPayload,
    PromptClientCommand,
    ServerEventType,
    UserInputResponseCommand,
)


def _accepted_ws_protocols(request: web.Request) -> tuple[str, ...]:
    header = request.headers.get("Sec-WebSocket-Protocol")
    if not header:
        return ()
    protocols = [entry.strip() for entry in header.split(",") if entry.strip()]
    return tuple(protocols)


async def session_ws_handler(request: web.Request) -> web.StreamResponse:
    """Handle bidirectional WebSocket stream for one persisted session."""

    runtime = get_runtime(request)
    session_id = request.match_info["session_id"]
    controller = await runtime.get_session_controller(session_id)

    ws = web.WebSocketResponse(
        heartbeat=30.0,
        protocols=_accepted_ws_protocols(request),
    )
    await ws.prepare(request)
    controller.add_subscriber(ws)
    try:
        async for message in ws:
            if message.type == WSMsgType.TEXT:
                try:
                    raw = json.loads(message.data)
                    command = CLIENT_COMMAND_ADAPTER.validate_python(raw)
                except (json.JSONDecodeError, ValidationError):
                    await controller.send_to(
                        ws,
                        ServerEventType.ERROR,
                        ErrorEventPayload(
                            code="invalid_command",
                            message="invalid WebSocket client command payload",
                        ).model_dump(mode="json"),
                    )
                    continue

                if isinstance(command, PingClientCommand):
                    await controller.send_to(
                        ws,
                        ServerEventType.PONG,
                        PongPayload().model_dump(mode="json"),
                    )
                elif isinstance(command, PromptClientCommand):
                    await controller.start_prompt(
                        command.text,
                        attachment_paths=[item.path for item in command.attachments],
                        attachment_names=[item.filename for item in command.attachments],
                        reply_ws=ws,
                    )
                elif isinstance(command, CancelClientCommand):
                    await controller.cancel_turn()
                elif isinstance(command, ApprovalResponseCommand):
                    resolved = await controller.resolve_approval(
                        command.approval_id,
                        command.decision,
                        reason=command.reason,
                        scope_candidate_id=command.scope_candidate_id,
                    )
                    if not resolved:
                        await controller.send_to(
                            ws,
                            ServerEventType.ERROR,
                            ErrorEventPayload(
                                code="unknown_approval",
                                message="approval request is unknown or already resolved",
                            ).model_dump(mode="json"),
                        )
                elif isinstance(command, UserInputResponseCommand):
                    resolved = await controller.resolve_user_input(
                        command.request_id,
                        answer=command.answer,
                        selected_option=command.selected_option,
                    )
                    if not resolved:
                        await controller.send_to(
                            ws,
                            ServerEventType.ERROR,
                            ErrorEventPayload(
                                code="unknown_user_input",
                                message="user input request is unknown or already resolved",
                            ).model_dump(mode="json"),
                        )
            elif message.type in {WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED}:
                break
    finally:
        await controller.remove_subscriber(ws)
    return ws


def register_session_ws_routes(app: web.Application) -> None:
    app.router.add_get(f"{API_PREFIX}/ws/sessions/{{session_id}}", session_ws_handler)


__all__ = ["register_session_ws_routes", "session_ws_handler"]
