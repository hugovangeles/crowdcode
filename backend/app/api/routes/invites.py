"""Project invite links and member management (change roles, remove)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles, get_user_org_role
from app.core.database import get_db
from app.models.base import utcnow
from app.models.identity import Organization, OrganizationMember, Project, ProjectMember, User
from app.models.invite import ProjectInvite
from app.services.audit import record_audit

router = APIRouter(tags=["Team & Invites"])

PROJECT_ROLES = ["project_admin", "product_owner", "developer", "observer"]
MAX_EXPIRY_DAYS = 365


# ---------------------------------------------------------------- schemas


class InviteCreateRequest(BaseModel):
    roles: list[str] = Field(default_factory=lambda: ["developer"], min_length=1)
    # None = never expires
    expires_in_days: int | None = Field(default=7, ge=1, le=MAX_EXPIRY_DAYS)
    # None = unlimited
    max_uses: int | None = Field(default=None, ge=1, le=10_000)
    label: str = Field(default="", max_length=120)


class MemberRolesUpdateRequest(BaseModel):
    roles: list[str] = Field(min_length=1)


# ---------------------------------------------------------------- helpers


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _clean_roles(roles: list[str]) -> list[str]:
    invalid = [r for r in roles if r not in PROJECT_ROLES]
    if invalid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown role(s): {', '.join(invalid)}. Allowed: {', '.join(PROJECT_ROLES)}.",
        )
    ordered = [r for r in PROJECT_ROLES if r in roles]
    if not ordered:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pick at least one role.")
    return ordered


def invite_state(inv: ProjectInvite, project: Project | None = None) -> str:
    if inv.revoked_at is not None:
        return "revoked"
    if project is not None and project.deleted_at is not None:
        return "revoked"
    exp = _aware(inv.expires_at)
    if exp is not None and exp <= datetime.now(UTC):
        return "expired"
    if inv.max_uses is not None and inv.use_count >= inv.max_uses:
        return "used_up"
    return "active"


def _invite_out(inv: ProjectInvite) -> dict:
    return {
        "id": str(inv.id),
        "label": inv.label,
        "roles": list(inv.roles or []),
        "token_hint": inv.token_hint,
        "expires_at": _aware(inv.expires_at).isoformat() if inv.expires_at else None,
        "max_uses": inv.max_uses,
        "use_count": inv.use_count,
        "last_used_at": _aware(inv.last_used_at).isoformat() if inv.last_used_at else None,
        "revoked_at": _aware(inv.revoked_at).isoformat() if inv.revoked_at else None,
        "created_at": _aware(inv.created_at).isoformat() if inv.created_at else None,
        "created_by": (
            {"username": inv.created_by.username, "full_name": inv.created_by.full_name} if inv.created_by else None
        ),
        "state": invite_state(inv),
    }


def _admin_count(db: Session, project_id: uuid.UUID, excluding_user: uuid.UUID | None = None) -> int:
    q = db.query(ProjectMember).filter(ProjectMember.project_id == project_id)
    return sum(
        1 for pm in q.all() if "project_admin" in (pm.roles or []) and pm.user_id != excluding_user
    )


def _ensure_org_membership(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> None:
    if not get_user_org_role(db, organization_id, user_id):
        db.add(OrganizationMember(organization_id=organization_id, user_id=user_id, role="developer"))


def _drop_org_membership_if_unused(db: Session, project: Project, user_id: uuid.UUID) -> None:
    """After a removal, take the person out of the workspace too unless they own it or work on another project there."""
    om = (
        db.query(OrganizationMember)
        .filter(OrganizationMember.organization_id == project.organization_id, OrganizationMember.user_id == user_id)
        .first()
    )
    if not om or om.role == "organization_owner":
        return
    other = (
        db.query(ProjectMember)
        .join(Project, Project.id == ProjectMember.project_id)
        .filter(
            Project.organization_id == project.organization_id,
            Project.deleted_at.is_(None),
            ProjectMember.user_id == user_id,
            ProjectMember.project_id != project.id,
        )
        .first()
    )
    if not other:
        db.delete(om)


# ---------------------------------------------------------------- invite links (admin)


@router.get("/projects/{project_id}/invites")
def list_invites(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    invites = (
        db.query(ProjectInvite)
        .filter(ProjectInvite.project_id == project.id)
        .order_by(ProjectInvite.created_at.desc())
        .all()
    )
    return [_invite_out(i) for i in invites]


@router.post("/projects/{project_id}/invites", status_code=status.HTTP_201_CREATED)
def create_invite(
    project_id: uuid.UUID,
    body: InviteCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    roles = _clean_roles(body.roles)
    token = secrets.token_urlsafe(24)
    inv = ProjectInvite(
        project_id=project.id,
        created_by_id=current_user.id,
        token_hash=_hash(token),
        token_hint=token[:6],
        label=body.label.strip(),
        roles=roles,
        expires_at=(utcnow() + timedelta(days=body.expires_in_days)) if body.expires_in_days else None,
        max_uses=body.max_uses,
    )
    db.add(inv)
    db.flush()
    record_audit(
        db,
        action="project.invite_created",
        resource_type="project_invite",
        resource_id=inv.id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"roles": roles, "expires_in_days": body.expires_in_days, "max_uses": body.max_uses},
    )
    db.commit()
    db.refresh(inv)
    # The secret is returned only here; the server keeps just its hash.
    return {**_invite_out(inv), "token": token}


@router.delete("/projects/{project_id}/invites/{invite_id}")
def revoke_invite(
    project_id: uuid.UUID,
    invite_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    inv = (
        db.query(ProjectInvite)
        .filter(ProjectInvite.id == invite_id, ProjectInvite.project_id == project.id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite link not found")
    if inv.revoked_at is None:
        inv.revoked_at = utcnow()
        record_audit(
            db,
            action="project.invite_revoked",
            resource_type="project_invite",
            resource_id=inv.id,
            actor_id=current_user.id,
            organization_id=project.organization_id,
            project_id=project.id,
        )
        db.commit()
        db.refresh(inv)
    return _invite_out(inv)


# ---------------------------------------------------------------- invite links (invitee)


def _find_invite(db: Session, token: str) -> tuple[ProjectInvite, Project]:
    inv = db.query(ProjectInvite).filter(ProjectInvite.token_hash == _hash(token)).first() if token else None
    project = db.query(Project).filter(Project.id == inv.project_id).first() if inv else None
    if not inv or not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="This invite link is not valid. Check that you copied the whole link, or ask for a new one.",
        )
    return inv, project


_STATE_MESSAGES = {
    "revoked": "This invite link has been turned off by a project admin. Ask them for a new one.",
    "expired": "This invite link has expired. Ask a project admin for a new one.",
    "used_up": "This invite link has already been used the maximum number of times. Ask a project admin for a new one.",
}


@router.get("/invites/{token}")
def preview_invite(token: str, db: Session = Depends(get_db)):
    """Public: what the link is for, so the invitee knows what they are joining before signing in."""
    inv, project = _find_invite(db, token)
    org = db.query(Organization).filter(Organization.id == project.organization_id).first()
    state = invite_state(inv, project)
    return {
        "state": state,
        "message": _STATE_MESSAGES.get(state, ""),
        "project": {"name": project.name, "description": project.description} if state == "active" else None,
        "workspace": org.name if org and state == "active" else None,
        "invited_by": inv.created_by.full_name if inv.created_by and state == "active" else None,
        "roles": list(inv.roles or []) if state == "active" else [],
        "expires_at": _aware(inv.expires_at).isoformat() if inv.expires_at else None,
    }


@router.post("/invites/{token}/accept")
def accept_invite(token: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    inv, project = _find_invite(db, token)
    existing = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == current_user.id)
        .first()
    )
    state = invite_state(inv, project)
    if state != "active":
        if existing:  # Already in: a dead link should not stop them from opening the project.
            return {"status": "already_member", "project_id": str(project.id), "project_name": project.name,
                    "roles": list(existing.roles)}
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=_STATE_MESSAGES[state])

    if existing:
        # Already in the project: just open it. Roles are changed on the Team page, not by a link.
        return {"status": "already_member", "project_id": str(project.id), "project_name": project.name,
                "roles": list(existing.roles)}
    roles = list(inv.roles or ["developer"])
    db.add(ProjectMember(project_id=project.id, user_id=current_user.id, roles=roles))
    result = "joined"

    _ensure_org_membership(db, project.organization_id, current_user.id)
    inv.use_count = (inv.use_count or 0) + 1
    inv.last_used_at = utcnow()
    record_audit(
        db,
        action="project.invite_accepted",
        resource_type="project_member",
        resource_id=current_user.id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"invite_id": str(inv.id), "username": current_user.username, "roles": roles, "result": result},
    )
    db.commit()
    return {"status": result, "project_id": str(project.id), "project_name": project.name, "roles": roles}


# ---------------------------------------------------------------- member management


@router.put("/projects/{project_id}/members/{user_id}")
def update_member_roles(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberRolesUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    roles = _clean_roles(body.roles)
    pm = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id)
        .first()
    )
    if not pm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That person is not a member of this project.")
    if "project_admin" in (pm.roles or []) and "project_admin" not in roles and _admin_count(db, project.id, user_id) == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is the project's only admin. Make someone else a project admin first.",
        )
    before = list(pm.roles or [])
    pm.roles = roles
    target = db.query(User).filter(User.id == user_id).first()
    record_audit(
        db,
        action="project.member_roles_changed",
        resource_type="project_member",
        resource_id=user_id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"username": target.username if target else "", "before": before, "after": roles},
    )
    db.commit()
    return {"status": "updated", "user_id": str(user_id), "roles": roles}


@router.delete("/projects/{project_id}/members/{user_id}")
def remove_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    pm = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id)
        .first()
    )
    if not pm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That person is not a member of this project.")
    if "project_admin" in (pm.roles or []) and _admin_count(db, project.id, user_id) == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is the project's only admin and cannot be removed. Make someone else a project admin first.",
        )
    target = db.query(User).filter(User.id == user_id).first()
    db.delete(pm)
    db.flush()
    _drop_org_membership_if_unused(db, project, user_id)
    record_audit(
        db,
        action="project.member_removed",
        resource_type="project_member",
        resource_id=user_id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"username": target.username if target else "", "roles": list(pm.roles or [])},
    )
    db.commit()
    return {"status": "removed", "user_id": str(user_id)}
