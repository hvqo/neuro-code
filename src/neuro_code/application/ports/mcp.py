"""Provider-independent MCP resources, prompts, and request callbacks.

与具体 SDK 无关的 MCP 资源、提示模板和请求回调契约。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

MAX_MCP_PROFILE_NAME_BYTES = 128
MAX_MCP_COMMAND_PARTS = 65
MAX_MCP_COMMAND_BYTES = 4 * 1024
MAX_MCP_URL_BYTES = 8 * 1024
MAX_MCP_ENV_VARIABLES = 64
MAX_MCP_HEADERS = 64
_MCP_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MCP_HTTP_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_MCP_RESERVED_HTTP_HEADERS = frozenset(
    {
        "accept",
        "connection",
        "content-length",
        "content-type",
        "host",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


@dataclass(frozen=True, slots=True)
class McpServerProfile:
    """Explicit configuration for one session-scoped CLI/TUI MCP server.

    为 CLI/TUI 会话级 MCP 服务器提供显式配置(支持 stdio 与 Streamable HTTP/SSE).
    """

    name: str
    transport: Literal["stdio", "http", "sse"] = "stdio"
    command: tuple[str, ...] = ()
    url: str | None = None
    environment: Mapping[str, str] = field(default_factory=dict, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    enabled: bool = True
    namespace_tools: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("MCP server profile name must be non-empty")
        if (
            "\x00" in self.name
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in self.name)
            or len(self.name.encode("utf-8")) > MAX_MCP_PROFILE_NAME_BYTES
        ):
            raise ValueError("MCP server profile name is invalid")
        if self.transport not in {"stdio", "http", "sse"}:
            raise ValueError("MCP server transport must be 'stdio', 'http', or 'sse'")
        if not isinstance(self.enabled, bool):
            raise ValueError("MCP server enabled must be boolean")
        if not isinstance(self.namespace_tools, bool):
            raise ValueError("MCP server namespace_tools must be boolean")

        normalized_command = tuple(self.command)
        normalized_env = dict(self.environment)
        normalized_headers = dict(self.headers)
        if self.transport == "stdio":
            if (
                not normalized_command
                or len(normalized_command) > MAX_MCP_COMMAND_PARTS
                or any(
                    not isinstance(part, str)
                    or not part
                    or "\x00" in part
                    or len(part.encode("utf-8")) > MAX_MCP_COMMAND_BYTES
                    for part in normalized_command
                )
            ):
                raise ValueError("stdio MCP server requires a non-empty command array")
            if self.url is not None:
                raise ValueError("stdio MCP server must not specify url")
            if normalized_headers:
                raise ValueError("stdio MCP server must not specify headers")
            if len(normalized_env) > MAX_MCP_ENV_VARIABLES:
                raise ValueError("stdio MCP server has too many environment variables")
            seen_env: set[str] = set()
            for key, value in normalized_env.items():
                if (
                    not isinstance(key, str)
                    or not isinstance(value, str)
                    or not _MCP_ENV_NAME.fullmatch(key)
                    or "\x00" in value
                ):
                    raise ValueError(f"invalid MCP environment variable: {key!r}")
                folded = key.casefold()
                if folded in seen_env:
                    raise ValueError(f"duplicate MCP environment variable: {key!r}")
                seen_env.add(folded)
        else:
            if normalized_command:
                raise ValueError("HTTP/SSE MCP server must not specify command")
            if normalized_env:
                raise ValueError("HTTP/SSE MCP server must not specify environment")
            if (
                not isinstance(self.url, str)
                or not self.url
                or "\x00" in self.url
                or len(self.url.encode("utf-8")) > MAX_MCP_URL_BYTES
            ):
                raise ValueError("HTTP/SSE MCP server requires a valid url")
            try:
                parsed = urlsplit(self.url)
                port = parsed.port
            except ValueError as error:
                raise ValueError("HTTP/SSE MCP server url is invalid") from error
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.hostname is None
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
                or (port is not None and not 0 < port <= 65_535)
            ):
                raise ValueError("HTTP/SSE MCP server url is invalid")
            if len(normalized_headers) > MAX_MCP_HEADERS:
                raise ValueError("HTTP/SSE MCP server has too many headers")
            seen_headers: set[str] = set()
            for key, value in normalized_headers.items():
                if (
                    not isinstance(key, str)
                    or not isinstance(value, str)
                    or not _MCP_HTTP_HEADER_NAME.fullmatch(key)
                    or "\x00" in value
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
                ):
                    raise ValueError(f"invalid MCP HTTP header: {key!r}")
                folded = key.casefold()
                if folded in _MCP_RESERVED_HTTP_HEADERS or folded in seen_headers:
                    raise ValueError(f"reserved or duplicate MCP HTTP header: {key!r}")
                seen_headers.add(folded)

        object.__setattr__(self, "command", normalized_command)
        object.__setattr__(self, "environment", MappingProxyType(normalized_env))
        object.__setattr__(self, "headers", MappingProxyType(normalized_headers))


@dataclass(frozen=True, slots=True)
class McpResource:
    server_name: str
    name: str
    uri: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None
    size: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "server": self.server_name,
            "name": self.name,
            "uri": self.uri,
        }
        for name, value in (
            ("title", self.title),
            ("description", self.description),
            ("mimeType", self.mime_type),
            ("size", self.size),
        ):
            if value is not None:
                result[name] = value
        return result


@dataclass(frozen=True, slots=True)
class McpResourceTemplate:
    server_name: str
    name: str
    uri_template: str
    title: str | None = None
    description: str | None = None
    mime_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "server": self.server_name,
            "name": self.name,
            "uriTemplate": self.uri_template,
        }
        for name, value in (
            ("title", self.title),
            ("description", self.description),
            ("mimeType", self.mime_type),
        ):
            if value is not None:
                result[name] = value
        return result


@dataclass(frozen=True, slots=True)
class McpPrompt:
    server_name: str
    name: str
    title: str | None = None
    description: str | None = None
    arguments: tuple[Mapping[str, Any], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "arguments", tuple(dict(argument) for argument in self.arguments))

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"server": self.server_name, "name": self.name}
        for name, value in (("title", self.title), ("description", self.description)):
            if value is not None:
                result[name] = value
        if self.arguments:
            result["arguments"] = [dict(argument) for argument in self.arguments]
        return result


@dataclass(frozen=True, slots=True)
class McpResourceContent:
    uri: str
    mime_type: str | None = None
    text: str | None = None
    blob: str | None = None

    def __post_init__(self) -> None:
        if (self.text is None) == (self.blob is None):
            raise ValueError("MCP resource content must contain exactly one text or blob")

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"uri": self.uri}
        if self.mime_type is not None:
            result["mimeType"] = self.mime_type
        if self.text is not None:
            result["text"] = self.text
        if self.blob is not None:
            result["blob"] = self.blob
        return result


@dataclass(frozen=True, slots=True)
class McpPromptMessage:
    role: str
    content: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.role not in {"user", "assistant"}:
            raise ValueError("MCP prompt message role is invalid")
        object.__setattr__(self, "content", dict(self.content))

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "content": dict(self.content)}


class McpSamplingHandler(Protocol):
    async def __call__(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model_preferences: Mapping[str, Any] | None = None,
        system_prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> Mapping[str, Any]: ...


class McpElicitationHandler(Protocol):
    async def __call__(
        self,
        message: str,
        schema: Mapping[str, Any] | None = None,
        *,
        url: str | None = None,
    ) -> Mapping[str, Any]: ...


__all__ = [
    "McpElicitationHandler",
    "McpPrompt",
    "McpPromptMessage",
    "McpResource",
    "McpResourceContent",
    "McpResourceTemplate",
    "McpSamplingHandler",
    "McpServerProfile",
]
