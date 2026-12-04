"""Canonical SQLite-backed implementation of the SessionStore port.

The public store is assembled from bounded persistence owners. Each mixin
contains one cohesive repository responsibility; this module owns only the
public class identity and composition.

定义 SessionStore 端口的规范 SQLite 实现. 公共存储由有界的持久化 owner 组合而成,
每个 mixin 只包含一个内聚的 repository 职责; 本模块仅负责公共类身份与组合.
"""

from __future__ import annotations

from neuro_code.infrastructure.persistence.sqlite_session_connection import (
    SqliteSessionConnectionMixin,
)
from neuro_code.infrastructure.persistence.sqlite_session_constants import SCHEMA_VERSION
from neuro_code.infrastructure.persistence.sqlite_session_core import CoreMixin
from neuro_code.infrastructure.persistence.sqlite_session_plans import PlansMixin
from neuro_code.infrastructure.persistence.sqlite_session_subagents import SubagentsMixin
from neuro_code.infrastructure.persistence.sqlite_session_turns import TurnsMixin
from neuro_code.infrastructure.persistence.sqlite_session_working_set import WorkingSetMixin


class SqliteSessionStore(
    SqliteSessionConnectionMixin,
    CoreMixin,
    TurnsMixin,
    PlansMixin,
    SubagentsMixin,
    WorkingSetMixin,
):
    """SQLite-backed implementation of the application SessionStore port."""


__all__ = ["SCHEMA_VERSION", "SqliteSessionStore"]
