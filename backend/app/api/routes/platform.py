import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import decrypt_secret, encrypt_secret, mask_secret, verify_github_signature
from app.models.conflict import Conflict, ConflictAnalysis
from app.models.consensus import Decision
from app.models.execution import ExecutionTask, PullRequest, ValidationRun
from app.models.identity import User
from app.models.intent import Intent
from app.models.platform import AIUsageRecord, AuditLog, IntegrationConfig, Notification, WebhookEvent
from app.models.repository import Repository, RepositoryConnection
from app.services.audit import record_audit
from app.services.model_catalog import SUGGESTED_MODELS

router = APIRouter(tags=["Analytics, Notifications, Audit & Integrations"])


class IntegrationUpsertRequest(BaseModel):
    provider_type: str = Field(pattern="^(llm|coding_agent|vcs|calendar)$")
    provider_name: str
    # None keeps what is stored; a dict is merged into it (e.g. {"model": "gpt-6.2-sol"} without re-entering the key).
    config_public: dict | None = None
    secret_value: str = ""
    is_enabled: bool = True


@router.get("/projects/{project_id}/analytics")
def get_project_analytics(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    intents = db.query(Intent).filter(Intent.project_id == project_id, Intent.deleted_at.is_(None)).all()
    conflicts = db.query(Conflict).filter(Conflict.project_id == project_id).all()
    decisions = db.query(Decision).filter(Decision.project_id == project_id).all()
    tasks = db.query(ExecutionTask).filter(ExecutionTask.project_id == project_id).all()
    prs = db.query(PullRequest).filter(PullRequest.project_id == project_id).all()
    val_runs = (
        db.query(ValidationRun)
        .join(ExecutionTask, ExecutionTask.id == ValidationRun.task_id)
        .filter(ExecutionTask.project_id == project_id)
        .all()
    )
    conflict_analyses = (
        db.query(ConflictAnalysis)
        .join(Conflict, Conflict.id == ConflictAnalysis.conflict_id)
        .filter(Conflict.project_id == project_id)
        .all()
    )

    resolved_conflicts = [c for c in conflicts if c.status == "Resolved" and c.resolved_at]
    avg_res_secs = (
        round(
            sum((c.resolved_at - c.detected_at).total_seconds() for c in resolved_conflicts) / len(resolved_conflicts),
            1,
        )
        if resolved_conflicts
        else 0.0
    )
    completed_tasks = [t for t in tasks if t.status == "Completed" and t.started_at and t.completed_at]
    avg_exec_secs = (
        round(
            sum((t.completed_at - t.started_at).total_seconds() for t in completed_tasks) / len(completed_tasks),
            1,
        )
        if completed_tasks
        else 0.0
    )
    failed_vals = [v for v in val_runs if v.status == "failed"]
    usage = db.query(AIUsageRecord).filter(AIUsageRecord.project_id == project_id).all()
    total_tokens = sum(u.prompt_tokens + u.completion_tokens for u in usage)
    total_cost = round(sum(u.cost_usd for u in usage), 4)
    by_role: dict[str, dict] = {}
    for u in usage:
        r = by_role.setdefault(u.agent_role, {"calls": 0, "tokens": 0, "cost_usd": 0.0, "fallbacks": 0, "avg_latency_ms": 0})
        r["calls"] += 1
        r["tokens"] += u.prompt_tokens + u.completion_tokens
        r["cost_usd"] = round(r["cost_usd"] + u.cost_usd, 4)
        r["fallbacks"] += 1 if u.status == "fallback" else 0
        r["avg_latency_ms"] += u.latency_ms
    for r in by_role.values():
        r["avg_latency_ms"] = int(r["avg_latency_ms"] / max(1, r["calls"]))
    providers: dict[str, int] = {}
    for u in usage:
        providers[u.provider] = providers.get(u.provider, 0) + 1
    external_calls = [u for u in usage if u.provider != "local_dev"]

    # Contributor breakdown (actual)
    per_contrib: dict[str, int] = {}
    for i in intents:
        u = db.query(User).filter(User.id == i.contributor_id).first()
        name = u.full_name if u else str(i.contributor_id)
        per_contrib[name] = per_contrib.get(name, 0) + 1

    completed_intents = len([i for i in intents if i.status == "Completed"])
    impl_rate = round((completed_intents / len(intents)) * 100, 1) if intents else 0.0

    return {
        "collaboration_metrics": {
            "metric_kind": "actual",
            "total_intents": len(intents),
            "intents_per_contributor": per_contrib,
            "conflicts_detected": len(conflicts),
            "conflicts_resolved": len(resolved_conflicts),
            "avg_resolution_seconds": avg_res_secs,
            "deferred_decisions": len([d for d in decisions if d.status == "Deferred"]),
            "approved_decisions": len([d for d in decisions if d.status == "Approved"]),
        },
        "ai_metrics": {
            "metric_kind": "actual_and_estimated",
            "total_tokens_consumed": total_tokens,
            "total_ai_cost_usd": total_cost,
            "ai_calls": len(usage),
            "external_llm_calls": len(external_calls),
            "fallback_calls": len([u for u in usage if u.status == "fallback"]),
            "calls_by_provider": providers,
            "usage_by_agent_role": by_role,
            "avg_llm_latency_ms": int(sum(u.latency_ms for u in external_calls) / len(external_calls)) if external_calls else 0,
            "token_note": "Tokens and cost are reported by the LLM provider; the offline local_dev engine uses none.",
            "clarifications_requested": len([i for i in intents if i.status == "Draft"]),
            "avg_conflict_confidence": round(
                sum(a.confidence_score for a in conflict_analyses) / max(1, len(conflict_analyses)), 2
            ),
        },
        "engineering_metrics": {
            "metric_kind": "actual",
            "total_execution_tasks": len(tasks),
            "completed_tasks": len(completed_tasks),
            "avg_coding_and_validation_seconds": avg_exec_secs,
            "validation_runs": len(val_runs),
            "test_failure_rate_pct": round((len(failed_vals) / len(val_runs)) * 100, 1) if val_runs else 0.0,
            "pull_requests_opened": len(prs),
            "pull_requests_merged": len([p for p in prs if p.status == "Merged"]),
            "merge_conflicts": len([p for p in prs if p.status == "Conflict"]),
        },
        "productivity_metrics": {
            "metric_kind": "calculated_and_estimated",
            "intent_completion_rate_pct": impl_rate,
            "estimated_rework_hours_saved": {
                "value": round(len(resolved_conflicts) * 4.5, 1),
                "basis": "AI-estimated 4.5h saved per pre-implementation semantic conflict resolved (estimate, not measured fact)",
            },
        },
    }


@router.get("/notifications")
def list_notifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    notifs = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": str(n.id),
            "project_id": str(n.project_id) if n.project_id else None,
            "event_type": n.event_type,
            "title": n.title,
            "body": n.body,
            "resource_type": n.resource_type,
            "resource_id": n.resource_id,
            "is_read": n.is_read,
            "created_at": n.created_at.isoformat(),
        }
        for n in notifs
    ]


