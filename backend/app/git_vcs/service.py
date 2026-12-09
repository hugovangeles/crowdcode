"""Git integration: managed repositories, isolated worktrees, merge gate, remotes and GitHub.

Single Writer Policy: these functions are only called by the backend execution service.
Every task works in its own git worktree, so the managed repository's checkout of the
protected branch is never used as a scratch area.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import logger
from app.core.security import decrypt_secret, encrypt_secret
from app.models.repository import Repository, RepositoryConnection

AGENT_NAME = "CrowdCode Central Agent"
AGENT_EMAIL = "agent@crowdcode.local"

# One merge at a time per repository: the serialized integration queue for this process.
_merge_locks: dict[str, threading.Lock] = {}
_merge_locks_guard = threading.Lock()


class GitOperationError(RuntimeError):
    pass


def merge_lock(repo_path: str) -> threading.Lock:
    with _merge_locks_guard:
        return _merge_locks.setdefault(str(Path(repo_path).resolve()), threading.Lock())


def _askpass_script() -> Path:
    path = Path(get_settings().worktrees_dir).parent / ".crowdcode-askpass.sh"
    if not path.exists():
        path.write_text('#!/bin/sh\nprintf "%s" "$CROWDCODE_GIT_TOKEN"\n', encoding="utf-8")
        path.chmod(stat.S_IRWXU)
    return path


def _git_env(token: str = "") -> dict[str, str]:
    """Minimal environment: no inherited secrets, no interactive prompts."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": AGENT_NAME,
        "GIT_AUTHOR_EMAIL": AGENT_EMAIL,
        "GIT_COMMITTER_NAME": AGENT_NAME,
        "GIT_COMMITTER_EMAIL": AGENT_EMAIL,
    }
    if token:
        env["GIT_ASKPASS"] = str(_askpass_script())
        env["CROWDCODE_GIT_TOKEN"] = token
    return env


def _run_git(cwd: Path, args: list[str], timeout: int = 60, token: str = "") -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
        env=_git_env(token),
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip()
        if token:
            msg = msg.replace(token, "***")
        raise GitOperationError(f"git {' '.join(args[:3])} failed: {msg[:600]}")
    return proc.stdout.strip()


def _safe_join(root: Path, rel_path: str) -> Path:
    resolved_root = root.resolve()
    target = (resolved_root / rel_path).resolve()
    if resolved_root != target and resolved_root not in target.parents:
        raise PermissionError(f"Path traversal blocked: {rel_path}")
    if ".git" in target.relative_to(resolved_root).parts:
        raise PermissionError("Access to .git internals is blocked")
    return target


# ---------------------------------------------------------------------------
# Remote URLs and credentials
# ---------------------------------------------------------------------------


def validate_remote_url(remote_url: str) -> str:
    """Allow https and ssh remotes; local paths only when explicitly enabled (dev/test)."""
    url = remote_url.strip()
    if not url:
        return ""
    if url.startswith("https://"):
        parsed = urlparse(url)
        if parsed.username or parsed.password:
            raise ValueError("Do not embed credentials in the remote URL; provide an access token instead")
        return url
    if re.match(r"^(ssh://|git@)[\w.\-@:/~]+$", url):
        return url
    if get_settings().allow_local_git_remotes and (url.startswith("/") or url.startswith("file://")):
        return url
    raise ValueError("Unsupported remote URL: use https:// or ssh (local paths are disabled)")


def _https_with_user(url: str) -> str:
    """Add the x-access-token username so GIT_ASKPASS supplies the token as the password."""
    if url.startswith("https://") and "@" not in url.split("/", 3)[2]:
        return url.replace("https://", "https://x-access-token@", 1)
    return url


def repo_token(db: Session, repo: Repository) -> str:
    conn = db.query(RepositoryConnection).filter(RepositoryConnection.repository_id == repo.id).first()
    if conn and conn.access_token_encrypted:
        return decrypt_secret(conn.access_token_encrypted) or ""
    if repo.provider == "github":
        return get_settings().github_token
    return ""


def has_remote(repo: Repository) -> bool:
    return bool(repo.remote_url) and (Path(repo.local_path) / ".git").exists() and _origin_url(Path(repo.local_path)) != ""


def _origin_url(repo_path: Path) -> str:
    try:
        return _run_git(repo_path, ["config", "--get", "remote.origin.url"])
    except GitOperationError:
        return ""


# ---------------------------------------------------------------------------
# Managed repository lifecycle
# ---------------------------------------------------------------------------


