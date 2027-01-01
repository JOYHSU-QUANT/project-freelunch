# Phase 1 · Agent Core

**Status** — Complete · **Milestone** — Phase 1

Implement the [experiment rules](../experiment-rules.md) using the [architecture](../architecture.md)
and [ledger rules](../ledger.md).

## Scope

| Area | Acceptance |
|---|---|
| Local run | A human initializes a test ledger and runs the agent. |
| Demo | It shows one settled fake-model call, one rejected over-limit call, and a saved run record of both. |
| Controls and recovery | The [PR acceptance](#pr-acceptance) and [required architecture tests](../architecture.md#tests) pass for the fake-model path. |

| Deferred | Until |
|---|---|
| Real OpenRouter calls | [Next milestone](../../README.md#roadmap) |
| Code execution, file-writing tools, MCP, memory, scheduling, deployment, and dashboard | Later phases |

## Architecture

```mermaid
flowchart LR
    Human[Human] --> Start["__main__ · Start run"]
    Human --> Admin["admin · Ledger and controls"]
    Start --> Agent["agent · Run loop"]
    Start --> Budget
    Start --> Model
    Start --> State[("state · Progress, run log, lock")]
    Start --> Ledger[("ledger · Test ledger")]
    Agent --> State
    Agent --> Budget["budget · Reserve and settle"]
    Budget --> Ledger
    Budget --> Model["llm · Fake model"]
    Admin --> State
    Admin --> Ledger
```

```mermaid
sequenceDiagram
    participant A as Agent
    participant B as Budget gateway
    participant L as Test ledger
    participant M as Fake model

    A->>B: Request model call
    B->>L: Check stop, block, and limits, then reserve if allowed
    alt Call rejected
        L-->>B: Refusal reason
        B-->>A: Reject with typed reason
        A->>A: Write reason to run log
    else Call allowed
        L-->>B: Reservation committed
        B->>M: Send request once with timeout
        M-->>B: Result or error
        B->>L: Settle and record any overrun block atomically
        alt Settlement written
            B-->>A: Call outcome
        else Settlement write failed
            B->>B: Save unrecorded cost and refuse further calls
            B-->>A: Settlement failure with call ID and amount
            A->>A: Write failure to run log and exit
        end
    end
```

## PR plan

PR 1, PR 3, and PR 4 are each split into three PRs to keep each review small. "PR 1", "PR 3", and
"PR 4" below mean all three.

```mermaid
flowchart LR
    PR1a["1a · Clock and test base"] --> PR1b["1b · Ledger storage"]
    PR1b --> PR1c["1c · Run lock and admin"]
    PR1c --> PR2["2 · Budget gateway"]
    PR2 --> PR3a["3a · Money entries"]
    PR3a --> PR3b["3b · Recovery and repair"]
    PR3b --> PR3c["3c · Backup and restore"]
    PR3c --> PR4a["4a · Run limits"]
    PR4a --> PR4b["4b · Run records"]
    PR4b --> PR4c["4c · Local agent run"]
```

| PR | Deliverable | Merged in |
|---|---|---|
| 1a | `clock`, and tests that cover and guard code run in a spawned worker | [#14](https://github.com/JOYHSU-QUANT/project-freelunch/pull/14) |
| 1b | Append-only SQLite ledger: schema, metadata, schema version, entries, and the checks on opening | [#15](https://github.com/JOYHSU-QUANT/project-freelunch/pull/15) |
| 1c | Run lock, test-ledger creation, opening spend, and stop, resume, block, and lift through `admin` | [#16](https://github.com/JOYHSU-QUANT/project-freelunch/pull/16) |
| 2 | Fake model, reservation, model call, settlement, rejection reasons, and saving unrecorded costs | [#17](https://github.com/JOYHSU-QUANT/project-freelunch/pull/17) |
| 3a | Other costs, income, refunds, credit purchases, and corrections through `admin` | [#18](https://github.com/JOYHSU-QUANT/project-freelunch/pull/18) |
| 3b | Startup recovery and unrecorded-cost repair | [#19](https://github.com/JOYHSU-QUANT/project-freelunch/pull/19) |
| 3c | Ledger backup, replacement, and restore, and opening spend with archived costs | [#20](https://github.com/JOYHSU-QUANT/project-freelunch/pull/20) |
| 4a | Step and time limits, one call for each step, and the remaining allowance through `budget` | [#21](https://github.com/JOYHSU-QUANT/project-freelunch/pull/21) |
| 4b | Progress and run records in `state`, with masked summaries | [#22](https://github.com/JOYHSU-QUANT/project-freelunch/pull/22) |
| 4c | Manual entry point, startup, agent loop, and the demo | [#23](https://github.com/JOYHSU-QUANT/project-freelunch/pull/23) |

### PR acceptance

| PR | Check | Passes when |
|---|---|---|
| 1a | Clock | `clock` exists, and the import test allows every module to import it. |
| 1a | Child coverage | A test proves that code run only in a spawned worker is covered. |
| 1a | Child guard | A test proves that a spawned worker started from the test entry point cannot reach a non-loopback host. |
| 1–4 | Coverage | `tools/check_coverage.py` passes for every [money module](../testing.md#coverage) the PR adds or changes. |
| 1–4 | Skips | `tools/check_skips.py` passes on the full test run. |
| 1–4 | Imports | Tests enforce the [module boundaries](../architecture.md#modules) for every module added so far. |
| 1b | Append-only | Updates, deletes, replacements, and duplicate settlements are rejected. |
| 1b | Opening the ledger | A missing ledger and both test/live mark mismatches are rejected. |
| 1b | Schema version | A missing, older, or newer schema version makes the ledger unreadable. |
| 1b | Metadata | Triggers reject a metadata insert, update, or delete after creation. |
| 1b | Schema mismatch | A second metadata row or a changed, missing, or extra schema entry makes the ledger unreadable. |
| 1b | Version test | A test fails when the expected schema changes without a new version. |
| 1b | Real-provider mismatch | The test uses a stand-in configuration marked as a real provider and calls no real API. |
| 1b | Journal mode | Every connection reports `delete` as its journal mode, a read-only open leaves no new file beside the ledger, and a read-only open after an interrupted write reports the ledger unreadable. |
| 1b | Other ledger rules | Invalid file names, backward time, invalid corrections, and missing reasons are rejected; a zero correction that names a line is valid. |
| 1c | Existing files | Create refuses when a ledger, companion file, unrecorded-cost file, or archive of one exists for the same ledger name. |
| 1c | Controls | A block can be recorded while stopped. |
| 1c | Interrupted creation | Opening the ledger under its final name is refused, and repeating the command succeeds despite leftover temporary files. |
| 1c | File names | Name timestamps hold no `:`, a name collision refuses without overwriting, create lists leftover temporary files and continues, lock files never count, and a companion file at a final name refuses the install. Tests that repeat an attempt advance the clock. |
| 1c | Admin input | Amounts outside the ASCII pattern or above the maximum, and invalid ledger names, are rejected. Every write except stop is refused without an interactive terminal or an exact `yes`, and a command without its inputs writes nothing. |
| 1c | Resume and lift | Both are refused before opening spend or without the run lock. |
| 1c | Stop | It works while another process holds the run lock, and refuses at once while another `admin` command holds the admin lock. |
| 1c | Admin lock | Two `admin` writes never run at once, a run never takes the admin lock, and stop works while another command waits at its prompt. |
| 1c | Opening-spend amounts | Negative differences, a daily amount above the monthly amount, and zero totals are stored as the [ledger rules](../ledger.md#create-or-restore) require. |
| 1c | Opening-spend conditions | It is refused without the run lock, while not stopped, or if the UTC day changes. |
| 2 | Approved models | Unapproved models are rejected, and the fake model has a nonzero price. |
| 2 | Rejection reasons | Every cause available in this PR returns its own typed reason. |
| 2 | Limits | The exact limit passes and one micro-USD over is rejected. |
| 2 | Concurrency | Concurrent reservations cannot exceed a limit. |
| 2 | UTC rollover | A settlement uses its reservation's day and month. |
| 2 | Provider errors | Each settles as the [error rules](../architecture.md#errors) require. |
| 2 | Unusable costs | Missing, negative, nonnumeric, boolean, non-finite, and paid-model zero costs settle at the reservation. |
| 2 | Overrun | The full cost and block details are recorded, and further calls are blocked. |
| 2 | Failed settlement | The unrecorded cost is saved and further calls are refused. |
| 2 | Failed save | An unrecorded cost that cannot be saved ends the process with its call ID and amount. |
| 3a | Human entries | Other costs, income, refunds, credit purchases, and corrections are recorded in the right months. |
| 3a | Refund warning | A refund that takes the amount refunded above its original, in total or in one month, shows a warning before `yes`. |
| 3b | Crash recovery | Open reservations settle at their reserved amounts, in their own month. |
| 3b | Refused recovery | A stop, a block, unrecorded costs, or a failed write settles nothing. |
| 3b | Repair | Unrecorded costs are settled in one transaction after a failed settlement, and only then is the file removed. |
| 3b | Lines for a human | While any line needs a human, a repair lists all of them and writes nothing. |
| 3b | Repair reruns | Damaged and unmatched lines are handled by line number, a handled line is skipped on a later run, an identical line elsewhere in the file is not, and on a human rerun a damaged or unmatched line whose call is already settled correctly closes with a zero correction. |
| 3b | Repair without a file | `admin` settles or corrects a call by its ID and amount, with the same block rule. |
| 3b | Opening spend | Lowering a call that later opening spend left out shows a warning before `yes`. |
| 3c | Backup | `admin backup` makes a complete copy, even during a run, and never overwrites one. |
| 3c | Restore source | A backup with another mark or schema version is refused. |
| 3c | Restore confirmation | `admin` shows the creation time, latest entry time, and entry count of the backup and the old ledger. |
| 3c | Restore warning | If the creation time, latest entry time, or entry count differs, a warning before `yes` names each difference and lists the money entries that would be lost. |
| 3c | Restored back | After a restore and entering lost entries again, restoring the first ledger marks the ones it already has. |
| 3c | Install check | A companion file at a final name refuses a replace or restore before the move. |
| 3c | Archive order | An interrupted or failed archive leaves no ledger at the final name. |
| 3c | Flushed folder | A failed flush of the archived files keeps a ledger from being installed. One after the install shows a warning. |
| 3c | Archived journal | An archived ledger that may need a journal beside it or separated from it is unreadable, needs a stated mark, and is refused as a restore source. Older archives and one whose journal holds no write stay usable. |
| 3c | Unreadable cost file | A replace or restore refuses to archive an unrecorded-cost file that opening spend could not show. |
| 3c | Late clock | A replacement warns when the clock is behind the old ledger's latest entry. |
| 3c | Test/live mark | Replacing or restoring cannot change it. |
| 3c | Replacement | An existing unrecorded-cost file is archived with the old ledger. |
| 3c | Repeated replacement | Each replacement succeeds without overwriting earlier archives. |
| 3c | Interrupted replacement | Create refuses while archived files exist, and repeating the command keeps the mark. |
| 3c | Interrupted restore | A repeated command shows every archived unrecorded-cost file, grouped by reservation month. |
| 3c | Archived damaged lines | Opening spend is refused until each one archived this month has a stated day and cost. |
| 3c | Archived costs left out | A warning shows before `yes`, also when counted calls cancel out the entered total. |
| 3c | Archived calls | Opening spend marks an archived cost whose call the ledger has as open or settled, and a line that an entry handled. |
| 3c | Earlier months | Opening spend lists open calls of earlier months, and what was already entered for each earlier month with archived costs. |
| 3c | Unknown call | A repair and `settle` refuse its line, and restoring a new backup brings its cost to opening spend. |
| 3c | Evidence | No command changes or deletes an unreadable ledger or a file beside it, except to archive them. |
| 3c | Restored backup | Opening spend from before the latest restore does not allow resume or lift. |
| 4a | Run limits | `budget` refuses steps and calls past the step or time limit with a typed reason. |
| 4a | One call | A second call in a step is refused, also after a rejected one. |
| 4a | Allowance | A step returns the remaining allowance, and is refused if the ledger would not allow the cheapest call. |
| 4b | Kept text | A record holds only masked, escaped summaries of at most 500 characters, and the length of the prompt but not its text. |
| 4b | One transaction | A step's record and the progress it makes are saved together or not at all. |
| 4b | Unknown outcome | A request without an outcome is recorded as unknown when the next run starts, and leaves the progress where it was. |
| 4b | Damaged file | A damaged file, or one with another schema, is refused and left as it is, also with an interrupted write beside it. |
| 4c | Full path | A fake-model run completes and logs rejection reasons. |
| 4c | Startup | A second active run, stop, block, or unrecorded costs prevent both recovery and a run, while leftover temporary and archive files do not. |
| 4c | Failed startup | An unreadable ledger, a mark mismatch, or a failed recovery write prevents the run. |
| 4c | Run limits | At a step or time limit, the run saves state and exits. |
| 4c | Rejections | Only a per-call limit rejection lets the run continue. |
| 4c | Failed record | The run makes no further model calls and exits with an error. |
| 4c | Interrupted call | Its outcome is logged as unknown, and asking again uses a new reservation. |
| 4c | Restart | Stop and block persist, and the agent resumes from recorded state. |

### Completion

| Item | Rule |
|---|---|
| Phase 1 | It closes after all ten PRs merge and the acceptance checks pass. |
| Merge decision | All ten PRs are expected to touch [protected paths](../architecture.md#protected-paths), so the project owner decides. |

## Results

The checks ran after all ten PRs had merged, with three missing tests for restores added. The phase
used only the fake model and made no paid call.

| Check | Result |
|---|---|
| PR acceptance | Every row above has at least one passing test or check. |
| Tests | All 1,737 tests passed on Linux, and on Windows one was skipped because Windows has no `socket.sendmsg`. |
| Coverage | `ledger`, `admin`, and `budget` are at 100% of lines and branches. |
| Demo | The [README commands](../../README.md#local-demo) gave one settled call, one call refused with `call_limit`, and a saved record of both. |

### Deferred work

These belong to the real provider milestone. Its open decisions are in
[To be decided later](../experiment-rules.md#5-to-be-decided-later).

| Work | Accepted when |
|---|---|
| Live ledgers | `admin create` makes a ledger marked `live`, which refuses the fake model. |
| Unreadable live ledgers | `admin replace` and `admin restore` accept `--mark live` for an old ledger that cannot be read. |
| Whole timeout | A test proves that the timeout covers the whole call, not only each read. |
| Secrets in Markdown | The run log masks `x` in `**Password:** x`, `**Password**: x`, `` `password`: x ``, and `` `password`: `x` ``. |
| Printed records | Text from a model cannot look like another field of a printed record. |
