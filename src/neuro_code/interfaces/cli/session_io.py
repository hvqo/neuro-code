"""Export command handler for persisted sessions.

持久化 session 的导出命令处理器.

The application session services own persistence semantics; this adapter owns
only file/stdout selection and the established CLI projections.
"""

from __future__ import annotations

import argparse
import json

from neuro_code.application.sessions.service import (
    ExportSessionRequest,
    SessionApplicationService,
)
from neuro_code.interfaces.cli.contracts import CliServices
from neuro_code.interfaces.cli.serialization import render_session_markdown


async def export_session(args: argparse.Namespace, services: CliServices) -> int:
    config = services.load_config(args.cwd)
    store = await services.create_session_store(config)
    exported = await SessionApplicationService(store).export_session(
        ExportSessionRequest(args.session_id, include_events=args.format == "json")
    )
    summary = exported.snapshot.summary
    items = exported.snapshot.items
    messages = exported.snapshot.messages
    if args.format == "json":
        content = (
            json.dumps(
                {
                    "schema_version": 4,
                    "session": summary.to_dict(),
                    "messages": [message.to_dict() for message in messages],
                    "conversation_items": [item.to_dict() for item in items],
                    "events": [dict(event) for event in exported.events],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        content = render_session_markdown(items)
    if args.output is None:
        print(content, end="")
    else:
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8")
        print(output)
    return 0


__all__ = ["export_session"]
