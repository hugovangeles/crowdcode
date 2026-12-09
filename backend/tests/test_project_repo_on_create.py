"""Connecting the repository while creating a project (local folder / GitHub-style remote)."""

import subprocess
import uuid

from test_crowdcode_suite import TEST_TMP, _auth, _login, client  # noqa: F401  (fixture re-export)

from app.core.database import SessionLocal
from app.git_vcs.service import parse_github_reference
from app.models.identity import Project


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _local_repo(branch: str = "main"):
    path = TEST_TMP / f"local-{uuid.uuid4().hex[:6]}"
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "checkout", "-q", "-b", branch)
    (path / "README.md").write_text("hello\n")
    _git(path, "add", ".")
    _git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return path


def _org(c, tok):
    return c.get("/api/v1/organizations", headers=_auth(tok)).json()[0]["id"]


def test_parse_github_reference():
    assert parse_github_reference("acme/app") == ("acme/app", "")
    assert parse_github_reference("https://github.com/acme/app.git") == ("acme/app", "")
    assert parse_github_reference("https://github.com/acme/app/") == ("acme/app", "")
    assert parse_github_reference("git@github.com:acme/app.git") == ("acme/app", "git@github.com:acme/app.git")


def test_inspect_local(client):  # noqa: F811
    ben = _login(client, "ben")
    repo = _local_repo("trunk")
    ok = client.post("/api/v1/repositories/inspect-local", headers=_auth(ben), json={"local_path": str(repo)}).json()
    assert ok["ok"] and ok["current_branch"] == "trunk" and ok["uncommitted_changes"] == 0
    bad = client.post("/api/v1/repositories/inspect-local", headers=_auth(ben), json={"local_path": str(TEST_TMP / "nope")}).json()
    assert not bad["ok"] and "not found" in bad["error"]
    plain = TEST_TMP / f"plain-{uuid.uuid4().hex[:6]}"
    plain.mkdir()
    assert "not a git repository" in client.post(
        "/api/v1/repositories/inspect-local", headers=_auth(ben), json={"local_path": str(plain)}
    ).json()["error"]


def test_create_project_with_local_folder(client):  # noqa: F811
    ben = _login(client, "ben")
    repo = _local_repo("trunk")
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={
            "organization_id": _org(client, ben),
            "name": "Local Folder Project",
            "repository": {"provider": "local_path", "local_path": str(repo), "default_branch": ""},
        },
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    info = client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(ben)).json()["repository"]
    assert info["provider"] == "local_path"
    assert info["local_path"] == str(repo.resolve())
    assert info["default_branch"] == "trunk"
    assert r.json()["canonical_branch"] == "trunk"


def test_create_project_rejects_bad_folder_without_creating(client):  # noqa: F811
    ben = _login(client, "ben")
    name = f"Should Not Exist {uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={
            "organization_id": _org(client, ben),
            "name": name,
            "repository": {"provider": "local_path", "local_path": str(TEST_TMP / "missing-folder")},
        },
    )
    assert r.status_code == 400 and "Folder not found" in r.json()["detail"]
    with SessionLocal() as db:
        assert db.query(Project).filter(Project.name == name).count() == 0

    dirty = _local_repo()
    (dirty / "README.md").write_text("changed\n")
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={"organization_id": _org(client, ben), "name": name, "repository": {"provider": "local_path", "local_path": str(dirty)}},
    )
    assert r.status_code == 400 and "uncommitted" in r.json()["detail"]


def test_create_project_clones_remote_into_chosen_folder(client):  # noqa: F811
    ben = _login(client, "ben")
    source = _local_repo("develop")
    target = TEST_TMP / f"clone-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={
            "organization_id": _org(client, ben),
            "name": "Cloned Project",
            "repository": {
                "provider": "git",
                "remote_url": str(source),
                "clone_path": str(target),
                "default_branch": "",
            },
        },
    )
    assert r.status_code == 201, r.text
    info = client.get(f"/api/v1/projects/{r.json()['id']}/repository", headers=_auth(ben)).json()["repository"]
    assert info["local_path"] == str(target.resolve())
    assert info["default_branch"] == "develop"
    assert (target / "README.md").exists()

    # a non-empty clone folder is refused before anything is cloned
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={
            "organization_id": _org(client, ben),
            "name": "Cloned Again",
            "repository": {"provider": "git", "remote_url": str(source), "clone_path": str(target)},
        },
    )
    assert r.status_code == 400 and "not empty" in r.json()["detail"]

    # a missing branch is reported with the branches that exist, and the clone is cleaned up
    target2 = TEST_TMP / f"clone-{uuid.uuid4().hex[:6]}"
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={
            "organization_id": _org(client, ben),
            "name": "Cloned Wrong Branch",
            "repository": {"provider": "git", "remote_url": str(source), "clone_path": str(target2), "default_branch": "main"},
        },
    )
    assert r.status_code == 400 and "develop" in r.json()["detail"]
    assert not target2.exists()


