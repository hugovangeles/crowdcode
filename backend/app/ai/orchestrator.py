import re
import time
from typing import Any

from app.ai.constants import INTENT_CATEGORIES
from app.ai.providers import LLMResult, call_structured, mark_fallback
from app.ai.schemas import CodeReviewOut, ConflictDetectionOut, FacilitatorReplyOut, IntentAnalysisOut


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) > 2}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _extract_modules(text: str, explicit_modules: list[str] | None = None) -> list[str]:
    mods = list(explicit_modules or [])
    lower = text.lower()
    mapping = {
        "prediction": "prediction_service",
        "predict": "prediction_service",
        "inference": "prediction_service",
        "database": "persistence",
        "persist": "persistence",
        "stored": "persistence",
        "storage": "persistence",
        "queue": "event_queue",
        "api": "api_gateway",
        "endpoint": "api_gateway",
        "response": "api_gateway",
        "auth": "authentication",
        "token": "authentication",
        "security": "security",
        "cache": "caching",
        "ui": "frontend",
        "dashboard": "frontend",
    }
    for kw, mod in mapping.items():
        if kw in lower and mod not in mods:
            mods.append(mod)
    return mods or ["core"]


def _classify_category(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ["auth", "encrypt", "permission", "rbac", "security", "csrf", "token"]):
        return "Security Requirement"
    if any(k in lower for k in ["latency", "fast", "performance", "throughput", "cache", "not wait"]):
        return "Performance Optimization"
    if any(k in lower for k in ["schema", "table", "column", "migration", "data model", "database"]):
        return "Data Model Change"
    if any(k in lower for k in ["architecture", "queue", "event-driven", "microservice", "async"]):
        return "Architecture Change"
    if any(k in lower for k in ["api", "endpoint", "payload", "contract", "response"]):
        return "API Change"
    if any(k in lower for k in ["fix", "bug", "crash", "error", "broken"]):
        return "Bug Fix"
    if any(k in lower for k in ["refactor", "cleanup", "simplify"]):
        return "Refactoring"
    if any(k in lower for k in ["doc", "readme", "guide"]):
        return "Documentation"
    if any(k in lower for k in ["ui", "ux", "layout", "button", "page"]):
        return "UX Improvement"
    if any(k in lower for k in ["add", "create", "build", "new", "support"]):
        return "New Feature"
    return "Feature Modification"


def _detect_stance(text: str) -> dict[str, bool]:
    lower = text.lower()
    sync_persist = any(
        p in lower
        for p in [
            "before the api returns",
            "before the system reports success",
            "before returning success",
            "before success is returned",
            "must be persisted",
            "safely persisted",
            "safely stored",
            "guarantee that prediction",
            "guarantee that the prediction",
            "synchronous",
            "durable persistence",
        ]
    )
    async_low_latency = any(
        p in lower
        for p in [
            "must not wait for database",
            "not wait for database",
            "not wait for db",
            "low latency",
            "latency is critical",
            "latency is essential",
            "non-blocking",
            "asynchronous",
            "fire and forget",
        ]
    )
    require_auth = any(p in lower for p in ["require auth", "authentication required", "must authenticate", "strict rbac"])
    public_open = any(p in lower for p in ["no auth", "without authentication", "anonymous access", "publicly open"])
    return {
        "sync_persist": sync_persist,
        "async_low_latency": async_low_latency,
        "require_auth": require_auth,
        "public_open": public_open,
    }


_NEGATIONS = ("must not", "mustn't", "should not", "shouldn't", "never", "cannot", "can't", "do not", "don't", "forbid", "disallow", "no longer")
_MODALS = ("must", "should", "always", "require", "requires", "needs to", "has to", "shall")
_STOPWORDS = {"the", "and", "for", "all", "any", "with", "that", "this", "from", "into", "our", "are", "its", "every", "each", "system", "api"}


def other_text_of(intent: dict[str, Any]) -> str:
    return f"{intent.get('title', '')} {intent.get('original_prompt', '')}".strip()


def _polarity(text: str) -> tuple[bool, set[str]] | None:
    """Return (negated, subject_tokens) for the first normative clause, or None if not normative."""
    lower = " " + text.lower() + " "
    for neg in _NEGATIONS:
        idx = lower.find(f" {neg} ")
        if idx != -1:
            clause = lower[idx + len(neg) + 2 :]
            return True, {t for t in _tokenize(clause.split(".")[0]) if t not in _STOPWORDS}
    for mod in _MODALS:
        idx = lower.find(f" {mod} ")
        if idx != -1:
            clause = lower[idx + len(mod) + 2 :]
            return False, {t for t in _tokenize(clause.split(".")[0]) if t not in _STOPWORDS}
    return None


