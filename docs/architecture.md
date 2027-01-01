# Architecture

[Experiment rules](experiment-rules.md) take precedence. This document defines how Phase 1
enforces them. See the [ledger rules](ledger.md) for money and the
[phase plan](plans/phase-01-agent-core.md#architecture) for diagrams.

## Modules

All modules live in `src/freelunch/`. The table covers imports between project modules.

| Module | Responsibility | May import |
|---|---|---|
| `ledger` | Money entries, control events, totals, and the unrecorded-cost file format | — |
| `state` | Progress, run log, and run lock | — |
| `llm` | Fake model first, then OpenRouter | — |
| `clock` | Clock interface, UTC clock, monotonic clock, and the text format for times | — |
| `budget` | Approved models and prices, limit checks, reservations, model calls, and settlements | `ledger`, `llm` |
| `agent` | Reads state, decides, acts, and records | `budget`, `state` |
| `admin` | Human commands for the ledger and controls | `ledger`, `state` |
| `__main__` | Starts runs and wires the modules | All except `admin` |

| Boundary | Rule |
|---|---|
| Model calls | Every call goes through `budget`. |
| Call types | `budget` owns the request and response types used by `agent`. |
| Agent reads | `agent` reads the remaining allowance, stop, and block through `budget`. |
| Agent restrictions | `agent` cannot write the ledger, change limits, lift controls, supply a time, or record income. |
| Admin commands | `admin` creates, backs up, replaces, or restores the ledger, stops, resumes, blocks, lifts blocks, and settles unrecorded costs with any required block. |
| Admin interface | A human runs `python -m freelunch.admin <command> <ledger name>` from the repo root and gives every input as an argument. Every command needs an explicit ledger name. |
| Amounts | Humans type USD as ASCII decimal text that fully matches `[0-9]+(\.[0-9]{1,6})?`, e.g. `--month-total-usd 12.34`, up to and including US$1,000,000. `admin` converts it exactly to micro-USD through `Decimal` and never rounds it. |
| Corrections | Humans type the corrected amount, never a signed difference. `admin` subtracts the original entry plus all its earlier corrections. |
| Choosing an entry | Without an entry number, refund and correct list every entry they accept with its number and current amount. Without a call ID, settle lists the open calls. |
| Show first | A command run without its amounts or other inputs shows what it would use, including the UTC date, and exits without writing. A repair has no inputs and always needs a terminal. It shows every line, then asks, or exits if a line needs a human. A backup has no inputs and writes at once. |
| Confirmation | Except for stop and backup, `admin` shows the entry and the UTC date, and for opening spend each amount before and after it was raised, then writes only if the human types exactly `yes`. |
| No confirmation | Any other answer, an interrupt, or the end of input writes nothing and exits with an error. |
| Shown controls | Except for a stop with its reason and a backup, `admin` also shows, for an existing ledger, every stop since the last resume and every block since the last lift, with each overrun's call and amounts, because one resume or lift ends them all. |
| Unchanged state | After the confirmation, `admin` reads the state again under its locks and writes only if everything it showed, including the UTC date, is still the same. Create, replace, and restore hold their locks from the start instead, and check the date again. |
| Exit status | It is 0 only if the command wrote what it was asked to, so a stop without a reason never looks like a success. |
| Reason text | `admin` escapes what is not valid text, such as undecodable bytes on Linux, so it never prevents a stop. |
| Shown text | `admin` escapes every character that is not printable, so text from a damaged file cannot hide or forge a line. |
| Terminal | Except for stop and backup, `admin` refuses to write unless stdin and stdout are an interactive terminal, which guards against piped input by mistake. |
| Terminal limit | A pseudo-terminal, or `NUL` on Windows, gets past the check, so [process isolation](#process-isolation) is the real boundary. |
| Terminal in tests | Tests replace the check only through a parameter of the Python entry function, never through an environment variable, argument, or config value. |
| Stop | Writes at once with its reason, without the run lock or a confirmation, because it is the emergency control. It takes the admin lock like every `admin` write and refuses at once while another `admin` command holds it. |
| Stop with a late clock | A clock behind the latest entry refuses a stop like any write, and the error says to run stop again once the clock has passed it. |
| Wrong folder | A missing ledger error shows the resolved path, so a stop run from the wrong folder is obvious. |
| Stop refused | When another `admin` command holds the admin lock, even one that is still creating the ledger, stop says so and asks the human to finish or end that command, then run stop again. |
| Locks | `state` locks `<name>.db.lock`, and `admin` writes lock `<name>.db.admin-lock`, both without waiting, with `msvcrt.locking` and `LK_NBLCK` on byte 0 on Windows and `fcntl.flock` with `LOCK_EX` and `LOCK_NB` elsewhere, so a held lock refuses at once. Each file stays open while its lock is held and is never deleted, moved, or archived. |
| Other entries | `admin` records every entry that `budget` does not write. |
| Clock module | Every module may import `clock`, which imports nothing. |
| Clock | `__main__` and `admin` each choose the clock for the modules they use. |
| API key access | Only `__main__` reads the key. |
| API key use | `__main__` passes the key only to the `llm` client. |
| API key exposure | Never log or store the key, or pass it to `agent`. |
| Limits | Keep all limits, including step, time, and call timeout, in `src/freelunch/budget/limits.py`. |
| Limit changes | Every change requires a PR. |
| Limit overrides | Environment and database values cannot override limits. |
| Run object | `__main__` gives `agent` one `Run` of `budget` for each run, which offers only the next step and its call. |
| Step permission | `agent` gets permission from `budget` before each step, including steps without a model call. |
| Permission granted | It returns the month's and the day's remaining allowance, and only if the run has time left and the ledger would allow the cheapest possible call. In the last 120 seconds a step can begin, but its call is refused. |
| Permission refused | It gives the same [reasons](#rejection-reasons) as a call, and the run ends. |
| Calls in a step | A step allows one call, and a rejected call uses it up. |
| Step and time limits | `budget` counts from zero for each run and refuses steps and calls past either limit. |
| Run time | The monotonic clock measures it, so a change of the system time cannot extend a run. |
| Remaining time | `budget` refuses a call whose full timeout does not fit in the remaining run time. |
| Waiting for the ledger | It counts as run time, so `budget` checks the time again once it has locked the ledger. If it cannot lock it, the reason is `ledger_busy`, even if the time ran out meanwhile. |
| Import test | `tests/test_imports.py` finds every module in `src/freelunch/` and checks its imports against this table. |
| Agent names | It also fails if `agent` names anything with `gateway` or `limits`, uses a private attribute, or calls `getattr`, `setattr`, or `vars`, which could pass or change the step and time limits. |
| New modules | A module missing from this table fails the import test. |
| Dynamic imports | Code in `src/freelunch/` never uses `importlib`, `runpy`, `pkgutil`, `builtins`, `__import__`, `__builtins__`, `exec`, `eval`, `sys.modules`, or a bare `import freelunch`. |
| Package root | `src/freelunch/__init__.py` imports no project module. |

### Protected paths

A PR that changes any of these needs the project owner's decision before it is merged.

| Area | Protected paths or content |
|---|---|
| Runtime | Everything under `src/freelunch/` except `agent` |
| Tests | Tests and fixtures for the protected runtime modules and the import rules |
| Money controls | Approved models, model prices, and any code that writes the ledger or enforces a limit, wherever it lives |
| Schedule | The run schedule, wherever it lives |
| Checks | Any file that configures or runs a check, including those below |
| Check folders | `.github/`, `.githooks/`, `tools/` |
| Check files | `pyproject.toml`, `uv.lock`, `tests/test_commit_gates.py`, `tests/test_guards.py`, `tests/test_check_coverage.py`, `tests/test_coverage_config.py`, `tests/test_skips.py`, `tests/test_pinning.py`, `tests/test_imports.py`, `tests/test_freshness.py`, `tests/worker.py`, every `conftest.py`, and separate ruff, mypy, or pytest configuration |
| Git and secret scan | `.gitattributes`, `.gitignore`, `.gitleaks.toml`, `.gitleaksignore` |
| Workflow | Any file that sets workflow rules, including all of `.claude/`, `CLAUDE.md`, and `docs/development-workflow.md` |
| Rules | `docs/experiment-rules.md`, `docs/architecture.md`, `docs/ledger.md`, and `docs/testing.md` |
| Phase plans | Everything under `docs/plans/` |

### Process isolation

A local fake-model run can use one process. Import rules alone cannot contain deliberate bypasses.

| Prerequisite | Before a real API key | Before the agent executes code or writes files |
|---|---|---|
| Run the gateway in a separate process | Yes | Yes |
| Deny the agent process access to the key | Yes | Yes |
| Deny the agent process write access to the ledger and code | Yes | Yes |
| Deny the agent process any way to run `freelunch.admin` | Yes | Yes |
| Deny the agent process any access to the files in `data/`, lock files included | Yes | Yes |
| Enforce step and time limits outside the agent process | Yes | Yes |
| Compare the ledger with the provider's usage records to detect unrecorded costs | Yes | — |
| Meet the [experiment's budget requirement](experiment-rules.md#4-technology) | Yes | — |

## Starting a run

```mermaid
flowchart TD
    Lock{"OS run lock acquired?"} -->|Yes| Ledger{"Ledger valid and mark matches model?"}
    Ledger -->|Yes| Clear{"Free of stop, block, and unrecorded costs?"}
    Clear -->|Yes| Recover["Settle earlier open reservations at reserved amounts"]
    Recover -->|Written| Start["Start agent"]
    Recover -->|Write fails| Refuse
    Lock -->|No| Refuse["Refuse run"]
    Ledger -->|No| Refuse
    Clear -->|No| Refuse
```

An OS file lock releases on crash. Keep this order: it ensures recovery runs alone and no
actual cost is pending.

| Start | Rule |
|---|---|
| Command | A human runs `python -m freelunch <ledger name>` from the repo root. |
| Wrong name | A missing ledger or an invalid name is refused before any file is created. |
| Run log | Open it after taking the run lock and before recovery, so a damaged one prevents both. |
| Time | The run's time starts only after recovery and the `start` record. |
| Model | Phase 1 always uses the fake model, so it needs a test ledger. |
| Shown | At the end, it prints the records of this run and why it ended. If it cannot, the error still says why the run ended. |
| Exit status | It is 0 only if the agent's work is done, so a refused start, a limit, or any failure never looks like a success. |

| Recovery | Rule |
|---|---|
| Who | `budget` settles the open calls, and only the start of a run asks it to, while it holds the run lock. |
| Transaction | It checks the stop, block, and unrecorded costs and settles every open call in one transaction. |
| Refusal | It gives the same [reasons](#rejection-reasons) as a call, and settles nothing. |
| Record | Each settlement stores that the run ended before the call was settled. |

## The agent's work

In Phase 1 the work is a fixed list of model calls in `agent`, each with the decision behind it.

| After a step | Progress | The run |
|---|---|---|
| The model answered | Next item | Goes on |
| The call was refused with `call_limit` | Next item, because the same call would be refused again | Goes on |
| The call or step was refused for any other reason | Same item | Ends with that reason |
| The call failed | Same item, which only the next run asks again, because repeating it at once could cost money each time | Ends with `call_failed` |
| The settlement failed | As for the answer or error of the call | Ends with `settlement_failed` |
| No item is left | Unchanged, so a later run does nothing | Ends with `done` and uses no step |

## One call

```mermaid
flowchart TD
    Check{"Stop, block, and limits clear?"} -->|No| Reject["Reject with reason"]
    Check -->|Yes| Reserve["Write reservation and commit"]
    Reserve --> Send["Send request once"]
    Send -->|Result or failure| Settle["Write settlement and any overrun block"]
    Settle -->|Write fails| Save["Save unrecorded cost and refuse further calls"]
    Save -->|Save fails| Exit["Exit with error"]
```

| Step | Rule |
|---|---|
| Open | Open and check the ledger again for every call, and keep it open until the settlement. |
| Check and reserve | Use one `BEGIN IMMEDIATE` transaction so two callers cannot take the same remaining budget. |
| Send | Send only after commit. |
| Later stop | A stop after commit leaves that call in flight and prevents the next one. |
| Settle | Write the settlement and any required overrun block in one transaction. |
| Shared code | `budget` and `admin` use the same `ledger` settlement operation. |

## Requests

| Area | Rule |
|---|---|
| Caller choices | The caller chooses the model, any fallback models, and maximum output tokens. |
| Input tokens | Use an upper bound that can never be below the true count: one token for each UTF-8 byte of the prompt, plus 100 for what the provider adds around it. |
| New models | A PR that approves a model confirms its list price, that this bound holds for it, and that it charges for nothing but tokens, or adds what is missing. |
| Plain values | `budget` reads each value of a request once and accepts only plain text, whole numbers, and tuples, so what it checks and prices is what it sends. |
| Request | Send exactly the models and maximum output tokens used for the reservation. |
| Oversized reservation | Reject it without reducing the request. |
| Timeout | Require one for every request. |
| Automatic retries | Disable them, including in the HTTP client. |
| Manual retry | Treat it as a new call with a new reservation. |

## Errors

Refuse when money or permissions are uncertain.

| Situation | Result |
|---|---|
| Unreadable ledger, unapproved model, or unknown price | Reject the call |
| Request provably never sent, e.g. connection refused | Settle at zero |
| Timeout, dropped connection, error response, or any other failure without a usable cost | Settle at the reservation |
| Missing, negative, nonnumeric, boolean, or non-finite cost (e.g. `NaN`), or zero for a paid model | Settle at the reservation |
| Actual cost above reservation | Record full cost and block further calls |
| Settlement write fails | Refuse further calls and save the settlement as an [unrecorded cost](ledger.md#unrecorded-costs) |
| Unrecorded cost cannot be saved | Exit with an error showing the call ID and amount, which a human must settle with `admin settle` before the next run |

| Handling | Rule |
|---|---|
| Rejections | `budget` returns a typed [reason](#rejection-reasons) for every rejection, including an unreadable ledger. |
| Cost in an error | An error response that reports a usable cost settles at that cost. |
| Failed calls | `budget` returns the settled cost and the error, and the settlement stores why it does not use a reported cost. |
| Settlement failure | `budget` returns the call ID, the amount, and the answer or error of the call. |
| Interrupted settlement | It saves the unrecorded cost first, then lets the interrupt end the process. |
| Unsaved cost | `budget` raises a `SystemExit`, which nothing may catch, with the call ID, reservation time, and amount in USD, as `admin settle` takes it. |
| Run log | `agent` writes every rejection and settlement failure to it. |
| Exceptions | Catch them only to handle them or raise a more specific one. |
| Hidden errors | Never turn an error into a default, empty, or zero value. |

### Rejection reasons

`budget` checks them in this order and returns the first that applies. Only `call_limit` lets the
run continue, so whatever would also reject the cheapest possible call comes before it. A read or
write that fails later, such as on a full disk, still gives `unreadable_ledger` or
`ledger_write_failed`.

| Reason | When |
|---|---|
| `step_limit` | The run has used all its steps, or the call is not the first one of a step it was given. |
| `time_limit` | The run has used all its time, or the call's full timeout does not fit in what is left. |
| `invalid_request` | The models are not a tuple of at least one name, the prompt is not valid text, or the maximum output tokens are not a whole number above zero. |
| `unapproved_model` | A model that may answer is not in the approved list, which also holds every known price. |
| `unreadable_ledger` | The ledger is missing, damaged, or cannot be read. |
| `mark_mismatch` | A fake model has a live ledger, or a real provider has a test ledger. |
| `ledger_busy` | Another connection kept the ledger locked for longer than the bounded wait. |
| `clock_behind` | The clock is behind the ledger's latest entry. |
| `ledger_write_failed` | The ledger is read-only, or the reservation could not be written for another reason. |
| `unrecorded_cost` | An earlier settlement failed, or an unrecorded-cost file exists. |
| `stopped` | A stop is active. |
| `blocked` | A block is active. |
| `call_limit` | The reservation is above the limit of one call. |
| `month_limit` | The reservation does not fit in the month's remaining allowance, checked before `call_limit` for the cheapest possible call. |
| `day_limit` | The reservation does not fit in the day's remaining allowance, checked before `call_limit` for the cheapest possible call. |

## Run records

`state` keeps the progress and the run log of a ledger's runs in `data/<name>.state.db`.

| Area | Rule |
|---|---|
| Append-only | One SQLite table holds one row per record. The database refuses to change, delete, or replace a row. |
| Progress | Every record holds the number of the work item the agent does next, starting at 0, so a record and the progress it makes are saved together or not at all. The latest record is the current progress. |
| Durability | Each record is on disk before the run goes on, with the same SQLite settings as the ledger. |
| Failure | Any error in opening, reading, or writing the file is one typed error, after which the run makes no further model call and exits with an error. The error also holds what is then not recorded: the call ID and cost of each call, whether this run made it or recovery settled it, any failed settlement, and why the run ended. |
| Start | Write `start` right after [recovery](#starting-a-run), with the calls it settled, because it settles each one only once. A refused start writes no record. |
| Missing or damaged file | A missing or empty file starts at item 0. A damaged file, or one with another schema or no tables, is refused and left as it is, so a human must move it away, together with a `-journal` or `-wal` file beside it, to start over. |
| Interrupted write | Finish or undo it first in a temporary copy, because SQLite then deletes the `-journal` or `-wal` file, even of a damaged file. Refuse such a file if its data is missing or empty, unless the write was the one that created the file. |
| Required fields | The database refuses a record without the step, reason, call ID, cost, answer, or error that the table below lists for it. |
| Ledger commands | `admin` never creates, archives, backs up, or restores this file, because it holds no money. Progress continues after the ledger is replaced or restored. |
| Isolation | Once the agent has its own process, it may not access `data/`, so another process must write its records. |

| Record | When | Holds, besides its run, time, and progress |
|---|---|---|
| `start` | The run begins | — |
| `unknown` | Together with `start`, for each call that recovery settled, or if it settled none, for a last request without an outcome, even if an `end` follows it | Call ID and settled cost, if known |
| `request` | Before each call | Step, decision, models, prompt length in characters but never the prompt, and maximum output tokens |
| `answered` | After the call | Step, answer, model, call ID, cost, why that is not the reported cost, and tokens |
| `failed` | After the call | Step, error, call ID, cost, and why that is not the reported cost |
| `rejected` | After a refused call or step | Step, reason, and its detail |
| `settlement_failed` | After the call's `answered` or `failed` record, whose progress still counts, if `budget` could not settle the cost | Step, the error of the settlement, call ID, and cost |
| `end` | The run ends | Why |

| Kept text | Rule |
|---|---|
| Where | `state` applies these rules to every decision, answer, error, detail, note, reason, and model name when it writes them, so no caller can skip them. |
| Mask | Replace what looks like a key, password, email address, IP address, wallet address, or path in a home folder with `[key]`, `[email]`, `[ip]`, `[wallet]`, or `[path]`. |
| Too much, not too little | If the end is unclear, mask more: a path or the value of `Authorization` or `Cookie` up to the end of the line, and a value in quotes up to the closing quote, with whatever is joined to it up to a space, comma, or semicolon. Mask a value that starts with three quotes up to the end of the text. Any other secret value ends at a space. |
| Color codes | Remove them first, because one inside or before a key would hide it. |
| Long mixed text | Mask any run of 32 or more letters, digits, `_`, `+`, and `-` with both a letter and a digit as a key, even if it is harmless. With a capital, a small letter, and a digit, a `/` counts too. |
| Escape | Escape every character that is not printable, so text cannot hide or forge a line. |
| Cut | Keep the first 500 characters, only after masking, because a key that is cut off no longer looks like one. |
| Limit of masking | It finds known shapes, not names, other personal details, or a password in XML or plain words. Quotes that close an earlier text can look like the start of a value and expose part of the next one. So never publish the file. Git ignores it and the pre-commit hook refuses it. |
| Not text | Any other type of value, such as a missing model name, is a failed record. |
| Call IDs | Keep them unchanged, because `budget` makes them and they would look like keys. |

## Tests

`budget`, `ledger`, and `admin` need tests for at least these cases. Write them as the
[testing rules](testing.md) require.

| Area | Required cases |
|---|---|
| Fake model | Success, timeout, refused connection, missing cost, cost above reservation |
| Limits | Exact limit, one micro-USD over, concurrent calls, step and time limits |
| Calls | Crash after reservation, settlement on the next UTC day or month, cost above reservation |
| Ledger | Missing ledger, schema or metadata mismatch, failed settlement and repair, unrecorded cost that cannot be saved |
| Controls | Block while stopped, both controls surviving restart |
| Test/live mark | Test ledger with a real provider, live ledger with the fake model |
| Opening spend | Resume and lift refused before it, older opening spend in a restored backup |
| Replacement | Unrecorded-cost file present, interrupted replacement, journal beside an unreadable ledger |

## Dependencies and checks

| Area | Rule |
|---|---|
| Environment | Use Python 3.12 with uv and commit `uv.lock`. |
| Dependencies | Prefer the standard library and justify new runtime dependencies in the PR. |
| Merge | Ruff, strict mypy, pytest, and the [coverage thresholds](testing.md#coverage) must pass in CI on Linux and Windows. |
| Pre-commit hook tests | They skip locally without gitleaks and fail in CI without it. |
| GitHub Actions | Pin every action except local ones to a full commit SHA, with its version in a comment. |
| Downloaded tools | Pin the version and check the download against the SHA256 from the tool's published checksums. |
| uv | CI pins the uv version and requires checksums for its download. |
| Python | `requires-python` pins Python 3.12. |
| Build backend | Use `uv_build` within the pinned uv version, so uv builds the project without downloading a backend. |
| uv updates | Change the `uv_build` bounds in the same PR as CI's uv version. |
| Python packages | `uv.lock` pins exact versions with hashes. |
| CI install | CI installs with `uv sync --locked`. |
| Version bounds | Leave version bounds out of `dependencies` and `dependency-groups`, because `uv.lock` pins them. |
| Pinning test | `tests/test_pinning.py` checks the action SHAs, the lock sources, the `uv_build` bounds, and the gitleaks version. |
| Local gitleaks | The pre-commit hook refuses a gitleaks version other than the pinned one. |
| Update PRs | Update dependencies only in a PR that changes nothing else. |
| Listed changes | List every version change, including indirect packages that `uv.lock` changes. |
| Release notes | Read each update's release notes. |
| Action SHAs | Confirm an action's new SHA from the upstream repo's tag. |
| Other sources | Take new hashes only from the tool's official source. |
| Update timing | Check for updates at the start of each phase, and at least every 3 months. |
| Security advisories | GitHub's Dependabot alerts report them. |
| Advisory handling | Handle each advisory right away. |
| Update bots | Never let a bot open update PRs. |

```bash
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q -rs --cov --junitxml=.pytest-results.xml
uv run python -m tools.check_skips
uv run python -m tools.check_coverage
```
