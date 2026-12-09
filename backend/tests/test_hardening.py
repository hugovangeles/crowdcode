"""Reliability, safety and integration tests added while completing CrowdCode.

Shares the isolated database / repositories set up by test_crowdcode_suite.
"""

import os
import stat
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_crowdcode_suite import TEST_TMP, _auth, _login, client  # noqa: F401  (fixture re-export)

from app.agents.coding_agents import LocalWorkspaceAgent
from app.ai.orchestrator import detect_semantic_conflict
from app.ai.providers import BaseLLMProvider, LLMProviderError, LLMResult, call_structured
from app.ai.schemas import ImplementationPlanOut
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.consensus import Decision, ResolutionProposal
from app.models.execution import AgentRun, ExecutionTask, ValidationRun
from app.models.identity import ProjectSettings
from app.services import intent_engine
from app.services.consensus import insert_decision
from app.services.execution_engine import recover_stale_tasks
from app.services.worker import ExecutionWorker

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _new_project(c, tok: str, name: str) -> str:
    orgs = c.get("/api/v1/organizations", headers=_auth(tok)).json()
    proj = c.post("/api/v1/projects", headers=_auth(tok), json={"organization_id": orgs[0]["id"], "name": name})
    assert proj.status_code in (200, 201), proj.text
    return proj.json()["id"]


def _approved_decision(c, tok: str, pid: str, prompt: str = "Add structured JSON request logging to prediction endpoint") -> str:
    r = c.post(f"/api/v1/projects/{pid}/intents", headers=_auth(tok), json={"original_prompt": prompt})
    assert r.status_code == 201, r.text
    dec = c.post(f"/api/v1/intents/{r.json()['intent']['id']}/approve", headers=_auth(tok))
    assert dec.status_code in (200, 201), dec.text
    return dec.json()["decision_id"]


def _run_to_pr(c, tok: str, dec_id: str) -> dict:
    ex = c.post(f"/api/v1/decisions/{dec_id}/execute", headers=_auth(tok), json={"auto_run": True})
    assert ex.status_code == 201, ex.text
    return ex.json()["task"]


def _repo_path(c, tok: str, pid: str) -> Path:
    info = c.get(f"/api/v1/projects/{pid}/repository", headers=_auth(tok)).json()
    return Path(info["repository"]["local_path"])


def _commit_on_main(repo: Path, rel: str, content: str, msg: str) -> None:
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Upstream", "-c", "user.email=up@example.com", "commit", "-q", "-m", msg], cwd=repo, check=True
    )


# ---------------------------------------------------------------------------
# AI provider layer
# ---------------------------------------------------------------------------


class _FakeProvider(BaseLLMProvider):
    name = "fake"

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def complete_json(self, system_prompt, user_content):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(data=reply, provider="fake", model="fake-1", prompt_tokens=10, completion_tokens=5)


def test_structured_output_is_schema_validated_with_retry():
    good = {"summary": "Plan", "affected_files": ["src/a.py"], "steps": ["do it"], "validation_plan": ["pytest"]}
    prov = _FakeProvider([{"summary": 42}, good])
    res, reason = call_structured("fake", "plan", {"x": 1}, ImplementationPlanOut, provider=prov)
    assert reason == ""
    assert res is not None and res.data["affected_files"] == ["src/a.py"]
    assert prov.calls == 2
    assert res.prompt_tokens == 20  # tokens of the failed attempt are still counted


def test_provider_failure_returns_reason_not_fake_success():
    prov = _FakeProvider([LLMProviderError("HTTP 500"), LLMProviderError("HTTP 500")])
    res, reason = call_structured("fake", "plan", {"x": 1}, ImplementationPlanOut, provider=prov)
    assert res is None
    assert "HTTP 500" in reason


def test_generic_contradiction_is_detected_offline():
    new = {"id": str(uuid.uuid4()), "title": "Export", "original_prompt": "Users must be able to export reports as CSV files."}
    old = {"id": str(uuid.uuid4()), "title": "No export", "original_prompt": "Users must not be able to export reports for compliance reasons."}
    res = detect_semantic_conflict(new, [old], {})
    assert res.data["relationship"] == "conflict", res.data
    assert old["id"] in res.data["conflicting_intent_ids"]


# ---------------------------------------------------------------------------
# Conflicts and consensus
# ---------------------------------------------------------------------------


