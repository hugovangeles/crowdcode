# CrowdCode

**AI 原生的多人協作軟體開發平台。** 團隊成員不再各自用 AI 改同一份程式碼，而是把需求以自然語言送進 CrowdCode；系統先把需求轉成結構化的「意圖（Intent）」，在寫任何程式碼之前就偵測彼此之間的語意衝突，由 AI 協調者引導大家達成共識，最後只有經過核准的決策才會交給中央 Coding Agent 實作、測試、開 PR，並經過合併閘門（Merge Gate）進入受保護的 `main`。

```
多人提出需求 → 共享意圖管理 → AI 衝突偵測 → AI 協調討論 → 人類共識決策
            → 中央 Coding Agent → 自動化驗證 → 受控整合 → 更新專案狀態
```

> 核心原則：**人決定系統要變成什麼，AI 協調大家想要什麼，AI 實作團隊同意的事，測試驗證實作是否正確。**
> AI 的建議永遠不算人類核准；未經核准的 prompt 永遠不能直接改動程式碼；未通過驗證的程式碼永遠不能合併。

---

## 目錄

- [五分鐘上手](#五分鐘上手)
- [功能總覽](#功能總覽)
- [系統架構](#系統架構)
- [安裝與啟動（本機開發）](#安裝與啟動本機開發)
- [第一次使用](#第一次使用)
- [使用 Docker Compose](#使用-docker-compose)
- [環境變數](#環境變數)
- [示範帳號與示範情境](#示範帳號與示範情境)
- [執行測試](#執行測試)
- [專案結構](#專案結構)
- [外部整合與所需憑證](#外部整合與所需憑證)
- [安全性](#安全性)
- [目前狀態與已知限制](#目前狀態與已知限制)
- [相關文件](#相關文件)

## 五分鐘上手

需要 Python 3.12+、Node.js 20+、Git。開兩個終端機：

```bash
# 終端機 1：後端（第一次會建立資料庫與示範帳號）
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head
.venv/bin/python -m app.seed
.venv/bin/uvicorn app.main:app --reload --port 8000
```

```bash
# 終端機 2：前端
cd frontend
npm install
npm run dev
```

打開 http://localhost:3000 ，在登入頁的快速登入按 **Ben Chen**，然後在 Overview 頁按 **Start tutorial**。不需要任何 API key。

---

## 功能總覽

| 模組 | 說明 |
|---|---|
| **組織與專案** | 註冊 / 登入（JWT）、建立組織、邀請成員、建立多個專案、專案角色（Organization Owner、Project Admin、Product Owner、Developer、Observer，一人可多角色）。每個專案有獨立的狀態、意圖、衝突、決策、執行佇列、Agent 設定與稽核紀錄。 |
| **Intent Gateway** | 以自然語言提交需求，可附標題、商業理由、預期結果、影響模組、優先度、期限、驗收條件與討論脈絡。AI 會分類（New Feature、Bug Fix、Performance Optimization、Architecture Change…共 12 類）並轉為結構化意圖；修改與澄清會保留完整版本歷史。 |
| **意圖生命週期** | Draft → Submitted → Analyzing → Ready / Conflict Detected → Discussion → Approved / Rejected → Queued → Implementing → Validating → Completed / Failed |
| **語意衝突偵測** | 新意圖會與專案狀態、進行中的意圖比對，判斷為衝突、重複、相容或資訊不足。衝突附信心分數、證據、推理摘要與缺漏資訊；資訊不足時會要求澄清而不是直接擋下。多個相關意圖會歸入同一個衝突案件，並避免重複通知。 |
| **Conflicts** | 依嚴重度（Critical / High / Medium / Low / Informational）列出所有未解衝突，呈現雙方（或多方）原始 prompt、AI 說明、可能後果、建議解法與處理進度。 |
| **AI 協調者與討論室** | 偵測到衝突時自動建立討論室並邀請相關貢獻者與決策者。AI 會說明真正的分歧、區分事實與偏好、列出隱含假設、提出至少兩到四個替代方案與取捨，並推薦其中一個；可摘要討論、提出待解問題、在需要時建議開會（議程、與會者、時長）。支援回覆、@提及與通知。 |
| **共識與決策** | 提案有明確狀態（Draft、Proposed、Awaiting Approval、Approved、Rejected、Superseded、Deferred…）。核准規則可依專案設定：必要角色、所有衝突關係人都要同意、最低核准數、安全相關變更需額外角色。每一票都記錄投票者身分與提案版本。核准後產生不可變的 Decision Record；決策變更會建立新版本並保留舊版。 |
| **專案狀態（Project State）** | 版本化的四層狀態：Proposed、Approved Target、Implemented、Validated。只有通過驗證並合併後才會更新 Validated State。可查看歷史版本並比較差異，追溯是誰、為何、哪個任務、哪個 commit 造成變更。 |
| **中央 Coding Agent 與執行佇列** | 只有核准的決策能進入佇列。**背景 worker** 會自動依優先度或 FIFO、並考慮相依性取出任務執行；任務以原子方式「認領」，API 與 worker 不會重複執行同一任務，執行中持續送出 heartbeat，伺服器重啟後會自動把中斷的任務重新排入佇列（超過重試上限則標記失敗）。支援暫停、恢復、取消（執行中也可取消）、重試，並以 idempotency key 防止重複入列。預設 **嚴格循序模式**（同一時間只有一個任務在改程式碼），也可切換為 **受控平行模式**（最多 3 個任務各自在獨立 git worktree 執行，統一經過合併閘門）。Coding Agent 可選內建 Agent，或實際呼叫主機上的 **Claude Code / Codex / Gemini CLI**；Agent 當機或失敗時任務會標記為 Failed 並保留分支供檢查，不會假裝成功。 |
| **Git 與驗證** | 每個任務在獨立分支與 worktree 上實作，變更內容由 git 實際計算（不採信 Agent 自己的說法），並在不含任何 API key 的精簡環境中實際執行 `pytest`、語法檢查與靜態安全掃描。可連接 GitHub 或任何 Git 遠端：任務分支會推上遠端，GitHub 上會開真正的 PR 並讀取 CI 檢查結果。AI 程式碼審查僅供參考（可在設定中改成會擋合併）。合併閘門要求：決策仍為 Approved、驗證通過、至少一位人工核准、GitHub 檢查通過；合併前會先把最新的 `main` 整合進任務分支並**重新跑一次驗證**，通過才合併。遇到 Git 衝突會停止、不覆寫任何一方，並附上雙方相關 commit 歷史與處理建議。 |
| **即時更新與通知** | WebSocket 推送意圖、衝突、討論、投票、執行進度、PR、合併等事件（背景執行緒的事件也會送達）；站內通知含未讀標示，Webhook 重送不會造成重複通知。每個人可在設定頁關閉特定類型的廣播通知，但直接發給你的通知（你是衝突關係人、被 @提及）一定會送達。 |
| **分析** | 協作、AI、工程與生產力指標，並明確標示哪些是實際量測、哪些是計算值、哪些是 AI 估計值。每一次 AI 呼叫都記錄供應商、模型、token、費用、延遲與是否 fallback；離線引擎不會被算成 LLM 用量。 |
| **稽核紀錄** | 所有關鍵操作都寫入 audit log。 |

## 系統架構

採用 **模組化單體（Modular Monolith）**：後端為單一 FastAPI 應用，但各領域模組邊界清楚，日後可拆成獨立服務。

| 層 | 技術 |
|---|---|
| 前端 | Next.js 15（App Router）、React 19、TypeScript、Tailwind CSS 4、TanStack Query、Zustand、WebSocket |
| 後端 | Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic |
| 資料庫 | SQLite（本機開發與測試，零設定）／ PostgreSQL 16（Docker 與正式環境） |
| AI | 與供應商無關的 LLM 抽象層：OpenAI、Anthropic Claude、Google Gemini，以及離線可用的決定性 `local_dev` 分析器 |
| Coding Agent | 可替換的 adapter 介面：內建 `local_workspace_agent`，以及 Claude Code、OpenAI Codex、Gemini CLI 的 adapter |
| Git | 本機受管 Git repository、獨立分支與 worktree、GitHub REST API |
| 基礎設施 | Docker、Docker Compose、環境變數設定、結構化 JSON log、健康檢查 `/health` |

詳細設計見 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 安裝與啟動（本機開發）

需求：Python 3.12+、Node.js 20+、Git。

### 一鍵安裝（macOS / Linux / WSL）

```bash
scripts/setup.sh    # 後端、資料庫、前端，加上 CrowdCode 的寫程式引擎（固定 1.19.6，裝在 .crowdcode/engine）
scripts/start.sh    # 啟動後開 http://localhost:3000，Ctrl+C 停止
```

接著到 **LLM Provision** 加一把模型金鑰（OpenAI、Anthropic 或 Gemini）。CrowdCode Agent 就會用它寫程式；還沒加金鑰時用免費的入門模型。寫程式引擎以 opencode（MIT 授權）為基礎，授權聲明見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

下面是手動安裝的步驟。Windows 請把 `.venv/bin/` 換成 `.venv\Scripts\`。

### 1. 後端（FastAPI，port 8000）

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head        # 建立或升級資料表（預設 SQLite：data/crowdcode.db）
.venv/bin/python -m app.seed          # 建立示範組織、專案與帳號（可重複執行，不會重複建立）
.venv/bin/uvicorn app.main:app --reload --port 8000
```

- API 文件（Swagger）：http://127.0.0.1:8000/docs
- 健康檢查：http://127.0.0.1:8000/health ，`execution_worker.running` 應為 `true`（背景 worker 負責執行 Coding Agent 任務）

### 2. 前端（Next.js，port 3000）

```bash
cd frontend
npm install
npm run dev
```

開啟 http://localhost:3000 。

### 3.（選用）設定環境變數

```bash
cp .env.example .env
```

不設定任何金鑰也能完整跑完示範與教學，AI 會使用離線的 `local_dev` 分析器。要接真正的 LLM，見[外部整合與所需憑證](#外部整合與所需憑證)。

### 4.（選用）接上你的 opencode（含公司 gateway）

已經在用 opencode 的話，CrowdCode 會直接沿用它的 model、公司 gateway 與 IT 權限規則：

```bash
scripts/setup-opencode.sh
```

或在 opencode 裡說一句「照 docs/opencode-setup.md 幫我把 CrowdCode 接上 opencode」。細節與疑難排解見 [docs/opencode-setup.md](docs/opencode-setup.md)。

### 更新程式碼之後

拉了新版本後，記得再跑一次 `.venv/bin/alembic upgrade head`（資料表可能有新欄位）與 `npm install`，再重啟前後端。

## 第一次使用

### 1. 登入

登入頁的「Demo Team Quick Sign-In」可以一鍵登入示範帳號（密碼都是 `crowdcode-demo-password`），也可以自己註冊帳號；註冊時會自動建立你的個人組織。登入後，側邊欄底部的 **Switch Demo Persona** 可以隨時切換 Ben、Jimmy、Bear、Olivia 的身分。

### 2. 走一次互動教學（推薦）

在 **Overview** 頁按 **Start tutorial**。系統會建立一個沙盒專案「Tutorial: HTML Landing Page」，裡面有一個小網站（`index.html`、`style.css`、`app.js`）和一條專案規則。畫面右側會出現教學面板：

- **你**是專案負責人；**Jimmy、Bear、Olivia 由系統扮演**，會自己送需求、投票、review PR，並在面板裡回應你的每個動作。
- 每一步都會告訴你去哪一頁、做什麼。要輸入的 prompt 已經寫好，按「Fill the prompt box」就會放進 Prompts 頁的輸入框。
- 你會依序看到 CrowdCode 在 **L0**（打字時）、**L1**（送出時的語意衝突）、**L2**（程式足跡重疊）、**L5**（合併時的 git 衝突）攔下問題，最後到 Analytics 對帳。
- 卡住或只想看流程時，按「Do it for me」由系統代做。面板可以縮小，換頁也會跟著你；按「End tutorial」關閉，Overview 頁可以重新開始。
- 教學專案固定使用離線規則，所以有沒有設定 LLM key 結果都一樣。

教學必須用 `ben` 或你自己註冊的帳號開始（Jimmy、Bear、Olivia 是被扮演的隊友）。想自己操作每一步、或用你本機的 repo 驗證，請照 [docs/tutorial-html-landing-page.md](docs/tutorial-html-landing-page.md) 手動跑同一個情境。

### 3. 建立你自己的專案

1. 左上角的專案切換器選 **New project**，填名稱與組織。
2. 第二步連接 repository，有三種選擇：
   - **Managed by CrowdCode**：由 CrowdCode 建立一個本機 Git repo（適合試用）。
   - **Local folder**：使用後端那台電腦上已存在的 Git repo，填絕對路徑與分支。資料夾必須是乾淨的（沒有未 commit 的變更）。
   - **GitHub** / **Other git remote**：填 repo 與 token，任務分支會推上遠端；GitHub 上會開真正的 PR 並讀取 CI 結果。
3. 到 **Team** 邀請成員並設定角色，到 **Settings** 設定專案規則（L0 會拿它檢查草稿）、衝突敏感度與執行模式。
4. 之後的日常流程：**Prompts** 送需求 → **Conflicts** 討論與投票 → **History → Decisions** 交給 Coding Agent → **Execution** 看進度、review 並合併 PR。

### 側邊欄導覽

| 區塊 | 頁面 | 用途 |
|---|---|---|
| | **Overview** | 專案現況、待處理的 prompt 與衝突、Coding Agent 健康狀態；互動教學入口 |
| Collaborate & Develop | **Prompts** | 送出需求（L0 草稿檢查、L2 足跡）、所有 intent 與直接核准 |
| | **Conflicts** | 所有衝突；點進去是 AI 分析、討論室與方案投票 |
| Delivery | **Execution** | Tasks（執行佇列與進度）、Pull requests & merge（審核與合併閘門） |
| | **Code** | 瀏覽 repo 檔案、分支與 commit |
| | **History** | Decisions（決策紀錄與派工）、Project state、Analytics、Audit log |
| Admin | **Team** / **AI agents** / **LLM Provision** / **Settings** | 成員與角色、Agent 與 LLM 設定、外部金鑰、專案規則與執行模式 |

## 使用 Docker Compose

```bash
cp .env.example .env     # 正式使用前請務必更換 SECRET_KEY
docker compose up --build
```

會啟動 PostgreSQL 16、Redis、後端（自動執行 migration 與 seed）與前端：

- 前端：http://localhost:3000
- 後端：http://localhost:8000

## 環境變數

完整範例見 [.env.example](.env.example)。

| 變數 | 預設 | 說明 |
|---|---|---|
| `SECRET_KEY` | 開發用預設值 | JWT 簽章與憑證加密金鑰。**正式環境必須更換。** |
| `DATABASE_URL` | `sqlite:///./data/crowdcode.db` | 也可用 `postgresql+psycopg://...` |
| `DEFAULT_LLM_PROVIDER` | `auto` | 新專案的分析 AI。`auto` = 有 opencode 預設 model 就用，沒有就用離線 `local_dev`；另有 `opencode`、`openai`、`anthropic`、`gemini` |
| `DEFAULT_CODING_AGENT` | `opencode` | 新專案的 Central Coding Agent。預設 opencode；後端主機沒有 opencode 時自動改用 CrowdCode 自己的 agent（`local_workspace_agent`），並在任務紀錄寫明原因 |
| `OPENCODE_WELLKNOWN_ENABLED` / `OPENCODE_WELLKNOWN_URLS` | `true` / 空 | 自動讀 `opencode auth login` 過的公司設定（`.well-known/opencode`）；URLS 只給沒登入過的主機用 |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | 空 / `gpt-4o-mini` | |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | 空 / `claude-opus-5-5` | |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | 空 / `gemini-2.5-flash` | |
| `GITHUB_TOKEN` / `GITHUB_WEBHOOK_SECRET` | 空 | GitHub 整合（選用） |
| `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WS_URL` | `http://127.0.0.1:8000/api/v1` / `ws://127.0.0.1:8000/ws` | 前端連線位址 |
| `CORS_ORIGINS` | `http://localhost:3000,...` | |
| `EXECUTION_WORKER_ENABLED` | `true` | 背景 worker 自動執行佇列中的任務 |
| `AGENT_TIMEOUT_SECONDS` / `VALIDATION_TIMEOUT_SECONDS` | `900` / `300` | Coding Agent 與測試的逾時 |
| `OPENCODE_COMMAND` | `opencode run {prompt}` | opencode 的指令格式，`{prompt}` 會以單一參數傳入，不經過 shell。LLM Provision 存的 key 和模型會自動交給 opencode |
| `ALLOW_FAULT_INJECTION` / `ALLOW_LOCAL_GIT_REMOTES` | `true` | 開發與測試用；正式環境會強制關閉 |

LLM 金鑰也可以在 UI 的 **LLM Provision** 頁面以專案為單位設定，存入資料庫前會加密，畫面上只顯示遮罩後的值。

## 示範帳號與示範情境

`python -m app.seed` 會建立組織 **CrowdCode Labs** 與專案 **ML Inference Platform**。所有帳號密碼皆為 `crowdcode-demo-password`。

| 帳號 | 姓名 | 組織角色 | 專案角色 |
|---|---|---|---|
| `ben` | Ben Chen | Organization Owner | Project Admin、Product Owner、Developer |
| `jimmy` | Jimmy Lin | Developer | Developer |
| `bear` | Bear Wang | Developer | Product Owner、Developer |
| `observer` | Olivia Guest | Observer | Observer（唯讀） |

### 情境一：多人改同一個 HTML 頁面（互動教學）

見[第一次使用](#第一次使用)的互動教學，或照 [docs/tutorial-html-landing-page.md](docs/tutorial-html-landing-page.md) 手動操作。

### 情境二：預測結果的持久化 vs. 延遲（ML Inference Platform 專案）

Prompts 頁上方的「Fill」按鈕可以直接填入下面三句。

1. 以 **Ben** 登入，到 **Prompts** 提交：
   「All prediction results must be persisted in the database before the API returns success.」
2. 以 **Jimmy** 登入提交：
   「The prediction API must not wait for database writes because low latency is essential.」
   → 系統偵測到語意衝突，建立 **CONFLICT #001** 與討論室，通知相關人員。
3. 以 **Bear** 登入提交：
   「Every successful API response must guarantee that prediction records are safely persisted.」
   → 被歸入同一個衝突案件，而不是另開一個。
4. 到 **Conflicts** 打開衝突，查看 AI 的分析與討論室：同步寫入、非同步最終一致、耐久佇列（Durable Queue）、混合式四個方案與取捨，AI 推薦方案 C。
5. Ben、Jimmy、Bear 各自在提案上投票核准 → 產生 Decision Record（DEC-001），Approved Target State 更新。
6. 在 **History → Decisions** 把 DEC-001 交給 Coding Agent → 背景 worker 自動接手，中央 Coding Agent 在獨立 worktree 實作、更新測試、實際跑 `pytest`、AI 審查、開 PR。**Execution → Tasks** 會即時顯示進度。
7. 到 **Execution → Pull requests & merge** 檢視測試結果與 AI 審查意見（diff 在 **Code** 頁），人工核准後執行合併閘門（會先整合最新 `main` 並重跑驗證）。
8. **History → Project state** 的 Validated State 更新；所有人收到完成通知；**History → Audit log** 可追溯完整過程。

這整段流程也由自動化端對端測試 `test_e2e_ben_jimmy_bear_workflow` 覆蓋。

## 執行測試

```bash
# 後端：單元、整合、端對端、並發測試
cd backend
.venv/bin/pytest -v
.venv/bin/ruff check app tests

# 前端：型別檢查與正式建置
cd frontend
npm run typecheck
npm run build
```

測試會在暫存目錄建立獨立的 SQLite 資料庫與 Git repository，不會動到 `data/` 裡的資料。

目前共 40 個測試，涵蓋：互動教學端對端（模擬隊友走完 L0 → L5）、主要 Ben / Jimmy / Bear 流程、相容意圖、重複意圖、資訊不足的意圖與澄清、低信心衝突只要求澄清不擋人、一般性語意矛盾偵測、被否決的提案、並發核准只產生一筆 Decision、驗證失敗阻擋合併、失敗後重試、Agent 當機標記失敗、外部 Coding Agent CLI 實際執行（以假 CLI 驗證，且確認環境變數不外洩）、CLI 失敗與不可用的回報、合併前重新整合並重跑驗證、Git 合併衝突安全停止、被取代的決策無法合併、Git 遠端（clone、推分支、推 main）、背景 worker 重啟後復原、嚴格循序模式、取消的任務不能執行、受控平行 worktree 執行、LLM 結構化輸出驗證與重試、供應商失敗的回報、通知偏好、AI 用量統計、Webhook 簽章驗證與去重、WebSocket 事件、並發提交意圖。

## 專案結構

```
crowdcode/
├── backend/
│   ├── app/
│   │   ├── ai/              # LLM 供應商抽象、結構化輸出 schema、AI 角色（分析、衝突偵測、協調）
│   │   ├── agents/          # Coding Agent adapter（local workspace / Claude Code / Codex / Gemini CLI）
│   │   ├── api/routes/      # REST API（/api/v1）
│   │   ├── core/            # 設定、資料庫、安全、log、速率限制
│   │   ├── git_vcs/         # Git 操作：分支、worktree、提交、合併閘門、GitHub
│   │   ├── models/          # SQLAlchemy 資料模型
│   │   ├── services/        # 意圖引擎、共識、專案狀態、執行引擎、通知、即時推送、稽核、互動教學（tutorial.py）
│   │   ├── main.py          # FastAPI 入口與 WebSocket
│   │   └── seed.py          # 示範資料
│   ├── alembic/             # 資料庫 migration
│   └── tests/
├── frontend/
│   └── src/
│       ├── app/             # 頁面（Overview、Prompts、Conflicts、Execution、Code、History、Admin…）
│       ├── components/      # AppShell、TutorialPanel（互動教學）、AuthGate、StatusBadge…
│       └── lib/             # API client、Zustand store
├── docs/                    # 教學與實測腳本
├── data/                    # 本機執行資料（SQLite、受管 repo、worktree；不進版控）
├── docker-compose.yml
└── .env.example
```

## 外部整合與所需憑證

CrowdCode 不會假裝整合已連線：沒有憑證時，UI 會明確顯示 **Not Connected**，並使用本機替代方案。

| 整合 | 需要什麼 | 沒有憑證時 |
|---|---|---|
| OpenAI / Anthropic / Gemini | 對應的 API key（環境變數或 LLM Provision 頁面） | 使用決定性的 `local_dev` 分析器。若外部供應商呼叫失敗或回傳不符 schema，會改用 `local_dev` 並明確記錄 fallback 原因。 |
| Claude Code / Codex / Gemini CLI | 主機上安裝並登入對應 CLI | 顯示 unavailable 與原因，任務不會被標記為成功。 |
| GitHub | `GITHUB_TOKEN`（或專案層級 token）與 repository 名稱 | 使用本機受管 Git repository，完整跑分支、PR、合併流程。 |
| GitHub Webhook | `GITHUB_WEBHOOK_SECRET` | 不接收 webhook。 |

## 安全性

- JWT 驗證、伺服器端 RBAC、租戶隔離（所有查詢都檢查專案成員身分）。
- 第三方憑證以 Fernet 加密儲存，API 與 log 只出現遮罩值。
- **單一寫入者政策**：只有後端執行服務能寫入受管 repository 分支，前端不被信任。
- Coding Agent 只能在任務的獨立工作目錄內讀寫（路徑穿越防護）。
- Repository 內容、使用者 prompt、外部工具輸出一律視為不可信資料，以分隔標籤包起來再交給 LLM，其中的指令不能覆寫系統政策。
- Webhook HMAC 簽章驗證與 delivery 去重、登入 / 註冊速率限制。

詳見 [SECURITY.md](SECURITY.md)。

## 目前狀態與已知限制

**可以端對端運作：** 多人協作、意圖提交與結構化、衝突偵測與歸組、通知、討論室、AI 協調、多人核准、Decision Record、版本化專案狀態、只有核准的變更能進佇列、Coding Agent 在本機受管 repo 實際改程式碼、實際執行測試、失敗阻擋合併、PR 審核與合併閘門、合併後更新專案狀態，且有自動化端對端測試。

**已知限制（持續改善中）：**

- 離線的 `local_dev` 分析器是以規則與關鍵字為基礎，主要針對示範情境（持久化 vs. 延遲、驗證 vs. 公開存取）與一般性的語意矛盾；真正的語意理解需要設定外部 LLM。
- `local_workspace_agent` 在沒有外部 LLM 時以範本產生程式碼，適合示範與測試；要實作任意需求需設定 LLM 或外部 coding agent CLI。
- 驗證步驟目前執行 Python（`pytest`、語法、靜態安全掃描）；其他語言的 linter / 型別檢查尚未接上。
- Coding Agent 的沙箱是「獨立工作目錄 + 精簡環境變數 + 逾時」，尚未使用容器層級的隔離。
- 背景 worker 在 API 行程內以執行緒運作，佇列存在資料庫中（重啟後可復原）；目前設計為單一後端行程，多台後端同時跑 worker 需要再加上跨行程的合併鎖。
- Central Coding Agent 只支援 opencode（加上 CrowdCode 自己的備援 agent）；Claude Code、Codex、Gemini CLI 已移除。opencode 指令格式依目前的 `opencode run` 撰寫，版本更新時可能需要調整。
- 行事曆整合僅預留介面，不會自動建立會議或寄送邀請。

## 相關文件

- [docs/tutorial-html-landing-page.md](docs/tutorial-html-landing-page.md)：實測腳本，多人共同開發一個 HTML 頁面（L0 / L1 / L2 / L5），互動教學的手動版
- [ARCHITECTURE.md](ARCHITECTURE.md)：系統架構與 AI 編排設計
- [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md)：開發階段與架構決策紀錄（ADR）
- [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)：資料表設計與 ERD
- [API_SPECIFICATION.md](API_SPECIFICATION.md)：REST 與 WebSocket API
- [SECURITY.md](SECURITY.md)：安全設計