def _seed_starter_repo(repo_dir: Path, project_name: str) -> None:
    """Create a real, runnable Python codebase inside a new managed repository."""
    (repo_dir / "src").mkdir(parents=True, exist_ok=True)
    (repo_dir / "tests").mkdir(parents=True, exist_ok=True)
    (repo_dir / "README.md").write_text(
        f"# {project_name}\n\nManaged by the CrowdCode Central Agent. Changes enter `main` only through the merge gate.\n",
        encoding="utf-8",
    )
    (repo_dir / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n.wal/\n", encoding="utf-8")
    (repo_dir / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "src" / "prediction_api.py").write_text(
        '''"""Baseline ML prediction service."""
from dataclasses import dataclass
from typing import Any


@dataclass
class PredictionResponse:
    prediction_id: str
    label: str
    confidence: float
    persisted: bool


class InMemoryStore:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}

    def save(self, record_id: str, payload: dict[str, Any]) -> None:
        self.records[record_id] = payload


store = InMemoryStore()


def predict(features: list[float], request_id: str) -> PredictionResponse:
    score = round(sum(features) / max(1, len(features)), 4)
    label = "positive" if score >= 0.5 else "negative"
    store.save(request_id, {"label": label, "confidence": score})
    return PredictionResponse(
        prediction_id=request_id,
        label=label,
        confidence=score,
        persisted=True,
    )
''',
        encoding="utf-8",
    )
    (repo_dir / "tests" / "test_prediction_api.py").write_text(
        '''import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.prediction_api import predict, store


def test_baseline_prediction():
    res = predict([0.8, 0.9], "req-baseline-1")
    assert res.label == "positive"
    assert "req-baseline-1" in store.records
''',
        encoding="utf-8",
    )


def _init_local_repo(repo_path: Path, project_name: str, default_branch: str) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    _run_git(repo_path, ["init"])
    _seed_starter_repo(repo_path, project_name)
    _run_git(repo_path, ["add", "."])
    _run_git(repo_path, ["commit", "-m", "chore: initialize CrowdCode managed repository"])
    current = _run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"])
    if current != default_branch:
        _run_git(repo_path, ["branch", "-M", default_branch])


def ensure_project_repository(
    db: Session,
    *,
    project_id: uuid.UUID,
    project_slug: str,
    project_name: str,
    default_branch: str = "main",
) -> Repository:
    repo = db.query(Repository).filter(Repository.project_id == project_id).first()
    settings = get_settings()
    repo_dir = Path(settings.managed_repos_dir) / f"{project_slug}-{str(project_id)[:8]}"

    if not repo:
        repo = Repository(
            project_id=project_id,
            provider="local_git",
            repo_name=f"crowdcode/{project_slug}",
            remote_url="",
            local_path=str(repo_dir),
            default_branch=default_branch,
            protected_branches=[default_branch],
            is_connected=True,
            last_synced_at=datetime.now(UTC),
        )
        db.add(repo)
        db.flush()
    elif not repo.local_path:
        repo.local_path = str(repo_dir)

    repo_path = Path(repo.local_path)
    if not (repo_path / ".git").exists():
        if repo.provider == "local_path":
            # The user's own folder moved or was deleted: never plant a starter repo in its place.
            logger.warning("Local repository folder is missing: %s", repo_path)
            repo.is_connected = False
            return repo
        _init_local_repo(repo_path, project_name, repo.default_branch or default_branch)
    return repo


def connect_repository(
    db: Session,
    *,
    project_id: uuid.UUID,
    project_slug: str,
    project_name: str,
    provider: str,
    repo_name: str,
    remote_url: str = "",
    default_branch: str = "main",
    access_token: str = "",
    webhook_secret: str = "",
    local_path: str = "",
    clone_path: str = "",
    create_repo: bool = False,
) -> Repository:
    """Connect the project's repository. `default_branch` may be "" to use the repository's own default.

    `clone_path` (dev servers only) picks where on this machine a remote is cloned; by default it goes
    under the managed repos folder. Either way the agent works on a checkout on the backend machine.
    """
    if provider == "local_path":
        if create_repo:
            local_path = str(create_local_repository(local_path, default_branch, project_name))
        return _connect_existing_local_folder(
            db,
            project_id=project_id,
            repo_name=repo_name,
            local_path=local_path,
            default_branch=default_branch,
        )
    if provider == "github":
        repo_name, parsed_url = parse_github_reference(repo_name)
        remote_url = remote_url or parsed_url
    remote_url = validate_remote_url(remote_url)
    if provider == "git" and not repo_name.strip():
        repo_name = "/".join(re.split(r"[/:]", re.sub(r"\.git$", "", remote_url.rstrip("/")))[-2:])
    if provider == "local_git" and not repo_name.strip():
        repo_name = f"crowdcode/{project_slug}"
    target_dir = _validate_clone_path(clone_path) if clone_path.strip() else None
    if provider == "github" and access_token:
        verify_github_write_access(access_token, repo_name)
    repo = ensure_project_repository(
        db,
        project_id=project_id,
        project_slug=project_slug,
        project_name=project_name,
        default_branch=default_branch or "main",
    )
    conn = db.query(RepositoryConnection).filter(RepositoryConnection.repository_id == repo.id).first()
    if not conn:
        conn = RepositoryConnection(repository_id=repo.id, auth_type="pat")
        db.add(conn)
    if access_token:
        conn.access_token_encrypted = encrypt_secret(access_token)
    if webhook_secret:
        conn.webhook_secret_encrypted = encrypt_secret(webhook_secret)

    repo.provider = provider
    repo.repo_name = repo_name
    if provider == "github" and not remote_url:
        remote_url = f"https://github.com/{repo_name}.git"

    if remote_url and remote_url != repo.remote_url:
        token = access_token or repo_token(db, repo)
        clone_dir = target_dir or (
            Path(get_settings().managed_repos_dir) / f"{project_slug}-{str(project_id)[:8]}-remote-{uuid.uuid4().hex[:6]}"
        )
        clone_dir.parent.mkdir(parents=True, exist_ok=True)
        fetch_url = _https_with_user(remote_url) if token else remote_url
        try:
            _run_git(clone_dir.parent, ["clone", fetch_url, str(clone_dir)], timeout=300, token=token)
        except GitOperationError as exc:
            shutil.rmtree(clone_dir, ignore_errors=True)
            conn.status = "error"
            raise ValueError(f"Could not clone remote repository: {exc}") from exc
        try:
            default_branch = _checkout_cloned_branch(clone_dir, default_branch, project_name, token)
        except (GitOperationError, ValueError) as exc:
            shutil.rmtree(clone_dir, ignore_errors=True)
            conn.status = "error"
            raise ValueError(str(exc)) from exc
        repo.remote_url = remote_url
        repo.local_path = str(clone_dir)

    default_branch = default_branch or repo.default_branch or "main"
    repo.default_branch = default_branch
    repo.protected_branches = [default_branch]

    repo.last_synced_at = datetime.now(UTC)
    if provider == "local_git" or (remote_url and (access_token or repo_token(db, repo) or not remote_url.startswith("https://"))):
        conn.status = "connected"
    else:
        conn.status = "configured_no_token"
    repo.is_connected = conn.status == "connected"
    db.flush()
    return repo


def verify_github_write_access(token: str, repo_name: str) -> None:
    """Ask GitHub whether this token can push to owner/name; raise ValueError with the reason if not."""
    try:
        resp = _github(token, "GET", f"/repos/{repo_name}")
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not reach GitHub to verify the token: {exc}") from exc
    if resp.status_code == 401:
        raise ValueError("GitHub rejected the access token (401). Check that it is valid and not expired.")
    if resp.status_code == 404:
        raise ValueError(
            f"GitHub repository '{repo_name}' was not found, or the token has no access to it."
        )
    if resp.status_code >= 400:
        raise ValueError(f"GitHub returned HTTP {resp.status_code} while verifying the repository.")
    perms = (resp.json() or {}).get("permissions") or {}
    if perms and not perms.get("push"):
        raise ValueError(
            "The token can read this repository but cannot push to it. "
            "Give it Contents: Read and write (fine-grained) or the repo scope (classic)."
        )


_GITHUB_REF = re.compile(
    r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)?"
    r"(?P<owner>[A-Za-z0-9_.\-]+)/(?P<name>[A-Za-z0-9_.\-]+?)(?:\.git)?/?$"
)


