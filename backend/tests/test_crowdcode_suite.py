import os
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Isolate test DB and managed repos inside a temp directory before importing app
TEST_TMP = Path(tempfile.mkdtemp(prefix="crowdcode_test_"))
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_TMP / 'test.db'}"
os.environ["SECRET_KEY"] = "test-secret-key-for-crowdcode-32-bytes"
os.environ["DEFAULT_LLM_PROVIDER"] = "local_dev"
os.environ["OPENCODE_WELLKNOWN_ENABLED"] = "false"  # never reach a real company gateway from tests
os.environ["EXECUTION_WORKER_ENABLED"] = "false"
os.environ["DEFAULT_CODING_AGENT"] = "local_workspace_agent"  # tests must never start a real opencode
os.environ["CROWDCODE_ENGINE_BUNDLED"] = "false"  # tests stub opencode on PATH, never the installed engine
os.environ["SESSION_ENGINE"] = "builtin"  # tests use fake models through the built-in runtime

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings  # noqa: E402

get_settings.cache_clear()
settings = get_settings()
settings.managed_repos_dir = str(TEST_TMP / "managed_repos")
settings.worktrees_dir = str(TEST_TMP / "worktrees")
Path(settings.managed_repos_dir).mkdir(parents=True, exist_ok=True)
Path(settings.worktrees_dir).mkdir(parents=True, exist_ok=True)

from app.ai.orchestrator import detect_semantic_conflict, run_intent_analyst  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import decrypt_secret, encrypt_secret, mask_secret, verify_github_signature  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import DEMO_PASSWORD, seed_demo_data  # noqa: E402


@pytest.fixture(scope="module")
def client():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo_data(db)
    finally:
        db.close()
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, username: str) -> str:
    r = client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": DEMO_PASSWORD},
    )
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. UNIT TESTS
# ---------------------------------------------------------------------------

def test_unit_intent_classification_and_unclear():
    res_perf = run_intent_analyst("The prediction API must not wait for database writes because low latency is essential.")
    assert res_perf.data["intent_category"] == "Performance Optimization"
    assert res_perf.data["confidence_score"] >= 0.7

    res_unclear = run_intent_analyst("fix it")
    assert res_unclear.data["confidence_score"] < 0.60
    assert len(res_unclear.data["missing_information"]) >= 1


def test_unit_conflict_detection_variants():
    ben = {
        "id": str(uuid.uuid4()),
        "title": "Persist predictions",
        "original_prompt": "All prediction results must be persisted in the database before the API returns success.",
        "affected_modules": ["prediction_service", "persistence"],
        "confidence_score": 0.9,
    }
    jimmy = {
        "id": str(uuid.uuid4()),
        "title": "Low latency API",
        "original_prompt": "The prediction API must not wait for database writes because low latency is essential.",
        "affected_modules": ["prediction_service", "api_gateway"],
        "confidence_score": 0.9,
    }
    res = detect_semantic_conflict(jimmy, [ben], {})
    assert res.data["relationship"] == "conflict"
    assert len(res.data["options"]) >= 3

    compat = {
        "id": str(uuid.uuid4()),
        "title": "Add Prometheus health metrics",
        "original_prompt": "Expose a /metrics endpoint for Kubernetes readiness and latency histograms.",
        "affected_modules": ["monitoring"],
        "confidence_score": 0.9,
    }
    res_compat = detect_semantic_conflict(compat, [ben], {})
    assert res_compat.data["relationship"] == "compatible"


def test_unit_secret_encryption_and_webhook_hmac():
    enc = encrypt_secret("sk-live-secret-123456")
    assert "sk-live" not in enc
    assert decrypt_secret(enc) == "sk-live-secret-123456"
    assert mask_secret("sk-live-secret-123456") == "****3456"

    import hashlib
    import hmac
    body = b'{"action":"opened"}'
    sig = "sha256=" + hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    assert verify_github_signature(body, sig, "whsec") is True
    assert verify_github_signature(body, "sha256=bad", "whsec") is False


