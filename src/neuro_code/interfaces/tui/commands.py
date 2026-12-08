"""Single source of truth for TUI slash commands, aliases, and completions.

TUI 斜杠命令、别名与补全元数据的唯一真值源.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SlashCompletion:
    value: str
    display: str


@dataclass(frozen=True, slots=True)
class SlashCommandSpec:
    name: str
    canonical: str | None = None
    parameter: str | None = None
    choices: tuple[str, ...] = ()

    @property
    def canonical_name(self) -> str:
        return self.canonical or self.name

    @property
    def base(self) -> str:
        return f"/{self.name}"

    @property
    def syntax(self) -> str:
        if self.parameter is None:
            return self.base
        return f"{self.base} {self.parameter}"


SLASH_COMMANDS: tuple[SlashCommandSpec, ...] = (
    SlashCommandSpec("help"),
    SlashCommandSpec("status"),
    SlashCommandSpec("trace", parameter="export", choices=("export",)),
    SlashCommandSpec("compact"),
    SlashCommandSpec("context", canonical="compact"),
    SlashCommandSpec("provider", canonical="model", parameter="PROFILE"),
    SlashCommandSpec("model", parameter="PROFILE"),
    SlashCommandSpec(
        "effort", parameter="LEVEL", choices=("low", "medium", "high", "xhigh", "max")
    ),
    SlashCommandSpec(
        "reasoning",
        canonical="effort",
        parameter="LEVEL",
        choices=("low", "medium", "high", "xhigh", "max"),
    ),
    SlashCommandSpec("mode", parameter="MODE", choices=("normal", "accept-edits", "plan", "auto")),
    SlashCommandSpec("plan", parameter="DESCRIPTION"),
    SlashCommandSpec("view-plan"),
    SlashCommandSpec("show-plan", canonical="view-plan"),
    SlashCommandSpec("comment-plan", parameter="STEP COMMENT"),
    SlashCommandSpec("plan-comment", canonical="comment-plan", parameter="STEP COMMENT"),
    SlashCommandSpec("execute-plan"),
    SlashCommandSpec("run-plan", canonical="execute-plan"),
    SlashCommandSpec("schedule-plan"),
    SlashCommandSpec("queue-plan", canonical="schedule-plan"),
    SlashCommandSpec("sessions", parameter="QUERY"),
    SlashCommandSpec("resume", parameter="SESSION_ID"),
    SlashCommandSpec("attach", parameter="PATH"),
    SlashCommandSpec("recover", parameter="ACTION", choices=("inspect", "abandon", "retry")),
    SlashCommandSpec("undo"),
    SlashCommandSpec("rename", parameter="TITLE"),
    SlashCommandSpec("title", canonical="rename", parameter="TITLE"),
    SlashCommandSpec("tasks"),
    SlashCommandSpec("view-task", parameter="TASK_ID"),
    SlashCommandSpec("run-task", parameter="TASK_ID"),
    SlashCommandSpec("subagent", parameter="PROMPT"),
    SlashCommandSpec("subagents", parameter="ACTION TASK_ID", choices=("resume", "fork", "delete")),
    SlashCommandSpec("auto-wake", parameter="on|off", choices=("on", "off")),
    SlashCommandSpec("autowake", canonical="auto-wake", parameter="on|off", choices=("on", "off")),
    SlashCommandSpec("settings"),
    SlashCommandSpec("setting", canonical="settings"),
    SlashCommandSpec("cancel"),
    SlashCommandSpec("clear"),
    SlashCommandSpec("quit"),
    SlashCommandSpec("exit", canonical="quit"),
)

_CANONICAL_COMMAND_BY_NAME: dict[str, str] = {
    spec.name: spec.canonical_name for spec in SLASH_COMMANDS
}


def canonical_slash_command(name: str) -> str | None:
    """Resolve a slash command or alias to its canonical command name."""

    return _CANONICAL_COMMAND_BY_NAME.get(name.casefold())


def slash_completions(
    value: str,
    *,
    provider_names: tuple[str, ...] = (),
) -> tuple[SlashCompletion, ...]:
    """Return deterministic slash-command completions for the current draft.

    返回当前草稿的确定性斜杠命令补全结果."""

    if not value.startswith("/") or "\n" in value or "\r" in value:
        return ()
    normalized = value.casefold()
    command_matches = tuple(
        command for command in SLASH_COMMANDS if command.base.startswith(normalized)
    )
    exact = next((command for command in command_matches if command.base == normalized), None)
    if command_matches and (exact is None or exact.parameter is None):
        return tuple(SlashCompletion(command.base, command.syntax) for command in command_matches)

    command_name, separator, argument = normalized.partition(" ")
    command = next((item for item in SLASH_COMMANDS if item.base == command_name), None)
    if command is None or command.parameter is None:
        return ()

    choices = provider_names if command.canonical_name == "model" else command.choices
    if choices:
        prefix = argument if separator else ""
        matches = tuple(choice for choice in choices if choice.casefold().startswith(prefix))
        return tuple(
            SlashCompletion(f"{command.base} {choice}", f"{command.base} {choice}")
            for choice in matches
        )

    if separator and argument:
        return ()
    return (SlashCompletion(f"{command.base} ", command.syntax),)


__all__ = [
    "SLASH_COMMANDS",
    "SlashCommandSpec",
    "SlashCompletion",
    "canonical_slash_command",
    "slash_completions",
]