def parse_github_reference(value: str) -> tuple[str, str]:
    """Accept owner/name or a GitHub https/ssh URL. Returns (owner/name, remote URL or "")."""
    raw = value.strip()
    m = _GITHUB_REF.match(raw)
    if not m:
        raise ValueError("Enter a GitHub repository as owner/name or https://github.com/owner/name")
    name = f"{m.group('owner')}/{m.group('name')}"
    if raw.startswith("git@") or raw.startswith("ssh://"):
        return name, f"git@github.com:{name}.git"
    return name, ""


def _validate_clone_path(clone_path: str) -> Path:
    """Where to clone a remote on this machine: absolute, parent exists, target missing or empty."""
    if not get_settings().allow_local_git_remotes:
        raise ValueError("Choosing a clone folder is disabled on this server (production mode)")
    path = Path(clone_path.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError("The clone folder must be an absolute path, e.g. /Users/you/code/my-app")
    path = path.resolve()
    if not path.parent.is_dir():
        raise ValueError(f"Parent folder not found: {path.parent}")
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError(f"{path} already exists and is not empty. Pick a new folder, or use Local folder instead.")
    return path


def _checkout_cloned_branch(clone_dir: Path, default_branch: str, project_name: str, token: str) -> str:
    """Check out the protected branch in a fresh clone; seed and publish it if the remote is empty."""
    try:
        _run_git(clone_dir, ["rev-parse", "HEAD"])
        has_commits = True
    except GitOperationError:
        has_commits = False
    if not has_commits:
        # Empty remote: create the starter codebase and publish the protected branch once.
        branch = default_branch or "main"
        _seed_starter_repo(clone_dir, project_name)
        _run_git(clone_dir, ["checkout", "-b", branch])
        _run_git(clone_dir, ["add", "."])
        _run_git(clone_dir, ["commit", "-m", "chore: initialize CrowdCode managed repository"])
        _run_git(clone_dir, ["push", "-u", "origin", branch], timeout=300, token=token)
        return branch
    if not default_branch:
        return _run_git(clone_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    if _run_git(clone_dir, ["branch", "--list", default_branch]):
        _run_git(clone_dir, ["checkout", default_branch])
        return default_branch
    remote = _run_git(clone_dir, ["branch", "-r", "--format=%(refname:short)"]).splitlines()
    if f"origin/{default_branch}" not in remote:
        names = sorted(r.removeprefix("origin/") for r in remote if r != "origin/HEAD" and r.startswith("origin/"))
        raise ValueError(f"Branch '{default_branch}' does not exist in the remote. Branches: {', '.join(names) or 'none'}")
    _run_git(clone_dir, ["checkout", "-b", default_branch, f"origin/{default_branch}"])
    return default_branch


def _require_local_fs_access() -> None:
    if not get_settings().allow_local_git_remotes:
        raise ValueError("Local folders are disabled on this server (production mode)")


def browse_local_folders(path: str = "") -> dict[str, Any]:
    """List the sub-folders of a folder on this machine, for the folder picker (dev servers only)."""
    _require_local_fs_access()
    target = Path(path.strip()).expanduser() if path.strip() else Path.home()
    if not target.is_absolute():
        raise ValueError("The path must be absolute")
    target = target.resolve()
    if not target.is_dir():
        raise ValueError(f"Folder not found: {target}")
    entries: list[dict[str, Any]] = []
    try:
        children = sorted(target.iterdir(), key=lambda c: c.name.lower())
    except PermissionError as exc:
        raise ValueError(f"No permission to read {target}") from exc
    for child in children:
        if child.name.startswith("."):
            continue
        with contextlib.suppress(OSError):
            if child.is_dir():
                entries.append({"name": child.name, "path": str(child), "is_git": (child / ".git").exists()})
        if len(entries) >= 500:
            break
    return {
        "path": str(target),
        "parent": str(target.parent) if target.parent != target else None,
        "home": str(Path.home()),
        "is_git": (target / ".git").exists(),
        "entries": entries,
    }


def describe_new_repo_target(local_path: str) -> dict[str, Any]:
    """What creating a new repository at this path would do. Raises ValueError when it is not possible."""
    _require_local_fs_access()
    raw = local_path.strip()
    if not raw:
        raise ValueError("Enter or pick a folder")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("The path must be absolute, e.g. /Users/you/code/my-app")
    path = path.resolve()
    if path.exists() and not path.is_dir():
        raise ValueError(f"{path} is a file, not a folder")
    if not path.exists() and not path.parent.is_dir():
        raise ValueError(f"Parent folder not found: {path.parent}")
    if path == Path.home() or path == Path(path.anchor):
        raise ValueError("Pick a project folder, not your home or the disk root")
    if (path / ".git").exists():
        try:
            _run_git(path, ["rev-parse", "HEAD"])
        except GitOperationError:
            return {"path": str(path), "exists": True, "existing_files": _count_files(path), "is_git": True}
        raise ValueError(f"{path} is already a git repository. Use it as is.")
    return {"path": str(path), "exists": path.exists(), "existing_files": _count_files(path) if path.exists() else 0, "is_git": False}


def _count_files(path: Path, limit: int = 10000) -> int:
    n = 0
    for _root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d != ".git"]
        n += len(files)
        if n >= limit:
            break
    return n


def create_local_repository(local_path: str, default_branch: str, project_name: str) -> Path:
    """`git init` a new repository in a new, empty or not-yet-git folder and make the first commit.

    Existing files become the first commit (respecting any .gitignore); an empty folder gets a README.
    """
    info = describe_new_repo_target(local_path)
    path = Path(info["path"])
    branch = default_branch or "main"
    created_dir = not path.exists()
    path.mkdir(parents=False, exist_ok=True)
    try:
        if not info["is_git"]:
            _run_git(path, ["init"])
        _run_git(path, ["symbolic-ref", "HEAD", f"refs/heads/{branch}"])
        if info["existing_files"] == 0:
            (path / "README.md").write_text(f"# {project_name}\n", encoding="utf-8")
        _run_git(path, ["add", "-A"])
        _run_git(path, ["commit", "-m", "chore: initial commit (created by CrowdCode)"])
    except GitOperationError as exc:
        if created_dir:
            shutil.rmtree(path, ignore_errors=True)
        elif not info["is_git"]:
            shutil.rmtree(path / ".git", ignore_errors=True)
        raise ValueError(f"Could not create the repository: {exc}") from exc
    return path


def inspect_local_repository(local_path: str) -> dict[str, Any]:
    """Check a folder on this machine before using it as a project repository (no side effects)."""
    if not get_settings().allow_local_git_remotes:
        raise ValueError("Connecting a local folder is disabled on this server (production mode)")
    raw = local_path.strip()
    if not raw:
        raise ValueError("Enter the absolute path of a local git repository")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ValueError("The local path must be absolute, e.g. /Users/you/code/my-app")
    path = path.resolve()
    if not path.is_dir():
        raise ValueError(f"Folder not found: {path}")
    if not (path / ".git").exists():
        raise ValueError(f"{path} is not a git repository (no .git). Run `git init` there and commit once first.")
    try:
        _run_git(path, ["rev-parse", "HEAD"])
    except GitOperationError as exc:
        raise ValueError("The repository has no commits yet. Make an initial commit first.") from exc
    branches = [b for b in _run_git(path, ["branch", "--format=%(refname:short)"]).splitlines() if b]
    current = _run_git(path, ["rev-parse", "--abbrev-ref", "HEAD"])
    dirty = [line for line in _run_git(path, ["status", "--porcelain"]).splitlines() if line]
    origin = ""
    with contextlib.suppress(GitOperationError):
        origin = _run_git(path, ["config", "--get", "remote.origin.url"])
    return {
        "path": str(path),
        "name": path.name,
        "branches": branches,
        "current_branch": current,
        "uncommitted_changes": len(dirty),
        "origin_url": origin,
    }


def _connect_existing_local_folder(
    db: Session,
    *,
    project_id: uuid.UUID,
    repo_name: str,
    local_path: str,
    default_branch: str,
) -> Repository:
    """Use a git repository that already exists on this machine as the project's repository.

    The Central Coding Agent works in its own worktrees and merges into `default_branch` of
    this folder, so the folder must be a clean git repository with that branch.
    """
    info = inspect_local_repository(local_path)
    path = Path(info["path"])
    default_branch = default_branch or info["current_branch"]
    if default_branch not in info["branches"]:
        raise ValueError(
            f"Branch '{default_branch}' does not exist in {path}. Branches: {', '.join(info['branches'])}"
        )
    if info["uncommitted_changes"]:
        raise ValueError(
            f"The folder has {info['uncommitted_changes']} uncommitted change(s). Commit or stash them first: "
            f"the agent checks out and merges into '{default_branch}' in this folder."
        )

    repo = db.query(Repository).filter(Repository.project_id == project_id).first()
    if not repo:
        repo = Repository(project_id=project_id, repo_name=repo_name or path.name, local_path=str(path))
        db.add(repo)
    conn = db.query(RepositoryConnection).filter(RepositoryConnection.repository_id == repo.id).first() if repo.id else None
    db.flush()
    if not conn:
        conn = RepositoryConnection(repository_id=repo.id, auth_type="none")
        db.add(conn)
    conn.status = "connected"
    repo.provider = "local_path"
    repo.repo_name = repo_name or path.name
    repo.remote_url = ""
    repo.local_path = str(path)
    repo.default_branch = default_branch
    repo.protected_branches = [default_branch]
    repo.is_connected = True
    repo.last_synced_at = datetime.now(UTC)
    db.flush()
    return repo


def sync_from_remote(db: Session, repo: Repository) -> str:
    """Fast-forward the local protected branch from origin. Returns the new HEAD sha."""
    repo_path = Path(repo.local_path)
    if not has_remote(repo):
        return _run_git(repo_path, ["rev-parse", repo.default_branch])
    token = repo_token(db, repo)
    _run_git(repo_path, ["fetch", "origin", repo.default_branch], timeout=300, token=token)
    _run_git(repo_path, ["checkout", repo.default_branch])
    _run_git(repo_path, ["merge", "--ff-only", f"origin/{repo.default_branch}"])
    repo.last_synced_at = datetime.now(UTC)
    return _run_git(repo_path, ["rev-parse", "HEAD"])


# ---------------------------------------------------------------------------
# Task workspaces
# ---------------------------------------------------------------------------


def task_branch_name(task_id: uuid.UUID) -> str:
    return f"crowdcode/task-{str(task_id)[:8]}"


def task_worktree_path(task_id: uuid.UUID) -> Path:
    return Path(get_settings().worktrees_dir) / f"wt-{str(task_id)[:8]}"


def create_isolated_workspace(
    repo: Repository,
    *,
    task_id: uuid.UUID,
    execution_mode: str = "strict_sequential",
) -> tuple[str, Path]:
    """Create a fresh branch off the protected branch in its own worktree.

    Both execution modes use worktrees; the modes differ in how many tasks may be active
    at once (strict_sequential: one per project), which the execution engine enforces.
    A retry recreates the branch from the latest protected branch.
    """
    repo_path = Path(repo.local_path)
    branch_name = task_branch_name(task_id)
    base_branch = repo.default_branch or "main"
    wt_path = task_worktree_path(task_id)

    if wt_path.exists():
        with contextlib.suppress(GitOperationError):
            _run_git(repo_path, ["worktree", "remove", "--force", str(wt_path)])
        shutil.rmtree(wt_path, ignore_errors=True)
    with contextlib.suppress(GitOperationError):
        _run_git(repo_path, ["worktree", "prune"])
    if _run_git(repo_path, ["branch", "--list", branch_name]):
        _run_git(repo_path, ["branch", "-D", branch_name])
    _run_git(repo_path, ["worktree", "add", "-b", branch_name, str(wt_path), base_branch])
    return branch_name, wt_path


def ensure_worktree_for_branch(repo: Repository, branch_name: str, worktree_path: str) -> Path:
    """Reattach a task worktree (e.g. after a restart cleaned the worktrees directory)."""
    wt = Path(worktree_path) if worktree_path else None
    if wt and (wt / ".git").exists():
        return wt
    repo_path = Path(repo.local_path)
    wt = wt or (Path(get_settings().worktrees_dir) / f"wt-{branch_name.rsplit('-', 1)[-1]}")
    with contextlib.suppress(GitOperationError):
        _run_git(repo_path, ["worktree", "prune"])
    _run_git(repo_path, ["worktree", "add", str(wt), branch_name])
    return wt


def collect_changes(workspace_path: Path) -> list[dict[str, Any]]:
    """Every change in the worktree relative to HEAD, as reported by git (not by the agent)."""
    _run_git(workspace_path, ["add", "-A"])
    names = _run_git(workspace_path, ["diff", "--cached", "--name-status"])
    changes: list[dict[str, Any]] = []
    for line in names.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        code, path = parts[0], parts[-1]
        change_type = {"A": "added", "M": "modified", "D": "deleted"}.get(code[0], "modified")
        diff = _run_git(workspace_path, ["diff", "--cached", "--", path])
        numstat = _run_git(workspace_path, ["diff", "--cached", "--numstat", "--", path]).split("\t")
        added = int(numstat[0]) if numstat and numstat[0].isdigit() else 0
        removed = int(numstat[1]) if len(numstat) > 1 and numstat[1].isdigit() else 0
        changes.append(
            {
                "file_path": path,
                "change_type": change_type,
                "diff_text": diff[:200_000],
                "lines_added": added,
                "lines_removed": removed,
            }
        )
    return changes


def commit_branch_changes(workspace_path: Path, commit_message: str) -> tuple[str, str]:
    _run_git(workspace_path, ["add", "-A"])
    status_out = _run_git(workspace_path, ["status", "--porcelain"])
    if not status_out:
        sha = _run_git(workspace_path, ["rev-parse", "HEAD"])
        return sha, ""
    _run_git(workspace_path, ["commit", "-m", commit_message])
    sha = _run_git(workspace_path, ["rev-parse", "HEAD"])
    diff_out = _run_git(workspace_path, ["show", "--stat", sha])
    return sha, diff_out


def push_branch(db: Session, repo: Repository, workspace_path: Path, branch_name: str) -> bool:
    if not has_remote(repo):
        return False
    _run_git(workspace_path, ["push", "--force-with-lease", "origin", branch_name], timeout=300, token=repo_token(db, repo))
    return True


# ---------------------------------------------------------------------------
# Merge gate
# ---------------------------------------------------------------------------


def integrate_target_into_branch(workspace_path: Path, target_branch: str) -> dict[str, Any]:
    """Merge the latest protected branch into the task branch (in the task worktree).

    On conflict the merge is aborted, so both versions stay intact, and the conflicting
    files are reported. Returns the head sha to re-validate.
    """
    target_sha = _run_git(workspace_path, ["rev-parse", target_branch])
    try:
        _run_git(workspace_path, ["merge", "--no-edit", "-m", f"chore: integrate latest {target_branch}", target_branch])
    except GitOperationError as exc:
        try:
            conflict_files = _run_git(workspace_path, ["diff", "--name-only", "--diff-filter=U"]).splitlines()
        except GitOperationError:
            conflict_files = []
        with contextlib.suppress(GitOperationError):
            _run_git(workspace_path, ["merge", "--abort"])
        return {"integrated": False, "conflict_files": conflict_files, "target_sha": target_sha, "error": str(exc)}
    return {
        "integrated": True,
        "conflict_files": [],
        "target_sha": target_sha,
        "head_sha": _run_git(workspace_path, ["rev-parse", "HEAD"]),
    }


def conflict_history(repo: Repository, source_branch: str, target_branch: str, files: list[str]) -> list[dict[str, Any]]:
    """Recent commits touching each conflicting file on both sides, for the resolution proposal."""
    repo_path = Path(repo.local_path)
    out: list[dict[str, Any]] = []
    for f in files[:10]:
        entry: dict[str, Any] = {"file": f}
        for side, ref in (("source", source_branch), ("target", target_branch)):
            try:
                log = _run_git(repo_path, ["log", "-n5", "--pretty=format:%h %an: %s", ref, "--", f])
            except GitOperationError:
                log = ""
            entry[side] = log.splitlines()
        out.append(entry)
    return out


def merge_branch_via_gate(
    repo: Repository,
    *,
    source_branch: str,
    target_branch: str,
    pr_number: int,
    title: str,
    worktree_path: str = "",
) -> dict[str, Any]:
    """Merge an already integrated and re-validated task branch into the protected branch."""
    repo_path = Path(repo.local_path)
    _run_git(repo_path, ["checkout", target_branch])
    try:
        _run_git(repo_path, ["merge", "--no-ff", "-m", f"Merge PR #{pr_number}: {title[:120]} ({source_branch})", source_branch])
    except GitOperationError as exc:
        try:
            conflict_files = _run_git(repo_path, ["diff", "--name-only", "--diff-filter=U"]).splitlines()
        except GitOperationError:
            conflict_files = []
        with contextlib.suppress(GitOperationError):
            _run_git(repo_path, ["merge", "--abort"])
        return {"merged": False, "conflict": True, "conflict_files": conflict_files, "error": str(exc)}

    merge_sha = _run_git(repo_path, ["rev-parse", "HEAD"])
    if worktree_path and Path(worktree_path).resolve() != repo_path.resolve():
        with contextlib.suppress(GitOperationError):
            _run_git(repo_path, ["worktree", "remove", "--force", worktree_path])
    return {"merged": True, "conflict": False, "commit_sha": merge_sha}


def commit_file_to_default_branch(repo: Repository, rel_path: str, content: str, message: str) -> str:
    """Write one file on the protected branch and commit it (used for CrowdCode-managed files such as AGENTS.md).

    Returns the new commit sha, or "" when the file already had this content.
    """
    repo_path = Path(repo.local_path)
    target = _safe_join(repo_path, rel_path)
    with merge_lock(repo.local_path):
        _run_git(repo_path, ["checkout", repo.default_branch])
        if target.exists() and target.read_text("utf-8") == content:
            return ""
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, "utf-8")
        _run_git(repo_path, ["add", "--", rel_path])
        _run_git(repo_path, ["commit", "-m", message, "--", rel_path])
        return _run_git(repo_path, ["rev-parse", "HEAD"])


