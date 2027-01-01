# Real Provider

**Status** — Confirmed, not started · **Milestone** — Real Provider

Connect the agent to OpenRouter under the [experiment rules](../experiment-rules.md), after moving it
into a process that can reach neither the key nor the ledger. It comes between
Phase 1 and Phase 2 of the [roadmap](../../README.md#roadmap).

## Scope

| Area | Acceptance |
|---|---|
| Isolation | The agent runs in its own process and meets every [isolation prerequisite](#isolation-prerequisites). |
| Recovery | After an interruption at any point, the run log names the call and says what is known about it. |
| Provider | An approved OpenRouter model answers a call that is reserved, settled at the reported cost, and logged. |
| Comparison | A run is refused when OpenRouter reports more spending than the ledger. |
| Overspending | Before the first paid call, tests against a local stand-in provider show that no limit can be passed. |

| Not in this milestone | Until |
|---|---|
| Tools, code execution, file access, and untrusted content | Phase 2 |
| Memory | Phase 3 |
| Scheduling, deployment, and dashboard | Phase 4 |

## Architecture

The supervisor is the trusted process. It holds the key, the ledger, and the run log, and the agent
only sends requests to it.

```mermaid
flowchart LR
    Human[Human] --> Main["__main__ · Start run"]
    Main --> Super["supervisor · Limits and run records"]
    Agent["agent · Separate process"] <-->|"protocol · Messages"| Super
    Super --> State[("state · Run log, lock")]
    Super --> Budget["budget · Reserve and settle"]
    Budget --> Ledger[("ledger")]
    Budget --> LLM["llm · OpenRouter client"]
    LLM --> Provider[OpenRouter]
```

```mermaid
sequenceDiagram
    participant A as Agent
    participant S as Supervisor
    participant B as Budget and ledger
    participant M as OpenRouter

    S-->>A: Whether the models are fake or real
    A->>S: Every work ID with its request hash
    S->>S: Check all of them against the run log
    loop Until no work is left or the run must end
        S-->>A: Next work ID
        A->>S: Decision and request
        S->>S: Check step, time, and hash, then record it with a new call ID
        S->>B: Call with this call ID
        B->>B: Check limits and reserve
        B->>M: Send once with a timeout
        M-->>B: Answer, cost, and provider ID
        B->>B: Settle
        B-->>S: Outcome
        S->>S: Record the outcome and progress
        S-->>A: Outcome
    end
```

### Module changes

| Module | Change | May import |
|---|---|---|
| `protocol` (new) | Request and outcome types, and the messages between the two processes | — |
| `supervisor` (new) | Starts and ends the agent process, picks the next work item, and writes every run record | `budget`, `protocol`, `state` |
| `agent` | Decides only, and no longer writes records or reads state | `protocol` |
| `budget` | Uses the types of `protocol`, takes the call ID from its caller, keeps the step and time limits, and makes the comparison | `ledger`, `llm`, `protocol` |
| `llm` | Adds the OpenRouter client and reading the key's usage | — |
| `ledger` | Splits `store.py`, and adds the fields, marks, and entry of version 2 | — |
| `state` | Adds the work ID, the request hash, the prompt hash, and the call ID of a request, and the lock for each mark | — |
| `admin` | Splits `plans.py`, and adds live and development ledgers and replaced keys | `ledger`, `state` |
| `__main__` | Chooses the model client, reads the key, and starts the supervisor | All except `admin` |

### Isolation prerequisites

Each row is a [prerequisite for a real API key](../architecture.md#process-isolation).

| Prerequisite | Met by | PR |
|---|---|---|
| Gateway in a separate process | The supervisor process holds `budget` | 6 |
| Step and time limits outside the agent process | The supervisor applies them, and ends the agent process when its time is up | 6 |
| No access to the key | The agent process starts without the key in its environment, files, or messages | 7 |
| No write access to the ledger and code | The agent process sees neither `data/` nor a writable copy of the code | 7 |
| No way to run `freelunch.admin` | The code that the agent process can see does not contain `admin` | 7 |
| No access to `data/` | The agent process does not see the folder | 7 |
| Overspending is blocked | Tests of the whole path against the local stand-in provider | 8 |
| Comparison with the provider's usage records | The [comparison](#decision-details) at the start of every run | 9 |

No real key is created or stored on the machine until PRs 7 to 9 are merged.

## Decisions

The project owner accepted these on 2027-01-01. The PR in the last column writes each one into the
rules documents, which take precedence from then on.

| # | Question | Decision | PR |
|---|---|---|---|
| 1 | How usage is compared, and the response to a mismatch | At the start of every run, compare the month's totals, and block if OpenRouter reports more than the ledger | 9 |
| 2 | Response to a leaked key | Disable the key at OpenRouter first, then stop the agent, compare usage, and replace the key | 8 |
| 3 | How prompt changes are reviewed and tested | Keep prompts in the repo, change them only by PR, and log the prompt's SHA-256 with each request | 5 |
| 4 | How each isolation prerequisite is met | Run the agent in a container without a network or mounted folders | 7 |
| 5 | Whether the development key counts toward the allowance | No: it has its own key, its own kind of ledger, and a limit of US$2 a month | 8 |
| 6 | What happens when a model that the request did not name answers | Settle the reported cost, treat the call as failed, and block | 8 |
| 7 | Whether a settlement stores the provider's ID | Yes, in a field of its own | 4 |
| 8 | How a run shows that its last call cost more than its reservation | End the run with the reason `blocked` and an error status, also when no work is left | 5 |
| 9 | How progress identifies a work item | By a fixed text ID, with the SHA-256 of its request | 5 |
| 10 | Which model is approved first | One inexpensive model, with its price confirmed in the PR that approves it | 10 |
| 11 | How a development ledger differs from the live one | By a third mark, `dev`, from which trusted code also chooses the key | 4 |
| 12 | How the comparison works after a key is replaced | The ledger records the old key's final usage of the month, which counts together with the new key's | 4 |
| 13 | How often failed or unknown work is asked again | At most three calls for one work ID, and then a human must act | 5 |

One choice is still open: PR 10 proposes the model of decision 10, and the project owner decides.

### Decision details

| Comparison (1) | Rule |
|---|---|
| Which runs | Every run with a real provider, because a fake model has no usage to read. |
| When | After recovery and the `start` record, and before the agent starts. |
| Who | `budget` reads the usage through `llm`, totals the ledger, and appends the block. |
| Provider total | The current key's `usage_monthly`, which OpenRouter counts by [UTC month](https://openrouter.ai/docs/api-reference/limits), plus the recorded final usage of each other key replaced this month. |
| Rounding | Read it as `Decimal` and round the sum down to whole micro-USD, which is the figure shown to the human. |
| Ledger total | What the ledger [counts for opening spend](../ledger.md#create-or-restore): earlier opening spend, open reservations, and settled calls after correction. |
| Month boundary | Until the new month has its own opening spend, also count calls reserved in the last 10 minutes of the previous one, which the provider may count in the new one. |
| Provider above ledger | Append a block with both totals and the provider's total of the day, and end the run with the reason `usage_mismatch`. |
| No tolerance | The ledger rounds every cost up, so rounding can never put it below the provider. |
| Provider below ledger | Continue, because the ledger counts unknown costs at their reservations and the provider's count can lag. |
| Usage cannot be read | End the run with the reason `usage_unreadable`, without a block. |
| Start of a month | End the run the same way in the first 10 minutes of a UTC month, or if the month changes during the comparison, because the provider may still show the old month. |
| After a mismatch | A human finds the cause, then stops, enters opening spend with the provider's totals, resumes, and lifts. |
| Totals for opening spend | Always enter the full month and day totals of every key of the ledger's mark used this month, as OpenRouter lists them, disabled ones included. |
| Boundary calls in those totals | They can then count in both months, which is accepted because it only makes the limits stricter. |
| Mismatch of an earlier month | A human enters what that month lacks as an other cost. |
| End of a month | Before a month is judged, a human compares its final total at OpenRouter with the ledger, because the key's usage starts again at zero. |

| Keys (2, 5, 11, 12) | Rule |
|---|---|
| Two keys | The live key and the development key have separate fields in `.env`. |
| Choosing the key | Trusted code takes the key that belongs to the ledger's mark, and a missing one refuses the run. |
| Development ledger | It follows the same rules as a live ledger but is marked `dev` and is not part of the experiment. |
| Limits in code | `budget` allows a `dev` ledger US$2 a month, with the same daily and per-call limits as the live one. |
| Limits at OpenRouter | The live key has a monthly limit of US$10 and the development key one of US$2, and a run is refused if OpenRouter reports another limit or reset period. |
| Development costs | They are not operating costs, and are published apart from them with the results. |
| Possibly leaked | Treat a key that may have leaked as leaked. |
| Key of a call | Each reservation stores a fingerprint of its key, the start of the key's SHA-256, which does not reveal the key. |
| Changed key | A run whose key differs from that of the latest reservation is refused until the old key's final usage is recorded after that reservation. |
| Replaced key | With the old key disabled and the locks of the ledger and its mark held, so no call is in flight, a human records its final usage of this UTC month and day with an `admin` command. |
| Wrong record | The latest record for a fingerprint or name counts, so recording again corrects it, and `admin` shows the record that it replaces. |
| Lost fingerprint | If the old key's fingerprint is no longer known, the human enters a name for the key instead, which never counts as the current key. |
| Names | A name stands for one key only and never satisfies the changed-key rule, and if the fingerprint is found later, the human records zero under the name. |
| Replaced or restored ledger | `admin` lists the lost records of replaced keys if it can read the old ledger, and the human enters them again before opening spend. |
| Check at opening spend | For a `live` or `dev` ledger, `admin` shows the replaced keys recorded for this month before the human types `yes`, and says to record any that is missing. |
| Order after a leak | Disable the key without deleting it, stop, wait at least 10 minutes, read its final usage at OpenRouter, record it, store the new key, read the old key's usage again and correct the record if it rose, and then resume. |
| Unused key | Record a replaced key even if it never made a call, because no check can notice that it is missing. |
| One run for each key | A run with a real provider also holds a lock for its mark, so two ledgers never use one key at once. |
| Address | The key is sent only to one fixed HTTPS address, which only tests can replace, through a Python parameter. |
| Redirects | The client refuses them. |
| Exposure | The key never appears in a command argument, a child process's environment, a log, a record, or an error, also when it is malformed. |

| Agent process (4) | Rule |
|---|---|
| Container | It has no network, no mounted folder, a read-only file system, a user without privileges, and limits on memory, processor time, and processes. |
| Content | Its image holds only `agent`, `protocol`, and `clock`, and is built from a list of allowed files. |
| Build | Before a run, protected code builds the image from the current code, on a base image pinned by digest. The build only copies files and runs none of them. |
| Start | Protected code holds the start options and starts the image by the ID that its own build returned, never by a tag. |
| Channel | It talks to the supervisor only through its standard input and output. |
| Other output | The container keeps no log, because it would hold whole prompts, and the supervisor discards standard error. |
| Messages | The supervisor limits the size of each message and checks every field, and any other message ends the run. |
| Errors and refusals | For either, the agent gets only its typed reason, because the detail can hold a local path. |
| Real model | A run with a real provider is refused without the container. |
| Fake and real models | Each approved model is marked as fake or real, and `budget` rejects one that does not fit the ledger's mark as `unapproved_model`. |
| Fake model | It may use a plain child process with an empty environment, unless the repo root holds `.env` or the environment holds a key field. Only tests can replace the checked folder, through a Python parameter. |
| Agent ends during a call | The supervisor waits for the call, settles and records it, counts an answered item as finished, and then ends the run. |
| Supervisor ends during a call | The agent process ends too, and the next run recovers the call. |

| Work items (9, 13) | Rule |
|---|---|
| ID | It is 1 to 64 lowercase letters, digits, and hyphens. It never changes and is never used for other work, so items can be added, moved, or removed. |
| Hash | It covers the prompt, the models, and the maximum output tokens, but not the price. |
| Who computes the hash | The agent lists one for each ID, and the supervisor computes it again from each request before reserving the call, and ends the run with `bad_message` if they differ. |
| Changed request | An ID with a `request` record and another hash refuses the run before any call, whatever became of that request. |
| Way out | The error names the ID, and a human restores the request or removes the item and gives the work a new ID. |
| Finished | An item is finished once it is answered or refused with `call_limit`. |
| Who decides | The supervisor picks the next item and decides that the listed work is `done`. |
| The list itself | It is the agent's claim, which changes only by PR, and no spending limit depends on it. |
| Attempts | Distinct calls that failed or whose outcome is unknown count, for the ID and for the hash, but not one that was provably never sent. |
| After three attempts | The run ends with the reason `attempt_limit` until a human changes the work by PR, because a new ID alone keeps the count. |
| Call ID | The request record holds it before the call is reserved. |

| Another model (6) | Rule |
|---|---|
| Accepted names | Each approved model lists the exact names that its answers may carry. |
| Block | It is written in the same transaction as the settlement. |
| Settlement fails | The unrecorded cost says that a block is needed, and a repair adds it. |
| Settled by hand | The error that ends the run says that a block is needed, and `admin settle` can add it in the same transaction. |
| Damaged line | Its message tells the human to check at OpenRouter which model answered, because the line cannot say whether a block is needed. |

| Why a run ends | Rule |
|---|---|
| Several reasons | The order is `settlement_failed`, `blocked`, `call_failed`, and then `bad_message` or `agent_failed`. |
| New reasons | `usage_mismatch`, `usage_unreadable`, `key_refused`, `work_changed`, `attempt_limit`, `bad_message`, and `agent_failed` for an agent that ends too early. |
| Before the `start` record | A missing key or container, or a failed build of the image, refuses the start, which writes no record. |
| With the comparison | An unrecorded change of key, or another limit at OpenRouter, ends the run with the reason `key_refused` and without a block. |
| Status | Only `done` ends with status 0. |

| After an interruption, the ledger has | Meaning | The next run |
|---|---|---|
| No reservation for the call | It was never sent | Logs it as never sent at no cost, then asks again |
| No reservation, but a later create or restore entry | Unknown, because the old ledger may have had it | Logs it as unknown without a cost, then asks again |
| An open reservation | It may have been sent | Settles it at the reservation and logs it as unknown, then asks again as a new call |
| An open reservation and an unrecorded cost | It was sent, and its settlement failed | Is refused until `admin repair`, and then follows the next row |
| A settlement | It was sent and its answer is lost, unless it settled at zero because it was never sent | Logs it with its cost, then asks again as a new call |
| Any of these, but the run log has its outcome | A restored ledger reopened it | Keeps the logged outcome and does not ask again because of it |

Asking again can cost the same work up to three times, up to US$0.10 each time. The
[experiment rules](../experiment-rules.md#3-how-the-agent-operates) already allow this for model calls
but not for external actions, which Phase 2 adds.

## PR plan

PRs 1 to 9 make no paid call. PR 10 makes the first ones, and only after the owner approves their
estimated cost.

```mermaid
flowchart LR
    P1["1 · Split store"] --> P4["4 · Ledger version 2"]
    P2["2 · Tidy admin"] --> P4
    P3["3 · Protocol types"] --> P5["5 · Records and work IDs"]
    P4 --> P5
    P5 --> P6["6 · Two processes"]
    P6 --> P7["7 · Isolation"]
    P7 --> P8["8 · OpenRouter client"]
    P8 --> P9["9 · Comparison"]
    P9 --> P10["10 · First paid calls"]
```

| PR | Deliverable |
|---|---|
| 1 | `ledger/store.py` split into data types, reading and writing entries, and opening and checking files, with no change in behavior |
| 2 | `admin/plans.py` split, with its shared display functions in their own file, structured values compared after a confirmation, and one function for whether an entry handled an unrecorded-cost line |
| 3 | The request and outcome types in `protocol` |
| 4 | Ledger schema version 2 with the provider's ID and key fingerprint of a call, the `dev` mark, a lock for each mark, and replaced keys, and live and development ledgers through `admin` |
| 5 | `supervisor`, still in one process, which picks the work and writes the run records, with call IDs, work IDs, and stricter masking |
| 6 | The agent in its own process, with the step and time limits applied outside it |
| 7 | The container for the agent process, and `.env.example` with the names of the two key fields |
| 8 | The OpenRouter client, choosing and reading the key, and the limits for `dev`, tested only against a local stand-in provider |
| 9 | The comparison with OpenRouter's usage at the start of a run |
| 10 | The first approved model, its work items, choosing it in `__main__`, and the first paid calls with the development key and then the live key |

### Rules that change

Each PR updates the rules that it changes, besides those of its decisions.

| PR | Document | Change |
|---|---|---|
| 3, 5, 6 | [Architecture](../architecture.md) | Modules and their boundaries, who owns the call types, who reads the allowance, and who writes the run log |
| 4 | [Ledger](../ledger.md) | Marks, the new entry, the fields of an unrecorded cost, and that version 1 is refused and never upgraded |
| 4 | [Architecture](../architecture.md) | The lock for each mark, which `admin` holds while it records a replaced key |
| 5 | [Testing](../testing.md) | 100% coverage for `supervisor`, also in `tools/check_coverage.py` |
| 6 | [Testing](../testing.md) | How tests start and guard an agent process that talks over standard input and output |
| 7 | [Testing](../testing.md) | Allowed skips of the container tests in CI on Windows, which cannot run the container, and on a local machine without the container tool, but never in CI on Linux |
| 7 | [Architecture](../architecture.md#protected-paths) | The image definition and start options as protected paths |
| 8 | [Testing](../testing.md) | A local stand-in provider for tests of the OpenRouter client |
| 8 | [Architecture](../architecture.md) | That a run with a real provider holds the lock for its mark, and where the key is read and sent |
| 8 | [Experiment rules](../experiment-rules.md) | The development limit, and development costs apart from operating costs |

### PR acceptance

| PR | Check | Passes when |
|---|---|---|
| 1–10 | Checks | The [architecture checks](../architecture.md#dependencies-and-checks) pass. |
| 1 | No change | Existing tests pass with only their imports changed, and the ledger schema is the same. |
| 2 | Confirmation | A plan whose amount, target, or entry changed after it was shown is refused, even if its text is the same. |
| 2 | Same output | Every `admin` command shows and writes what it did before. |
| 3 | Types | `agent` takes its types from `protocol`, which loads no other project module except `clock`. |
| 4 | Provider ID | A settlement stores the provider's ID or none, and an unrecorded cost keeps it through a repair. |
| 4 | Needed block | An unrecorded cost that needs a block gets it in the same transaction as its repair. |
| 4 | Block by hand | `admin settle` adds a needed block in the same transaction, for a cost that could not be saved and for a damaged line. |
| 4 | Old ledgers | A version 1 ledger is refused, and `admin replace` with `--mark test` installs a new one. |
| 4 | Marks | A `live` or `dev` ledger refuses the fake model, and a `test` ledger refuses a real provider. |
| 4 | Live ledgers | `admin create` makes ledgers marked `live` and `dev`. |
| 4 | Unreadable live ledgers | `admin replace` and `admin restore` accept `--mark live` and `--mark dev` for an old ledger that cannot be read. |
| 4 | Replaced key | `admin` records the old key's final usage only under the locks of the ledger and its mark, the latest record for a fingerprint or name counts, the one it replaces is shown, and it changes no spending total. |
| 4 | Lost fingerprint | A replaced key can be recorded under a name, which cannot be mistaken for a fingerprint. |
| 4 | Opening spend | For a `live` or `dev` ledger, `admin` shows this month's replaced keys and the reminder before the human types `yes`. |
| 4 | Lost key records | `admin replace` and `admin restore` list the records of replaced keys that the new ledger lacks. |
| 5 | Imports | A test in a new process imports `agent` and finds neither `ledger`, `llm`, nor `sqlite3` loaded. |
| 5 | Trusted records | `agent` has no way to write a record, a cost, or progress. |
| 5 | Interruptions | For each row of the interruption table, the next run logs the right meaning and call ID. |
| 5 | Work IDs | Adding, moving, or removing items keeps the progress, and a changed request under an old ID or an ID in another format is refused before any call. |
| 5 | Wrong hash | A request that does not match the hash listed for its ID ends the run before it is reserved. |
| 5 | Attempts | The fourth call after three failed or unknown ones is refused, also under a new ID with the same request, and neither a call that was never sent nor one logged twice adds to the count. |
| 5 | Restored ledger | After a restore that reopens an answered call, its item stays finished. |
| 5 | Prompt hash | Each request record holds the SHA-256 of its prompt. |
| 5 | Old run logs | A run log of the earlier version is refused and left as it is, for a human to move away. |
| 5 | Overrun | A run whose last call costs more than its reservation ends with `blocked` and an error status. |
| 5 | Secrets in Markdown | The run log masks `x` in `**Password:** x`, `**Password**: x`, `` `password`: x ``, and `` `password`: `x` ``. |
| 5 | Printed records | Text from the agent or a model cannot look like another field of a printed record. |
| 6 | Limits | An agent that never answers, stops reading, or sends one byte at a time cannot keep the run past its time limit. |
| 6 | Bad messages | A message that is too long, damaged, or out of order ends the run without another model call. |
| 6 | Errors and refusals | No message to the agent holds the detail of an error or a refusal. |
| 6 | Crash | An agent that ends during a call leaves a settled and recorded call, and a supervisor that ends leaves no agent running. |
| 7 | Isolation | Code run as the agent cannot reach a network, `data/`, the key, or `freelunch.admin`, and cannot write its own code. |
| 7 | Same limits | The limit and crash checks of PR 6 pass against the container itself, which is gone after the run. |
| 7 | Current code | After a change to `agent`, the next run uses the new code, and a failed build refuses the run. |
| 7 | Clean image | An image built from a test copy of the repo with a made-up key in `.env`, another in the environment, and a made-up file in `data/` holds none of them. |
| 7 | No traces | After a run, the container tool holds no output of the agent. |
| 7 | Required | A stand-in client marked as a real provider is refused without the container, and so is a plain child process when the repo root holds `.env` or the environment holds a key field, from any working directory. |
| 8 | Request | It names the approved models, the maximum output tokens, and the approved price as `max_price`, allows only providers that do not collect data, and is sent once. |
| 8 | Whole timeout | The timeout covers the whole call, also when a provider sends one byte at a time. |
| 8 | Errors | Each [error](../architecture.md#errors) settles as required, including an error inside a response with status 200. |
| 8 | Large response | A response above a fixed size settles at the reservation without being read to its end. |
| 8 | Cost | The reported cost is read as `Decimal`, and never as `float`. |
| 8 | Other model | An answer from a model that the request did not name settles, counts as failed, and blocks, also after a failed settlement and its repair. |
| 8 | Key | Each rule on choosing, sending, and exposing the key has a test with a made-up key. |
| 8 | Fake and real models | A `live` or `dev` ledger rejects a fake model's name, and a `test` ledger a real one's, before anything is sent. |
| 8 | Stand-in model | Tests give `budget` a made-up approved model through a Python parameter, because PR 10 approves the first real one. |
| 8 | One run for each key | A second run with the same mark is refused while the first one is active, also with another ledger. |
| 8 | Overspending | Calls through the whole path, container included, cannot pass the call, day, or month limit of a `live` or `dev` ledger. |
| 9 | Comparison | Totals that are equal, above, below, and unreadable, a replaced key, and each month-boundary rule follow decisions 1 and 12. |
| 9 | Changed key | A run whose key differs from that of the latest reservation is refused until usage is recorded for that reservation's fingerprint, and neither a record under a name nor one made before that reservation is enough. |
| 9 | Keys after a replacement | After `admin replace`, also of an unreadable ledger, opening spend shows the recorded keys and the reminder, and the comparison counts the records entered again. |
| 9 | Recovered calls | A run that ends at the comparison still has the calls it recovered in its records. |
| 9 | Limits at OpenRouter | A key whose limit or reset period differs from the expected one ends the run with `key_refused`. |
| 10 | Real isolation | The container tests pass without a skip on the machine that will hold the key, before the key is stored there. |
| 10 | Approval | The PR confirms the model's list price and answer names, that the [input token bound](../architecture.md#requests) holds, and that it charges for nothing but tokens. |
| 10 | Account settings | A human confirms that no plugin, preset, or routing default of the OpenRouter account applies to either key, and that the account holds no provider keys of its own. |
| 10 | Paid calls | The owner approved an estimate of at most three calls and US$0.30 in total, across both keys, before they were made. |
| 10 | Result | The ledger, the run log, and OpenRouter agree on the cost of each paid call. |

### Completion

| Item | Rule |
|---|---|
| Real Provider | It closes after all ten PRs merge, the acceptance checks pass, and no open decision is left. |
| Merge decision | Every PR touches [protected paths](../architecture.md#protected-paths), so the project owner decides. |

## Deferred work

| Work | Until |
|---|---|
| Reading only the needed part of the run log | Phase 4, before scheduling, if a new measurement shows a need |
| Checking the whole ledger less often | Phase 4, before scheduling, if a new measurement shows a need |

With 15,000 calls in the ledger, which takes over a year at the current limits, one call took about
0.4 seconds on a development machine. Opening a run log of 40,000 records took about 0.3 seconds.
