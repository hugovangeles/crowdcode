"""The guided tutorial runs end to end on local rules, with simulated teammates doing their part."""

import subprocess
import uuid
from pathlib import Path

from test_crowdcode_suite import _auth, _login, client  # noqa: F401  (fixture re-export)

from app.core.database import SessionLocal
from app.models.repository import Repository


def _run_pending_tasks(client, tok, project_id):  # noqa: F811
    """The background worker is off in tests: run queued tasks the way the worker would."""
    for task in client.get(f"/api/v1/projects/{project_id}/execution-queue", headers=_auth(tok)).json():
        if task["status"] in {"Queued", "Ready"}:
            r = client.post(f"/api/v1/execution-tasks/{task['id']}/run", headers=_auth(tok), json={})
            assert r.status_code == 200, r.text


def test_tutorial_teammates_cannot_start_it(client):  # noqa: F811
    r = client.post("/api/v1/tutorials", headers=_auth(_login(client, "jimmy")))
    assert r.status_code == 400 and "ben" in r.json()["detail"]


def test_tutorial_walkthrough_end_to_end(client):  # noqa: F811
    tok = _login(client, "ben")
    r = client.post("/api/v1/tutorials", headers=_auth(tok))
    assert r.status_code == 201, r.text
    t = r.json()
    sid, pid = t["id"], t["project_id"]
    assert t["step"]["key"] == "welcome"
    assert [m["who"] for m in t["messages"]][:4] == ["system", "jimmy", "bear", "observer"]

    db = SessionLocal()
    try:
        repo_path = Path(db.query(Repository).filter(Repository.project_id == uuid.UUID(pid)).one().local_path)
    finally:
        db.close()
    assert all((repo_path / f).exists() for f in ("index.html", "style.css", "app.js"))

    def act(action):
        r = client.post(f"/api/v1/tutorials/{sid}/actions", headers=_auth(tok), json={"action": action})
        assert r.status_code == 200, r.text
        return r.json()

    def current():
        return client.get("/api/v1/tutorials/current", headers=_auth(tok)).json()

    t = act("next")
    assert t["step"]["key"] == "l0_draft" and t["step"]["prefill"].startswith("The page must load external scripts")
    # The real L0 precheck (what the prompt box calls while typing) completes the step.
    r = client.post(f"/api/v1/projects/{pid}/intents/precheck", headers=_auth(tok), json={"draft": t["step"]["prefill"]})
    assert any(h["kind"] == "project_rule" for h in r.json()["hints"])
    t = current()
    assert t["step"]["key"] == "submit_footer"

    # A Chinese prompt gets feedback instead of silently stalling.
    client.post(f"/api/v1/projects/{pid}/intents", headers=_auth(tok), json={"original_prompt": "改成深色模式，頁尾加上社群連結"})  # noqa: RUF001
    t = current()
    assert t["step"]["key"] == "submit_footer"
    assert "isn't in English" in t["messages"][-1]["text"]

    # The learner submits the footer prompt through the normal API.
    r = client.post(f"/api/v1/projects/{pid}/intents", headers=_auth(tok), json={"original_prompt": t["step"]["prefill"]})
    assert r.status_code == 201
    t = current()
    assert t["step"]["key"] == "duplicate"
    conflicts = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(tok)).json()
    assert [c["detected_stage"] for c in conflicts] == ["L2"]
    assert t["step"]["goto"]["href"] == f"/conflicts/{conflicts[0]['id']}"

    t = act("next")
    assert t["step"]["key"] == "l1_conflict"
    t = act("auto")
    assert t["step"]["key"] == "vote"
    t = act("auto")  # learner votes; Jimmy follows -> decision
    assert t["step"]["key"] == "l2_header"
    assert any(m["who"] == "observer" and "403" in m["text"] for m in t["messages"])
    stages = sorted(c["detected_stage"] for c in client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(tok)).json())
    assert stages == ["L1", "L2", "L2"]

    t = act("next")
    assert t["step"]["key"] == "l4_live"
    board = client.get(f"/api/v1/projects/{pid}/claims", headers=_auth(tok)).json()["claims"]
    assert [c["path"] for c in board] == ["style.css"]  # Jimmy's live session
    t = act("auto")  # the learner's session edits the same line -> Claim Guard alert on both sides
    assert t["step"]["key"] == "approve_footer", t["messages"][-3:]
    assert any(m["who"] == "system" and "Claim Guard" in m["text"] for m in t["messages"])
    stages = sorted(c["detected_stage"] for c in client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(tok)).json())
    assert stages == ["L1", "L2", "L2", "L4"]
    t = act("auto")
    assert t["step"]["key"] == "execute_footer"
    t = act("auto")
    assert t["step"]["key"] == "merge_pr1"
    _run_pending_tasks(client, tok, pid)
    t = current()  # Bear reviews once the gate passes
    assert any(m["who"] == "bear" and "PR #1" in m["text"] for m in t["messages"])
    t = act("auto")
    assert t["step"]["key"] == "ship_header", t["step"]
    t = act("auto")
    assert t["step"]["key"] == "l5_merge"
    _run_pending_tasks(client, tok, pid)
    t = current()  # hotfix lands on main, Bear approves PR #2
    assert any("hotfix" in m["text"] for m in t["messages"])
    t = act("auto")
    assert t["step"]["key"] == "analytics", t["messages"][-3:]
    prs = client.get(f"/api/v1/projects/{pid}/pull-requests", headers=_auth(tok)).json()
    assert sorted(p["status"] for p in prs) == ["Conflict", "Merged"]

    metrics = client.get(f"/api/v1/projects/{pid}/shift-left", headers=_auth(tok)).json()
    assert metrics["conflicts_by_stage"]["L1"] == 1
    assert metrics["conflicts_by_stage"]["L2"] == 2
    assert metrics["conflicts_by_stage"]["L4"] == 1
    assert metrics["conflicts_by_stage"]["L5"] == 1
    assert metrics["shift_left_ratio"] == 0.6
    assert "L1=1" in t["step"]["body"]

    t = act("next")
    assert t["step"]["key"] == "done" and t["status"] == "completed"

    # The L5 merge stopped without touching main: the folder is clean and still on main.
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo_path, capture_output=True, text=True, check=False).stdout.strip() == ""
    log = subprocess.run(["git", "log", "--oneline", "main"], cwd=repo_path, capture_output=True, text=True, check=False).stdout
    assert "Hotfix header colour" in log and "PR #2" not in log
