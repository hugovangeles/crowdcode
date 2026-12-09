"""Which models can this project actually use, and does a provider key really work?

* :func:`provider_models` asks the provider itself (OpenAI / Anthropic ``/v1/models``) with the stored key, so the
  list in the UI is exactly what that key can call. Results are cached for a few minutes per key.
* :func:`session_models` is the list for the model picker of agent sessions: every model from Integrations keys
  plus the models declared in trusted opencode config (company well-known, user, IT).
* :func:`test_provider` sends one tiny request, so "connected" means "this key can be billed", not "a key was saved".
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.ai.providers import PROVIDER_CLASSES, LLMProviderError, resolve_external_provider
from app.core.http import http_client
from app.models.platform import IntegrationConfig

_CACHE: dict[str, tuple[float, list[str]]] = {}
_TTL = 600.0

# OpenAI lists every model the key can see, including audio, image and embedding models: keep chat/coding ones.
_OPENAI_KEEP = re.compile(r"^(gpt-|o\d|codex|chatgpt-)")
_OPENAI_DROP = re.compile(r"(audio|realtime|live|tts|transcribe|image|embedding|search|moderation|instruct|healthcare|-\d{4}-\d{2}-\d{2}$|dall-e|whisper)")


# Shown before a key is saved (and merged into the live list afterwards), newest/strongest first.
SUGGESTED_MODELS: dict[str, list[str]] = {
    "openai": ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-5.5", "gpt-5.4-mini", "gpt-4.1", "gpt-4o-mini"],
    "anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
    "gemini": ["gemini-4-argon", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"],
}


class ModelListError(Exception):
    pass


def _integration_configs(db: Session, project_id: uuid.UUID) -> list[IntegrationConfig]:
    return db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()


def _version_key(model: str) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", model)[:3]]
    return (tuple(nums), model)


def provider_models(db: Session, project_id: uuid.UUID, provider_name: str) -> list[str]:
    client = resolve_external_provider(provider_name, _integration_configs(db, project_id))
    if client is None:
        raise ModelListError(f"No {provider_name} key is saved for this project.")
    key = getattr(client, "api_key", "")
    cache_key = f"{provider_name}:{hashlib.sha256(key.encode()).hexdigest()[:16]}"
    hit = _CACHE.get(cache_key)
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    with http_client(timeout=20.0) as http:
        if provider_name == "openai":
            resp = http.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"})
        elif provider_name == "anthropic":
            resp = http.get("https://api.anthropic.com/v1/models?limit=100",
                            headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        elif provider_name == "gemini":
            resp = http.get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", headers={"x-goog-api-key": key})
        else:
            raise ModelListError(f"Listing models is not supported for {provider_name}; type the model name instead.")
    if resp.status_code >= 400:
        raise ModelListError(f"{provider_name} refused the key (HTTP {resp.status_code}): {_error_text(resp)}")
    data = resp.json()
    if provider_name == "gemini":
        ids = [str(m.get("name", "")).removeprefix("models/") for m in data.get("models", [])
               if "generateContent" in (m.get("supportedGenerationMethods") or [])]
        ids = [i for i in ids if i.startswith("gemini") and not _OPENAI_DROP.search(i)]
    else:
        ids = [str(m.get("id", "")) for m in data.get("data", [])]
    if provider_name == "openai":
        ids = [i for i in ids if _OPENAI_KEEP.search(i) and not _OPENAI_DROP.search(i)]
    models = sorted(set(ids), key=_version_key, reverse=True)
    _CACHE[cache_key] = (time.monotonic(), models)
    return models


def _error_text(resp: Any) -> str:
    try:
        err = resp.json().get("error") or {}
        return str(err.get("message") or err)[:300]
    except Exception:  # noqa: BLE001
        return resp.text[:300]


def test_provider(db: Session, project_id: uuid.UUID, provider_name: str) -> dict[str, Any]:
    """One minimal request with the saved key and model. Returns {ok, model, message}."""
    client = resolve_external_provider(provider_name, _integration_configs(db, project_id))
    if client is None:
        return {"ok": False, "model": "", "message": f"No {provider_name} key is saved for this project."}
    try:
        res = client.complete_json("Reply with a JSON object.", 'Return {"ok": true}.')
    except LLMProviderError as exc:
        msg = str(exc)
        if "insufficient_quota" in msg or "credit" in msg.lower():
            msg = "The key works, but the account has no credits left. Add credits in the provider's billing page."
        return {"ok": False, "model": client.model, "message": msg[:400]}
    except Exception as exc:  # noqa: BLE001 - network, TLS ...
        return {"ok": False, "model": client.model, "message": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return {"ok": True, "model": client.model, "message": f"OK: {client.model} answered in {res.latency_ms} ms."}


def session_models(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    """Model refs for the agent-session picker: ``openai:gpt-…``, ``anthropic:claude-…``, opencode ``provider/model``."""
    from app.agent_platform.opencode_config import providers_block
    from app.agent_platform.registry import project_registry

    options: list[dict[str, str]] = []
    errors: list[str] = []
    for name in PROVIDER_CLASSES:
        if name == "gemini":
            continue  # sessions need tool calls over the Anthropic or OpenAI API
        client = resolve_external_provider(name, _integration_configs(db, project_id))
        if client is None:
            continue
        try:
            models = provider_models(db, project_id, name)
        except (ModelListError, OSError) as exc:
            errors.append(str(exc))
            models = [client.model]
        for m in models:
            options.append({"ref": f"{name}:{m}", "provider": name, "model": m, "source": "LLM Provision"})
    _, _, cfg = project_registry(db, project_id)
    for src in cfg.sources:
        if src.tier == "project":
            continue  # endpoints only from trusted config
        for pid, p in providers_block(src.data).items():
            for mid in (p.get("models") or {}):
                ref = f"{pid}/{mid}"
                if not any(o["ref"] == ref for o in options):
                    options.append({"ref": ref, "provider": pid, "model": str(mid), "source": f"opencode ({src.tier})"})
    return {"models": options, "opencode_default": cfg.merged.get("model", ""), "errors": errors,
            "default_model": default_session_model(db, project_id)}


def default_session_model(db: Session, project_id: uuid.UUID) -> dict[str, str]:
    """What "Default model" in a session really runs, so the picker can name it (same order as the session engine)."""
    from app.agent_platform.opencode_bridge import integration_model
    from app.agent_platform.registry import project_registry

    _, _, cfg = project_registry(db, project_id)
    if ref := cfg.merged.get("model", ""):
        return {"ref": ref, "label": ref, "source": "opencode config"}
    if ref := integration_model(_integration_configs(db, project_id)):
        return {"ref": ref, "label": ref.split("/", 1)[1], "source": "LLM Provision"}
    return {"ref": "", "label": "opencode free model", "source": "opencode (no key connected)"}
