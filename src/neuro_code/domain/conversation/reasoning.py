"""Conversation reasoning-depth values and provider-neutral guidance.

定义会话推理深度值及与 Provider 无关的指引."""

from __future__ import annotations

from enum import StrEnum


class ReasoningEffort(StrEnum):
    """Provider-neutral review depth requested from the agent runtime.

    表示 Agent 运行时请求的、与 Provider 无关的审查深度."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"

    @property
    def glyph(self) -> str:
        return {
            ReasoningEffort.LOW: "○",
            ReasoningEffort.MEDIUM: "◐",
            ReasoningEffort.HIGH: "●",
            ReasoningEffort.XHIGH: "⬤",
            ReasoningEffort.MAX: "◆",
        }[self]

    @property
    def effective(self) -> ReasoningEffort:
        """Return the provider-compatible policy projection."""

        return self

    @property
    def provider_effort(self) -> ReasoningEffort:
        """Return the effort value passed to provider adapters."""

        return self


_GUIDANCE = {
    ReasoningEffort.LOW: (
        "Use low review depth: answer directly, keep repository exploration and "
        "verification to the minimum needed for correctness, and prefer the smallest "
        "safe change. Do not skip mandatory safety checks."
    ),
    ReasoningEffort.MEDIUM: (
        "Use medium review depth: inspect the relevant code path, perform routine "
        "self-review, and run focused verification appropriate for everyday development."
    ),
    ReasoningEffort.HIGH: (
        "Use high review depth: investigate non-trivial dependencies, verify the change "
        "carefully, and proactively check likely regressions before concluding."
    ),
    ReasoningEffort.XHIGH: (
        "Use extra-high review depth: explore difficult edge cases, challenge initial "
        "assumptions, perform multiple validation passes, and reconcile conflicting "
        "evidence before concluding."
    ),
    ReasoningEffort.MAX: (
        "Use maximum single-agent review depth: trace all relevant dependencies, "
        "inspect adversarial edge cases, challenge every plausible explanation, and run "
        "broad but bounded verification before concluding."
    ),
}


def reasoning_guidance(effort: ReasoningEffort) -> str:
    """Build an application-owned instruction without claiming native API support.

    构建由应用层拥有的指令,不声称 Provider 原生支持该能力."""

    if not isinstance(effort, ReasoningEffort):
        raise TypeError("effort must be a ReasoningEffort")
    return _GUIDANCE[effort]


__all__ = ["ReasoningEffort", "reasoning_guidance"]
