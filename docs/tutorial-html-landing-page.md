# 實測腳本：多人共同開發一個 HTML 頁面

這份腳本帶你用四個示範帳號（Ben、Jimmy、Bear、Olivia）一起改同一個 landing page，依序讓 CrowdCode 在 **L0、L1、L2、L5** 各抓到至少一次衝突。手動照做一輪約 40 分鐘。

> **想先快速看一遍？** 登入後在 Overview 頁按「Start tutorial」。app 內的互動教學走的是同一個情境，但 Jimmy、Bear、Olivia 由系統扮演，會自己送需求、投票、review PR，並對你的每個動作給回饋，約 10 分鐘。下面「先知道的限制」裡的三件事（prompt 要英文、要有 `app.js`、L5 要手動造衝突）在互動教學裡都會自動處理。
>
> 這份文件適合想**自己操作每一步**、或要用真實的本機 repo 驗證行為的人。

## 先知道的限制（沒接 LLM key 的現況）

沒接 LLM key 時，專案的 LLM provider 是 `local_dev`：所有判斷都是寫死的英文規則，coding agent 只會套範本。這會直接影響測試怎麼設計：

- **prompt 必須用英文。** 本地分析器只切英文字（`[a-z0-9_]+`），中文 prompt 會被當成「資訊不足」，intent 直接退回 Draft。
- **L0 只比對專案規則與已核准的決策**，不會比對別人的 prompt；提示只顯示在輸入框，不會記成衝突，所以 Analytics 的 L0 永遠是 0。
- **L1 語意衝突只認得「must X」對「must not X」這種句型**（另有延遲 vs 同步寫入、需登入 vs 公開兩組關鍵字）。換句話說，衝突要寫得很直白才抓得到。
- **L2 足跡只掃程式檔，不掃 `.html` 和 `.css`。** 所以測試 repo 一定要有一個 `app.js`，而且每個區塊有自己的函式（`setupHeader()` 等），L2 才有東西可以比。
- **L3、L4 沒有偵測器。** 程式碼裡只有 L0、L1、L2 會產生衝突紀錄，L5 來自合併時的 git 衝突。
- **coding agent 不會改 `index.html`。** 範本只會新增 `src/decision_dec_00X.py` 和對應的 pytest 檔，所以 L5 要靠手動在 `main` 上做一個衝突 commit 來模擬。

## 準備（約 10 分鐘）

### 1. 建測試 repo

在終端機貼上這一整段。舊版 git（2.28 以前）不支援 `git init -b`，所以用 `checkout -b main`。

```bash
mkdir -p ~/Desktop/crowdcode-html-test && cd ~/Desktop/crowdcode-html-test
git init && git checkout -b main
cat > index.html <<'EOF'
<!DOCTYPE html>
<html lang="zh-Hant">
<head><meta charset="utf-8"><title>CrowdCode Landing Page</title><link rel="stylesheet" href="style.css"></head>
<body>
  <header id="site-header"><img src="logo.png" alt="logo" class="logo"><h1 class="title">CrowdCode</h1></header>
  <section id="hero"><h2 class="headline">Align intent before you write code</h2><button id="cta">Get started</button></section>
  <section id="newsletter"><div id="newsletter-popup" hidden>Subscribe to our newsletter</div></section>
  <footer id="site-footer"><p>&copy; 2026 CrowdCode</p></footer>
  <script src="app.js"></script>
</body>
</html>
EOF
cat > style.css <<'EOF'
#site-header { background: #ffffff; color: #111111; display: flex; gap: 1rem; }
.headline { font-size: 2rem; }
#site-footer { padding: 1rem; color: #666666; }
EOF
cat > app.js <<'EOF'
// Landing page behaviour. Each section has its own setup function.
function setupHeader() {
  const header = document.getElementById("site-header");
  header.dataset.ready = "true";
}

function setupHero() {
  const cta = document.getElementById("cta");
  cta.addEventListener("click", () => window.scrollTo(0, 600));
}

function setupNewsletter() {
  const popup = document.getElementById("newsletter-popup");
  popup.hidden = true;
}

function setupFooter() {
  const footer = document.getElementById("site-footer");
  footer.dataset.year = String(new Date().getFullYear());
}

setupHeader();
setupHero();
setupNewsletter();
setupFooter();
EOF
git add . && git commit -m "Initial landing page"
```

