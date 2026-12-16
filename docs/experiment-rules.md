# Experiment Rules

> Status: draft. These are the rules; the code that enforces them does not exist yet.

This document defines what counts as success, how money may be spent, and how the
agent operates. See the [README](../README.md) for the goal and architecture.

## 1. What counts as success

**For 3 consecutive calendar months, the income received each month is at least
that month's operating costs.**

| Item | How it is counted |
|---|---|
| Income | Money actually received that month, before fees and minus any refunds or chargebacks, whenever they happen. Pending payments do not count |
| Money from the project owner, friends or family | Not income, even as payment for work |
| Operating costs | Model API, hosting, domains, paid tools, and platform and payment fees, no matter who pays for them. Hosting and domains paid for by the project owner are included |
| Seed capital | Not income. Operating expenses paid from it still count as costs |
| US$10 monthly allowance | Not income. It is a spending limit, and whatever is used counts as a cost |
| Human time | Not a cost, but hours are logged and published with the results |

- The ledger is kept in US dollars. Other currencies are converted at the payment date's
  rate, and the source of the rate is recorded.
- Days and months follow UTC throughout this document.
- A cost counts in the month it is paid, with two exceptions. A cost covering several
  months is spread evenly over the months it covers, and model API costs count when the
  calls are made, not when credit is bought. Fees for buying credit are ordinary costs. The
  ledger still records the actual payment.
- A refund or chargeback of income or of a cost is applied to the months where the original
  amount was counted, not to the month of the refund. If it covers only part of the period,
  such as the unused months of an annual plan, it is applied only to the months being
  refunded. Otherwise it is split in the same proportions as the original amount.
- A refund does not restore any allowance in section 2.
- When a refund or a missed item changes an earlier month, that month is judged again.
- A month with zero costs does not qualify and restarts the 3-month count, so the agent
  cannot succeed by staying off.

## 2. Spending limits

These limits cover model calls, the only spending the budget gateway handles. Other costs
count toward section 1 but do not use up this allowance, and the agent cannot incur them
without human approval.

| Scope | Limit | When it is reached |
|---|---|---|
| Per month | US$10.00 | Reject all calls until next month |
| Per day | US$0.50 | Reject all calls until the next day |
| Per model call | US$0.10 | Reject the call |

The daily and per-call limits are starting values, to be adjusted once there is real
usage data. The daily limit is above the average of about US$0.33 so the agent can
spend more on days that need it. The monthly limit still applies.

- Before each call, reserve its worst-case cost: all input tokens plus the maximum output
  tokens, including reasoning tokens, and any other charge the call can incur, at the list
  price of the most expensive model it may be routed to. Every retry needs its own
  reservation.
- The per-call limit applies to the reserved amount. The daily and monthly limits apply to
  settled costs plus all open reservations. Reaching a limit exactly is allowed; going over
  it is not, and the call is not sent.
- A call belongs to the day and month in which it was reserved.
- After the call, settle at the actual cost. If the actual cost is unavailable, charge the
  reserved amount. Reservations left open by a crash are settled the same way when the next
  run starts.
- If the actual cost is higher than the reserved amount, record the full actual cost and
  reject further calls until a human lifts the block. The agent cannot lift it, and neither a
  restart nor a new day or month does. Each lift is recorded with its time and reason.
- If the remaining budget cannot be confirmed, reject the call.
- Unused allowance does not carry over to the next month.
- Limits are enforced by code outside the agent. The agent cannot change the limits or
  the ledger records.
- Only a human can change a limit. The change goes through a PR that the project owner
  decides whether to merge.

The US$100 seed capital is separate from this allowance. Every use of it needs human
approval.

## 3. How the agent operates

- A scheduler wakes the agent once a day to begin with, and at most twice a day. Until the
  scheduler is built in Phase 4, a human starts each run. The agent exits when its work is
  done; it does not run continuously.
- Each run reads the state and remaining budget, decides what to do, does it, and
  records the result.
- Each run has a step limit and a time limit, with values set during implementation. Like
  the spending limits, these and the schedule can only be changed by a human.
- A run that reaches a spending, step or time limit saves its state and ends.
- Only one run may be active at a time.
- After an interrupted run, the next one continues from the recorded state. External
  actions with an unknown outcome are not retried automatically.
- A human can stop the agent at any time. While stopped, no run starts and every model call
  is rejected. The agent cannot lift that stop, and it survives a restart.

From the first run onward, record the model, usage, cost, decision summary and result.
These records must not contain keys or personal data.

## 4. Technology

- Language: Python
- State and ledger: SQLite
- Model provider: OpenRouter, with separate keys for development and the live experiment
- Environment: Phase 1 runs locally and is not deployed

Phase 1 builds the budget gateway, ledger and agent loop against a fake model first.
The real API is connected only after overspending is shown to be blocked.

## 5. To be decided later

**Before Phase 2**

- Which actions the agent may take on its own and which need human approval
- How approval is requested, and what happens when there is no reply

**Before Phase 5**

- Who is responsible for the receiving account, taxes and platform terms
- Prohibited ways of earning, such as spam, fake reviews, impersonating real people and
  high-risk trading
- The conditions for requesting seed capital
- How long the experiment runs, and the loss at which it stops

Until these are decided, the agent must not publish content, send or receive payments,
or enter into agreements on anyone's behalf.

The business model is deliberately left open. The agent explores it within these rules.
