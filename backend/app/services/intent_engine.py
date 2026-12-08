import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.agent_platform.registry import resolve_agent
from app.ai.orchestrator import detect_semantic_conflict, run_intent_analyst
from app.models.conflict import (
    Conflict,
    ConflictAnalysis,
    ConflictIntent,
    DiscussionMessage,
    DiscussionParticipant,
    DiscussionRoom,
)
from app.models.consensus import Decision, ProposalOption, ResolutionProposal
from app.models.identity import ProjectMember, ProjectSettings, User
from app.models.intent import Intent, IntentDependency, IntentImpact, IntentVersion
from app.models.platform import IntegrationConfig
from app.services.ai_usage import provider_label, record_ai_usage
from app.services.audit import record_audit
from app.services.footprint import run_footprint_stage, sensitivity_profile
from app.services.notifications import notify_project_members
from app.services.project_state import get_or_create_project_state, record_state_transition
from app.services.realtime import ws_manager


def _get_project_llm_context(db: Session, project_id: uuid.UUID) -> tuple[str, list[IntegrationConfig]]:
    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == project_id).first()
    preferred = settings.preferred_llm_provider if settings else "local_dev"
    configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == project_id).all()
    return preferred, configs


def analyze_intent(db: Session, intent: Intent, actor_id: uuid.UUID | None = None) -> dict[str, Any]:
    intent.status = "Analyzing"
    db.flush()

    preferred, configs = _get_project_llm_context(db, intent.project_id)
    psettings = db.query(ProjectSettings).filter(ProjectSettings.project_id == intent.project_id).first()
    profile = sensitivity_profile(psettings.conflict_sensitivity if psettings else "balanced")
    ps = get_or_create_project_state(db, intent.project_id)
    active_decisions = (
        db.query(Decision)
        .filter(Decision.project_id == intent.project_id, Decision.status == "Approved")
        .order_by(Decision.created_at.desc())
        .limit(20)
        .all()
    )
    # Context Researcher: only the relevant slices of project memory, with provenance ids.
    context = {
        "project_state_version": ps.current_version,
        "approved_target_state": ps.approved_target_state,
        "validated_state": ps.validated_state,
        "active_decisions": [
            {"decision_id": str(d.id), "decision_code": d.decision_code, "behavior": d.final_agreed_behavior}
            for d in active_decisions
        ],
        # Project rule (like CLAUDE.md / AGENTS.md): standing rules every agent must respect.
        "project_rule": (psettings.project_rule if psettings else "")[:8000],
    }
    analyst_rt = resolve_agent(db, intent.project_id, "intent-analyst", intent_id=intent.id)
    analyst_res = run_intent_analyst(
        intent.original_prompt,
        title=intent.title,
        affected_modules=intent.affected_modules,
        preferred_provider=preferred,
        integration_configs=configs,
        context=context,
        runtime=analyst_rt,
    )
    record_ai_usage(
        db,
        project_id=intent.project_id,
        agent_role="IntentAnalyst",
        result=analyst_res,
        requested_provider=analyst_rt.requested,
        resource_type="intent",
        resource_id=intent.id,
    )
    adata = analyst_res.data

    intent.title = adata.get("title") or intent.title
    intent.normalized_description = adata.get("normalized_description") or intent.original_prompt
    intent.intent_category = adata.get("intent_category") or intent.intent_category
    intent.business_goal = adata.get("business_goal") or intent.business_goal
    intent.desired_behavior = adata.get("desired_behavior") or intent.desired_behavior
    intent.affected_modules = adata.get("affected_modules") or intent.affected_modules
    intent.affected_entities = adata.get("affected_entities") or intent.affected_entities
    intent.affected_apis = adata.get("affected_apis") or intent.affected_apis
    intent.data_requirements = adata.get("data_requirements") or intent.data_requirements
    intent.performance_constraints = adata.get("performance_constraints") or intent.performance_constraints
    intent.security_constraints = adata.get("security_constraints") or intent.security_constraints
    if not intent.acceptance_criteria:
        intent.acceptance_criteria = adata.get("acceptance_criteria") or []

    impact = IntentImpact(
        intent_id=intent.id,
        affected_features=adata.get("affected_modules") or [],
        affected_modules=adata.get("affected_modules") or [],
        potential_files=adata.get("potential_files") or [],
        related_apis=adata.get("affected_apis") or [],
        database_impact=adata.get("database_impact") or "",
        security_impact=adata.get("security_impact") or "",
        performance_impact=adata.get("performance_impact") or "",
        risk_level=adata.get("risk_level") or "medium",
        complexity=adata.get("complexity") or "medium",
        confidence_score=float(adata.get("confidence_score", 0.85)),
        missing_information=adata.get("missing_information") or [],
        recommended_next_step=adata.get("recommended_next_step") or "",
    )
    db.add(impact)
    db.flush()

    # Add to proposed state
    def _add_proposed(doc: dict) -> dict:
        features = list(doc.get("functional", {}).get("features", []))
        entry = {"intent_id": str(intent.id), "title": intent.title, "modules": intent.affected_modules}
        if not any(f.get("intent_id") == str(intent.id) for f in features if isinstance(f, dict)):
            features.append(entry)
        doc.setdefault("functional", {})["features"] = features
        return doc

    record_state_transition(
        db,
        project_id=intent.project_id,
        state_layer="proposed",
        mutator=_add_proposed,
        diff_summary=f"Proposed intent added: {intent.title}",
        change_reason="Intent analysis",
        actor_id=actor_id,
    )

    # Compare against active unresolved/ready/in-discussion intents
    active_intents = (
        db.query(Intent)
        .filter(
            Intent.project_id == intent.project_id,
            Intent.id != intent.id,
            Intent.deleted_at.is_(None),
            Intent.status.in_(["Submitted", "Analyzing", "Ready", "Conflict Detected", "Discussion", "Approved"]),
        )
        .all()
    )
    new_payload = {
        "id": str(intent.id),
        "title": intent.title,
        "original_prompt": intent.original_prompt,
        "affected_modules": intent.affected_modules,
        "performance_constraints": intent.performance_constraints,
        "security_constraints": intent.security_constraints,
        "data_requirements": intent.data_requirements,
        "confidence_score": impact.confidence_score,
    }
    existing_payloads = [
        {
            "id": str(i.id),
            "title": i.title,
            "original_prompt": i.original_prompt,
            "affected_modules": i.affected_modules,
            "status": i.status,
            "contributor_id": str(i.contributor_id),
        }
        for i in active_intents
    ]
    detector_rt = resolve_agent(db, intent.project_id, "conflict-detector", intent_id=intent.id)
    conflict_res = detect_semantic_conflict(
        new_payload,
        existing_payloads,
        context,
        preferred_provider=preferred,
        integration_configs=configs,
        runtime=detector_rt,
    )
    record_ai_usage(
        db,
        project_id=intent.project_id,
        agent_role="ConflictDetector",
        result=conflict_res,
        requested_provider=detector_rt.requested,
        resource_type="intent",
        resource_id=intent.id,
    )
    cdata = conflict_res.data
    relationship = cdata.get("relationship", "compatible")
    conflict_confidence = float(cdata.get("confidence_score", 0.9))
    # Low-confidence conflicts request clarification instead of blocking the intents.
    # The threshold follows the project's conflict sensitivity (strict 0.50 / balanced 0.60 / quiet 0.75).
    blocking = conflict_confidence >= profile["semantic_block"]
    duplicate_of: list[str] = []

    conflict_obj: Conflict | None = None
    involved_ids: list[uuid.UUID] = []
    if relationship == "unclear":
        intent.status = "Draft"
    elif relationship == "duplicate" and cdata.get("duplicate_of_intent_ids"):
        intent.status = "Ready"
        duplicate_of = list(cdata["duplicate_of_intent_ids"])
        for dup_id in duplicate_of:
            db.add(IntentDependency(intent_id=intent.id, depends_on_intent_id=uuid.UUID(dup_id), dependency_type="duplicate_of"))
        notify_project_members(
            db,
            project_id=intent.project_id,
            user_ids=[intent.contributor_id],
            event_type="intent.duplicate_detected",
            title=f"Possible duplicate: {intent.title}"[:250],
            body="Your intent closely matches an active intent. Consider withdrawing it or adding to the existing one.",
            resource_type="intent",
            resource_id=str(intent.id),
            dedup_prefix=f"dup:{intent.id}:v{intent.version}",
        )
    elif relationship == "conflict" and cdata.get("conflicting_intent_ids"):
        involved_ids = [uuid.UUID(cid) for cid in cdata["conflicting_intent_ids"]]
        involved_ids.append(intent.id)
        involved_ids = list(dict.fromkeys(involved_ids))

        # Check if a shared open Conflict Case already exists for any of these intents/topic
        topic = cdata.get("topic") or "Semantic Requirement Conflict"
        existing_conflict = (
            db.query(Conflict)
            .join(ConflictIntent, ConflictIntent.conflict_id == Conflict.id)
            .filter(
                Conflict.project_id == intent.project_id,
                Conflict.status.in_(["Open", "In Discussion", "Needs Clarification"]),
                ConflictIntent.intent_id.in_(involved_ids),
            )
            .first()
        )
        if existing_conflict:
            conflict_obj = existing_conflict
            # Link any newly participating intents into the shared conflict case
            linked = {ci.intent_id for ci in existing_conflict.intent_links}
            for iid in involved_ids:
                if iid not in linked:
                    db.add(ConflictIntent(conflict_id=existing_conflict.id, intent_id=iid))
            conflict_obj.version += 1
            if blocking and conflict_obj.status == "Needs Clarification":
                conflict_obj.status = "In Discussion"
                conflict_obj.severity = cdata.get("severity") or conflict_obj.severity
        else:
            existing_count = db.query(Conflict).filter(Conflict.project_id == intent.project_id).count()
            conflict_obj = Conflict(
                project_id=intent.project_id,
                conflict_code=f"CONFLICT #{existing_count + 1:03d}",
                title=topic,
                topic=topic,
                conflict_category=cdata.get("conflict_category") or "Architecture Conflict",
                severity=(cdata.get("severity") or "High") if blocking else "Low",
                status="In Discussion" if blocking else "Needs Clarification",
                affected_modules=intent.affected_modules,
                detected_stage="L1",
                detected_by="conflict-detector",
            )
            db.add(conflict_obj)
            db.flush()
            for iid in involved_ids:
                db.add(ConflictIntent(conflict_id=conflict_obj.id, intent_id=iid))

        # Update status of all involved intents
        involved_intents = db.query(Intent).filter(Intent.id.in_(involved_ids)).all()
        if blocking:
            for inv in involved_intents:
                inv.status = "Conflict Detected"
        else:
            intent.status = "Ready"

        # Save ConflictAnalysis
        analysis = ConflictAnalysis(
            conflict_id=conflict_obj.id,
            summary=cdata.get("summary") or "",
            actual_disagreement=cdata.get("actual_disagreement") or "",
            factual_vs_preference=cdata.get("factual_vs_preference") or "",
            hidden_assumptions=cdata.get("hidden_assumptions") or [],
            potential_consequences=cdata.get("potential_consequences") or "",
            recommended_resolution=cdata.get("recommended_resolution") or "",
            confidence_score=float(cdata.get("confidence_score", 0.9)),
            evidence=[{"intent_id": str(i.id), "prompt": i.original_prompt} for i in involved_intents]
            + [{"ai_evidence": e} for e in cdata.get("evidence") or []],
            provider_used=provider_label(conflict_res),
            tokens_used=conflict_res.prompt_tokens + conflict_res.completion_tokens,
            conflict_type=cdata.get("conflict_type") or "business_logic",
            missing_information=cdata.get("missing_information") or [],
            recommended_next_step=cdata.get("recommended_next_step") or "",
            fallback_reason=conflict_res.fallback_reason,
        )
        db.add(analysis)

        # Ensure DiscussionRoom exists
        room = db.query(DiscussionRoom).filter(DiscussionRoom.conflict_id == conflict_obj.id).first()
        if not room:
            room = DiscussionRoom(
                project_id=intent.project_id,
                conflict_id=conflict_obj.id,
                title=f"{conflict_obj.conflict_code}: {conflict_obj.topic}",
                status="Active",
                ai_summary=cdata.get("summary") or "",
            )
            db.add(room)
            db.flush()

            stakeholder_lines = []
            for inv in involved_intents:
                user = db.query(User).filter(User.id == inv.contributor_id).first()
                uname = user.full_name if user else "Contributor"
                stakeholder_lines.append(f"- **{uname}**: \"{inv.original_prompt}\"")

            missing = cdata.get("missing_information") or []
            if blocking:
                opening = f"I detected a semantic conflict across {len(involved_intents)} submitted intentions:\n"
                closing = "Please review the technical options below, share any missing constraints, and vote when ready."
            else:
                opening = (
                    f"These {len(involved_intents)} intentions **may** conflict, but my confidence is low "
                    f"({conflict_confidence:.0%}), so nothing is blocked yet:\n"
                )
                closing = "Please clarify the scope of your request so I can tell whether this is a real conflict."
            intro_msg = (
                f"**{conflict_obj.conflict_code} — {conflict_obj.topic}**\n\n"
                + opening
                + "\n".join(stakeholder_lines)
                + f"\n\n**Core Disagreement:** {cdata.get('actual_disagreement', '')}\n"
                + f"**Recommended Resolution:** {cdata.get('recommended_resolution', '')}\n"
                + ("**Missing information:**\n" + "\n".join(f"- {m}" for m in missing) + "\n" if missing else "")
                + f"\n{closing}"
            )
            db.add(
                DiscussionMessage(
                    room_id=room.id,
                    sender_type="ai_facilitator",
                    message_type="summary",
                    content=intro_msg,
                )
            )
        else:
            # Add notice of newly linked intention (e.g. Bear joining Ben vs Jimmy)
            user = db.query(User).filter(User.id == intent.contributor_id).first()
            uname = user.full_name if user else "Contributor"
            db.add(
                DiscussionMessage(
                    room_id=room.id,
                    sender_type="ai_facilitator",
                    message_type="clarification",
                    content=(
                        f"**Related Intent Linked ({uname})**: \"{intent.original_prompt}\" has been grouped into "
                        f"{conflict_obj.conflict_code} because it directly relates to {conflict_obj.topic}."
                    ),
                )
            )

        # Invite contributors + product_owners/project_admins
        participant_ids = {inv.contributor_id for inv in involved_intents}
        members = db.query(ProjectMember).filter(ProjectMember.project_id == intent.project_id).all()
        for pm in members:
            if any(r in {"product_owner", "project_admin"} for r in (pm.roles or [])):
                participant_ids.add(pm.user_id)
        existing_parts = {
            dp.user_id
            for dp in db.query(DiscussionParticipant).filter(DiscussionParticipant.room_id == room.id).all()
        }
        for pid in participant_ids:
            if pid not in existing_parts:
                db.add(DiscussionParticipant(room_id=room.id, user_id=pid, role_label="stakeholder"))

        # Ensure multi-option ResolutionProposal exists
        proposal = (
            db.query(ResolutionProposal)
            .filter(ResolutionProposal.conflict_id == conflict_obj.id)
            .order_by(ResolutionProposal.version.desc())
            .first()
        )
        if not proposal and blocking:
            options = cdata.get("options") or []
            rec_key = next((o["option_key"] for o in options if o.get("is_recommended")), "C")
            proposal = ResolutionProposal(
                project_id=intent.project_id,
                conflict_id=conflict_obj.id,
                room_id=room.id,
                title=f"Resolution for {conflict_obj.topic}",
                problem_summary=cdata.get("summary") or "",
                selected_option_key=rec_key,
                recommended_option_key=rec_key,
                reasoning=cdata.get("recommended_resolution") or "",
                technical_implications=cdata.get("factual_vs_preference") or "",
                business_implications=cdata.get("potential_consequences") or "",
                risks=cdata.get("hidden_assumptions") or [],
                acceptance_criteria=[
                    "Every conflicting stakeholder requirement is explicitly addressed or explicitly rejected",
                    "Automated integration and unit tests verify selected architecture",
                ],
                required_approvals={"require_stakeholders": True, "required_roles": ["product_owner"]},
                status="Awaiting Approval",
            )
            db.add(proposal)
            db.flush()
            for opt in options:
                db.add(
                    ProposalOption(
                        proposal_id=proposal.id,
                        option_key=opt["option_key"],
                        title=opt["title"],
                        description=opt["description"],
                        architecture_impact=opt.get("architecture_impact", ""),
                        pros=opt.get("pros", []),
                        cons=opt.get("cons", []),
                        trade_offs=opt.get("trade_offs", ""),
                        is_recommended=bool(opt.get("is_recommended", False)),
                    )
                )

        # Deduplicated notifications to all stakeholders
        notify_project_members(
            db,
            project_id=intent.project_id,
            user_ids=list(participant_ids),
            event_type="conflict.detected" if blocking else "conflict.clarification_requested",
            title=f"{conflict_obj.conflict_code}: {conflict_obj.topic}"[:250],
            body=cdata.get("summary") or "A semantic conflict requires stakeholder consensus.",
            resource_type="conflict",
            resource_id=str(conflict_obj.id),
            dedup_prefix=f"conflict:{conflict_obj.id}:v{conflict_obj.version}",
        )
    else:
        intent.status = "Ready"

    # L2: impact footprint from the repository + deterministic overlap screening (funnel layer 1).
    footprint_res: dict[str, Any] = {}
    if relationship != "unclear":
        skip = set(involved_ids)
        try:
            with db.begin_nested():
                footprint_res = run_footprint_stage(db, intent, skip_intent_ids=skip)
        except Exception as exc:  # noqa: BLE001 - footprinting is best effort, never blocks intent analysis
            footprint_res = {"error": f"{type(exc).__name__}: {exc}"[:300]}

    record_audit(
        db,
        action="intent.analyzed",
        resource_type="intent",
        resource_id=intent.id,
        actor_id=actor_id,
        project_id=intent.project_id,
        details={
            "relationship": relationship,
            "confidence": impact.confidence_score,
            "conflict_id": str(conflict_obj.id) if conflict_obj else None,
            "resource_conflicts": [rc["conflict_id"] for rc in footprint_res.get("resource_conflicts", [])],
        },
    )
    ws_manager.emit_sync(
        str(intent.project_id),
        "intent.analyzed",
        {
            "intent_id": str(intent.id),
            "status": intent.status,
            "relationship": relationship,
            "conflict_id": str(conflict_obj.id) if conflict_obj else None,
        },
    )
    return {
        "intent_status": intent.status,
        "relationship": relationship,
        "confidence_score": impact.confidence_score,
        "conflict_id": str(conflict_obj.id) if conflict_obj else None,
        "conflict_blocking": bool(conflict_obj) and blocking,
        "conflict_confidence": conflict_confidence,
        "duplicate_of_intent_ids": duplicate_of,
        "missing_information": impact.missing_information,
        "analysis_provider": provider_label(analyst_res),
        "detector_provider": provider_label(conflict_res),
        "fallback_reasons": [r for r in (analyst_res.fallback_reason, conflict_res.fallback_reason) if r],
        "conflict_sensitivity": psettings.conflict_sensitivity if psettings else "balanced",
        "footprint": footprint_res,
    }


