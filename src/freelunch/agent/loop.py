"""One run: take the next work item, ask `budget`, and record what came of it."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from freelunch.budget import (
    Answered,
    CallRequest,
    Failed,
    Reason,
    Rejected,
    Run,
    SettlementFailed,
)
from freelunch.state import Event, RunLog, StateError


@dataclass(frozen=True)
class WorkItem:
    """One model call, and the decision to make it, which the run log keeps."""

    decision: str
    request: CallRequest


class Ending(StrEnum):
    """Why a run ended, if `budget` did not refuse to let it go on."""

    DONE = "done"
    CALL_FAILED = "call_failed"
    SETTLEMENT_FAILED = "settlement_failed"


def run_agent(run: Run, log: RunLog, work: Sequence[WorkItem]) -> Ending | Reason:
    """Continue the work where the log says, until it is done or the run must end.

    A record that cannot be saved raises a `StateError`, so no call can follow it.
    """
    ended = None
    step = 0
    while ended is None:
        step += 1
        ended = _step(step, run, log, work)
    log.add(Event.END, reason=ended)
    return ended


def _step(step: int, run: Run, log: RunLog, work: Sequence[WorkItem]) -> Ending | Reason | None:
    """Do the next work item, and return why the run ends if it must."""
    if log.next_item >= len(work):
        return Ending.DONE
    allowance = run.begin_step()
    if isinstance(allowance, Rejected):
        log.add(Event.REJECTED, step=step, reason=allowance.reason, detail=allowance.detail)
        return allowance.reason
    item = work[log.next_item]
    request = item.request
    log.add(
        Event.REQUEST,
        step=step,
        detail=item.decision,
        models=request.models,
        prompt_length=len(request.prompt),
        max_output_tokens=request.max_output_tokens,
    )
    outcome = run.call(request)
    if isinstance(outcome, Rejected):
        # A call above its own limit would be refused again, so go on to the next item.
        skip = outcome.reason is Reason.CALL_LIMIT
        log.add(
            Event.REJECTED,
            next_item=log.next_item + 1 if skip else None,
            step=step,
            reason=outcome.reason,
            detail=outcome.detail,
        )
        return None if skip else outcome.reason
    call = outcome.call if isinstance(outcome, SettlementFailed) else outcome
    unsettled = outcome.detail if isinstance(outcome, SettlementFailed) else None
    try:
        return _record(log, step, call, unsettled)
    except StateError as error:
        # The run log may lack this call now, so the message must name it.
        made = f"call {call.call_id} cost {call.cost_micro_usd} micro-USD"
        settlement = "" if unsettled is None else f" and could not be settled ({unsettled})"
        raise StateError(f"{error}; {made}{settlement}") from error


def _record(
    log: RunLog, step: int, call: Answered | Failed, unsettled: str | None
) -> Ending | None:
    """Record a call that was made, and why its cost could not be settled, if it was not."""
    ended = None
    if isinstance(call, Failed):
        log.add(
            Event.FAILED,
            step=step,
            detail=call.detail,
            call_id=call.call_id,
            cost_micro_usd=call.cost_micro_usd,
            note=call.note,
        )
        ended = Ending.CALL_FAILED  # It may have cost money, so this run does not repeat it.
    else:
        log.add(
            Event.ANSWERED,
            next_item=log.next_item + 1,
            step=step,
            detail=call.text,
            models=(call.model,),
            call_id=call.call_id,
            cost_micro_usd=call.cost_micro_usd,
            note=call.note,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
        )
    if unsettled is None:
        return ended
    log.add(
        Event.SETTLEMENT_FAILED,
        step=step,
        detail=unsettled,
        call_id=call.call_id,
        cost_micro_usd=call.cost_micro_usd,
    )
    return Ending.SETTLEMENT_FAILED
