"""The steps of a run: what the agent does next, what it records, and when it ends."""

import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from freelunch.agent import DEMO, Ending, WorkItem, run_agent
from freelunch.budget import Allowance, CallRequest, Gateway, Reason, Rejected, Run
from freelunch.budget.limits import DAY_MICRO_USD, MONTH_MICRO_USD
from freelunch.ledger import Kind, open_ledger, unrecorded_path
from freelunch.llm import FakeModel, ModelTimeoutError, NotSentError, Reply
from freelunch.state import Event, Record, StateError, open_run_log
from tests.budget.conftest import (
    OVER_THE_CALL_LIMIT,
    REQUEST,
    RESERVED,
    ActingModel,
    add_control,
    blocked,
    open_main,
    stopped,
)
from tests.conftest import ControlledClock, Stopwatch
from tests.ledger.conftest import entries
from tests.state.conftest import records_of

ITEM = WorkItem("say hello", REQUEST)
TOO_LARGE = WorkItem("ask for too much", OVER_THE_CALL_LIMIT)


@pytest.fixture
def path(clock: ControlledClock) -> Path:
    return open_main(clock)


def full_disk(saved: int) -> type[sqlite3.Connection]:
    """A connection on which only this many records can be saved."""

    class FullDisk(sqlite3.Connection):
        commits = -1  # The first one only prepares the file.

        def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
            if sql == "COMMIT":
                if self.commits >= saved:
                    raise sqlite3.OperationalError("database or disk is full")
                self.commits += 1
            return super().execute(sql, *args)

    return FullDisk


class Agent:
    """Runs the agent on one ledger, each time as a new run with a new gateway."""

    def __init__(self, path: Path, clock: ControlledClock, stopwatch: Stopwatch) -> None:
        self.path = path
        self.clock = clock
        self.stopwatch = stopwatch

    def run(
        self,
        *work: WorkItem,
        model: FakeModel | None = None,
        connection_type: type[sqlite3.Connection] = sqlite3.Connection,
    ) -> Ending | Reason:
        gateway = Gateway(self.path, self.clock, model or FakeModel())
        with open_run_log(self.path, self.clock, connection_type=connection_type) as log:
            log.start([])
            return run_agent(Run(gateway, self.stopwatch), log, work)

    def records(self) -> list[Record]:
        return records_of(self.path)

    def events(self) -> list[Event]:
        return [record.event for record in self.records()]

    def progress(self) -> int:
        return self.records()[-1].next_item


@pytest.fixture
def agent(path: Path, clock: ControlledClock, stopwatch: Stopwatch) -> Agent:
    return Agent(path, clock, stopwatch)


def test_the_demo_makes_one_call_and_has_one_rejected(agent: Agent) -> None:
    model = FakeModel()
    assert agent.run(*DEMO, model=model) is Ending.DONE
    [_, asked, answered, asked_more, rejected, end] = agent.records()
    assert (asked.event, asked.step, asked.models) == (Event.REQUEST, 1, "fake/small")
    assert asked.detail == DEMO[0].decision
    assert asked.prompt_length == len(DEMO[0].request.prompt)
    assert asked.max_output_tokens == DEMO[0].request.max_output_tokens
    settlement = entries(agent.path, agent.clock)[-1]
    assert (answered.event, answered.step, answered.next_item) == (Event.ANSWERED, 1, 1)
    assert (answered.detail, answered.models) == ("This is a fake reply.", "fake/small")
    assert (answered.call_id, answered.cost_micro_usd) == (
        settlement.call_id,
        settlement.amount_micro_usd,
    )
    assert (answered.input_tokens, answered.output_tokens, answered.note) == (9, 5, None)
    assert (asked_more.event, asked_more.step, asked_more.next_item) == (Event.REQUEST, 2, 1)
    assert (rejected.event, rejected.step, rejected.next_item) == (Event.REJECTED, 2, 2)
    assert rejected.reason == "call_limit"
    assert rejected.detail is not None and "above 100000" in rejected.detail
    assert (end.event, end.reason) == (Event.END, "done")
    assert len(model.requests) == 1


def test_finished_work_is_not_done_again(agent: Agent) -> None:
    agent.run(ITEM)
    stopped(agent.path, agent.clock)  # It needs no step, so nothing can refuse it.
    model = FakeModel()
    assert agent.run(ITEM, model=model) is Ending.DONE
    assert agent.events()[-2:] == [Event.START, Event.END]
    assert model.requests == []


