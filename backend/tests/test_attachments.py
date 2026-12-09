"""Images and files attached to an agent-session message."""

import base64

import pytest

from app.services.attachments import AttachmentError, for_model, opencode_parts, to_blocks

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
TXT = "data:text/plain;base64," + base64.b64encode("secret: 鳳梨".encode()).decode()


def test_blocks_parts_and_model_fallback():
    blocks = to_blocks([{"name": "shot.png", "mime": "image/png", "data_url": PNG}, {"name": "n.txt", "mime": "", "data_url": TXT}])
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/png" and blocks[0]["_name"] == "shot.png"
    assert blocks[1]["_attachment"] == "n.txt" and "secret: 鳳梨" in blocks[1]["text"]

    parts = opencode_parts("look", blocks)
    assert parts[0]["type"] == "text" and parts[0]["text"].startswith("look") and "鳳梨" in parts[0]["text"]
    assert parts[1] == {"type": "file", "mime": "image/png", "filename": "shot.png", "url": PNG}

    assert for_model(blocks[0], "anthropic:claude-opus-5-5")["type"] == "image"
    assert for_model(blocks[0], "openai:gpt-4.1")["type"] == "text"


def test_rejects_binary_and_oversize():
    zip_url = "data:application/zip;base64," + base64.b64encode(b"PK\x03\x04\xff\xfe\x00").decode()
    with pytest.raises(AttachmentError):
        to_blocks([{"name": "a.zip", "data_url": zip_url}])
    with pytest.raises(AttachmentError):
        to_blocks([{"name": "x", "data_url": "not a data url"}])
    with pytest.raises(AttachmentError):
        to_blocks([{"name": f"{i}.png", "data_url": PNG} for i in range(11)])
