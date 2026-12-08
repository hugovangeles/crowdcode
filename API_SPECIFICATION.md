# CrowdCode — REST & WebSocket API Specification

Base URL: `/api/v1` (OpenAPI interactive docs available at `/docs` and `/redoc`).

## Authentication & Current User
- `POST /api/v1/auth/register` — Register user and issue JWT bearer token.
- `POST /api/v1/auth/login` — Authenticate with email/username & password.
- `POST /api/v1/auth/logout` — Revoke/audit session logout.
- `GET /api/v1/auth/me` — Current authenticated user + memberships.

## Organizations & Teams
- `GET /api/v1/organizations` — List user's organizations.
- `POST /api/v1/organizations` — Create organization (caller becomes `organization_owner`).
- `GET /api/v1/organizations/{id}` — Get organization details & members.
- `POST /api/v1/organizations/{id}/members` — Invite/add member with role.

## Projects & Roles
- `GET /api/v1/projects` — List projects accessible to user.
- `POST /api/v1/projects` — Create project + initialize `ProjectState` + `ProjectSettings`.
- `GET /api/v1/projects/{id}` — Project overview + stats.
- `PATCH /api/v1/projects/{id}` — Update project metadata or settings (admin/owner).
- `POST /api/v1/projects/{id}/members` — Assign project roles (`project_admin`, `product_owner`, `developer`, `observer`).

## Intents (Prompt Gateway)
- `POST /api/v1/projects/{id}/intents` — Submit natural-language prompt; auto-classifies & optionally runs analysis.
- `GET /api/v1/projects/{id}/intents` — Search/filter intents (`status`, `category`, `priority`, `contributor_id`, `q`).
- `GET /api/v1/intents/{id}` — Intent detail, structured schema, impacts, versions.
- `PATCH /api/v1/intents/{id}` — Revise intent without losing prompt history (`intent_versions`).
- `POST /api/v1/intents/{id}/analyze` — Run Intent Analyst + Context Researcher + Conflict Detector.
- `POST /api/v1/intents/{id}/clarify` — Add clarification answers and re-analyze.

## Conflicts & AI Facilitator
- `GET /api/v1/projects/{id}/conflicts` — List project conflicts with severity, status, and linked intents.
- `GET /api/v1/conflicts/{id}` — Full conflict view (all sides, AI analysis, proposals, room ID).
- `POST /api/v1/conflicts/{id}/analyze` — Re-run AI conflict & trade-off analysis.
- `POST /api/v1/conflicts/{id}/proposals` — Create or AI-generate a multi-option `ResolutionProposal`.

## Discussion Rooms
- `GET /api/v1/projects/{id}/discussions` — List discussion rooms.
- `GET /api/v1/discussions/{id}` — Room metadata, messages, participants, proposals, AI summary.
- `POST /api/v1/discussions/{id}/messages` — Post message (optionally triggers AI Facilitator reply or @mention notification).
- `POST /api/v1/discussions/{id}/summarize` — Generate AI summary + meeting recommendation.
- `POST /api/v1/discussions/{id}/close` — Close room (requires approved decision, rejection, withdrawal, or owner deferral).

## Consensus & Decisions
- `POST /api/v1/proposals/{id}/approve` — Cast approval vote (verified against project approval policy & proposal version).
- `POST /api/v1/proposals/{id}/reject` — Cast rejection vote with rationale.
- `GET /api/v1/projects/{id}/decisions` — List immutable Decision Records.
- `GET /api/v1/decisions/{id}` — Decision detail + traceability chain.
- `POST /api/v1/decisions/{id}/supersede` — Create new decision version while preserving history.

## Canonical Project State
- `GET /api/v1/projects/{id}/state` — Current 4-layer state (`proposed`, `approved_target`, `implemented`, `validated`).
- `GET /api/v1/projects/{id}/state/versions` — Historical state snapshots.
- `POST /api/v1/projects/{id}/state/compare` — Diff two state versions with decision/commit provenance.