def test_rejected_calls_count_toward_the_step_limit_and_the_next_run_goes_on(agent: Agent) -> None:
    work = [TOO_LARGE] * 19 + [ITEM] * 2
    for ending, last_step in ((Reason.STEP_LIMIT, 21), (Ending.DONE, 1)):
        model = FakeModel()
        assert agent.run(*work, model=model) is ending
        assert len(model.requests) == 1
        [last, end] = agent.records()[-2:]
        assert last.step == last_step
        assert (end.event, end.reason) == (Event.END, ending)
    assert [record.next_item for record in agent.records() if record.event is Event.END] == [20, 21]


@pytest.mark.parametrize(
    ("seconds", "events"),
    [
        (1800, [Event.START, Event.REJECTED, Event.END]),
        (1700, [Event.START, Event.REQUEST, Event.REJECTED, Event.END]),
    ],
    ids=["step", "call"],
)
def test_the_time_limit_ends_the_run(
    agent: Agent, stopwatch: Stopwatch, seconds: int, events: list[Event]
) -> None:
    run = Run(Gateway(agent.path, agent.clock, FakeModel()), stopwatch)
    stopwatch.time += seconds
    with open_run_log(agent.path, agent.clock) as log:
        log.start([])
        assert run_agent(run, log, [ITEM]) is Reason.TIME_LIMIT
    assert agent.events() == events
    assert agent.progress() == 0


@pytest.mark.parametrize(
    ("kind", "reason"), [(Kind.STOP, Reason.STOPPED), (Kind.BLOCK, Reason.BLOCKED)]
)
def test_a_control_during_a_call_ends_the_run_after_it(
    agent: Agent, kind: Kind, reason: Reason
) -> None:
    model = ActingModel(lambda: add_control(agent.path, agent.clock, kind))
    assert agent.run(ITEM, ITEM, model=model) is reason
    [answered, rejected, _] = agent.records()[-3:]
    assert answered.event is Event.ANSWERED
    assert (rejected.event, rejected.reason) == (Event.REJECTED, reason)
    assert rejected.detail is not None and rejected.detail.endswith(": checking")
    assert agent.progress() == 1
    assert len(model.requests) == 1


def _spending(micro_usd: int) -> Callable[[Path, ControlledClock], None]:
    def spend(path: Path, clock: ControlledClock) -> None:
        with open_ledger(path, clock) as ledger, ledger.write() as writer:
            writer.reserve("other", micro_usd)

    return spend


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (stopped, Reason.STOPPED),
        (blocked, Reason.BLOCKED),
        # What is left is enough for the cheapest call, but not for this one.
        (_spending(DAY_MICRO_USD - RESERVED + 1), Reason.DAY_LIMIT),
        (_spending(MONTH_MICRO_USD - RESERVED + 1), Reason.MONTH_LIMIT),
    ],
)
def test_a_rejection_after_the_step_began_ends_the_run_at_the_same_item(
    agent: Agent,
    stopwatch: Stopwatch,
    change: Callable[[Path, ControlledClock], None],
    reason: Reason,
) -> None:
    class LaterChange(Run):
        def begin_step(self) -> Allowance | Rejected:
            allowance = super().begin_step()
            change(agent.path, agent.clock)
            return allowance

    model = FakeModel()
    run = LaterChange(Gateway(agent.path, agent.clock, model), stopwatch)
    with open_run_log(agent.path, agent.clock) as log:
        log.start([])
        assert run_agent(run, log, [ITEM, ITEM]) is reason
    assert agent.events() == [Event.START, Event.REQUEST, Event.REJECTED, Event.END]
    assert agent.progress() == 0
    assert model.requests == []


def test_any_other_rejection_of_a_call_ends_the_run(agent: Agent) -> None:
    unapproved = WorkItem("ask another model", CallRequest(("other/model",), "", 1))
    model = FakeModel()
    assert agent.run(unapproved, ITEM, model=model) is Reason.UNAPPROVED_MODEL
    assert agent.events() == [Event.START, Event.REQUEST, Event.REJECTED, Event.END]
    assert agent.progress() == 0
    assert model.requests == []


@pytest.mark.parametrize(
    ("error", "cost"), [(ModelTimeoutError("too slow"), RESERVED), (NotSentError("refused"), 0)]
)
def test_a_failed_call_ends_the_run_and_only_the_next_run_asks_again(
    agent: Agent, error: Exception, cost: int
) -> None:
    model = FakeModel([error])
    assert agent.run(ITEM, model=model) is Ending.CALL_FAILED
    [failed, end] = agent.records()[-2:]
    assert (failed.event, failed.step, failed.cost_micro_usd) == (Event.FAILED, 1, cost)
    assert failed.detail == f"{type(error).__name__}: {error}"
    assert failed.note is not None
    assert failed.call_id == entries(agent.path, agent.clock)[-1].call_id
    assert (end.reason, end.next_item) == ("call_failed", 0)
    assert len(model.requests) == 1
    assert agent.run(ITEM) is Ending.DONE


