"""Shared helpers and typed AppKeys for desktop server routes."""

from __future__ import annotations

import json
from collections.abc import Callable

from aiohttp import web
from pydantic import BaseModel, ValidationError

from neuro_code.interfaces.server.runtime import DesktopServerRuntime
from neuro_code.interfaces.server.schemas import API_VERSION
from neuro_code.shared.errors import ConfigurationError

API_PREFIX = f"/api/{API_VERSION}"

APP_RUNTIME_KEY: web.AppKey[DesktopServerRuntime] = web.AppKey(
    "desktop_server_runtime",
    DesktopServerRuntime,
)
APP_TOKEN_KEY: web.AppKey[str] = web.AppKey("desktop_server_token", str)
APP_REDACTION_KEY: web.AppKey[Callable[[], tuple[str, ...]]] = web.AppKey(
    "desktop_server_redactions",
    Callable,  # type: ignore[arg-type]
)


def get_runtime(request: web.Request) -> DesktopServerRuntime:
    """Return the ``DesktopServerRuntime`` attached to the aiohttp application."""

    return request.app[APP_RUNTIME_KEY]


async def parse_json_body[TModel: BaseModel](
    request: web.Request,
    model_type: type[TModel],
    *,
    allow_empty: bool = False,
) -> TModel:
    """Parse and strictly validate a JSON request body against a Pydantic model."""

    raw_bytes = await request.read()
    if not raw_bytes.strip():
        if allow_empty:
            data: object = {}
        else:
            raise ConfigurationError("request body must be valid JSON")
    else:
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ConfigurationError(f"invalid JSON request body: {error}") from error
    if not isinstance(data, dict):
        raise ConfigurationError("request body must be a JSON object")
    try:
        return model_type.model_validate(data)
    except ValidationError as error:
        first = error.errors()[0] if error.errors() else None
        if first is not None:
            loc = ".".join(str(part) for part in first.get("loc", ()))
            msg = str(first.get("msg", "validation failed"))
            detail = f"{loc}: {msg}" if loc else msg
        else:
            detail = "request validation failed"
        raise ConfigurationError(f"invalid request payload: {detail}") from error


def json_model_response(model: BaseModel, *, status: int = 200) -> web.Response:
    """Serialize a Pydantic response model to an aiohttp JSON response."""

    return web.json_response(model.model_dump(mode="json"), status=status)


__all__ = [
    "API_PREFIX",
    "APP_REDACTION_KEY",
    "APP_RUNTIME_KEY",
    "APP_TOKEN_KEY",
    "get_runtime",
    "json_model_response",
    "parse_json_body",
]