def create_intent_record(
    db: Session,
    *,
    project_id: uuid.UUID,
    contributor_id: uuid.UUID,
    original_prompt: str,
    title: str = "",
    affected_modules: list[str] | None = None,
    priority: str = "medium",
    deadline: str = "",
    acceptance_criteria: list[str] | None = None,
    discussion_context: str = "",
    auto_analyze: bool = True,
) -> tuple[Intent, dict[str, Any] | None]:
    intent = Intent(
        project_id=project_id,
        contributor_id=contributor_id,
        title=title.strip() or original_prompt.strip()[:80],
        original_prompt=original_prompt.strip(),
        normalized_description=original_prompt.strip(),
        affected_modules=affected_modules or [],
        priority=priority,
        deadline=deadline,
        acceptance_criteria=acceptance_criteria or [],
        discussion_context=discussion_context,
        status="Submitted",
        version=1,
    )
    db.add(intent)
    db.flush()

    db.add(
        IntentVersion(
            intent_id=intent.id,
            version=1,
            prompt_snapshot=intent.original_prompt,
            structured_snapshot={"title": intent.title, "priority": intent.priority},
            change_note="Initial submission",
            edited_by_id=contributor_id,
        )
    )
    record_audit(
        db,
        action="intent.submitted",
        resource_type="intent",
        resource_id=intent.id,
        actor_id=contributor_id,
        project_id=project_id,
        details={"title": intent.title},
    )
    ws_manager.emit_sync(
        str(project_id),
        "intent.submitted",
        {"intent_id": str(intent.id), "title": intent.title, "contributor_id": str(contributor_id)},
    )
    analysis_out = analyze_intent(db, intent, actor_id=contributor_id) if auto_analyze else None
    return intent, analysis_out
