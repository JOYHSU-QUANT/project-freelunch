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
| Not income | Pending payments, seed capital, and the model allowance |
| Related people | Exclude money from the owner, friends, or family, including payment for work. |

| Costs | Rule |
|---|---|
| Included | Model API, hosting, domains, paid tools, and platform and payment fees |
| Who pays | Count them regardless of who pays or whether seed capital funds them. |
| Timing | Use the payment month by default. |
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
| Currency | Keep the ledger in USD. |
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
| Price | Use the list price of the most expensive eligible model. |
| Worst case | Include all input tokens, maximum output tokens including reasoning, and any other possible charge. |
| Retries | Reserve again for each one. |
| Per-call limit | Apply it to the reservation. |
| Daily and monthly limits | Apply them to settled costs plus open reservations. |
| Boundary | Exactly at the limit is allowed. |
| Uncertain budget | Reject the call if the remaining budget cannot be confirmed. |
| Unused allowance | It expires at month end. |

| Settle and block | Rule |
|---|---|
| Period | Use the reservation's day and month. |
| Amount | Charge the actual cost, or the reservation if the cost is unavailable. |
| After a crash | On startup, settle open reservations at their reserved amounts. |
| Overrun | Record the full cost and reject further calls. |
| Lifting a block | Only a human can lift it, with the time and reason recorded. |
| Persistence | Restarts and calendar rollover preserve the block. |

| Control | Rule |
|---|---|
| Enforcement | Code outside the agent enforces limits. |
| Agent | It cannot change limits or ledger entries. |
| Changes | A human changes limits via a PR the project owner decides whether to merge. |
| Non-model costs | They count toward success but use none of the model allowance. |
| Agent's non-model costs | Each requires human approval. |
| Seed capital | Each use of the separate US$100 requires human approval. |

## 3. How the agent operates

```mermaid
flowchart LR
    Start["Start"] --> Read["Read state and remaining budget"]
    Read --> Act["Decide and act"]
    Act --> Record["Record result"]
    Record --> Done{"Work done or limit reached?"}
    Done -->|No| Read
    Done -->|Yes| Save["Save state and exit"]
```

| Area | Rule |
|---|---|
| Start | A human starts runs until Phase 4. |
| Schedule | Start with one scheduled run a day and allow at most two. |
| Concurrency | Allow only one active run. |
| Run limits | Exit at a spending, step, or time limit. |
| Limit values | Set step and time limits during implementation. |
| Limit and schedule changes | Only a human can change step limits, time limits, or the schedule. |
| Resume | Continue from recorded state after interruption. |
| Unknown outcomes | Do not retry those external actions automatically. |
| Stop | A human can stop the agent at any time, preventing new runs and model calls. |
| Stop persistence | A stop survives restart, and the agent cannot lift it. |
| Run record | From the first run, log the model, usage, cost, decision summary, and result. |
| Privacy | Keep keys and personal data out of records. |

## 4. Technology

| Area | Choice |
|---|---|
| Runtime and storage | Python and SQLite |
| Provider | OpenRouter with separate development and live keys |
| Phase 1 environment | Local only |
| Phase 1 order | Implement the budget gateway, ledger, and agent loop with a fake model first. |
| Before a real API | Demonstrate that overspending is blocked. |

## 5. To be decided later

| Before | Decision |
|---|---|
| Phase 2 | Which actions the agent may take independently and which need human approval |
| Phase 2 | How to request approval and what happens when there is no reply |
| Phase 5 | Responsibility for the receiving account, taxes, and platform terms |
| Phase 5 | Prohibited ways of earning, including spam, fake reviews, impersonation, and high-risk trading |
| Phase 5 | Conditions for requesting seed capital |
| Phase 5 | Experiment duration and the loss that stops it |

| Until decided | Rule |
|---|---|
| Allowed | The agent may explore business models within the rules. |
| Prohibited | Publishing content, sending or receiving payments, and entering agreements on anyone's behalf |