def branch_head(repo: Repository, branch: str = "") -> str:
    return _run_git(Path(repo.local_path), ["rev-parse", branch or repo.default_branch])


def reset_protected_branch(repo: Repository, sha: str) -> None:
    """Undo a local gated merge (used when publishing it to the remote failed)."""
    repo_path = Path(repo.local_path)
    _run_git(repo_path, ["checkout", repo.default_branch])
    _run_git(repo_path, ["reset", "--hard", sha])


def push_protected_branch(db: Session, repo: Repository) -> bool:
    """Publish the protected branch after a gated merge (generic git remotes only)."""
    if not has_remote(repo):
        return False
    _run_git(Path(repo.local_path), ["push", "origin", repo.default_branch], timeout=300, token=repo_token(db, repo))
    return True


# ---------------------------------------------------------------------------
# Read-only repository inspection
# ---------------------------------------------------------------------------


def list_repo_files(repo: Repository, ref: str = "") -> list[str]:
    repo_path = Path(repo.local_path)
    if not (repo_path / ".git").exists():
        return []
    out = _run_git(repo_path, ["ls-tree", "-r", "--name-only", ref or repo.default_branch or "HEAD"])
    return [line for line in out.splitlines() if line]


def read_repo_file(repo: Repository, rel_path: str, ref: str = "") -> str:
    repo_path = Path(repo.local_path)
    _safe_join(repo_path, rel_path)  # traversal / .git guard
    try:
        return _run_git(repo_path, ["show", f"{ref or repo.default_branch}:{rel_path}"])
    except GitOperationError as exc:
        raise FileNotFoundError(rel_path) from exc


