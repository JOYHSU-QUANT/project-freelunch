# Architecture

[Experiment rules](experiment-rules.md) take precedence. This document defines how Phase 1
enforces them. See the [ledger rules](ledger.md) for money and the
[phase plan](plans/phase-01-agent-core.md#architecture) for diagrams.

## Modules

All modules live in `src/freelunch/`. The table covers imports between project modules.

| Module | Responsibility | May import |
|---|---|---|
| `ledger` | Money entries, control events, and totals | — |
| `state` | Progress, run log, and run lock | — |
| `llm` | Fake model first, then OpenRouter | — |
| `budget` | Limit checks, reservations, model calls, and settlements | `ledger`, `llm` |
| `agent` | Reads state, decides, acts, and records | `budget`, `state` |
| `admin` | Human commands for the ledger and controls | `ledger`, `state` |
| `__main__` | Starts runs and wires the modules | All except `admin` |

| Boundary | Rule |
|---|---|
| Model calls | Every call goes through `budget`. |
| Call types | `budget` owns the request and response types used by `agent`. |
| Agent reads | `agent` reads the remaining allowance, stop, and block through `budget`. |
| Agent limits | `agent` cannot write the ledger, change limits, lift controls, supply a time, or record income. |
| Admin commands | `admin` creates or restores the ledger, stops, resumes, lifts blocks, and settles unrecorded costs with any required block. |
| Other entries | `admin` records every entry that `budget` does not write. |
| Clock | `__main__` chooses the clock the modules use. |
| API key access | Only `__main__` reads the key, and it passes the key only to the `llm` client. |
| API key exposure | Never log or store the key, or pass it to `agent`. |
| Limits | Keep all limits, including step, time, and call timeout, in `src/freelunch/budget/limits.py`. |
| Limit changes | Changes require a PR, and environment or database values cannot override them. |
| Import test | The first PR adding these modules also tests imports in `src/`. |

### Protected paths

The project owner decides whether to merge a PR that changes any of these.

| Area | Protected paths or content |
|---|---|
| Runtime | Everything under `src/freelunch/` except `agent` |
| Tests | Tests and fixtures for those modules and the import rules |
| Money controls | Model prices and any code that writes the ledger or enforces a limit, wherever it lives |
| Schedule | The run schedule, wherever it lives |
| Checks | Any file that configures or runs a check, including those below |
| Check folders | `.github/`, `.githooks/` |
| Check files | `pyproject.toml`, `uv.lock`, `tests/test_commit_gates.py`, every `conftest.py`, and separate ruff, mypy, or pytest configuration |
| Git and secret scan | `.gitattributes`, `.gitignore`, `.gitleaks.toml`, `.gitleaksignore` |
| Workflow | Any file that sets workflow rules, including all of `.claude/`, `CLAUDE.md`, and `docs/development-workflow.md` |
| Rules | `docs/experiment-rules.md`, `docs/architecture.md`, and `docs/ledger.md` |

### Process isolation

A local fake-model run can use one process. Import rules alone cannot contain deliberate bypasses.

| Prerequisite | Before a real API key | Before the agent executes code or writes files |
|---|---|---|
| Run the gateway in a separate process | Yes | Yes |
| Deny the agent process access to the key | Yes | Yes |
| Deny the agent process write access to the ledger and code | Yes | Yes |
| Enforce step and time limits outside the agent process | Yes | Yes |
| Compare the ledger with the provider's usage records to detect unrecorded costs | Yes | — |
| Meet the [experiment's budget requirement](experiment-rules.md#4-technology) | Yes | — |

## Starting a run

```mermaid
flowchart TD
    Lock{"OS run lock acquired?"} -->|Yes| Ledger{"Ledger valid and mark matches model?"}
    Ledger -->|Yes| Clear{"Free of stop, block, and unrecorded costs?"}
    Clear -->|Yes| Recover["Settle earlier open reservations at reserved amounts"]
    Recover --> Start["Start agent"]
    Lock -->|No| Refuse["Refuse run"]
    Ledger -->|No| Refuse
    Clear -->|No| Refuse
```

An OS file lock releases on crash. Keep this order: it ensures recovery runs alone and no
actual cost is pending.

## One call

```mermaid
flowchart TD
    Check{"Stop, block, and limits clear?"} -->|No| Reject["Reject with reason"]
    Check -->|Yes| Reserve["Write reservation and commit"]
    Reserve --> Send["Send request once"]
    Send --> Settle["Write settlement and any overrun block"]
```

| Step | Rule |
|---|---|
| Check and reserve | Use one `BEGIN IMMEDIATE` transaction so two callers cannot take the same remaining budget. |
| Send | Send only after commit. |
| Later stop | A stop after commit leaves that call in flight and prevents the next one. |
| Settle | Write the settlement and any required overrun block in one transaction. |
| Shared code | `budget` and `admin` use the same `ledger` settlement operation. |

## Requests

| Area | Rule |
|---|---|
| Caller choices | The caller chooses the model and maximum output tokens. |
| Input tokens | Use a conservative upper bound. |
| Request | Send exactly the models and maximum output tokens used for the reservation. |
| Oversized reservation | Reject it without reducing the request. |
| Timeout | Require one for every request. |
| Automatic retries | Disable them, including in the HTTP client. |
| Manual retry | Treat it as a new call with a new reservation. |

## Errors

Refuse when money or permissions are uncertain.

| Situation | Result |
|---|---|
| Unreadable ledger or unknown price | Reject the call |
| Request provably never sent, e.g. connection refused | Settle at zero |
| Timeout, dropped connection, error response, or any other failure without a usable cost | Settle at the reservation |
| Missing, negative, or nonnumeric cost, or zero for a paid model | Settle at the reservation |
| Actual cost above reservation | Record full cost and block further calls |
| Settlement write fails | Refuse further calls and save the call ID and settlement amount as an [unrecorded cost](ledger.md#unrecorded-costs) |

| Handling | Rule |
|---|---|
| Rejections | `budget` returns a reason for every rejection, and `agent` writes it to the run log. |
| Exceptions | Catch them only to handle them or raise a more specific one. |

## Tests

Use a controlled clock and a fake provider. Tests never call a real API.

| Area | Required cases |
|---|---|
| Fake provider | Success, timeout, refused connection, missing cost, cost above reservation |
| Limits | Exact limit, one micro-USD over, concurrent calls |
| Calls | Crash after reservation, settlement on the next UTC day or month, cost above reservation |
| Ledger | Missing ledger, failed settlement and repair |
| Controls | Block while stopped, both controls surviving restart |
| Test/live mark | Test ledger with a real provider, live ledger with the fake model |
| Opening spend | Resume and lift refused before it, older opening spend in a restored backup |
| Replacement | Unrecorded-cost file present, interrupted replacement |

## Dependencies and checks

| Area | Rule |
|---|---|
| Environment | Use Python 3.12 with uv and commit `uv.lock`. |
| Dependencies | Prefer the standard library and justify new runtime dependencies in the PR. |
| Merge | Ruff, strict mypy on `src/`, and pytest must pass in CI. |
| Pre-commit hook tests | They skip locally without gitleaks and fail in CI without it. |

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q -rs
```
