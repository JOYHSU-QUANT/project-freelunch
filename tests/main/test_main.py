"""Starting a run from the command line, and everything that refuses it."""

import io
import os
import runpy
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

import pytest

from freelunch.__main__ import main
from freelunch.agent import DEMO, WorkItem
from freelunch.ledger import (
    Kind,
    Mark,
    UnrecordedCost,
    archive_path,
    open_ledger,
    save_unrecorded_cost,
    temporary_path,
    unrecorded_path,
)
from freelunch.llm import FakeModel, ModelTimeoutError
from freelunch.state import Event, run_lock, state_path
from tests.budget.conftest import (
    RESERVED,
    ActingModel,
    blocked,
    open_for_calls,
    open_main,
    read_only,
    stopped,
)
from tests.conftest import START, ControlledClock, Stopwatch
from tests.ledger.conftest import create_main, entries, raw
from tests.state.conftest import records_of
from tests.worker import CRASH, exit_code, start_worker


@pytest.fixture
def path(clock: ControlledClock) -> Path:
    return open_main(clock)


def _start(
    clock: ControlledClock,
    model: FakeModel | None = None,
    name: str = "main",
    work: Sequence[WorkItem] = DEMO,
) -> int:
    return main([name], clock, Stopwatch(), model or FakeModel(), work)


