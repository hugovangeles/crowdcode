"""AgentSpec registry: every CrowdCode agent is data, not a hard-coded function.

Layers, later wins for scalars and permissions append (opencode semantics):

    built-in defaults -> opencode ``agents`` blocks and ``agents/*.md`` files (global, project, system, managed)
    -> CrowdCode project overrides (ProjectSettings.agent_overrides)

The resolved spec decides the agent's system prompt, model and step limit. Whatever model it names is still
checked against ``provider.use`` policies, so IT rules apply to CrowdCode exactly as they do in opencode.
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.agent_platform.opencode_config import (
    TIER_ORDER,
    LayeredConfig,
    PolicyDecision,
    evaluate_policy,
    load_layered_config,
    providers_block,
    source_dir_for_provider,
    substitute,
)
from app.ai.providers import (
    PROVIDER_CLASSES,
    AnthropicProvider,
    BaseLLMProvider,
    OpenAIProvider,
    resolve_external_provider,
)
from app.models.identity import ProjectSettings
from app.models.platform import AIUsageRecord, IntegrationConfig
from app.models.repository import Repository


@dataclass
class AgentSpec:
    id: str
    name: str
    description: str
    stage: str  # L0..L5 or "discussion" / "review"
    mode: str = "primary"  # primary | subagent | all
    model: str = ""  # provider/model[#variant]; "" = project default
    system: str = ""
    steps: int = 1
    hidden: bool = False
    disabled: bool = False
    status: str = "active"  # active | planned
    tools: list[str] = field(default_factory=list)  # read-only tool names this agent may use
    permissions: list[dict[str, Any]] = field(default_factory=list)
    sources: list[str] = field(default_factory=lambda: ["builtin"])


def _builtin_specs() -> dict[str, AgentSpec]:
    from app.ai.orchestrator import (
        CODE_REVIEWER_PROMPT,
        CONFLICT_DETECTOR_PROMPT,
        FACILITATOR_PROMPT,
        INTENT_ANALYST_PROMPT,
    )
    from app.services.agent_session import BUILD_PROMPT

    readonly = [{"action": "edit", "resource": "*", "effect": "deny"}, {"action": "shell", "resource": "*", "effect": "deny"}]
    specs = [
        AgentSpec(
            "draft-copilot", "Draft Copilot", "Live hints while a prompt is typed: checks approved decisions and the project rule only.",
            "L0", system="Point out where the draft contradicts an approved decision or the project rule. Never reveal other people's intents.",
            tools=["decisions.read", "project_rule.read"], permissions=readonly,
        ),
        AgentSpec(
            "intent-analyst", "Intent Analyst", "Turns a submitted prompt into a structured intent.", "L1",
            system=INTENT_ANALYST_PROMPT, permissions=readonly,
        ),
        AgentSpec(
            "conflict-detector", "Conflict Scout", "Compares a new intent with active intents, decisions and the project rule.", "L1",
            system=CONFLICT_DETECTOR_PROMPT, permissions=readonly,
        ),
        AgentSpec(
            "footprint-explorer", "Footprint Explorer", "Finds the files, symbols, API routes and tables an intent will touch, with evidence.",
            "L2", mode="subagent", steps=8, system="Explore the repository read-only and report the impact footprint with path:line evidence.",
            tools=["glob", "grep", "read"], permissions=readonly,
        ),
        AgentSpec(
            "pair-judge", "Pair Judge", "Judges one candidate pair of intents from their footprints (funnel layer 2).", "L2",
            mode="subagent", status="planned", permissions=readonly,
        ),
        AgentSpec(
            "build", "Build (session coding agent)",
            "Conversational coding agent of agent sessions: reads and edits files in the session's own worktree. "
            "Every write passes Claim Guard (L4).",
            "L4", steps=30, system=BUILD_PROMPT,
            tools=["list_files", "grep", "read_file", "write_file", "edit_file", "delete_file", "fetch_url", "run_checks"],
        ),
        AgentSpec(
            "facilitator", "Facilitator", "Mediates the discussion room of a conflict.", "discussion",
            system=FACILITATOR_PROMPT, permissions=readonly,
        ),
        AgentSpec(
            "code-reviewer", "Code Reviewer", "Advisory review of a task's diff against the approved decision.", "review",
            system=CODE_REVIEWER_PROMPT, permissions=readonly,
        ),
    ]
    return {s.id: s for s in specs}


# agent_role names used in ai_usage records -> registry ids
ROLE_TO_AGENT = {
    "IntentAnalyst": "intent-analyst",
    "ConflictDetector": "conflict-detector",
    "Facilitator": "facilitator",
    "CodeReviewer": "code-reviewer",
    "SessionAgent": "build",
}


def _apply(spec: AgentSpec, patch: dict[str, Any], source: str, body: str = "") -> None:
    for key in ("name", "description", "mode", "model", "hidden", "disabled", "steps"):
        if key in patch and patch[key] not in (None, ""):
            val = patch[key]
            if key == "steps":
                try:
                    val = max(1, int(val))
                except (TypeError, ValueError):
                    continue
            setattr(spec, key, val)
    if "maxSteps" in patch and "steps" not in patch:  # opencode v1 name
        try:
            spec.steps = max(1, int(patch["maxSteps"]))
        except (TypeError, ValueError):
            pass
    system = body or patch.get("system") or patch.get("prompt") or ""
    if isinstance(system, str) and system.strip():
        spec.system = system.strip()
    perms = patch.get("permissions")
    if isinstance(perms, list):
        spec.permissions = [*spec.permissions, *(p for p in perms if isinstance(p, dict))]
    spec.sources.append(source)


def build_registry(cfg: LayeredConfig, overrides: dict[str, Any] | None = None) -> tuple[dict[str, AgentSpec], list[dict[str, Any]]]:
    """Return (CrowdCode agents, other opencode agents seen in config, for information)."""
    specs = _builtin_specs()
    external: dict[str, dict[str, Any]] = {}

    by_tier_blocks: dict[str, list[tuple[str, dict[str, Any]]]] = {t: [] for t in TIER_ORDER}
    for src in cfg.sources:
        for key in ("agent", "agents"):
            block = src.data.get(key)
            if isinstance(block, dict):
                for aid, patch in block.items():
                    if isinstance(patch, dict):
                        by_tier_blocks[src.tier].append((aid, {**patch, "_src": f"{src.tier}:{src.path}"}))
    for tier in TIER_ORDER:
        for aid, patch in by_tier_blocks[tier]:
            if aid in specs:
                _apply(specs[aid], patch, patch["_src"])
            else:
                external.setdefault(aid, {"id": aid, "sources": []})["sources"].append(patch["_src"])
                external[aid].update({k: v for k, v in patch.items() if k in {"description", "mode", "model"}})
        for af in cfg.agent_files:
            if af.tier != tier:
                continue
            if af.agent_id in specs:
                _apply(specs[af.agent_id], af.meta, f"{af.tier}:{af.path}", af.body)
            else:
                entry = external.setdefault(af.agent_id, {"id": af.agent_id, "sources": []})
                entry["sources"].append(f"{af.tier}:{af.path}")
                entry.update({k: v for k, v in af.meta.items() if k in {"description", "mode", "model"}})
    for aid, patch in (overrides or {}).items():
        if aid in specs and isinstance(patch, dict):
            _apply(specs[aid], patch, "crowdcode:project_settings")
    return specs, list(external.values())


# ---------------------------------------------------------------------------
# Per-project loading (cached briefly: one analysis calls several agents)
# ---------------------------------------------------------------------------

_CACHE: dict[str, tuple[float, LayeredConfig]] = {}
_TTL = 10.0


def project_reader(db: Session, project_id: uuid.UUID):
    from app.git_vcs.service import list_repo_files, read_repo_file

    repo = db.query(Repository).filter(Repository.project_id == project_id).first()
    if not repo or not repo.local_path:
        return None
    return (lambda: list_repo_files(repo), lambda rel: read_repo_file(repo, rel))


def project_config(db: Session, project_id: uuid.UUID, fresh: bool = False) -> LayeredConfig:
    key = str(project_id)
    hit = _CACHE.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    cfg = load_layered_config(project_reader(db, project_id))
    _CACHE[key] = (time.monotonic(), cfg)
    return cfg


def invalidate_project_config(project_id: uuid.UUID) -> None:
    _CACHE.pop(str(project_id), None)


def project_settings(db: Session, project_id: uuid.UUID) -> ProjectSettings | None:
    return db.query(ProjectSettings).filter(ProjectSettings.project_id == project_id).first()


def project_registry(db: Session, project_id: uuid.UUID) -> tuple[dict[str, AgentSpec], list[dict[str, Any]], LayeredConfig]:
    cfg = project_config(db, project_id)
    ps = project_settings(db, project_id)
    specs, external = build_registry(cfg, (ps.agent_overrides if ps else {}) or {})
    return specs, external, cfg


# ---------------------------------------------------------------------------
# Runtime resolution: which provider client runs this agent, or why it runs locally
# ---------------------------------------------------------------------------


@dataclass
class AgentRuntime:
    spec: AgentSpec
    provider: BaseLLMProvider | None
    requested: str  # what was asked for: "local_dev", "anthropic", "acme/qwen3-coder" ...
    skip_reason: str = ""  # non-empty: do not call the provider, run the local fallback and record why

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent": self.spec.id,
            "requested": self.requested,
            "provider": self.provider.name if self.provider else "local_dev",
            "model": self.provider.model if self.provider else "",
            "skip_reason": self.skip_reason,
        }


def _opencode_client(cfg: LayeredConfig, provider_id: str, model_id: str) -> BaseLLMProvider | None:
    # Project-tier provider definitions come from repository contents that any contributor can change:
    # they may pick a model, but endpoints and credentials are only taken from user / IT configuration.
    trusted: dict[str, Any] = {}
    for src in cfg.sources:
        if src.tier != "project":
            block = providers_block(src.data)
            if provider_id in block:
                trusted = {**trusted, **block[provider_id]}
    if not trusted:
        return None
    p = substitute(trusted, source_dir_for_provider(cfg, provider_id), cfg.env)
    settings = p.get("settings") or p.get("options") or {}
    api_key = str(settings.get("apiKey") or "")
    if not api_key:
        for var in p.get("env") or []:
            if value := (cfg.env.get(str(var)) or os.environ.get(str(var), "")):
                api_key = value
                break
    headers = {str(k): str(v) for k, v in {**(settings.get("headers") or {}), **(p.get("headers") or {})}.items()}
    model_cfg = (p.get("models") or {}).get(model_id) or {}
    upstream = str(model_cfg.get("modelID") or model_cfg.get("id") or model_id)
    base_url = str(settings.get("baseURL") or "")
    package = str(p.get("package") or p.get("npm") or "")
    if "anthropic" in package or provider_id == "anthropic":
        return AnthropicProvider(api_key, model=f"{provider_id}/{model_id}", base_url=base_url or "https://api.anthropic.com/v1",
                                 headers=headers, upstream_model=upstream, name=provider_id)
    if not base_url and provider_id != "openai":
        return None
    return OpenAIProvider(api_key, model=f"{provider_id}/{model_id}", base_url=base_url or "https://api.openai.com/v1",
                          headers=headers, upstream_model=upstream, name=provider_id)


def intent_spent_ntd(db: Session, intent_id: uuid.UUID, rate: float) -> float:
    rows = db.query(AIUsageRecord.cost_usd).filter(AIUsageRecord.resource_type == "intent", AIUsageRecord.resource_id == str(intent_id)).all()
    return round(sum(r[0] or 0.0 for r in rows) * rate, 2)


def _is_tutorial(db: Session, project_id: uuid.UUID) -> bool:
    from app.models.tutorial import TutorialSession

    return db.query(TutorialSession.id).filter(TutorialSession.project_id == project_id).first() is not None


def effective_llm_choice(db: Session, project_id: uuid.UUID) -> str:
    """The reasoning model the project really uses: ``opencode``, ``openai:<model>``-style refs, a provider name,
    or ``local_dev``.

    The offline Semantic Analyzer is only used while no LLM is connected (no key in LLM Provision and no opencode
    default model). Once one is, ``auto`` and a stale ``local_dev`` both use it. Tutorial sandboxes stay offline
    on purpose, so they behave the same with or without keys.
    """
    ps = project_settings(db, project_id)
    choice = (ps.preferred_llm_provider if ps else "auto") or "auto"
    if choice == "local_dev" and _is_tutorial(db, project_id):
        return "local_dev"
    if choice not in {"auto", "local_dev"}:
        return choice
    _, _, cfg = project_registry(db, project_id)
    if cfg.merged.get("model"):
        return "opencode"
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()
    for name in ("anthropic", "openai", "gemini"):
        client = resolve_external_provider(name, configs)
        if client is not None:
            return f"{name}:{client.model}"
    return "local_dev"


def resolve_agent(
    db: Session,
    project_id: uuid.UUID,
    agent_id: str,
    *,
    intent_id: uuid.UUID | None = None,
) -> AgentRuntime:
    specs, _, cfg = project_registry(db, project_id)
    spec = specs[agent_id]
    ps = project_settings(db, project_id)
    preferred = effective_llm_choice(db, project_id)
    pinned = ""
    if ":" in preferred and preferred.split(":", 1)[0] in PROVIDER_CLASSES:  # a model picked from LLM Provision
        preferred, pinned = preferred.split(":", 1)
    elif "/" in preferred:  # an opencode provider/model ref
        pinned, preferred = preferred, "opencode"
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()

    if spec.disabled:
        return AgentRuntime(spec, None, preferred, f"agent {agent_id} is disabled in configuration")

    model_ref = spec.model or (pinned if "/" in pinned else "") or (cfg.merged.get("model", "") if preferred == "opencode" else "")
    if not spec.model and pinned and "/" not in pinned:
        model_ref = f"{preferred}/{pinned}"
    if not model_ref and preferred in {"local_dev", "opencode"}:
        return AgentRuntime(spec, None, "local_dev" if preferred == "local_dev" else "opencode (no model set)",
                            "" if preferred == "local_dev" else "opencode mode, but no agent model or default `model` is configured")

    provider_id, model_id = (model_ref.split("#", 1)[0].split("/", 1) + [""])[:2] if model_ref else (preferred, "")
    requested = model_ref or preferred
    if pinned and "/" not in pinned and not spec.model:
        requested = f"{preferred}:{pinned}"  # same ref the model pickers use

    decision: PolicyDecision = evaluate_policy(cfg.policies, "provider.use", provider_id)
    if not decision.allowed:
        return AgentRuntime(spec, None, requested, decision.reason("provider.use", provider_id))

    if intent_id is not None and ps is not None and ps.ai_budget_per_intent_ntd > 0:
        spent = intent_spent_ntd(db, intent_id, ps.usd_to_ntd_rate or 32.0)
        if spent >= ps.ai_budget_per_intent_ntd:
            return AgentRuntime(spec, None, requested,
                                f"AI budget per intent reached ({spent:.2f} of {ps.ai_budget_per_intent_ntd:.0f} NTD): needs human judgement")

    client = _opencode_client(cfg, provider_id, model_id) if model_id else None
    if client is None and provider_id in PROVIDER_CLASSES:
        client = resolve_external_provider(provider_id, configs)
        if client is not None and model_id:
            client.model = model_id
            if hasattr(client, "upstream_model"):
                client.upstream_model = model_id
    if client is None:
        return AgentRuntime(spec, None, requested, f"{requested}: provider not configured (no credentials or endpoint)")
    return AgentRuntime(spec, client, requested)



def _picked_model(db: Session, project_id: uuid.UUID, model_ref: str) -> BaseLLMProvider | str:
    """Client for a model the person picked in a session, or the reason it cannot be used."""
    _, _, cfg = project_registry(db, project_id)
    if ":" in model_ref and model_ref.split(":", 1)[0] in PROVIDER_CLASSES:
        provider_id, model_id = model_ref.split(":", 1)
        make = lambda: resolve_external_provider(provider_id, db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all())  # noqa: E731
    else:
        provider_id, model_id = (model_ref.split("/", 1) + [""])[:2]
        make = lambda: _opencode_client(cfg, provider_id, model_id) if model_id else None  # noqa: E731
    decision = evaluate_policy(cfg.policies, "provider.use", provider_id)
    if not decision.allowed:
        return decision.reason("provider.use", provider_id)
    client = make()
    if client is None:
        return f"{model_ref}: no key or endpoint for {provider_id} on this project any more; pick another model."
    if ":" in model_ref:
        client.model = model_id
        if hasattr(client, "upstream_model"):
            client.upstream_model = model_id
    return client

def resolve_session_agent(
    db: Session, project_id: uuid.UUID, *, intent_id: uuid.UUID | None = None, model_ref: str = "",
) -> AgentRuntime:
    """The build agent of agent sessions. Like :func:`resolve_agent`, but a project left on the offline analyzer
    (``local_dev``) or on opencode without a model still gets a real model when this machine has one: an offline
    coding agent cannot write code, so falling back silently would only waste the person's turn.

    Order: the project's own choice, then opencode's default model, then an Anthropic or OpenAI key (Integrations
    or backend env). Policy denials, the per-intent budget and a disabled agent are never overridden.
    """
    rt = resolve_agent(db, project_id, "build", intent_id=intent_id)
    if model_ref and not rt.skip_reason.startswith(("AI budget", "agent build is disabled")):
        picked = _picked_model(db, project_id, model_ref)
        if isinstance(picked, str):
            return AgentRuntime(rt.spec, None, model_ref, picked)
        return AgentRuntime(rt.spec, picked, model_ref)
    if rt.provider is not None or rt.requested not in {"local_dev", "opencode (no model set)"}:
        return rt
    _, _, cfg = project_registry(db, project_id)
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()
    candidates: list[tuple[str, Any]] = []
    if model_ref := cfg.merged.get("model", ""):
        provider_id, model_id = (model_ref.split("#", 1)[0].split("/", 1) + [""])[:2]
        candidates.append((provider_id, lambda: _opencode_client(cfg, provider_id, model_id) if model_id else None))
    for name in ("anthropic", "openai"):
        candidates.append((name, lambda n=name: resolve_external_provider(n, configs)))
    for provider_id, make in candidates:
        if not evaluate_policy(cfg.policies, "provider.use", provider_id).allowed:
            continue
        client = make()
        if client is not None:
            return AgentRuntime(rt.spec, client, f"{client.name}:{client.model}")
    return AgentRuntime(
        rt.spec, None, rt.requested,
        "no model is available on this machine: log in to your company opencode (`opencode auth login <gateway URL>`) "
        "or add an Anthropic / OpenAI key in LLM Provision.",
    )

def registry_public_view(db: Session, project_id: uuid.UUID) -> dict[str, Any]:
    specs, external, cfg = project_registry(db, project_id)
    agents = []
    for spec in specs.values():
        rt = resolve_agent(db, project_id, spec.id) if spec.status == "active" else None
        d = asdict(spec)
        d["system_preview"] = (spec.system or "")[:400]
        d.pop("system")
        d["runtime"] = rt.as_dict() if rt else None
        agents.append(d)
    return {"agents": agents, "external_agents": external, "opencode": cfg.public_view()}
