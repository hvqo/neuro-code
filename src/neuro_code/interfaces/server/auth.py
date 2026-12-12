"""Fail-closed loopback, Bearer token, Origin, and sanitization boundaries."""

from __future__ import annotations

import hmac
import ipaddress
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TextIO
from urllib.parse import urlsplit

from aiohttp import web
from aiohttp.typedefs import Handler, Middleware

from neuro_code.application.ports.worktree import WorktreeError, WorktreeFailureKind
from neuro_code.interfaces.server.schemas import ErrorResponse
from neuro_code.shared.errors import (
    ConfigurationError,
    NeuroCodeError,
    PermissionDenied,
    SessionError,
    TerminalError,
)
from neuro_code.shared.redaction import redact_sensitive_text

SERVER_TOKEN_ENV_VAR = "NEURO_SERVER_TOKEN"
MAX_TOKEN_CHARS = 4096
HEALTH_PATH = "/api/v1/health"
_WS_PREFIX = "/api/v1/ws/"
_WS_PROTOCOL_TOKEN_PREFIX = "neuro-auth."
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True, slots=True)
class ResolvedServerToken:
    """Resolved authentication secret for one server process."""

    value: str
    generated: bool = False


def is_loopback_host(host: str) -> bool:
    """Return True only for canonical loopback bind hosts."""

    cleaned = host.strip()
    if not cleaned:
        return False
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    lowered = cleaned.casefold()
    if lowered == "localhost":
        return True
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    return address.is_loopback


def validate_loopback_host(host: str) -> str:
    """Normalize and enforce a loopback-only bind host."""

    if not is_loopback_host(host):
        raise ConfigurationError(
            "desktop server may only bind to a loopback host (127.0.0.1, ::1, or localhost)"
        )
    cleaned = host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        return cleaned[1:-1]
    return cleaned


def _validate_token_value(raw: str, *, source: str) -> str:
    token = raw.strip()
    if not token:
        raise ConfigurationError(f"server authentication token from {source} must not be empty")
    if len(token) > MAX_TOKEN_CHARS:
        raise ConfigurationError(
            f"server authentication token from {source} exceeds {MAX_TOKEN_CHARS} characters"
        )
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in token):
        raise ConfigurationError(
            f"server authentication token from {source} must not contain whitespace or control characters"
        )
    return token


def resolve_server_token(
    *,
    environ: Mapping[str, str],
    token_stdin: bool = False,
    dev_generate_token: bool = False,
    stdin_stream: TextIO | None = None,
) -> ResolvedServerToken:
    """Resolve the required server authentication token without CLI argv exposure."""

    if token_stdin:
        stream = sys.stdin if stdin_stream is None else stdin_stream
        line = stream.readline()
        return ResolvedServerToken(
            value=_validate_token_value(line, source="--token-stdin"),
            generated=False,
        )

    env_token = environ.get(SERVER_TOKEN_ENV_VAR)
    if env_token is not None and env_token.strip():
        return ResolvedServerToken(
            value=_validate_token_value(env_token, source=SERVER_TOKEN_ENV_VAR),
            generated=False,
        )

    if dev_generate_token:
        return ResolvedServerToken(value=secrets.token_urlsafe(32), generated=True)

    raise ConfigurationError(
        f"server authentication token is required; set {SERVER_TOKEN_ENV_VAR}, "
        "pass --token-stdin, or pass --dev-generate-token"
    )


def verify_bearer_token(header_value: str | None, expected_token: str) -> bool:
    """Verify an HTTP ``Authorization: Bearer <token>`` header in constant time."""

    if not header_value or not expected_token:
        return False
    parts = header_value.strip().split(None, 1)
    if len(parts) != 2 or parts[0].casefold() != "bearer":
        return False
    candidate = parts[1].strip()
    if not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected_token.encode("utf-8"))