@pytest.mark.parametrize(
    ("outcomes", "event", "progress"),
    [([], Event.ANSWERED, 1), ([ModelTimeoutError("too slow")], Event.FAILED, 0)],
)
def test_a_failed_settlement_keeps_the_outcome_and_ends_the_run(
    agent: Agent,
    clock: ControlledClock,
    outcomes: list[Exception],
    event: Event,
    progress: int,
) -> None:
    model = ActingModel(lambda: clock.advance(seconds=-1), outcomes)  # So it cannot settle.
    assert agent.run(ITEM, ITEM, model=model) is Ending.SETTLEMENT_FAILED
    [outcome, unsettled, end] = agent.records()[-3:]
    assert (outcome.event, outcome.next_item) == (event, progress)
    assert (unsettled.event, unsettled.step) == (Event.SETTLEMENT_FAILED, 1)
    assert unsettled.detail is not None and unsettled.detail.startswith("ClockBehindError")
    assert (unsettled.call_id, unsettled.cost_micro_usd) == (
        outcome.call_id,
        outcome.cost_micro_usd,
    )
    assert (end.reason, end.next_item) == ("settlement_failed", progress)
    assert unrecorded_path(agent.path).exists()
    assert len(model.requests) == 1


@pytest.mark.parametrize(
    ("saved", "calls"),
    [(1, 0), (2, 1), (3, 1), (4, 1), (5, 1)],
    ids=["request", "answer", "second-request", "rejection", "end"],
)
def test_a_record_that_cannot_be_saved_ends_the_run_without_another_call(
    agent: Agent, saved: int, calls: int
) -> None:
    model = FakeModel()
    with pytest.raises(StateError, match="disk is full"):
        agent.run(*DEMO, model=model, connection_type=full_disk(saved))
    assert len(agent.records()) == saved
    assert len(model.requests) == calls


@pytest.mark.parametrize("saved", [2, 3], ids=["outcome", "settlement-failure"])
@pytest.mark.parametrize("outcomes", [[], [ModelTimeoutError("too slow")]], ids=["answer", "error"])
def test_the_error_names_a_call_whose_outcome_is_not_recorded(
    agent: Agent, clock: ControlledClock, outcomes: list[Exception], saved: int
) -> None:
    model = ActingModel(lambda: clock.advance(seconds=-1), outcomes)  # So it cannot settle.
    with pytest.raises(StateError, match="disk is full") as error:
        agent.run(ITEM, model=model, connection_type=full_disk(saved))
    clock.advance(seconds=1)
    call = entries(agent.path, clock)[-1]
    assert re.search(
        rf"; call {call.call_id} cost \d+ micro-USD and could not be settled \(ClockBehindError: ",
        str(error.value),
    )


def test_the_error_says_why_a_run_ended_if_its_end_is_not_recorded(agent: Agent) -> None:
    with pytest.raises(StateError, match="disk is full; the run ended: done$"):
        agent.run(ITEM, connection_type=full_disk(3))


def test_an_answer_without_text_is_an_error_that_names_the_call(agent: Agent) -> None:
    text: Any = None
    model = FakeModel([Reply(text, "fake/small", 1, 1, "0.000007")])
    with pytest.raises(StateError, match="an answer or error") as error:
        agent.run(ITEM, model=model)
    call = entries(agent.path, agent.clock)[-1]
    assert str(error.value).endswith(
        f"; call {call.call_id} cost {call.amount_micro_usd} micro-USD"
    )
    assert agent.events() == [Event.START, Event.REQUEST]


def test_an_answer_keeps_why_its_cost_is_not_the_reported_one(agent: Agent) -> None:
    agent.run(ITEM, model=FakeModel([Reply("hello", "fake/small", 1, 1, None)]))
    answered = agent.records()[-2]
    assert (answered.event, answered.cost_micro_usd) == (Event.ANSWERED, RESERVED)
    assert answered.note == "no usable cost: None"


def test_an_interrupt_leaves_the_request_without_an_outcome(agent: Agent) -> None:
    def interrupt() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        agent.run(ITEM, model=ActingModel(interrupt))
    assert agent.events() == [Event.START, Event.REQUEST]
