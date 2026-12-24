---
name: commit-ready
description: "Pre-commit workflow for project-freelunch: public-repo security check, audit of test coverage, code and docs, one batched question, simplify, ruff, pytest, a PR description in Traditional Chinese, and finally the commit. Run it before every commit (a hook blocks direct `git commit`). Has a lighter loop mode for when /review-loop calls it."
---

# commit-ready

Two modes:

- **Standalone mode** (default): the full workflow. Everything that needs the user's
  confirmation is **batched into one question**.
- **Loop mode**: called by `/review-loop` (the caller states that it is loop mode, and whether
  this is the "exit round"). It skips the gates the loop already covers and **never asks
  questions**. The exception is the security check: if it fails, stop and report.

`.claude/hooks/require_commit_ready.py` blocks direct `git commit`. The token written in the
last step is valid for 10 minutes, so a failed first commit can be retried within that time.
Do not commit partway through the workflow.

**Untracked blind spot**: `git diff HEAD` does not show untracked files. Run
`git add -N <file>` right after creating a file so the later steps can see it.

Both modes start with `git branch --show-current`: if it is `main`, stop and create a branch
first.

## Standalone mode

### 1. Commit title

Look at `git diff HEAD` and propose an English title:
`type(scope): short imperative description`, at most 72 characters, following the style of
`git log --oneline -10`. Show it to the user, who can accept or change it.

### 2. Audit (read-only; change nothing yet)

a. **Test coverage**: which new or changed logic (branches, state transitions, error handling)
   has no tests. Always list missing tests for logic that touches the budget, ledger,
   permissions or payments.
b. **Code review**: run `/code-review medium` on the changes. May be skipped for docs-only
   changes.
c. **Docs**: compare `git ls-files '*.md'` with the diff to find outdated statements and broken
   paths.

### 3. Ask one batched question

Give each item in the three lists a one-line explanation, ask about everything at once, and
mark which items you recommend handling. If all three lists are empty, go straight to step 5.

### 4. Handle the confirmed items

Add tests (`git add -N` new files immediately), fix findings and update docs.

### 5. Simplify + lint

If the changes include code, run `/simplify`. Then always run the same checks as CI, even for
a docs-only change, because ruff also formats Python examples in Markdown:

```bash
uv lock --check
uv run ruff check --fix .
uv run ruff format .
uv run mypy
```

CI fails on any of these, so fix what they report. If uv is not installed, stop and
tell the user.

### 6. Tests

`uv run pytest -q -rs --cov --junitxml=.pytest-results.xml`, then
`uv run python -m tools.check_skips` and `uv run python -m tools.check_coverage`, as in CI.
If anything fails, including a coverage threshold or a skip check, paste the output and **stop**. List every
skipped test in the report. If the project has no
tests yet, say "no tests to run"; do not report it as a pass.

### 7. PR description (in Traditional Chinese)

Use these Chinese headings:

- **問題** (problem): the wrong behavior or gap before the change, including what triggers it
  and its consequences.
- **修法** (fix): what changed and why it solves the problem.
- **測試** (tests): which tests were added or changed and what each one verifies.

For a tests-only diff, write only 「測試」. For a docs-only or config-only diff, 「改動」
(changes) and 「原因」 (reason) are enough.

Start with one `Closes #N` or `Refs #N` line per counted issue the PR finishes or partly
finishes, as in the Issues section of
`docs/development-workflow.md`.

### 8. Public-repo security check

This repo is public, and `.claude/` is committed too. Stage the files to commit first (list
each path; do not use `git add -A`), then check:

1. `git config core.hooksPath` must be `.githooks`. If it is not, first run
   `git config core.hooksPath .githooks`; otherwise the pre-commit scan will not run.
2. Every file in `git diff --cached --name-only` should be public. The list must not include
   `.env`, `settings.local.json`, databases, logs, run records or memory files.
3. Read the staged diff for things the scanner cannot recognize: passwords, wallet addresses,
   server IPs or hostnames, real names, emails, local paths, and personal financial or
   job-search information.
4. If `.claude/settings.json`, `.claude/hooks/`, `.githooks/` or `.github/workflows/` changed,
   call it out separately in the report: these run commands on other people's machines or in CI.

If in doubt, unstage the file, stop and ask the user. Report only the file name, line number
and type, never the value.

### 9. Commit

After the tests and the security check pass, use **two separate tool calls** (the hook checks
the token before the command runs, so chaining them gets blocked):

```bash
touch "$(git rev-parse --absolute-git-dir)/commit-ready.token"
```

```bash
git commit -m "<title>"
```

The pre-commit hook checks the author email, rejects forbidden file names and scans the staged
diff with gitleaks. If it blocks the commit:

- **Never use `--no-verify`**, and never print the flagged value.
- If the finding is real, remove it from the changes. If that key was ever committed or pushed,
  ask the user to revoke and replace it immediately; deleting it from the file is not enough.
- Only if it is a confirmed false positive, add its fingerprint to `.gitleaksignore` with the
  reason, and tell the user.

## Loop mode

**Intermediate round**:

1. Choose the title yourself.
2. Add tests for coverage gaps directly.
3. Skip the code review; review-loop handles it.
4. Simplify + lint.
5. Run only the tests for the changed area with `uv run pytest -q -rs <paths>`. If any fail,
   paste the output and stop.
6. Skip the docs audit and the PR description.
7. Run the security check and commit as in steps 8 and 9. Neither may be skipped.

**Exit round**: run the intermediate round's steps, plus the full test suite and both checks
exactly as in step 6, update outdated docs directly, and write a PR description covering the
**whole branch diff**.
