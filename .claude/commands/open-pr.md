---
description: 把當前分支對 main 開一個 PR，接著跑 review-loop
---

把當前分支對 `main` 開一個 GitHub PR：

(0) 確認帳號：`gh api user -q .login` 必須等於
    `gh repo view --json owner -q .owner.login`。不同就停下來回報。
    不要用 `gh auth status` 判斷，多帳號時看不出哪個在作用中。
(1) 當前分支是 `main` 就停下來提醒我。
(2) `gh pr list --head <當前分支> --json number,url`：已有 PR 就回報連結，不要重開。
(3) `git fetch origin`，再看 `git log --oneline origin/main..HEAD`。
    沒有領先的 commit 就停下來，不開空 PR。
(4) 公開前檢查：`gitleaks git . --log-opts="origin/main..HEAD" --redact --no-banner`
    必須沒有發現，並確認
    `git log --format='%ae%n%ce' origin/main..HEAD | sort -u` 只有
    `@users.noreply.github.com` 結尾的地址，或 GitHub 網頁操作用的 `noreply@github.com`。
    任一項沒過就停下來，**不要 push**。
(5) 推到 origin（必要時加 `-u`）。
(6) 開 PR。body 先寫成暫存檔再用 `--body-file` 傳入，不要放進指令列：反引號會被 shell
    當成指令執行，內文提到 commit 指令也會被 hook 誤擋。
    `gh pr create --base main --head <當前分支> --title "<...>" --body-file <暫存檔>`
    - **標題用英文**：conventional commit 風格、祈使句、72 字以內。送出前自己看一次，
      出現中文就改掉。
    - **body 用繁體中文**：剛跑完 commit-ready 出場輪就重用那份 PR 說明，否則依 (3)
      的 commits 摘要改了什麼、為什麼。有對應 issue 時首行寫 `Closes #N`。
    - PR 是公開的：不寫金鑰、本機路徑、IP、email 或個人資訊。
(7) 回報 PR 連結，同一輪接著跑 `/review-loop`，不用停下來問。

標題、範圍或是否該先 rebase 有疑問時，停下來問我。
