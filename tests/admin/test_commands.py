"""Opening spend and the controls: what is shown, confirmed, written, and refused."""

import io
import os
import runpy
import sys
from pathlib import Path

import pytest

from freelunch.admin import commands
from freelunch.admin.commands import main
from freelunch.ledger import Kind, open_ledger
from freelunch.state import run_lock
from tests.admin.conftest import Human, refused
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import crash_during_a_write, create_main, entries
from tests.worker import CRASH, exit_code, start_worker


def _opening_spend(month: str, day: str) -> tuple[str, ...]:
    return ("opening-spend", "main", "--month-total-usd", month, "--day-total-usd", day)


SPENDING = _opening_spend("3", "0.5")
ZERO_SPENDING = _opening_spend("0", "0")
CONFIRMED = {
    "opening-spend": ZERO_SPENDING,
    "resume": ("resume", "main", "--reason", "checked"),
    "block": ("block", "main", "--reason", "checked"),
    "lift": ("lift", "main", "--reason", "checked"),
    "other-cost": (
        *("other-cost", "main", "--amount-usd", "1", "--month", "2026-12"),
        *("--reason", "checked"),
    ),
    "income": ("income", "main", "--amount-usd", "1", "--month", "2026-12", "--reason", "checked"),
    "refund": ("refund", "main", "--original", "5", "--amount-usd", "1", "--reason", "checked"),
    "credit-purchase": ("credit-purchase", "main", "--amount-usd", "1", "--reason", "checked"),
    "correct": ("correct", "main", "--original", "5", "--amount-usd", "1", "--reason", "checked"),
    "settle": ("settle", "main", "--call", "open", "--amount-usd", "0", "--reason", "checked"),
}
KINDS = {
    "correct": Kind.CORRECTION,
    "settle": Kind.SETTLEMENT,
}  # The others are named after their command.
STOP = ("stop", "main", "--reason", "emergency")


@pytest.fixture
def ready(path: Path, human: Human) -> Path:
    """A ledger with opening spend, a cost as entry 5, and an open call.

    So every command can write to it.
    """
    assert human.run(*ZERO_SPENDING) == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(3_000_000, ["2026-12"])
        writer.reserve("open", 0)
    human.prompts = 0
    return path


@pytest.fixture
def old_ledger() -> Path:
    """A ledger from long ago, so the real clock of any computer can write to it."""
    return create_main(ControlledClock("2000-01-01T00:00:00Z"))


def _spending(path: Path, clock: ControlledClock) -> tuple[int | None, int | None]:
    latest = entries(path, clock)[-1]
    assert latest.kind is Kind.OPENING_SPEND
    return latest.amount_micro_usd, latest.daily_micro_usd


# Writing and confirming


