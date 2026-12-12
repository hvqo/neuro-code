"""Lossless edits of the user MCP table. Other configuration layers are read-only."""

from __future__ import annotations

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import tomlkit
from tomlkit.exceptions import TOMLKitError

from neuro_code.application.ports.configuration import AppConfig
from neuro_code.application.ports.mcp import McpServerProfile
from neuro_code.bootstrap.configuration import _mcp_servers_from_data, _read_toml
from neuro_code.interfaces.server.schemas import McpExtensionSchema, UpdateMcpRequest
from neuro_code.shared.errors import ConfigurationError
from neuro_code.shared.redaction import redact_sensitive_text

_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}")


def external_names(config: AppConfig) -> set[str]:
    paths = set(config.loaded_files) | {config.cwd / ".neuro-code" / "config.toml"}
    paths.discard(config.state_dir / "config.toml")
    return {
        name
        for path in paths
        if path.is_file()
        for name in _read_toml(path).get("mcp", {}).get("servers", {})
    }


def summary(profile: McpServerProfile, external: set[str]) -> McpExtensionSchema:
    secrets = [*profile.environment.values(), *profile.headers.values()]

    def sensitive(value: str) -> bool:
        return redact_sensitive_text(value, explicit_values=secrets) != value

    command, *args = profile.command or ("",)
    hidden_args = any(
        sensitive(arg) or re.search(r"(?i)token|password|secret|key|auth|bearer", arg)
        for arg in args
    )
    hidden_url = bool(profile.url and ("?" in profile.url or sensitive(profile.url)))
    return McpExtensionSchema(
        name=profile.name,
        transport=profile.transport,
        enabled=profile.enabled,
        status="configured" if profile.enabled else "disabled",
        command=command if command and not sensitive(command) else None,
        args=[] if hidden_args else args,
        url=None if hidden_url else profile.url,
        args_hidden=hidden_args,
        url_hidden=hidden_url,
        env_keys=sorted(profile.environment),
        header_keys=sorted(profile.headers),
        source="external"
        if profile.name in external or not _NAME.fullmatch(profile.name) or ".." in profile.name
        else "managed",
        has_secret=bool(secrets or hidden_args or hidden_url),
    )


def _update(entry: Any, request: UpdateMcpRequest) -> None:
    if request.url and any(c.isspace() for c in request.url):
        raise ValueError("Invalid URL")
    old = entry.get("transport", "http" if "url" in entry else "stdio")
    if request.transport and (request.transport == "stdio") != (old == "stdio"):
        for key in ("command", "args", "environment", "env", "url", "headers"):
            entry.pop(key, None)
    if isinstance(entry.get("command"), list) and (
        request.command is not None or request.args is not None
    ):
        command, *args = entry["command"]
        entry["command"] = command
        entry["args"] = [*args, *entry.get("args", [])]
    for key in ("transport", "enabled", "command", "args", "url"):
        value = getattr(request, key)
        if value is not None:
            entry[key] = value
    for key, changes in (
        ("environment" if "environment" in entry else "env", request.env),
        ("headers", request.headers),
    ):
        if changes is None:
            continue
        if key not in entry:
            entry[key] = {}
        for name, secret in changes.items():
            if secret is None:
                entry[key].pop(name, None)
            elif secret or name not in entry[key]:
                entry[key][name] = secret


def replace_config(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.close()
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def edit_config(
    config: AppConfig, name: str, request: UpdateMcpRequest | None, *, create: bool
) -> bytes | None:
    if request is not None and not create and not request.model_dump(exclude_none=True):
        raise ValueError("Empty MCP update")
    if not _NAME.fullmatch(name) or ".." in name:
        raise ValueError("Invalid MCP name")
    path = config.state_dir / "config.toml"
    if path.is_symlink() or path.resolve() != path:
        raise ValueError("Unsafe MCP configuration file")
    original = path.read_bytes() if path.exists() else None
    try:
        doc = tomlkit.parse(original or b"")
        if "mcp" not in doc:
            doc["mcp"] = {}
        mcp: Any = doc["mcp"]
        if "servers" not in mcp:
            mcp["servers"] = {}
        servers = mcp["servers"]
        if name in external_names(config) or (create and name in servers):
            raise FileExistsError
        if create:
            servers[name] = {}
        elif name not in servers:
            raise FileNotFoundError
        if request is None:
            del servers[name]
        else:
            _update(servers[name], request)
        _mcp_servers_from_data(doc.unwrap())
        data = tomlkit.dumps(doc).encode()
    except (
        ConfigurationError,
        TOMLKitError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as error:
        raise ValueError("Invalid MCP configuration") from error
    if (path.read_bytes() if path.exists() else None) != original:
        raise FileExistsError
    replace_config(path, data)
    return original
