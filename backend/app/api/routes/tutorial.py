import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.git_vcs.service import GitOperationError
from app.models.identity import User
from app.models.tutorial import TutorialSession
from app.services import tutorial as tutorial_service

router = APIRouter(tags=["Tutorial"])


class TutorialActionRequest(BaseModel):
    action: str  # next | auto


def _own_session(db: Session, session_id: uuid.UUID, user: User) -> TutorialSession:
    ts = db.query(TutorialSession).filter(TutorialSession.id == session_id).first()
    if not ts or ts.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tutorial not found")
    return ts


@router.post("/tutorials", status_code=status.HTTP_201_CREATED)
def start_tutorial(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Create a sandbox project with simulated teammates and start the guided walkthrough."""
    try:
        ts = tutorial_service.start_tutorial(db, current_user)
    except (tutorial_service.TutorialError, GitOperationError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    ts = tutorial_service.tick(db, ts)
    return tutorial_service.serialize(db, ts)


@router.get("/tutorials/current")
def current_tutorial(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The learner's latest tutorial (or null). Reading it also lets the simulated teammates react."""
    ts = tutorial_service.active_session(db, current_user)
    if not ts:
        return None
    ts = tutorial_service.tick(db, ts)
    return tutorial_service.serialize(db, ts)


@router.post("/tutorials/{session_id}/actions")
def tutorial_action(
    session_id: uuid.UUID,
    body: TutorialActionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ts = _own_session(db, session_id, current_user)
    try:
        ts = tutorial_service.act(db, ts, body.action)
    except (tutorial_service.TutorialError, PermissionError, ValueError, GitOperationError) as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return tutorial_service.serialize(db, ts)


@router.post("/tutorials/{session_id}/dismiss")
def dismiss_tutorial(session_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ts = _own_session(db, session_id, current_user)
    tutorial_service.dismiss(db, ts)
    return {"status": ts.status}
