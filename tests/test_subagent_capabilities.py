from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

from neuro_code.application.workflows.subagent_capabilities import (
    NetworkAccess,
    SubagentCapabilitySet,
    _intersect_roots,
    _sandbox_satisfies,
)
from neuro_code.domain.sandbox.models import SandboxProfile
from neuro_code.shared.errors import ConfigurationError


def _capability(
    tools: tuple[str, ...] = ("read_file", "grep"),
    *,
    cwd: Path = Path("/workspace/project"),
    roots: tuple[Path, ...] = (Path("/workspace/project"),),
    sandbox_profile: SandboxProfile = SandboxProfile.OFF,
    mcp_tools: tuple[str, ...] = (),
    mcp_servers: tuple[str, ...] = (),
    max_steps: int = 8,
) -> SubagentCapabilitySet:
    return SubagentCapabilitySet.from_runtime(
        tool_names=tools,
        cwd=cwd,
        additional_workspace_roots=roots,
        sandbox_profile=sandbox_profile,
        enable_background_tasks="bash" in tools,
        max_steps=max_steps,
        mcp_tool_names=mcp_tools,
        mcp_server_names=mcp_servers,
    )


def _global_policy() -> SubagentCapabilitySet:
    return _capability(
        (
            "read_file",
            "grep",
            "search_replace",
            "apply_patch",
            "bash",
            "create_terminal",
            "terminal_start",
            "mcp_lookup",
            "web_search",
        ),
        cwd=Path("/workspace"),
        roots=(Path("/"),),
        mcp_tools=("mcp_lookup",),
        mcp_servers=("fixture",),
        max_steps=12,
    )