通過條件：`git status` 顯示乾淨、`git branch` 只有 `main`。資料夾有未 commit 的變更時，CrowdCode 會拒絕連接。

### 2. 建專案並連 repo（Ben）

1. 開 http://localhost:3000 ，用 `ben` / `crowdcode-demo-password` 登入。
2. 左上專案切換器選「New project」，名稱填 `HTML Landing Test`，組織選 CrowdCode Labs。
3. 第二步連 repo 選「Local folder」，路徑填測試資料夾的**絕對路徑**（例如 `/Users/<你的帳號>/Desktop/crowdcode-html-test`），分支 `main`。
4. 到 **Code** 頁，確認看得到 `index.html`、`style.css`、`app.js`。

### 3. 加成員（Ben，Team 頁）

| 帳號 | 顯示名稱 | 專案角色 | 在測試裡扮演 |
|---|---|---|---|
| `ben` | Ben Chen | project_admin、product_owner、developer（建專案自動取得） | 專案負責人，負責核准與合併 |
| `jimmy` | Jimmy Lin | developer | 前端工程師 |
| `bear` | Bear Wang | product_owner、developer | 產品負責人，可投票與核准 |
| `observer` | Olivia Guest | observer | 旁觀者，只能看 |

密碼都是 `crowdcode-demo-password`。Olivia 的登入帳號是 `observer`，不是 olivia。可以開四個瀏覽器視窗（或一般視窗加無痕視窗輪流）各登入一個人，也可以用側邊欄底部的「Switch Demo Persona」切換身分。記得每個人都把專案切到 HTML Landing Test。

### 4. 設專案規則（Ben，Settings 頁）

在 Project rule 填入下面這一行並儲存，L0 會拿它來比對：

```
- The page must not load external scripts from a CDN.
```

Conflict sensitivity 保持預設的 `balanced`，Execution mode 保持 `Strict sequential`。

## 測試步驟：送 prompt（約 15 分鐘）

全部在 **Prompts** 頁輸入。順序很重要：衝突編號與決策編號是依建立順序配的，照這個順序做，編號會跟表上一樣。prompt 請整句複製，不要改字，因為本地規則是看關鍵字的。

