import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_project_with_roles
from app.core.database import get_db
from app.git_vcs.service import (
    browse_local_folders,
    connect_repository,
    describe_new_repo_target,
    ensure_project_repository,
    inspect_local_repository,
    list_repo_branches,
    list_repo_commits,
    list_repo_files,
    read_repo_file,
)
from app.models.execution import CodeChange, PullRequest, ValidationResult, ValidationRun
from app.models.identity import User
from app.models.repository import RepositoryConnection
from app.schemas.identity import LocalBrowseRequest, LocalRepoInspectRequest, RepoConnectRequest
from app.services.audit import record_audit
from app.services.execution_engine import approve_pull_request, merge_pull_request

router = APIRouter(tags=["Git & Pull Requests"])


def _repo_out(db: Session, repo) -> dict:
    conn = db.query(RepositoryConnection).filter(RepositoryConnection.repository_id == repo.id).first()
    return {
        "id": str(repo.id),
        "provider": repo.provider,
        "repo_name": repo.repo_name,
        "remote_url": repo.remote_url,
        "local_path": repo.local_path,
        "default_branch": repo.default_branch,
        "protected_branches": repo.protected_branches,
        "is_connected": repo.is_connected,
        "connection_status": conn.status if conn else ("managed" if repo.provider == "local_git" else "unknown"),
        "has_token": bool(conn and conn.access_token_encrypted),
        "last_synced_at": repo.last_synced_at.isoformat() if repo.last_synced_at else None,
    }


@router.post("/repositories/inspect-local")
def inspect_local_repo(body: LocalRepoInspectRequest, current_user: User = Depends(get_current_user)):
    """Validate a folder on the backend machine before it is used as a project repository."""
    try:
        return {"ok": True, **inspect_local_repository(body.local_path)}
    except ValueError as exc:
        result: dict = {"ok": False, "error": str(exc)}
    # Not usable as is: say whether a new repository could be created there instead.
    try:
        result["new_repo"] = describe_new_repo_target(body.local_path)
    except ValueError:
        result["new_repo"] = None
    return result


@router.post("/local-folders/browse")
def browse_local(body: LocalBrowseRequest, current_user: User = Depends(get_current_user)):
    """Folder picker for the machine running the backend (and the agent). Dev servers only."""
    try:
        return browse_local_folders(body.path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/projects/{project_id}/repository/connect")
def connect_project_repo(
    project_id: uuid.UUID,
    body: RepoConnectRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(
        db,
        project_id,
        current_user,
        required_roles={"project_admin"},
    )
    try:
        repo = connect_repository(
            db,
            project_id=project.id,
            project_slug=project.slug,
            project_name=project.name,
            provider=body.provider,
            repo_name=body.repo_name,
            remote_url=body.remote_url,
            default_branch=body.default_branch,
            access_token=body.access_token,
            webhook_secret=body.webhook_secret,
            local_path=body.local_path,
            clone_path=body.clone_path,
            create_repo=body.create_repo,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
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
    return _repo_out(db, repo)


@router.get("/projects/{project_id}/repository")
def get_project_repo(
    project_id: uuid.UUID,
    file_path: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project, _ = get_project_with_roles(db, project_id, current_user)
    repo = ensure_project_repository(
        db,
        project_id=project.id,
        project_slug=project.slug,
        project_name=project.name,
        default_branch=project.canonical_branch,
    )
    db.commit()
    content = None
    if file_path:
        try:
            content = read_repo_file(repo, file_path)
        except (FileNotFoundError, PermissionError) as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    return {
        "repository": _repo_out(db, repo),
        "branches": list_repo_branches(repo),
        "files": list_repo_files(repo),
        "commits": list_repo_commits(repo, limit=25),
        "selected_file": {"path": file_path, "content": content} if file_path else None,
    }


@router.get("/projects/{project_id}/pull-requests")
def list_pull_requests(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    get_project_with_roles(db, project_id, current_user)
    prs = (
        db.query(PullRequest)
        .filter(PullRequest.project_id == project_id)
        .order_by(PullRequest.pr_number.desc())
        .all()
    )
    out = []
    for pr in prs:
        changes = db.query(CodeChange).filter(CodeChange.task_id == pr.task_id).all()
        val_run = (
            db.query(ValidationRun)
            .filter(ValidationRun.task_id == pr.task_id)
            .order_by(ValidationRun.started_at.desc())
            .first()
        )
        val_results = (
            db.query(ValidationResult).filter(ValidationResult.validation_run_id == val_run.id).all()
            if val_run
            else []
        )
        out.append(
            {
                "id": str(pr.id),
                "task_id": str(pr.task_id),
                "pr_number": pr.pr_number,
                "title": pr.title,
                "description": pr.description,
                "source_branch": pr.source_branch,
                "target_branch": pr.target_branch,
                "status": pr.status,
                "merge_gate_status": pr.merge_gate_status,
                "github_pr_url": pr.github_pr_url,
                "commit_sha": pr.commit_sha,
                "ai_review_summary": pr.ai_review_summary,
                "ai_review_comments": pr.ai_review_comments,
                "human_approved_by": pr.human_approved_by,
                "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
                "created_at": pr.created_at.isoformat(),
                "code_changes": [
                    {
                        "file_path": c.file_path,
                        "change_type": c.change_type,
                        "diff_text": c.diff_text,
                        "lines_added": c.lines_added,
                        "lines_removed": c.lines_removed,
                    }
                    for c in changes
                ],
                "validation": {
                    "status": val_run.status,
                    "passed_checks": val_run.passed_checks,
                    "failed_checks": val_run.failed_checks,
                    "total_checks": val_run.total_checks,
                    "results": [
                        {
                            "check_type": r.check_type,
                            "check_name": r.check_name,
                            "status": r.status,
                            "output": r.output,
                        }
                        for r in val_results
                    ],
                }
                if val_run
                else None,
            }
        )
    return out


@router.post("/pull-requests/{pr_id}/approve")
def approve_pr(
    pr_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pr = db.query(PullRequest).filter(PullRequest.id == pr_id).first()
    if not pr:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pull Request not found")
    get_project_with_roles(
        db,
        pr.project_id,
        current_user,
        required_roles={"project_admin", "product_owner", "developer"},
    )
    approve_pull_request(db, pr=pr, user=current_user)
    db.commit()
    return {"status": pr.status, "human_approved_by": pr.human_approved_by}


@router.post("/pull-requests/{pr_id}/merge")
def merge_pr(
    pr_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pr = db.query(PullRequest).filter(PullRequest.id == pr_id).first()
    if not pr:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pull Request not found")
    get_project_with_roles(
        db,
        pr.project_id,
        current_user,
        required_roles={"project_admin", "product_owner"},
    )
    try:
        res = merge_pull_request(db, pr=pr, user=current_user)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    db.commit()
    return res
