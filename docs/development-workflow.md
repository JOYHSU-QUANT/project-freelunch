# Development Workflow

```mermaid
flowchart LR
    Plan[Confirm phase plan] --> Implement[Implement one PR]
    Implement --> Verify[Verify acceptance]
    Verify --> Review[Review and merge]
    Review --> Done{Phase acceptance met?}
    Done -->|No, PRs remain| Implement
    Done -->|No, criteria fail| Update[Update and confirm plan]
    Update --> Implement
    Done -->|Yes| Close[Record phase results]
```

| Step | Rule |
|---|---|
| Plan | Before implementation, add a plan under `docs/plans/`. |
| Plan contents | Include scope, acceptance criteria, a Mermaid architecture diagram, PR order and dependencies, and open decisions. |
| Confirm | Confirm the scope and acceptance criteria with the project owner. |
| Implement | Link the phase plan and record trade-offs in the PR. |
| Change the plan | If scope, module boundaries, or phase acceptance changes, update the plan and confirm it before continuing dependent work. |
| Resolve a pending item | The PR that sets a rule for an item in [To be decided later](experiment-rules.md#5-to-be-decided-later) removes that item. |
| Verify | Use the PR's acceptance criteria and the [architecture checks](architecture.md#dependencies-and-checks). |
| Report | Record the checks run, their results, and any that were skipped or failed. |
| Review and merge | Follow the [repo workflow](../CLAUDE.md#workflow) and the [protected paths rules](architecture.md#protected-paths). |
| Close the phase | Check the acceptance criteria against the merged code and mark the plan complete when they pass. |
| Open items | Before closing, move each unfinished decision or prerequisite in the plan to [To be decided later](experiment-rules.md#5-to-be-decided-later) or the next plan. |
| Phase results | Record the merged PR links and any deferred work with its acceptance criteria. |

## Documentation style

| Content | Format |
|---|---|
| Flows, states, and module relationships | Mermaid, with one topic and about 10 nodes at most per diagram |
| Rules, comparisons, and acceptance criteria | Tables, with one rule per row and at most one sentence per cell |
| Background and reasons | At most two sentences before a table or diagram, only where readers could misunderstand |
| Repeated content | Define it once and link to it elsewhere |
| Money, permission, and error conditions | Keep every condition, splitting long rules into more rows |
