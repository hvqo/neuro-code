"""Fail-closed POSIX workspace inode boundary auditing.

The kernel's hardlink identity is independent of the pathname used by a
child.  Before an enabled local-process sandbox is launched, this module
checks every regular-file inode visible through the authorized workspace roots
and rejects an inode that has an entry outside those roots or spans read-only
and read-write authorization domains.

POSIX 工作区 inode 边界审计.

内核硬链接身份独立于子进程使用的路径.在启动启用的本地进程沙箱之前,本模块
检查授权工作区根目录中可见的每个常规文件 inode,并拒绝存在根目录外目录项或
同时跨越只读与读写授权域的 inode.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from threading import RLock

from neuro_code.application.ports.sandbox import (
    LocalProcessFilesystemPolicy,
    LocalWorkspaceAccess,
    LocalWorkspaceAccessMode,
)
from neuro_code.shared.async_utils import run_blocking
from neuro_code.shared.errors import SandboxError

_MAX_WORKSPACE_AUDIT_ENTRIES = 1_000_000
_PACKAGE_CACHE_DIR_NAMES = frozenset({".venv", "venv", "node_modules", ".pnpm", ".pnpm-store"})


@dataclass(frozen=True, slots=True)
class _NormalizedRoot:
    path: Path
    mode: LocalWorkspaceAccessMode
    package_cache_root: Path | None = None


@dataclass(slots=True)
class _InodeObservation:
    link_count: int
    authorized_entries: set[Path]
    modes: set[LocalWorkspaceAccessMode]
    package_cache_roots: set[Path]
    outside_package_cache: bool = False


class PosixWorkspaceInodeAudit:
    """Audit a filesystem policy's authorized roots before child launch.

    The audit is deliberately independent of Git and does not follow symlinks.
    A successful result may be cached by one sandbox instance for the exact
    normalized root/mode fingerprint.  The cache is never shared across
    instances or sessions.

    在子进程启动前审计文件系统策略的授权根目录.

    该审计刻意独立于 Git 且不跟随符号链接.单个沙箱实例可以针对完全相同的
    规范根目录/模式指纹缓存成功结果;缓存不会跨实例或会话共享.
    """

    def __init__(self) -> None:
        self._audited_fingerprints: dict[tuple[tuple[str, str], ...], tuple[Path, ...]] = {}
        self._lock = RLock()

    def ensure(self, policy: LocalProcessFilesystemPolicy) -> tuple[Path, ...]:
        """Audit ``policy`` once for this sandbox instance.

        Returns any package-manager cache directories (such as ``.venv`` or
        ``node_modules``) that contain external hardlinks so callers can mount
        those directories read-only instead of rejecting ``uv``/``pnpm`` repos.
        Scan failures and non-cache hardlink escapes raise ``SandboxError``;
        no partial or best-effort result is cached.
        """

        roots = self._normalize_roots(policy.workspace_roots)
        fingerprint = tuple((str(root.path), root.mode.value) for root in roots)
        with self._lock:
            cached = self._audited_fingerprints.get(fingerprint)
            if cached is not None:
                return cached
            readonly_overlays = self._audit_roots(roots)
            self._audited_fingerprints[fingerprint] = readonly_overlays
            return readonly_overlays

    async def ensure_async(self, policy: LocalProcessFilesystemPolicy) -> tuple[Path, ...]:
        """Run :meth:`ensure` on a worker thread so large walks never block the event loop."""

        return await run_blocking(self.ensure, policy)

    @classmethod
    def audit(cls, policy: LocalProcessFilesystemPolicy) -> tuple[Path, ...]:
        """Run an uncached audit, primarily for direct infrastructure tests.

        运行一次不缓存的审计,主要供基础设施直接测试使用.
        """

        return cls().ensure(policy)

    @classmethod
    def _normalize_roots(
        cls,
        roots: tuple[LocalWorkspaceAccess, ...],
    ) -> tuple[_NormalizedRoot, ...]:
        normalized: list[_NormalizedRoot] = []
        for root in roots:
            try:
                path = root.path.expanduser().resolve(strict=True)
            except (OSError, RuntimeError) as error:
                raise SandboxError(
                    f"cannot resolve authorized workspace root {root.path}: {error}"
                ) from error
            if path == path.parent:
                raise SandboxError("authorized workspace root must not be the filesystem root")
            try:
                is_directory = path.is_dir()
            except OSError as error:
                raise SandboxError(
                    f"cannot inspect authorized workspace root {path}: {error}"
                ) from error
            if not is_directory:
                raise SandboxError(f"authorized workspace root is not a directory: {path}")
            normalized.append(_NormalizedRoot(path, root.mode))

        # Remove exact same-mode duplicates and reject any overlapping roots
        # whose effective access modes cannot be represented unambiguously.
        deduplicated: list[_NormalizedRoot] = []
        for candidate in sorted(
            normalized, key=lambda item: (len(item.path.parts), str(item.path))
        ):
            overlaps = [
                existing
                for existing in deduplicated
                if cls._paths_overlap(candidate.path, existing.path)
            ]
            if any(existing.mode is not candidate.mode for existing in overlaps):
                raise SandboxError(
                    "authorized workspace roots overlap with conflicting access modes: "
                    f"{candidate.path} ({candidate.mode.value})"
                )
            if overlaps:
                # The shortest same-mode root already covers this subtree.
                continue
            deduplicated.append(candidate)
        return tuple(deduplicated)

    @classmethod
    def _audit_roots(cls, roots: tuple[_NormalizedRoot, ...]) -> tuple[Path, ...]:
        observations: dict[tuple[int, int], _InodeObservation] = {}
        pending = list(roots)
        scanned_entries = 0
        try:
            while pending:
                root = pending.pop()
                with os.scandir(root.path) as entries:
                    for entry in entries:
                        scanned_entries += 1
                        if scanned_entries > _MAX_WORKSPACE_AUDIT_ENTRIES:
                            raise SandboxError(
                                "authorized workspace exceeds the bounded inode audit"
                            )
                        metadata = entry.stat(follow_symlinks=False)
                        mode = metadata.st_mode
                        if stat.S_ISLNK(mode):
                            continue
                        if stat.S_ISDIR(mode):
                            entry_path = Path(entry.path)
                            cache_root = root.package_cache_root
                            if cache_root is None and entry.name in _PACKAGE_CACHE_DIR_NAMES:
                                cache_root = entry_path
                            pending.append(_NormalizedRoot(entry_path, root.mode, cache_root))
                            continue
                        if not stat.S_ISREG(mode):
                            continue
                        inode = (metadata.st_dev, metadata.st_ino)
                        observation = observations.get(inode)
                        if observation is None:
                            observation = _InodeObservation(
                                link_count=metadata.st_nlink,
                                authorized_entries=set(),
                                modes=set(),
                                package_cache_roots=set(),
                            )
                            observations[inode] = observation
                        elif observation.link_count != metadata.st_nlink:
                            raise SandboxError(
                                "workspace inode metadata changed during hardlink audit: "
                                f"{entry.path}"
                            )
                        observation.authorized_entries.add(Path(entry.path))
                        observation.modes.add(root.mode)
                        if root.package_cache_root is not None:
                            observation.package_cache_roots.add(root.package_cache_root)
                        else:
                            observation.outside_package_cache = True
        except SandboxError:
            raise
        except (OSError, RuntimeError) as error:
            raise SandboxError(f"cannot audit authorized workspace inodes: {error}") from error

        mixed: list[str] = []
        external: list[str] = []
        readonly_cache_overlays: set[Path] = set()
        for observation in observations.values():
            if len(observation.modes) > 1:
                mixed.append(str(sorted(observation.authorized_entries)[0]))
            if observation.link_count > len(observation.authorized_entries):
                if not observation.outside_package_cache and observation.package_cache_roots:
                    if LocalWorkspaceAccessMode.READ_WRITE in observation.modes:
                        readonly_cache_overlays.update(observation.package_cache_roots)
                else:
                    external.append(str(sorted(observation.authorized_entries)[0]))
        if mixed:
            raise SandboxError(
                "authorized workspace inode appears in both READ_ONLY and READ_WRITE roots: "
                f"{sorted(mixed)[0]}"
            )
        if external:
            raise SandboxError(
                "authorized workspace file has a hardlink outside the authorized roots: "
                f"{sorted(external)[0]}"
            )
        return tuple(sorted(readonly_cache_overlays, key=str))

    @staticmethod
    def _paths_overlap(first: Path, second: Path) -> bool:
        return first == second or first.is_relative_to(second) or second.is_relative_to(first)


__all__ = ["PosixWorkspaceInodeAudit"]
