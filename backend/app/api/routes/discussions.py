import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agent_platform.registry import effective_llm_choice, resolve_agent
from app.ai.orchestrator import generate_facilitator_reply
from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.models.conflict import Conflict, DiscussionMessage, DiscussionParticipant, DiscussionRoom
from app.models.consensus import ProposalOption, ResolutionProposal
from app.models.identity import User
from app.models.platform import IntegrationConfig
from app.services.ai_usage import record_ai_usage
from app.services.audit import record_audit
from app.services.notifications import notify_project_members
from app.services.realtime import ws_manager

router = APIRouter(tags=["Discussion Rooms"])

def brief_ai_reply(text: str, max_chars: int = 280) -> str:
    """The discussion is for the people: the AI's chat message is at most two sentences, about 280 characters."""
    text = re.sub(r"\s+", " ", re.sub(r"[*#>`]+", "", text or "")).strip()
    parts = re.split(r"(?<=[.!?。！？])\s*", text)
    short = "".join(p if re.search(r"[。！？]$", p) else p + " " for p in parts[:2] if p).strip()
    return short if len(short) <= max_chars else short[: max_chars - 1].rstrip() + "…"



class MessageCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    message_type: str = "comment"
    mentions: list[str] = Field(default_factory=list)
    invoke_facilitator: bool = True


class CloseRoomRequest(BaseModel):
    reason: str = Field(min_length=2)
    action: str = "defer"  # defer | withdraw | reject


def _serialize_room(db: Session, room: DiscussionRoom) -> dict:
    messages = (
        db.query(DiscussionMessage)
        .filter(DiscussionMessage.room_id == room.id)
        .order_by(DiscussionMessage.created_at.asc())
        .all()
    )
    msg_list = []
    for m in messages:
        sender = db.query(User).filter(User.id == m.sender_id).first() if m.sender_id else None
        msg_list.append(
            {
                "id": str(m.id),
                "sender_type": m.sender_type,
                "message_type": m.message_type,
                "content": m.content,
                "mentions": m.mentions,
                "reactions": m.reactions,
                "created_at": m.created_at.isoformat(),
                "sender": {
                    "id": str(sender.id),
                    "username": sender.username,
                    "full_name": sender.full_name,
                    "avatar_color": sender.avatar_color,
                }
                if sender
                else {"id": "ai", "username": "ai-facilitator", "full_name": "CrowdCode AI Facilitator", "avatar_color": "#0f766e"},
            }
        )
    parts = (
        db.query(DiscussionParticipant, User)
        .join(User, User.id == DiscussionParticipant.user_id)
        .filter(DiscussionParticipant.room_id == room.id)
        .all()
    )
    return {
        "id": str(room.id),
        "project_id": str(room.project_id),
        "conflict_id": str(room.conflict_id) if room.conflict_id else None,
        "title": room.title,
        "status": room.status,
        "ai_summary": room.ai_summary,
        "meeting_recommendation": room.meeting_recommendation,
        "closed_reason": room.closed_reason,
        "created_at": room.created_at.isoformat(),
        "closed_at": room.closed_at.isoformat() if room.closed_at else None,
        "participants": [
            {
                "id": str(u.id),
                "username": u.username,
                "full_name": u.full_name,
                "avatar_color": u.avatar_color,
                "role_label": dp.role_label,
            }
            for dp, u in parts
        ],
        "messages": msg_list,
    }


