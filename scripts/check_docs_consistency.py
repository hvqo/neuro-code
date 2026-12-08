#!/usr/bin/env python3
"""Lightweight consistency checks for current-state repository documentation.

Checks
------
1. Any numbered "current session schema" claim matches ``SCHEMA_VERSION`` in
   ``src/neuro_code/infrastructure/persistence/sqlite_session_constants.py``.
2. Relative Markdown links and heading anchors in root docs and current-state
   ``docs/`` files resolve to existing targets.
3. Referenced ``src/neuro_code/...`` paths and ``neuro_code.<module>`` names in
   current-state docs resolve to existing source files or modules (lines near
   explicit dates or historical markers are skipped).

Exempt from every check:
- ``docs/en/adr/`` (historical architecture decision records)
- ``docs/agent_memory/`` (local, git-ignored handoff directory)
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_DOCS_ROOT = _REPOSITORY_ROOT / "docs"
_SOURCE_ROOT = _REPOSITORY_ROOT / "src"

_ROOT_DOCUMENTS = (
    _REPOSITORY_ROOT / "README.md",
    _REPOSITORY_ROOT / "AGENTS.md",
    _REPOSITORY_ROOT / "CONTRIBUTING.md",
)

_SCHEMA_CONSTANTS = (
    _REPOSITORY_ROOT
    / "src"
    / "neuro_code"
    / "infrastructure"
    / "persistence"
    / "sqlite_session_constants.py"
)

_EXEMPT_DIRECTORY_NAMES = frozenset({"adr", "agent_memory"})

_SCHEMA_CLAIM_PATTERNS = (
    re.compile(r"\bcurrent Session Store schema is (?P<version>\d+)", re.IGNORECASE),
    re.compile(r"\bcurrent Session schema (?P<version>\d+)", re.IGNORECASE),
    re.compile(r"\bcurrent schema (?P<version>\d+)", re.IGNORECASE),
    re.compile(r"\bcurrent development schema v(?P<version>\d+)", re.IGNORECASE),
    re.compile(r"当前 Session Store schema 为 (?P<version>\d+)"),
    re.compile(r"当前 Session schema (?P<version>\d+)"),
    re.compile(r"当前 schema (?P<version>\d+)"),
    re.compile(r"当前开发 schema v(?P<version>\d+)"),
)

_HISTORICAL_MARKERS = (
    "former",
    "formerly",
    "removed",
    "no longer",
    "historical",
    "obsolete",
    "superseded",
    "was deleted",
    "there is no",
    "no top-level",
    "已移除",
    "已删除",
    "不再",
    "历史",
    "当时",
    "不存在",
    "没有顶层",
)

_CONTEXT_WINDOW = 2
_DATE_PATTERN = re.compile(r"\b20\d\d-\d\d-\d\d\b")
_SOURCE_PATH_PATTERN = re.compile(r"src/neuro_code/[A-Za-z0-9_./-]+?\.py\b")
_SOURCE_DIRECTORY_PATTERN = re.compile(r"src/neuro_code/[A-Za-z0-9_./-]+/")
_MODULE_REFERENCE_PATTERN = re.compile(r"\bneuro_code(?:\.[a-z_][a-z0-9_]*)+")

_MARKDOWN_LINK_PATTERN = re.compile(r"\[[^\]]*\]\((?P<target>[^)\s]+?)(?:\s+\"[^\"]*\")?\)")
_FENCE_PATTERN = re.compile(r"^\s*(?:```|~~~)")
_EXTERNAL_PREFIXES = ("http://", "https://", "mailto:")


@dataclass(frozen=True, slots=True)
class Finding:
    """One documentation consistency finding."""

    path: Path
    line_number: int
    message: str


def _read_schema_version() -> int:
    text = _SCHEMA_CONSTANTS.read_text(encoding="utf-8")
    match = re.search(r"^SCHEMA_VERSION = (?P<version>\d+)\s*$", text, re.MULTILINE)
    if match is None:
        raise SystemExit(f"cannot read SCHEMA_VERSION from {_SCHEMA_CONSTANTS}")
    return int(match.group("version"))


def _is_exempt(path: Path) -> bool:
    try:
        relative = path.relative_to(_DOCS_ROOT)
    except ValueError:
        return False
    return any(part in _EXEMPT_DIRECTORY_NAMES for part in relative.parts[:-1])


def _checked_documents() -> list[Path]:
    """Return root docs plus current-state documents outside exempt directories."""

    documents = [path for path in _ROOT_DOCUMENTS if path.is_file()]
    documents.extend(
        sorted(path for path in _DOCS_ROOT.rglob("*.md") if path.is_file() and not _is_exempt(path))
    )
    return documents


def _is_historical(text: str) -> bool:
    folded = text.casefold()
    return any(marker.casefold() in folded for marker in _HISTORICAL_MARKERS) or bool(
        _DATE_PATTERN.search(text)
    )


def _check_schema_claims(documents: list[Path], version: int) -> list[Finding]:
    findings: list[Finding] = []
    for path in documents:
        relative = path.relative_to(_REPOSITORY_ROOT)
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for pattern in _SCHEMA_CLAIM_PATTERNS:
                for match in pattern.finditer(line):
                    stated = int(match.group("version"))
                    if stated != version:
                        findings.append(
                            Finding(
                                path=relative,
                                line_number=line_number,
                                message=(
                                    f"states current session schema {stated}, "
                                    f"but SCHEMA_VERSION is {version}"
                                ),
                            )
                        )
    return findings


def _resolves_as_module(reference: str) -> bool:
    parts = reference.split(".")
    if not parts or parts[0] != "neuro_code":
        return False
    base = _SOURCE_ROOT.joinpath(*parts)
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _resolve_reference(reference: str) -> bool:
    """Return whether a dotted reference names a module or a symbol in one."""

    parts = reference.split(".")
    last = parts[-1]
    if last[:1].isupper() or (last.startswith("__") and last.endswith("__")):
        parts = parts[:-1]
    return bool(parts) and _resolves_as_module(".".join(parts))


def _check_paths(documents: list[Path]) -> list[Finding]:
    findings: list[Finding] = []
    for path in documents:
        relative = path.relative_to(_REPOSITORY_ROOT)
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            window = "\n".join(lines[max(0, index - _CONTEXT_WINDOW) : index + _CONTEXT_WINDOW + 1])
            if _is_historical(window):
                continue
            references: set[str] = set(_SOURCE_PATH_PATTERN.findall(line))
            references.update(_SOURCE_DIRECTORY_PATTERN.findall(line))
            references.update(_MODULE_REFERENCE_PATTERN.findall(line))
            for reference in sorted(references):
                if reference.startswith("src/neuro_code/"):
                    if not (_REPOSITORY_ROOT / reference.rstrip("/")).exists():
                        findings.append(
                            Finding(
                                path=relative,
                                line_number=index + 1,
                                message=f"references missing path {reference}",
                            )
                        )
                    continue
                if not _resolve_reference(reference):
                    findings.append(
                        Finding(
                            path=relative,
                            line_number=index + 1,
                            message=f"references missing module {reference}",
                        )
                    )
    return findings


def _headings(path: Path, levels: re.Pattern[str]) -> list[str]:
    found: list[str] = []
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if _FENCE_PATTERN.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and levels.match(line):
            found.append(line.strip())
    return found


def _slugify(title: str) -> str:
    text = re.sub(r"[`*_]", "", title.strip().lower())
    text = re.sub(r"[^\w\s\u4e00-\u9fff-]", "", text)
    return re.sub(r"\s+", "-", text).strip("-")


def _check_links(documents: list[Path]) -> list[Finding]:
    """Every relative Markdown link in root and current-state docs must resolve."""

    findings: list[Finding] = []
    all_docs = [
        *[path for path in _ROOT_DOCUMENTS if path.is_file()],
        *sorted(_DOCS_ROOT.rglob("*.md")),
    ]
    anchors = {
        path.resolve(): {
            _slugify(heading.lstrip("#").strip())
            for heading in _headings(path, re.compile(r"^#{1,6}\s"))
        }
        for path in all_docs
    }
    for path in documents:
        relative = path.relative_to(_REPOSITORY_ROOT)
        in_fence = False
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _FENCE_PATTERN.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for match in _MARKDOWN_LINK_PATTERN.finditer(line):
                target = match.group("target")
                if target.startswith(_EXTERNAL_PREFIXES):
                    continue
                location, _, fragment = target.partition("#")
                resolved = (path.parent / location).resolve() if location else path.resolve()
                if location and not resolved.exists():
                    findings.append(
                        Finding(
                            path=relative,
                            line_number=line_number,
                            message=f"link target does not exist: {target}",
                        )
                    )
                    continue
                if fragment and resolved in anchors and fragment not in anchors[resolved]:
                    findings.append(
                        Finding(
                            path=relative,
                            line_number=line_number,
                            message=f"link anchor does not exist: {target}",
                        )
                    )
    return findings


def main() -> int:
    version = _read_schema_version()
    documents = _checked_documents()
    findings = [
        *_check_schema_claims(documents, version),
        *_check_paths(documents),
        *_check_links(documents),
    ]
    if findings:
        for finding in findings:
            location = finding.path.as_posix()
            if finding.line_number:
                location = f"{location}:{finding.line_number}"
            print(f"{location}: {finding.message}", file=sys.stderr)
        print(
            f"\ndocumentation consistency failed: {len(findings)} finding(s)",
            file=sys.stderr,
        )
        return 1
    print(
        f"documentation consistency ok: schema version {version}, "
        f"{len(documents)} current-state documents checked"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
