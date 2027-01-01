# Experiment Rules

**Status** — Draft. See the [Phase 1 plan](plans/phase-01-agent-core.md).

All days and months in these rules follow UTC.

## 1. What counts as success

In each of **three consecutive calendar months**, received income must cover operating costs.

| Judging | Rule |
|---|---|
| Zero-cost month | It does not qualify and restarts the count. |
| Later changes | Reassess earlier months when refunds or missed entries change their totals. |

| Income | Rule |
|---|---|
| Amount | Count money received, before fees and net of refunds and chargebacks. |
| Timing | Count the full amount in the month it was received, even if it pays for several months. |
| Not income | Pending payments, seed capital, and the model allowance |
| Related people | Exclude money from the owner, friends, or family, including payment for work. |

| Costs | Rule |
|---|---|
| Included | Model API, hosting, domains, paid tools, and platform and payment fees |
| Who pays | Count them regardless of who pays or whether seed capital funds them. |
| Timing | Use the payment month by default, and always for a cost of a single month. |
| Multi-month costs | Spread them evenly over the months covered. |
| Model costs | Count them when calls are made. |
| Credit purchases | Record the payment and count only its fee as an ordinary cost. |
| Human time | Log and publish hours with the results, but exclude them from costs. |

| Adjustments | Rule |
|---|---|
| Refunds and chargebacks | Apply them to the original accounting months. |
| Refund for part of a period | Use only the affected months. |
| Other refunds | Split them in the original proportions. |
| Model allowance | Refunds never restore it. |

| Currency | Rule |
|---|---|
| Ledger | Keep it in USD. |
| Conversion | Use the payment-date rate and record its source. |

## 2. Spending limits

| Scope | Model allowance | Effect at limit |
|---|---|---|
| Month | US$10.00 | Reject further calls until next month |
| Day | US$0.50 | Reject further calls until next day |
| Model call | US$0.10 | Reject calls above this reservation amount |

The daily and per-call limits are starting values to revisit with real usage data. The daily
limit allows spending above the daily average while the monthly cap still applies.

```mermaid
flowchart LR
    Reserve["Reserve worst-case cost"] --> Check{"Within all limits?"}
    Check -->|No or uncertain| Reject["Reject call"]
    Check -->|Yes| Call["Call model"]
    Call --> Settle["Settle actual cost"]
    Settle --> Over{"Above reservation?"}
    Over -->|Yes| Block["Block until a human lifts it"]
    Over -->|No| Next["Allow next call"]
```

| Reserve and check | Rule |
|---|---|
| Price | Use the list price of the most expensive model the request may be routed to. |
| Approved models | Reject a request that could use a model outside the approved list. |
| Worst case | Include all input tokens, maximum output tokens including reasoning, and any other possible charge. |
| Retries | Reserve again for each one. |
| Per-call limit | Apply it to the reservation. |
| Daily and monthly limits | Apply them to settled costs plus open reservations. |
| Boundary | Exactly at the limit is allowed. |
| Uncertain budget | Reject the call if the remaining budget cannot be confirmed. |

| Settle and block | Rule |
|---|---|
| Period | Use the reservation's day and month. |
| Amount | Charge the actual cost, or the reservation if the cost is unavailable. |
| Zero cost | Treat a zero cost reported for a paid model as unavailable. |
| Never sent | Settle at zero only if the request provably never left. |
| After a crash | On startup, settle open reservations at their reserved amounts. |
| Overrun | Record the full cost and block further calls. |
| Lifting a block | Only a human can lift it. |
| Lift record | Record the time and reason. |
| Persistence | Restarts and calendar rollover preserve the block. |

| Control | Rule |
|---|---|
| Enforcement | Code outside the agent enforces limits. |
| Agent | It cannot change limits or ledger entries. |
| Changes | A human changes limits via a PR the project owner decides whether to merge. |
| Non-model costs | They count toward success but use none of the model allowance. |
| Agent's non-model costs | Each requires human approval. |
| Unused allowance | It expires at month end. |
| Seed capital | Each use of the separate US$100 requires human approval. |

## 3. How the agent operates

```mermaid
flowchart LR
    Start["Start"] --> Read["Read state and remaining budget"]
    Read --> Act["Decide and act"]
    Act --> Record["Record result"]
    Record --> Done{"Work done or must exit?"}
    Done -->|No| Read
    Done -->|Yes| Save["Save state and exit"]
```

| Area | Rule |
|---|---|
| Start | A human starts every run until Phase 4 delivers scheduling. |
| Schedule | Initially schedule one run a day, and never more than two. |
| Concurrency | Allow only one active run. |
| Lifetime | Each run exits when its work is done and never runs continuously. |
| Step | One step is one pass of the loop, with at most one model call. |
| Run limits | Save state and exit at a daily, monthly, step, or time limit. |
| Per-call rejection | The run may continue after a call exceeds the per-call limit, and the attempt uses up the step. |
| Other rejections | Save state and exit. |
| Limit values | A run has at most 20 steps and 30 minutes. |
| Limit and schedule changes | Only a human can change step limits, time limits, or the schedule. |
| Resume | Continue from recorded state after interruption. |
| Unknown outcomes | Do not automatically retry an external action whose outcome is unknown. |
| Interrupted model call | Log its outcome as unknown, after which the agent may ask again as a new call with a new reservation. |
| Stop | A human can stop the agent at any time, preventing new runs and model calls. |
| Stop persistence | A stop survives restart. |
| Lifting a stop | Only a human can lift it. |
| Run record | From the first run, log the model, usage, cost, decision summary, and result. |
| Failed record | If the run log or progress cannot be saved, make no further model calls and exit with an error. |
| Privacy | Keep keys and personal data out of records. |

## 4. Technology

| Area | Choice or rule |
|---|---|
| Runtime and storage | Python and SQLite |
| Provider | OpenRouter with separate development and live keys |
| Phase 1 environment | Local only |
| Phase 1 order | Implement the budget gateway, ledger, and agent loop with a fake model first. |
| Before a real API | Demonstrate that overspending is blocked. |

## 5. To be decided later

| Before | Decision |
|---|---|
| Real provider | How and how often provider usage is compared with the ledger, and the response to a mismatch |
| Real provider | How to respond to a leaked or possibly leaked key |
| Real provider | How prompt changes are reviewed and tested |
| Real provider | How each [process isolation and provider prerequisite](architecture.md#process-isolation) is met |
| Real provider | Whether calls with the development key count toward the model allowance |
| Real provider | What `budget` does if a model that the request did not name answers it |
| Real provider | Whether a settlement stores the provider's ID for the call |
| Real provider | How a run shows that its last call cost more than its reservation, and whether that run is a success |
| Real provider | How progress identifies a work item once the work is no longer a fixed list |
| Phase 2 | Which actions the agent may take independently and which need human approval |
| Phase 2 | How to request approval and what happens when there is no reply |
| Phase 2 | How the agent treats untrusted content from web pages and tools |
| Phase 2 | What data the agent may send out through tools and network requests |
| Phase 4 | Whether runs that a human starts count toward the daily limit on runs |
| Phase 5 | Responsibility for the receiving account, taxes, and platform terms |
| Phase 5 | Prohibited ways of earning, including spam, fake reviews, impersonation, and high-risk trading |
| Phase 5 | Conditions for requesting seed capital |
| Phase 5 | Experiment duration and the loss that stops it |

| Until decided | Rule |
|---|---|
| Allowed | The agent may explore business models within the rules. |
| Prohibited | Publishing content, sending or receiving payments, and entering agreements on anyone's behalf |
