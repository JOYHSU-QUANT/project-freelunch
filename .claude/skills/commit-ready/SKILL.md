---
name: commit-ready
description: project-freelunch 的 commit 前流程：公開 repo 資安檢查、測試覆蓋／審查／文件稽核、打包一次提問、simplify、ruff、pytest、中文 PR 說明，最後執行 commit。每次 commit 前都要跑（hook 會擋直接 `git commit`）。由 /review-loop 呼叫時有較輕的 loop mode。
---

# commit-ready

兩種模式：

- **Standalone mode**（預設）：完整流程，需要使用者確認的事**打包成一次提問**。
- **Loop mode**：由 `/review-loop` 呼叫（呼叫方會註明 loop mode，以及是否為「出場輪」）。
  跳過 loop 已涵蓋的關卡，**全程不提問**；例外是資安檢查，它沒過就停下回報。

`.claude/hooks/require_commit_ready.py` 會擋直接 `git commit`。最後一步寫入的 token
有效 10 分鐘，第一次 commit 失敗可以在時間內重試。流程中途不要自己 commit。

**Untracked 盲區**：`git diff HEAD` 看不到 untracked 檔案。新建檔案後立刻
`git add -N <file>`，後面的步驟才看得到它。

兩種模式都先看 `git branch --show-current`：在 `main` 上就停下來，先開分支。

## Standalone mode

### 1. Commit title

看 `git diff HEAD`，提一個英文標題：`type(scope): short imperative description`，
72 字以內，風格參考 `git log --oneline -10`。列給使用者看，可接受或修改。

### 2. 稽核（唯讀，先不改任何東西）

a. **測試覆蓋**：新增或改動的邏輯（分支、狀態轉移、錯誤處理）哪些沒有測試。
   碰到預算、帳本、權限、付款的邏輯，缺測試一律列出。
b. **Code review**：對改動跑 `/code-review medium`。純文件改動可略過。
c. **文件**：用 `git ls-files '*.md'` 比對 diff，找出過時的說明、壞掉的路徑。

### 3. 打包一次提問

三份清單各附一行說明，一次問完，並標明建議處理哪幾項。三份都空就直接到步驟 5。

### 4. 處理確認的項目

補測試（新檔立刻 `git add -N`）、修 findings、更新文件。

### 5. Simplify + lint

改動含程式碼時跑 `/simplify`，再對改動的 Python 檔跑：

```bash
git diff --name-only --diff-filter=d -z HEAD -- '*.py' | xargs -0 -r python -m ruff check --fix
```

修不掉的違規列出來，不擋流程。ruff 沒安裝就跳過並告知使用者。

### 6. 測試

`python -m pytest -q`。有失敗就貼出輸出並**停下**。專案還沒有測試時照實說
「沒有測試可跑」，不要寫成通過。

### 7. PR 說明（繁體中文）

- **問題**：修改前的錯誤行為或缺口，含觸發條件與後果。
- **修法**：改了什麼、為什麼能解決。
- **測試**：新增或修改了哪些測試，各驗證什麼。

純測試的 diff 只寫「測試」；純文件或設定的 diff 寫「改動」與「原因」即可。

### 8. 公開 repo 資安檢查

這個 repo 是公開的，`.claude/` 也會進 git。先 stage 要提交的檔案（逐一列路徑，
不用 `git add -A`），再檢查：

1. `git config core.hooksPath` 必須是 `.githooks`；不是就先
   `git config core.hooksPath .githooks`，否則 pre-commit 掃描不會跑。
2. `git diff --cached --name-only` 的每個檔案都該公開。不得包含 `.env`、
   `settings.local.json`、資料庫、log、執行紀錄或 memory 檔案。
3. 讀 staged diff，找掃描工具認不出的內容：密碼、錢包地址、伺服器 IP 或主機名、
   真實姓名、email、本機路徑、個人帳務或求職資訊。
4. 改到 `.claude/settings.json`、`.claude/hooks/`、`.githooks/` 或
   `.github/workflows/` 時，在回報中單獨點名：這些會在別人的機器或 CI 上執行指令。

有疑慮就移出 staged 並停下問使用者。回報只寫檔名、行號和類型，不印出值。

### 9. Commit

測試通過、資安檢查通過後，**分兩次工具呼叫**（hook 在指令執行前檢查 token，
串在一起會被擋）：

```bash
touch "$(git rev-parse --absolute-git-dir)/commit-ready.token"
```

```bash
git commit -m "<title>"
```

pre-commit 會檢查作者 email、禁止提交的檔名，並用 gitleaks 掃 staged diff。被擋時：

- **不用 `--no-verify`**，也不印出被標記的值。
- 是真的就從改動中移除。若那把 key 曾經 commit 或 push 過，請使用者立刻撤銷並換新，
  只刪掉檔案內容沒有用。
- 確認是誤報，才把 fingerprint 加進 `.gitleaksignore` 並註明原因，而且要告訴使用者。

## Loop mode

**中間輪**：

1. 標題自己決定。
2. 覆蓋缺口直接補測試。
3. 跳過 code review，由 review-loop 負責。
4. Simplify + lint。
5. 只跑改動範圍的測試；失敗就貼輸出並停下。
6. 跳過文件稽核與 PR 說明。
7. 資安檢查與 commit 同步驟 8、9，不可省略。

**出場輪**：跑中間輪的步驟，另外加上全量測試、直接更新過時文件，並產出涵蓋
**整個分支 diff** 的 PR 說明。
