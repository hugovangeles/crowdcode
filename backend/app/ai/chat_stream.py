"""Streaming, tool-using chat turns for agent sessions.

One call to :func:`stream_turn` sends the whole conversation to the model and streams back one assistant turn.
Content is reported through ``emit`` as it arrives (text and thinking deltas, tool calls) and returned as
Messages-API content blocks, which the caller stores verbatim: thinking blocks carry signatures that must be
passed back unchanged on the next request.

* Anthropic (and Anthropic-compatible endpoints from opencode config): Messages API over HTTP with SSE.
* OpenAI-compatible endpoints (opencode providers such as an internal gateway): chat completions with tool
  calls, non-streaming; the text is emitted in one piece.

Gemini is not supported for sessions; callers fall back to the offline agent and say so.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.ai.providers import AnthropicProvider, BaseLLMProvider, LLMProviderError, OpenAIProvider, estimate_cost
from app.core.http import http_client

Emit = Callable[[str, dict[str, Any]], None]


class ChatUnsupported(LLMProviderError):
    pass


@dataclass
class TurnResult:
    blocks: list[dict[str, Any]] = field(default_factory=list)
    stop_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0

    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.blocks if b.get("type") == "tool_use"]

    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.blocks if b.get("type") == "text")


def supports_sessions(provider: BaseLLMProvider | None) -> bool:
    return isinstance(provider, AnthropicProvider | OpenAIProvider)


def _thinking_config(model: str) -> dict[str, Any] | None:
    """Adaptive thinking with readable summaries on current Claude models; nothing for unknown models."""
    m = model.lower().rsplit("/", 1)[-1]
    modern = ("claude-opus-5", "claude-sonnet-5", "claude-haiku-5", "claude-fable", "claude-mythos", "claude-opus-4-6",
              "claude-opus-4-7", "claude-opus-4-8", "claude-sonnet-4-6")
    if m.startswith(modern):
        return {"type": "adaptive", "display": "summarized"}
    return None


def stream_turn(
    provider: BaseLLMProvider,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    emit: Emit,
    should_stop: Callable[[], bool] = lambda: False,
) -> TurnResult:
    if isinstance(provider, AnthropicProvider):
        return _anthropic_turn(provider, system, messages, tools, emit, should_stop)
    if isinstance(provider, OpenAIProvider):
        return _openai_turn(provider, system, messages, tools, emit)
    raise ChatUnsupported(f"{provider.name} does not support agent sessions (needs Anthropic or an OpenAI-compatible API)")


# ---------------------------------------------------------------------------
# Anthropic Messages API, streamed
# ---------------------------------------------------------------------------


def _anthropic_turn(
    p: AnthropicProvider,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    emit: Emit,
    should_stop: Callable[[], bool],
) -> TurnResult:
    if not p.api_key and "x-api-key" not in {k.lower() for k in p.headers} and "authorization" not in {k.lower() for k in p.headers}:
        raise LLMProviderError("Anthropic API key is not configured")
    t0 = time.monotonic()
    body: dict[str, Any] = {
        "model": p.upstream_model,
        "max_tokens": 32000,
        "stream": True,
        "system": system,
        "messages": messages,
        "tools": [{**t, "eager_input_streaming": True} for t in tools],
        "output_config": {"effort": "medium"},
    }
    thinking = _thinking_config(p.upstream_model)
    if thinking:
        body["thinking"] = thinking
    headers = {
        "x-api-key": p.api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
        **p.headers,
    }
    res = TurnResult()
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, str] = {}
    with http_client(timeout=httpx.Timeout(600.0, connect=20.0)) as client, client.stream(
        "POST", f"{p.base_url}/messages", headers=headers, json=body
    ) as resp:
        if resp.status_code >= 400:
            raise LLMProviderError(f"Anthropic HTTP {resp.status_code}: {resp.read().decode(errors='replace')[:300]}")
        for line in resp.iter_lines():
            if should_stop():
                res.stop_reason = "aborted"
                break
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            try:
                ev = json.loads(data)
            except json.JSONDecodeError:
                continue
            et = ev.get("type")
            if et == "message_start":
                usage = (ev.get("message") or {}).get("usage") or {}
                res.prompt_tokens = int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0) or 0) + int(
                    usage.get("cache_creation_input_tokens", 0) or 0
                )
            elif et == "content_block_start":
                idx = ev["index"]
                block = dict(ev.get("content_block") or {})
                if block.get("type") == "tool_use":
                    block["input"] = {}
                    partial_json[idx] = ""
                    emit("tool_call_start", {"id": block.get("id"), "name": block.get("name")})
                blocks[idx] = block
            elif et == "content_block_delta":
                idx = ev["index"]
                d = ev.get("delta") or {}
                b = blocks.get(idx)
                if b is None:
                    continue
                dt = d.get("type")
                if dt == "text_delta":
                    b["text"] = b.get("text", "") + d.get("text", "")
                    emit("text", {"delta": d.get("text", "")})
                elif dt == "thinking_delta":
                    b["thinking"] = b.get("thinking", "") + d.get("thinking", "")
                    emit("thinking", {"delta": d.get("thinking", "")})
                elif dt == "signature_delta":
                    b["signature"] = b.get("signature", "") + d.get("signature", "")
                elif dt == "input_json_delta":
                    partial_json[idx] = partial_json.get(idx, "") + d.get("partial_json", "")
            elif et == "content_block_stop":
                idx = ev["index"]
                b = blocks.get(idx)
                if b is not None and b.get("type") == "tool_use":
                    raw = partial_json.get(idx, "")
                    try:
                        b["input"] = json.loads(raw) if raw.strip() else {}
                    except json.JSONDecodeError:
                        b["input"] = {}
                        b["_invalid_json"] = raw[:2000]
            elif et == "message_delta":
                d = ev.get("delta") or {}
                if d.get("stop_reason"):
                    res.stop_reason = d["stop_reason"]
                usage = ev.get("usage") or {}
                if "output_tokens" in usage:
                    res.completion_tokens = int(usage["output_tokens"])
            elif et == "error":
                err = ev.get("error") or {}
                raise LLMProviderError(f"Anthropic stream error: {err.get('type')}: {err.get('message', '')[:200]}")
    res.blocks = [blocks[i] for i in sorted(blocks)]
    res.cost_usd = estimate_cost(p.upstream_model.rsplit("/", 1)[-1], res.prompt_tokens, res.completion_tokens)
    res.latency_ms = int((time.monotonic() - t0) * 1000)
    return res


# ---------------------------------------------------------------------------
# OpenAI-compatible chat completions
# ---------------------------------------------------------------------------


def to_openai_messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        if m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
            calls = [
                {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                for b in content
                if b.get("type") == "tool_use"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
        else:
            texts = []
            for b in content:
                if b.get("type") == "tool_result":
                    c = b.get("content")
                    if isinstance(c, list):
                        c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(c)})
                elif b.get("type") == "text":
                    texts.append(b.get("text", ""))
            if texts:
                out.append({"role": "user", "content": "\n\n".join(texts)})
    return out


def _openai_turn(
    p: OpenAIProvider,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    emit: Emit,
) -> TurnResult:
    if not p.api_key and "Authorization" not in p.headers:
        raise LLMProviderError(f"{p.name} API key is not configured")
    t0 = time.monotonic()
    body = {
        "model": p.upstream_model,
        "messages": to_openai_messages(system, messages),
        "tools": [
            {"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
            for t in tools
        ],
    }
    headers = {**({"Authorization": f"Bearer {p.api_key}"} if p.api_key else {}), **p.headers}
    with http_client(timeout=600.0) as client:
        resp = client.post(f"{p.base_url}/chat/completions", headers=headers, json=body)
    if resp.status_code >= 400:
        raise LLMProviderError(f"{p.name} HTTP {resp.status_code}: {resp.text[:300]}")
    payload = resp.json()
    choice = payload["choices"][0]
    msg = choice.get("message") or {}
    res = TurnResult()
    if msg.get("content"):
        res.blocks.append({"type": "text", "text": msg["content"]})
        emit("text", {"delta": msg["content"]})
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        block: dict[str, Any] = {"type": "tool_use", "id": call.get("id") or f"call_{len(res.blocks)}", "name": fn.get("name", "")}
        try:
            block["input"] = json.loads(fn.get("arguments") or "{}")
        except json.JSONDecodeError:
            block["input"] = {}
            block["_invalid_json"] = (fn.get("arguments") or "")[:2000]
        emit("tool_call_start", {"id": block["id"], "name": block["name"]})
        res.blocks.append(block)
    res.stop_reason = "tool_use" if res.tool_uses() else ("max_tokens" if choice.get("finish_reason") == "length" else "end_turn")
    usage = payload.get("usage") or {}
    res.prompt_tokens, res.completion_tokens = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
    res.cost_usd = estimate_cost(p.model, res.prompt_tokens, res.completion_tokens)
    res.latency_ms = int((time.monotonic() - t0) * 1000)
    return res
