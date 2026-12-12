"""Edit only discovered skills in explicit user or workspace roots."""

from __future__ import annotations

import re
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from neuro_code.domain.workspace.skills import (
    MAX_SINGLE_SKILL_BYTES,
    SKILL_CONFIG_DIRS,
    SKILL_FILENAME,
    SKILL_SUBDIR,
    SkillInfo,
    SkillScope,
    is_valid_skill_name,
    render_skill_markdown,
)
from neuro_code.infrastructure.workspace.instructions import _toctou_safe_read
from neuro_code.infrastructure.workspace.skills import (
    FilesystemSkillDiscovery,
    _collect_candidates,
    _DiscoveryState,
    _first_link_component,
)


class FilesystemSkillEditor:
    def __init__(self, workspace: Path):
        self.roots = {"workspace": workspace.resolve(), "user": Path.home().resolve()}

    def list_scope(self, scope: str) -> tuple[SkillInfo, ...]:
        root = self.roots[scope]
        state = _DiscoveryState()
        level = SkillScope.LOCAL if scope == "workspace" else SkillScope.USER
        _collect_candidates(root, root, level, state)
        return FilesystemSkillDiscovery._load_candidates(state).files

    def _path(
        self, scope: str, name: str, *, create: bool = False
    ) -> tuple[Path, SkillInfo | None]:
        if (
            scope not in self.roots
            or not is_valid_skill_name(name)
            or re.fullmatch(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", name)
        ):
            raise ValueError("Invalid skill scope or name")
        root = self.roots[scope]
        skill = next((s for s in self.list_scope(scope) if s.name == name), None)
        relative = (
            Path(skill.relative_path)
            if skill
            else Path(SKILL_CONFIG_DIRS[0]) / SKILL_SUBDIR / name / SKILL_FILENAME
        )
        path = root / relative
        if relative.parts[0] not in SKILL_CONFIG_DIRS or relative.parts[1] != SKILL_SUBDIR:
            raise ValueError("Invalid skills directory")
        self._check(root, path)
        if create and (skill or path.exists()):
            raise FileExistsError
        if not create and not skill:
            raise FileNotFoundError
        return path, skill

    @staticmethod
    def _check(root: Path, path: Path) -> None:
        if _first_link_component(path, root) or path.resolve() != path or root not in path.parents:
            raise ValueError("Unsafe skill path")

    def read(self, scope: str, name: str) -> tuple[SkillInfo, str]:
        path, skill = self._path(scope, name)
        assert skill is not None
        return skill, self._read(path)

    @staticmethod
    def _read(path: Path) -> str:
        raw, reason = _toctou_safe_read(path, MAX_SINGLE_SKILL_BYTES)
        if reason or len(raw) > MAX_SINGLE_SKILL_BYTES:
            raise ValueError("Cannot safely read skill")
        return raw.decode("utf-8-sig")

    def save(self, scope: str, name: str, description: str, content: str, *, create: bool) -> None:
        path, _ = self._path(scope, name, create=create)
        markdown = render_skill_markdown(
            name, description, content, "" if create else self._read(path)
        )
        root = self.roots[scope]
        path.parent.mkdir(parents=True, exist_ok=True)
        self._check(root, path)
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            staged = Path(tmp.name)
            try:
                tmp.write(markdown.encode())
                tmp.close()
                self._check(root, path)
                if create:
                    path.hardlink_to(staged)
                else:
                    staged.replace(path)
            finally:
                tmp.close()
                staged.unlink(missing_ok=True)

    def delete(self, scope: str, name: str) -> None:
        path, _ = self._path(scope, name)
        path.unlink()
        if path.parent.name != SKILL_SUBDIR:
            with suppress(OSError):
                path.parent.rmdir()
