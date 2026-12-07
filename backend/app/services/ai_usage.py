import uuid

from sqlalchemy.orm import Session

from app.ai.providers import LLMResult
from app.models.platform import AIUsageRecord


def record_ai_usage(
    db: Session,
    *,
    project_id: uuid.UUID | None,
    agent_role: str,
    result: LLMResult,
    requested_provider: str,
    resource_type: str = "",
    resource_id: str | uuid.UUID = "",
) -> AIUsageRecord:
    rec = AIUsageRecord(
        project_id=project_id,
        agent_role=agent_role,
        provider=result.provider,
        model_name=result.model,
        requested_provider=requested_provider,
        prompt_version=result.prompt_version,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
        status="fallback" if result.is_fallback else "ok",
        fallback_reason=result.fallback_reason,
        resource_type=resource_type,
        resource_id=str(resource_id),
    )
    db.add(rec)
    return rec


def provider_label(result: LLMResult) -> str:
    if result.is_fallback:
        return f"local_dev (fallback from {result.fallback_from})"[:64]
    return result.provider
