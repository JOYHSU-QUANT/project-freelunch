# Phase 1 · Agent Core

**Status** — Draft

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
        B-->>A: Reject with reason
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
            B-->>A: Settlement failure
        end
    end
```

## PR plan

```mermaid
flowchart LR
    PR1["1 · Test ledger"] --> PR2["2 · Budget gateway"]
    PR2 --> PR3["3 · Recovery and administration"]
    PR3 --> PR4["4 · Local agent run"]
```

| PR | Deliverable |
|---|---|
| 1 | Append-only SQLite ledger, run lock, test-ledger initialization, opening spend, and stop/block controls |
| 2 | Fake model, reservation, model call, settlement, rejection reasons, and saving unrecorded costs |
| 3 | Startup recovery, unrecorded-cost repair, ledger restore, and remaining human ledger entries |
| 4 | Manual entry point, agent loop, progress, and run records |

### PR acceptance

| PR | Check | Passes when |
|---|---|---|
| 1 | Imports | Tests enforce the [module boundaries](../architecture.md#modules). |
| 1 | Append-only | Updates, deletes, replacements, and duplicate settlements are rejected. |
| 1 | Opening the ledger | A missing ledger and both test/live mark mismatches are rejected. |
| 1 | Mark test | A fake provider configuration stands in for the real provider. |
| 1 | Controls | A block can be recorded while stopped. |
| 1 | Interrupted creation | No run can start, and the command can be repeated. |
| 1 | Resume and lift | Both are refused before opening spend. |
| 1 | Opening spend | It is refused without the run lock, while not stopped, or if the UTC day changes. |
| 2 | Limits | The exact limit passes and one micro-USD over is rejected. |
| 2 | Concurrency | Concurrent reservations cannot exceed a limit. |
| 2 | UTC rollover | A settlement uses its reservation's day and month. |
| 2 | Provider errors | Each settles as the [error rules](../architecture.md#errors) require. |
| 2 | Overrun | The full cost is recorded and further calls are blocked. |
| 2 | Failed settlement | The unrecorded cost is saved and further calls are refused. |
| 3 | Crash recovery | Open reservations settle at their reserved amounts. |
| 3 | Repair | Unrecorded costs are settled after a failed settlement. |
| 3 | Replacement | An existing unrecorded-cost file is archived with the old ledger. |
| 3 | Interrupted restore | A repeated command shows every archived unrecorded-cost file from the current UTC month. |
| 3 | Restored backup | Opening spend from before the latest restore does not allow resume or lift. |
| 4 | Full path | A fake-model run completes and logs rejection reasons. |
| 4 | Startup | A second active run or unrecorded costs prevent a run. |
| 4 | Run limits | The run saves state and exits at each limit. |
| 4 | Restart | Stop and block persist, and the agent resumes from recorded state. |

### Completion

| Item | Rule |
|---|---|
| Phase 1 | It closes after all four PRs merge and the acceptance checks pass. |
| Merge decision | All four PRs are expected to touch [protected paths](../architecture.md#protected-paths), so the project owner decides. |

## Decisions and prerequisites

| Item | When |
|---|---|
| Confirm the fake-model completion criteria and PR order | Before PR 1 |
| Set the call timeout in `budget/limits.py` | In PR 2 |
| Set the step and run time limits in `budget/limits.py` | In PR 4 |
| Check the applicable [process isolation and provider prerequisites](../architecture.md#process-isolation) | Before connecting a real key or enabling agent code execution or file writes |
