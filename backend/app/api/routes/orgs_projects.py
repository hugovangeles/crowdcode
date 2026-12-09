import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles, get_user_org_role
from app.core.database import get_db
from app.git_vcs.service import connect_repository
from app.models.identity import Organization, OrganizationMember, Project, ProjectMember, ProjectSettings, User
from app.models.state import ProjectState, ProjectStateVersion, default_state_doc
from app.schemas.identity import (
    OrgCreateRequest,
    OrgMemberAddRequest,
    OrgOut,
    ProjectCreateRequest,
    ProjectMemberAssignRequest,
    ProjectOut,
    ProjectUpdateRequest,
)
from app.services.audit import record_audit

router = APIRouter(tags=["Organizations & Projects"])

VALID_ROLES = {"organization_owner", "project_admin", "product_owner", "developer", "observer"}


def _slugify(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return s or uuid.uuid4().hex[:8]


@router.get("/organizations", response_model=list[OrgOut])
def list_organizations(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    orgs = (
        db.query(Organization)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .filter(OrganizationMember.user_id == current_user.id, Organization.deleted_at.is_(None))
        .all()
    )
    return orgs


@router.post("/organizations", response_model=OrgOut, status_code=status.HTTP_201_CREATED)
def create_organization(
    body: OrgCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    slug = _slugify(body.slug or body.name)
    if db.query(Organization).filter(Organization.slug == slug).first():
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"
    org = Organization(name=body.name.strip(), slug=slug)
    db.add(org)
    db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=current_user.id, role="organization_owner"))
    record_audit(
        db,
        action="organization.created",
        resource_type="organization",
        resource_id=org.id,
        actor_id=current_user.id,
        organization_id=org.id,
        details={"name": org.name},
    )
    db.commit()
    db.refresh(org)
    return org


@router.get("/organizations/{org_id}")
def get_organization(org_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    role = get_user_org_role(db, org_id, current_user.id)
    if not role:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this organization")
    org = db.query(Organization).filter(Organization.id == org_id, Organization.deleted_at.is_(None)).first()
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    members = (
        db.query(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .filter(OrganizationMember.organization_id == org_id)
        .all()
    )
    return {
        "organization": OrgOut.model_validate(org),
        "your_role": role,
        "members": [
            {
                "id": str(u.id),
                "username": u.username,
                "full_name": u.full_name,
                "email": u.email,
                "avatar_color": u.avatar_color,
                "role": om.role,
            }
            for om, u in members
        ],
    }


@router.post("/organizations/{org_id}/members")
def add_organization_member(
    org_id: uuid.UUID,
    body: OrgMemberAddRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    caller_role = get_user_org_role(db, org_id, current_user.id)
    if caller_role not in {"organization_owner", "project_admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only owners/admins can invite members")
    if body.role not in VALID_ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid role: {body.role}")

    ident = body.email_or_username.strip().lower()
    target = db.query(User).filter(or_(User.email == ident, User.username == ident)).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    existing = (
        db.query(OrganizationMember)
        .filter(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == target.id)
        .first()
    )
    if existing:
        existing.role = body.role
    else:
        db.add(OrganizationMember(organization_id=org_id, user_id=target.id, role=body.role))

    record_audit(
        db,
        action="organization.member_added",
        resource_type="organization",
        resource_id=org_id,
        actor_id=current_user.id,
        organization_id=org_id,
        details={"target_user_id": str(target.id), "role": body.role},
    )
    db.commit()
    return {"status": "added", "user_id": str(target.id), "role": body.role}


@router.get("/projects")
def list_projects(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    org_ids = [
        om.organization_id
        for om in db.query(OrganizationMember).filter(OrganizationMember.user_id == current_user.id).all()
    ]
    projects = (
        db.query(Project)
        .filter(Project.organization_id.in_(org_ids), Project.deleted_at.is_(None))
        .order_by(Project.created_at.desc())
        .all()
    )
    result = []
    for p in projects:
        pm = (
            db.query(ProjectMember)
            .filter(ProjectMember.project_id == p.id, ProjectMember.user_id == current_user.id)
            .first()
        )
        org_role = get_user_org_role(db, p.organization_id, current_user.id)
        if pm or org_role == "organization_owner":
            roles = list(pm.roles) if pm else [org_role]
            result.append({**ProjectOut.model_validate(p).model_dump(), "your_roles": roles})
    return result


def _default_workspace_id(db: Session, user: User) -> uuid.UUID | None:
    """The user's own workspace: the oldest organization they own, else the oldest they belong to."""
    memberships = (
        db.query(OrganizationMember)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .filter(OrganizationMember.user_id == user.id, Organization.deleted_at.is_(None))
        .order_by(Organization.created_at)
        .all()
    )
    owned = [m for m in memberships if m.role == "organization_owner"]
    pick = (owned or memberships or [None])[0]
    return pick.organization_id if pick else None


@router.post("/projects", status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body.organization_id is None:
        body.organization_id = _default_workspace_id(db, current_user)
        if body.organization_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You are not a member of any workspace")
    org_role = get_user_org_role(db, body.organization_id, current_user.id)
    if org_role not in {"organization_owner", "project_admin", "product_owner", "developer"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized in this organization")

    slug = _slugify(body.name)
    if (
        db.query(Project)
        .filter(Project.organization_id == body.organization_id, Project.slug == slug)
        .first()
    ):
        slug = f"{slug}-{uuid.uuid4().hex[:4]}"

    project = Project(
        organization_id=body.organization_id,
        name=body.name.strip(),
        slug=slug,
        description=body.description.strip(),
        canonical_branch=body.canonical_branch,
    )
    db.add(project)
    db.flush()

    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=current_user.id,
            roles=["project_admin", "product_owner", "developer"],
        )
    )
    settings = ProjectSettings(project_id=project.id)
    db.add(settings)

    initial_doc = default_state_doc()
    p_state = ProjectState(
        project_id=project.id,
        current_version=1,
        proposed_state=initial_doc,
        approved_target_state=initial_doc,
        implemented_state=initial_doc,
        validated_state=initial_doc,
    )
    db.add(p_state)
    db.flush()
    db.add(
        ProjectStateVersion(
            project_state_id=p_state.id,
            project_id=project.id,
            version=1,
            state_layer="validated",
            snapshot=initial_doc,
            diff_summary="Initial canonical project state initialized",
            change_reason="Project creation",
            created_by_id=current_user.id,
        )
    )

    repo = None
    if body.repository is not None:
        r = body.repository
        try:
            repo = connect_repository(
                db,
                project_id=project.id,
                project_slug=project.slug,
                project_name=project.name,
                provider=r.provider,
                repo_name=r.repo_name,
                remote_url=r.remote_url,
                default_branch=r.default_branch,
                access_token=r.access_token,
                webhook_secret=r.webhook_secret,
                local_path=r.local_path,
                clone_path=r.clone_path,
                create_repo=r.create_repo,
            )
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Repository: {exc}") from exc
        project.canonical_branch = repo.default_branch

    record_audit(
        db,
        action="project.created",
        resource_type="project",
        resource_id=project.id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"name": project.name},
    )
    if repo is not None:
        record_audit(
            db,
            action="repository.connected",
            resource_type="repository",
            resource_id=repo.id,
            actor_id=current_user.id,
            project_id=project.id,
            details={"provider": repo.provider, "repo_name": repo.repo_name},
        )
    db.commit()
    db.refresh(project)
    return ProjectOut.model_validate(project)


@router.get("/projects/{project_id}")
def get_project(project_id: uuid.UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project, roles = get_project_with_roles(db, project_id, current_user)
    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == project.id).first()
    members = (
        db.query(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .filter(ProjectMember.project_id == project.id)
        .all()
    )
    return {
        "project": ProjectOut.model_validate(project),
        "your_roles": roles,
        "settings": {
            "execution_mode": settings.execution_mode if settings else "strict_sequential",
            "queue_scheduling": settings.queue_scheduling if settings else "priority",
            "approval_policy": settings.approval_policy if settings else {},
            "auto_analyze": settings.auto_analyze if settings else True,
            "require_ai_review_gate": settings.require_ai_review_gate if settings else False,
            "auto_merge": settings.auto_merge if settings else True,
            "preferred_llm_provider": settings.preferred_llm_provider if settings else "local_dev",
            "preferred_coding_agent": settings.preferred_coding_agent if settings else "local_workspace_agent",
            "conflict_sensitivity": settings.conflict_sensitivity if settings else "balanced",
            "ai_budget_per_intent_ntd": settings.ai_budget_per_intent_ntd if settings else 100.0,
            "usd_to_ntd_rate": settings.usd_to_ntd_rate if settings else 32.0,
            "project_rule": settings.project_rule if settings else "",
            "project_rule_synced_sha": settings.project_rule_synced_sha if settings else "",
            "agent_overrides": settings.agent_overrides if settings else {},
        },
        "members": [
            {
                "id": str(u.id),
                "username": u.username,
                "full_name": u.full_name,
                "email": u.email,
                "avatar_color": u.avatar_color,
                "roles": pm.roles,
            }
            for pm, u in members
        ],
    }


@router.patch("/projects/{project_id}")
def update_project(
    project_id: uuid.UUID,
    body: ProjectUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    settings = db.query(ProjectSettings).filter(ProjectSettings.project_id == project.id).first()

    if body.name is not None:
        project.name = body.name.strip()
    if body.description is not None:
        project.description = body.description.strip()
    if body.status is not None:
        project.status = body.status
    project.version += 1

    if settings:
        for field in (
            "execution_mode",
            "queue_scheduling",
            "approval_policy",
            "auto_analyze",
            "require_ai_review_gate",
            "auto_merge",
            "preferred_llm_provider",
            "preferred_coding_agent",
            "conflict_sensitivity",
            "ai_budget_per_intent_ntd",
            "usd_to_ntd_rate",
            "project_rule",
        ):
            val = getattr(body, field)
            if val is not None:
                setattr(settings, field, val)

    record_audit(
        db,
        action="project.updated",
        resource_type="project",
        resource_id=project.id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={k: (v if k != "project_rule" else f"<{len(v)} chars>") for k, v in body.model_dump(exclude_none=True).items()},
    )
    db.commit()
    return {"status": "updated", "project": ProjectOut.model_validate(project)}


@router.post("/projects/{project_id}/members")
def assign_project_member(
    project_id: uuid.UUID,
    body: ProjectMemberAssignRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user, required_roles={"project_admin"})
    invalid = [r for r in body.roles if r not in VALID_ROLES]
    if invalid:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid roles: {invalid}")

    ident = body.email_or_username.strip().lower()
    target = db.query(User).filter(or_(User.email == ident, User.username == ident)).first()
    if not target:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No CrowdCode account matches \"{body.email_or_username.strip()}\". "
                "They need to create an account first, or you can send them an invite link instead."
            ),
        )

    # Ensure organization membership exists
    if not get_user_org_role(db, project.organization_id, target.id):
        db.add(OrganizationMember(organization_id=project.organization_id, user_id=target.id, role="developer"))

    pm = (
        db.query(ProjectMember)
        .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == target.id)
        .first()
    )
    if pm:
        new_roles = list(dict.fromkeys(body.roles))
        if "project_admin" in (pm.roles or []) and "project_admin" not in new_roles:
            other_admins = (
                db.query(ProjectMember)
                .filter(ProjectMember.project_id == project.id, ProjectMember.user_id != target.id)
                .all()
            )
            if not any("project_admin" in (o.roles or []) for o in other_admins):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This is the project's only admin. Make someone else a project admin first.",
                )
        pm.roles = new_roles
    else:
        pm = ProjectMember(project_id=project.id, user_id=target.id, roles=list(dict.fromkeys(body.roles)))
        db.add(pm)

    record_audit(
        db,
        action="project.member_assigned",
        resource_type="project_member",
        resource_id=target.id,
        actor_id=current_user.id,
        organization_id=project.organization_id,
        project_id=project.id,
        details={"username": target.username, "roles": body.roles},
    )
    db.commit()
    return {"status": "assigned", "user_id": str(target.id), "roles": body.roles}