def test_the_demo_completes_and_shows_its_records(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _start(clock) == 0
    shown = capsys.readouterr().out.splitlines()
    records = records_of(path)
    assert [line.split()[:2] for line in shown[:-1]] == [
        [record.written_at, f"{record.event}:"] for record in records
    ]
    assert [record.event for record in records] == [
        Event.START,
        Event.REQUEST,
        Event.ANSWERED,
        Event.REQUEST,
        Event.REJECTED,
        Event.END,
    ]
    assert "step=1, detail=This is a fake reply., models=fake/small, call_id=" in shown[2]
    assert "reason=call_limit" in shown[4]
    assert shown[-1] == "The run ended: done"


def test_only_the_records_of_this_run_are_shown(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    _start(clock)
    capsys.readouterr()
    assert _start(clock) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3


def test_a_run_that_ends_before_its_work_is_done_is_no_success(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    timeout = FakeModel([ModelTimeoutError("too slow")])
    unsettled = ActingModel(lambda: clock.advance(seconds=-1))  # So it cannot settle.
    assert _start(clock, work=[DEMO[1]] * 21) == 1
    assert capsys.readouterr().out.endswith("The run ended: step_limit\n")
    state_path(path).unlink()
    for model, ended in ((timeout, "call_failed"), (unsettled, "settlement_failed")):
        assert _start(clock, model) == 1
        assert capsys.readouterr().out.endswith(f"The run ended: {ended}\n")


def test_the_time_of_the_run_starts_after_its_start_record(
    path: Path, clock: ControlledClock
) -> None:
    class Watching(Stopwatch):
        seen: list[Event] | None = None

        def seconds(self) -> float:
            if self.seen is None:
                with raw(state_path(path)) as connection:
                    rows = connection.execute("SELECT event FROM records").fetchall()
                self.seen = [Event(event) for [event] in rows]
            return super().seconds()

    _leave_a_call_open(path, clock)
    stopwatch = Watching()
    assert main(["main"], clock, stopwatch, FakeModel(), DEMO) == 0
    assert stopwatch.seen == [Event.START, Event.UNKNOWN]


def test_records_that_cannot_be_shown_do_not_hide_how_the_run_ended(
    path: Path,
    clock: ControlledClock,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Closed(io.TextIOWrapper):
        def write(self, text: str) -> int:
            raise BrokenPipeError("nobody reads this")

    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", Closed(io.BytesIO(), "utf-8"))
        assert _start(clock) == 1
    assert capsys.readouterr().err == (
        "the run ended: done, but its records could not be shown: nobody reads this\n"
    )


def _crash_during_a_call(folder: str) -> None:
    os.chdir(folder)
    _start(ControlledClock(), ActingModel(lambda: os._exit(CRASH)))


def _leave_a_call_open(path: Path, clock: ControlledClock) -> None:
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        writer.reserve("a", RESERVED)


def test_an_interrupted_call_is_unknown_and_asked_again_as_a_new_one(
    path: Path, clock: ControlledClock
) -> None:
    assert exit_code(start_worker(_crash_during_a_call, os.getcwd())) == CRASH
    lost = entries(path, clock)[-1]
    assert _start(clock) == 0
    [start, unknown, asked, answered] = records_of(path)[2:6]
    assert [start.event, asked.event] == [Event.START, Event.REQUEST]
    assert (unknown.event, unknown.next_item) == (Event.UNKNOWN, 0)
    assert (unknown.call_id, unknown.cost_micro_usd) == (lost.call_id, lost.amount_micro_usd)
    assert answered.event is Event.ANSWERED
    assert answered.call_id != lost.call_id


def _unrecorded(path: Path, clock: ControlledClock) -> None:
    save_unrecorded_cost(path, UnrecordedCost("a", 5, START))


def _damaged(path: Path, clock: ControlledClock) -> None:
    path.write_bytes(b"not a database" * 1000)


def _damaged_log(path: Path, clock: ControlledClock) -> None:
    state_path(path).write_bytes(b"not a database" * 1000)


@pytest.mark.parametrize(
    ("break_", "problem"),
    [
        (stopped, "run refused: stopped: "),
        (blocked, "run refused: blocked: "),
        (_unrecorded, "run refused: unrecorded_cost: "),
        (read_only, "run refused: ledger_write_failed: "),
        (_damaged, "run refused: unreadable_ledger: "),
        (_damaged_log, "run failed: cannot use "),
    ],
)
def test_a_refused_start_recovers_and_calls_nothing(
    path: Path,
    clock: ControlledClock,
    capsys: pytest.CaptureFixture[str],
    break_: Callable[[Path, ControlledClock], None],
    problem: str,
) -> None:
    _leave_a_call_open(path, clock)
    break_(path, clock)
    before = path.read_bytes()
    model = FakeModel()
    for _ in range(2):  # Trying again changes nothing.
        assert _start(clock, model) == 1
        assert capsys.readouterr().err.startswith(problem)
    path.chmod(0o644)  # Windows cannot delete a read-only file.
    assert path.read_bytes() == before
    assert model.requests == []
    if break_ is not _damaged_log:
        assert records_of(path) == []


def test_a_refusal_gives_its_whole_reason_on_one_line(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, clock) as ledger, ledger.write() as writer:
        writer.stop("checking\nThe run ended: done")
    assert _start(clock) == 1
    assert capsys.readouterr().err == (
        f"run refused: stopped: since {START}: checking\\nThe run ended: done\n"
    )


def test_a_lock_file_that_cannot_be_opened_is_an_error(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    path.with_name(f"{path.name}.lock").unlink(missing_ok=True)
    path.with_name(f"{path.name}.lock").mkdir()
    assert _start(clock) == 1
    assert capsys.readouterr().err.startswith("run failed: ")


def test_a_live_ledger_refuses_the_fake_model(
    clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(create_main(clock, Mark.LIVE), clock)
    assert _start(clock) == 1
    assert "run refused: mark_mismatch: " in capsys.readouterr().err


def test_a_second_run_is_refused_while_one_is_active(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    _leave_a_call_open(path, clock)
    before = path.read_bytes()
    with run_lock(path):
        assert _start(clock) == 1
    assert "a run or an admin command is active" in capsys.readouterr().err
    assert path.read_bytes() == before
    assert not state_path(path).exists()


@pytest.mark.parametrize(
    ("name", "problem"), [("mian", "mian.db"), ("../main", "name")], ids=["missing", "invalid"]
)
def test_a_wrong_name_creates_no_files(
    path: Path,
    clock: ControlledClock,
    capsys: pytest.CaptureFixture[str],
    name: str,
    problem: str,
) -> None:
    before = sorted(Path().rglob("*"))
    assert _start(clock, name=name) == 1
    assert problem in capsys.readouterr().err
    assert sorted(Path().rglob("*")) == before


def test_leftover_and_archived_files_do_not_prevent_a_run(
    path: Path, clock: ControlledClock
) -> None:
    now = clock.now()
    for leftover in (
        temporary_path(path, now),
        archive_path(path, now),
        unrecorded_path(archive_path(path, now)),
    ):
        leftover.write_bytes(b"left")
    assert _start(clock) == 0


def test_a_record_that_cannot_be_saved_is_an_error(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    def damage_the_log() -> None:
        with state_path(path).open("r+b") as file:
            file.write(b"x" * 4096)

    model = ActingModel(damage_the_log)
    assert _start(clock, model) == 1
    assert "run failed: cannot write the answered record to " in capsys.readouterr().err
    assert len(model.requests) == 1


def test_the_error_names_each_recovered_call_that_is_not_recorded(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    class DamagingClock(ControlledClock):
        def now(self) -> datetime:  # Recovery asks for the time after the run log was opened.
            state_path(path).write_bytes(b"not a database" * 1000)
            return super().now()

    for call_id in ("a", "b"):
        with open_ledger(path, clock) as ledger, ledger.write() as writer:
            writer.reserve(call_id, RESERVED)
    assert _start(DamagingClock()) == 1
    assert capsys.readouterr().err.endswith(
        "; call a was settled at 1000 micro-USD; call b was settled at 1000 micro-USD\n"
    )
    assert [entry.kind for entry in entries(path, clock)[-2:]] == [Kind.SETTLEMENT] * 2


def _run_module(name: str) -> None:
    sys.argv = ["freelunch", name]
    with pytest.raises(SystemExit) as error:
        runpy.run_module("freelunch", run_name="__main__", alter_sys=True)
    assert error.value.code == 0


def test_the_package_runs_as_a_program_with_the_real_clocks(
    path: Path, clock: ControlledClock
) -> None:
    assert exit_code(start_worker(_run_module, "main")) == 0
    records = records_of(path)
    assert records[-1].reason == "done"
    assert records[0].written_at > START
