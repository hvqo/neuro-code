"""Server-owned PTYs. WebSocket attachments may come and go independently."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from aiohttp import web

from neuro_code.application.ports.terminal import InteractiveTerminalSession
from neuro_code.interfaces.server.schemas import TerminalSummary
from neuro_code.shared.errors import TerminalError

MAX_RUNNING = 8
MAX_EXITED = 32


@dataclass
class ManagedTerminal:
    session: InteractiveTerminalSession
    root: Path
    summary: TerminalSummary
    sockets: set[web.WebSocketResponse] = field(default_factory=set)
    watcher: asyncio.Task[None] | None = None

    def exited(self, code: int) -> None:
        self.summary = self.summary.model_copy(update={"status": "exited", "exit_code": code})

    async def watch_exit(self) -> None:
        try:
            code = await self.session.wait()
            if code is not None:
                self.exited(code)
                # Attached pumps must first drain the last buffered bytes.
                if not self.sockets:
                    await self.session.close()
        except TerminalError:
            # Still counted against admission until explicitly closed.
            return

    async def close(self) -> None:
        if self.watcher and not self.watcher.done():
            if self.summary.status == "running":
                self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
        try:
            await self.session.close()
        finally:
            await asyncio.gather(
                *(socket.close() for socket in tuple(self.sockets)), return_exceptions=True
            )


class TerminalRegistry:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.entries: dict[str, ManagedTerminal] = {}
        self.closed = False

    async def admit(self) -> bool:
        # Caller holds lock through authorization, platform spawn and registration.
        exited = [key for key, item in self.entries.items() if item.summary.status == "exited"]
        for key in exited[:-MAX_EXITED]:
            await self.entries.pop(key).close()
        return (
            not self.closed
            and sum(item.summary.status == "running" for item in self.entries.values())
            < MAX_RUNNING
        )

    def add(self, item: ManagedTerminal) -> None:
        self.entries[item.session.session_id] = item
        item.watcher = asyncio.create_task(item.watch_exit())

    async def shutdown(self, root: Path | None = None) -> None:
        async with self.lock:
            if root is None:
                self.closed = True
            keys = [key for key, item in self.entries.items() if root is None or item.root == root]
            await asyncio.gather(
                *(self.entries.pop(key).close() for key in keys), return_exceptions=True
            )