def grep_repo(repo: Repository, patterns: list[str], ref: str = "", ignore_case: bool = True, max_lines: int = 5000) -> list[tuple[str, int, str]]:
    """Read-only ``git grep`` at a ref: returns (path, line, text). No match is not an error."""
    repo_path = Path(repo.local_path)
    if not patterns or not (repo_path / ".git").exists():
        return []
    rev = ref or repo.default_branch or "HEAD"
    args = ["git", "grep", "-n", "-I", "-E", "--no-color"]
    if ignore_case:
        args.append("-i")
    for pat in patterns:
        args += ["-e", pat]
    args += [rev, "--"]
    proc = subprocess.run(args, cwd=str(repo_path), capture_output=True, text=True, timeout=60, shell=False, check=False, env=_git_env())
    if proc.returncode not in (0, 1):
        raise GitOperationError(f"git grep failed: {(proc.stderr or '').strip()[:300]}")
    out: list[tuple[str, int, str]] = []
    prefix = f"{rev}:"
    for raw in proc.stdout.splitlines()[:max_lines]:
        line = raw[len(prefix):] if raw.startswith(prefix) else raw
        parts = line.split(":", 2)
        if len(parts) == 3 and parts[1].isdigit():
            out.append((parts[0], int(parts[1]), parts[2][:300]))
    return out