# ---------------------------------------------------------------------------
# 2. END-TO-END PRIMARY WORKFLOW (BEN, JIMMY, BEAR -> ML INFERENCE PLATFORM)
# ---------------------------------------------------------------------------

def test_e2e_ben_jimmy_bear_workflow(client: TestClient):
    ben_tok = _login(client, "ben")
    jimmy_tok = _login(client, "jimmy")
    bear_tok = _login(client, "bear")
    obs_tok = _login(client, "observer")

    projects = client.get("/api/v1/projects", headers=_auth(ben_tok)).json()
    ml_proj = next(p for p in projects if p["name"] == "ML Inference Platform")
    pid = ml_proj["id"]

    # Observer cannot submit intents (RBAC check)
    r_obs = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(obs_tok),
        json={"original_prompt": "Observer trying to submit"},
    )
    assert r_obs.status_code == 403

    # Step 1: Ben submits sync persistence prompt
    r_ben = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben_tok),
        json={
            "original_prompt": "All prediction results must be persisted in the database before the API returns success.",
            "priority": "high",
        },
    )
    assert r_ben.status_code == 201, r_ben.text

    # Step 2: Jimmy submits low-latency non-blocking prompt -> triggers Conflict #001 + Discussion Room
    r_jimmy = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(jimmy_tok),
        json={
            "original_prompt": "The prediction API must not wait for database writes because low latency is essential.",
            "priority": "high",
        },
    )
    assert r_jimmy.status_code == 201, r_jimmy.text
    assert r_jimmy.json()["analysis"]["relationship"] == "conflict"

    # Step 3: Bear submits durable persistence guarantee -> grouped into the SAME shared Conflict Case!
    r_bear = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(bear_tok),
        json={
            "original_prompt": "Every successful API response must guarantee that prediction records are safely persisted.",
            "priority": "high",
        },
    )
    assert r_bear.status_code == 201, r_bear.text

    conflicts = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(ben_tok)).json()
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert len(conflict["sides"]) == 3
    assert len(conflict["proposals"][0]["options"]) >= 3
    room_id = conflict["room_id"]
    assert room_id is not None

    # Verify all 3 stakeholders received deduplicated notifications
    for tok in (ben_tok, jimmy_tok, bear_tok):
        notifs = client.get("/api/v1/notifications", headers=_auth(tok)).json()
        assert any(n["event_type"] == "conflict.detected" for n in notifs)

    # Discussion Room & AI Facilitator interaction
    r_msg = client.post(
        f"/api/v1/discussions/{room_id}/messages",
        headers=_auth(jimmy_tok),
        json={"content": "If Option C durable queue keeps p95 under 15ms, I agree to Option C.", "invoke_facilitator": True},
    )
    assert r_msg.status_code == 200 or r_msg.status_code == 201
    room_data = r_msg.json()
    assert any(m["sender_type"] == "ai_facilitator" for m in room_data["messages"])

    # Consensus: Ben, Jimmy, and Bear approve Option C
    proposal_id = conflict["proposals"][0]["id"]
    v1 = client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        headers=_auth(ben_tok),
        json={"selected_option_key": "C"},
    ).json()
    assert v1["proposal_status"] == "Awaiting Approval"  # Jimmy and Bear still needed!

    v2 = client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        headers=_auth(jimmy_tok),
        json={"selected_option_key": "C"},
    ).json()
    assert v2["proposal_status"] == "Awaiting Approval"  # Bear still needed!

    v3 = client.post(
        f"/api/v1/proposals/{proposal_id}/approve",
        headers=_auth(bear_tok),
        json={"selected_option_key": "C"},
    ).json()
    assert v3["proposal_status"] == "Approved"
    decision = v3["decision"]
    assert decision is not None
    dec_id = decision["id"]

    # Approved Target State updated, Validated State not yet updated
    state_before = client.get(f"/api/v1/projects/{pid}/state", headers=_auth(ben_tok)).json()
    assert len(state_before["approved_target_state"]["decisions"]["active"]) >= 1
    assert len(state_before["validated_state"]["execution"]["completed"]) == 0

    # Idempotent enqueue + Central Coding Agent execution
    exec_1 = client.post(
        f"/api/v1/decisions/{dec_id}/execute",
        headers=_auth(ben_tok),
        json={"priority": 95, "auto_run": False},
    ).json()
    exec_2 = client.post(
        f"/api/v1/decisions/{dec_id}/execute",
        headers=_auth(ben_tok),
        json={"priority": 95, "auto_run": False},
    ).json()
    assert exec_1["created"] is True
    assert exec_2["created"] is False
    assert exec_1["task"]["id"] == exec_2["task"]["id"]

    task_id = exec_1["task"]["id"]
    run_res = client.post(f"/api/v1/execution-tasks/{task_id}/run", headers=_auth(ben_tok)).json()
    assert run_res["status"] == "Awaiting Merge", (run_res["error_details"], run_res["logs"][-3:], run_res["validation_results"])
    assert run_res["validation_status"] == "passed"
    pr_id = run_res["pull_request_id"]

    # Merge Gate blocks before human PR approval
    blocked_merge = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben_tok))
    assert blocked_merge.status_code == 403

    # Human PR approval + Authorized Merge Gate
    client.post(f"/api/v1/pull-requests/{pr_id}/approve", headers=_auth(ben_tok))
    merged = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben_tok)).json()
    assert merged["merged"] is True

    # Validated Project State updated + real files exist on main
    state_after = client.get(f"/api/v1/projects/{pid}/state", headers=_auth(ben_tok)).json()
    assert len(state_after["validated_state"]["execution"]["completed"]) >= 1
    repo = client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(ben_tok)).json()
    assert "src/durable_queue.py" in repo["files"]

    # Audit trail & Analytics
    audits = client.get(f"/api/v1/projects/{pid}/audit-logs", headers=_auth(ben_tok)).json()
    assert len(audits) >= 5
    analytics = client.get(f"/api/v1/projects/{pid}/analytics", headers=_auth(ben_tok)).json()
    assert analytics["engineering_metrics"]["pull_requests_merged"] >= 1