@router.get("/projects/{project_id}/discussions")
def list_discussions(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    rooms = (
        db.query(DiscussionRoom)
        .filter(DiscussionRoom.project_id == project_id)
        .order_by(DiscussionRoom.created_at.desc())
        .all()
    )
    return [_serialize_room(db, r) for r in rooms]


@router.get("/discussions/{room_id}")
def get_discussion(
    room_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    room = db.query(DiscussionRoom).filter(DiscussionRoom.id == room_id).first()
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discussion room not found")
    get_project_with_roles(db, room.project_id, current_user)
    return _serialize_room(db, room)


@router.post("/discussions/{room_id}/messages", status_code=status.HTTP_201_CREATED)
def post_message(
    room_id: uuid.UUID,
    body: MessageCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    room = db.query(DiscussionRoom).filter(DiscussionRoom.id == room_id).first()
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discussion room not found")
    get_project_with_roles(db, room.project_id, current_user)

    msg = DiscussionMessage(
        room_id=room.id,
        sender_id=current_user.id,
        sender_type="human",
        message_type=body.message_type,
        content=body.content.strip(),
        mentions=body.mentions,
    )
    db.add(msg)
    db.flush()

    if body.mentions:
        mentioned_users = db.query(User).filter(User.username.in_([m.lstrip("@") for m in body.mentions])).all()
        if mentioned_users:
            notify_project_members(
                db,
                project_id=room.project_id,
                user_ids=[u.id for u in mentioned_users],
                event_type="discussion.mention",
                title=f"{current_user.full_name} mentioned you in {room.title}",
                body=body.content[:180],
                resource_type="discussion",
                resource_id=str(room.id),
                dedup_prefix=f"mention:{msg.id}",
            )

    if body.invoke_facilitator:
        all_msgs = (
            db.query(DiscussionMessage)
            .filter(DiscussionMessage.room_id == room.id)
            .order_by(DiscussionMessage.created_at.asc())
            .all()
        )
        proposals = (
            db.query(ResolutionProposal)
            .filter(ResolutionProposal.room_id == room.id)
            .order_by(ResolutionProposal.version.desc())
            .first()
        )
        opts = (
            db.query(ProposalOption).filter(ProposalOption.proposal_id == proposals.id).all()
            if proposals
            else []
        )
        configs = db.query(IntegrationConfig).filter(IntegrationConfig.project_id == room.project_id).all()
        sender_names = {
            u.id: u.full_name or u.username
            for u in db.query(User).filter(User.id.in_({m.sender_id for m in all_msgs if m.sender_id})).all()
        }
        provider = effective_llm_choice(db, room.project_id)
        fac_res = generate_facilitator_reply(
            room.title,
            [
                {"sender_type": m.sender_type, "sender_name": sender_names.get(m.sender_id, m.sender_type), "content": m.content}
                for m in all_msgs
            ],
            [{"option_key": o.option_key, "title": o.title} for o in opts],
            preferred_provider=provider,
            integration_configs=configs,
            runtime=resolve_agent(db, room.project_id, "facilitator"),
        )
        record_ai_usage(
            db,
            project_id=room.project_id,
            agent_role="DiscussionFacilitator",
            result=fac_res,
            requested_provider=provider,
            resource_type="discussion_room",
            resource_id=room.id,
        )
        fdata = fac_res.data
        room.ai_summary = fdata.get("summary") or room.ai_summary
        if fdata.get("meeting_recommended"):
            room.meeting_recommendation = {
                "recommended": True,
                "why": "Multiple back-and-forth comments without final consensus.",
                "estimated_duration_minutes": 20,
                "agenda": fdata.get("meeting_agenda", []),
            }
        db.add(
            DiscussionMessage(
                room_id=room.id,
                sender_type="ai_facilitator",
                message_type="summary",
                content=brief_ai_reply(fdata.get("reply_markdown") or fdata.get("summary", "")),
            )
        )

    ws_manager.emit_sync(
        str(room.project_id),
        "discussion.message",
        {"room_id": str(room.id), "sender": current_user.username},
    )
    db.commit()
    return _serialize_room(db, room)


@router.post("/discussions/{room_id}/summarize")
def summarize_discussion(
    room_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    room = db.query(DiscussionRoom).filter(DiscussionRoom.id == room_id).first()
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discussion room not found")
    get_project_with_roles(db, room.project_id, current_user)
    all_msgs = db.query(DiscussionMessage).filter(DiscussionMessage.room_id == room.id).all()
    fac = generate_facilitator_reply(
        room.title,
        [{"sender_type": m.sender_type, "content": m.content} for m in all_msgs],
        [],
    )
    room.ai_summary = fac.data.get("summary", "")
    room.meeting_recommendation = {
        "recommended": bool(fac.data.get("meeting_recommended", True)),
        "why": "Stakeholder alignment check / synchronous sign-off",
        "estimated_duration_minutes": 20,
        "agenda": fac.data.get("meeting_agenda", []),
        "calendar_note": "No calendar invites sent automatically without explicit user authorization.",
    }
    db.commit()
    return _serialize_room(db, room)


@router.post("/discussions/{room_id}/close")
def close_discussion(
    room_id: uuid.UUID,
    body: CloseRoomRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    room = db.query(DiscussionRoom).filter(DiscussionRoom.id == room_id).first()
    if not room:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Discussion room not found")
    get_project_with_roles(
        db,
        room.project_id,
        current_user,
        required_roles={"project_admin", "product_owner"},
    )
    room.status = "Deferred" if body.action == "defer" else "Closed"
    room.closed_reason = body.reason
    room.closed_by_id = current_user.id
    room.closed_at = datetime.now(UTC)
    if room.conflict_id:
        conflict = db.query(Conflict).filter(Conflict.id == room.conflict_id).first()
        if conflict and conflict.status != "Resolved":
            conflict.status = "Deferred" if body.action == "defer" else "Dismissed"
            from app.services.conflict_outcome import announce_conflict_outcome

            announce_conflict_outcome(db, conflict, outcome="deferred" if body.action == "defer" else "dismissed")
    record_audit(
        db,
        action="discussion.closed",
        resource_type="discussion_room",
        resource_id=room.id,
        actor_id=current_user.id,
        project_id=room.project_id,
        details={"action": body.action, "reason": body.reason},
    )
    db.commit()
    return _serialize_room(db, room)
