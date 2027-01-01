"""Starts one run: `python -m freelunch <ledger name>`. See docs/architecture.md."""

import argparse
import dataclasses
import sys
from collections.abc import Sequence

from freelunch.agent import DEMO, Ending, WorkItem, run_agent
from freelunch.budget import Gateway, Reason, Rejected, Run
from freelunch.clock import MonotonicClock, SystemMonotonicClock, SystemUtcClock, UtcClock
from freelunch.ledger import LedgerError, ledger_path, require_ledger
from freelunch.llm import FakeModel, ModelClient
from freelunch.state import (
    LockHeldError,
    Record,
    StateError,
    if_unsaved,
    open_run_log,
    printable,
    run_lock,
    show,
)


def main(
    arguments: Sequence[str],
    clock: UtcClock,
    monotonic: MonotonicClock,
    model: ModelClient,
    work: Sequence[WorkItem],
) -> int:
    """Run the agent once and return the exit status, which is 0 only if its work is done."""
    parser = argparse.ArgumentParser(prog="python -m freelunch", description="Run the agent once.")
    parser.add_argument("ledger", help="the ledger's name, such as main")
    name = parser.parse_args(arguments).ledger
    ended: Ending | Reason | None = None
    try:
        path = ledger_path(name)
        require_ledger(path)  # First, so that a mistyped name creates no files.
        with run_lock(path), open_run_log(path, clock) as log:
            gateway = Gateway(path, clock, model)
            recovered = gateway.recover()
            if isinstance(recovered, Rejected):
                return _failed(f"run refused: {recovered.reason}: {recovered.detail}")
            calls = [(call.call_id, call.reserved_micro_usd) for call in recovered]
            # Each call is settled only once, so no later run could name it.
            with if_unsaved(
                *(f"call {id_} was settled at {cost} micro-USD" for id_, cost in calls)
            ):
                log.start(calls)
            ended = run_agent(Run(gateway, monotonic), log, work)
            records = log.records()
        show(*(_line(record) for record in records if record.run == records[-1].run))
        show(f"The run ended: {ended}")
    except (LedgerError, LockHeldError, OSError, StateError) as error:
        if ended is None:
            return _failed(f"run failed: {error}")
        return _failed(f"the run ended: {ended}, but its records could not be shown: {error}")
    return 0 if ended is Ending.DONE else 1


def _failed(problem: str) -> int:
    print(printable(problem), file=sys.stderr)
    return 1


def _line(record: Record) -> str:
    values = ", ".join(
        f"{name}={value}"
        for name, value in dataclasses.asdict(record).items()
        if name not in ("id", "run", "event", "written_at") and value is not None
    )
    return f"{record.written_at} {record.event}: {values}"


if __name__ == "__main__":
    sys.exit(
        main(sys.argv[1:], SystemUtcClock(), SystemMonotonicClock(), FakeModel(), DEMO),
    )