def is_allowed_origin(origin: str | None) -> bool:
    """Check whether a WebSocket ``Origin`` header is permitted.

    Permits absent Origin (native Electron / CLI clients), Electron custom
    ``app://`` and ``file://`` origins, and loopback ``http://localhost[:port]``,
    ``http://127.0.0.1[:port]``, and ``http://[::1][:port]``.
    """

    if origin is None or origin == "":
        return True
    cleaned = origin.strip()
    if not cleaned or cleaned.casefold() == "null":
        return False
    if any(ord(ch) < 33 or ord(ch) == 127 for ch in cleaned):
        return False
    try:
        parsed = urlsplit(cleaned)
        _ = parsed.port
    except ValueError:
        return False
    scheme = parsed.scheme.casefold()
    if scheme in {"app", "file"}:
        return (
            parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
        )
    if scheme == "http":
        hostname = parsed.hostname.casefold() if parsed.hostname is not None else None
        if hostname not in _LOOPBACK_HOSTNAMES:
            return False
        return (
            parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        )
    return False


def _extract_websocket_token(request: web.Request) -> str | None:
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.strip().split(None, 1)
        if len(parts) == 2 and parts[0].casefold() == "bearer" and parts[1].strip():
            return parts[1].strip()
    query_token = request.query.get("token")
    if query_token and query_token.strip():
        return query_token.strip()
    protocol_header = request.headers.get("Sec-WebSocket-Protocol")
    if protocol_header:
        for entry in protocol_header.split(","):
            token_entry = entry.strip()
            if token_entry.startswith(_WS_PROTOCOL_TOKEN_PREFIX):
                candidate = token_entry[len(_WS_PROTOCOL_TOKEN_PREFIX) :].strip()
                if candidate:
                    return candidate
    return None


def verify_websocket_auth(request: web.Request, expected_token: str) -> tuple[bool, int, str]:
    """Verify both Origin allowlist and authentication token for WS handshakes."""

    origin = request.headers.get("Origin")
    if not is_allowed_origin(origin):
        return False, 403, "origin is not allowed for desktop server WebSocket"
    candidate = _extract_websocket_token(request)
    if candidate is None or not hmac.compare_digest(
        candidate.encode("utf-8"), expected_token.encode("utf-8")
    ):
        return False, 401, "missing or invalid authentication token"
    return True, 200, ""


def sanitize_text(
    text: str,
    *,
    redaction_values: Sequence[str] = (),
    max_chars: int = 200_000,
    strip: bool = False,
) -> str:
    """Redact credentials and bound arbitrary text while preserving empty strings."""

    redacted = redact_sensitive_text(
        text.replace("\x00", ""),
        explicit_values=redaction_values,
    )
    if strip:
        redacted = redacted.strip()
    if len(redacted) > max_chars:
        return f"{redacted[:max_chars]}..."
    return redacted


def sanitize_error_message(
    message: str,
    *,
    redaction_values: Sequence[str] = (),
    max_chars: int = 600,
) -> str:
    """Redact credentials and bound error text before sending over HTTP/WS."""

    redacted = sanitize_text(
        message,
        redaction_values=redaction_values,
        max_chars=max_chars,
        strip=True,
    )
    if not redacted:
        return "request failed"
    return redacted