def _polarity_contradiction(a: str, b: str) -> tuple[float, str] | None:
    """Deterministic rule: one text requires X, the other forbids X (same subject)."""
    pa, pb = _polarity(a), _polarity(b)
    if not pa or not pb or pa[0] == pb[0]:
        return None
    sa, sb = pa[1], pb[1]
    if len(sa) < 2 or len(sb) < 2:
        return None
    overlap = len(sa & sb) / max(1, min(len(sa), len(sb)))
    if overlap < 0.4:
        return None
    subject = " ".join(sorted(sa & sb))
    return round(overlap, 2), subject


def _local_intent_analyst(
    prompt: str,
    title: str = "",
    affected_modules: list[str] | None = None,
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
) -> LLMResult:
    t0 = time.monotonic()
    modules = _extract_modules(prompt + " " + title, affected_modules)
    category = _classify_category(prompt + " " + title)
    stance = _detect_stance(prompt)
    tokens = _tokenize(prompt)

    missing: list[str] = []
    confidence = 0.89
    if len(prompt.strip()) < 22 or len(tokens) < 4:
        confidence = 0.45
        missing = [
            "Clarify the specific module or API endpoint affected.",
            "Specify measurable acceptance criteria or error-handling expectations.",
        ]
    elif "make it better" in prompt.lower() or "improve things" in prompt.lower():
        confidence = 0.42
        missing = ["Define what 'better' means (latency, durability, UX, or accuracy)."]

    perf_constraints = []
    data_reqs = []
    sec_constraints = []
    apis = []
    entities = []

    if "prediction" in prompt.lower() or "predict" in prompt.lower():
        apis.append("POST /predict")
        entities.append("PredictionRecord")
    if stance["sync_persist"]:
        data_reqs.append("Guarantee prediction record persistence before acknowledging HTTP 200 success")
    if stance["async_low_latency"]:
        perf_constraints.append("API response path must avoid blocking database write latency")
    if stance["require_auth"]:
        sec_constraints.append("Enforce authenticated caller identity before servicing request")

    potential_files = []
    if "prediction_service" in modules or "api_gateway" in modules:
        potential_files.extend(["src/prediction_api.py", "src/persistence.py", "tests/test_prediction_api.py"])
    else:
        potential_files.append(f"src/{modules[0]}.py")

    data = {
        "title": title.strip() or (prompt.strip()[:80] + ("..." if len(prompt.strip()) > 80 else "")),
        "normalized_description": prompt.strip(),
        "intent_category": category,
        "business_goal": "Align system behavior with contributor requirement: " + prompt.strip()[:140],
        "desired_behavior": prompt.strip(),
        "affected_modules": modules,
        "affected_entities": entities or ["SystemComponent"],
        "affected_apis": apis,
        "data_requirements": data_reqs,
        "performance_constraints": perf_constraints,
        "security_constraints": sec_constraints,
        "acceptance_criteria": [
            f"Automated tests verify: {prompt.strip()[:120]}",
            "No regression in existing project validation checks",
        ],
        "potential_files": potential_files,
        "database_impact": "Writes PredictionRecord" if "persistence" in modules else "Minimal or none",
        "security_impact": "Auth policy check" if sec_constraints else "Standard tenant isolation",
        "performance_impact": "Response latency critical path" if (stance["async_low_latency"] or stance["sync_persist"]) else "Standard",
        "risk_level": "high" if (stance["sync_persist"] or stance["async_low_latency"]) else "medium",
        "complexity": "medium",
        "confidence_score": confidence,
        "missing_information": missing,
        "recommended_next_step": "Request clarification from contributor" if confidence < 0.6 else "Compare against active intents and Project State",
    }
    return LLMResult(
        data=data,
        provider="local_dev",
        model="crowdcode-semantic-analyzer-v1",
        prompt_tokens=0,
        completion_tokens=0,
        cost_usd=0.0,
        latency_ms=max(5, int((time.monotonic() - t0) * 1000)),
    )


