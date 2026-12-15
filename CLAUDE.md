# Project FreeLunch

實驗：一個 AI agent 能不能賺到足夠的錢付自己的帳單。目標、預算與規劃中的架構見
[README.md](README.md)。目前還沒有應用程式碼，README 的架構圖是計畫，不是現況。

## 公開 repo

這個 repo 是公開的，`.claude/` 也會進 git。commit、PR、issue 都視為對外發布。

- 不寫入金鑰、密碼、錢包地址、伺服器 IP、email、真實姓名或本機路徑。
- 不讀也不印出 `.env` 或金鑰檔的值；需要確認時只看欄位是否存在。
  不要請使用者把金鑰貼進對話。
- 新增設定欄位時，同步更新 `.env.example`，只放欄位名，不放值。
- 資安漏洞直接告訴使用者，不開公開 issue。

## 花錢與對外動作

- 呼叫付費 API 的批次或實驗，先估費用並問使用者剩多少額度，同意後才跑。
  每月總額度只有 US$10。
- 動用種子資金、付款、部署、啟動自主 agent、對外開放服務：每次都要先問。
- 預算、權限與核准的限制由 agent 以外的程式強制執行，不能只寫在 prompt 裡，
  也不能讓 agent 自己修改。

## 工作流程

- 不直接在 `main` 上 commit，從最新的 `main` 開分支。
- commit 走 `/commit-ready`，開 PR 走 `/open-pr`，接著跑 `/review-loop`。
- 不用 `--no-verify` 或 `--admin` 繞過檢查。
- PR 與 issue 的標題用英文，內文用繁體中文；commit 標題用英文。
- 照實回報：沒跑的測試、跳過的步驟、失敗的結果都要說。

重新 clone 後執行一次，啟用本機的金鑰掃描（需要先安裝 gitleaks）：

```bash
git config core.hooksPath .githooks
```
