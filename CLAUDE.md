# Project FreeLunch

An experiment: can an AI agent earn enough to pay its own bills? See
[README.md](README.md) for the goal, budget and planned architecture. There is no
application code yet; the README's architecture diagram is a plan, not the current state.

Before writing or reviewing code, read [docs/architecture.md](docs/architecture.md) (how the
code must be built) and [docs/experiment-rules.md](docs/experiment-rules.md) (limits and
accounting).

## Public repo

This repo is public, and `.claude/` is committed too. Treat every commit, PR and issue as
published.

- Never write keys, passwords, wallet addresses, server IPs, emails, real names or local
  paths into it.
- Never read or print values from `.env` or key files. If you need to check one, only check
  whether a field exists. Never ask the user to paste a key into the conversation.
- When adding a config field, update `.env.example` as well, with the field name only and
  no value.
- Report security vulnerabilities directly to the user. Do not open a public issue.

## Spending and external actions

- Before running a batch or experiment that calls a paid API, estimate the cost, ask the
  user how much credit is left, and run it only after they agree. The total allowance is
  only US$10 a month.
- Using seed capital, making payments, deploying, starting the autonomous agent, or
  exposing a service publicly: ask first, every time.
- Budget, permission and approval limits are enforced by code outside the agent. They must
  not exist only in a prompt, and the agent must not be able to change them.

## Workflow

- Never commit directly on `main`. Branch from the latest `main`.
- Commit through `/commit-ready`, open PRs through `/open-pr`, then run `/review-loop`.
- Never bypass checks with `--no-verify` or `--admin`.
- Write PR and issue titles in English and their bodies in Traditional Chinese. Write commit
  titles in English.
- Report honestly: say which tests were not run, which steps were skipped and what failed.

Run this once after a fresh clone to enable the local secret scan (requires gitleaks):

```bash
git config core.hooksPath .githooks
```