def _local_conflict_detector(
    new_intent: dict[str, Any],
    existing_intents: list[dict[str, Any]],
    project_state: dict[str, Any],
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
) -> LLMResult:
    """Compare a new intent against active intents & project state to classify Duplicate / Compatible / Conflict."""
    t0 = time.monotonic()
    new_text = f"{new_intent.get('title', '')} {new_intent.get('original_prompt', '')}"
    new_stance = _detect_stance(new_text)
    new_tokens = _tokenize(new_text)
    new_mods = set(new_intent.get("affected_modules") or [])

    # Check if unclear
    if float(new_intent.get("confidence_score", 0.9)) < 0.60:
        return LLMResult(
            data={
                "relationship": "unclear",
                "conflicting_intent_ids": [],
                "related_intent_ids": [],
                "confidence_score": float(new_intent.get("confidence_score", 0.45)),
                "summary": "Intent lacks sufficient detail; requesting clarification before blocking.",
            },
            provider="local_dev",
            model="crowdcode-conflict-detector-v1",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=max(4, int((time.monotonic() - t0) * 1000)),
        )

    related_ids: list[str] = []
    conflicting_ids: list[str] = []
    duplicate_ids: list[str] = []
    generic_conflicts: list[tuple[dict[str, Any], float, str]] = []

    for other in existing_intents:
        if str(other["id"]) == str(new_intent["id"]):
            continue
        other_text = f"{other.get('title', '')} {other.get('original_prompt', '')}"
        other_stance = _detect_stance(other_text)
        other_tokens = _tokenize(other_text)
        other_mods = set(other.get("affected_modules") or [])
        sim = _jaccard(new_tokens, other_tokens)
        mod_overlap = bool(new_mods & other_mods)

        # Opposing architectural stances -> real semantic conflict
        persistence_tradeoff = (
            (new_stance["sync_persist"] and other_stance["async_low_latency"])
            or (new_stance["async_low_latency"] and other_stance["sync_persist"])
        )
        auth_tradeoff = (
            (new_stance["require_auth"] and other_stance["public_open"])
            or (new_stance["public_open"] and other_stance["require_auth"])
        )
        same_persistence_group = (
            (new_stance["sync_persist"] and other_stance["sync_persist"])
            or (new_stance["async_low_latency"] and other_stance["async_low_latency"])
        )

        contradiction = _polarity_contradiction(new_text, other_text)
        if persistence_tradeoff or auth_tradeoff:
            conflicting_ids.append(str(other["id"]))
        elif contradiction:
            generic_conflicts.append((other, contradiction[0], contradiction[1]))
        elif same_persistence_group and (mod_overlap or sim > 0.15):
            # Aligned requirement on the same contested topic
            related_ids.append(str(other["id"]))
        elif sim >= 0.70 and mod_overlap:
            duplicate_ids.append(str(other["id"]))

    if conflicting_ids:
        # Also include aligned related_ids if any share the conflict domain (e.g., Ben + Bear + Jimmy)
        all_involved = list(dict.fromkeys(conflicting_ids + related_ids))
        is_persistence = new_stance["sync_persist"] or new_stance["async_low_latency"]
        if is_persistence:
            data = {
                "relationship": "conflict",
                "conflicting_intent_ids": all_involved,
                "topic": "Prediction Data Persistence vs. API Latency",
                "conflict_category": "Performance Trade-off & Architecture Conflict",
                "conflict_type": "performance_tradeoff",
                "severity": "High",
                "confidence_score": 0.94,
                "summary": (
                    "These requirements introduce a direct conflict between API response latency and immediate "
                    "database persistence guarantees for prediction records."
                ),
                "actual_disagreement": (
                    "Whether a successful HTTP response requires completed relational database persistence "
                    "(strong synchronous durability) or may return immediately before DB writes (low-latency async)."
                ),
                "factual_vs_preference": (
                    "Factual constraint: synchronous relational DB writes add I/O latency to the request path. "
                    "Preference/business trade-off: whether durable event queuing satisfies 'safely persisted' "
                    "without waiting for the final relational DB commit."
                ),
                "hidden_assumptions": [
                    "Contributors assume 'persisted' implies writing directly to the primary relational database.",
                    "Latency requirement does not specify an exact p95 millisecond SLA threshold.",
                    "Failure recovery semantics (retries, dead-letter queue, idempotency) are not yet specified.",
                ],
                "potential_consequences": (
                    "Implementing both naively produces contradictory code paths or silent data loss during DB slowdowns."
                ),
                "recommended_resolution": (
                    "Adopt Option C (Durable Queue Architecture): persist the prediction event to an append-only "
                    "durable write-ahead queue before returning HTTP 202/200, with idempotent async worker DB ingestion."
                ),
                "options": [
                    {
                        "option_key": "A",
                        "title": "Synchronous Database Persistence",
                        "description": "Write prediction record directly to the primary database before returning API success.",
                        "architecture_impact": "Prediction API blocks on DB transaction commit.",
                        "pros": ["Strong immediate read-after-write consistency", "Simple operational model"],
                        "cons": ["Higher p95/p99 API latency", "DB slowdowns directly degrade API availability"],
                        "trade_offs": "Maximizes strict consistency at the cost of response latency.",
                        "is_recommended": False,
                    },
                    {
                        "option_key": "B",
                        "title": "Asynchronous Eventual Consistency",
                        "description": "Return API success immediately and dispatch an in-memory background task to write to DB.",
                        "architecture_impact": "Non-blocking API handler with best-effort background write.",
                        "pros": ["Lowest possible API response latency"],
                        "cons": ["Risk of prediction data loss on process crash", "Violates durability guarantee"],
                        "trade_offs": "Maximizes speed while sacrificing persistence guarantees.",
                        "is_recommended": False,
                    },
                    {
                        "option_key": "C",
                        "title": "Durable Queue / Write-Ahead Persistence Architecture",
                        "description": (
                            "Persist the prediction payload to a fast durable append-only queue/WAL before returning "
                            "success, then flush asynchronously to the primary database with idempotent retries."
                        ),
                        "architecture_impact": "Introduces durable buffer + idempotent persistence worker + replay monitoring.",
                        "pros": [
                            "Guarantees zero data loss once API reports success",
                            "Keeps API response latency low and insulated from DB spikes",
                            "Satisfies durability and low-latency goals simultaneously",
                        ],
                        "cons": ["Adds queue worker and idempotency key complexity", "Eventual read-after-write visibility in primary DB"],
                        "trade_offs": "Balances durability guarantee and low latency via an explicit durable buffer.",
                        "is_recommended": True,
                    },
                    {
                        "option_key": "D",
                        "title": "Hybrid Tiered Persistence",
                        "description": "Use synchronous DB persistence for critical tagged predictions and async queueing for standard predictions.",
                        "architecture_impact": "Adds routing policy flag (`durability=strict|queued`) on prediction requests.",
                        "pros": ["Flexible per-request SLA"],
                        "cons": ["Two code paths to maintain and test"],
                        "trade_offs": "Operational complexity increases in exchange for per-caller flexibility.",
                        "is_recommended": False,
                    },
                ],
            }
        else:
            data = {
                "relationship": "conflict",
                "conflicting_intent_ids": all_involved,
                "topic": "Authentication & Access Policy Conflict",
                "conflict_category": "Security Conflict",
                "conflict_type": "security",
                "severity": "Critical",
                "confidence_score": 0.92,
                "summary": "Conflicting security posture: one intent enforces strict authentication while another requests anonymous/public access.",
                "actual_disagreement": "Whether the target endpoint permits unauthenticated requests.",
                "factual_vs_preference": "Security policy forbids bypassing authentication on protected data paths.",
                "hidden_assumptions": ["Scope of public endpoints vs. tenant-scoped resources is unspecified."],
                "potential_consequences": "Unauthorized data exposure if unauthenticated access is enabled.",
                "recommended_resolution": "Adopt Option A: Enforce authentication on all prediction APIs, or Option C: Scoped API tokens.",
                "options": [
                    {
                        "option_key": "A",
                        "title": "Enforce Strict Authentication",
                        "description": "Require valid bearer/API authentication on every endpoint.",
                        "architecture_impact": "Middleware enforces auth on all routes.",
                        "pros": ["Strong security boundary"],
                        "cons": ["Requires token provisioning for clients"],
                        "trade_offs": "Security over anonymous convenience.",
                        "is_recommended": True,
                    },
                    {
                        "option_key": "B",
                        "title": "Public Unauthenticated Endpoint",
                        "description": "Allow open unauthenticated requests.",
                        "architecture_impact": "Bypass auth middleware.",
                        "pros": ["Zero onboarding friction"],
                        "cons": ["High abuse and data-leak risk"],
                        "trade_offs": "Convenience at severe security cost.",
                        "is_recommended": False,
                    },
                    {
                        "option_key": "C",
                        "title": "Scoped Read-Only Public Token / Rate-Limited Sandbox",
                        "description": "Require auth for production routes and provide a separate rate-limited sandbox route.",
                        "architecture_impact": "Split public demo route from authenticated production API.",
                        "pros": ["Preserves security while enabling demos"],
                        "cons": ["Extra route maintenance"],
                        "trade_offs": "Balanced compromise.",
                        "is_recommended": False,
                    },
                ],
            }
        return LLMResult(
            data=data,
            provider="local_dev",
            model="crowdcode-conflict-detector-v1",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=max(6, int((time.monotonic() - t0) * 1000)),
        )

    if generic_conflicts:
        other, overlap, subject = max(generic_conflicts, key=lambda g: g[1])
        # Confidence grows with how much of the constrained subject the two requirements share.
        # Below 0.60 the engine asks for clarification instead of blocking work.
        confidence = round(min(0.85, 0.40 + overlap * 0.5), 2)
        ids = [str(g[0]["id"]) for g in generic_conflicts]
        return LLMResult(
            data={
                "relationship": "conflict",
                "conflicting_intent_ids": ids,
                "topic": subject[:120],
                "conflict_category": "Business Logic Conflict",
                "conflict_type": "business_logic",
                "severity": "Medium" if confidence >= 0.6 else "Low",
                "confidence_score": confidence,
                "summary": f"{subject}: required vs forbidden"[:160],
                "evidence": [new_text.strip()[:240], other_text_of(other)[:240]],
                "actual_disagreement": f"Must or must not: {subject}.",
                "factual_vs_preference": (
                    "Factual: the two statements are logically contradictory as written. "
                    "Preference: which behaviour the team wants, or under which conditions each applies."
                ),
                "hidden_assumptions": [
                    "Both statements may target different user groups, environments or endpoints.",
                    "One of the statements may be outdated relative to the current Project State.",
                ],
                "missing_information": [
                    "Scope of each requirement (which endpoints, users or environments).",
                    "Business priority between the two requirements.",
                ],
                "potential_consequences": "Implementing both naively produces inconsistent behaviour or one silently overriding the other.",
                "recommended_resolution": "Split by scope; otherwise pick one.",
                "recommended_next_step": (
                    "Request clarification from both contributors" if confidence < 0.6 else "Open a discussion room and vote"
                ),
                "options": [
                    {
                        "option_key": "A",
                        "title": "Keep the earlier one",
                        "description": other_text_of(other)[:120],
                        "architecture_impact": "The later requirement is rejected.",
                        "pros": ["Keeps existing commitment"],
                        "cons": ["The other contributor's goal is not met"],
                        "trade_offs": "Stability over the new request.",
                        "is_recommended": False,
                    },
                    {
                        "option_key": "B",
                        "title": "Take the new one",
                        "description": new_text.strip()[:120],
                        "architecture_impact": "The earlier requirement is rejected.",
                        "pros": ["Reflects the newest input"],
                        "cons": ["The earlier contributor's goal is not met"],
                        "trade_offs": "Newest request over prior commitment.",
                        "is_recommended": False,
                    },
                    {
                        "option_key": "C",
                        "title": "Split by scope",
                        "description": "Each applies to its own endpoint, role or environment.",
                        "architecture_impact": "Adds a configuration or routing rule that decides which behaviour applies.",
                        "pros": ["Can satisfy both stakeholders when their scopes really differ"],
                        "cons": ["More configuration and test surface"],
                        "trade_offs": "Flexibility at the cost of complexity; only valid if scopes genuinely differ.",
                        "is_recommended": True,
                    },
                ],
            },
            provider="local_dev",
            model="crowdcode-conflict-detector-v1",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=max(4, int((time.monotonic() - t0) * 1000)),
        )

    if duplicate_ids:
        return LLMResult(
            data={
                "relationship": "duplicate",
                "conflicting_intent_ids": [],
                "duplicate_of_intent_ids": duplicate_ids,
                "confidence_score": 0.87,
                "summary": "High semantic similarity with existing active intent; marked as related/duplicate rather than conflict.",
            },
            provider="local_dev",
            model="crowdcode-conflict-detector-v1",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=max(4, int((time.monotonic() - t0) * 1000)),
        )

    return LLMResult(
        data={
            "relationship": "compatible",
            "conflicting_intent_ids": [],
            "related_intent_ids": related_ids,
            "confidence_score": 0.90,
            "summary": "Intent is compatible with current Project State and active intents.",
        },
        provider="local_dev",
        model="crowdcode-conflict-detector-v1",
        prompt_tokens=0,
        completion_tokens=0,
        latency_ms=max(4, int((time.monotonic() - t0) * 1000)),
    )


