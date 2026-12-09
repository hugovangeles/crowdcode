"""Agent sessions: conversational coding with realtime conflict alerts (see app/services/agent_session.py)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.git_vcs.service import GitOperationError
from app.models.agent_session import AgentSession
from app.models.identity import User
from app.services.agent_session import (
    SessionBusyError,
    close_session,
    create_session,
    handoff,
    request_abort,
    run_turn,
    session_out,
    sync_with_main,
)
from app.services.claims import add_event, claims_board, update_alerts

router = APIRouter(tags=["Agent Sessions"])
WRITERS = {"project_admin", "product_owner", "developer"}


class SessionCreate(BaseModel):
    title: str = Field(default="", max_length=300)
    model_ref: str = Field(default="", max_length=200)


class AttachmentIn(BaseModel):
    name: str = Field(default="file", max_length=200)
    mime: str = Field(default="", max_length=120)
    data_url: str = Field(max_length=12_000_000)


class MessageIn(BaseModel):
    content: str = Field(default="", max_length=50_000)
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=10)


class SessionPatch(BaseModel):
    model_ref: str = Field(default="", max_length=200)


class AllowIn(BaseModel):
    path: str = Field(min_length=1, max_length=500)


def _load(db: Session, session_id: uuid.UUID, user: User, *, owner: bool = False) -> tuple[AgentSession, list[str]]:
    s = db.query(AgentSession).filter(AgentSession.id == session_id).first()
    if not s:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    _, roles = get_project_with_roles(db, s.project_id, user)
    if owner and s.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the person who owns this session can do that")
    return s, roles


@router.get("/projects/{project_id}/sessions")
def list_sessions(
    project_id: uuid.UUID,
    include_closed: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    q = db.query(AgentSession).filter(AgentSession.project_id == project_id)
    if not include_closed:
        q = q.filter(AgentSession.status != "closed")
    rows = q.order_by(AgentSession.last_activity_at.desc()).limit(200).all()
    mine = [session_out(db, s) for s in rows if s.user_id == current_user.id]
    others = [
        {k: v for k, v in session_out(db, s).items() if k not in {"alerts", "overrides", "usage", "handoff"}}
        for s in rows
        if s.user_id != current_user.id and s.status != "closed"
    ]
    return {"mine": mine, "others": others}


@router.post("/projects/{project_id}/sessions", status_code=status.HTTP_201_CREATED)
def new_session(
    project_id: uuid.UUID,
    body: SessionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user, required_roles=WRITERS)
    try:
        s = create_session(db, project_id, current_user, body.title)
        s.model_ref = body.model_ref.strip()
    except GitOperationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Could not create the session worktree: {exc}") from exc
    db.commit()
    return session_out(db, s, messages=True, files=True)


@router.get("/projects/{project_id}/session-models")
def session_model_options(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Models the agent-session picker can offer on this project (Integrations keys + trusted opencode config)."""
    from app.services.model_catalog import session_models

    get_project_with_roles(db, project_id, current_user)
    return session_models(db, project_id)