# ---------------------------------------------------------------------------
# 3. EDGE CASES, VALIDATION GATES, GIT CONFLICTS, AND CONCURRENCY TESTS
# ---------------------------------------------------------------------------

def test_edge_cases_and_failure_gates(client: TestClient):
    ben_tok = _login(client, "ben")
    orgs = client.get("/api/v1/organizations", headers=_auth(ben_tok)).json()
    proj = client.post(
        "/api/v1/projects",
        headers=_auth(ben_tok),
        json={"organization_id": orgs[0]["id"], "name": "Edge Case Project"},
    ).json()
    pid = proj["id"]

    # 1. Unclear intent -> Draft, then Clarify -> Ready
    unclear = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben_tok),
        json={"original_prompt": "fix it"},
    ).json()
    assert unclear["intent"]["status"] == "Draft"
    clarified = client.post(
        f"/api/v1/intents/{unclear['intent']['id']}/clarify",
        headers=_auth(ben_tok),
        json={"clarification": "Add retry backoff in src/prediction_api.py when queue flush fails"},
    ).json()
    assert clarified["intent"]["status"] == "Ready"

    # 2. Failed test prevents completion and blocks merge gate
    app_res = client.post(f"/api/v1/intents/{unclear['intent']['id']}/approve", headers=_auth(ben_tok)).json()
    dec_id = app_res["decision_id"]

    fail_exec = client.post(
        f"/api/v1/decisions/{dec_id}/execute",
        headers=_auth(ben_tok),
        json={"auto_run": True, "simulate_test_failure": True},
    ).json()
    assert fail_exec["task"]["status"] == "Failed"
    pr_id = fail_exec["task"]["pull_request_id"]
    client.post(f"/api/v1/pull-requests/{pr_id}/approve", headers=_auth(ben_tok))
    bad_merge = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben_tok))
    assert bad_merge.status_code == 403

    # Retry succeeds and clears merge gate
    retried = client.post(f"/api/v1/execution-tasks/{fail_exec['task']['id']}/retry", headers=_auth(ben_tok)).json()
    assert retried["status"] == "Awaiting Merge"

    # 3. Superseded decision preserves history
    sup = client.post(
        f"/api/v1/decisions/{dec_id}/supersede",
        headers=_auth(ben_tok),
        json={"final_agreed_behavior": "Use exponential backoff capped at 5s", "reasons": "Avoid thundering herd"},
    ).json()
    assert sup["version"] == 2
    old = client.get(f"/api/v1/decisions/{dec_id}", headers=_auth(ben_tok)).json()
    assert old["status"] == "Superseded"

    # 4. Cancelled task cannot run
    cancel_exec = client.post(
        f"/api/v1/decisions/{sup['id']}/execute",
        headers=_auth(ben_tok),
        json={"auto_run": False},
    ).json()
    tid_cancel = cancel_exec["task"]["id"]
    client.post(f"/api/v1/execution-tasks/{tid_cancel}/cancel", headers=_auth(ben_tok))
    r_run_cancelled = client.post(f"/api/v1/execution-tasks/{tid_cancel}/run", headers=_auth(ben_tok))
    assert r_run_cancelled.status_code == 400