## Central Coding Agent & Execution Queue
- `GET /api/v1/projects/{id}/execution-queue` — Queue tasks, stages, agent runs, and logs.
- `POST /api/v1/decisions/{id}/execute` — Enqueue an **approved** Decision for Central Agent execution (idempotent).
- `GET /api/v1/execution-tasks/{id}` — Task detail, plan, code changes, validation runs, logs.
- `POST /api/v1/execution-tasks/{id}/run` — Run a queued task now (the background worker also drains the queue). Returns 409 if another runner already claimed it.
- `POST /api/v1/execution-tasks/{id}/cancel` — Cancel a task; a running task stops at its next checkpoint and its PR is closed.
- `POST /api/v1/execution-tasks/{id}/pause` — Pause queued/waiting task.
- `POST /api/v1/execution-tasks/{id}/resume` — Resume paused task.
- `POST /api/v1/execution-tasks/{id}/retry` — Retry failed task.

## Git, Pull Requests & Validation
- `POST /api/v1/projects/{id}/repository/connect` — Connect GitHub repo or initialize local managed Git repo.
- `GET /api/v1/projects/{id}/repository` — Repo info, branches, commit log, file tree, file viewer.
- `GET /api/v1/projects/{id}/pull-requests` — List PRs with CI/validation status and AI review.
- `POST /api/v1/pull-requests/{id}/approve` — Human PR review approval.
- `POST /api/v1/pull-requests/{id}/merge` — Execute Merge Gate (checks tests + approvals + rebase/conflict check -> merge -> update `validated_state`).

## Analytics, Notifications, Audit & Integrations
- `GET /api/v1/projects/{id}/analytics` — Collaboration, AI, Engineering, and Productivity metrics (explicitly tagged `actual`, `calculated`, `estimated`).
- `GET /api/v1/notifications` / `POST /api/v1/notifications/{id}/read` / `POST /api/v1/notifications/read-all` — In-app notification inbox.
- `GET|PUT /api/v1/notifications/preferences` — `{muted_event_types: ["pull_request.*", ...], muted_project_ids: [...]}`. Muting applies to project broadcasts only; notifications addressed to a person (conflict stakeholder, @mention) are always delivered.
- `POST /api/v1/pull-requests/{id}/merge` — Merge gate. Returns `{merged: true, commit_sha}`, or `{merged: false, conflict: true, conflict_files, history, resolution}`, or `{merged: false, validation_failed: true}` when re-validation after integrating the latest protected branch fails. 403 when a gate condition is unmet (decision no longer Approved, validation not passed, no human approval, GitHub checks failing/pending).
- `GET /health` — Includes background worker status (`running`, `processed`, `last_error`).
- `GET /api/v1/projects/{id}/audit-logs` — Immutable audit trail.
- `GET /api/v1/projects/{id}/integrations` / `POST /api/v1/projects/{id}/integrations` — Configure LLM & GitHub providers (encrypted at rest, secrets masked on read).
- `POST /api/v1/webhooks/github/{project_id}` — HMAC-SHA256 verified, idempotent GitHub webhook receiver.
- `WS /ws/projects/{project_id}?token=...` — Real-time collaboration event stream.

## Tutorial（互動教學）

| Method | Path | 說明 |
|---|---|---|
| POST | `/api/v1/tutorials` | 建立沙盒專案（含 index.html / style.css / app.js 的 Git repo、專案規則、Jimmy / Bear / Olivia 成員）並開始教學。示範隊友帳號本身不能開始教學（400）。 |
| GET | `/api/v1/tutorials/current` | 目前使用者最新的教學（或 `null`）。每次讀取都會檢查目前步驟是否完成，讓模擬隊友行動並前進。 |
| POST | `/api/v1/tutorials/{id}/actions` | `{"action": "next"}` 繼續觀察類步驟；`{"action": "auto"}` 由系統代做目前步驟。 |
| POST | `/api/v1/tutorials/{id}/dismiss` | 結束教學（沙盒專案保留）。 |

回應包含 `step`（標題、說明、要填入的英文 prompt、前往的頁面、等待狀態）與 `messages`（隊友與系統的回饋）。