class NotificationPreferences(BaseModel):
    muted_event_types: list[str] = []
    muted_project_ids: list[str] = []


@router.get("/notifications/preferences")
def get_notification_preferences(current_user: User = Depends(get_current_user)):
    prefs = current_user.notification_preferences or {}
    return {
        "muted_event_types": prefs.get("muted_event_types", []),
        "muted_project_ids": prefs.get("muted_project_ids", []),
        "note": "Muting applies to project-wide broadcasts. Messages addressed to you (conflict stakeholder, @mention) are always delivered.",
    }


@router.put("/notifications/preferences")
def update_notification_preferences(
    body: NotificationPreferences,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current_user.notification_preferences = {
        "muted_event_types": sorted({e.strip() for e in body.muted_event_types if e.strip()})[:100],
        "muted_project_ids": sorted({p.strip() for p in body.muted_project_ids if p.strip()})[:100],
    }
    db.commit()
    return current_user.notification_preferences


@router.post("/notifications/read-all")
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    count = (
        db.query(Notification)
        .filter(Notification.user_id == current_user.id, Notification.is_read.is_(False))
        .update({"is_read": True}, synchronize_session=False)
    )
    db.commit()
    return {"marked_read": count}


@router.post("/notifications/{notif_id}/read")
def mark_notification_read(
    notif_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    n = db.query(Notification).filter(Notification.id == notif_id, Notification.user_id == current_user.id).first()
    if not n:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    n.is_read = True
    db.commit()
    return {"status": "read"}


@router.get("/projects/{project_id}/audit-logs")
def list_audit_logs(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    logs = (
        db.query(AuditLog)
        .filter(AuditLog.project_id == project_id)
        .order_by(AuditLog.created_at.desc())
        .limit(200)
        .all()
    )
    out = []
    for l in logs:
        actor = db.query(User).filter(User.id == l.actor_id).first() if l.actor_id else None
        out.append(
            {
                "id": str(l.id),
                "action": l.action,
                "resource_type": l.resource_type,
                "resource_id": l.resource_id,
                "actor": actor.username if actor else "system",
                "details": l.details,
                "created_at": l.created_at.isoformat(),
            }
        )
    return out


@router.get("/projects/{project_id}/integrations")
def list_integrations(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()
    settings = get_settings()

    stored = {
        (c.provider_type, c.provider_name): c
        for c in configs
    }
    catalog = [
        ("llm", "local_dev", "CrowdCode Local Semantic Analyzer", True, "connected", "Offline deterministic semantic analyzer"),
        ("llm", "openai", "OpenAI API", bool(settings.openai_api_key), "connected" if settings.openai_api_key else "not_connected", f"Model: {settings.openai_model}"),
        ("llm", "anthropic", "Anthropic Claude API", bool(settings.anthropic_api_key), "connected" if settings.anthropic_api_key else "not_connected", f"Model: {settings.anthropic_model}"),
        ("llm", "gemini", "Google Gemini API", bool(settings.gemini_api_key), "connected" if settings.gemini_api_key else "not_connected", f"Model: {settings.gemini_model}"),
        ("vcs", "github", "GitHub REST & Webhooks", bool(settings.github_token), "connected" if settings.github_token else "not_connected", "Uses local managed Git when token is absent"),
        ("calendar", "google_calendar", "Google Calendar (Meeting Suggestions)", False, "not_connected", "Manual authorization required before creating events"),
    ]
    result = []
    for ptype, pname, label, env_ready, env_status, note in catalog:
        c = stored.get((ptype, pname))
        has_secret = bool(c and c.secret_encrypted)
        masked = mask_secret(decrypt_secret(c.secret_encrypted)) if has_secret else ""
        default_model = {"openai": settings.openai_model, "anthropic": settings.anthropic_model, "gemini": settings.gemini_model}.get(pname)
        if default_model:
            note = f"Model: {((c.config_public or {}).get('model') if c else '') or default_model}"
        result.append(
            {
                "provider_type": ptype,
                "provider_name": pname,
                "display_name": label,
                "is_enabled": c.is_enabled if c else env_ready,
                "status": c.status if c else env_status,
                "has_secret": has_secret or env_ready,
                "masked_secret": masked,
                "config_public": c.config_public if c else {},
                "note": note,
                "model": (((c.config_public or {}).get("model") if c else "") or default_model or ""),
                "lists_models": pname in SUGGESTED_MODELS,
                "suggested_models": SUGGESTED_MODELS.get(pname, []),
            }
        )
    return result


@router.post("/projects/{project_id}/integrations")
def upsert_integration(
    project_id: uuid.UUID,
    body: IntegrationUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(
        db,
        project_id,
        current_user,
        required_roles={"project_admin", "organization_owner"},
    )
    cfg = (
        db.query(IntegrationConfig)
        .filter(
            IntegrationConfig.project_id == project_id,
            IntegrationConfig.provider_type == body.provider_type,
            IntegrationConfig.provider_name == body.provider_name,
        )
        .first()
    )
    if not cfg:
        cfg = IntegrationConfig(
            project_id=project_id,
            provider_type=body.provider_type,
            provider_name=body.provider_name,
        )
        db.add(cfg)
    if body.config_public is not None:
        cfg.config_public = {**(cfg.config_public or {}), **body.config_public}
    cfg.is_enabled = body.is_enabled
    if body.secret_value:
        cfg.secret_encrypted = encrypt_secret(body.secret_value.strip())
    cfg.status = "connected" if (cfg.is_enabled and (cfg.secret_encrypted or body.provider_name == "local_dev")) else "configured_pending_secret"
    record_audit(
        db,
        action="integration.updated",
        resource_type="integration_config",
        resource_id=body.provider_name,
        actor_id=current_user.id,
        project_id=project_id,
        details={"provider_type": body.provider_type, "is_enabled": cfg.is_enabled, "status": cfg.status},
    )
    db.commit()
    return {"status": cfg.status, "provider_name": cfg.provider_name, "is_enabled": cfg.is_enabled}



@router.get("/projects/{project_id}/integrations/{provider_name}/models")
def list_provider_models(
    project_id: uuid.UUID,
    provider_name: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The models the saved key can call, as the provider reports them."""
    from app.services.model_catalog import ModelListError, provider_models

    get_project_with_roles(db, project_id, current_user)
    try:
        return {"models": provider_models(db, project_id, provider_name), "error": ""}
    except (ModelListError, OSError) as exc:
        return {"models": [], "error": str(exc)}


@router.post("/projects/{project_id}/integrations/{provider_name}/test")
def test_integration(
    project_id: uuid.UUID,
    provider_name: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """One tiny request with the saved key and model, so the UI can say whether it really works."""
    from app.services.model_catalog import test_provider

    get_project_with_roles(db, project_id, current_user)
    return test_provider(db, project_id, provider_name)

@router.post("/webhooks/github/{project_id}")
async def github_webhook(
    project_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    delivery_id = request.headers.get("X-GitHub-Delivery") or str(uuid.uuid4())
    event_type = request.headers.get("X-GitHub-Event") or "ping"
    signature = request.headers.get("X-Hub-Signature-256")

    # Deduplicate webhook deliveries
    existing = (
        db.query(WebhookEvent)
        .filter(WebhookEvent.provider == "github", WebhookEvent.delivery_id == delivery_id)
        .first()
    )
    if existing:
        return {"status": "duplicate_ignored", "delivery_id": delivery_id}

    repo = db.query(Repository).filter(Repository.project_id == project_id).first()
    secret = get_settings().github_webhook_secret
    if repo:
        conn = db.query(RepositoryConnection).filter(RepositoryConnection.repository_id == repo.id).first()
        if conn and conn.webhook_secret_encrypted:
            secret = decrypt_secret(conn.webhook_secret_encrypted)

    sig_valid = verify_github_signature(raw_body, signature, secret) if secret else False
    if secret and not sig_valid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")

    payload = await request.json()
    ev = WebhookEvent(
        project_id=project_id,
        provider="github",
        delivery_id=delivery_id,
        event_type=event_type,
        payload=payload,
        signature_valid=sig_valid,
        processed_at=datetime.now(UTC),
    )
    db.add(ev)
    db.commit()
    return {"status": "processed", "delivery_id": delivery_id, "signature_valid": sig_valid}
