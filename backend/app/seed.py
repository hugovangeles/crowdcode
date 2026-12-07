"""Idempotent seed script for CrowdCode demo organization, users (Ben, Jimmy, Bear), and ML Inference Platform."""
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.git_vcs.service import ensure_project_repository
from app.models.identity import Organization, OrganizationMember, Project, ProjectMember, ProjectSettings, User
from app.models.state import ProjectState, ProjectStateVersion, default_state_doc

DEMO_PASSWORD = "crowdcode-demo-password"


def seed_demo_data(db: Session) -> dict:
    org = db.query(Organization).filter(Organization.slug == "crowdcode-labs").first()
    if not org:
        org = Organization(name="CrowdCode Labs", slug="crowdcode-labs", billing_tier="enterprise")
        db.add(org)
        db.flush()

    users_spec = [
        ("ben", "ben@crowdcode.dev", "Ben Chen", "#2563eb", "organization_owner", ["project_admin", "product_owner", "developer"]),
        ("jimmy", "jimmy@crowdcode.dev", "Jimmy Lin", "#0d9488", "developer", ["developer"]),
        ("bear", "bear@crowdcode.dev", "Bear Wang", "#d97706", "developer", ["product_owner", "developer"]),
        ("observer", "observer@crowdcode.dev", "Olivia Guest", "#64748b", "observer", ["observer"]),
    ]
    users: dict[str, User] = {}
    for uname, email, full_name, color, org_role, _ in users_spec:
        u = db.query(User).filter(User.username == uname).first()
        if not u:
            u = User(
                username=uname,
                email=email,
                full_name=full_name,
                password_hash=hash_password(DEMO_PASSWORD),
                avatar_color=color,
            )
            db.add(u)
            db.flush()
        users[uname] = u
        om = (
            db.query(OrganizationMember)
            .filter(OrganizationMember.organization_id == org.id, OrganizationMember.user_id == u.id)
            .first()
        )
        if not om:
            db.add(OrganizationMember(organization_id=org.id, user_id=u.id, role=org_role))

    project = (
        db.query(Project)
        .filter(Project.organization_id == org.id, Project.slug == "ml-inference-platform")
        .first()
    )
    if not project:
        project = Project(
            organization_id=org.id,
            name="ML Inference Platform",
            slug="ml-inference-platform",
            description="High-throughput machine learning prediction API and durable result persistence pipeline.",
            canonical_branch="main",
        )
        db.add(project)
        db.flush()
        db.add(
            ProjectSettings(
                project_id=project.id,
                execution_mode="strict_sequential",
                queue_scheduling="priority",
                approval_policy={
                    "mode": "stakeholder_and_role",
                    "required_roles": ["product_owner"],
                    "require_all_conflict_stakeholders": True,
                    "min_approvals": 2,
                    "security_extra_role": "project_admin",
                },
            )
        )
        doc = default_state_doc()
        doc["architecture"]["overview"] = "Python prediction API (`src/prediction_api.py`) with baseline in-memory persistence."
        doc["technical"]["api_contracts"] = ["POST /predict"]
        ps = ProjectState(
            project_id=project.id,
            current_version=1,
            proposed_state=doc,
            approved_target_state=doc,
            implemented_state=doc,
            validated_state=doc,
        )
        db.add(ps)
        db.flush()
        db.add(
            ProjectStateVersion(
                project_state_id=ps.id,
                project_id=project.id,
                version=1,
                state_layer="validated",
                snapshot=doc,
                diff_summary="Baseline ML Inference Platform state initialized",
                change_reason="Initial seed",
                created_by_id=users["ben"].id,
            )
        )

    for uname, _, _, _, _, proj_roles in users_spec:
        u = users[uname]
        pm = (
            db.query(ProjectMember)
            .filter(ProjectMember.project_id == project.id, ProjectMember.user_id == u.id)
            .first()
        )
        if not pm:
            db.add(ProjectMember(project_id=project.id, user_id=u.id, roles=proj_roles))

    ensure_project_repository(
        db,
        project_id=project.id,
        project_slug=project.slug,
        project_name=project.name,
        default_branch=project.canonical_branch,
    )
    db.commit()
    return {"organization_id": str(org.id), "project_id": str(project.id), "users": list(users.keys())}


if __name__ == "__main__":
    session = SessionLocal()
    try:
        info = seed_demo_data(session)
        print("Seeded CrowdCode demo:", info)
    finally:
        session.close()