| # | 誰 | 要測什麼 | 輸入的 prompt | 預期階段 | 畫面上看什麼，怎麼算通過 |
|---|---|---|---|---|---|
| 1 | Jimmy | 違反專案規則（只打字，不送出） | `The page must load external scripts from a CDN for an image carousel.` | L0 | 停手約一秒後，輸入框下出現黃色「L0 check」提示：May violate the project rule。看完把文字清掉，不要送出。 |
| 2 | Ben | 相容的需求 A | `Add a contact form with name and email fields to the site footer.` | 無衝突 | intent 狀態 Ready。展開 Impact footprint (L2)，會看到 `app.js` 與 `setupFooter`。 |
| 3 | Jimmy | 相容的需求 B | `Change the site header background colour to dark blue and make the title text white.` | 無衝突 | Ready，Conflicts 頁沒有新增。足跡是 `setupHeader`，跟步驟 2 不重疊。 |
| 4 | Bear | 重複的需求（跟步驟 2 幾乎一樣） | `Add a contact form with name, email and message fields to the site footer.` | L1 重複 + L2 | Bear 收到「Possible duplicate」通知，intent 仍是 Ready。同時 Conflicts 頁出現 **CONFLICT #001**，L2、Resource Conflict、Needs Clarification，標題「Both intents change footer」。兩個都出現才算通過。 |
| 5 | Jimmy | 語意衝突的第一方 | `The newsletter popup must open automatically when the page loads.` | 無衝突 | 這時還是 Ready，因為還沒有對立的一方。 |
| 6 | Bear | 語意衝突的第二方 | `The newsletter popup must not open automatically when the page loads; show a subscribe button instead.` | L1 | **CONFLICT #002**，L1、Business Logic Conflict、In Discussion、Medium。步驟 5 與 6 兩個 intent 都變 Conflict Detected。討論室有 AI Facilitator 開場訊息與 A/B/C 三個選項（C 是推薦）。 |
| 7 | Bear | 改到同一區塊（跟步驟 3 都是 header） | `Add a search box to the site header next to the logo.` | L2 | intent Ready（不擋人），但出現 **CONFLICT #003**，L2、Resource Conflict、Medium，標題「Both intents change header」。討論室訊息寫「caught at L2 (impact footprint), before any code was written」，並列出共用的 `setupHeader`。 |
| 8 | Olivia | 旁觀者不能提需求 | `Make the hero headline bigger on the landing page.` | 權限 | 送不出去，後端回 403「Requires one of roles」。如果介面直接把輸入框藏起來，也算通過。 |
| 9 | Ben | 中文 prompt（驗證限制） | `改成深色模式，頁尾加上社群連結` | 無 | 在沒接 key 時會變 Draft，要求補充資訊。這是預期中的限制，不是通過項目。 |

做完這段，Conflicts 頁應該剛好有三筆：#001 L2、#002 L1、#003 L2。語意衝突那對也會重疊 `setupNewsletter`，但系統會跳過已在 L1 衝突裡的 intent，所以不會多一筆 L2，這也是預期行為。

## 核准、執行與 L5 合併衝突模擬（約 15 分鐘）

1. **解決 L1 衝突（Jimmy、Bear）。** 到 Conflicts 頁打開 CONFLICT #002，兩人都在 Option C 按 Approve。通過條件：Jimmy 投完時顯示還缺 product_owner 與另一位當事人；Bear 投完後提案變 Approved，產生 **DEC-001**。
2. **直接核准相容需求（Ben）。** 回 Prompts 頁，在步驟 2 的 footer 需求按 Approve。通過條件：產生 **DEC-002**。
3. **派工（Ben）。** 到 History → Decisions，對 DEC-002 按「Execute via Central Coding Agent」。通過條件：Execution → Tasks 的任務走到 Awaiting Merge，Execution → Pull requests & merge 出現 PR #1，merge gate 為 passed。
4. **看 agent 改了什麼。** PR #1 的檔案只有 `src/decision_dec_002.py` 與 `tests/test_dec_002.py`，`index.html` 沒有被改。這是沒接 key 時的正常結果。
5. **審核並合併 PR #1。** Bear 按 Approve PR，Ben 按 Execute Merge Gate。通過條件：PR 變 Merged，在測試資料夾跑 `git log --oneline` 會看到「Merge PR #1」。
6. **準備 L5（Ben）。** 在 Prompts 頁核准步驟 3 的 header 需求（產生 **DEC-003**），再照步驟 3 派工，等 PR #2 進入 Awaiting Merge。先不要合併。
7. **在 main 上製造衝突。** 模擬有人繞過 CrowdCode 直接改了同一個檔：

   ```bash
   cd ~/Desktop/crowdcode-html-test && mkdir -p src && printf '# edited directly on main\nVALUE = 1\n' > src/decision_dec_003.py && git add . && git commit -m "Direct edit on main"
   ```

8. **合併 PR #2，預期被擋（L5）。** Bear 按 Approve PR，Ben 按 Execute Merge Gate。通過條件：畫面顯示「Merge stopped: Git conflict in src/decision_dec_003.py. Nothing was overwritten」；PR 狀態變 Conflict；任務變 Requires Human Input；測試資料夾的 `git status` 仍然乾淨，main 沒有被改壞。

