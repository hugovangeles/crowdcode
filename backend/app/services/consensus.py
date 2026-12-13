import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.conflict import Conflict, ConflictIntent, DiscussionMessage, DiscussionRoom
from app.models.consensus import Decision, DecisionApproval, ResolutionProposal
from app.models.identity import ProjectMember, ProjectSettings, User
from app.models.intent import Intent
from app.services.audit import record_audit
from app.services.notifications import notify_project_members
from app.services.project_state import record_state_transition
from app.services.realtime import ws_manager


def _next_decision_number(db: Session, project_id: uuid.UUID) -> int:
    codes = [c for (c,) in db.query(Decision.decision_code).filter(Decision.project_id == project_id).all()]
    nums = [int(c[4:7]) for c in codes if c.startswith("DEC-") and c[4:7].isdigit()]
    return (max(nums) if nums else 0) + 1


def insert_decision(db: Session, **fields: Any) -> tuple[Decision, bool]:
    """Insert a Decision Record safely under concurrency.

    Returns (decision, created). If another transaction already recorded the decision for this
    proposal version, that record is returned instead of creating a second one. A clash on the
    generated DEC-### code is retried with the next free number.
    """
    project_id = fields["project_id"]
    for _ in range(5):
        if fields.get("proposal_id") is not None:
            existing = (
                db.query(Decision)
                .filter(Decision.proposal_id == fields["proposal_id"], Decision.version == fields.get("version", 1))
                .first()
            )
            if existing:
                return existing, False
        decision = Decision(decision_code=f"DEC-{_next_decision_number(db, project_id):03d}", **fields)
        try:
            with db.begin_nested():
                db.add(decision)
                db.flush()
            return decision, True
        except IntegrityError:
            continue
    raise RuntimeError("Could not allocate a unique decision record; retry the approval")


def evaluate_proposal_consensus(db: Session, proposal: ResolutionProposal) -> dict[str, Any]:
    """Evaluate role-based + stakeholder approval rules without treating AI recommendations as votes."""
    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == proposal.project_id).first()
    policy = settings.approval_policy if settings else {}
    required_roles = set(policy.get("required_roles", ["product_owner"]))
    require_stakeholders = bool(policy.get("require_all_conflict_stakeholders", True))
    min_approvals = int(policy.get("min_approvals", 2))

    approvals = (
        db.query(DecisionApproval)
        .filter(
            DecisionApproval.proposal_id == proposal.id,
            DecisionApproval.proposal_version == proposal.version,
        )
        .all()
    )
    rejected_votes = [a for a in approvals if a.decision_choice == "reject"]
    approve_votes = [a for a in approvals if a.decision_choice == "approve"]
    approver_ids = {a.user_id for a in approve_votes}
    # Approvals only count together when they are for the same option: split votes wait until someone changes theirs.
    by_option: dict[str, set[uuid.UUID]] = {}
    for a in approve_votes:
        by_option.setdefault(a.selected_option_key or proposal.selected_option_key, set()).add(a.user_id)
    split = len(by_option) > 1
    agreed_option = next(iter(by_option)) if len(by_option) == 1 else None

    # Check if any security intent is attached -> require project_admin
    stakeholder_ids: set[uuid.UUID] = set()
    related_intent_ids: list[str] = []
    if proposal.conflict_id:
        links = db.query(ConflictIntent).filter(ConflictIntent.conflict_id == proposal.conflict_id).all()
        intent_ids = [l.intent_id for l in links]
        related_intent_ids = [str(i) for i in intent_ids]
        intents = db.query(Intent).filter(Intent.id.in_(intent_ids)).all()
        for inv in intents:
            stakeholder_ids.add(inv.contributor_id)
            if inv.intent_category == "Security Requirement" or inv.security_constraints:
                required_roles.add(policy.get("security_extra_role", "project_admin"))

    # Verify role coverage
    members = db.query(ProjectMember).filter(ProjectMember.project_id == proposal.project_id).all()
    user_roles_map = {m.user_id: set(m.roles or []) for m in members}
    covered_roles: set[str] = set()
    for uid in approver_ids:
        covered_roles |= user_roles_map.get(uid, set())

    missing_roles = [r for r in required_roles if r not in covered_roles]
    missing_stakeholders = [str(sid) for sid in stakeholder_ids if sid not in approver_ids] if require_stakeholders else []

    if rejected_votes:
        status_out = "Rejected"
    elif not split and len(approver_ids) >= min_approvals and not missing_roles and not missing_stakeholders:
        status_out = "Approved"
    else:
        status_out = "Awaiting Approval"

    return {
        "status": status_out,
        "approval_count": len(approver_ids),
        "min_approvals": min_approvals,
        "missing_roles": missing_roles,
        "missing_stakeholders": missing_stakeholders,
        "related_intent_ids": related_intent_ids,
        "stakeholder_ids": [str(s) for s in stakeholder_ids],
        "split": split,
        "agreed_option": agreed_option,
        "votes_by_option": {k: len(v) for k, v in sorted(by_option.items())},
    }