def _local_facilitator(
    topic: str,
    messages: list[dict[str, Any]],
    proposal_options: list[dict[str, Any]],
) -> LLMResult:
    """Deterministic facilitator used offline. It summarises, never invents agreement."""
    t0 = time.monotonic()
    human_msgs = [m for m in messages if m.get("sender_type") == "human"]
    speakers = list(dict.fromkeys(m.get("sender_name") or m.get("sender_id") or "participant" for m in human_msgs))
    recommended = next((o for o in proposal_options if o.get("is_recommended")), proposal_options[0] if proposal_options else None)
    rec_label = f"Option {recommended['option_key']} ({recommended['title']})" if recommended else "the proposed resolution"

    support: dict[str, set[str]] = {}
    objections: list[str] = []
    for m in human_msgs:
        text = (m.get("content") or "").lower()
        who = m.get("sender_name") or "participant"
        for o in proposal_options:
            key = str(o.get("option_key", "")).lower()
            if f"option {key}" in text and not any(n in text for n in ("not option", "against option", "reject option")):
                support.setdefault(o["option_key"], set()).add(who)
        if any(w in text for w in ("disagree", "object", "concern", "won't work", "not acceptable", "reject")):
            objections.append(who)
        elif recommended and any(w in text for w in ("agree", "looks good", "approve", "let's go with", "+1")):
            support.setdefault(recommended["option_key"], set()).add(who)

    leading = max(support.items(), key=lambda kv: len(kv[1])) if support else None
    all_aligned = bool(leading) and len(speakers) > 0 and len(leading[1]) >= len(speakers) and not objections
    unresolved: list[str] = []
    if not human_msgs:
        unresolved.append("No stakeholder has commented yet; each contributor should clarify their intention.")
    if objections:
        unresolved.append(f"Objections raised by: {', '.join(dict.fromkeys(objections))}.")
    if not all_aligned:
        unresolved.append(f"Confirm whether {rec_label} is acceptable to every stakeholder, or which option each prefers.")

    agreement = [f"Option {leading[0]} supported by {', '.join(sorted(leading[1]))}"] if leading else []
    meeting_needed = len(human_msgs) >= 4 and not all_aligned
    # Short on purpose: the chat is for the people; the fuller picture goes into the summary.
    reply = ("Everyone who commented supports the same option. Please vote on the proposal to make it final."
             if all_aligned else (unresolved[0] if unresolved else f"Which option works for you? I'd suggest {rec_label}."))
    attendees = speakers or ["All conflict stakeholders"]
    return LLMResult(
        data={
            "reply_markdown": reply,
            "summary": f"{len(human_msgs)} comments on {topic}. " + (f"Leading: Option {leading[0]}." if leading else "No clear preference yet."),
            "areas_of_agreement": agreement,
            "unresolved_questions": unresolved,
            "consensus_ready": all_aligned,
            "meeting_recommended": meeting_needed,
            "meeting_reason": "Asynchronous discussion has not converged after several rounds." if meeting_needed else "",
            "meeting_attendees": attendees,
            "meeting_agenda": [
                f"Restate each stakeholder's requirement for {topic}",
                "Walk through the trade-offs of each option",
                f"Decide on {rec_label} or an alternative and record approvals",
            ],
            "meeting_duration_minutes": 30,
        },
        provider="local_dev",
        model="crowdcode-facilitator-v2",
        prompt_tokens=0,
        completion_tokens=0,
        latency_ms=max(1, int((time.monotonic() - t0) * 1000)),
    )


