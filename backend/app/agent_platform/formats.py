"""Small parsers for the opencode file formats, with no third-party dependency.

* JSONC (comments + trailing commas), as accepted by ``opencode.jsonc``.
* Markdown agent files: a YAML-like frontmatter block followed by the system prompt body.
  Only the subset opencode agent files use is supported: scalars, nested maps by indentation,
  ``- item`` lists, inline ``[a, b]`` lists and lists of ``{action: x, resource: y}`` maps.
"""

from __future__ import annotations

import json
import re
from typing import Any


def strip_jsonc(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(c)
            i += 1
    cleaned = "".join(out)
    # trailing commas before } or ]
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def parse_jsonc(text: str) -> dict[str, Any]:
    data = json.loads(strip_jsonc(text) or "{}")
    if not isinstance(data, dict):
        raise ValueError("opencode config must be a JSON object")
    return data


def _scalar(raw: str) -> Any:
    v = raw.strip()
    if not v:
        return ""
    if v[0] in "\"'" and v[-1] == v[0] and len(v) >= 2:
        return v[1:-1]
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [_scalar(x) for x in _split_top(inner)] if inner else []
    if v.startswith("{") and v.endswith("}"):
        inner = v[1:-1].strip()
        obj: dict[str, Any] = {}
        for part in _split_top(inner):
            if ":" in part:
                k, val = part.split(":", 1)
                obj[k.strip().strip("\"'")] = _scalar(val)
        return obj
    low = v.lower()
    if low in {"true", "yes"}:
        return True
    if low in {"false", "no"}:
        return False
    if low in {"null", "~"}:
        return None
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    return v


def _split_top(s: str) -> list[str]:
    parts, depth, cur, quote = [], 0, [], ""
    for ch in s:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


def parse_simple_yaml(text: str) -> dict[str, Any]:
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    root: dict[str, Any] = {}
    # stack of (indent, container)
    stack: list[tuple[int, Any]] = [(-1, root)]
    pending_key: list[tuple[int, dict, str]] = []

    for ln in lines:
        indent = len(ln) - len(ln.lstrip(" "))
        body = ln.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        # a key that waited for nested content decides its container from the first child line
        if pending_key and indent > pending_key[-1][0]:
            pind, parent, key = pending_key.pop()
            container: Any = [] if body.startswith("- ") or body == "-" else {}
            parent[key] = container
            stack.append((pind, container))
        else:
            pending_key.clear()
        parent = stack[-1][1]
        if body.startswith("- ") or body == "-":
            item_text = body[2:].strip() if body != "-" else ""
            if not isinstance(parent, list):
                continue
            if re.match(r"^[\w.\-]+\s*:", item_text) and not item_text.startswith("{"):
                k, v = item_text.split(":", 1)
                obj = {k.strip(): _scalar(v)}
                parent.append(obj)
                stack.append((indent + 1, obj))  # following "key: v" lines at deeper indent join this map
            else:
                parent.append(_scalar(item_text))
            continue
        m = re.match(r"^([\w.\-/]+|\"[^\"]+\"|'[^']+')\s*:\s*(.*)$", body)
        if not m or not isinstance(parent, dict):
            continue
        key = m.group(1).strip("\"'")
        val = m.group(2)
        if val == "" or val in {"|", ">"}:
            parent[key] = {} if val == "" else ""
            pending_key.append((indent, parent, key))
        else:
            parent[key] = _scalar(val)
    return root


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a markdown file into (frontmatter dict, body)."""
    if not text.startswith("---"):
        return {}, text.strip()
    parts = text.split("\n")
    end = next((i for i in range(1, len(parts)) if parts[i].strip() == "---"), None)
    if end is None:
        return {}, text.strip()
    meta = parse_simple_yaml("\n".join(parts[1:end]))
    return meta, "\n".join(parts[end + 1 :]).strip()
