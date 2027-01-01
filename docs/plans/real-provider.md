# Real Provider

**Status** — Confirmed, not started · **Milestone** — Real Provider

Connect the agent to OpenRouter under the [experiment rules](../experiment-rules.md), after moving it
into a process that can reach neither the key nor the ledger. It comes between
Phase 1 and Phase 2 of the [roadmap](../../README.md#roadmap).

## Scope

| Area | Acceptance |
|---|---|
| Isolation | The agent runs in its own process and meets every [isolation prerequisite](#isolation-prerequisites). |
| Recovery | After an interruption at any point, the run log names the call, and the ledger shows whether it was reserved and what it cost. |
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

    A->>S: Work ID, decision, and request
    S->>S: Check step, time, and work ID
    S->>S: Record the request with a new call ID
    S->>B: Call with this call ID
    B->>B: Check limits and reserve
    B->>M: Send once with a timeout
    M-->>B: Answer, cost, and provider ID
    B->>B: Settle
    B-->>S: Outcome
    S->>S: Record the outcome and progress
    S-->>A: Outcome
```

### Module changes

| Module | Change | May import |
|---|---|---|
| `protocol` (new) | Request and outcome types, and the messages between the two processes | — |
| `supervisor` (new) | Starts and ends the agent process, applies step and time limits, and writes every run record | `budget`, `protocol`, `state` |
| `agent` | Decides only, and no longer writes records or reads state | `protocol` |
| `budget` | Takes the call ID from its caller and uses the types of `protocol` | `ledger`, `llm`, `protocol` |
| `llm` | Adds the OpenRouter client and reading the key's usage | — |
| `ledger` | Splits `store.py`, and stores the provider's ID of a call | — |

### Isolation prerequisites

Each row is a [prerequisite for a real API key](../architecture.md#process-isolation).

| Prerequisite | Met by | PR |
|---|---|---|
| Gateway in a separate process | The supervisor process holds `budget` | 5 |
| Step and time limits outside the agent process | The supervisor counts steps, and ends the agent process when its time is up | 5 |
| No access to the key | The agent process starts without the key in its environment, files, or messages | 6 |
| No write access to the ledger and code | The agent process sees neither `data/` nor a writable copy of the code | 6 |
| No way to run `freelunch.admin` | The code that the agent process can see does not contain `admin` | 6 |
| No access to `data/` | The agent process does not see the folder | 6 |
| Comparison with the provider's usage records | The [comparison](#decision-details) at the start of every run | 8 |
| Overspending is blocked | Tests of the whole path against the local stand-in provider | 7 |

## Decisions

The project owner accepted these on 2027-01-01. The PR in the last column writes each one into the
rules documents, which take precedence from then on.

| # | Question | Decision | PR |
|---|---|---|---|
| 1 | How usage is compared, and the response to a mismatch | At the start of every run, compare the month's totals, and block if OpenRouter reports more than the ledger | 8 |
| 2 | Response to a leaked key | Disable the key at OpenRouter first, then stop the agent, compare usage, and replace the key | 7 |
| 3 | How prompt changes are reviewed and tested | Keep prompts in the repo, change them only by PR, and log the prompt's SHA-256 with each request | 4 |
| 4 | How each isolation prerequisite is met | Run the agent in a container without a network or mounted folders | 6 |
| 5 | Whether the development key counts toward the allowance | No: it has its own key, its own ledger, and a monthly limit of US$2 set at OpenRouter | 7 |
| 6 | What happens when a model that the request did not name answers | Settle the reported cost, treat the call as failed, and block | 7 |
| 7 | Whether a settlement stores the provider's ID | Yes, in a field of its own | 3 |
| 8 | How a run shows that its last call cost more than its reservation | End the run with the reason `blocked` and an error status, also when no work is left | 4 |
| 9 | How progress identifies a work item | By a fixed text ID, with the SHA-256 of its request | 4 |
| 10 | Which model is approved first | One inexpensive model, with its price confirmed in the PR that approves it | 9 |

One choice is still open: PR 9 proposes the model of decision 10, and the project owner decides.

### Decision details

| Comparison (1) | Rule |
|---|---|
| Source | The key's own `usage_monthly`, which OpenRouter counts by [UTC month](https://openrouter.ai/docs/api-reference/limits). |
| When | After recovery and before the agent starts. |
| Provider above ledger | Append a block with both totals, and refuse the run. |
| No tolerance | The ledger rounds every cost up, so it can never be below the provider by rounding. |
| Month boundary | Also count calls reserved in the last 120 seconds of the previous month, which the provider may count in the new one. |
| Provider below ledger | Continue, because the ledger counts unknown costs at their reservations and the provider's count can lag. |
| Usage cannot be read | Refuse the run. |
| After a mismatch | A human finds the cause, then stops, enters opening spend with the provider's totals, resumes, and lifts. |

| Keys (2, 5) | Rule |
|---|---|
| Backstop | The live key has a monthly limit of US$10 at OpenRouter, apart from the limits in `budget`. |
| Separate keys | Development uses another key and a ledger named `dev`, which does not count toward the experiment. |
| Possibly leaked | Treat a key that may have leaked as leaked. |
| Replaced key | A human compares the old key's usage once more, because a new key starts at zero. |
| Shown to the public | Publish the development spending with the results, apart from operating costs. |

| Agent process (4) | Rule |
|---|---|
| Container | It has no network, no mounted folder, a read-only file system, and a user without privileges. |
| Content | Its image holds only `agent`, `protocol`, and `clock`. |
| Channel | It talks to the supervisor only through its standard input and output. |
| Messages | The supervisor limits the size of each message and checks every field, and any other message ends the run. |
| Fake model | A run with the fake model may use a plain child process, so the demo needs no container. |
| Real model | A run with a real provider is refused without the container. |

| Work items (9) | Rule |
|---|---|
| ID | It never changes and is never used for other work, so items can be added or moved. |
| Changed request | A finished or interrupted item whose request has another SHA-256 refuses the run, because changed work needs a new ID. |
| Call ID | The request record holds it before the call is reserved. |

| After an interruption, the ledger has | Meaning | The next run |
|---|---|---|
| No reservation for the call | It was never sent | Asks again |
| An open reservation | It may have been sent | Settles it at the reservation and logs it as unknown, then asks again as a new call |
| A settlement | It was sent, and its answer is lost | Logs it as unknown with its cost, then asks again as a new call |

Asking again can cost the same work twice, up to US$0.10 each time. The
[experiment rules](../experiment-rules.md#3-how-the-agent-operates) already allow this for model calls
but not for external actions, which Phase 2 adds.

## PR plan

PRs 1 to 8 make no paid call. PR 9 makes the first ones, and only after the owner approves their
estimated cost.

```mermaid
flowchart LR
    P1["1 · Split store"] --> P3["3 · Ledger version 2"]
    P2["2 · Protocol types"] --> P4["4 · Records and work IDs"]
    P3 --> P4
    P4 --> P5["5 · Two processes"]
    P5 --> P6["6 · Isolation"]
    P3 --> P7["7 · OpenRouter client"]
    P6 --> P8["8 · Comparison"]
    P7 --> P8
    P8 --> P9["9 · First paid calls"]
```

| PR | Deliverable |
|---|---|
| 1 | `ledger/store.py` split into data types, reading and writing entries, and opening and checking files, with no change in behavior |
| 2 | `protocol`, so that importing `agent` no longer loads `ledger`, `llm`, or SQLite |
| 3 | Ledger schema version 2 with the provider's ID of a call, and live ledgers through `admin` |
| 4 | Run records written outside `agent`, with the call ID before the call, work IDs, and stricter masking |
| 5 | The agent in its own process, with step and time limits applied by the supervisor |
| 6 | The container for the agent process |
| 7 | The OpenRouter client and key handling, tested only against a local stand-in provider |
| 8 | The comparison with OpenRouter's usage at the start of a run |
| 9 | The first approved model, and the first paid calls with the development key and then the live key |

### PR acceptance

| PR | Check | Passes when |
|---|---|---|
| 1–8 | Checks | The [architecture checks](../architecture.md#dependencies-and-checks) pass, and `supervisor` has 100% coverage like the money modules. |
| 1 | No change | Existing tests pass with only their imports changed, and the ledger schema is the same. |
| 2 | Imports | A test in a new process imports `agent` and finds neither `ledger`, `llm`, nor `sqlite3` loaded. |
| 3 | Provider ID | A settlement stores the provider's ID or none, and an unrecorded cost keeps it through a repair. |
| 3 | Old ledgers | A version 1 ledger is refused, which affects only test ledgers. |
| 3 | Live ledgers | `admin create` makes a ledger marked `live`, which refuses the fake model. |
| 3 | Unreadable live ledgers | `admin replace` and `admin restore` accept `--mark live` for an old ledger that cannot be read. |
| 4 | Trusted records | `agent` has no way to write a record, a cost, or progress. |
| 4 | Interruptions | A test ends the process before the reservation, before the settlement, and before the answer is recorded, and each time the next run logs the right meaning and call ID. |
| 4 | Work IDs | Adding or moving items keeps the progress, and a changed request under an old ID is refused. |
| 4 | Overrun | A run whose last call costs more than its reservation ends with `blocked` and an error status. |
| 4 | Secrets in Markdown | The run log masks `x` in `**Password:** x`, `**Password**: x`, `` `password`: x ``, and `` `password`: `x` ``. |
| 4 | Printed records | Text from a model cannot look like another field of a printed record. |
| 5 | Limits | An agent that never answers, or asks for more steps than allowed, is ended by the supervisor. |
| 5 | Bad messages | A message that is too long, damaged, or out of order ends the run without a model call. |
| 5 | Crash | When either process ends, the other one ends too, and no cost is lost. |
| 6 | Isolation | Code run as the agent cannot reach a network, `data/`, the key, or `freelunch.admin`, and cannot write its own code. |
| 6 | Required | A real provider without the container is refused before the key is read. |
| 7 | Request | It names the approved models, the maximum output tokens, and the approved price as `max_price`, allows only providers that do not collect data, and is sent once. |
| 7 | Whole timeout | The timeout covers the whole call, also when a provider sends one byte at a time. |
| 7 | Errors | Each [error](../architecture.md#errors) settles as required, including an error inside a response with status 200. |
| 7 | Cost | The reported cost is read as `Decimal`, and never as `float`. |
| 7 | Other model | An answer from a model that the request did not name follows decision 6. |
| 7 | Key | No log, record, error, or message to the agent holds the key. |
| 7 | Overspending | Calls through the whole path cannot pass the call, day, or month limit. |
| 8 | Comparison | Totals that are equal, above, below, and unreadable, and a call at the month boundary, each follow decision 1. |
| 9 | Approval | The PR confirms the model's list price, that the [input token bound](../architecture.md#requests) holds, and that it charges for nothing but tokens. |
| 9 | Paid calls | The owner approved an estimate of at most three calls and US$0.30 before they were made. |
| 9 | Result | The ledger, the run log, and OpenRouter agree on the cost of each paid call. |

### Completion

| Item | Rule |
|---|---|
| Real Provider | It closes after all nine PRs merge, the acceptance checks pass, and no open decision is left. |
| Merge decision | Every PR touches [protected paths](../architecture.md#protected-paths), so the project owner decides. |

## Deferred work

| Work | Until |
|---|---|
| Splitting `admin/plans.py`, and moving its shared display functions out | The next new or changed `admin` command that records money |
| Comparing structured values instead of shown text after a confirmation in `admin` | The same change |
| One function for whether an entry already handled an unrecorded-cost line, which `admin` now decides in two places | The same change |
| Reading only the needed part of the run log | Phase 4, before scheduling, if a new measurement shows a need |
| Checking the whole ledger less often | Phase 4, before scheduling, if a new measurement shows a need |

With 15,000 calls in the ledger, which takes over a year at the current limits, one call took about
0.4 seconds on a development machine. Opening a run log of 40,000 records took about 0.3 seconds.
