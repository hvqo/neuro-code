"""Authenticated composer discovery and clipboard images."""

from __future__ import annotations

import asyncio
import base64
import binascii
import zlib
from pathlib import Path

from aiohttp import web

from neuro_code.application.sessions.attachments import MAX_IMAGE_ATTACHMENT_BYTES
from neuro_code.application.sessions.item_queries import LoadSessionItemsRequest
from neuro_code.interfaces.server.message_attachments import session_image
from neuro_code.interfaces.server.routes.common import (
    API_PREFIX,
    get_runtime,
    json_model_response,
    parse_json_body,
)
from neuro_code.interfaces.server.schemas import (
    AttachmentUploadRequest,
    AttachmentUploadResponse,
    PromptCommandSchema,
    PromptCommandsResponse,
    WorkspaceFilesResponse,
)


async def _root(request: web.Request) -> Path:
    backend = get_runtime(request).backend
    sid = request.query.get("session_id")
    return await backend.worktrees.session_root(sid) if sid is not None else backend.workspace_root


async def files(request: web.Request) -> web.Response:
    limit = int(request.query.get("limit", "50"))
    query = request.query.get("q", "").strip()
    if not 1 <= limit <= 100 or len(query) > 256:
        raise web.HTTPBadRequest(reason="Invalid search parameters")
    results = await get_runtime(request).backend.search_files(await _root(request), query, limit)
    return json_model_response(WorkspaceFilesResponse(files=results))


async def commands(request: web.Request) -> web.Response:
    records = await get_runtime(request).backend.prompt_commands(await _root(request))
    return json_model_response(
        PromptCommandsResponse(
            commands=[
                PromptCommandSchema(name=name, description=desc, template=body, source=source)
                for name, desc, body, source in records
            ]
        )
    )


def _png(data: bytes) -> bool:
    pos = 8
    image = False
    if (
        data[8:16] != b"\x00\x00\x00\rIHDR"
        or not int.from_bytes(data[16:20])
        or not int.from_bytes(data[20:24])
    ):
        return False
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        end = pos + 8 + size
        if end + 4 > len(data) or zlib.crc32(data[pos + 4 : end]) != int.from_bytes(
            data[end : end + 4]
        ):
            return False
        if kind == b"IDAT" and size:
            image = True
        if kind == b"IEND":
            return image and not size and end + 4 == len(data)
        pos = end + 4
    return False


def _image_type(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and _png(data):
        return "image/png", "png"
    if (
        data.startswith(b"\xff\xd8\xff")
        and b"\xff\xda" in data
        and data.endswith(b"\xff\xd9")
        and len(data) > 32
    ):
        return "image/jpeg", "jpg"
    if (
        data.startswith((b"GIF87a", b"GIF89a"))
        and len(data) > 24
        and b"," in data[13:]
        and data.endswith(b";")
    ):
        return "image/gif", "gif"
    if (
        data.startswith(b"RIFF")
        and int.from_bytes(data[4:8], "little") == len(data) - 8
        and data[8:12] == b"WEBP"
        and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X")
        and len(data) > 24
    ):
        return "image/webp", "webp"
    raise web.HTTPBadRequest(reason="Unsupported or malformed image")


async def upload(request: web.Request) -> web.Response:
    body = await parse_json_body(request, AttachmentUploadRequest)
    if any(c in body.filename for c in "/\\:\x00\r\n") or body.filename in (".", ".."):
        raise web.HTTPBadRequest(reason="Invalid filename")
    if len(body.data) > 4 * ((MAX_IMAGE_ATTACHMENT_BYTES + 2) // 3):
        raise web.HTTPRequestEntityTooLarge(
            max_size=MAX_IMAGE_ATTACHMENT_BYTES, actual_size=len(body.data) * 3 // 4
        )
    try:
        raw = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise web.HTTPBadRequest(reason="Invalid base64 image") from error
    if len(raw) > MAX_IMAGE_ATTACHMENT_BYTES:
        raise web.HTTPRequestEntityTooLarge(
            max_size=MAX_IMAGE_ATTACHMENT_BYTES, actual_size=len(raw)
        )
    mime, suffix = _image_type(raw)
    if mime != body.mime_type:
        raise web.HTTPBadRequest(reason="Image type mismatch")
    path = await get_runtime(request).backend.upload_image(raw, suffix)
    return json_model_response(
        AttachmentUploadResponse(
            path=str(path), filename=body.filename, mime_type=mime, size_bytes=len(raw)
        ),
        status=201,
    )


async def get_image(request: web.Request) -> web.Response:
    backend = get_runtime(request).backend
    sid = request.match_info["session_id"]
    items = await backend.session_service.load_session_items(LoadSessionItemsRequest(sid))
    result = await asyncio.to_thread(
        session_image, items, sid, request.match_info["attachment_id"], backend.upload_exists
    )
    if not result:
        raise web.HTTPNotFound()
    data, mime = result
    try:
        detected, _ = _image_type(data)
    except web.HTTPBadRequest as error:
        raise web.HTTPNotFound() from error
    if detected != mime:
        raise web.HTTPNotFound()
    return web.Response(
        body=data,
        content_type=mime,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


def register_composer_routes(app: web.Application) -> None:
    async def cleanup(application: web.Application) -> None:
        from neuro_code.interfaces.server.routes.common import APP_RUNTIME_KEY

        await application[APP_RUNTIME_KEY].backend.prune_uploads()

    app.on_startup.append(cleanup)
    app.router.add_get(API_PREFIX + "/sessions/{session_id}/attachments/{attachment_id}", get_image)
    app.router.add_get(API_PREFIX + "/workspace/files", files)
    app.router.add_get(API_PREFIX + "/commands", commands)
    app.router.add_post(API_PREFIX + "/attachments/upload", upload)