# ---------------------------------------------------------------------------
# Public AI roles: external provider first (schema-validated), deterministic fallback
# ---------------------------------------------------------------------------

INTENT_ANALYST_PROMPT = (
    "You are CrowdCode's Intent Analyst. Convert the contributor's natural-language request into a structured intent. "
    f"intent_category must be one of: {', '.join(INTENT_CATEGORIES)}. "
    "Set confidence_score below 0.6 and list missing_information when the request is too vague to implement. "
    "Do not invent requirements the contributor did not state. "
    "Write title and normalized_description in the contributor's own language. The title is a short, faithful summary of "
    "what they asked for (e.g. 把「企業級人工智慧解決方案」標題縮小 → 縮小首頁「企業級人工智慧解決方案」標題), never a broader goal you inferred. "
    "A concrete edit to a named element, text or style of an existing page is clear enough to implement (confidence 0.7 or higher)."
)

CONFLICT_DETECTOR_PROMPT = (
    "You are CrowdCode's Semantic Conflict Detector and Technical Architect. Compare new_intent with existing_intents "
    "(active, unresolved requests from other contributors), the approved target state, the validated state and active decisions. "
    "Decide whether the new intent conflicts with, duplicates, or is compatible with them. "
    "Do not call two intents conflicting just because they mention the same feature, and do not call them independent just "
    "because they touch different modules: reason about the resulting system behaviour. "
    "Classify the conflict_type (direct_code_overlap, api_contract, data_model, business_logic, performance_tradeoff, security, "
    "workflow, dependency). For a conflict, give evidence quoting the intents, separate factual from preference disagreement, "
    "list hidden assumptions and missing information, and propose at least three alternative options with pros, cons and "
    "trade-offs, marking at most one as recommended. Never claim stakeholders agree. Use a confidence_score below 0.6 when "
    "unsure; low-confidence conflicts lead to clarification requests, not blocking. "
    "existing_intents may also list the change requests teammates made in their agent sessions, including ones already "
    "merged into main (status 'merged'). A new request that reverses or contradicts one of those on the same element or "
    "behaviour (make X bigger vs make X smaller, show vs hide, blue vs red) is a business_logic conflict, even when it was "
    "already merged: the team has to decide which one wins. "
    "Be terse, in the contributors' language. summary is one short line naming the clash, not a sentence about intents "
    "(e.g. 「關於我們」字體：放大 vs 縮小), about 15 words at most. topic is 2-5 words. Each option title is 2-5 words; each "
    "option description is one short clause on what happens if chosen (about 12 words at most). recommended_resolution and "
    "actual_disagreement are one short sentence each. Never restate both intents in full and skip filler such as "
    "'the new intent', 'an existing intent' or 'implement'."
)