def list_repo_commits(repo: Repository, limit: int = 20) -> list[dict[str, str]]:
    repo_path = Path(repo.local_path)
    if not (repo_path / ".git").exists():
        return []
    out = _run_git(repo_path, ["log", f"-n{limit}", "--pretty=format:%H|%an|%ae|%aI|%s", repo.default_branch or "HEAD"])
    commits = []
    for line in out.splitlines():
        parts = line.split("|", 4)
        if len(parts) == 5:
            commits.append(
                {"sha": parts[0], "author_name": parts[1], "author_email": parts[2], "timestamp": parts[3], "message": parts[4]}
            )
    return commits


def list_repo_branches(repo: Repository) -> list[str]:
    repo_path = Path(repo.local_path)
    if not (repo_path / ".git").exists():
        return [repo.default_branch]
    out = _run_git(repo_path, ["branch", "--format=%(refname:short)"])
    return [b for b in out.splitlines() if b]


# ---------------------------------------------------------------------------
# GitHub REST API
# ---------------------------------------------------------------------------


class GitHubError(RuntimeError):
    pass


def _github(token: str, method: str, path: str, json: dict | None = None) -> httpx.Response:
    with httpx.Client(timeout=30.0, base_url="https://api.github.com") as client:
        return client.request(
            method,
            path,
            json=json,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )


