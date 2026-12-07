import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.identity import ProjectMember, User
from app.models.platform import Notification
from app.services.realtime import ws_manager


def create_notification(
    db: Session,
    *,
    user_id: uuid.UUID,
    project_id: uuid.UUID | None,
    event_type: str,
    title: str,
    body: str,
    resource_type: str = "",
    resource_id: str = "",
    dedup_key: str,
) -> Notification | None:
    existing = (
        db.query(Notification)
        .filter(Notification.user_id == user_id, Notification.dedup_key == dedup_key)
        .first()
    )
    if existing:
        return existing

    notif = Notification(
        user_id=user_id,
        project_id=project_id,
        event_type=event_type,
        title=title,
        body=body,
        resource_type=resource_type,
        resource_id=str(resource_id),
        dedup_key=dedup_key,
    )
    try:
        with db.begin_nested():
            db.add(notif)
            db.flush()
    except IntegrityError:
        return (
            db.query(Notification)
            .filter(Notification.user_id == user_id, Notification.dedup_key == dedup_key)
            .first()
        )
    if project_id:
        ws_manager.emit_sync(
            str(project_id),
            event_type,
            {
                "notification_id": str(notif.id),
                "user_id": str(user_id),
                "title": title,
                "body": body,
                "resource_type": resource_type,
                "resource_id": str(resource_id),
            },
        )
    return notif


def is_muted(user: User | None, project_id: uuid.UUID, event_type: str) -> bool:
    prefs = (user.notification_preferences or {}) if user else {}
    if str(project_id) in (prefs.get("muted_project_ids") or []):
        return True
    muted = set(prefs.get("muted_event_types") or [])
    return event_type in muted or event_type.split(".")[0] + ".*" in muted


def notify_project_members(
    db: Session,
    *,
    project_id: uuid.UUID,
    user_ids: list[uuid.UUID] | None = None,
    event_type: str,
    title: str,
    body: str,
    resource_type: str = "",
    resource_id: str = "",
    dedup_prefix: str,
) -> list[Notification]:
    if user_ids is None:
        # Broadcasts honour each member's preferences. Notifications addressed to specific people
        # (conflict stakeholders, @mentions) are always delivered.
        members = db.query(ProjectMember).filter(ProjectMember.project_id == project_id).all()
        users = {u.id: u for u in db.query(User).filter(User.id.in_([m.user_id for m in members])).all()} if members else {}
        target_ids = [m.user_id for m in members if not is_muted(users.get(m.user_id), project_id, event_type)]
    else:
        target_ids = list(dict.fromkeys(user_ids))

    created: list[Notification] = []
    for uid in target_ids:
        n = create_notification(
            db,
            user_id=uid,
            project_id=project_id,
            event_type=event_type,
            title=title,
            body=body,
            resource_type=resource_type,
            resource_id=str(resource_id),
            dedup_key=f"{dedup_prefix}:{uid}",
        )
        if n:
            created.append(n)
    return created