FACILITATOR_PROMPT = (
    "You are CrowdCode's AI Conflict Facilitator, a technical mediator, not a chatbot. Identify the actual disagreement, "
    "areas of agreement, and unresolved questions. You may recommend an option and explain why, but never fabricate "
    "agreement and never treat your recommendation as an approval: only stakeholder votes count. Set consensus_ready only "
    "if every stakeholder who spoke explicitly supports the same option. Recommend a meeting only when asynchronous "
    "discussion is not converging, with attendees, agenda and duration. "
    "The discussion belongs to the people, so speak briefly: reply_markdown is posted in their chat and must be at most "
    "two short sentences (about 40 words), plain text, in the language the participants write in, saying only the one "
    "most useful thing (a question that unblocks them, or that everyone now agrees and should vote). Keep summary to at "
    "most three sentences."
)

CODE_REVIEWER_PROMPT = (
    "You are CrowdCode's AI Code Reviewer. Review the diff against the approved decision and acceptance criteria. "
    "Check requirements coverage, incorrect assumptions, regressions, security, performance, maintainability, unnecessary "
    "scope expansion and missing tests. Your review is advisory: never claim tests passed; test results are reported separately."
)


def _finish(result: LLMResult | None, local: LLMResult, preferred: str, reason: str) -> LLMResult:
    if result is not None:
        return result
    return mark_fallback(local, preferred, reason)