def test_low_confidence_conflict_requests_clarification(client, monkeypatch):  # noqa: F811
    ben = _login(client, "ben")
    jimmy = _login(client, "jimmy")
    pid = _new_project(client, ben, "Low Confidence Lab")
    client.post(f"/api/v1/projects/{pid}/members", headers=_auth(ben), json={"email_or_username": "jimmy", "roles": ["developer"]})

    real = intent_engine.detect_semantic_conflict

    def low_conf(*args, **kwargs):
        res = real(*args, **kwargs)
        res.data["confidence_score"] = 0.4
        return res

    monkeypatch.setattr(intent_engine, "detect_semantic_conflict", low_conf)
    client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben),
        json={"original_prompt": "All prediction results must be persisted in the database before the API returns success."},
    )
    r2 = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(jimmy),
        json={"original_prompt": "The prediction API must not wait for database writes because low latency is essential."},
    ).json()
    assert r2["intent"]["status"] == "Ready"  # not blocked
    confs = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(ben)).json()
    assert confs and confs[0]["status"] == "Needs Clarification"


def test_concurrent_final_approvals_create_one_decision(client):  # noqa: F811
    ben = _login(client, "ben")
    jimmy = _login(client, "jimmy")
    pid = _new_project(client, ben, "Race Lab")
    client.post(f"/api/v1/projects/{pid}/members", headers=_auth(ben), json={"email_or_username": "jimmy", "roles": ["developer"]})
    client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben),
        json={"original_prompt": "All prediction results must be persisted in the database before the API returns success."},
    )
    client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(jimmy),
        json={"original_prompt": "The prediction API must not wait for database writes because low latency is essential."},
    )
    proposal_id = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(ben)).json()[0]["proposals"][0]["id"]

    def insert(_):
        db = SessionLocal()
        try:
            prop = db.query(ResolutionProposal).filter(ResolutionProposal.id == uuid.UUID(proposal_id)).one()
            _, created = insert_decision(
                db,
                project_id=prop.project_id,
                proposal_id=prop.id,
                final_agreed_behavior="race",
                status="Approved",
                version=1,
            )
            db.commit()
            return created
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        created = list(pool.map(insert, range(4)))
    db = SessionLocal()
    try:
        rows = db.query(Decision).filter(Decision.proposal_id == uuid.UUID(proposal_id)).all()
    finally:
        db.close()
    assert len(rows) == 1
    assert created.count(True) == 1


# ---------------------------------------------------------------------------
# Execution engine
# ---------------------------------------------------------------------------


def test_agent_crash_marks_task_failed(client, monkeypatch):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Crash Lab")
    dec_id = _approved_decision(client, ben, pid)

    def boom(self, *a, **k):
        raise RuntimeError("agent process crashed")

    monkeypatch.setattr(LocalWorkspaceAgent, "implement_in_workspace", boom)
    task = _run_to_pr(client, ben, dec_id)
    assert task["status"] == "Failed"
    assert task["current_stage"] == "execution_error"
    assert "agent process crashed" in task["error_details"]
    assert any(r["status"] == "failed" and "crashed" in r["error_message"] for r in task["agent_runs"])
    assert task["pull_request_id"] is None  # no PR is pretended


