"""Entrypoint and lazy-import boundary contracts.

Verifies public package entrypoints and ensures importing ports or inbound
interfaces does not eagerly assemble bootstrap or concrete infrastructure,
without spawning dozens of cold Python subprocesses or pinning internal
refactoring history.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import neuro_code

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _probe_lazy_imports(cases: list[tuple[str, list[str]]]) -> dict[str, list[str]]:
    """Run multiple fresh-module isolation checks via a lightweight subprocess."""

    script = (
        "import importlib, json, sys\n"
        "cases = json.loads(sys.argv[1])\n"
        "out = {}\n"
        "for module_name, forbidden in cases:\n"
        "    before = set(sys.modules)\n"
        "    importlib.import_module(module_name)\n"
        "    loaded = set(sys.modules) - before\n"
        "    leaks = sorted(\n"
        "        m for m in loaded\n"
        "        if any(m == prefix or m.startswith(prefix + '.') for prefix in forbidden)\n"
        "    )\n"
        "    out[module_name] = leaks\n"
        "print(json.dumps(out))\n"
    )
    results: dict[str, list[str]] = {}
    for module_name, forbidden in cases:
        completed = subprocess.run(
            [sys.executable, "-c", script, json.dumps([[module_name, forbidden]])],
            cwd=_PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        results.update(json.loads(completed.stdout))
    return results


def test_package_version_and_console_script_entrypoints() -> None:
    assert isinstance(neuro_code.__version__, str)
    assert neuro_code.__version__

    pyproject = tomllib.loads((_PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    assert scripts["neuro"] == "neuro_code.bootstrap.entrypoints:main"
    assert scripts["neuro-code"] == "neuro_code.bootstrap.entrypoints:main"


def test_ports_and_interfaces_do_not_eagerly_load_bootstrap_or_infrastructure() -> None:
    leaks = _probe_lazy_imports(
        [
            (
                "neuro_code.application.ports",
                ["neuro_code.bootstrap", "neuro_code.infrastructure"],
            ),
            (
                "neuro_code.interfaces.cli.app",
                ["neuro_code.bootstrap", "neuro_code.infrastructure"],
            ),
            (
                "neuro_code.interfaces.server.app",
                ["neuro_code.bootstrap", "neuro_code.infrastructure"],
            ),
            (
                "neuro_code.interfaces.acp.agent",
                ["neuro_code.bootstrap", "neuro_code.infrastructure"],
            ),
            (
                "neuro_code.infrastructure.sandbox",
                [
                    "neuro_code.infrastructure.sandbox.linux_local_process",
                    "neuro_code.infrastructure.sandbox.macos_local_process",
                    "neuro_code.infrastructure.sandbox.windows_native_local_process",
                    "neuro_code.infrastructure.sandbox.windows_native_runner",
                ],
            ),
        ]
    )
    assert {module: found for module, found in leaks.items() if found} == {}
