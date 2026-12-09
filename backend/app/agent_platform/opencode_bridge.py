"""Hand what people set up in CrowdCode's Integrations page to opencode.

opencode reads provider keys from well-known env vars (``OPENAI_API_KEY``, ``ANTHROPIC_API_KEY``,
``GOOGLE_GENERATIVE_AI_API_KEY``) and takes ``--model provider/model``. So a key and model picked in Integrations
reach opencode without anyone editing opencode config, and a company gateway from opencode's own login still wins
when it declares a default model.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.core.security import decrypt_secret

# CrowdCode provider name -> (opencode provider id, env var opencode reads)
PROVIDERS: dict[str, tuple[str, str]] = {
    "anthropic": ("anthropic", "ANTHROPIC_API_KEY"),
    "openai": ("openai", "OPENAI_API_KEY"),
    "gemini": ("google", "GOOGLE_GENERATIVE_AI_API_KEY"),
}


def _llm_configs(integration_configs: list[Any] | None) -> list[Any]:
    return [c for c in integration_configs or [] if c.provider_type == "llm" and c.is_enabled and c.provider_name in PROVIDERS]


def integration_env(integration_configs: list[Any] | None) -> dict[str, str]:
    env: dict[str, str] = {}
    for c in _llm_configs(integration_configs):
        key = decrypt_secret(c.secret_encrypted) if c.secret_encrypted else ""
        if key:
            env[PROVIDERS[c.provider_name][1]] = key
    return env


def to_opencode_model(model_ref: str) -> str:
    """``openai:gpt-6.2-sol`` (CrowdCode session ref) -> ``openai/gpt-6.2-sol``; opencode refs pass through."""
    if ":" in model_ref:
        name, model = model_ref.split(":", 1)
        if name in PROVIDERS:
            return f"{PROVIDERS[name][0]}/{model}"
    return model_ref


def integration_model(integration_configs: list[Any] | None) -> str:
    """The model of the first Integrations provider that has a key (Anthropic, then OpenAI, then Gemini)."""
    settings = get_settings()
    defaults = {"anthropic": settings.anthropic_model, "openai": settings.openai_model, "gemini": settings.gemini_model}
    configs = {c.provider_name: c for c in _llm_configs(integration_configs) if c.secret_encrypted}
    for name in ("anthropic", "openai", "gemini"):
        if name in configs:
            return f"{PROVIDERS[name][0]}/{(configs[name].config_public or {}).get('model') or defaults[name]}"
    return ""