def test_fault_injection_can_be_disabled(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Prod Like Lab")
    dec_id = _approved_decision(client, ben, pid)
    settings = get_settings()
    settings.allow_fault_injection = False
    try:
        r = client.post(
            f"/api/v1/decisions/{dec_id}/execute",
            headers=_auth(ben),
            json={"auto_run": True, "simulate_test_failure": True},
        )
        assert r.status_code == 400
    finally:
        settings.allow_fault_injection = True


def test_opencode_agent_runs_in_worktree_with_scrubbed_env(client, monkeypatch, tmp_path):  # noqa: F811
    """opencode is the central coding agent: it runs in the task worktree, gets the Integrations key and model, nothing else."""
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "CLI Agent Lab")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "opencode"
    stub.write_text(
        "#!/bin/sh\n"
        '[ -n "$SECRET_KEY" ] && { echo "leaked SECRET_KEY" >&2; exit 3; }\n'
        '[ "$OPENAI_API_KEY" = "sk-integration-123" ] || { echo "no integration key" >&2; exit 4; }\n'
        'echo "args: $*" | grep -q -- "--model openai/gpt-6.2-sol" || { echo "no model flag: $*" >&2; exit 5; }\n'
        "mkdir -p src tests\n"
        "printf 'def feature():\\n    return 42\\n' > src/cli_feature.py\n"
        "printf 'import sys\\nfrom pathlib import Path\\nsys.path.insert(0, str(Path(__file__).resolve().parents[1]))\\n"
        "from src.cli_feature import feature\\n\\n\\ndef test_feature():\\n    assert feature() == 42\\n' > tests/test_cli_feature.py\n"
        'echo "stub agent done"\n',
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SECRET_KEY", os.environ.get("SECRET_KEY", "x"))
    monkeypatch.setattr(get_settings(), "opencode_compat_enabled", False)  # no opencode config on the test host
    client.post(f"/api/v1/projects/{pid}/integrations", headers=_auth(ben), json={
        "provider_type": "llm", "provider_name": "openai", "secret_value": "sk-integration-123", "config_public": {"model": "gpt-6.2-sol"}})

    caps = client.get("/api/v1/agents/capabilities", headers=_auth(ben)).json()
    assert next(c for c in caps if c["id"] == "opencode")["status"] == "available"
    assert not {"claude_code", "openai_codex", "gemini_cli"} & {c["id"] for c in caps}

    client.patch(f"/api/v1/projects/{pid}", headers=_auth(ben), json={"preferred_coding_agent": "opencode"})
    dec_id = _approved_decision(client, ben, pid)
    task = _run_to_pr(client, ben, dec_id)
    assert task["status"] == "Awaiting Merge", (task["error_details"], task["logs"][-3:])
    assert {c["file_path"] for c in task["code_changes"]} == {"src/cli_feature.py", "tests/test_cli_feature.py"}
    assert any("stub agent done" in log["message"] for log in task["logs"])


def test_opencode_agent_failure_is_reported(client, monkeypatch, tmp_path):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "CLI Failure Lab")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "opencode"
    stub.write_text("#!/bin/sh\necho 'model quota exceeded' >&2\nexit 7\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    client.patch(f"/api/v1/projects/{pid}", headers=_auth(ben), json={"preferred_coding_agent": "opencode"})
    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    assert task["status"] == "Failed"
    assert task["current_stage"] == "agent_failed"
    assert "quota exceeded" in task["error_details"]


def test_missing_opencode_falls_back_to_crowdcode_agent(client, monkeypatch):  # noqa: F811
    """No opencode on the host: CrowdCode's own agent does the work and the log says why. Removed CLIs map to opencode."""
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Missing Agent Lab")
    import shutil

    real_which = shutil.which
    monkeypatch.setattr("shutil.which", lambda name, *a, **k: None if name == "opencode" else real_which(name, *a, **k))
    client.patch(f"/api/v1/projects/{pid}", headers=_auth(ben), json={"preferred_coding_agent": "gemini_cli"})
    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    assert task["assigned_agent"] == "opencode", task["assigned_agent"]
    assert any(log["stage"] == "agent_fallback" for log in task["logs"]), task["logs"][-5:]
    assert task["status"] == "Awaiting Merge", (task["error_details"], task["logs"][-3:])


def test_pre_merge_integration_revalidates(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Pre Merge Lab")

    # 1. Upstream change that breaks the suite: merge must be refused after re-validation.
    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    assert task["status"] == "Awaiting Merge"
    repo = _repo_path(client, ben, pid)
    _commit_on_main(repo, "tests/test_upstream.py", "def test_upstream_regression():\n    assert 1 == 2\n", "upstream regression")
    pr_id = task["pull_request_id"]
    client.post(f"/api/v1/pull-requests/{pr_id}/approve", headers=_auth(ben))
    res = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben)).json()
    assert res["merged"] is False and res.get("validation_failed") is True
    detail = client.get(f"/api/v1/execution-tasks/{task['id']}", headers=_auth(ben)).json()
    assert detail["status"] == "Failed"
    assert detail["validation_runs"][0]["run_type"] == "pre_merge"
    assert detail["validation_runs"][0]["status"] == "failed"

    # 2. Fix upstream, retry: the task is rebuilt on the latest main and merges, carrying the upstream fix.
    _commit_on_main(repo, "tests/test_upstream.py", "def test_upstream_regression():\n    assert 1 == 1\n", "fix upstream")
    retried = client.post(f"/api/v1/execution-tasks/{task['id']}/retry", headers=_auth(ben)).json()
    assert retried["status"] == "Awaiting Merge"
    _commit_on_main(repo, "docs/NOTES.md", "upstream docs\n", "unrelated upstream change")
    pr2 = retried["pull_request_id"]
    client.post(f"/api/v1/pull-requests/{pr2}/approve", headers=_auth(ben))
    merged = client.post(f"/api/v1/pull-requests/{pr2}/merge", headers=_auth(ben)).json()
    assert merged["merged"] is True, merged
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", "main"], cwd=repo, capture_output=True, text=True, check=False).stdout
    assert "docs/NOTES.md" in files
    detail = client.get(f"/api/v1/execution-tasks/{task['id']}", headers=_auth(ben)).json()
    assert detail["validation_runs"][0]["run_type"] == "pre_merge"
    assert detail["validation_runs"][0]["status"] == "passed"


