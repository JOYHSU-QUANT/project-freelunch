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
from freelunch.state import Event, RunLog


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
    match outcome:
        case Rejected(reason, detail):
            # A call above its own limit would be refused again, so go on to the next item.
            skip = reason is Reason.CALL_LIMIT
            progress = log.next_item + 1 if skip else None
            log.add(Event.REJECTED, next_item=progress, step=step, reason=reason, detail=detail)
            return None if skip else reason
        case SettlementFailed(call, detail):
            _record(log, step, call)
            log.add(
                Event.SETTLEMENT_FAILED,
                step=step,
                detail=detail,
                call_id=call.call_id,
                cost_micro_usd=call.cost_micro_usd,
            )
            return Ending.SETTLEMENT_FAILED
        case _:
            return _record(log, step, outcome)


def _record(log: RunLog, step: int, call: Answered | Failed) -> Ending | None:
    """Record a call that was made. A failed one may have cost money, so it is not repeated."""
    if isinstance(call, Failed):
        log.add(
            Event.FAILED,
            step=step,
            detail=call.detail,
            call_id=call.call_id,
            cost_micro_usd=call.cost_micro_usd,
            note=call.note,
        )
        return Ending.CALL_FAILED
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
    return None
