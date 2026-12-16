# Architecture

> Status: these are the rules for code to be written in Phase 1. None of the modules below
> exist yet.

[experiment-rules.md](experiment-rules.md) says what the limits are. This document says how
the code must be built so that they hold. If the two disagree, the experiment rules win.

## Modules

All code lives in `src/freelunch/`.

| Module | Responsibility | May import |
|---|---|---|
| `ledger` | Stores money entries and control events, and computes totals | none of the others |
| `state` | Stores the agent's progress and the log of each run, and holds the run lock | none of the others |
| `llm` | Talks to a model provider: a fake one first, OpenRouter later | none of the others |
| `budget` | The budget gateway: checks limits, stop and block, reserves, calls the model, settles | `ledger`, `llm` |
| `agent` | The agent loop: reads state, decides, acts, records | `budget`, `state` |
| `admin` | Commands for a human: create the ledger, stop, resume, lift a block | `ledger` |
| `__main__` | Starts a run: reads the key, builds the modules and connects them | all except `admin` |

- Every model call goes through `budget`. Only `budget` and `__main__` may import `llm`, and
  `budget` defines the request and response types that `agent` uses.
- Only `__main__` reads the API key, and it passes the key only to the `llm` client. The key
  is never logged, stored or passed to `agent`.
- `agent` can read the remaining allowance, the stop and the block from `budget`. It has no
  way to write to the ledger, change a limit, or lift a stop or block.
- All limits, including the step, time and call timeout limits, are constants in
  `src/freelunch/budget/limits.py`. They are not read from the environment or the database,
  so changing one always takes a PR.
- The clock is set once, in `__main__`. `agent` cannot supply a time.

The first PR that adds these modules also adds a test that checks the imports in `src/`.

**Protected paths.** A PR that changes any of these needs the project owner's decision
before it is merged: `src/freelunch/budget/`, `src/freelunch/ledger/`,
`src/freelunch/admin/`, the tests for them and for the imports, model prices wherever they
are stored, the run schedule, `docs/experiment-rules.md`, this document and
`.claude/commands/review-loop.md`, which applies this rule.

### Process isolation

Inside one Python process, these boundaries prevent mistakes but cannot stop an agent that
deliberately works around them. Phase 1 with a fake model is safe that way. The gateway must
run as a separate process, and the agent's process must have no access to the key and no
write access to the ledger or to the code, **before either of these happens**:

- a real API key is connected to the agent
- the agent can execute code or write files

From then on, the step and time limits must also be enforced from outside the agent's
process.

## Starting a run

1. Take the run lock. It is an operating system file lock, so a crash releases it. If it
   cannot be taken, do not start.
2. Open the ledger and check it. If that fails, do not start.
3. Settle every reservation left open by an earlier run at its reserved amount. This is safe
   only because the lock proves that no other run is active.
4. Check the stop and the block, then start the agent.

## Money

- Store and add money as integers in micro-USD: US$1 is 1,000,000. Never use `float`.
- Prices per token can be smaller than one micro-USD. Parse prices and provider costs
  directly as `Decimal`, for example with `json.loads(..., parse_float=Decimal)`. Calculate
  the whole amount, then round once at the end.
- Round against the agent: costs, reservations and refunds of income up; income and refunds
  of costs down.
- When an amount is split across months, the parts must add up to the original. The earliest
  months take the leftover micro-dollars.
- Put the unit in the name, for example `cost_micro_usd`.

## Ledger

**Entries**

| Kind | Counts toward the spending limits | Counts toward success |
|---|---|---|
| Reservation | Until it is settled | No |
| Settlement | Yes | As a cost |
| Correction of a settlement | Only if it raises the cost | Yes |
| Credit purchase | No | No, only its fee does, as an other cost |
| Other cost, income, refund | No | Yes |
| Stop, resume, block, lift | No | No |

- A reservation is open until a settlement with the same call ID exists.
- A settlement or correction belongs to the UTC day and month of its reservation, whenever it
  is written. Other entries store the months they cover.
- A correction is a signed difference that refers to the original entry.
- The current stop and block come from the latest of these events. A lift does not change any
  total. The reason for a stop, resume or lift is required.

**Storage**

- SQLite, append-only. Triggers reject `UPDATE` and `DELETE`, and a second settlement of the
  same call is rejected, including through `INSERT OR REPLACE`. Tests prove each of these.
- Use `STRICT` tables, so that a money column cannot hold a fraction.
- Use `synchronous=FULL`, so that a committed reservation survives a power loss.
- Only `admin` creates a ledger. Opening one never creates it. A missing file, table, trigger
  or first entry means the ledger cannot be read; it never means that nothing was spent.
- Store times in UTC as ISO 8601 text in one fixed format, always with microseconds. Use
  timezone-aware datetimes everywhere.
- An entry that is dated earlier than the latest one is refused.

**One call**

1. In one `BEGIN IMMEDIATE` transaction, check the stop, block and limits and write the
   reservation. Two simultaneous calls then cannot both take the last of the budget.
2. Commit, then send the request. Nothing is sent before the commit.
3. Write the settlement. If the cost is above the reservation, write the block in the same
   transaction.

## Requests

- The caller chooses the model and the maximum output tokens. A call whose reservation is too
  large is rejected, never shortened.
- The request sends exactly the maximum output tokens and the models that the reservation
  was based on. Count input tokens with an upper bound that cannot be too low.
- Every request has a timeout.
- Nothing retries automatically, including the HTTP client. A retry is a new call with a new
  reservation.

## Errors

When money or permissions are involved, anything uncertain is a refusal.

| Situation | What happens |
|---|---|
| The ledger cannot be read, or a price is unknown | Reject the call |
| The request provably never left, for example the connection was refused | Settle at zero |
| Anything else without a usable cost: a timeout, a dropped connection, an error response, or a cost that is missing, negative, not a number, or zero for a paid model | Settle at the reserved amount |
| The actual cost is above the reservation | Record the full cost and block further calls |
| The settlement cannot be written | Log the actual cost, and refuse every further call in this run |

- Every rejected call is logged with its reason.
- Do not catch an exception unless the code handles it or raises a more specific one.
- Before a real key is connected, add a check that compares the ledger with the provider's
  own usage record. It finds costs that the steps above could not record.

## Tests

- Tests never call a real API. The fake model can succeed, time out, refuse the connection,
  leave out the cost, and cost more than was reserved.
- Tests set the clock, so they can move across day and month boundaries.
- Code in `budget` and `ledger` needs tests for at least: exactly at a limit, one micro-USD
  over it, a crash between reservation and settlement, simultaneous calls, a call that
  settles on the next UTC day or month, a cost above the reservation, a missing ledger file,
  and the stop and block surviving a restart.

## Dependencies and checks

- Python 3.12, managed with uv. `uv.lock` is committed.
- Use the standard library first. A PR that adds a runtime dependency explains why.
- CI runs ruff, mypy in strict mode on `src/`, and pytest. Do not merge unless all pass.

To set up and run the same checks locally:

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```