注意：步驟 7 的檔名要跟 PR #2 的決策編號一致。若你的決策編號不是 DEC-003，就把檔名換成 `src/decision_dec_<編號>.py`（例如 DEC-004 用 `decision_dec_004.py`）。

## 最後對帳：History → Analytics

用 Ben 打開 History → Analytics，「conflicts by stage」應該是下面這組數字。全部對上就代表這輪實測通過。

| 階段 | 預期數量 | 來源 |
|---|---|---|
| L0 Draft | 0 | L0 只顯示提示、不記錄，所以永遠是 0（步驟 1 有看到提示就算通過） |
| L1 Intent submit | 1 | CONFLICT #002 電子報彈窗 |
| L2 Footprint | 2 | CONFLICT #001 footer、#003 header |
| L3 Plan | 0 | 目前沒有偵測器 |
| L4 Executing | 0 | 目前沒有偵測器 |
| L5 Merge | 1 | PR #2 的 git 衝突 |

總共 4 筆，其中 3 筆在寫程式前就被抓到，shift-left ratio 為 0.75（畫面顯示 75%）。

## 接上 Claude API key 後的差別

接法：在 **LLM Provision** 頁的 Anthropic 欄位貼上 key（會加密儲存），再到 **AI agents** 頁把 LLM provider 改成 Anthropic Claude。設定是以專案為單位，建議另建一個專案重跑同一份腳本，兩邊結果可以直接對照。（app 內的互動教學固定使用本地規則，不受這個設定影響。）

| 階段 | 現在（local_dev 規則） | 接上 Claude key 之後 |
|---|---|---|
| L0 草稿提示 | 規則比對 must / must not | **不變**。L0 的程式完全沒有呼叫 LLM |
| L1 分析與語意衝突 | 只懂英文關鍵字；中文變 Draft；選項是固定的 A/B/C | Claude 讀懂意思：中文可用；「一進頁面就彈訂閱窗」對「不要打擾訪客」這種沒有 must not 的衝突也抓得到；選項與理由是針對這個頁面寫的 |
| 討論室 Facilitator | 固定範本回覆 | Claude 依討論內容回覆與摘要 |
| L2 足跡 | 關鍵字 grep，不掃 .html、.css | **大致不變**。足跡探勘仍是本地規則，只是 Claude 猜的檔名會多提供幾個關鍵字 |
| L3 實作計畫 | 固定寫「新增 src/decision_*.py」 | Claude 會列出真正要改的檔（例如 index.html）；仍然沒有 L3 衝突偵測 |
| L4 寫程式 | 範本，不碰 index.html | Claude 產生完整檔案內容，會真的改 index.html。但它的系統提示寫「Python repository」，可能順便加 pytest 檔；驗證只跑 Python，HTML 寫壞不會被擋 |
| L5 合併 | 只能手動模擬 | 會自然發生：兩個決策都改 header 那幾行，先把兩個都派工、再依序合併，第二個會卡在 git 衝突。因為 Awaiting Merge 不占用執行槽，第二個任務會從還沒合併的 main 開分支 |
| 成本 | 0 | 每個 intent 至少 2 次呼叫，執行另加計畫、寫程式、審查。Analytics 會算出台幣成本；單一 intent 用到預算上限（預設 100 元）後會停止呼叫 Claude，改回本地規則 |

接上 key 後結果不再固定，判定通過時看「關係類型」（重複、衝突、相容）是否符合，不要對標題或信心分數。另外，AI agents 頁的 Claude Code adapter 若顯示 unavailable，代表後端的 PATH 裡找不到 `claude` 指令。

## 自動化驗證

同一個情境由後端測試 `backend/tests/test_tutorial.py` 覆蓋：它用互動教學的「Do it for me」逐步走完，並檢查衝突階段（L1=1、L2=2、L5=1）、shift-left ratio 0.75、PR #1 合併、PR #2 卡在 git 衝突且 `main` 保持乾淨。