@pytest.mark.parametrize("command", CONFIRMED)
def test_a_confirmed_command_writes_one_entry(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    before = entries(ready, human.clock)
    capsys.readouterr()
    assert human.run(*CONFIRMED[command]) == 0
    after = entries(ready, human.clock)
    assert after[:-1] == before
    assert after[-1].kind == KINDS.get(command, command.replace("-", "_"))
    output = capsys.readouterr().out
    assert str(ready.resolve()) in output
    assert "UTC date: 2026-12-24" in output
    assert "New " in output


@pytest.mark.parametrize("command", CONFIRMED)
@pytest.mark.parametrize("answer", ["", "y", "Yes", "YES", "yes ", " yes", "no"])
def test_anything_but_yes_writes_nothing(
    ready: Path, human: Human, command: str, answer: str
) -> None:
    before = ready.read_bytes()
    human.answer = answer
    assert human.run(*CONFIRMED[command]) == 1
    assert human.prompts == 1
    assert ready.read_bytes() == before


@pytest.mark.parametrize("end", [EOFError, KeyboardInterrupt])
def test_the_end_of_input_or_an_interrupt_writes_nothing(
    ready: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    end: type[BaseException],
) -> None:
    def leave() -> None:
        raise end

    before = ready.read_bytes()
    human.at_prompt = leave
    assert human.run(*CONFIRMED["resume"]) == 1
    assert ready.read_bytes() == before
    assert "nothing was written" in capsys.readouterr().err


@pytest.mark.parametrize("command", CONFIRMED)
def test_everything_is_shown_before_the_human_is_asked(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    capsys.readouterr()
    seen: list[str] = []
    human.at_prompt = lambda: seen.append(capsys.readouterr().out)
    assert human.run(*CONFIRMED[command]) == 0
    [shown] = seen
    for text in (str(ready.resolve()), "UTC date: 2026-12-24", "Stop: ", "Block: ", "New "):
        assert text in shown
    assert ("0.000000 (total 0.000000)" if command == "opening-spend" else "'checked'") in shown


class Terminal:
    """A stream that says whether it is a terminal, and passes on what is written."""

    def __init__(self, stream: object, answer: bool) -> None:
        self._stream = stream
        self._answer = answer

    def __getattr__(self, name: str) -> object:
        return getattr(self._stream, name)

    def isatty(self) -> bool:
        return self._answer


@pytest.mark.parametrize(
    ("reads", "writes"), [(True, True), (True, False), (False, True), (False, False)]
)
def test_only_a_terminal_for_both_input_and_output_counts(
    monkeypatch: pytest.MonkeyPatch, reads: bool, writes: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(sys.stdin, reads))
    monkeypatch.setattr(sys, "stdout", Terminal(sys.stdout, writes))
    assert commands.on_terminal() is (reads and writes)


@pytest.mark.parametrize("name", ["stdin", "stdout"])
def test_a_closed_stream_is_not_a_terminal(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(sys.stdin, True))
    monkeypatch.setattr(sys, "stdout", Terminal(sys.stdout, True))
    monkeypatch.setattr(sys, name, None)
    assert commands.on_terminal() is False


def test_a_command_checks_the_real_terminal_unless_told_otherwise(
    ready: Path,
    human: Human,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(sys.stdin, False))
    assert main(CONFIRMED["resume"], human.clock, ask=human.ask) == 1
    assert human.prompts == 0
    assert "interactive terminal" in capsys.readouterr().err


@pytest.mark.parametrize(("answer", "status"), [("no", 1), ("yes", 0)])
def test_a_command_reads_the_answer_from_the_terminal(
    ready: Path, clock: ControlledClock, monkeypatch: pytest.MonkeyPatch, answer: str, status: int
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{answer}\n"))
    assert main(CONFIRMED["resume"], clock, interactive=lambda: True) == status
    assert (entries(ready, clock)[-1].kind is Kind.RESUME) is (status == 0)


@pytest.mark.parametrize("command", ["create", *CONFIRMED])
def test_without_a_terminal_nothing_is_asked_or_written(
    ready: Path, human: Human, command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    before = ready.read_bytes()
    arguments = CONFIRMED.get(command, ("create", "other", "--mark", "test"))
    status = main(arguments, human.clock, interactive=lambda: False, ask=human.ask)
    assert status == 1
    assert human.prompts == 0
    assert ready.read_bytes() == before
    assert not ready.with_name("other.db").exists()
    assert "interactive terminal" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "needs"),
    [
        (("stop", "main"), "--reason"),
        (("resume", "main"), "--reason"),
        (("block", "main"), "--reason"),
        (("lift", "main"), "--reason"),
        (("opening-spend", "main"), "--month-total-usd and --day-total-usd"),
        (("opening-spend", "main", "--day-total-usd", "1"), "--month-total-usd and"),
        (("opening-spend", "main", "--month-total-usd", "1"), "--month-total-usd and"),
        (("other-cost", "main"), "--amount-usd and --month and --reason"),
        (("income", "main"), "--amount-usd and --month and --reason"),
        (("credit-purchase", "main"), "--amount-usd and --reason"),
        (("refund", "main"), "--original and --amount-usd and --reason"),
        (("correct", "main"), "--original and --amount-usd and --reason"),
        (("settle", "main"), "--call and --amount-usd and --reason"),
    ],
)
def test_a_command_without_its_options_shows_the_state_and_writes_nothing(
    path: Path,
    clock: ControlledClock,
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
    needs: str,
) -> None:
    before = path.read_bytes()
    assert main(arguments, clock) == 1  # Showing needs no terminal.
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]
    [output, error] = capsys.readouterr()
    assert "UTC date: 2026-12-24" in output
    assert "Stop: active since 2026-12-24T03:15:00.123456Z, because 'new ledger'" in output
    assert "Block: active since 2026-12-24T03:15:00.123456Z, because 'new ledger'" in output
    assert needs in error


@pytest.mark.parametrize("command", ["stop", *CONFIRMED])
def test_a_missing_ledger_is_refused_with_its_path_and_creates_nothing(
    human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    Path("data").mkdir()
    assert human.run(*CONFIRMED.get(command, STOP)) == 1
    assert list(Path("data").iterdir()) == []
    assert str((Path("data") / "main.db").resolve()) in capsys.readouterr().err


# The state may change while the human reads


def _stop(now: str) -> None:
    assert main(STOP, ControlledClock(now)) == 0


def _stop_is_refused(now: str) -> None:
    assert main(STOP, ControlledClock(now)) == 1


def test_stop_works_while_another_command_waits_and_that_command_must_start_again(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.at_prompt = lambda: exit_code(start_worker(_stop, START))
    assert human.run(*CONFIRMED["resume"]) == 1
    assert "has changed" in capsys.readouterr().err
    latest = entries(ready, human.clock)[-1]
    assert (latest.kind, latest.reason) == (Kind.STOP, "emergency")


def test_spending_recorded_while_the_human_reads_refuses_opening_spend(
    ready: Path, human: Human
) -> None:
    def reserve() -> None:
        with open_ledger(ready, human.clock) as ledger, ledger.write() as writer:
            writer.reserve("a", 1)

    human.at_prompt = reserve
    assert human.run(*SPENDING) == 1
    assert entries(ready, human.clock)[-1].kind is Kind.RESERVATION


def test_opening_spend_is_refused_if_the_utc_day_changes(ready: Path, human: Human) -> None:
    before = ready.read_bytes()
    human.clock.set("2026-12-24T23:59:59.999999Z")
    human.at_prompt = lambda: human.clock.advance(microseconds=1)
    assert human.run(*SPENDING) == 1
    assert ready.read_bytes() == before


# Locks


def test_stop_works_while_another_process_holds_the_run_lock(
    path: Path, clock: ControlledClock
) -> None:
    with run_lock(path):
        assert exit_code(start_worker(_stop, START)) == 0
    assert entries(path, clock)[-1].reason == "emergency"


def test_stop_is_refused_at_once_while_another_admin_command_writes(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    before = path.read_bytes()
    with commands._admin_lock(path):
        assert exit_code(start_worker(_stop_is_refused, START)) == 0
        assert main(STOP, clock) == 1
    assert path.read_bytes() == before
    assert "finish or end it, then run this one again" in capsys.readouterr().err


@pytest.mark.parametrize("command", CONFIRMED)
def test_no_two_admin_commands_write_at_once(ready: Path, human: Human, command: str) -> None:
    before = ready.read_bytes()
    with commands._admin_lock(ready):
        assert human.run(*CONFIRMED[command]) == 1
    assert ready.read_bytes() == before
    assert human.run(*CONFIRMED[command]) == 0


@pytest.mark.parametrize("command", CONFIRMED)
def test_only_opening_spend_resume_lift_and_settle_need_the_run_lock(
    ready: Path, human: Human, command: str
) -> None:
    with run_lock(ready):
        refused = command in ("opening-spend", "resume", "lift", "settle")
        assert human.run(*CONFIRMED[command]) == refused
        with commands._admin_lock(ready):  # A refusal released it.
            pass


# Controls


def test_stop_writes_at_once_without_a_terminal_or_a_prompt(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(STOP, clock) == 0
    latest = entries(path, clock)[-1]
    assert (latest.kind, latest.reason) == (Kind.STOP, "emergency")
    assert str(path.resolve()) in capsys.readouterr().out


def test_a_stop_during_a_creation_says_what_is_running(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.at_prompt = lambda: main(STOP, human.clock)
    assert human.run("create", "main", "--mark", "test") == 0
    assert "stop refused: another admin command is running" in capsys.readouterr().err


def test_a_stop_after_a_refused_creation_says_that_there_is_no_ledger(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.answer = "no"
    assert human.run("create", "main", "--mark", "test") == 1
    assert main(STOP, human.clock) == 1
    assert "stop refused: there is no ledger" in capsys.readouterr().err


class ClosedPipe(io.StringIO):
    encoding = "utf-8"

    def write(self, text: str) -> int:
        raise BrokenPipeError("nobody reads the output")


@pytest.mark.parametrize("output", [None, ClosedPipe()])
def test_a_written_stop_is_never_reported_as_refused(
    path: Path, clock: ControlledClock, monkeypatch: pytest.MonkeyPatch, output: object
) -> None:
    monkeypatch.setattr(sys, "stdout", output)
    assert main(STOP, clock) == 0
    assert entries(path, clock)[-1].reason == "emergency"


def _stop_with_a_closed_pipe() -> None:
    [reading, writing] = os.pipe()
    os.close(reading)
    os.dup2(writing, 1)
    _run_module()


def test_a_written_stop_ends_with_status_0_when_nobody_reads_its_output(
    old_ledger: Path, clock: ControlledClock
) -> None:
    """A real pipe fails only when the text leaves the buffer, which may be at exit."""
    assert exit_code(start_worker(_stop_with_a_closed_pipe)) == 0
    assert entries(old_ledger, clock)[-1].reason == "from the command line"


def test_a_stop_with_a_late_clock_says_that_it_must_be_repeated(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    before = path.read_bytes()
    clock.advance(seconds=-1)
    assert main(STOP, clock) == 1
    assert path.read_bytes() == before
    error = capsys.readouterr().err
    assert "no stop was recorded" in error
    assert "run stop again" in error


def test_output_escapes_what_its_encoding_lacks(
    path: Path, human: Human, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    monkeypatch.setattr(sys, "stdout", output)
    assert human.run("block", "main", "--reason", "太貴") == 0
    output.seek(0)
    assert "\\u592a\\u8cb4" in output.read()


def test_a_stop_with_a_reason_that_is_not_text_is_still_written(
    path: Path, clock: ControlledClock
) -> None:
    assert main(("stop", "main", "--reason", "bad" + chr(0xDCFF)), clock) == 0
    assert entries(path, clock)[-1].reason == "bad\\udcff"


def test_a_block_can_be_recorded_while_stopped(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.clock.advance(seconds=1)
    assert human.run(*CONFIRMED["block"]) == 0
    capsys.readouterr()
    assert human.run("block", "main") == 1
    output = capsys.readouterr().out
    assert "Stop: active since 2026-12-24T03:15:00.123456Z, because 'new ledger'" in output
    assert "Block: active since 2026-12-24T03:15:01.123456Z, because 'checked'" in output


def test_resume_and_lift_end_only_their_own_control(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*CONFIRMED["resume"]) == 0
    capsys.readouterr()
    human.run("lift", "main")
    output = capsys.readouterr().out
    assert "Stop: not active" in output
    assert "Block: active since" in output
    assert human.run(*CONFIRMED["lift"]) == 0
    capsys.readouterr()
    human.run("lift", "main")
    assert "Block: not active" in capsys.readouterr().out


def test_lift_shows_every_block_it_ends(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("call-1", 100_000)
        writer.settle("call-1", 250_000)
        writer.block("pausing tonight")
    assert human.run("lift", "main") == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("Block:")]
    assert len(lines) == 3
    assert lines[0].endswith("because 'new ledger'")
    assert lines[1].endswith("(call 'call-1' cost 0.250000 with 0.100000 reserved)")
    assert lines[2].endswith("because 'pausing tonight'")


@pytest.mark.parametrize("command", ["resume", "lift"])
def test_resume_and_lift_need_opening_spend_first(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    before = path.read_bytes()
    assert human.run(*CONFIRMED[command]) == 1
    assert path.read_bytes() == before
    assert "need opening spend" in capsys.readouterr().err


def test_a_stored_reason_is_shown_without_control_characters(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run("block", "main", "--reason", "\x1b[2Jhidden") == 0
    capsys.readouterr()
    human.run("lift", "main")
    output = capsys.readouterr().out
    assert "\\x1b[2Jhidden" in output
    assert "\x1b" not in output


def test_a_reason_is_shown_without_control_characters(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.run("block", "main", "--reason", "太貴\x1b[2J")
    output = capsys.readouterr().out
    assert "太貴\\x1b[2J" in output
    assert "\x1b" not in output


# Opening spend


def test_opening_spend_records_what_the_ledger_lacks(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.clock.set("2026-12-24T10:00:00Z")
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("open", 200_000)
        writer.reserve("settled", 900_000)
        writer.correct(writer.settle("settled", 200_000), 100_000)
    assert human.run(*SPENDING) == 0
    assert _spending(path, human.clock) == (2_700_000, 200_000)
    output = capsys.readouterr().out
    assert "Already counted this month: 0.300000" in output
    assert "Already counted today: 0.300000" in output
    assert "for the month: 2.700000 (total 3.000000)" in output
    assert "for the day: 0.200000 (total 0.500000)" in output
    assert "raised" not in output


def test_repeating_opening_spend_adds_only_the_difference(path: Path, human: Human) -> None:
    assert human.run(*SPENDING) == 0
    assert human.run(*_opening_spend("4", "0.75")) == 0
    assert _spending(path, human.clock) == (1_000_000, 250_000)


def test_opening_spend_is_recorded_even_when_zero(path: Path, human: Human) -> None:
    assert human.run(*ZERO_SPENDING) == 0
    assert _spending(path, human.clock) == (0, 0)


def test_negative_differences_are_raised_to_zero_and_shown(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*SPENDING) == 0
    capsys.readouterr()
    assert human.run(*ZERO_SPENDING) == 0
    assert _spending(path, human.clock) == (0, 0)
    output = capsys.readouterr().out
    assert "for the month: 0.000000, raised from -3.000000 (total 0.000000)" in output
    assert "for the day: 0.000000, raised from -0.500000 (total 0.000000)" in output


def test_a_monthly_amount_below_the_daily_one_is_raised_to_it_and_shown(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.clock.set("2026-12-24T10:00:00Z")
    assert human.run(*_opening_spend("3", "0")) == 0
    capsys.readouterr()
    assert human.run(*_opening_spend("3.1", "0.4")) == 0
    assert _spending(path, human.clock) == (400_000, 400_000)
    output = capsys.readouterr().out
    assert "for the month: 0.400000, raised from 0.100000 (total 3.100000)" in output
    assert "for the day: 0.400000 (total 0.400000)" in output


def test_the_real_command_asks_at_the_terminal_and_changes_real_files() -> None:
    assert main.__kwdefaults__ == {
        "interactive": commands.on_terminal,
        "ask": input,
        "rename": os.rename,
        "remove": os.remove,
    }


def test_opening_spend_lists_open_calls_to_settle_first(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    warning = "WARNING: these calls are open and count as their reservations"
    assert human.run(*ZERO_SPENDING) == 0
    assert warning not in capsys.readouterr().out
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 100)
        writer.reserve("b", 100)
        writer.settle("b", 5)
    assert human.run(*ZERO_SPENDING) == 0
    output = capsys.readouterr().out
    assert warning in output
    assert "Open call 'a'" in output
    assert "Open call 'b'" not in output
    assert refused(human, *ZERO_SPENDING[:2])
    assert warning in capsys.readouterr().out  # It is also shown before any total is given.
    human.clock.set("2027-01-01T00:00:00Z")  # Now the call counts in an earlier month.
    assert human.run(*ZERO_SPENDING) == 0
    assert warning not in capsys.readouterr().out
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("c", 100)
    for later in ("2027-02-01T00:00:00Z", "2028-01-01T00:00:00Z"):
        human.clock.set(later)
        assert human.run(*ZERO_SPENDING) == 0
        assert warning not in capsys.readouterr().out


def test_opening_spend_is_refused_while_not_stopped(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*CONFIRMED["resume"]) == 0
    before = ready.read_bytes()
    assert human.run(*SPENDING) == 1
    assert ready.read_bytes() == before
    assert "needs an active stop" in capsys.readouterr().err


def test_opening_spend_is_refused_while_archived_files_exist(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    archived = path.with_name("main.db.archive-20261201T000000000000Z.unrecorded")
    archived.touch()
    assert human.run(*SPENDING) == 1
    assert human.prompts == 0
    assert str(archived) in capsys.readouterr().err


def test_opening_spend_is_refused_while_unrecorded_costs_wait_for_repair(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    unrecorded = path.with_name("main.db.unrecorded")
    unrecorded.touch()
    assert human.run(*SPENDING) == 1
    assert human.prompts == 0
    assert str(unrecorded) in capsys.readouterr().err


# After a crash, and as a program


@pytest.mark.parametrize("command", ["stop", *CONFIRMED])
def test_an_interrupted_write_stops_only_commands_that_just_show(
    ready: Path, human: Human, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    assert exit_code(start_worker(crash_during_a_write, str(ready), START)) == CRASH
    assert human.run(command, "main") == 1
    assert "any command that writes rolls it back" in capsys.readouterr().err
    assert human.run(*CONFIRMED.get(command, STOP)) == 0
    assert len(entries(ready, human.clock)) == 7


def test_a_damaged_ledger_is_refused(
    path: Path, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    path.write_bytes(b"not a database, and long enough to look like one" * 100)
    assert main(STOP, clock) == 1
    assert "stop refused" in capsys.readouterr().err


def _run_module() -> None:
    sys.argv = ["admin", "stop", "main", "--reason", "from the command line"]
    with pytest.raises(SystemExit) as error:
        runpy.run_module("freelunch.admin", run_name="__main__", alter_sys=True)
    assert error.value.code == 0


def test_the_module_runs_as_a_program_with_the_real_clock(
    old_ledger: Path, clock: ControlledClock
) -> None:
    before = entries(old_ledger, clock)[-1].written_at
    assert exit_code(start_worker(_run_module)) == 0
    latest = entries(old_ledger, clock)[-1]
    assert latest.reason == "from the command line"
    assert latest.written_at > before
