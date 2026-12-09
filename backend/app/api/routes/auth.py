import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import enforce_rate_limit, get_current_user
from app.core.database import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.models.identity import Organization, OrganizationMember, ProjectMember, User
from app.schemas.identity import AuthTokenResponse, LoginRequest, RegisterRequest, UserOut
from app.services.audit import record_audit

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or f"org-{uuid.uuid4().hex[:6]}"


@router.post("/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    _: None = Depends(enforce_rate_limit),
):
    if db.query(User).filter(User.email == body.email.lower()).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This email is already registered. Sign in instead, or use a different email.",
        )
    if db.query(User).filter(User.username == body.username.lower()).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This username is already taken. Choose a different username.",
        )

    palette = ["#2563eb", "#0d9488", "#d97706", "#7c3aed", "#dc2626", "#059669"]
    user = User(
        email=body.email.lower(),
        username=body.username.lower(),
        full_name=body.full_name.strip(),
        password_hash=hash_password(body.password),
        avatar_color=palette[hash(body.username) % len(palette)],
    )
    db.add(user)
    db.flush()

    # Create a default personal workspace organization for smooth onboarding
    org = Organization(
        name=f"{user.full_name}'s Workspace",
        slug=_slugify(f"{user.username}-{uuid.uuid4().hex[:4]}"),
    )
    db.add(org)
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="organization_owner"))
    record_audit(
        db,
        action="user.registered",
        resource_type="user",
        resource_id=user.id,
        actor_id=user.id,
        organization_id=org.id,
        ip_address=request.client.host if request.client else "",
    )
    db.commit()
    db.refresh(user)

    token = create_access_token(str(user.id), {"username": user.username})
    return AuthTokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post("/login", response_model=AuthTokenResponse)
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    _: None = Depends(enforce_rate_limit),
):
    ident = body.username_or_email.strip().lower()
    user = db.query(User).filter(or_(User.email == ident, User.username == ident)).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    record_audit(
        db,
        action="user.logged_in",
        resource_type="user",
        resource_id=user.id,
        actor_id=user.id,
        ip_address=request.client.host if request.client else "",
    )
    db.commit()
    token = create_access_token(str(user.id), {"username": user.username})
    return AuthTokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post("/logout")
def logout(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    record_audit(
        db,
        action="user.logged_out",
        resource_type="user",
        resource_id=current_user.id,
        actor_id=current_user.id,
        ip_address=request.client.host if request.client else "",
    )
    db.commit()
    return {"status": "logged_out"}


@router.get("/me")
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    org_memberships = (
        db.query(OrganizationMember, Organization)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .filter(OrganizationMember.user_id == current_user.id, Organization.deleted_at.is_(None))
        .all()
    )
    project_memberships = db.query(ProjectMember).filter(ProjectMember.user_id == current_user.id).all()
    return {
        "user": UserOut.model_validate(current_user),
        "organizations": [
            {"id": str(org.id), "name": org.name, "slug": org.slug, "role": om.role}
            for om, org in org_memberships
        ],
        "project_roles": {str(pm.project_id): pm.roles for pm in project_memberships},
    }
