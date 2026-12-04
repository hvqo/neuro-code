#!/usr/bin/env python3
"""Verify that volatile facts restated in current documentation match their source.

文档复述的易变事实必须与唯一真值源保持一致。

Checks
------
1. Every numbered "current session schema" claim in current documentation equals
   ``SCHEMA_VERSION`` in the persistence constants module.
2. Each canonical compatibility matrix file states that version exactly once, so
   each language has one authoritative home instead of many that drift apart.
3. Sanctioned ``src/neuro_code/...`` paths and ``neuro_code.<module>``
   references in current documentation resolve to real files or modules.
4. Volatile counts (test totals, documentation pairs) carry a date or an
   explicit historical marker rather than silently claiming to be current.
5. Relative Markdown links and anchors in current-state documents resolve.

Exempt from every check:

``docs/*/adr/``
    Frozen historical architecture decision records.
``docs/agent_memory/``
    Local, git-ignored handoff directory absent from clean CI checkouts.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_DOCS_ROOT = _REPOSITORY_ROOT / "docs"
_SOURCE_ROOT = _REPOSITORY_ROOT / "src"

_SCHEMA_CONSTANTS = (
    _REPOSITORY_ROOT
    / "src"
    / "neuro_code"
    / "infrastructure"
    / "persistence"
    / "sqlite_session_constants.py"
)

# The only documentation files allowed to state the current schema version.
_SCHEMA_AUTHORITY = (
    Path("en") / "compatibility-matrix.md",
    Path("zh-CN") / "compatibility-matrix.md",
)

_EXEMPT_DIRECTORY_NAMES = frozenset({"adr", "agent_memory"})

# Word boundaries matter: a naive case-insensitive "current schema" search also
# matches the English word "Concurrent schema".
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

_COUNT_PATTERNS = (
    re.compile(r"\b\d[\d,]* bilingual pairs\b"),
    re.compile(r"\b\d[\d,]* (?:pytest )?tests\b"),
)

_MARKDOWN_LINK_PATTERN = re.compile(r"\[[^\]]*\]\((?P<target>[^)\s]+?)(?:\s+\"[^\"]*\")?\)")
_FENCE_PATTERN = re.compile(r"^\s*(?:```|~~~)")
_EXTERNAL_PREFIXES = ("http://", "https://", "mailto:")


@dataclass(frozen=True, slots=True)
class Finding:
    """One documentation inconsistency."""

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
    relative = path.relative_to(_DOCS_ROOT)
    return any(part in _EXEMPT_DIRECTORY_NAMES for part in relative.parts[:-1])


def _checked_documents() -> list[Path]:
    """Return current-state documents outside exempt directories."""

    return sorted(
        path for path in _DOCS_ROOT.rglob("*.md") if path.is_file() and not _is_exempt(path)
    )


def _is_historical(text: str) -> bool:
    folded = text.casefold()
    return any(marker.casefold() in folded for marker in _HISTORICAL_MARKERS) or bool(
        _DATE_PATTERN.search(text)
    )


def _check_schema_claims(version: int) -> list[Finding]:
    findings: list[Finding] = []
    authority_counts: dict[Path, int] = dict.fromkeys(_SCHEMA_AUTHORITY, 0)
    for path in _checked_documents():
        relative = path.relative_to(_DOCS_ROOT)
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
                    if relative in authority_counts:
                        authority_counts[relative] += 1
                    else:
                        findings.append(
                            Finding(
                                path=relative,
                                line_number=line_number,
                                message=(
                                    "states a numbered current schema version outside "
                                    f"{' and '.join(str(item) for item in _SCHEMA_AUTHORITY)}; "
                                    "drop the number and let the authoritative row carry it"
                                ),
                            )
                        )
    for authority, count in authority_counts.items():
        if count != 1:
            findings.append(
                Finding(
                    path=authority,
                    line_number=0,
                    message=f"must state the current schema version exactly once, found {count}",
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


def _check_paths() -> list[Finding]:
    findings: list[Finding] = []
    for path in _checked_documents():
        relative = path.relative_to(_DOCS_ROOT)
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


def _check_links() -> list[Finding]:
    """Every relative Markdown link in current-state docs must resolve."""

    findings: list[Finding] = []
    documents = _checked_documents()
    all_docs = sorted(_DOCS_ROOT.rglob("*.md"))
    anchors = {
        path.resolve(): {
            _slugify(heading.lstrip("#").strip())
            for heading in _headings(path, re.compile(r"^#{1,6}\s"))
        }
        for path in all_docs
    }
    for path in documents:
        relative = path.relative_to(_DOCS_ROOT)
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


def _check_volatile_counts() -> list[Finding]:
    findings: list[Finding] = []
    for path in _checked_documents():
        relative = path.relative_to(_DOCS_ROOT)
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if not any(pattern.search(line) for pattern in _COUNT_PATTERNS):
                continue
            window = "\n".join(lines[max(0, index - 2) : index + 3])
            if _is_historical(window):
                continue
            findings.append(
                Finding(
                    path=relative,
                    line_number=index + 1,
                    message=(
                        "states a volatile count without a date or historical marker; "
                        "counts drift, so date them or point at the producing script"
                    ),
                )
            )
    return findings


def main() -> int:
    version = _read_schema_version()
    documents = _checked_documents()
    findings = [
        *_check_schema_claims(version),
        *_check_paths(),
        *_check_volatile_counts(),
        *_check_links(),
    ]
    if findings:
        for finding in findings:
            location = f"docs/{finding.path}"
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
