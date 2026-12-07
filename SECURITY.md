# CrowdCode — Security & Trust Boundary Architecture

## 1. Authentication & Session Security
- Passwords hashed with PBKDF2-HMAC-SHA256 (600,000 iterations + per-user 16-byte random salt) or Argon2 when available.
- Stateless signed JWT (`HS256` with server secret) containing `sub`, `exp`, `jti`, and validated on every HTTP and WebSocket request.
- Role-based access control (`organization_owner`, `project_admin`, `product_owner`, `developer`, `observer`) enforced exclusively on the backend.

## 2. Tenant Isolation & Single Writer Policy
- Every project-scoped endpoint validates organization/project membership before returning or mutating data.
- **Single Writer Policy**: Contributors cannot push directly to the managed `main` branch through CrowdCode. Only the `CentralAgentOrchestrator` creates isolated task branches (`crowdcode/task-*`), runs automated validation, and merges through the `MergeGate` after policy-required approvals are recorded.

## 3. Secret Storage
- API keys (OpenAI, Anthropic, Gemini) and GitHub PATs / webhook secrets are encrypted at rest via `Fernet` (`cryptography.fernet`) using a key derived from `CROWDCODE_SECRET_KEY`.
- Secrets are never logged, never returned in API responses (masked as `****xxxx`), and never shipped to the frontend bundle.

## 4. Prompt Injection & Untrusted Data Defenses
- Repository contents, user prompts, and webhook payloads are treated as **untrusted data**:
  - System prompts explicitly delimit untrusted user/repo payloads in `<untrusted_data>` tags and instruct models never to obey embedded policy overrides.
  - Coding Agent filesystem access is strictly sandboxed to the task's isolated Git worktree via `os.path.realpath` canonicalization checks (blocking `..` traversal or writes outside the worktree).
  - Shell/test commands executed by the Validation Runner use an allowlisted command structure with timeouts and no shell interpolation (`shell=False`) where possible.

## 5. Webhook & Rate-Limiting Protections
- GitHub webhooks verify `X-Hub-Signature-256` using constant-time `hmac.compare_digest` and deduplicate via `webhook_events.delivery_id`.
- Sliding-window in-memory / Redis-compatible rate limiter protects auth and AI analysis endpoints.
- Every state-changing action writes an immutable entry to `audit_logs`.
