"""Canonical argparse grammar for the Neuro Code CLI.

Neuro Code CLI 的规范 argparse grammar.

This module owns command registration and argument defaults.  It does not
dispatch commands or construct concrete services.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from neuro_code import __version__
from neuro_code.application.execution_policy import ExecutionProfile
from neuro_code.application.ports.git_inspection import GitInspectionView
from neuro_code.application.ports.tools import MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES
from neuro_code.application.runtime.supervision import ExecutionControlMode
from neuro_code.application.sessions.subagent_lifecycle import SubagentRelationshipAction
from neuro_code.application.workflows.subagent import MAX_SUBAGENT_STEPS
from neuro_code.domain.conversation.reasoning import ReasoningEffort
from neuro_code.domain.sandbox.models import SandboxProfile

EXECUTION_CONTROL_CHOICES = {
    "finalize-terminal": ExecutionControlMode.FINALIZE_TERMINAL,
    "observe-only": ExecutionControlMode.OBSERVE_ONLY,
}


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-p", "--single", "--print", dest="prompt", metavar="PROMPT")
    parser.add_argument("--cwd", type=Path, help="working directory")
    parser.add_argument(
        "--attach",
        action="append",
        default=[],
        metavar="PATH",
        help="attach a file or image to the prompt (repeatable)",
    )
    parser.add_argument("-m", "--model", help="model name")
    parser.add_argument("--provider", help="provider profile name")
    parser.add_argument("--base-url", help="provider API base URL")
    parser.add_argument(
        "--no-failover",
        action="store_true",
        help="disable automatic provider failover for this run",
    )
    parser.add_argument(
        "--output-format",
        choices=("plain", "json", "jsonl"),
        default="plain",
    )
    parser.add_argument("--always-approve", "--yolo", action="store_true")
    parser.add_argument(
        "--sandbox",
        choices=tuple(profile.value for profile in SandboxProfile),
        help="OS sandbox profile for commands (off disables OS isolation)",
    )
    parser.add_argument("--allow", action="append", default=[], metavar="PATTERN")
    parser.add_argument("--deny", action="append", default=[], metavar="PATTERN")
    parser.add_argument(
        "--permissions-file",
        type=Path,
        help="load permission rules from a JSON file",
    )
    parser.add_argument(
        "--execution-profile",
        choices=tuple(profile.value for profile in ExecutionProfile),
        default=None,
        help="execution budget preset (normal or deep)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="maximum model calls per turn (overrides --execution-profile)",
    )
    parser.add_argument(
        "--execution-control",
        choices=tuple(EXECUTION_CONTROL_CHOICES),
        default="finalize-terminal",
        help="how to handle stopping when a turn reaches a terminal state",
    )
    parser.add_argument(
        "--effort",
        choices=tuple(effort.value for effort in ReasoningEffort),
        help="reasoning effort level (default: high)",
    )
    parser.add_argument("--resume", metavar="SESSION_ID", help="resume a saved session")
    parser.add_argument(
        "--verify-command",
        metavar="COMMAND",
        default=argparse.SUPPRESS,
        help="test or check command to run after code changes (for example, pytest)",
    )
    parser.add_argument(
        "--enable-interactive-terminals",
        action="store_true",
        default=False,
        help="expose interactive PTY terminal tools to the agent",
    )


def _add_acp_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--transport",
        choices=("stdio", "websocket"),
        default="stdio",
        help="ACP transport (default: stdio)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="WebSocket bind host")
    parser.add_argument("--port", type=int, default=0, help="WebSocket bind port")
    parser.add_argument("--cwd", type=Path, help="workspace directory")
    parser.add_argument("-m", "--model", help="model name")
    parser.add_argument("--provider", help="provider profile name")
    parser.add_argument("--base-url", help="provider API base URL")
    parser.add_argument(
        "--no-failover",
        action="store_true",
        help="disable automatic provider failover for this process",
    )
    parser.add_argument(
        "--sandbox",
        choices=tuple(profile.value for profile in SandboxProfile),
        help="OS sandbox profile for commands (off disables OS isolation)",
    )
    parser.add_argument("--allow", action="append", default=[], metavar="PATTERN")
    parser.add_argument("--deny", action="append", default=[], metavar="PATTERN")
    parser.add_argument(
        "--permissions-file",
        type=Path,
        help="load permission rules from a JSON file",
    )
    parser.add_argument(
        "--execution-profile",
        choices=tuple(profile.value for profile in ExecutionProfile),
        default=None,
        help="execution budget preset (normal or deep)",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=None,
        help="maximum model calls per turn (overrides --execution-profile)",
    )
    parser.add_argument(
        "--execution-control",
        choices=tuple(EXECUTION_CONTROL_CHOICES),
        default="finalize-terminal",
        help="how to handle stopping when a turn reaches a terminal state",
    )
    parser.add_argument(
        "--effort",
        choices=tuple(effort.value for effort in ReasoningEffort),
        help="reasoning effort level (default: high)",
    )


def _add_server_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="loopback bind host (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="loopback bind port (default: 0 for ephemeral free port)",
    )
    parser.add_argument(
        "--workspace",
        "--cwd",
        dest="cwd",
        type=Path,
        help="workspace directory",
    )
    parser.add_argument(
        "--sandbox",
        choices=tuple(profile.value for profile in SandboxProfile),
        help="OS sandbox profile for commands (off disables OS isolation)",
    )
    parser.add_argument(
        "--token-stdin",
        action="store_true",
        default=False,
        help="read the required authentication token from one line on stdin",
    )
    parser.add_argument(
        "--dev-generate-token",
        action="store_true",
        default=False,
        help="generate an ephemeral development token and include it in the ready handshake JSON",
    )
    parser.add_argument("-m", "--model", help="model name")
    parser.add_argument("--provider", help="provider profile name")
    parser.add_argument("--base-url", help="provider API base URL")
    parser.add_argument(
        "--no-failover",
        action="store_true",
        help="disable automatic provider failover for this process",
    )
    parser.add_argument("--allow", action="append", default=[], metavar="PATTERN")
    parser.add_argument("--deny", action="append", default=[], metavar="PATTERN")
    parser.add_argument(
        "--permissions-file",
        type=Path,
        help="load permission rules from a JSON file",
    )
    parser.add_argument(
        "--effort",
        choices=tuple(effort.value for effort in ReasoningEffort),
        help="reasoning effort level (default: high)",
    )


def _subagent_steps(value: str) -> int:
    try:
        steps = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("subagent max steps must be an integer") from None
    if not 1 <= steps <= MAX_SUBAGENT_STEPS:
        raise argparse.ArgumentTypeError(
            f"subagent max steps must be between 1 and {MAX_SUBAGENT_STEPS}"
        )
    return steps


def build_parser() -> argparse.ArgumentParser:
    """Build the public CLI parser with the established command tree."""
    parser = argparse.ArgumentParser(
        prog="neuro",
        description="Neuro Code coding agent CLI (headless agent, local desktop server, and ACP)",
        epilog="Common usage: neuro-code -p <PROMPT> | neuro-code agent -p <PROMPT> | neuro-code server | neuro-code acp",
    )
    parser.add_argument("--version", action="version", version=__version__)
    _add_run_arguments(parser)
    subparsers = parser.add_subparsers(dest="command")

    version_parser = subparsers.add_parser("version", help="show version information")
    version_parser.add_argument("--json", action="store_true")

    inspect_parser = subparsers.add_parser(
        "inspect",
        help="show effective configuration (secrets redacted) or Git status",
    )
    inspect_parser.add_argument(
        "inspect_kind",
        nargs="?",
        choices=("git",),
        help="what to inspect (omit for configuration, or pass git)",
    )
    inspect_parser.add_argument("--json", action="store_true")
    inspect_parser.add_argument("--cwd", type=Path, help="working directory")
    inspect_parser.add_argument(
        "--view",
        choices=tuple(view.value for view in GitInspectionView),
        default=GitInspectionView.ALL.value,
        help="Git section to show (only with inspect git)",
    )

    completions_parser = subparsers.add_parser(
        "completions", help="generate a shell completion script"
    )
    completions_parser.add_argument("shell", choices=("bash", "zsh", "fish", "powershell"))

    agent_parser = subparsers.add_parser(
        "agent", help="run a single headless agent turn with -p/--single"
    )
    _add_run_arguments(agent_parser)

    code_parser = subparsers.add_parser(
        "code", help="run a single headless coding turn with -p/--single"
    )
    _add_run_arguments(code_parser)

    acp_parser = subparsers.add_parser("acp", help="run the ACP v1 server (stdio or WebSocket)")
    _add_acp_arguments(acp_parser)

    server_parser = subparsers.add_parser(
        "server",
        help="run the local desktop HTTP + WebSocket daemon",
    )
    _add_server_arguments(server_parser)

    subagent_parser = subparsers.add_parser(
        "subagent",
        help="run a read-only subagent to inspect the repository",
    )
    subagent_parser.add_argument("prompt", metavar="PROMPT")
    subagent_parser.add_argument(
        "--parent-session",
        required=True,
        metavar="SESSION_ID",
        help="parent session ID for this subagent task",
    )
    subagent_parser.add_argument("--cwd", type=Path, help="working directory")
    subagent_parser.add_argument("-m", "--model", help="model name")
    subagent_parser.add_argument("--provider", help="provider profile name")
    subagent_parser.add_argument("--base-url", help="provider API base URL")
    subagent_parser.add_argument(
        "--no-failover",
        action="store_true",
        help="disable automatic provider failover for this run",
    )
    subagent_parser.add_argument(
        "--sandbox",
        choices=tuple(profile.value for profile in SandboxProfile),
        help="OS sandbox profile for commands (off disables OS isolation)",
    )
    subagent_parser.add_argument("--allow", action="append", default=[], metavar="PATTERN")
    subagent_parser.add_argument("--deny", action="append", default=[], metavar="PATTERN")
    subagent_parser.add_argument(
        "--max-steps",
        type=_subagent_steps,
        default=8,
        help=f"maximum model steps for the subagent (1-{MAX_SUBAGENT_STEPS})",
    )
    subagent_parser.add_argument(
        "--execution-control",
        choices=tuple(EXECUTION_CONTROL_CHOICES),
        default="finalize-terminal",
        help="how to handle stopping when the subagent reaches a terminal state",
    )
    subagent_parser.add_argument(
        "--effort",
        choices=tuple(effort.value for effort in ReasoningEffort),
        help="reasoning effort level (default: high)",
    )
    subagent_parser.add_argument("--json", action="store_true")

    subagents_parser = subparsers.add_parser(
        "subagents",
        help="manage a child subagent (resume, fork, or delete)",
    )
    subagents_parser.add_argument(
        "action",
        choices=tuple(action.value for action in SubagentRelationshipAction),
    )
    subagents_parser.add_argument("task_id", metavar="TASK_ID")
    subagents_parser.add_argument(
        "--parent-session",
        required=True,
        metavar="SESSION_ID",
        help="parent session ID that owns the child task",
    )
    subagents_parser.add_argument("--cwd", type=Path, help="working directory")
    subagents_parser.add_argument("--json", action="store_true")

    sessions_parser = subparsers.add_parser(
        "sessions", help="list, search, or manage saved sessions"
    )
    sessions_parser.add_argument(
        "session_action",
        nargs="?",
        choices=("list", "search", "rename", "compact", "artifacts", "recover", "undo"),
        default="list",
        help="session action (default: list)",
    )
    sessions_parser.add_argument(
        "query",
        nargs="?",
        metavar="QUERY_OR_SESSION_ID",
        help="search query or session ID",
    )
    sessions_parser.add_argument(
        "title",
        nargs="?",
        metavar="TITLE_OR_ARTIFACT_ID",
        help="new title or artifact ID",
    )
    sessions_parser.add_argument("--json", action="store_true")
    sessions_parser.add_argument(
        "--action",
        choices=("inspect", "abandon", "retry"),
        default="inspect",
        help="recovery action (only with sessions recover)",
    )
    sessions_parser.add_argument(
        "--reason",
        default="explicit_user_resolution",
        help="reason recorded when abandoning an interrupted turn",
    )
    sessions_parser.add_argument("--limit", type=int, default=50)
    sessions_parser.add_argument("--offset", type=int, default=0)
    sessions_parser.add_argument("--include-content", action="store_true")
    sessions_parser.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_TOOL_OUTPUT_ARTIFACT_READ_BYTES,
        help="maximum bytes to read from an artifact (only with sessions artifacts)",
    )
    sessions_parser.add_argument(
        "--prune",
        action="store_true",
        help="delete old artifacts no longer referenced by any saved session",
    )
    sessions_parser.add_argument("--cwd", type=Path, help="working directory")

    export_parser = subparsers.add_parser("export", help="export a saved session")
    export_parser.add_argument("session_id")
    export_parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    export_parser.add_argument("--output", type=Path)
    export_parser.add_argument("--cwd", type=Path, help="working directory")

    providers_parser = subparsers.add_parser(
        "providers", help="list or inspect model provider profiles"
    )
    provider_subparsers = providers_parser.add_subparsers(dest="provider_command", required=True)
    provider_list_parser = provider_subparsers.add_parser("list", help="list provider profiles")
    provider_list_parser.add_argument("--json", action="store_true")
    provider_list_parser.add_argument("--cwd", type=Path, help="working directory")
    provider_inspect_parser = provider_subparsers.add_parser(
        "inspect", help="inspect a provider profile (secrets redacted)"
    )
    provider_inspect_parser.add_argument("profile", nargs="?")
    provider_inspect_parser.add_argument("--json", action="store_true")
    provider_inspect_parser.add_argument("--cwd", type=Path, help="working directory")

    sandbox_parser = subparsers.add_parser(
        "sandbox",
        help="check, set up, repair, or remove OS sandbox prerequisites",
    )
    sandbox_subparsers = sandbox_parser.add_subparsers(dest="sandbox_command", required=True)
    for action_name, action_help in (
        ("status", "check OS sandbox readiness, permissions, and firewall status"),
        ("setup", "set up OS sandbox prerequisites (requires administrator on Windows)"),
        ("repair", "repair OS sandbox prerequisites (requires administrator on Windows)"),
        ("cleanup", "remove managed OS sandbox prerequisites (requires administrator on Windows)"),
    ):
        action_parser = sandbox_subparsers.add_parser(action_name, help=action_help)
        action_parser.add_argument("--json", action="store_true")
        action_parser.add_argument("--cwd", type=Path, help="working directory")
        if action_name in {"status", "setup", "repair"}:
            action_parser.add_argument(
                "--read-only",
                action="store_true",
                help="prepare or inspect read-only workspace access instead of read-write",
            )
    return parser


__all__ = ["EXECUTION_CONTROL_CHOICES", "build_parser"]