class SubagentCapabilityBoundaryTests(unittest.TestCase):
    def test_tool_escalation_is_rejected(self) -> None:
        parent = _capability()
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(("read_file", "grep", "bash")),
                global_policy=_global_policy(),
            )

    def test_write_escalation_is_rejected_for_read_only_parent(self) -> None:
        parent = _capability()
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(("read_file", "grep", "apply_patch")),
                global_policy=_global_policy(),
            )

    def test_terminal_escalation_is_rejected(self) -> None:
        parent = _capability()
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(("read_file", "grep", "create_terminal", "terminal_start")),
                global_policy=_global_policy(),
            )

    def test_mcp_server_escalation_is_rejected(self) -> None:
        parent = _capability()
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(
                    ("read_file", "grep", "mcp_lookup"),
                    mcp_tools=("mcp_lookup",),
                    mcp_servers=("fixture",),
                ),
                global_policy=_global_policy(),
            )

    def test_workspace_root_expansion_is_rejected(self) -> None:
        parent = _capability()
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(
                    cwd=Path("/workspace"),
                    roots=(Path("/workspace"),),
                ),
                global_policy=_global_policy(),
            )

    def test_sandbox_downgrade_is_rejected(self) -> None:
        parent = _capability(sandbox_profile=SandboxProfile.READ_ONLY)
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=parent,
                requested=_capability(sandbox_profile=SandboxProfile.OFF),
                global_policy=_global_policy(),
            )

    def test_missing_global_capability_metadata_is_not_allowed(self) -> None:
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=_capability(),
                requested=_capability(),
                global_policy=None,  # type: ignore[arg-type]
            )

    def test_capability_is_immutable_comparable_intersectable_and_fingerprintable(self) -> None:
        capability = _capability()
        self.assertEqual(capability, capability.intersection(capability))
        self.assertTrue(capability <= capability)
        self.assertEqual(capability.fingerprint, capability.fingerprint)
        with self.assertRaises(AttributeError):
            capability.max_steps = 1  # type: ignore[misc]

    def test_invalid_capability_metadata_fails_closed(self) -> None:
        capability = _capability()
        invalid_factories = (
            lambda: replace(capability, cwd="not-a-path"),
            lambda: replace(capability, filesystem_read=False),
            lambda: replace(
                _capability(("read_file", "grep", "apply_patch")),
                filesystem_write=False,
            ),
            lambda: replace(_capability(("read_file", "grep", "bash")), bash=False),
            lambda: replace(
                _capability(("read_file", "grep", "terminal_exec")),
                terminal=False,
            ),
            lambda: replace(capability, background_tasks=True),
            lambda: replace(capability, mcp_tool_names=frozenset({"mcp_lookup"})),
            lambda: replace(capability, mcp_server_names=frozenset({"fixture"})),
            lambda: replace(capability, network_access=cast(NetworkAccess, object())),
            lambda: replace(
                SubagentCapabilitySet(
                    allowed_tool_names=frozenset({"web_search"}),
                    filesystem_read=False,
                    filesystem_write=False,
                    bash=False,
                    terminal=False,
                    background_tasks=False,
                    mcp_tool_names=frozenset(),
                    mcp_server_names=frozenset(),
                    network_access=NetworkAccess.NONE,
                    cwd=Path("/workspace/project"),
                    workspace_roots=(Path("/workspace/project"),),
                    sandbox_profile=SandboxProfile.OFF,
                    max_steps=8,
                ),
                network_access=NetworkAccess.NONE,
            ),
            lambda: replace(capability, workspace_roots=()),
            lambda: replace(
                capability,
                workspace_roots=(Path("/workspace"), Path("/workspace/project")),
            ),
            lambda: replace(capability, sandbox_profile=cast(SandboxProfile, object())),
        )
        for factory in invalid_factories:
            with self.assertRaises((ConfigurationError, TypeError)):
                factory()

        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet(
                allowed_tool_names=frozenset(f"tool-{index}" for index in range(257)),
                filesystem_read=False,
                filesystem_write=False,
                bash=False,
                terminal=False,
                background_tasks=False,
                mcp_tool_names=frozenset(),
                mcp_server_names=frozenset(),
                network_access=NetworkAccess.NONE,
                cwd=Path("/workspace/project"),
                workspace_roots=(Path("/workspace/project"),),
                sandbox_profile=SandboxProfile.OFF,
                max_steps=8,
            )
        with self.assertRaises(ConfigurationError):
            replace(capability, allowed_tool_names=frozenset({""}))

        with (
            patch.object(Path, "resolve", side_effect=OSError("resolve failed")),
            self.assertRaises(ConfigurationError),
        ):
            replace(capability, cwd=Path("/workspace/project"))
        with (
            patch.object(Path, "resolve", return_value=Path("relative")),
            self.assertRaises(ConfigurationError),
        ):
            replace(capability, cwd=Path("relative"))

        with self.assertRaises(TypeError):
            _sandbox_satisfies(cast(SandboxProfile, object()), SandboxProfile.OFF)

        with self.assertRaises(TypeError):
            SubagentCapabilitySet.from_runtime(
                tool_names=("read_file",),
                cwd=Path("/workspace/project"),
                sandbox_profile=SandboxProfile.OFF,
                enable_background_tasks=cast(bool, object()),
                max_steps=8,
            )
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.from_runtime(
                tool_names=("read_file",),
                cwd=Path("/workspace/project"),
                sandbox_profile=SandboxProfile.OFF,
                enable_background_tasks=True,
                max_steps=8,
            )
        with self.assertRaises(ValueError):
            SubagentCapabilitySet.from_runtime(
                tool_names=("read_file",),
                cwd=Path("/workspace/project"),
                sandbox_profile=SandboxProfile.OFF,
                enable_background_tasks=False,
                max_steps=True,
            )
        with self.assertRaises(ValueError):
            SubagentCapabilitySet.from_runtime(
                tool_names=("read_file",),
                cwd=Path("/workspace/project"),
                sandbox_profile=SandboxProfile.OFF,
                enable_background_tasks=False,
                max_steps=97,
            )

    def test_capability_intersection_and_resolution_fail_closed_on_incompatible_inputs(
        self,
    ) -> None:
        parent = _capability(
            cwd=Path("/workspace/project"),
            roots=(Path("/workspace/project"), Path("/workspace")),
        )
        child = _capability(
            cwd=Path("/workspace/project/src"),
            roots=(Path("/workspace/project/src"),),
        )
        intersection = parent.intersection(child)
        self.assertEqual(intersection.cwd, child.cwd)
        self.assertEqual(intersection.workspace_roots, child.workspace_roots)
        with self.assertRaises(ConfigurationError):
            _intersect_roots((Path("/workspace/project"),), (Path("/unrelated"),))
        with self.assertRaises(ConfigurationError):
            _capability(cwd=Path("/workspace/project")).intersection(
                _capability(cwd=Path("/unrelated"), roots=(Path("/unrelated"),))
            )
        read_only = _capability(sandbox_profile=SandboxProfile.READ_ONLY)
        strict = _capability(sandbox_profile=SandboxProfile.STRICT)
        self.assertEqual(read_only.intersection(strict).sandbox_profile, SandboxProfile.READ_ONLY)
        with self.assertRaises(TypeError):
            capability = _capability()
            capability.is_subset_of(object())  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            capability = _capability()
            capability.intersection(object())  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            SubagentCapabilitySet.resolve_child(
                parent=object(),  # type: ignore[arg-type]
                requested=_capability(),
                global_policy=_global_policy(),
            )
        with self.assertRaises(TypeError):
            SubagentCapabilitySet.resolve_child(
                parent=_capability(),
                requested=object(),  # type: ignore[arg-type]
                global_policy=_global_policy(),
            )
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=_capability(),
                requested=_capability(),
                global_policy=None,  # type: ignore[arg-type]
            )
        with self.assertRaises(ConfigurationError):
            SubagentCapabilitySet.resolve_child(
                parent=_capability(
                    ("read_file", "grep", "apply_patch"),
                ),
                requested=_capability(("read_file", "grep", "apply_patch")),
                global_policy=_capability(),
            )


if __name__ == "__main__":
    unittest.main()