def cast_proposal_vote(
    db: Session,
    *,
    proposal: ResolutionProposal,
    user: User,
    user_roles: list[str],
    choice: str,  # approve | reject | defer
    selected_option_key: str | None = None,
    comment: str = "",
) -> dict[str, Any]:
    if "observer" in user_roles and len(user_roles) == 1:
        raise PermissionError("Observers cannot approve or reject proposals")

    if selected_option_key:
        valid_keys = {o.option_key for o in proposal.options}
        if selected_option_key not in valid_keys:
            raise ValueError(f"Invalid option key: {selected_option_key}")
        if choice == "approve":
            proposal.selected_option_key = selected_option_key

    existing = (
        db.query(DecisionApproval)
        .filter(
            DecisionApproval.proposal_id == proposal.id,
            DecisionApproval.user_id == user.id,
            DecisionApproval.proposal_version == proposal.version,
        )
        .first()
    )
    if existing:
        existing.decision_choice = choice
        existing.selected_option_key = selected_option_key or proposal.selected_option_key
        existing.role_at_approval = ",".join(user_roles)
        existing.comment = comment
    else:
        db.add(
            DecisionApproval(
                proposal_id=proposal.id,
                user_id=user.id,
                proposal_version=proposal.version,
                decision_choice=choice,
                selected_option_key=selected_option_key or proposal.selected_option_key,
                role_at_approval=",".join(user_roles),
                comment=comment,
            )
        )
    db.flush()

    eval_res = evaluate_proposal_consensus(db, proposal)
    proposal.status = eval_res["status"]

    decision: Decision | None = None
    if eval_res["status"] == "Rejected":
        if proposal.conflict_id:
            conflict = db.query(Conflict).filter(Conflict.id == proposal.conflict_id).first()
            if conflict:
                conflict.status = "Open"
        ws_manager.emit_sync(
            str(proposal.project_id),
            "proposal.rejected",
            {"proposal_id": str(proposal.id), "by": user.username},
        )
    elif eval_res["status"] == "Approved":
        proposal.selected_option_key = eval_res["agreed_option"] or proposal.selected_option_key
        # Create immutable Decision Record if not already created for this proposal version
        existing_dec = (
            db.query(Decision)
            .filter(Decision.proposal_id == proposal.id, Decision.version == 1)
            .first()
        )
        if not existing_dec:
            chosen_opt = next(
                (o for o in proposal.options if o.option_key == proposal.selected_option_key), None
            )
            rejected_opts = [
                {"option_key": o.option_key, "title": o.title, "trade_offs": o.trade_offs}
                for o in proposal.options
                if o.option_key != proposal.selected_option_key
            ]
            approvers_data = []
            for a in (
                db.query(DecisionApproval)
                .filter(
                    DecisionApproval.proposal_id == proposal.id,
                    DecisionApproval.proposal_version == proposal.version,
                    DecisionApproval.decision_choice == "approve",
                )
                .all()
            ):
                u = db.query(User).filter(User.id == a.user_id).first()
                approvers_data.append(
                    {
                        "user_id": str(a.user_id),
                        "username": u.username if u else "",
                        "full_name": u.full_name if u else "",
                        "role": a.role_at_approval,
                        "option_key": a.selected_option_key,
                        "approved_at": a.created_at.isoformat(),
                    }
                )

            final_behavior = (
                f"[{chosen_opt.option_key}: {chosen_opt.title}] {chosen_opt.description}"
                if chosen_opt
                else proposal.reasoning
            )
            decision, created = insert_decision(
                db,
                project_id=proposal.project_id,
                proposal_id=proposal.id,
                conflict_ids=[str(proposal.conflict_id)] if proposal.conflict_id else [],
                related_intent_ids=eval_res["related_intent_ids"],
                final_agreed_behavior=final_behavior,
                rejected_alternatives=rejected_opts,
                reasons=proposal.reasoning,
                risks_accepted=proposal.risks,
                approvers=approvers_data,
                acceptance_criteria=proposal.acceptance_criteria,
                status="Approved",
                version=1,
            )
        if not existing_dec and created:
            # Update Approved Target State
            def _update_approved(doc: dict) -> dict:
                doc.setdefault("decisions", {}).setdefault("active", []).append(
                    {
                        "decision_id": str(decision.id),
                        "decision_code": decision.decision_code,
                        "behavior": decision.final_agreed_behavior,
                    }
                )
                doc.setdefault("architecture", {}).setdefault("components", []).append(
                    {
                        "decision_code": decision.decision_code,
                        "option": proposal.selected_option_key,
                        "summary": chosen_opt.architecture_impact if chosen_opt else final_behavior,
                    }
                )
                doc.setdefault("execution", {}).setdefault("approved_changes", []).append(decision.decision_code)
                return doc

            state_ver = record_state_transition(
                db,
                project_id=proposal.project_id,
                state_layer="approved_target",
                mutator=_update_approved,
                diff_summary=f"{decision.decision_code} approved: {chosen_opt.title if chosen_opt else proposal.title}",
                change_reason=f"Consensus reached on {proposal.title}",
                actor_id=user.id,
                decision_id=decision.id,
            )
            decision.project_state_version = state_ver.version

            # Mark conflict resolved & intents approved & room closed
            if proposal.conflict_id:
                conflict = db.query(Conflict).filter(Conflict.id == proposal.conflict_id).first()
                if conflict:
                    conflict.status = "Resolved"
                    conflict.resolved_at = datetime.now(UTC)
                room = db.query(DiscussionRoom).filter(DiscussionRoom.conflict_id == proposal.conflict_id).first()
                if room:
                    room.status = "Closed"
                    room.closed_reason = f"Approved as {decision.decision_code}"
                    room.closed_by_id = user.id
                    room.closed_at = datetime.now(UTC)
                    db.add(
                        DiscussionMessage(
                            room_id=room.id,
                            sender_type="system",
                            message_type="proposal",
                            content=f"Consensus achieved! Immutable Decision Record **{decision.decision_code}** created.",
                        )
                    )

            for iid in eval_res["related_intent_ids"]:
                inv = db.query(Intent).filter(Intent.id == uuid.UUID(iid)).first()
                if inv:
                    inv.status = "Approved"

            # An earlier decision on the same requests is overruled by this one, and every session involved learns
            # the outcome; unmerged work is redone to match it before it can merge.
            from app.services.conflict_outcome import announce_conflict_outcome, supersede_older_decisions

            overruled = supersede_older_decisions(db, decision)
            if overruled:
                ids = {str(d.id) for d in overruled}

                def _drop(doc: dict) -> dict:
                    decs = doc.setdefault("decisions", {})
                    decs["active"] = [x for x in decs.get("active", []) if x.get("decision_id") not in ids]
                    decs.setdefault("superseded", []).extend(
                        {"decision_id": str(d.id), "decision_code": d.decision_code, "by": decision.decision_code} for d in overruled)
                    return doc

                record_state_transition(
                    db, project_id=proposal.project_id, state_layer="approved_target", mutator=_drop,
                    diff_summary=f"{decision.decision_code} overrules {', '.join(d.decision_code for d in overruled)}",
                    change_reason=f"Consensus reached on {proposal.title}", actor_id=user.id, decision_id=decision.id,
                )
            if proposal.conflict_id:
                conflict = db.query(Conflict).filter(Conflict.id == proposal.conflict_id).first()
                if conflict:
                    announce_conflict_outcome(db, conflict, outcome="decided", decision=decision)

            notify_project_members(
                db,
                project_id=proposal.project_id,
                event_type="decision.approved",
                title=f"{decision.decision_code} Approved",
                body=decision.final_agreed_behavior[:180],
                resource_type="decision",
                resource_id=str(decision.id),
                dedup_prefix=f"decision:{decision.id}",
            )

    record_audit(
        db,
        action=f"proposal.{choice}",
        resource_type="resolution_proposal",
        resource_id=proposal.id,
        actor_id=user.id,
        project_id=proposal.project_id,
        details={"choice": choice, "option": proposal.selected_option_key, "status": proposal.status},
    )
    ws_manager.emit_sync(
        str(proposal.project_id),
        "proposal.updated",
        {
            "proposal_id": str(proposal.id),
            "status": proposal.status,
            "decision_id": str(decision.id) if decision else None,
        },
    )
    return {"proposal_status": proposal.status, "evaluation": eval_res, "decision": decision}
