"""Shared pure helpers for UTC timestamps, deterministic JSON/SHA-256, and UTF-8 bounds.

跨层复用的无副作用基础工具: UTC 时间戳、规范 JSON 序列化、SHA-256 摘要与 UTF-8 字节截断.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime


def now_utc() -> datetime:
    """Return the current timezone-aware UTC timestamp."""

    return datetime.now(UTC)


def canonical_json(value: object, *, ensure_ascii: bool = True) -> str:
    """Serialize ``value`` deterministically with sorted keys and compact separators."""

    return json.dumps(
        value,
        ensure_ascii=ensure_ascii,
        sort_keys=True,
        separators=(",", ":"),
    )


def sha256_hex(text: str) -> str:
    """Return the lowercase SHA-256 hex digest of UTF-8 ``text``."""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(value: object, *, ensure_ascii: bool = True) -> str:
    """Return the lowercase SHA-256 hex digest of ``canonical_json(value)``."""

    return sha256_hex(canonical_json(value, ensure_ascii=ensure_ascii))


def bounded_utf8_text(
    value: str,
    *,
    limit: int,
    suffix: str = "...",
) -> tuple[str, bool]:
    """Truncate ``value`` to at most ``limit`` UTF-8 bytes without splitting code points."""

    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value, False
    suffix_bytes = len(suffix.encode("utf-8"))
    if limit <= suffix_bytes:
        return encoded[: max(0, limit)].decode("utf-8", errors="ignore"), True
    prefix = encoded[: limit - suffix_bytes].decode("utf-8", errors="ignore")
    return f"{prefix}{suffix}", True


__all__ = [
    "bounded_utf8_text",
    "canonical_json",
    "now_utc",
    "sha256_hex",
    "sha256_json",
]