def json_error_response(
    *,
    status: int,
    code: str,
    message: str,
    redaction_values: Sequence[str] = (),
    detail: dict[str, object] | None = None,
) -> web.Response:
    """Build a sanitized JSON error response matching ``ErrorResponse``."""

    payload = ErrorResponse(
        code=code,
        message=sanitize_error_message(message, redaction_values=redaction_values),
        detail=detail,
    )
    return web.json_response(
        payload.model_dump(mode="json", exclude_none=True),
        status=status,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def create_auth_middleware(
    expected_token: str,
    *,
    redaction_values_provider: Callable[[], Sequence[str]] | None = None,
) -> Middleware:
    """Create the fail-closed authentication and error-sanitization middleware."""

    def _redactions() -> tuple[str, ...]:
        values: list[str] = [expected_token]
        if redaction_values_provider is not None:
            values.extend(redaction_values_provider())
        return tuple(dict.fromkeys(item for item in values if item))

    def _apply_cors(response: web.StreamResponse, origin: str | None) -> web.StreamResponse:
        if origin and is_allowed_origin(origin) and not isinstance(response, web.WebSocketResponse):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        return response

    @web.middleware
    async def auth_and_error_middleware(
        request: web.Request,
        handler: Handler,
    ) -> web.StreamResponse:
        path = request.path
        origin = request.headers.get("Origin")
        is_health = path == HEALTH_PATH and request.method == "GET"

        if request.method == "OPTIONS" and path.startswith("/api/v1/"):
            if origin and is_allowed_origin(origin):
                return web.Response(
                    status=204,
                    headers={
                        "Access-Control-Allow-Origin": origin,
                        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                        "Access-Control-Allow-Headers": "Authorization, Content-Type, Accept",
                        "Access-Control-Max-Age": "600",
                        "Vary": "Origin",
                        "Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff",
                    },
                )
            return json_error_response(
                status=403,
                code="forbidden_origin",
                message="origin is not allowed for desktop server",
                redaction_values=_redactions(),
            )

        if not is_health and path.startswith("/api/v1/"):
            if path.startswith(_WS_PREFIX):
                ok, status, reason = verify_websocket_auth(request, expected_token)
                if not ok:
                    return _apply_cors(
                        json_error_response(
                            status=status,
                            code="forbidden_origin" if status == 403 else "unauthorized",
                            message=reason,
                            redaction_values=_redactions(),
                        ),
                        origin,
                    )
            else:
                auth_header = request.headers.get("Authorization")
                if not verify_bearer_token(auth_header, expected_token):
                    return _apply_cors(
                        json_error_response(
                            status=401,
                            code="unauthorized",
                            message="missing or invalid Bearer token",
                            redaction_values=_redactions(),
                        ),
                        origin,
                    )

        try:
            response = await handler(request)
        except web.HTTPException as http_error:
            if http_error.status == 404:
                return _apply_cors(
                    json_error_response(
                        status=404,
                        code="not_found",
                        message="endpoint not found",
                        redaction_values=_redactions(),
                    ),
                    origin,
                )
            if http_error.status == 405:
                return _apply_cors(
                    json_error_response(
                        status=405,
                        code="method_not_allowed",
                        message="method not allowed",
                        redaction_values=_redactions(),
                    ),
                    origin,
                )
            return _apply_cors(
                json_error_response(
                    status=http_error.status,
                    code="http_error",
                    message=http_error.reason or "request failed",
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except WorktreeError as error:
            status = 409
            if error.kind is WorktreeFailureKind.UNMANAGED:
                status = 404
            elif error.kind in {
                WorktreeFailureKind.INVALID_REF,
                WorktreeFailureKind.INVALID_REVISION,
                WorktreeFailureKind.NOT_REPOSITORY,
                WorktreeFailureKind.NOT_AVAILABLE,
            }:
                status = 400
            return _apply_cors(
                json_error_response(
                    status=status,
                    code=f"worktree_{error.kind.value}",
                    detail=error.detail,
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except SessionError as error:
            lowered = str(error).casefold()
            is_missing = "not found" in lowered or "unknown session" in lowered
            return _apply_cors(
                json_error_response(
                    status=404 if is_missing else 400,
                    code="session_not_found" if is_missing else "session_error",
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except PermissionDenied as error:
            return _apply_cors(
                json_error_response(
                    status=403,
                    code="permission_denied",
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except (ConfigurationError, ValueError) as error:
            return _apply_cors(
                json_error_response(
                    status=400,
                    code="invalid_request",
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except TerminalError as error:
            return _apply_cors(
                json_error_response(
                    status=400,
                    code="terminal_error",
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except NeuroCodeError as error:
            return _apply_cors(
                json_error_response(
                    status=500,
                    code="application_error",
                    message=str(error),
                    redaction_values=_redactions(),
                ),
                origin,
            )
        except Exception:
            # Never expose raw exception messages or tracebacks to clients.
            return _apply_cors(
                json_error_response(
                    status=500,
                    code="internal_error",
                    message="internal server error",
                    redaction_values=_redactions(),
                ),
                origin,
            )

        if not isinstance(response, web.WebSocketResponse):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            _apply_cors(response, origin)
        return response

    return auth_and_error_middleware


__all__ = [
    "HEALTH_PATH",
    "MAX_TOKEN_CHARS",
    "SERVER_TOKEN_ENV_VAR",
    "ResolvedServerToken",
    "create_auth_middleware",
    "is_allowed_origin",
    "is_loopback_host",
    "json_error_response",
    "resolve_server_token",
    "sanitize_error_message",
    "sanitize_text",
    "validate_loopback_host",
    "verify_bearer_token",
    "verify_websocket_auth",
]
