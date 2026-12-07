# CrowdCode — Implementation Plan

## Milestones & Execution Phases

| Phase | Milestone | Key Deliverables | Status |
|---|---|---|---|
| **Phase 1** | Foundation & Auth | Modular FastAPI layout, 34+ DB tables, Alembic, JWT auth, RBAC, Orgs, Projects, seed script | Planned -> Building |
| **Phase 2** | Intent Gateway | Prompt Gateway API & UI, Intent classification, structured schema, lifecycle & version history | Planned -> Building |
| **Phase 3** | Semantic Conflict Engine | Context Researcher, deterministic + LLM Conflict Detector, Conflict Center, notifications | Planned -> Building |
| **Phase 4** | AI Facilitator & Rooms | Discussion Rooms, AI Facilitator explanations, >=3 options, trade-offs, summaries, meeting recs | Planned -> Building |
| **Phase 5** | Consensus & Project State | Proposals, role/quorum approval rules, immutable Decision Records, versioned 4-layer Project State | Planned -> Building |
| **Phase 6** | Central Coding Agent | Provider-independent `CodingAgentAdapter`, Execution Queue (FIFO/priority/DAG), isolated Git worktrees | Planned -> Building |
| **Phase 7** | Git, PRs & Validation | Local/GitHub repo connector, branch/PR workflow, real `pytest`/lint execution, Merge Gate, state sync | Planned -> Building |
| **Phase 8** | Analytics, Security & UI | Real/calculated/estimated analytics, Audit Logs, WebSockets, Next.js 15-view UI, full E2E tests | Planned -> Building |

## Architectural Decisions Log

1. **ADR-001 (Database Compatibility)**: Use SQLAlchemy `Uuid` and JSON/JSONB-compatible types so the exact same schema and migrations run on PostgreSQL 16 in production and SQLite in local/CI environments without requiring Docker to run tests.
2. **ADR-002 (Durable Execution & Idempotency)**: Store every execution task, step log, and webhook event with idempotency keys and `version` columns (optimistic concurrency control) to guarantee duplicate triggers or concurrent approvals never corrupt state.
3. **ADR-003 (Honest External Integrations)**: Real OpenAI, Anthropic, Gemini, and GitHub REST adapters are implemented behind environment/encrypted DB configuration. When credentials are absent, the UI explicitly shows `Not Connected` and allows using the `local_dev` semantic analyzer and local bare/worktree Git repository for full end-to-end execution.
4. **ADR-004 (Native Web Platform Standards)**: UI follows Modern Web Guidance — `<meta name="color-scheme" content="light dark">`, `light-dark()` + `prefers-color-scheme` CSS tokens, native `<dialog>` modals with `overscroll-behavior: contain`, and semantic responsive tables.