@router.patch("/sessions/{session_id}")
def update_session(session_id: uuid.UUID, body: SessionPatch, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Pick the model for this session; it applies from the next message."""
    s, _ = _load(db, session_id, current_user, owner=True)
    s.model_ref = body.model_ref.strip()
    db.commit()
    return session_out(db, s)


@router.get("/projects/{project_id}/claims")
def get_claims(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_with_roles(db, project_id, current_user)
    return {"claims": claims_board(db, project_id)}


@router.get("/sessions/{session_id}")
def get_session(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s, _ = _load(db, session_id, current_user)
    if s.user_id != current_user.id:
        # Teammates see what is being changed (the claim board), not the conversation.
        return {k: v for k, v in session_out(db, s).items() if k not in {"alerts", "overrides", "usage", "handoff"}} | {"readonly": True}
    return session_out(db, s, messages=True, files=True)


@router.post("/sessions/{session_id}/messages")
def post_message(
    session_id: uuid.UUID,
    body: MessageIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    s, _ = _load(db, session_id, current_user, owner=True)
    get_project_with_roles(db, s.project_id, current_user, required_roles=WRITERS)
    if s.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Session is {s.status}; start a new session to keep working")
    text = body.content.strip()
    if not text and not body.attachments:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Write a message or attach a file")
    if s.intent_id is None and len(text) < 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Describe the change in a few words first")
    from app.services.attachments import AttachmentError, to_blocks

    try:
        blocks = to_blocks([a.model_dump() for a in body.attachments])
    except AttachmentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    try:
        stream = run_turn(s.id, current_user.id, text, blocks)
    except SessionBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/abort")
def abort(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s, _ = _load(db, session_id, current_user, owner=True)
    request_abort(s.id)
    return {"status": "stopping"}


@router.post("/sessions/{session_id}/sync")
def sync(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s, _ = _load(db, session_id, current_user, owner=True)
    try:
        out = sync_with_main(db, s)
    except GitOperationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    db.commit()
    return {"result": out, "session": session_out(db, s, messages=True, files=True)}


@router.post("/sessions/{session_id}/undo")
def undo(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Restore the files to before the last turn (or before the last sync) and drop that turn, like opencode's revert."""
    from app.services.agent_session import session_busy
    from app.services.session_rebase import undo_last_turn

    s, _ = _load(db, session_id, current_user, owner=True)
    if s.status != "active":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Reopen the session first")
    if session_busy(s.id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Stop the agent first")
    try:
        out = undo_last_turn(db, s)
    except (ValueError, GitOperationError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    return {"result": out, "session": session_out(db, s, messages=True, files=True)}


@router.post("/execution-tasks/{task_id}/resolve-with-agent")
def resolve_with_agent(task_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Merge gate hit a git conflict on a session hand-off: send it back to the session to be redone on the latest branch."""
    from app.models.execution import ExecutionTask
    from app.services.session_rebase import reopen_for_merge_conflict

    task = db.query(ExecutionTask).filter(ExecutionTask.id == task_id).first()
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution task not found")
    get_project_with_roles(db, task.project_id, current_user, required_roles=WRITERS)
    if task.current_stage != "git_merge_conflict":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This task is not stopped on a merge conflict")
    try:
        s, out = reopen_for_merge_conflict(db, task, current_user)
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (ValueError, GitOperationError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    return {"result": out, "session": session_out(db, s, messages=True, files=True)}


@router.post("/sessions/{session_id}/allow")
def allow_path(session_id: uuid.UUID, body: AllowIn, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The person overrides a strict Claim Guard block for one file."""
    s, _ = _load(db, session_id, current_user, owner=True)
    if body.path not in (s.overrides or []):
        s.overrides = [*(s.overrides or []), body.path]
    add_event(db, s, {"type": "info", "text": f"You allowed edits to {body.path} despite another session's claim."})
    db.commit()
    return session_out(db, s, messages=True, files=True)


@router.post("/sessions/{session_id}/handoff")
def hand_off(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s, roles = _load(db, session_id, current_user, owner=True)
    try:
        out = handoff(db, s, current_user, roles)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    db.commit()
    return {"result": out, "session": session_out(db, s, messages=True, files=True)}


@router.post("/sessions/{session_id}/close")
def close(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s, _ = _load(db, session_id, current_user, owner=True)
    close_session(db, s)
    db.commit()
    return session_out(db, s)


@router.post("/sessions/{session_id}/reopen")
def reopen(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Back to active (e.g. after a failed validation): keep chatting, then hand off again."""
    s, _ = _load(db, session_id, current_user, owner=True)
    s.status = "active"
    s.handoff = {}
    from app.services.claims import refresh_claims

    refresh_claims(db, s)
    update_alerts(db, s)
    db.commit()
    return session_out(db, s, messages=True, files=True)
