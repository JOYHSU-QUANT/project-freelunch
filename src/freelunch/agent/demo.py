"""The fixed work of Phase 1: one ordinary call, and one that `budget` must refuse."""

from freelunch.agent.loop import WorkItem
from freelunch.budget import CallRequest

DEMO = (
    WorkItem(
        "ask the small model for one idea, within every limit",
        CallRequest(("fake/small",), "Name one service that an AI agent could sell.", 200),
    ),
    WorkItem(
        "ask the large model for a full plan, which costs more than one call may",
        CallRequest(("fake/large",), "Write a full business plan for that service.", 20_000),
    ),
)
