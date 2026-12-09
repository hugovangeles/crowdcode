import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.core.security import decode_access_token
from app.models.identity import OrganizationMember, Project, ProjectMember, User

bearer_scheme = HTTPBearer(auto_error=False)

ROLE_HIERARCHY = {
    "organization_owner": 5,
    "project_admin": 4,
    "product_owner": 3,
    "developer": 2,
    "observer": 1,
}


def enforce_rate_limit(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    if not rate_limiter.allow(client):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded")


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    payload = decode_access_token(credentials.credentials)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid subject in token")
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return user


def get_user_org_role(db: Session, organization_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    m = (
        db.query(OrganizationMember)
        .filter(OrganizationMember.organization_id == organization_id, OrganizationMember.user_id == user_id)
        .first()
    )
    return m.role if m else None


def get_project_with_roles(
    db: Session,
    project_id: uuid.UUID,
    user: User,
    required_roles: set[str] | None = None,
) -> tuple[Project, list[str]]:
    project = db.query(Project).filter(Project.id == project_id, Project.deleted_at.is_(None)).first()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    org_role = get_user_org_role(db, project.organization_id, user.id)
    pm = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id)
        .first()
    )
    roles: list[str] = list(pm.roles) if pm else []
    # Only the workspace owner sees every project in it; everyone else needs a project membership,
    # so removing someone from a project really cuts their access.
    if org_role == "organization_owner" and "organization_owner" not in roles:
        roles.append("organization_owner")

    if not roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this project")

    if required_roles and "organization_owner" not in roles and not any(r in required_roles for r in roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Requires one of roles: {sorted(required_roles)}",
        )
    return project, roles
