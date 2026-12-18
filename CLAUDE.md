# Project FreeLunch

Before writing or reviewing code, read the [experiment rules](docs/experiment-rules.md)
and [architecture](docs/architecture.md). Before work that involves money or the ledger, also
read the [ledger rules](docs/ledger.md). Before writing tests, read the
[testing rules](docs/testing.md). See the [README](README.md) for the roadmap.

## Public repo

| Area | Rule |
|---|---|
| Published material | Treat every commit, PR, and issue as public, including `.claude/`. |
| Private details | Keep keys, passwords, wallet addresses, server IPs, emails, real names, and local paths out of commits, PRs, issues, and `.claude/`. |
| Local secrets | Check only whether a field exists in `.env` or key files, and never read or print values. |
| Keys in conversation | Never ask the user to paste a key. |
| New config fields | Update `.env.example` with the field name alone. |
| Security vulnerabilities | Report them directly to the user, never in public issues. |

## Spending and external actions

| Action | Rule |
|---|---|
| Batch or experiment using a paid API | Estimate the cost against the [model allowance](docs/experiment-rules.md#2-spending-limits), ask how much credit remains, and wait for approval. |
| Use seed capital, make a payment, deploy, start the autonomous agent, or expose a service publicly | Ask first every time. |
| Enforce budget, permission, and approval limits | Use code outside the agent, which must be unable to change the limits. |

## Workflow

Follow the [development workflow](docs/development-workflow.md) for phase planning and acceptance.

| Step | Rule |
|---|---|
| Related issues | Before implementing, search related issues as in the [workflow](docs/development-workflow.md#issues). |
| Branch | Branch from the latest `main` and never commit directly to it. |
| Commit and review | Use `/commit-ready`, then `/open-pr`, then `/review-loop`. |
| Checks | Never bypass them with `--no-verify` or `--admin`. |
| Titles | Write commit, PR, and issue titles in English. |
| Bodies | Write PR and issue bodies in Traditional Chinese. |
| Report | State which tests were skipped, which steps were skipped, and what failed. |

After a fresh clone, enable the local secret scan (requires gitleaks):

```bash
git config core.hooksPath .githooks
```
