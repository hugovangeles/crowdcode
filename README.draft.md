# CrowdCode

> AI 原生的協作開發平台：**先對齊意圖（Intent），再寫程式碼。**

CrowdCode 讓多位成員用自然語言提出需求（Intent），由 AI 分析並偵測需求之間的語意衝突，在討論室中由 AI Facilitator 協助各方取得共識，形成不可竄改的決策紀錄（Decision），最後交由中央 Coding Agent 在隔離的 Git 分支中實作、驗證，並經過人工核准的 Merge Gate 才合併進受保護的 `main`。

---

## 目錄

- [核心概念](#核心概念)
- [功能](#功能)
- [架構](#架構)
- [專案結構](#專案結構)
- [快速開始（Docker）](#快速開始docker)
- [本機開發（不用 Docker）](#本機開發不用-docker)
- [環境變數](#環境變數)
- [示範帳號](#示範帳號)
- [示範流程：Ben、Jimmy、Bear 的衝突](#示範流程benjimmybear-的衝突)
- [API 概覽](#api-概覽)
- [測試與程式碼檢查](#測試與程式碼檢查)
- [安全性](#安全性)
- [目前限制](#目前限制)
- [延伸文件](#延伸文件)

---

## 核心概念

1. **Intent First, Code Second**：所有變更都從一個有版本的 Intent 開始，生命週期為
   `Draft → Submitted → Analyzing → Ready / Conflict Detected → Discussion → Approved / Rejected → Queued → Implementing → Validating → Completed / Failed`。
2. **Single Writer Policy**：只有後端的中央 Agent 能寫入受管理的 repository；任何使用者或前端都沒有直接寫 `main` 的路徑。
3. **狀態分層**：Project State 分成 `proposed`、`approved_target`、`implemented`、`validated` 四層。只有在自動測試通過且 Merge Gate 成功後，`validated_state` 才會前進。
4. **不可竄改的決策紀錄**：Decision 只能新增，取代時版本號遞增，舊紀錄（含核准人、時間、提案快照）完整保留。
5. **Repository 內容視為不可信資料**：Prompt、repo 檔案與 webhook payload 都經過隔離處理，Agent 的檔案操作限制在該任務的 worktree 內。

## 功能

| 模組 | 說明 |
|---|---|
| 認證與權限 | JWT 登入、PBKDF2 密碼雜湊、後端強制 RBAC（`organization_owner`、`project_admin`、`product_owner`、`developer`、`observer`） |
| 組織與專案 | 多租戶組織、成員邀請、專案設定與角色 |
| Intent Inbox | 自然語言提交需求，AI 分類並產出結構化 Intent；不明確時要求澄清 |
| 語意衝突偵測 | 規則（同模組延遲 vs. 同步持久化、API 路徑衝突、欄位刪除等）＋ LLM 語意分析；信心低於 0.60 時改為請求澄清而非直接阻擋。同一議題的多方需求會歸入同一個 Conflict Case |
| 討論室 | 每個衝突自動開討論室，AI Facilitator 提供至少 3 個選項與取捨、摘要與會議建議 |
| 共識與決策 | 提案投票，依專案的核准政策（角色、衝突相關人全員、最少票數）決定是否通過，通過後產生 Decision |
| Project State | 四層、有版本的專案狀態，可比較版本差異 |
| 執行佇列 | 決策冪等地加入佇列，支援優先權、暫停、繼續、取消、重試；`strict_sequential`（預設）或 `controlled_parallel`（每個任務一個 worktree） |
| Git 與 PR | 任務分支 `crowdcode/task-<id>`、自動驗證（pytest／lint）、PR、人工核准後才能經 Merge Gate 合併；遇到 Git 衝突會中止並回報衝突檔案 |
| 即時通知 | WebSocket 推播與站內通知（去重） |
| 分析、稽核、整合 | 專案指標、稽核日誌、加密儲存的 AI／GitHub 金鑰、GitHub webhook（HMAC 驗證、去重） |

前端提供 15 個頁面：Organization Dashboard、Projects、Intent Inbox、Conflict Center、Discussion Rooms、Project State、Decision History、Execution Queue、Code & Repository、Analytics、Team Members、AI Agent Settings、Integrations、Audit Logs、Settings。

## 架構

```
┌──────────────────────────────────────────────┐
│  Next.js 15 / React 19 / TypeScript          │
│  TanStack Query · Zustand · Tailwind CSS 4   │
└──────────────────────┬───────────────────────┘
                       │ REST /api/v1  +  WebSocket /ws/projects/{id}
┌──────────────────────▼───────────────────────┐
│  FastAPI 模組化單體（Python 3.12）             │
│  Auth/RBAC · Rate limit · Audit · 租戶隔離     │
│  intents · conflicts · discussions ·          │
│  decisions · project_state · execution ·      │
│  agents · git_vcs · notifications · platform  │
└───────────┬───────────────────────┬──────────┘
            │                       │
   PostgreSQL 16 / SQLite     受管理的 Git repo + worktrees
   （SQLAlchemy 2 + Alembic）  （data/managed_repos、data/worktrees）
```

**AI 供應商**：`backend/app/ai/providers.py` 以單一介面支援 OpenAI、Anthropic、Gemini，以及可離線、結果固定的 `local_dev` 分析器（預設，也是測試使用的供應商）。外部 API 呼叫失敗時會退回 `local_dev`。

**Coding Agent**：`backend/app/agents/coding_agents.py` 定義 `CodingAgentAdapter`。實際可用的是 `LocalWorkspaceAgent`，會在隔離的 worktree 中寫檔、產生測試並執行 `pytest`／`ruff`。Codex、Claude Code、Gemini CLI 的 adapter 只做健康檢查，偵測不到 CLI 時明確回報 `unavailable`。

## 專案結構

```
crowdcode/
├── backend/
│   ├── app/
│   │   ├── api/routes/     # REST 路由（auth、intents、conflicts、decisions…）
│   │   ├── ai/             # LLM 供應商與 AI 角色編排
│   │   ├── agents/         # Coding Agent adapters
│   │   ├── core/           # 設定、資料庫、安全、rate limit、logging
│   │   ├── git_vcs/        # Git repo、分支、worktree、Merge Gate
│   │   ├── models/         # SQLAlchemy 模型
│   │   ├── services/       # 業務邏輯（intent、共識、執行引擎、通知…）
│   │   ├── main.py         # FastAPI 進入點
│   │   └── seed.py         # 示範資料（可重複執行）
│   ├── alembic/            # 資料庫 migration
│   ├── tests/              # pytest 測試
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── app/            # Next.js App Router 頁面
│       ├── components/     # AppShell、AuthGate、ModalDialog…
│       └── lib/            # API client、Zustand store
├── data/                   # 本機 SQLite 與受管理的 Git repo（自動建立）
├── docker-compose.yml
├── .env.example
└── *.md                    # 架構、API、資料庫、安全、實作計畫文件
```

## 快速開始（Docker）

需求：Docker 與 Docker Compose。

```bash
cp .env.example .env        # 可選；docker-compose 會讀取 SECRET_KEY 與各家 API key
docker compose up --build
```

啟動後：

| 服務 | 網址 |
|---|---|
| 前端 | http://localhost:3000 |
| 後端 API | http://localhost:8000/api/v1 |
| API 文件（Swagger） | http://localhost:8000/docs |
| 健康檢查 | http://localhost:8000/health |

後端容器啟動時會自動執行 `alembic upgrade head` 與 `python -m app.seed`，所以第一次啟動就有示範資料。資料庫使用 PostgreSQL 16（帳密見 `docker-compose.yml`，僅供開發）。

## 本機開發（不用 Docker）

本機預設使用 SQLite（`data/crowdcode.db`），不需要 Postgres 或 Redis。

**需求**：Python 3.12、Node.js 22、Git。

### 後端

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

alembic upgrade head          # 建立資料表
python -m app.seed            # 建立示範組織、使用者與專案
uvicorn app.main:app --reload --port 8000
```

後端會讀取專案根目錄的 `.env`（若存在）。

### 前端

```bash
cd frontend
npm install
npm run dev                   # http://localhost:3000
```

前端預設連到 `http://127.0.0.1:8000/api/v1` 與 `ws://127.0.0.1:8000/ws`，可用 `NEXT_PUBLIC_API_URL`、`NEXT_PUBLIC_WS_URL` 覆寫。

## 環境變數

完整範例見 [`.env.example`](.env.example)。

| 變數 | 預設值 | 說明 |
|---|---|---|
| `APP_ENV` | `development` | 執行環境 |
| `SECRET_KEY` | 開發用預設值 | JWT 簽章與金鑰加密用，**正式環境務必更換**（32 bytes 以上） |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `1440` | Token 有效時間（分鐘） |
| `DATABASE_URL` | `sqlite:///<repo>/data/crowdcode.db` | 也可用 `postgresql+psycopg://...` |
| `REDIS_URL` | `redis://localhost:6379/0` | 預留給多 worker 擴充，目前程式未使用 |
| `DEFAULT_LLM_PROVIDER` | `local_dev` | `local_dev`、`openai`、`anthropic`、`gemini` |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | 空 / `gpt-4o-mini` | |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | 空 / `claude-opus-5-5` | |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | 空 / `gemini-2.5-flash` | |
| `GITHUB_TOKEN` / `GITHUB_WEBHOOK_SECRET` | 空 | 選用，GitHub 整合 |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | 逗號分隔 |
| `NEXT_PUBLIC_API_URL` | `http://127.0.0.1:8000/api/v1` | 前端使用 |
| `NEXT_PUBLIC_WS_URL` | `ws://127.0.0.1:8000/ws` | 前端使用 |

不設定任何 API key 也能完整跑完整個流程（使用 `local_dev`）。

## 示範帳號

執行 seed 後會建立組織 **CrowdCode Labs** 與專案 **ML Inference Platform**。所有帳號密碼都是 `crowdcode-demo-password`（僅限本機示範）。

| 帳號 | 姓名 | 組織角色 | 專案角色 |
|---|---|---|---|
| `ben` | Ben Chen | organization_owner | project_admin、product_owner、developer |
| `jimmy` | Jimmy Lin | developer | developer |
| `bear` | Bear Wang | developer | product_owner、developer |
| `observer` | Olivia Guest | observer | observer（唯讀，無法提交 Intent） |

登入時可用帳號或 email（例如 `ben@crowdcode.dev`）。

## 示範流程：Ben、Jimmy、Bear 的衝突

這個流程與 `backend/tests/test_crowdcode_suite.py` 中的端對端測試相同，可以在 UI 中照著操作：

1. **Ben** 在 Intent Inbox 提交：「All prediction results must be persisted in the database before the API returns success.」
2. **Jimmy** 提交：「The prediction API must not wait for database writes because low latency is essential.」系統偵測到與 Ben 的需求衝突，建立 Conflict Case 與討論室。
3. **Bear** 提交：「Every successful API response must guarantee that prediction records are safely persisted.」這個需求會被歸入**同一個** Conflict Case（三方）。三人都會收到 `conflict.detected` 通知。
4. 在 **Discussion Rooms** 中發言並呼叫 AI Facilitator，它會提出至少 3 個選項（例如 Option C：durable write-ahead queue）。
5. Ben、Jimmy、Bear 依序在 **Conflict Center** 核准 Option C。前兩票後提案仍是 `Awaiting Approval`，第三票後變成 `Approved` 並產生 Decision。此時 `approved_target_state` 已更新，`validated_state` 尚未更新。
6. 在 **Decision History** 把決策送進 **Execution Queue**（重複送出不會產生第二個任務），執行後任務進入 `Awaiting Merge`，驗證結果為 `passed`，並建立 PR。
7. 在 **Code & Repository** 直接合併會被擋下（403）；Ben 核准 PR 後才能合併。
8. 合併後 `validated_state` 前進，`main` 上出現 `src/durable_queue.py`，稽核日誌與 Analytics 也會更新。

## API 概覽

所有 REST 端點都在 `/api/v1` 之下，需帶 `Authorization: Bearer <token>`（登入與註冊除外）。完整說明見 [`API_SPECIFICATION.md`](API_SPECIFICATION.md) 或 `/docs`。

| 範疇 | 主要端點 |
|---|---|
| 認證 | `POST /auth/register`、`POST /auth/login`、`POST /auth/logout`、`GET /auth/me` |
| 組織與專案 | `GET/POST /organizations`、`GET/POST /projects`、`PATCH /projects/{id}`、`POST /projects/{id}/members` |
| Intent | `POST/GET /projects/{id}/intents`、`PATCH /intents/{id}`、`POST /intents/{id}/analyze`、`/clarify`、`/approve` |
| 衝突 | `GET /projects/{id}/conflicts`、`POST /conflicts/{id}/analyze`、`POST /conflicts/{id}/proposals` |
| 討論室 | `GET /projects/{id}/discussions`、`POST /discussions/{id}/messages`、`/summarize`、`/close` |
| 共識與決策 | `POST /proposals/{id}/approve`、`/reject`、`GET /projects/{id}/decisions`、`POST /decisions/{id}/supersede` |
| 專案狀態 | `GET /projects/{id}/state`、`GET /projects/{id}/state/versions`、`POST /projects/{id}/state/compare` |
| 執行 | `POST /decisions/{id}/execute`、`GET /projects/{id}/execution-queue`、`POST /execution-tasks/{id}/run`、`/cancel`、`/pause`、`/resume`、`/retry`、`PATCH /execution-tasks/{id}/priority`、`GET /agents/capabilities` |
| Git 與 PR | `POST /projects/{id}/repository/connect`、`GET /projects/{id}/repository`、`GET /projects/{id}/pull-requests`、`POST /pull-requests/{id}/approve`、`/merge` |
| 平台 | `GET /projects/{id}/analytics`、`GET /notifications`、`GET /projects/{id}/audit-logs`、`GET/POST /projects/{id}/integrations`、`POST /webhooks/github/{project_id}` |
| WebSocket | `ws://<host>:8000/ws/projects/{project_id}?token=<jwt>`（送 `ping` 會回 `pong`） |

## 測試與程式碼檢查

測試使用暫存目錄中的 SQLite 與 `local_dev` 供應商，不需要 Docker、網路或 API key。

```bash
cd backend
source .venv/bin/activate
pytest -q
ruff check .
```

測試涵蓋：

- Intent 分類與不明確需求處理、各種衝突偵測情境
- 金鑰加解密、遮罩與 GitHub webhook HMAC 驗證
- Ben／Jimmy／Bear 完整端對端流程（含 RBAC、通知、共識、執行、Merge Gate）
- 邊界情況與驗證失敗時的阻擋
- Git 合併衝突時安全中止
- WebSocket 與併發核准
- 重複 Intent、平行 worktree、webhook 去重

前端：

```bash
cd frontend
npm run typecheck
npm run build
```

## 安全性

- 密碼以 PBKDF2-HMAC-SHA256（600,000 次迭代、每位使用者獨立 salt）雜湊。
- 每個 HTTP 與 WebSocket 請求都驗證 JWT；所有專案範圍的端點都檢查組織／專案成員身分。
- AI 與 GitHub 金鑰以 Fernet 加密儲存，API 回應只顯示遮罩後的值（`****xxxx`）。
- 認證與 AI 分析端點有速率限制；所有會改變狀態的操作都寫入稽核日誌。

詳見 [`SECURITY.md`](SECURITY.md)。

## 目前限制

- **外部 Coding Agent 尚未實作執行**：Codex、Claude Code、Gemini CLI adapter 只做健康檢查，實際執行一律由 `LocalWorkspaceAgent` 負責。
- **沒有背景 worker**：執行任務需透過 `POST /execution-tasks/{id}/run`（或 UI 按鈕）觸發；Redis 已在 docker-compose 中啟動，但程式目前沒有使用。
- **單一程序**：WebSocket 連線管理與速率限制都在記憶體中，多個後端實例之間不會共享。
- **示範用憑證**：`docker-compose.yml` 中的資料庫密碼、預設 `SECRET_KEY` 與示範帳號密碼都只適合本機使用。
- **`local_dev` 是規則式分析**：沒有設定 API key 時，衝突偵測與 AI Facilitator 的回應是固定規則產生的，適合示範與測試，不代表真實 LLM 的判斷品質。

## 延伸文件

- [`ARCHITECTURE.md`](ARCHITECTURE.md)：系統架構與設計原則
- [`API_SPECIFICATION.md`](API_SPECIFICATION.md)：API 規格
- [`DATABASE_SCHEMA.md`](DATABASE_SCHEMA.md)：資料庫結構
- [`SECURITY.md`](SECURITY.md)：安全與信任邊界
- [`IMPLEMENTATION_PLAN.md`](IMPLEMENTATION_PLAN.md)：實作階段與 ADR
