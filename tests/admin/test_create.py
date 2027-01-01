"""Creating a ledger under a temporary name and moving it to its final name."""

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from freelunch.admin.console import admin_lock
from freelunch.ledger import Kind, Mark, MissingLedgerError, ledger_path, open_ledger
from freelunch.state import LockHeldError, run_lock
from tests.admin.conftest import Human
from tests.conftest import START, ControlledClock
from tests.ledger.conftest import dangling_link, entries
from tests.worker import CRASH, exit_code, start_worker

CREATE = ("create", "main", "--mark", "test")
TEMPORARY = "main.db.tmp-20261224T031500123456Z"  # At START.
LOCKS = ["main.db.admin-lock", "main.db.lock"]


def _files() -> list[str]:
    return sorted(file.name for file in Path("data").iterdir())


def test_create_makes_a_stopped_and_blocked_test_ledger(
    human: Human, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*CREATE) == 0
    path = ledger_path("main")
    assert _files() == ["main.db", *LOCKS]
    with open_ledger(path, clock) as ledger:
        assert ledger.mark is Mark.TEST
        assert [entry.kind for entry in ledger.entries()] == [Kind.CREATE, Kind.STOP, Kind.BLOCK]
    output = capsys.readouterr().out
    assert str(path.resolve()) in output
    assert "Mark: test" in output
    assert "UTC date: 2026-12-24" in output


def test_create_without_a_mark_only_shows(human: Human, capsys: pytest.CaptureFixture[str]) -> None:
    assert human.run("create", "main") == 1
    assert human.prompts == 0
    assert not Path("data").exists()
    [output, error] = capsys.readouterr()
    assert "Mark: not given" in output
    assert "needs --mark" in error


