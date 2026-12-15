---
description: review → 修 → commit-ready → 再 review，直到收斂，然後 push、判定並 squash merge
---

對這個分支的改動做以下循環，直到收斂。最多 5 輪，到上限就停下來回報。

(0) 偵測 PR：`gh pr list --head <當前分支> --json number,url`。
    有 PR 就審它的 diff；沒有就審當前分支相對 `origin/main` 的改動，含未 commit 的部分。
    當前分支是 `main` 就停下來。

(1) **審查**。先讀 memory 裡已定案的設計選擇與確認過的誤報，這些不要再報。

    視角數依 `git diff --stat` 的規模：< 300 行 2 個、300–800 行 3 個、> 800 行 5 個。
    視角池：correctness／靜默失敗／型別設計／被移除的行為／逐行。挑最貼近這次改動的，
    不要湊數。

    - 第 1 輪審整個 diff（有安裝 ECC plugin 時用 `/ecc:review-pr`，沒有就自己派審查
      子代理），並固定加派兩個不計入上面數量的視角：
      - **設計歧義**：有多種合理做法、會改動行為、或需要使用者決定的點。
      - **資安**：這個 repo 是公開的。檢查金鑰與個資外洩、權限或預算限制能否被繞過、
        外部內容造成的 prompt injection，以及 hooks 與 workflows 會執行什麼。
    - 第 2 輪起只審上一輪的修正 diff，並逐一確認上一輪的 findings 已修好。

    派子代理時，prompt 一律寫明：
    - 不執行暫存目錄裡既有的腳本；自己的腳本放在系統暫存目錄下新開的子資料夾。
    - 不改 repo 檔案，實驗性變異只在記憶體內做，結束時回報 `git status`。
    - 不讀也不輸出 `.env` 或任何金鑰的值。

    子代理的結論互相矛盾時，自己跑一次確認。子代理回報被擋下的動作，不替它執行，
    轉告使用者。

(2) **打包提問**：需要使用者決定的問題一次問完，附上建議，等回覆後再繼續。

(3) **修正**確定性的問題。
    - 修之前先掃同型問題：把問題抽象成「違反了什麼不變量」，搜尋整個 repo 的同類寫法，
      逐一確認後放進同一個 commit。
    - PR 範圍外的小修，同時符合四個條件就直接修：約 20 行以內、在已觸碰的檔案或同一
      概念內、不改行為契約、不需使用者決定。其餘依 (6) 處理。
    - commit 前自審這一輪的修正 diff，確認沒有引入新問題。

(4) 用 `commit-ready`（**loop mode**）提交這一輪的修正，然後回到 (1)。

(5) **出場檢查**：某一輪沒有 Critical／Important 問題時，對整個分支再跑一次全量多視角
    審查。有新的 Critical／Important 就回到 (2)，計入輪數。乾淨後以「出場輪」呼叫
    commit-ready；沒有改動要提交時，仍要跑全量測試並產出 PR 說明。

(6) **交付**（只在出場輪做，中間輪不 push）：
    - 帳號：`gh api user -q .login` 必須等於 `gh repo view --json owner -q .owner.login`，
      不同就停下來回報。
    - 公開前檢查：照 `/open-pr` 的 (4) 再跑一次，沒過就不 push。
    - Push 一次。沒有 PR 時到此為止並回報。
    - 用 `gh pr edit <n> --body` 更新 PR 說明；原 body 有實質內容就合併，不要整段覆蓋。
    - Follow-up 分級：
      - 行為缺陷（錯誤結果、靜默失敗）一項一張 issue。
      - **資安漏洞不開公開 issue**，直接回報使用者。
      - 改善、重構、測試債只有下一輪會做的才彙整成一張「Follow-ups from PR #N」。
      - 觀察題與已知取捨記 memory，不開 issue。
      - 開之前先 `gh issue list --search` 查重。標題英文、body 繁中，寫出處、現況、
        為什麼值得處理、驗收條件。

(7) **merge 就緒判定**。每一條都要有指令輸出佐證，而且當下重查，不沿用舊結果：
    - 是收斂，不是撞到 5 輪上限。
    - `git status --short` 為空，沒有未推的 commit。
    - 全量測試通過（引用出場輪的數字；沒有測試就照實寫「無測試」）。
    - `gh pr checks <n>` 全綠。pending 不算通過；一個 check 都沒有也不算通過。
    - `gh pr view <n> --json mergeable,mergeStateStatus` 可併。剛 push 完可能是
      UNKNOWN，隔幾秒重查。
    - PR body 描述的是現在的 HEAD。
    - 沒有未決的問題。

    輸出一張表（判準｜實測值｜通過與否）和結論：**可以 merge**／**有阻塞項**（附解法）／
    **需要你決定**。

(8) **merge 與收尾**：只有結論是「可以 merge」才做，其他情況停下來。
    1. `gh pr merge <n> --squash --delete-branch --match-head-commit <HEAD SHA>`。
       不用 `--admin` 繞過檢查。
    2. 確認對應的 issue 已由 `Closes #N` 關閉；沒關就關掉，並附上 merge commit。
    3. 本機切回 `main`，`git pull --ff-only`，確認分支內容都已進 `main` 後刪除本機分支。

    merge 不等於部署。部署、花錢或啟動 agent 都要另外問使用者。
