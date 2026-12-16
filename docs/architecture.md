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
| `admin` | Commands for a human: create or restore the ledger, stop, resume, lift a block, write the settlement and block for an unrecorded cost, and record every entry that `budget` does not write | `ledger`, `state` |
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
- `__main__` chooses the clock that the modules use. `agent` cannot supply a time or record
  income.

The first PR that adds these modules also adds a test that checks the imports in `src/`.

**Protected paths.** A PR that changes any of these needs the project owner's decision
before it is merged:

- everything in `src/freelunch/` except `agent`, and the tests of those modules and of the
  imports, with their fixtures
- model prices, the run schedule, and any code that writes the ledger or enforces a limit,
  wherever they are
- any file that configures or runs a check, or sets the workflow rules: `.github/`,
  `.githooks/`, all of `.claude/`, `CLAUDE.md`, `.gitattributes`, `.gitignore`,
  `.gitleaks.toml`, `.gitleaksignore`, `pyproject.toml`, `uv.lock`,
  `tests/test_commit_gates.py`, every `conftest.py`, and any separate configuration file for
  ruff, mypy or pytest
- `docs/experiment-rules.md` and this document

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
2. Open the ledger and check it, including that its test or live mark matches the model. If
   that fails, do not start.
3. If there is a stop, a block or an unrecorded cost (see [Errors](#errors)), do not start.
4. Settle every reservation left open by an earlier run at its reserved amount. This is safe
   only because the lock proves that no other run is active, and step 3 that no actual cost
   is waiting to be recorded.
5. Start the agent.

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
| Opening spend | Yes, in its UTC day and month | As a cost |
| Reservation | Until it is settled | No |
| Settlement | Yes | As a cost |
| Correction of a settlement | Only if it raises the cost | Yes |
| Correction of an other cost, income or refund | No | Yes |
| Credit purchase | No | No, only its fee does, as an other cost |
| Other cost, income, refund | No | Yes |
| Created or restored, stop, resume, block, lift | No | No |

- A reservation is open until a settlement with the same call ID exists.
- A settlement or correction belongs to the UTC day and month of its reservation, whenever it
  is written. Other entries store the months they cover.
- A correction is a signed difference that refers to the original entry and counts in the same
  months. Only a settlement, other cost, income or refund can be corrected. If a correction
  is itself wrong, add another one to the original entry.
- The stop and the block are separate. The latest stop or resume decides the stop; the latest
  block or lift decides the block. Neither changes the other, or any total. A stop, resume
  or lift needs a reason.

**Storage**

- SQLite, append-only. Triggers reject `UPDATE`, `DELETE`, and any insert that would replace
  an existing row or settle a call twice, including `INSERT OR REPLACE`. Tests prove each of
  these.
- Use `STRICT` tables, so that a money column cannot hold a fraction.
- Use `synchronous=FULL`, so that a committed reservation survives a power loss.
- Only `admin` creates a ledger, and its file name must end in `.db`, which git ignores and the
  pre-commit hook blocks. Opening a ledger never creates it. A missing file, table, trigger,
  first entry, or test or live mark means the ledger cannot be read; it never means that
  nothing was spent.
- Store times in UTC as ISO 8601 text in one fixed format, always with microseconds. Use
  timezone-aware datetimes everywhere.
- Every entry stores when it was written, read from the clock inside the transaction. If that
  is earlier than the latest entry, the insert is refused.

**A new or restored ledger**

These rules apply to the first ledger, to one that replaces a lost or damaged ledger, and to a
restored backup.

- Only `admin` creates or restores a ledger, while holding the run lock. Never copy a backup
  into place by hand.
- `admin` prepares the ledger under a temporary name. In one transaction it writes a
  "created or restored" entry, a stop and a block, because a lost ledger may have had either.
- Creating or restoring never overwrites or deletes a file. Before the prepared ledger gets its final name,
  `admin` renames whatever is left of the old one: the ledger, its SQLite companion files and
  its unrecorded-cost file. Git must still ignore the new names. If this is interrupted, no
  ledger has the final name, so no run can start, and the command can be repeated.
- `admin` refuses to resume or lift until an opening spend has been recorded after the latest
  "created or restored" entry. One from before a restore does not count.
- For the opening spend, a human enters the provider's totals for the current UTC month and for
  today, plus any cost in the renamed unrecorded-cost file that those totals do not include.
  `admin` shows that file's contents. A total may be zero, but it must be entered.
- `admin` subtracts what the ledger already counts for the same month and day, including open
  reservations, and stores the differences as one entry: an amount for the month, and how much
  of it is today's. Neither is below zero, and the month's amount is at least today's. An
  opening spend that was too low is fixed by entering the correct totals again.
- The human then ends the stop and the block separately, each with a reason, after checking
  why the old ledger was stopped or blocked, if it was.
- Other costs, income and refunds that were lost are entered again, for every month. Model
  costs lost from earlier months are entered as other costs. Until this is done, success cannot
  be judged for those months.
- A ledger is marked as test or live when it is created, and that cannot change. Runs with the
  fake model use only a test ledger, and runs with a real provider only a live one. Test
  ledgers follow the same rules, but never count toward the experiment.

**One call**

1. In one `BEGIN IMMEDIATE` transaction, check the stop, block and limits and write the
   reservation. Two simultaneous calls then cannot both take the last of the budget.
2. Commit, then send the request. Nothing is sent before the commit. A stop that arrives
   after the commit does not cancel this call, but prevents the next one.
3. Write the settlement. If the cost is above the reservation, write the block in the same
   transaction. `ledger` provides this as one operation, so `budget` and `admin` cannot differ.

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
| The settlement cannot be written | Refuse every further call, and save the call ID and the amount to settle as an unrecorded cost |

- Unrecorded costs go to a file next to the ledger, one line per call, and are only appended.
  Its name starts with the ledger's file name, so git ignores it too. No run starts while
  that file exists.
- To clear it while its ledger is still in use, a human runs an `admin` command that takes the
  run lock and settles each call as in a normal call, with any block in the same transaction,
  then removes the file. A call already settled at the same amount is skipped, so the command
  can be repeated safely.
- Each line ends with a checksum, so a partly written line is recognized. If a line is damaged,
  or does not match an open reservation or an equal settlement, the command stops and keeps
  the file. The human then gives it the call ID and the correct amount. It settles an open
  call, or corrects a settled one, and writes a block if the cost is above the reservation.
- If the ledger itself is replaced or restored, this command is not used. The file is renamed
  with the old ledger, and its costs go into the opening spend (see [Ledger](#ledger)).
- Every rejected call is logged with its reason.
- Do not catch an exception unless the code handles it or raises a more specific one.
- Before a real key is connected, add a check that compares the ledger with the provider's
  own usage record. It finds costs that the steps above could not record.

## Tests

- Tests never call a real API. The fake model can succeed, time out, refuse the connection,
  leave out the cost, and cost more than was reserved.
- Tests set the clock, so they can move across day and month boundaries.
- Code in `budget`, `ledger` and `admin` needs tests for at least:
  - exactly at a limit, and one micro-USD over it
  - simultaneous calls
  - a crash between reservation and settlement
  - a call that settles on the next UTC day or month
  - a cost above the reservation
  - a missing ledger file
  - a settlement that cannot be written, and its recovery
  - a block during a stop, and the stop and block surviving a restart
  - a new ledger that can neither resume nor lift without its opening spend
  - a restored backup that already has an old opening spend
  - a replaced ledger with an unrecorded-cost file, and a replacement that is interrupted
  - a test ledger with a real provider, and a live ledger with the fake model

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
uv run pytest -q -rs
```

The tests of the pre-commit hook need gitleaks. Without it they are skipped locally and fail
in CI.