def test_create_with_an_invalid_name_is_refused(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run("create", "Main", "--mark", "test") == 1
    assert not Path("data").exists()
    assert "not a ledger name" in capsys.readouterr().err


@pytest.mark.parametrize(
    "suffix",
    [
        "",
        "-journal",
        "-wal",
        "-shm",
        ".unrecorded",
        ".archive-20261201T000000000000Z",
        ".archive-20261201T000000000000Z-journal",
        ".archive-20261201T000000000000Z.unrecorded",
        ".backup-20261201T000000000000Z",
    ],
)
def test_create_refuses_a_name_that_has_or_had_a_ledger(
    human: Human, capsys: pytest.CaptureFixture[str], suffix: str
) -> None:
    Path("data").mkdir()
    existing = Path("data") / f"main.db{suffix}"
    existing.write_bytes(b"old")
    assert human.run(*CREATE) == 1
    assert human.prompts == 0
    assert _files() == sorted([existing.name, *LOCKS])
    assert existing.read_bytes() == b"old"
    assert f"{existing}; use replace or restore" in capsys.readouterr().err


def test_files_of_other_ledgers_do_not_count(human: Human) -> None:
    Path("data").mkdir()
    for name in ("main2.db", "main-2.db.archive-20261201T000000000000Z", "a.db.unrecorded"):
        (Path("data") / name).touch()
    assert human.run(*CREATE) == 0


@pytest.mark.parametrize("suffix", ["", "-journal", ".unrecorded"])
def test_a_file_that_appears_before_the_install_refuses_it(human: Human, suffix: str) -> None:
    appeared = Path("data") / f"main.db{suffix}"
    human.at_prompt = lambda: appeared.write_bytes(b"new")
    assert human.run(*CREATE) == 1
    assert _files() == sorted([appeared.name, *LOCKS, TEMPORARY])
    assert appeared.read_bytes() == b"new"


def test_create_is_refused_if_the_utc_day_changes(human: Human) -> None:
    human.clock.set("2026-12-24T23:59:59.999999Z")
    human.at_prompt = lambda: human.clock.advance(microseconds=1)
    assert human.run(*CREATE) == 1
    assert _files() == [*LOCKS, "main.db.tmp-20261225T000000000000Z"]


def test_create_is_refused_if_the_day_changes_while_it_writes() -> None:
    class TickingClock(ControlledClock):
        def now(self) -> datetime:
            self.advance(microseconds=1)
            return self.time

    # Read for the date shown, for the file name, and for the entries.
    assert Human(TickingClock("2026-12-24T23:59:59.999997Z")).run(*CREATE) == 1
    assert _files() == [*LOCKS, "main.db.tmp-20261224T235959999999Z"]


@pytest.mark.parametrize("answer", ["", "y", "Yes", "yes ", "no"])
def test_create_writes_nothing_without_an_exact_yes(human: Human, answer: str) -> None:
    human.answer = answer
    assert human.run(*CREATE) == 1
    assert human.prompts == 1
    assert _files() == LOCKS


def test_create_shows_what_it_makes_before_it_asks(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[str] = []
    human.at_prompt = lambda: seen.append(capsys.readouterr().out)
    assert human.run(*CREATE) == 0
    [shown] = seen
    assert str(ledger_path("main").resolve()) in shown
    assert "Mark: test" in shown
    assert "UTC date: 2026-12-24" in shown


def test_create_is_refused_while_another_admin_command_holds_its_lock(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("data").mkdir()
    with admin_lock(ledger_path("main")):
        assert human.run(*CREATE) == 1
    assert human.prompts == 0
    assert "another admin command" in capsys.readouterr().err


def test_a_file_in_place_of_the_folder_is_explained(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("data").touch()
    assert human.run(*CREATE) == 1
    assert f"{Path('data').resolve()} is not a folder" in capsys.readouterr().err


def test_create_refuses_a_name_taken_by_a_link_to_nothing(human: Human) -> None:
    Path("data").mkdir()
    link = ledger_path("main")
    dangling_link(link)
    assert not link.exists()
    assert human.run(*CREATE) == 1
    assert human.prompts == 0


def test_a_companion_of_the_prepared_ledger_refuses_the_install(clock: ControlledClock) -> None:
    class LeavingClock(ControlledClock):
        """Leaves a WAL file beside the prepared ledger while SQLite is writing it."""

        def now(self) -> datetime:
            prepared = Path("data") / TEMPORARY
            if prepared.exists():
                prepared.with_name(f"{TEMPORARY}-shm").touch()
            return super().now()

    assert Human(LeavingClock()).run(*CREATE) == 1
    assert _files() == [*LOCKS, TEMPORARY, f"{TEMPORARY}-shm"]


def test_a_name_collision_refuses_without_overwriting(human: Human) -> None:
    Path("data").mkdir()
    taken = Path("data") / TEMPORARY
    taken.write_bytes(b"earlier attempt")
    assert human.run(*CREATE) == 1
    assert _files() == [*LOCKS, TEMPORARY]
    assert taken.read_bytes() == b"earlier attempt"


def _crash_before_the_move(now: str) -> None:
    def crash(source: Path, target: Path) -> None:
        os._exit(CRASH)

    Human(ControlledClock(now)).run(*CREATE, rename=crash)


def _crash_during_creation(now: str) -> None:
    class CrashingClock(ControlledClock):
        def now(self) -> datetime:
            if (Path("data") / TEMPORARY).exists():
                os._exit(CRASH)
            return super().now()

    Human(CrashingClock(now)).run(*CREATE)


def test_a_new_ledger_that_cannot_be_flushed_is_shown_with_a_warning(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(folder: Path) -> None:
        raise OSError(5, "I/O error")

    assert human.run(*CREATE, flush=fail) == 0
    assert ledger_path("main").exists()
    output = capsys.readouterr().out
    assert "Created. It is stopped and blocked." in output
    assert "WARNING: a power failure could undo this" in output


@pytest.mark.parametrize("crash", [_crash_before_the_move, _crash_during_creation])
def test_an_interrupted_creation_leaves_no_ledger_and_can_be_repeated(
    human: Human,
    clock: ControlledClock,
    capsys: pytest.CaptureFixture[str],
    crash: Callable[[str], None],
) -> None:
    assert exit_code(start_worker(crash, START)) == CRASH
    path = ledger_path("main")
    with pytest.raises(MissingLedgerError):
        open_ledger(path, clock)
    left = (Path("data") / TEMPORARY).read_bytes()

    clock.advance(seconds=1)
    assert human.run(*CREATE) == 0
    assert str(Path("data") / TEMPORARY) in capsys.readouterr().out
    assert (Path("data") / TEMPORARY).read_bytes() == left
    assert len(entries(path, clock)) == 3


def test_a_failed_move_is_refused_and_leaves_no_ledger(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(source: Path, target: Path) -> None:
        raise PermissionError("the folder is read-only")

    assert human.run(*CREATE, rename=fail) == 1
    assert _files() == [*LOCKS, TEMPORARY]
    assert "the folder is read-only" in capsys.readouterr().err


def test_create_holds_the_admin_lock_until_the_ledger_has_its_name(human: Human) -> None:
    def move(source: Path, target: Path) -> None:
        with pytest.raises(LockHeldError), admin_lock(ledger_path("main")):
            pass
        os.rename(source, target)

    assert human.run(*CREATE, rename=move) == 0


def test_create_lists_leftover_files_before_it_asks(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("data").mkdir()
    leftover = Path("data") / "main.db.tmp-20261201T000000000000Z"
    leftover.touch()
    seen: list[str] = []
    human.at_prompt = lambda: seen.append(capsys.readouterr().out)
    assert human.run(*CREATE) == 0
    [shown] = seen
    assert str(leftover) in shown


def test_create_is_refused_while_a_run_is_active(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("data").mkdir()
    with run_lock(ledger_path("main")):
        assert human.run(*CREATE) == 1
    assert _files() == LOCKS
    assert "a run or an admin command is active" in capsys.readouterr().err


def test_create_keeps_other_admin_commands_and_runs_out_while_it_asks(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    def try_others() -> None:
        assert Human(human.clock).run(*CREATE) == 1
        assert "another admin command" in capsys.readouterr().err
        with pytest.raises(LockHeldError), run_lock(ledger_path("main")):
            pass
        assert _files() == LOCKS

    human.at_prompt = try_others
    assert human.run(*CREATE) == 0
