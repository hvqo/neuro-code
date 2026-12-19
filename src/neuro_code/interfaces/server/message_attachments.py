"""Session-bound display metadata. Never open a client-supplied filesystem path."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

from neuro_code.application.sessions.attachments import (
    MAX_IMAGE_ATTACHMENT_BYTES,
    Attachment,
    compose_turn_input,
)
from neuro_code.domain.conversation.messages import (
    AttachmentInfo,
    ContentPart,
    ContentPartKind,
    Message,
    Role,
)
from neuro_code.interfaces.server.schemas import SessionMessageAttachmentSchema

_IMAGE = re.compile(r"data:(image/(?:png|jpeg|gif|webp));base64,")
_LEGACY_FILE = re.compile(r"(?:^|\n\n)\[Attached file: ([^\n\r]{1,255})\]\n")


def _name(value: str) -> str:
    return (
        re.split(r"[/\\]", value)[-1].replace("\n", "").replace("\r", "").replace("\0", "")[:255]
        or "attachment"
    )


def desktop_input(
    text: str,
    attachments: Sequence[Attachment],
    names: Sequence[str | None],
    key_for: Callable[[Path], str | None],
) -> tuple[str, tuple[ContentPart, ...]]:
    prompt, _ = compose_turn_input(text, attachments)
    parts = [ContentPart.from_text(text)] if text else []
    for i, attachment in enumerate(attachments):
        image = attachment.kind == "image"
        key = key_for(attachment.path) if image else None
        label = names[i] if key and i < len(names) else None
        info = AttachmentInfo(_name(label or attachment.path.name), attachment.size_bytes, key)
        part = attachment.part
        if not image:
            prefix = "\n" if text or any(p.kind is ContentPartKind.TEXT for p in parts) else ""
            part = ContentPart.from_text(
                f"{prefix}[Attached file: {attachment.path.name}]\n{part.text}"
            )
        parts.append(replace(part, attachment=info))
    return prompt, tuple(parts)


def visible_text(message: Message) -> str:
    if message.role is Role.USER and any(
        p.attachment and p.kind is ContentPartKind.TEXT for p in message.content_parts
    ):
        return "\n".join(
            p.text or ""
            for p in message.content_parts
            if p.kind is ContentPartKind.TEXT and not p.attachment
        )
    return message.content


def _id(session_id: str, index: int, slot: int, content: str) -> str:
    digest = hashlib.sha256(f"{session_id}:{index}:{slot}:".encode())
    digest.update(content.encode())
    return digest.hexdigest()


def attachments(
    message: Message, session_id: str, index: int, available: Callable[[str], bool]
) -> Iterator[tuple[SessionMessageAttachmentSchema, str | None]]:
    if message.role is not Role.USER or message.synthetic_reason is not None:
        return
    files = False
    for slot, part in enumerate(message.content_parts):
        info = part.attachment
        if part.kind is ContentPartKind.TEXT and info:
            files = True
            yield (
                SessionMessageAttachmentSchema(
                    attachment_id=_id(session_id, index, slot, part.text or ""),
                    filename=_name(info.filename),
                    kind="file",
                    mime_type="text/plain",
                    size_bytes=info.size_bytes,
                    available=True,
                ),
                None,
            )
        elif part.kind is ContentPartKind.IMAGE and part.url:
            match = _IMAGE.match(part.url)
            if not match:
                continue
            mime = match[1]
            length = len(part.url) - match.end()
            size = length // 4 * 3 - (2 if part.url.endswith("==") else int(part.url.endswith("=")))
            key = info.upload_key if info else None
            yield (
                SessionMessageAttachmentSchema(
                    attachment_id=_id(session_id, index, slot, part.url),
                    filename=_name(info.filename)
                    if info
                    else f"image-{slot + 1}.{mime.split('/')[1]}",
                    kind="image",
                    mime_type=mime,
                    size_bytes=max(0, size),
                    available=0 < size <= MAX_IMAGE_ATTACHMENT_BYTES
                    and (key is None or available(key)),
                ),
                part.url,
            )
    if not files:
        # Before metadata was recorded, file contents were inlined. Keep the
        # original text intact and never turn these labels into disk reads.
        matches = list(_LEGACY_FILE.finditer(message.content))[:8]
        for i, m in enumerate(matches):
            body = message.content[
                m.end() : matches[i + 1].start() if i + 1 < len(matches) else None
            ]
            yield (
                SessionMessageAttachmentSchema(
                    attachment_id=_id(session_id, index, -i - 1, body),
                    filename=_name(m[1]),
                    kind="file",
                    mime_type="text/plain",
                    size_bytes=len(body.encode()),
                    available=True,
                ),
                None,
            )


def session_image(
    items: Sequence[object], session_id: str, attachment_id: str, available: Callable[[str], bool]
) -> tuple[bytes, str] | None:
    for index, message in enumerate(items):
        if not isinstance(message, Message):
            continue
        for info, url in attachments(message, session_id, index, available):
            if info.attachment_id != attachment_id or not info.available or not url:
                continue
            try:
                data = base64.b64decode(url.partition(",")[2], validate=True)
            except (binascii.Error, ValueError):
                return None
            if len(data) == info.size_bytes:
                return data, info.mime_type
    return None