def test_missing_local_folder_is_not_recreated(client):  # noqa: F811
    import shutil

    ben = _login(client, "ben")
    repo = _local_repo()
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={"organization_id": _org(client, ben), "name": "Moved Folder", "repository": {"provider": "local_path", "local_path": str(repo)}},
    )
    assert r.status_code == 201, r.text
    shutil.rmtree(repo)
    info = client.get(f"/api/v1/projects/{r.json()['id']}/repository", headers=_auth(ben))
    assert info.status_code == 200
    assert info.json()["repository"]["is_connected"] is False
    assert not repo.exists()


def test_create_project_defaults_to_own_workspace(client):  # noqa: F811
    ben = _login(client, "ben")
    r = client.post("/api/v1/projects", headers=_auth(ben), json={"name": "No Org Given"})
    assert r.status_code == 201, r.text
    org_ids = {o["id"] for o in client.get("/api/v1/organizations", headers=_auth(ben)).json()}
    assert r.json()["organization_id"] in org_ids


def test_browse_local_folders(client):  # noqa: F811
    ben = _login(client, "ben")
    repo = _local_repo()
    r = client.post("/api/v1/local-folders/browse", headers=_auth(ben), json={"path": str(repo.parent)})
    assert r.status_code == 200, r.text
    entry = next(e for e in r.json()["entries"] if e["name"] == repo.name)
    assert entry["is_git"] is True
    assert r.json()["parent"] == str(repo.parent.resolve().parent)
    assert client.post("/api/v1/local-folders/browse", headers=_auth(ben), json={"path": "relative"}).status_code == 400


def test_create_project_with_new_repo_in_new_and_existing_folder(client):  # noqa: F811
    ben = _login(client, "ben")
    new_dir = TEST_TMP / f"brand-new-{uuid.uuid4().hex[:6]}"
    hint = client.post("/api/v1/repositories/inspect-local", headers=_auth(ben), json={"local_path": str(new_dir)}).json()
    assert hint["ok"] is False and hint["new_repo"]["exists"] is False
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={"name": "Fresh Repo", "repository": {"provider": "local_path", "local_path": str(new_dir), "create_repo": True}},
    )
    assert r.status_code == 201, r.text
    assert (new_dir / ".git").exists() and (new_dir / "README.md").read_text() == "# Fresh Repo\n"
    info = client.get(f"/api/v1/projects/{r.json()['id']}/repository", headers=_auth(ben)).json()["repository"]
    assert info["default_branch"] == "main" and info["local_path"] == str(new_dir.resolve())

    # a folder with files but no git: the files become the first commit
    plain = TEST_TMP / f"plain-files-{uuid.uuid4().hex[:6]}"
    plain.mkdir()
    (plain / "index.html").write_text("<h1>hi</h1>\n")
    hint = client.post("/api/v1/repositories/inspect-local", headers=_auth(ben), json={"local_path": str(plain)}).json()
    assert hint["new_repo"]["existing_files"] == 1
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={"name": "Plain Folder", "repository": {"provider": "local_path", "local_path": str(plain), "create_repo": True, "default_branch": "trunk"}},
    )
    assert r.status_code == 201, r.text
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", "trunk"], cwd=plain, capture_output=True, text=True, check=True).stdout
    assert files.strip() == "index.html"

    # an existing repository is never re-initialised
    existing = _local_repo()
    r = client.post(
        "/api/v1/projects",
        headers=_auth(ben),
        json={"name": "Existing", "repository": {"provider": "local_path", "local_path": str(existing), "create_repo": True}},
    )
    assert r.status_code == 400 and "already a git repository" in r.json()["detail"]
