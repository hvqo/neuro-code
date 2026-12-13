"""Read bounded desktop suggestions and store short-lived pasted images."""

from __future__ import annotations

import os
import re
import time
import uuid
from collections import deque
from itertools import islice
from pathlib import Path
from typing import Literal

from neuro_code.infrastructure.tools.filesystem_discovery import (
    _DEFAULT_IGNORED_DIRECTORY_NAMES,
    _GitIgnoreRule,
    _parse_gitignore,
)

SCAN_LIMIT = 20000
COMMAND_BYTES = 32768
UPLOAD_NAME = re.compile(r"[0-9a-f]{32}\.(png|jpg|gif|webp)")


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _score(path: str, query: str) -> tuple[int, int, int, str] | None:
    value = path.casefold()
    name = value.rsplit("/", 1)[-1]
    if name == query:
        rank = 0
    elif name.startswith(query):
        rank = 1
    elif query in name:
        rank = 2
    elif query in value:
        rank = 3
    else:
        chars = iter(value)
        if not all(c in chars for c in query):
            return None
        rank = 4
    return rank, value.count("/"), len(value), value


def search_files(root: Path, query: str, limit: int) -> list[str]:
    queue: deque[tuple[Path, tuple[_GitIgnoreRule, ...]]] = deque([(root, ())])
    query = query.casefold().replace("\\", "/")
    hits = []
    remaining = SCAN_LIMIT
    while queue and remaining:
        directory, rules = queue.popleft()
        try:
            if _linked(directory) or directory.resolve() != directory:
                continue
            ignore = directory / ".gitignore"
            if ignore.exists() and not _linked(ignore):
                if not ignore.is_file():
                    continue
                with ignore.open("rb") as source:
                    data = source.read(65537)
                if len(data) > 65536:
                    continue
                rules += _parse_gitignore(directory, data.decode("utf-8-sig").splitlines())
                if len(rules) > 1024:
                    continue
            with os.scandir(directory) as entries:
                for entry in islice(entries, remaining):
                    remaining -= 1
                    if (
                        entry.name.casefold() in _DEFAULT_IGNORED_DIRECTORY_NAMES
                        or entry.name in {".ssh", ".gnupg", ".aws", ".env"}
                        or "\\" in entry.name
                        or any(ord(ch) < 32 for ch in entry.name)
                    ):
                        continue
                    path = Path(entry.path)
                    if entry.is_symlink() or path.is_junction():
                        continue
                    folder = entry.is_dir(follow_symlinks=False)
                    if next(
                        (
                            not r.negated
                            for r in reversed(rules)
                            if r.matches(path, is_directory=folder)
                        ),
                        False,
                    ):
                        continue
                    if folder:
                        queue.append((path, rules))
                    elif entry.is_file(follow_symlinks=False):
                        relative = path.relative_to(root).as_posix()
                        score = _score(relative, query)
                        if score is not None:
                            hits.append((score, relative))
        except (OSError, UnicodeError, RuntimeError):
            continue
    return [path for _, path in sorted(hits)[:limit]]


def _template(text: str) -> tuple[str, str]:
    lines = text.strip().splitlines()
    description = ""
    if lines and lines[0].strip() == "---" and "---" in lines[1:]:
        end = lines.index("---", 1)
        for line in lines[1:end]:
            if line.startswith("description:"):
                description = line.partition(":")[2].strip().strip("\"'")
        lines = lines[end + 1 :]
    elif lines and lines[0].startswith("<!--") and lines[0].endswith("-->"):
        description = lines.pop(0)[4:-3].strip()
    body = "\n".join(lines).strip()
    if not description and body:
        description = body.splitlines()[0].lstrip("# ")
    return description[:180], body


def commands(root: Path) -> list[tuple[str, str, str, Literal["workspace", "user"]]]:
    result: list[tuple[str, str, str, Literal["workspace", "user"]]] = []
    for base, source in ((root, "workspace"), (Path.home(), "user")):
        directory = base / ".neuro-code" / "commands"
        try:
            if (
                _linked(directory.parent)
                or _linked(directory)
                or directory.resolve() != base.resolve() / ".neuro-code" / "commands"
            ):
                continue
            with os.scandir(directory) as entries:
                paths = sorted(Path(e.path) for e in islice(entries, 512) if e.name.endswith(".md"))
        except (OSError, RuntimeError):
            continue
        count = 0
        for path in paths:
            try:
                if (
                    not re.fullmatch(r"[\w-][\w.-]{0,63}", path.stem)
                    or _linked(path)
                    or not path.is_file()
                    or path.resolve() != path
                    or path.stat().st_nlink != 1
                ):
                    continue
                with path.open("rb") as handle:
                    content = handle.read(COMMAND_BYTES + 1)
                if len(content) > COMMAND_BYTES or b"\x00" in content:
                    continue
                description, body = _template(content.decode("utf-8-sig"))
                if body:
                    result.append(
                        (
                            path.stem,
                            description,
                            body,
                            "workspace" if source == "workspace" else "user",
                        )
                    )
                    count += 1
                    if count >= 32:
                        break
            except (UnicodeError, OSError, RuntimeError):
                continue
    return result


def _uploads(state: Path) -> Path:
    folder = state.resolve() / "desktop-uploads"
    if _linked(folder) or folder.resolve() != folder:
        raise ValueError("Invalid upload directory")
    return folder


def upload_key(state: Path, path: Path) -> str | None:
    if UPLOAD_NAME.fullmatch(path.name) and path.resolve().parent == _uploads(state):
        return path.name
    return None


def upload_exists(state: Path, key: str) -> bool:
    if not UPLOAD_NAME.fullmatch(key):
        return False
    try:
        path = _uploads(state) / key
        return not _linked(path) and path.is_file() and path.stat().st_nlink == 1
    except (OSError, ValueError, RuntimeError):
        return False


def prune_uploads(state: Path) -> int:
    folder = _uploads(state)
    if not folder.exists():
        return 0
    total = 0
    with os.scandir(folder) as entries:
        for i, item in enumerate(entries):
            if i >= 2048:
                raise ValueError("Upload directory is full")
            if not UPLOAD_NAME.fullmatch(item.name) or not item.is_file(follow_symlinks=False):
                continue
            info = item.stat(follow_symlinks=False)
            if info.st_mtime < time.time() - 7 * 86400:
                Path(item.path).unlink(missing_ok=True)
            else:
                total += info.st_size
    return total


def save_upload(state: Path, data: bytes, suffix: str) -> Path:
    if (
        suffix not in {"png", "jpg", "gif", "webp"}
        or prune_uploads(state) + len(data) > 128 * 1024 * 1024
    ):
        raise ValueError("Upload limit exceeded")
    folder = _uploads(state)
    folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / (uuid.uuid4().hex + "." + suffix)
    with path.open("xb") as output:
        output.write(data)
    return path
