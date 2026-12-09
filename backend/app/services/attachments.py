"""Images and files a person attaches to an agent-session message.

Stored inside the user message as content blocks the Messages API understands, so the conversation keeps them:
  * images / PDFs: ``{"type": "image"|"document", "source": {"type": "base64", ...}, "_name": ...}``
  * text files: ``{"type": "text", "text": "<attached_file …>…</attached_file>", "_attachment": name}``
"""
from __future__ import annotations

import base64
import binascii
from typing import Any

IMAGE_MIMES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
DOC_MIMES = {"application/pdf"}
MAX_FILES = 10
MAX_BINARY_BYTES = 8 * 1024 * 1024
MAX_TEXT_BYTES = 400 * 1024


class AttachmentError(ValueError):
    pass


def _decode(data_url: str) -> tuple[str, bytes]:
    if not data_url.startswith("data:") or ";base64," not in data_url:
        raise AttachmentError("Attachments must be sent as base64 data URLs")
    head, b64 = data_url[5:].split(";base64,", 1)
    try:
        return head.lower(), base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AttachmentError("An attachment is not valid base64") from exc


def to_blocks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(items) > MAX_FILES:
        raise AttachmentError(f"Attach at most {MAX_FILES} files at a time")
    blocks: list[dict[str, Any]] = []
    for it in items:
        name = str(it.get("name") or "file")[:200].replace("\n", " ")
        mime, raw = _decode(str(it.get("data_url") or ""))
        mime = (str(it.get("mime") or "") or mime).lower()
        if mime in IMAGE_MIMES or mime in DOC_MIMES:
            if len(raw) > MAX_BINARY_BYTES:
                raise AttachmentError(f"{name} is larger than {MAX_BINARY_BYTES // (1024 * 1024)} MB")
            kind = "image" if mime in IMAGE_MIMES else "document"
            blocks.append({"type": kind, "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(raw).decode()},
                           "_name": name})
            continue
        if len(raw) > MAX_TEXT_BYTES:
            raise AttachmentError(f"{name} is larger than {MAX_TEXT_BYTES // 1024} KB (text files only)")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AttachmentError(f"{name}: only images, PDFs and text files can be attached") from exc
        blocks.append({"type": "text", "text": f'<attached_file name="{name}">\n{text}\n</attached_file>', "_attachment": name})
    return blocks


def opencode_parts(text: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The prompt parts for the opencode engine: text (with text files inline) plus file parts for images and PDFs."""
    texts = [text] + [b["text"] for b in blocks if b.get("type") == "text"]
    parts: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(t for t in texts if t)}]
    for b in blocks:
        if b.get("type") in {"image", "document"}:
            src = b["source"]
            parts.append({"type": "file", "mime": src["media_type"], "filename": b.get("_name") or "file",
                          "url": f"data:{src['media_type']};base64,{src['data']}"})
    return parts


def for_model(block: dict[str, Any], provider_kind: str) -> dict[str, Any]:
    """Images/PDFs go to Claude as-is; other providers on the built-in path get a note instead."""
    if block.get("type") in {"image", "document"} and not provider_kind.startswith("anthropic"):
        return {"type": "text", "text": f"[The person attached {block.get('_name') or 'a file'}; this model path cannot view it.]"}
    return block
