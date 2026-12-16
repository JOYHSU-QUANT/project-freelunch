# 🍱 Project FreeLunch

> Even AI has to earn its lunch.

An experiment in autonomous AI and financial self-sufficiency.

## The Experiment

Can an AI agent earn enough to pay its own bills?

- **Monthly allowance:** US$10 (OpenRouter)
- **Seed capital:** US$100 (available upon approval)
- **Business model:** Undefined
- **Goal:** Financial self-sufficiency

The agent decides what opportunities to pursue, what resources to request, and how to allocate its budget within externally enforced financial, safety, and permission limits.

See the [experiment rules](docs/experiment-rules.md) (draft) for how success is measured, the spending limits, and how the agent operates.

**Think. Build. Earn. Repeat.**

## Planned System Architecture

```mermaid
flowchart TB

    RUN["Deployment & Scheduler"]

    CORE["Autonomous Agent Runtime<br/>Goals · Planning · Decisions<br/>Model Routing"]

    STATE[("Persistent State & Ledger")]

    BUD["Budget Gateway<br/>Spending Limits"]

    LLM["OpenRouter<br/>$10 / Month"]

    HUMAN["Human Approval<br/>$100 Seed Capital<br/>Resource Requests"]

    MCP["MCP System<br/>Tools · Sandbox · Permissions"]

    RAG["RAG & Memory<br/>Context Engineering"]

    EVAL["Evaluation & Observability<br/>Quality · Safety · Tracing"]

    WORLD["External World<br/>Opportunity Exploration<br/>Value Creation"]

    UI["Frontend Dashboard<br/>Finances · Activities · Creations"]

    RUN --> CORE
    CORE <--> BUD <--> LLM
    CORE <--> STATE
    CORE <--> RAG
    CORE <--> MCP
    CORE <-->|Resource Requests| HUMAN
    HUMAN -->|Authorized Resources| MCP
    MCP <--> WORLD

    CORE --> EVAL
    BUD --> STATE
    MCP --> STATE
    EVAL --> STATE
    STATE -->|Read-only| UI

    subgraph LEGEND["Development Roadmap"]
        direction LR
        L1["Phase 1<br/>Agent Core"]
        L2["Phase 2<br/>MCP & Tools"]
        L3["Phase 3<br/>Context & Memory"]
        L4["Phase 4<br/>AgentOps"]
        L5["Phase 5<br/>Live Experiment"]

        L1 ~~~ L2 ~~~ L3 ~~~ L4 ~~~ L5
    end

    UI ~~~ LEGEND

    classDef p1 fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A,stroke-width:2px
    classDef p2 fill:#DCFCE7,stroke:#16A34A,color:#14532D,stroke-width:2px
    classDef p3 fill:#FEF3C7,stroke:#D97706,color:#78350F,stroke-width:2px
    classDef p4 fill:#F3E8FF,stroke:#9333EA,color:#581C87,stroke-width:2px
    classDef p5 fill:#FFE4E6,stroke:#E11D48,color:#9F1239,stroke-width:2px
    classDef ext fill:#F1F5F9,stroke:#94A3B8,color:#334155

    class CORE,STATE,BUD,L1 p1
    class MCP,HUMAN,L2 p2
    class RAG,L3 p3
    class RUN,EVAL,UI,L4 p4
    class WORLD,L5 p5
    class LLM ext
```

## Learning Resources

- [Google — 5-Day AI Agents Intensive Course](https://www.kaggle.com/learn-guide/5-day-agents)
- [Hugging Face × Anthropic — MCP Course](https://huggingface.co/learn/mcp-course/en/unit0/introduction)
- [DeepLearning.AI — Retrieval Augmented Generation](https://www.deeplearning.ai/courses/retrieval-augmented-generation)

## Status

🚧 Under development — an independent engineering experiment.

---

_The first question is not whether it can get rich. It is whether it can pay its own API bill._
