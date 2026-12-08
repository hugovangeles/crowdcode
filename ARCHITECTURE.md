# CrowdCode — System Architecture

## 1. Architectural Philosophy

CrowdCode is built as a **Modular Monolith** designed for strict centralized governance, transactional integrity, and clear module boundaries that can later be extracted into independent services without rewriting domain logic.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                        Next.js 15 / React / TypeScript UI                    │
│  15 Workspace Views • TanStack Query • Zustand • WebSocket Real-Time Client  │
└──────────────────────────────────────┬───────────────────────────────────────┘
                                       │ HTTPS / REST (/api/v1) + WS (/ws)
┌──────────────────────────────────────▼───────────────────────────────────────┐
│                         FastAPI Modular Monolith                             │
│  Auth & RBAC • Rate Limiter • Input Validation • Tenant Isolation • Audit    │
├──────────────────────────────────────────────────────────────────────────────┤
│  Domain Modules (Strict Interface Boundaries):                               │
│  1. auth          – JWT sessions, password hashing, RBAC enforcement         │
│  2. organizations – Multi-tenant orgs, member invitations, policies          │
│  3. projects      – Canonical projects, settings, role assignments           │
│  4. intents       – Prompt Gateway, structured schema, lifecycle, versions   │
│  5. analysis      – Context Researcher, Semantic Conflict Detector, Impact   │
│  6. discussions   – Discussion Rooms, AI Facilitator, meeting recommendations│
│  7. consensus     – Proposals, weighted/quorum voting, immutable Decisions   │
│  8. project_state – Versioned Architecture/Functional/Technical/Validated    │
│  9. execution     – Durable Execution Queue, DAG dependency scheduler        │
│ 10. agents        – Central Coding Agent orchestrator + provider adapters    │
│ 11. git_vcs       – Git worktrees, protected main branch, PRs, Merge Queue   │
│ 12. validation    – Automated test runner, static analysis, AI Code Reviewer │
│ 13. notifications – Deduplicated real-time WebSocket + in-app notifications  │
│ 14. analytics     – Measured vs. calculated vs. AI-estimated metrics         │
│ 15. integrations  – Encrypted provider configs, GitHub webhooks, HMAC verify │
└───────────────────┬──────────────────────────────────┬───────────────────────┘
                    │                                  │
       ┌────────────▼────────────┐        ┌────────────▼────────────┐
       │  PostgreSQL / SQLite    │        │  Managed Git Workspace  │
       │  34+ Normalized Tables  │        │  Isolated Worktrees     │
       │  Optimistic Concurrency │        │  Protected Main Branch  │
       └─────────────────────────┘        └─────────────────────────┘
```

## 2. Core Principles Enforced in Code

1. **Intent First, Code Second**: Every change begins as a versioned `Intent` (`Draft -> Submitted -> Analyzing -> Ready / Conflict Detected -> Discussion -> Approved / Rejected -> Queued -> Implementing -> Validating -> Completed / Failed`).
2. **Single Writer Policy**: Only the backend `CentralAgentOrchestrator` may mutate managed repositories. Contributors and frontend clients have zero direct write paths to the main branch.
3. **State Separation**: `ProjectState` explicitly separates `proposed_state`, `approved_target_state`, `implemented_state`, and `validated_state`. Validated state advances **only** after automated tests pass and a merge gate succeeds.
4. **Immutable Decision Records**: Decisions are append-only (`version` incremented on supersession; old records remain intact with full approver identity + timestamp + proposal snapshot).
5. **Untrusted Repository Contents**: Repository files, prompts, and webhook payloads are treated as untrusted data; prompt-injection wrappers and path-traversal guards isolate agent file/shell execution to the task's isolated worktree.

## 3. AI Orchestration Layer

CrowdCode defines 10 logical AI roles behind a single `LLMProvider` abstraction (`backend/app/ai/providers.py`):
- **Supported Providers**: OpenAI (`gpt-4o` / `o3-mini`), Anthropic (`claude-sonnet-4`), Google Gemini (`gemini-2.5-pro`), and a deterministic **Local Heuristic/Semantic Analyzer (`local_dev`)** for offline development and automated test suites.
- **Role Routing**:
  - `IntentAnalyst`, `ContextResearcher`, `ConflictDetector`, `TechnicalArchitect`, `ConflictFacilitator`, `ImplementationPlanner`, `CodingAgent`, `CodeReviewer`, `ValidationAgent`, `ProjectStateManager`.
- **Hybrid Determinism**: Objective rules (e.g., identical module + contradictory latency vs. synchronous-durability keywords/constraints, API path collisions, schema field drops) combine with LLM semantic analysis. Low-confidence findings (`< 0.60`) request clarification instead of hard-blocking.

## 4. Coding Agent & Git Execution Architecture

- **Provider Abstraction** (`CodingAgentAdapter`):
  - `LocalWorkspaceAgent`: Executes real file reads, AST/patch generation (via configured LLM or structured specification generator), test generation, and `pytest`/`ruff`/command execution inside an isolated Git branch/worktree.
  - `OpenAICodexAdapter`, `AnthropicClaudeCodeAdapter`, `GeminiCLIAdapter`: Documented, health-checked adapters that invoke external CLIs/APIs when credentials and binaries are configured, and explicitly report `unavailable` with diagnostic details rather than faking execution when absent.
- **Execution Modes**:
  - **Mode A (Default)**: `strict_sequential` — one active task mutates an isolated branch off `main` at a time.
  - **Mode B**: `controlled_parallel` — separate Git worktrees per independent task (`git worktree add`), verified for dependency freedom, serialized through a single Merge Queue.
- **Protected Main Branch & Merge Queue**:
  - Execution branches (`crowdcode/task-<short_id>`) -> Automated Validation (`pytest`, syntax/lint, security scan) -> AI Code Review (advisory unless policy enforces) -> Pull Request -> Approval & Merge Gate -> Rebase/merge check -> Merge to `main` -> `ProjectState` (`validated_state`) bump.
- **Durable queue & worker**: tasks live in the database. A worker thread started with the API (`app/services/worker.py`) recovers stale tasks at startup (heartbeat-based), then picks runnable tasks by priority or FIFO. Each run atomically claims its task (`UPDATE ... WHERE status IN (Queued, Ready, Blocked)`), commits progress at every stage, and checks for cancellation at each checkpoint. Any crash marks the task Failed with the reason while keeping its branch.
- **Merge gate (detail)**: under a per-repository merge lock: sync the protected branch from the remote, merge it into the task branch in the task worktree, re-run validation on the integrated commit (`ValidationRun.run_type = "pre_merge"`), then merge (GitHub merge API when the PR lives on GitHub, otherwise a local `--no-ff` merge pushed to the remote; a rejected push rolls the local merge back). Conflicts abort cleanly and produce a resolution note with both sides' commit history.

## 5. Technology Stack

- **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, Cryptography (Fernet secret encryption), WebSockets.
- **Database**: PostgreSQL 16 (Docker/Production) with seamless SQLite support for zero-dependency local dev and pytest runs.
- **Background Jobs**: Durable DB-backed task queue + async worker loop (with Redis/Celery/Dramatiq configuration ready in `docker-compose.yml` for multi-worker scaling).
- **Frontend**: Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS, TanStack Query, Zustand, Lucide Icons, native `<dialog>` & responsive semantic tables.
