"""CLI presentation and dispatch for ``neuro sandbox status | setup | repair | cleanup``."""

from __future__ import annotations

import argparse
import json

from neuro_code.application.ports.sandbox import SandboxAdminAction, SandboxAdminReport
from neuro_code.interfaces.cli.contracts import CliServices


def _format_bool(value: bool | None) -> str:
    if value is None:
        return "(unknown)"
    return "true" if value else "false"


def _plain_sandbox_report(report: SandboxAdminReport) -> str:
    lines = [
        f"action: {report.action.value}",
        f"platform: {report.platform}",
        f"backend: {report.backend}",
        f"state: {report.state}",
        f"ready: {str(report.ready).lower()}",
        f"workspace: {report.workspace}",
    ]
    if report.installation_root is not None:
        lines.append(f"installation_root: {report.installation_root}")
    if report.is_administrator is not None or report.requires_administrator:
        lines.append(f"is_administrator: {_format_bool(report.is_administrator)}")
        lines.append(f"requires_administrator: {str(report.requires_administrator).lower()}")
    if report.firewall_profiles_enabled is not None:
        lines.append(f"firewall_profiles_enabled: {_format_bool(report.firewall_profiles_enabled)}")
    if report.offline_firewall_enabled is not None:
        lines.append(f"offline_firewall_enabled: {_format_bool(report.offline_firewall_enabled)}")
    if report.managed_ace_count:
        lines.append(f"managed_ace_count: {report.managed_ace_count}")
    if report.details:
        lines.append("details:")
        lines.extend(f"  - {detail}" for detail in report.details)
    if report.next_steps:
        lines.append("next_steps:")
        lines.extend(f"  - {step}" for step in report.next_steps)
    return "\n".join(lines)


def run_sandbox_command(args: argparse.Namespace, services: CliServices) -> int:
    """Execute ``neuro sandbox status | setup | repair | cleanup``."""

    config = services.load_config(args.cwd)
    action = SandboxAdminAction(args.sandbox_command)
    read_only = bool(getattr(args, "read_only", False))
    report = services.run_sandbox_admin(config, action=action, read_only=read_only)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(_plain_sandbox_report(report))
    return 0


__all__ = ["run_sandbox_command"]