def github_pr_number(url: str) -> int | None:
    m = re.search(r"/pull/(\d+)", url or "")
    return int(m.group(1)) if m else None


def create_github_pr_if_configured(
    db: Session,
    repo: Repository,
    *,
    title: str,
    body: str,
    head: str,
    base: str,
) -> str:
    """Create a real GitHub PR when the repository is a connected GitHub repo with a token.

    Returns the PR URL, or "" when GitHub is not configured. Raises GitHubError on API failure
    so the caller can record it instead of pretending a PR exists.
    """
    if repo.provider != "github" or "/" not in repo.repo_name:
        return ""
    token = repo_token(db, repo)
    if not token:
        return ""
    try:
        resp = _github(token, "POST", f"/repos/{repo.repo_name}/pulls", {"title": title, "body": body, "head": head, "base": base})
    except httpx.HTTPError as exc:
        raise GitHubError(f"GitHub API unreachable: {exc}") from exc
    if resp.status_code >= 300:
        raise GitHubError(f"GitHub PR creation failed: HTTP {resp.status_code} {resp.text[:300]}")
    return resp.json().get("html_url", "")


def github_check_status(db: Session, repo: Repository, sha: str) -> dict[str, Any]:
    """Read CI results (check runs) for a commit. state: success | pending | failure | unavailable."""
    token = repo_token(db, repo)
    if repo.provider != "github" or not token or not sha:
        return {"state": "unavailable", "checks": []}
    try:
        resp = _github(token, "GET", f"/repos/{repo.repo_name}/commits/{sha}/check-runs")
    except httpx.HTTPError as exc:
        return {"state": "unavailable", "checks": [], "error": str(exc)}
    if resp.status_code >= 300:
        return {"state": "unavailable", "checks": [], "error": f"HTTP {resp.status_code}"}
    runs = resp.json().get("check_runs", [])
    checks = [{"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion")} for r in runs]
    if not checks:
        state = "success"
    elif any(c["status"] != "completed" for c in checks):
        state = "pending"
    elif all(c["conclusion"] in {"success", "neutral", "skipped"} for c in checks):
        state = "success"
    else:
        state = "failure"
    return {"state": state, "checks": checks}


def github_merge_pr(db: Session, repo: Repository, pr_url: str, sha: str, title: str) -> str:
    """Merge through GitHub so branch protection and merge queues apply. Returns the merge sha."""
    number = github_pr_number(pr_url)
    token = repo_token(db, repo)
    if not number or not token:
        raise GitHubError("GitHub PR number or token missing")
    resp = _github(
        token,
        "PUT",
        f"/repos/{repo.repo_name}/pulls/{number}/merge",
        {"sha": sha, "merge_method": "merge", "commit_title": title[:250]},
    )
    if resp.status_code >= 300:
        raise GitHubError(f"GitHub merge refused: HTTP {resp.status_code} {resp.text[:300]}")
    logger.info("Merged GitHub PR", extra={"extra": {"repo": repo.repo_name, "number": number}})
    return resp.json().get("sha", "")
