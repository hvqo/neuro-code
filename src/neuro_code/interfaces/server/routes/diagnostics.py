"""Allowlisted desktop diagnostics. Never serialize configuration or trace records."""

from __future__ import annotations

import os
import platform
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from aiohttp import web

from neuro_code import __version__
from neuro_code.application.ports.git_inspection import GitInspectionError, GitInspectionView
from neuro_code.interfaces.server.routes.common import (
    APP_TOKEN_KEY,
    get_runtime,
    json_model_response,
)
from neuro_code.interfaces.server.schemas import (
    DiagnosticExtension,
    DiagnosticExtensions,
    DiagnosticGit,
    DiagnosticProvider,
    DiagnosticSandbox,
    DiagnosticsResponse,
    DiagnosticTrace,
)
from neuro_code.shared.redaction import redact_sensitive_text


def _public_url(value: str | None) -> str | None:
    # Custom paths, userinfo, queries and fragments may carry opaque credentials.
    if not value:
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname:
            return None
        host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
        port = f":{url.port}" if url.port else ""
        path = url.path if re.fullmatch(r"/v[0-9]+/?", url.path) else ""
        return f"{url.scheme}://{host}{port}{path}"
    except ValueError:
        return None


async def diagnostics_handler(request: web.Request) -> web.Response:
    runtime = get_runtime(request)
    backend = runtime.backend
    secrets = (
        request.app[APP_TOKEN_KEY],
        *runtime.redaction_values(),
        *(
            value
            for key, value in os.environ.items()
            if re.search(r"token|password|passwd|secret|api_?key|private_?key|proxy", key, re.I)
        ),
    )

    def clean(text: str) -> str:
        return redact_sensitive_text(text, explicit_values=secrets)[:512]

    git = DiagnosticGit()
    try:
        repo = (
            await backend.git_inspection.inspect(backend.workspace_root, GitInspectionView.STATUS)
        ).repository
        git = DiagnosticGit(
            is_repository=True,
            branch=clean(repo.branch) if repo.branch else None,
            head_sha=clean(repo.head_sha)[:12] if repo.head_sha else None,
        )
    except GitInspectionError:
        pass
    sandbox = backend.sandbox_profile
    extensions = await backend.discover_extensions()
    session_id = request.query.get("session_id")
    latest = runtime.trace_for_session(session_id).latest if session_id else None
    trace = None
    if latest:
        trace = DiagnosticTrace(
            status=clean(latest.status),
            duration_ms=latest.duration_ms,
            model_steps=latest.summary.model_steps,
            tool_calls=latest.summary.tool_calls,
            retries=latest.summary.retries,
            dropped_records=latest.dropped_records,
        )
    payload = DiagnosticsResponse(
        generated_at=datetime.now(UTC).isoformat(),
        app_version=__version__,
        python_version=platform.python_version(),
        platform=clean(platform.system()),
        workspace=clean(str(backend.workspace_root)),
        git=git,
        sandbox=DiagnosticSandbox(
            profile=sandbox.value,
            enabled=sandbox.enabled,
            workspace_writable=sandbox.workspace_writable,
            restricts_child_network=sandbox.restricts_child_network,
        ),
        providers=[
            DiagnosticProvider(
                name=clean(p.name),
                protocol=clean(p.protocol),
                model=clean(p.model),
                base_url=clean(url) if (url := _public_url(p.base_url)) else None,
                has_api_key=p.credential_configured,
                is_active=p.selected,
            )
            for p in backend.list_provider_profiles().profiles
        ],
        extensions=DiagnosticExtensions(
            skills_count=len(extensions.skills),
            skills=[clean(s.name) for s in extensions.skills[:100]],
            mcp_count=len(extensions.mcp_servers),
            mcp_servers=[
                DiagnosticExtension(
                    name=clean(m.name), transport=clean(m.transport), enabled=m.enabled
                )
                for m in extensions.mcp_servers[:100]
            ],
            lsp_count=len(extensions.lsp_servers),
            lsp_servers=[
                DiagnosticExtension(name=clean(server.name), enabled=server.enabled)
                for server in extensions.lsp_servers[:100]
            ],
        ),
        worktrees_count=len((await backend.worktrees.list_current()).worktrees),
        running_terminals_count=sum(
            t.summary.status == "running" for t in runtime.terminals.entries.values()
        ),
        session_trace_summary=trace,
    )
    response = json_model_response(payload)
    response.headers["Cache-Control"] = "no-store"
    return response
