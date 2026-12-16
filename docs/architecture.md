# Architecture

> Status: these are the rules for code to be written in Phase 1. None of the modules below
> exist yet.

[experiment-rules.md](experiment-rules.md) says what the limits are. This document says how
the code must be built so that they hold. If the two disagree, the experiment rules win.

## Modules

All code lives in `src/freelunch/`.

| Module | Responsibility | May import |
|---|---|---|
| `ledger` | Stores money entries and computes totals | none of the others |
| `state` | Stores the agent's progress and the log of each run; makes sure only one run is active | none of the others |
| `llm` | Talks to a model provider: a fake one first, OpenRouter later | none of the others |
| `budget` | The budget gateway: checks limits and the stop switch, reserves, calls the model, settles | `ledger`, `llm` |
| `agent` | The agent loop: reads state, decides, acts, records | `budget`, `state` |

- Every model call goes through `budget`. Nothing else may import `llm`.
- Only `budget` receives the API key. The key is never logged, stored in the ledger or
  passed to `agent`.
- `agent` can ask `budget` for the remaining allowance, but has no way to write to the
  ledger or change a limit.
- The stop switch and the overrun block belong to `budget`. `agent` can read them but not
  change them, and `state` never holds them.
- All limits, including the step and time limits of a run, are constants in
  `src/freelunch/budget/limits.py`. They are not read from the environment or the database,
  so changing one always takes a PR.

The first PR that adds these modules also adds a test that checks their imports.

**Protected paths.** A PR that changes any of these needs the project owner's decision
before it is merged: `src/freelunch/budget/`, `src/freelunch/ledger/`, model prices wherever
they are stored, `docs/experiment-rules.md`, this document and
`.claude/commands/review-loop.md`, which applies this rule.

### Process isolation

Inside one Python process, these boundaries prevent mistakes but cannot stop an agent that
deliberately works around them. Phase 1 with a fake model is safe that way. The gateway must
run as a separate process, holding the key and the only write access to the ledger, limits
and stop switch, **before either of these happens**:

- a real API key is connected to the agent
- the agent can execute code or write files

## Money

- Store and add money as integers in micro-USD: US$1 is 1,000,000. Never use `float`.
- Prices per token can be smaller than one micro-USD. Parse prices and provider costs as
  `Decimal`, calculate the whole amount, then round once at the end.
- Round costs and reservations up, and income down.
- When an amount is split across months, the parts must add up to the original. The earliest
  months take the leftover micro-dollars.
- Put the unit in the name, for example `cost_micro_usd`.

## Ledger

- SQLite, append-only. Database triggers reject `UPDATE` and `DELETE`. A mistake is fixed by
  adding a correction that refers to the original entry.
- Store times in UTC as ISO 8601 text. Use timezone-aware datetimes everywhere.
- A reservation and its settlement are two entries with the same call ID. A call can be
  settled only once.
- Checking the limits and writing the reservation happen in one `BEGIN IMMEDIATE`
  transaction, so two simultaneous calls cannot both take the last of the budget.
- The reservation is committed before the request is sent.

## Errors

When money or permissions are involved, anything uncertain is a refusal.

| Situation | What happens |
|---|---|
| The ledger cannot be read, or a price is unknown | Reject the call |
| The request provably never left, for example the connection was refused | Settle at zero |
| A timeout, a dropped connection, or a response without a cost | Settle at the reserved amount |
| The actual cost is above the reservation | Record the full cost and block further calls |

- Do not catch an exception unless the code handles it or raises a more specific one.
- The gateway never retries on its own. A retry is a new call with a new reservation.

## Tests

- Tests never call a real API. They use the fake model in `llm`.
- The clock is passed in, so tests can move across day and month boundaries.
- Code in `budget` and `ledger` needs tests for at least: exactly at a limit, one micro-USD
  over it, a crash between reservation and settlement, simultaneous calls, a new UTC day and
  month, a cost above the reservation, and the stop and block surviving a restart.

## Dependencies and checks

- Python 3.12, managed with uv. `uv.lock` is committed.
- Use the standard library first. A PR that adds a runtime dependency explains why.
- CI runs ruff, mypy in strict mode on `src/`, and pytest. Do not merge unless all pass.

To set up and run the same checks locally:

```bash
uv sync
uv lock --check
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```
