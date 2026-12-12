"""Process-local handles for cancelling only the linked isolated child."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Coroutine
from typing import Any

from neuro_code.domain.session_tasks import SubagentLink
from neuro_code.shared.redaction import redact_sensitive_text


class SubagentRuns:
    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        self._active: dict[SubagentLink, asyncio.Task[Any]] = {}
        self._previews: OrderedDict[SubagentLink, tuple[str, str]] = OrderedDict()
        self._secrets = secrets

    def preview(self, link: SubagentLink) -> tuple[str, str]:
        return self._previews.get(link, ("", ""))

    def remember(self, link: SubagentLink, prompt: str, result: str = "") -> None:
        self._previews[link] = (
            redact_sensitive_text(prompt, explicit_values=self._secrets)[:240],
            redact_sensitive_text(result, explicit_values=self._secrets)[:2048],
        )
        self._previews.move_to_end(link)
        if len(self._previews) > 256:
            self._previews.popitem(last=False)

    async def run[T](self, link: SubagentLink, child: Coroutine[Any, Any, T]) -> T:
        task = asyncio.create_task(child)
        self._active[link] = task
        try:
            return await task
        finally:
            self._active.pop(link, None)

    def can_cancel(self, link: SubagentLink) -> bool:
        task = self._active.get(link)
        return task is not None and not task.done() and not task.cancelling()

    def cancel(self, link: SubagentLink) -> bool:
        return self.can_cancel(link) and self._active[link].cancel()
