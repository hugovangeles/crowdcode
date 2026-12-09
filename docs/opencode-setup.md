# 讓 CrowdCode 用你的 opencode（含公司 gateway）

這份文件同時寫給人和 AI agent。最快的兩種做法：

- **一鍵**：在 repo 根目錄跑 `scripts/setup-opencode.sh`，照提示回答即可（macOS / Linux / WSL）。
- **一句 prompt**：在 repo 根目錄打開 opencode，輸入：

  > 照 docs/opencode-setup.md 幫我把 CrowdCode 接上 opencode，每一步做完都要驗證，最後跑 doctor 給我看結果。

下面是 agent 要照做的完整步驟。

---

## 給 agent 的規則

1. **不要把任何網址、金鑰或 token 寫進 repo 裡會被 commit 的檔案。** 公司 gateway 網址只能出現在 opencode 自己的 `auth.json`，或 repo 根目錄、已被 gitignore 的 `.env`。金鑰只能放在使用者的 shell 環境變數（例如 `~/.zshrc`），不要寫進 repo 的任何檔案，也不要印出來。
2. 每一步先檢查是否已經完成，完成就跳過，不要重做。
3. 需要使用者輸入（gateway 網址、API key、登入瀏覽器）時，停下來問，不要猜。
4. 所有指令都在 repo 根目錄執行，除非另有註明。Windows 請把 `.venv/bin/` 換成 `.venv\Scripts\`。

## 步驟

### 1. 確認 opencode 已安裝

```bash
command -v opencode && opencode --version
```

沒有的話，問使用者是否要安裝：`curl -fsSL https://opencode.ai/install | bash`。
（只想讓 CrowdCode 的分析 AI 用 opencode 的設定，可以不裝；要讓 opencode 當「寫程式的 agent」就一定要裝。）

### 2. 確認公司登入（.well-known/opencode）

公司 gateway 的 provider 網址（`baseURL`）通常不在 `~/.config/opencode/opencode.json`，而是 opencode 開啟時從 `<gateway>/.well-known/opencode` 下載的。CrowdCode 現在會自動照做，前提是你登入過：

```bash
grep -l '"wellknown"' "${XDG_DATA_HOME:-$HOME/.local/share}/opencode/auth.json"
```

找不到的話，問使用者公司的 opencode 網址，然後執行 `opencode auth login <網址>`。
如果這台機器不會裝 opencode（例如伺服器），改在 `.env` 寫 `OPENCODE_WELLKNOWN_URLS=<網址>`。

### 3. 後端相依套件與資料表

```bash
cd backend
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head
cd ..
```

### 4. `.env`

```bash
[ -f .env ] || cp .env.example .env
```

確認 `.env` 裡有：

- `DEFAULT_LLM_PROVIDER=auto`：新專案在有 opencode 預設 model 時用它，沒有就用離線分析器。
- `DEFAULT_CODING_AGENT=opencode`（預設值）：新專案用 opencode 寫程式；沒裝 opencode 時自動改用 CrowdCode 自己的 agent。

### 5. API key 環境變數

公司設定通常寫成 `"apiKey": "{env:OPENAI_API_KEY}"`。列出需要哪些變數：

```bash
cd backend && .venv/bin/python -c "from app.agent_platform.opencode_config import load_layered_config; from app.agents.coding_agents import ADAPTER_REGISTRY; print(ADAPTER_REGISTRY['opencode']._needed_env(load_layered_config(None)))"; cd ..
```

每一個都要在**啟動後端的那個 shell** 裡有值（`echo ${OPENAI_API_KEY:+set}` 會印 `set`）。沒有的話請使用者自己加到 `~/.zshrc` 或 `~/.bashrc`，不要由 agent 代填金鑰。

### 6. 驗證

```bash
cd backend && .venv/bin/python -m app.opencode_doctor --ping; cd ..
```

最後一行是 `Ready: CrowdCode will use opencode's model.` 就完成。有 `[!!]` 的行照訊息修。
舊專案還停在離線分析器的話，加 `--switch-projects` 把非教學專案改成 `auto`（或在 Agent Settings 頁面手動改）。

### 7. 重啟後端

設定在後端啟動時讀取，改完要從有 API key 的 shell 重啟：

```bash
cd backend && .venv/bin/uvicorn app.main:app --port 8000
```

在 Agent Settings 頁面的「opencode」區塊會看到 `wellknown` 來源、provider 和預設 model；Coding Agent 下拉會出現 `opencode (available)`。

## 常見問題

| 症狀 | 原因與處理 |
| --- | --- |
| `providers: []`，agent 都用 `local_dev` | 沒有公司登入。做步驟 2。 |
| `wellknown ...: ConnectError` / `CERTIFICATE_VERIFY_FAILED` | 網路或公司憑證。確認 VPN；CrowdCode 用系統憑證庫（truststore），也接受 `SSL_CERT_FILE`。離線時會用上次成功下載的副本（`data/cache/`）。 |
| `not set in this shell: OPENAI_API_KEY` | 步驟 5。注意 tmux / nohup 啟動的後端只拿得到啟動當下的環境變數。 |
| opencode agent 跑起來說沒有權限或找不到 model | CrowdCode 只把 opencode 設定裡用到的變數、代理和憑證變數傳給它。用 `OPENCODE_COMMAND="opencode run -m provider/model {prompt}"` 指定 model。 |
| 想關掉自動下載 | `.env` 設 `OPENCODE_WELLKNOWN_ENABLED=false`。 |

## 運作方式（給維護者）

- `backend/app/agent_platform/opencode_config.py`：讀 opencode 的 `auth.json` 裡 `type: wellknown` 的項目，下載 `<url>/.well-known/opencode` 的 `config`（有 `remote_config` 也會套用），當作最低層設定，跟 opencode 本身的順序一樣。登入 token 只用於 `{env:...}` 代換，不寫入環境變數，也不會出現在 API 回應。下載結果記憶體快取 10 分鐘，並存一份到 `data/cache/` 供離線使用。
- 公司設定屬於「受信任」層：provider 的網址和金鑰只從使用者、公司、IT 層取，repo 裡的 `opencode.json` 只能選 model，不能改網址（既有資安規則不變）。
- `backend/app/agents/coding_agents.py` 的 `OpencodeCLIAgentAdapter`：執行 `opencode run {prompt}`，環境變數只帶基本變數、`OPENCODE_*`、代理與憑證變數，以及設定裡引用到的金鑰變數；輸出裡的金鑰會被遮掉。
- `backend/app/opencode_doctor.py`：診斷工具，setup script 也是呼叫它。