def test_git_merge_conflict_stops_safely(client: TestClient):
    ben_tok = _login(client, "ben")
    orgs = client.get("/api/v1/organizations", headers=_auth(ben_tok)).json()
    proj = client.post(
        "/api/v1/projects",
        headers=_auth(ben_tok),
        json={"organization_id": orgs[0]["id"], "name": "Git Conflict Lab"},
    ).json()
    pid = proj["id"]

    # Create compatible intent -> decision -> execute -> PR (do not merge yet)
    r_i = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben_tok),
        json={"original_prompt": "Update prediction module behavior for conflict test in prediction_api"},
    ).json()
    dec = client.post(f"/api/v1/intents/{r_i['intent']['id']}/approve", headers=_auth(ben_tok)).json()
    ex = client.post(
        f"/api/v1/decisions/{dec['decision_id']}/execute",
        headers=_auth(ben_tok),
        json={"auto_run": True},
    ).json()
    pr_id = ex["task"]["pull_request_id"]
    client.post(f"/api/v1/pull-requests/{pr_id}/approve", headers=_auth(ben_tok))

    # Simulate an external conflicting commit on main touching the exact same file created by the task
    repo_info = client.get(f"/api/v1/projects/{pid}/repository", headers=_auth(ben_tok)).json()
    repo_path = Path(repo_info["repository"]["local_path"])
    subprocess.run(["git", "checkout", "main"], cwd=str(repo_path), check=True)
    target_file = repo_path / ex["task"]["code_changes"][0]["file_path"]
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_text("# Conflicting upstream edit on main\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(repo_path), check=True)
    subprocess.run(["git", "commit", "-m", "conflicting commit on main"], cwd=str(repo_path), check=True)

    merge_res = client.post(f"/api/v1/pull-requests/{pr_id}/merge", headers=_auth(ben_tok)).json()
    assert merge_res["merged"] is False
    assert merge_res["conflict"] is True


def test_websocket_and_concurrency(client: TestClient):
    ben_tok = _login(client, "ben")
    orgs = client.get("/api/v1/organizations", headers=_auth(ben_tok)).json()
    proj = client.post(
        "/api/v1/projects",
        headers=_auth(ben_tok),
        json={"organization_id": orgs[0]["id"], "name": "Concurrency Project"},
    ).json()
    pid = proj["id"]

    # WebSocket ping/pong check
    with client.websocket_connect(f"/ws/projects/{pid}?token={ben_tok}") as ws:
        ws.send_text("ping")
        msg = ws.receive_text()
        assert "pong" in msg

    # Concurrent intent submissions should never overwrite one another
    def submit_one(idx: int):
        return client.post(
            f"/api/v1/projects/{pid}/intents",
            headers=_auth(ben_tok),
            json={"original_prompt": f"Add telemetry metric counter #{idx} for model latency tracking."},
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(submit_one, range(4)))
    assert all(r.status_code == 201 for r in results)
    all_intents = client.get(f"/api/v1/projects/{pid}/intents", headers=_auth(ben_tok)).json()
    assert len(all_intents) == 4


def test_duplicate_rejected_parallel_worktree_and_webhooks(client: TestClient):
    import hashlib
    import hmac
    ben_tok = _login(client, "ben")
    jimmy_tok = _login(client, "jimmy")
    orgs = client.get("/api/v1/organizations", headers=_auth(ben_tok)).json()
    proj = client.post(
        "/api/v1/projects",
        headers=_auth(ben_tok),
        json={"organization_id": orgs[0]["id"], "name": "Parallel Worktree Lab"},
    ).json()
    pid = proj["id"]

    # Enable controlled_parallel mode and assign Jimmy
    client.patch(
        f"/api/v1/projects/{pid}",
        headers=_auth(ben_tok),
        json={"execution_mode": "controlled_parallel"},
    )
    client.post(
        f"/api/v1/projects/{pid}/members",
        headers=_auth(ben_tok),
        json={"email_or_username": "jimmy", "roles": ["developer"]},
    )

    # Duplicate intents should not raise a blocking conflict
    d1 = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben_tok),
        json={"original_prompt": "Add structured JSON request logging to prediction endpoint"},
    ).json()
    d2 = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(jimmy_tok),
        json={"original_prompt": "Add structured JSON request logging to prediction endpoint"},
    ).json()
    assert d1["intent"]["status"] == "Ready"
    assert d2["analysis"]["relationship"] in {"duplicate", "compatible"}

    # Rejected proposal leaves no Decision
    c1 = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(ben_tok),
        json={"original_prompt": "All prediction results must be persisted in the database before the API returns success."},
    )
    c2 = client.post(
        f"/api/v1/projects/{pid}/intents",
        headers=_auth(jimmy_tok),
        json={"original_prompt": "The prediction API must not wait for database writes because low latency is essential."},
    )
    assert c1.status_code == 201 and c2.status_code == 201
    confs = client.get(f"/api/v1/projects/{pid}/conflicts", headers=_auth(ben_tok)).json()
    prop_id = confs[0]["proposals"][0]["id"]
    rej = client.post(
        f"/api/v1/proposals/{prop_id}/reject",
        headers=_auth(jimmy_tok),
        json={"comment": "Prefer explicit SLA numbers first"},
    ).json()
    assert rej["proposal_status"] == "Rejected"
    assert client.get(f"/api/v1/projects/{pid}/decisions", headers=_auth(ben_tok)).json() == []

    # Controlled parallel worktree execution on Ready intent
    dec = client.post(f"/api/v1/intents/{d1['intent']['id']}/approve", headers=_auth(ben_tok)).json()
    ex = client.post(
        f"/api/v1/decisions/{dec['decision_id']}/execute",
        headers=_auth(ben_tok),
        json={"auto_run": True},
    ).json()
    assert ex["task"]["execution_mode"] == "controlled_parallel"
    assert ex["task"]["status"] == "Awaiting Merge"

    # Webhook signature & delivery deduplication (remote = a local bare repository standing in for GitHub)
    bare = TEST_TMP / "parallel-lab.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    conn = client.post(
        f"/api/v1/projects/{pid}/repository/connect",
        headers=_auth(ben_tok),
        json={"provider": "github", "repo_name": "crowdcode/parallel-lab", "remote_url": str(bare), "webhook_secret": "test-whsec"},
    )
    assert conn.status_code == 200, conn.text
    payload = b'{"action":"opened","number":42}'
    sig = "sha256=" + hmac.new(b"test-whsec", payload, hashlib.sha256).hexdigest()
    w1 = client.post(
        f"/api/v1/webhooks/github/{pid}",
        content=payload,
        headers={"X-GitHub-Delivery": "deliv-101", "X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig},
    )
    w2 = client.post(
        f"/api/v1/webhooks/github/{pid}",
        content=payload,
        headers={"X-GitHub-Delivery": "deliv-101", "X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig},
    )
    assert w1.status_code == 200 and w1.json()["signature_valid"] is True
    assert w2.status_code == 200 and w2.json()["status"] == "duplicate_ignored"