def _runtime_call(
    runtime: Any,
    preferred_provider: str,
    default_prompt: str,
    payload: dict[str, Any],
    schema: Any,
    integration_configs: list[Any] | None,
) -> tuple[LLMResult | None, str, str]:
    """Call through a resolved AgentRuntime (registry spec + provider) when given, else the legacy path.

    Returns (result, failure_or_skip_reason, requested_label).
    """
    if runtime is None:
        ext, reason = call_structured(preferred_provider, default_prompt, payload, schema, integration_configs)
        return ext, reason, preferred_provider
    if runtime.skip_reason or runtime.provider is None:
        return None, runtime.skip_reason, runtime.requested
    ext, reason = call_structured(
        runtime.requested, runtime.spec.system or default_prompt, payload, schema, provider=runtime.provider
    )
    return ext, reason, runtime.requested


def run_intent_analyst(
    prompt: str,
    title: str = "",
    affected_modules: list[str] | None = None,
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
    context: dict[str, Any] | None = None,
    runtime: Any = None,
) -> LLMResult:
    ext, reason, preferred_provider = _runtime_call(
        runtime,
        preferred_provider,
        INTENT_ANALYST_PROMPT,
        {"prompt": prompt, "title": title, "hint_modules": affected_modules or [], "project_context": context or {}},
        IntentAnalysisOut,
        integration_configs,
    )
    if ext is None:
        return mark_fallback(_local_intent_analyst(prompt, title, affected_modules), preferred_provider, reason)
    return ext


def detect_semantic_conflict(
    new_intent: dict[str, Any],
    existing_intents: list[dict[str, Any]],
    project_state: dict[str, Any],
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
    runtime: Any = None,
) -> LLMResult:
    """Compare a new intent against active intents & project state: conflict / duplicate / compatible / unclear."""
    # An unclear intent is never escalated to a conflict, whatever the provider says.
    if float(new_intent.get("confidence_score", 0.9)) < 0.60:
        return _local_conflict_detector(new_intent, existing_intents, project_state)
    ext, reason, preferred_provider = _runtime_call(
        runtime,
        preferred_provider,
        CONFLICT_DETECTOR_PROMPT,
        {"new_intent": new_intent, "existing_intents": existing_intents, "project_state": project_state},
        ConflictDetectionOut,
        integration_configs,
    )
    if ext is not None:
        known = {str(i["id"]) for i in existing_intents}
        for key in ("conflicting_intent_ids", "related_intent_ids", "duplicate_of_intent_ids"):
            # The model may only reference intents it was shown.
            ext.data[key] = [i for i in ext.data.get(key, []) if i in known]
        if ext.data["relationship"] == "conflict" and not ext.data["conflicting_intent_ids"]:
            ext.data["relationship"] = "compatible"
        return ext
    return mark_fallback(
        _local_conflict_detector(new_intent, existing_intents, project_state), preferred_provider, reason
    )