def test_superseded_decision_cannot_be_merged(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Supersede Gate Lab")
    dec_id = _approved_decision(client, ben, pid)
    task = _run_to_pr(client, ben, dec_id)
    client.post(f"/api/v1/pull-requests/{task['pull_request_id']}/approve", headers=_auth(ben))
    client.post(
        f"/api/v1/decisions/{dec_id}/supersede",
        headers=_auth(ben),
        json={"final_agreed_behavior": "Log with a sampling rate of 10%", "reasons": "Volume"},
    )
    r = client.post(f"/api/v1/pull-requests/{task['pull_request_id']}/merge", headers=_auth(ben))
    assert r.status_code in (400, 403)
    detail = client.get(f"/api/v1/execution-tasks/{task['id']}", headers=_auth(ben)).json()
    assert detail["status"] == "Cancelled"


def test_generic_git_remote_round_trip(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Remote Lab")
    bare = TEST_TMP / f"remote-{uuid.uuid4().hex[:6]}.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    conn = client.post(
        f"/api/v1/projects/{pid}/repository/connect",
        headers=_auth(ben),
        json={"provider": "local_git", "repo_name": "lab/remote", "remote_url": str(bare)},
    )
    assert conn.status_code == 200, conn.text
    # empty remote was seeded with the starter codebase
    assert "src/prediction_api.py" in subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "main"], cwd=bare, capture_output=True, text=True, check=False
    ).stdout

    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    assert task["status"] == "Awaiting Merge"
    branches = subprocess.run(["git", "branch", "--list"], cwd=bare, capture_output=True, text=True, check=False).stdout
    assert task["branch_name"] in branches  # task branch was pushed

    client.post(f"/api/v1/pull-requests/{task['pull_request_id']}/approve", headers=_auth(ben))
    merged = client.post(f"/api/v1/pull-requests/{task['pull_request_id']}/merge", headers=_auth(ben)).json()
    assert merged["merged"] is True
    remote_main = subprocess.run(["git", "rev-parse", "main"], cwd=bare, capture_output=True, text=True, check=False).stdout.strip()
    assert remote_main == merged["commit_sha"]


# ---------------------------------------------------------------------------
# Durable queue and worker
# ---------------------------------------------------------------------------


