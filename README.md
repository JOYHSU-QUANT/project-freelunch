# 🍱 Project FreeLunch

Can an AI agent earn enough to pay its own bills? The agent explores opportunities within
externally enforced spending, safety, and permission limits.

| Experiment | Baseline |
|---|---|
| Goal | Cover operating costs for three consecutive calendar months |
| Model allowance | US$10/month through OpenRouter |
| Seed capital | US$100 with human approval for each use |
| Business model | Open |
| Status | Under development |

See the [experiment rules](docs/experiment-rules.md) for accounting and spending limits.

## Planned System Architecture

```mermaid
flowchart TB
    Scheduler["Deployment & scheduler"] --> Agent["Agent runtime"]
    Agent <--> Budget["Budget gateway"] <--> Provider["OpenRouter"]
    Agent <--> State[("State & ledger")]
    Agent <--> Memory["RAG & memory"]
    Agent <--> Tools["MCP tools & sandbox"] <--> World["External world"]
    Agent <-->|Resource requests| Human["Human approval"]
    Human -->|Authorized resources| Tools
    Agent --> Evaluation["Evaluation & observability"]
    Budget --> State
    Tools --> State
    Evaluation --> State
    State -->|Read-only| Dashboard["Dashboard"]
```

## Roadmap

| Phase | Planned delivery |
|---|---|
| 1 (complete) | [Agent Core](docs/plans/phase-01-agent-core.md) · Runtime, state, ledger, and budget gateway |
| 1 → 2 | [Real Provider](docs/plans/real-provider.md) · OpenRouter, separate gateway process, and comparison with provider usage records |
| 2 | MCP & Tools · Tool permissions and human approval |
| 3 | Context & Memory · RAG and context engineering |
| 4 | AgentOps · Scheduling, deployment, evaluation, and dashboard |
| 5 | Live Experiment · Opportunity exploration and value creation |

## Local demo

It uses a fake model and a test ledger, so it costs nothing. Type `yes` when a command asks. New
ledgers start stopped and blocked, so a human must clear both first.

```bash
uv sync --locked
uv run python -m freelunch.admin create main --mark test
uv run python -m freelunch.admin opening-spend main --month-total-usd 0 --day-total-usd 0
uv run python -m freelunch.admin resume main --reason "start the demo"
uv run python -m freelunch.admin lift main --reason "start the demo"
uv run python -m freelunch main
```

The run makes one call, has one refused for its cost, and prints its records. The ledger and the
run log stay in `data/`, which Git ignores. Running it again makes no call, because its work is done.
To repeat the demo, move `data/main.state.db` away first.

See the [architecture](docs/architecture.md), [ledger rules](docs/ledger.md),
[testing rules](docs/testing.md), and [development workflow](docs/development-workflow.md).

## Learning Resources

- [Google — 5-Day AI Agents Intensive Course](https://www.kaggle.com/learn-guide/5-day-agents)
- [Hugging Face × Anthropic — MCP Course](https://huggingface.co/learn/mcp-course/en/unit0/introduction)
- [DeepLearning.AI — Retrieval Augmented Generation](https://www.deeplearning.ai/courses/retrieval-augmented-generation)