def generate_facilitator_reply(
    topic: str,
    messages: list[dict[str, Any]],
    proposal_options: list[dict[str, Any]],
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
    runtime: Any = None,
) -> LLMResult:
    ext, reason, preferred_provider = _runtime_call(
        runtime,
        preferred_provider,
        FACILITATOR_PROMPT,
        {"topic": topic, "messages": messages[-20:], "options": proposal_options},
        FacilitatorReplyOut,
        integration_configs,
    )
    return _finish(ext, _local_facilitator(topic, messages, proposal_options), preferred_provider, reason)


_SECRET_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*=\s*['\"][^'\"]{8,}['\"]"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
]


def _deterministic_review(
    decision: dict[str, Any], plan: dict[str, Any], changes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    changed = [c["file_path"] for c in changes]
    planned = set(plan.get("affected_files") or [])
    if not changed:
        comments.append({"category": "requirements_coverage", "severity": "error", "file_path": "",
                         "comment": "No files were changed; the approved decision is not implemented."})
    tests = [f for f in changed if "test" in f.lower()]
    if changed and not tests:
        comments.append({"category": "missing_tests", "severity": "warning", "file_path": "",
                         "comment": "No test files were added or modified for this change."})
    extra = [f for f in changed if planned and f not in planned]
    if extra:
        comments.append({"category": "scope_expansion", "severity": "warning", "file_path": ", ".join(extra[:5]),
                         "comment": f"{len(extra)} file(s) changed outside the implementation plan."})
    for c in changes:
        added = "\n".join(ln[1:] for ln in c.get("diff_text", "").splitlines() if ln.startswith("+") and not ln.startswith("+++"))
        if any(p.search(added) for p in _SECRET_PATTERNS):
            comments.append({"category": "security", "severity": "error", "file_path": c["file_path"],
                             "comment": "Possible hard-coded credential added."})
        if re.search(r"\b(eval|exec)\(|shell=True|pickle\.loads", added):
            comments.append({"category": "security", "severity": "warning", "file_path": c["file_path"],
                             "comment": "Potentially unsafe call (eval/exec/shell=True/pickle) added."})
        if c.get("lines_removed", 0) > 200:
            comments.append({"category": "regression_risk", "severity": "warning", "file_path": c["file_path"],
                             "comment": f"Large deletion ({c['lines_removed']} lines); confirm nothing required was removed."})
    if decision.get("acceptance_criteria") and tests:
        comments.append({"category": "requirements_coverage", "severity": "info", "file_path": "",
                         "comment": f"{len(decision['acceptance_criteria'])} acceptance criteria to confirm against tests: "
                                    + "; ".join(decision["acceptance_criteria"][:3])})
    return comments


def review_code_changes(
    decision: dict[str, Any],
    plan: dict[str, Any],
    changes: list[dict[str, Any]],
    preferred_provider: str = "local_dev",
    integration_configs: list[Any] | None = None,
) -> LLMResult:
    """AI Code Reviewer (advisory). Deterministic checks always run; an LLM adds semantic review when configured."""
    t0 = time.monotonic()
    comments = _deterministic_review(decision, plan, changes)
    for c in comments:
        c["source"] = "deterministic_rule"
    ext, reason = call_structured(
        preferred_provider,
        CODE_REVIEWER_PROMPT,
        {
            "decision": decision,
            "plan": plan,
            "changes": [{"file_path": c["file_path"], "diff": c.get("diff_text", "")[:6000]} for c in changes[:20]],
        },
        CodeReviewOut,
        integration_configs,
    )
    if ext is not None:
        for c in ext.data["comments"]:
            c["source"] = f"llm:{ext.provider}"
        comments.extend(ext.data["comments"])
    errors = sum(1 for c in comments if c["severity"] == "error")
    warnings = sum(1 for c in comments if c["severity"] == "warning")
    summary = (ext.data["summary"] + " " if ext is not None else "") + f"{errors} error(s), {warnings} warning(s) from review rules."
    for c in comments:
        c["advisory"] = True
    result = LLMResult(
        data={"summary": "AI Code Review (advisory, not a test result): " + summary, "comments": comments},
        provider=ext.provider if ext else "local_dev",
        model=ext.model if ext else "crowdcode-review-rules-v1",
        prompt_tokens=ext.prompt_tokens if ext else 0,
        completion_tokens=ext.completion_tokens if ext else 0,
        cost_usd=ext.cost_usd if ext else 0.0,
        latency_ms=int((time.monotonic() - t0) * 1000),
    )
    return mark_fallback(result, preferred_provider, reason) if ext is None else result