def test_worker_recovers_stale_task_and_drains_queue(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Worker Lab")
    dec_id = _approved_decision(client, ben, pid)
    ex = client.post(f"/api/v1/decisions/{dec_id}/execute", headers=_auth(ben), json={"auto_run": False}).json()
    tid = uuid.UUID(ex["task"]["id"])

    # Simulate a runner that died mid-implementation.
    db = SessionLocal()
    try:
        t = db.query(ExecutionTask).filter(ExecutionTask.id == tid).one()
        t.status = "Implementing"
        t.claimed_by = "ghost-host:1234"
        t.heartbeat_at = datetime.now(UTC) - timedelta(days=1)
        db.add(AgentRun(task_id=t.id, agent_role="CodingAgent", status="running"))
        db.commit()
        recovered = recover_stale_tasks(db)
        assert [r.id for r in recovered] == [tid]
        db.refresh(t)
        assert t.status == "Queued" and t.retry_count == 1
        assert db.query(AgentRun).filter(AgentRun.task_id == tid, AgentRun.status == "running").count() == 0
    finally:
        db.close()

    worker = ExecutionWorker()
    for _ in range(10):  # other projects' queued tasks may be ahead of ours
        if not worker.run_once():
            break
    detail = client.get(f"/api/v1/execution-tasks/{tid}", headers=_auth(ben)).json()
    assert detail["status"] == "Awaiting Merge"
    assert detail["claimed_by"] == ""


def test_strict_sequential_blocks_second_task(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Sequential Lab")
    d1 = _approved_decision(client, ben, pid, "Add a health check endpoint to the prediction service")
    d2 = _approved_decision(client, ben, pid, "Add request id propagation to prediction logs")
    t1 = client.post(f"/api/v1/decisions/{d1}/execute", headers=_auth(ben), json={"auto_run": False}).json()["task"]
    t2 = client.post(f"/api/v1/decisions/{d2}/execute", headers=_auth(ben), json={"auto_run": False}).json()["task"]
    db = SessionLocal()
    try:
        row = db.query(ExecutionTask).filter(ExecutionTask.id == uuid.UUID(t1["id"])).one()
        row.status = "Implementing"
        row.heartbeat_at = datetime.now(UTC)
        db.commit()
    finally:
        db.close()
    r = client.post(f"/api/v1/execution-tasks/{t2['id']}/run", headers=_auth(ben)).json()
    assert r["status"] == "Blocked"
    assert r["current_stage"] == "waiting_sequential_slot"
    # a second concurrent run of the same busy task is refused
    busy = client.post(f"/api/v1/execution-tasks/{t1['id']}/run", headers=_auth(ben))
    assert busy.status_code == 409
    db = SessionLocal()
    try:
        row = db.query(ExecutionTask).filter(ExecutionTask.id == uuid.UUID(t1["id"])).one()
        row.status = "Cancelled"
        db.commit()
    finally:
        db.close()


def test_websocket_receives_intent_event(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Realtime Lab")
    received: list[str] = []
    with client.websocket_connect(f"/ws/projects/{pid}?token={ben}") as ws:
        ws.send_text("ping")
        assert "pong" in ws.receive_text()

        def reader():
            for _ in range(10):
                msg = ws.receive_text()
                received.append(msg)
                if "intent" in msg:
                    return

        th = threading.Thread(target=reader, daemon=True)
        th.start()
        r = client.post(
            f"/api/v1/projects/{pid}/intents",
            headers=_auth(ben),
            json={"original_prompt": "Add Prometheus metrics for prediction latency"},
        )
        assert r.status_code == 201
        th.join(timeout=10)
    assert any("intent" in m for m in received), received


def test_notification_preferences_mute_broadcasts(client):  # noqa: F811
    ben = _login(client, "ben")
    jimmy = _login(client, "jimmy")
    pid = _new_project(client, ben, "Mute Lab")
    client.post(f"/api/v1/projects/{pid}/members", headers=_auth(ben), json={"email_or_username": "jimmy", "roles": ["developer"]})
    r = client.put(
        "/api/v1/notifications/preferences",
        headers=_auth(jimmy),
        json={"muted_event_types": ["pull_request.*"], "muted_project_ids": []},
    )
    assert r.status_code == 200
    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    assert task["status"] == "Awaiting Merge"
    jimmy_events = {n["event_type"] for n in client.get("/api/v1/notifications", headers=_auth(jimmy)).json() if n["project_id"] == pid}
    ben_events = {n["event_type"] for n in client.get("/api/v1/notifications", headers=_auth(ben)).json() if n["project_id"] == pid}
    assert "pull_request.opened" in ben_events
    assert "pull_request.opened" not in jimmy_events
    client.put("/api/v1/notifications/preferences", headers=_auth(jimmy), json={"muted_event_types": []})


def test_analytics_reports_ai_usage(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Usage Lab")
    _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    a = client.get(f"/api/v1/projects/{pid}/analytics", headers=_auth(ben)).json()["ai_metrics"]
    assert a["ai_calls"] >= 3  # intent analysis, conflict detection, review...
    assert a["external_llm_calls"] == 0  # offline: nothing is claimed as an LLM call
    assert a["total_tokens_consumed"] == 0
    assert {"IntentAnalyst", "CodeReviewer"} <= set(a["usage_by_agent_role"])


def test_validation_run_records_commit(client):  # noqa: F811
    ben = _login(client, "ben")
    pid = _new_project(client, ben, "Commit Lab")
    task = _run_to_pr(client, ben, _approved_decision(client, ben, pid))
    db = SessionLocal()
    try:
        vr = db.query(ValidationRun).filter(ValidationRun.task_id == uuid.UUID(task["id"])).one()
        assert vr.run_type == "task" and len(vr.target_commit_sha) == 40
        s = db.query(ProjectSettings).filter(ProjectSettings.project_id == uuid.UUID(pid)).one()
        assert s.execution_mode in {"strict_sequential", "controlled_parallel"}
    finally:
        db.close()
