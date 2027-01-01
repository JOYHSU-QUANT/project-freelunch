"""Backing up a ledger, and replacing or restoring it."""

import errno
import os
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path

import pytest

from freelunch.admin.console import admin_lock
from freelunch.ledger import (
    Kind,
    Mark,
    Spending,
    UnrecordedCost,
    create_ledger,
    ledger_path,
    open_ledger,
    read_copy,
    save_unrecorded_cost,
)
from freelunch.state import LockHeldError, run_lock
from tests.admin.conftest import Human, refused
from tests.budget.conftest import open_for_calls
from tests.conftest import START, ControlledClock, TickingClock
from tests.ledger.conftest import (
    change_protected,
    crash_during_a_write,
    create_main,
    damage_during_a_write,
    dangling_link,
    entries,
    raw,
)
from tests.worker import CRASH, exit_code, start_worker

REPLACE = ("replace", "main", "--reason", "damaged disk")
ATTEMPT = "20261224T031500123456Z"  # At START.
ARCHIVE = f"main.db.archive-{ATTEMPT}"
BACKUP = f"main.db.backup-{ATTEMPT}"
LATER = "2026-12-24T03:15:01.123456Z"
LATER_ATTEMPT = "20261224T031501123456Z"
LACKING = "WARNING: the restored ledger has entries that the old one lacks"
LOCKS = ["main.db.admin-lock", "main.db.lock"]


def _restore(source: str = BACKUP) -> tuple[str, ...]:
    return ("restore", "main", "--source", source, "--reason", "lost disk")


def _files() -> list[str]:
    """The files beside the locks, which every command leaves in place."""
    return sorted(file.name for file in Path("data").iterdir() if file.name not in LOCKS)


def _save_cost(path: Path) -> None:
    save_unrecorded_cost(path, UnrecordedCost("a", 5, START))


@pytest.fixture
def backed_up(path: Path, human: Human, capsys: pytest.CaptureFixture[str]) -> Path:
    """The ledger with a backup, a second later and without a prompt so far."""
    assert human.run("backup", "main") == 0
    human.clock.advance(seconds=1)
    capsys.readouterr()
    return path


# Backing up


def test_a_backup_is_a_complete_copy(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run("backup", "main") == 0
    assert human.prompts == 0
    assert _files() == ["main.db", BACKUP]
    assert path.with_name(BACKUP).read_bytes() == path.read_bytes()
    output = capsys.readouterr().out
    assert f"{BACKUP}: test, created {START}, latest entry {START}, 3 entries" in output
    assert "WARNING" not in output


def test_a_backup_works_during_a_run_and_leaves_out_what_is_not_committed(
    path: Path, human: Human
) -> None:
    with run_lock(path), open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 5)
        assert human.run("backup", "main") == 0
    assert read_copy(path.with_name(BACKUP)).entry_count == 3
    assert len(entries(path, human.clock)) == 4


def test_a_backup_says_that_unrecorded_costs_are_not_in_it(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_cost(path)
    assert human.run("backup", "main") == 0
    assert "main.db.unrecorded are not in the backup" in capsys.readouterr().out


def test_a_backup_needs_a_ledger_and_the_admin_lock(
    human: Human, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run("backup", "main") == 1
    assert not Path("data").exists()
    assert "there is no ledger at" in capsys.readouterr().err
    path = create_main(clock)
    with admin_lock(path):
        assert human.run("backup", "main") == 1
    assert _files() == ["main.db"]


def test_a_backup_never_overwrites_an_earlier_one(path: Path, human: Human) -> None:
    path.with_name(BACKUP).write_bytes(b"earlier")
    assert human.run("backup", "main") == 1
    assert path.with_name(BACKUP).read_bytes() == b"earlier"


def test_a_backup_of_a_ledger_that_a_rollback_cannot_save_keeps_its_journal(
    path: Path, human: Human
) -> None:
    [damaged, journal] = damage_during_a_write(path)
    assert refused(human, "backup", "main")
    assert _files() == ["main.db", "main.db-journal"]
    assert path.read_bytes() == damaged
    assert path.with_name("main.db-journal").read_bytes() == journal


def test_a_backup_rolls_back_an_interrupted_write_first(path: Path, human: Human) -> None:
    assert exit_code(start_worker(crash_during_a_write, str(path.resolve()), START)) == CRASH
    assert human.run("backup", "main") == 0
    assert read_copy(path.with_name(BACKUP)).entry_count == 3


# Replacing


def test_a_replacement_archives_every_file_and_installs_an_empty_ledger(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    before = path.read_bytes()
    _save_cost(path)
    cost = path.with_name("main.db.unrecorded").read_bytes()
    seen: list[str] = []
    human.at_prompt = lambda: seen.append(capsys.readouterr().out)
    assert human.run(*REPLACE) == 0
    assert _files() == ["main.db", ARCHIVE, f"{ARCHIVE}.unrecorded"]
    assert path.with_name(ARCHIVE).read_bytes() == before
    assert path.with_name(f"{ARCHIVE}.unrecorded").read_bytes() == cost
    after = entries(path, human.clock)
    assert [entry.kind for entry in after] == [Kind.CREATE, Kind.STOP, Kind.BLOCK]
    assert after[0].reason == "damaged disk"
    [shown] = seen
    for text in (
        f"New ledger: {path.resolve()}",
        "UTC date: 2026-12-24",
        f"Old ledger: test, created {START}, latest entry {START}, 3 entries",
        "Stop: active since",
        "Block: active since",
        "WARNING: the new ledger starts empty",
        f"To be archived: {path}\n",
        f"To be archived: {path}.unrecorded",
        "Mark: test",
        "New entry: replace, because 'damaged disk'",
    ):
        assert text in shown
    assert "Replaced. It is stopped and blocked. Next: re-enter the cor" in capsys.readouterr().out


def test_each_replacement_keeps_the_earlier_archives(path: Path, human: Human) -> None:
    assert human.run(*REPLACE) == 0
    first = path.with_name(ARCHIVE).read_bytes()
    human.clock.advance(seconds=1)
    assert human.run(*REPLACE) == 0
    assert _files() == ["main.db", ARCHIVE, f"main.db.archive-{LATER_ATTEMPT}"]
    assert path.with_name(ARCHIVE).read_bytes() == first


@pytest.mark.parametrize("command", [REPLACE, _restore()])
def test_the_new_ledger_keeps_the_mark_of_the_old_one(
    human: Human, clock: ControlledClock, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    path = create_main(clock, Mark.LIVE)
    assert human.run("backup", "main") == 0
    clock.advance(seconds=1)
    assert refused(human, *command, "--mark", "test")
    assert "a ledger keeps its mark" in capsys.readouterr().err
    assert human.run(*command) == 0
    with open_ledger(path, clock) as ledger:
        assert ledger.mark is Mark.LIVE


def test_an_unreadable_ledger_needs_a_stated_mark(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    path.write_bytes(b"damaged")
    assert refused(human, *REPLACE)
    [output, error] = capsys.readouterr()
    assert f"Old ledger, {path}: unreadable, because" in output
    assert "Mark: unknown, so state it with --mark" in output
    assert "needs --mark" in error
    assert _files() == ["main.db"]
    assert human.run(*REPLACE, "--mark", "test") == 0
    assert path.with_name(ARCHIVE).read_bytes() == b"damaged"


def test_a_stated_mark_that_an_earlier_ledger_does_not_have_is_refused(
    human: Human, clock: ControlledClock, capsys: pytest.CaptureFixture[str]
) -> None:
    path = create_main(clock, Mark.LIVE)
    assert refused(human, *REPLACE, "--mark", "test")
    assert "the old ledger is live, not test" in capsys.readouterr().err
    assert human.run(*REPLACE) == 0
    clock.advance(seconds=1)
    path.write_bytes(b"damaged")
    assert refused(human, *REPLACE, "--mark", "test")
    assert f"{ARCHIVE} is live, not test" in capsys.readouterr().err


@pytest.mark.parametrize("content", [b"", b"damaged", b"x" * 8192])
def test_every_file_beside_an_unreadable_ledger_is_archived_as_it_was(
    path: Path, human: Human, content: bytes
) -> None:
    path.write_bytes(content)
    suffixes = ["-journal", "-shm", "-wal"]
    for suffix in suffixes:  # SQLite can delete any of them when it opens the ledger.
        path.with_name(f"main.db{suffix}").write_bytes(b"evidence")
    assert human.run(*REPLACE, "--mark", "test") == 0
    assert _files() == ["main.db", ARCHIVE, *(f"{ARCHIVE}{suffix}" for suffix in suffixes)]
    assert path.with_name(ARCHIVE).read_bytes() == content
    for suffix in suffixes:
        assert path.with_name(f"{ARCHIVE}{suffix}").read_bytes() == b"evidence"


def test_the_journal_of_a_ledger_that_a_rollback_cannot_save_is_archived(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    [damaged, journal] = damage_during_a_write(path)
    assert human.run(*REPLACE, "--mark", "test") == 0
    assert "unreadable, because" in capsys.readouterr().out
    assert path.with_name(ARCHIVE).read_bytes() == damaged
    assert path.with_name(f"{ARCHIVE}-journal").read_bytes() == journal


def test_an_interrupted_write_is_rolled_back_before_the_ledger_is_archived(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert exit_code(start_worker(crash_during_a_write, str(path.resolve()), START)) == CRASH
    assert human.run("replace", "main") == 1
    output = capsys.readouterr().out
    assert "Old ledger: a write was interrupted; any command that writes rolls it back" in output
    assert "Mark: not known until the write is rolled back" in output
    assert "--mark" not in output
    assert path.with_name("main.db-journal").exists()  # Showing changes nothing.
    assert human.run(*REPLACE) == 0
    assert _files() == ["main.db", ARCHIVE]
    assert read_copy(path.with_name(ARCHIVE)).entry_count == 3


def test_a_restore_compares_with_an_interrupted_ledger_only_once_it_is_rolled_back(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = start_worker(crash_during_a_write, str(backed_up.resolve()), START)
    assert exit_code(worker) == CRASH
    assert human.run("restore", "main", "--source", BACKUP) == 1
    output = capsys.readouterr().out
    assert "How it differs from the old ledger is shown once the write is rolled back" in output
    assert "no readable old ledger" not in output
    assert human.run(*_restore()) == 0
    assert "How it differs from the old ledger" not in capsys.readouterr().out


def test_a_ledger_archived_with_the_journal_of_a_write_that_changed_nothing_can_be_restored(
    path: Path, human: Human
) -> None:
    before = path.read_bytes()
    assert exit_code(start_worker(_crash_before_a_change, str(path.resolve()), START)) == CRASH
    assert path.read_bytes() == before
    assert human.run(*REPLACE) == 0
    assert _files() == ["main.db", ARCHIVE, f"{ARCHIVE}-journal"]
    human.clock.advance(seconds=1)
    assert human.run(*_restore(ARCHIVE)) == 0


@pytest.mark.parametrize("command", [REPLACE, _restore()], ids=["replace", "restore"])
def test_a_cost_file_that_opening_spend_could_not_read_is_not_archived(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str], command: tuple[str, ...]
) -> None:
    backed_up.with_name("main.db.unrecorded").mkdir()
    assert human.run(*command) == 1
    assert human.prompts == 0
    error = capsys.readouterr().err
    assert "not a regular file; note the costs in it, move it away and keep it" in error
    assert "but use settle for a call that is open in the ledger" in error
    assert _files() == ["main.db", BACKUP, "main.db.unrecorded"]


def test_a_clock_behind_the_old_ledger_warns_before_a_replacement(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    warning = "WARNING: the clock gives "
    assert human.run("replace", "main") == 1
    assert warning not in capsys.readouterr().out  # It gives the time of the latest entry.
    human.clock.advance(seconds=-1)
    assert human.run(*REPLACE) == 0
    assert f"{warning}2026-12-24T03:14:59.123456Z, before" in capsys.readouterr().out


def test_damage_that_a_rollback_undoes_does_not_make_a_ledger_unreadable(
    path: Path, human: Human
) -> None:
    before = path.read_bytes()
    assert exit_code(start_worker(crash_during_a_write, str(path.resolve()), START)) == CRASH
    # The journal's first record starts after a sector, with the number of the page it can undo.
    journal = path.with_name("main.db-journal").read_bytes()
    page = int.from_bytes(journal[512:516], "big")
    with path.open("r+b") as file:
        file.seek((page - 1) * 4096)
        file.write(b"x" * 4096)
    assert human.run(*REPLACE) == 0
    assert path.with_name(ARCHIVE).read_bytes() == before


def test_without_a_ledger_the_latest_archived_one_is_the_old_one(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(2):
        assert human.run(*REPLACE) == 0
        human.clock.advance(seconds=1)
    path.unlink()
    capsys.readouterr()
    assert human.run("replace", "main") == 1
    latest = path.with_name(f"main.db.archive-{LATER_ATTEMPT}")
    assert f"already archived as {latest}: test" in capsys.readouterr().out


def test_a_link_to_nothing_at_the_final_name_is_archived(human: Human) -> None:
    Path("data").mkdir()
    dangling_link(ledger_path("main"))
    assert human.run(*REPLACE, "--mark", "test") == 0
    assert _files() == ["main.db", ARCHIVE]


def test_a_name_without_any_file_is_refused(
    human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*REPLACE) == 1
    assert not Path("data").exists()
    assert f"there is no folder {Path('data').resolve()}" in capsys.readouterr().err
    Path("data").mkdir()
    assert human.run(*REPLACE, "--mark", "test") == 1
    assert human.prompts == 0
    assert "use create" in capsys.readouterr().err


# Showing and asking


@pytest.mark.parametrize(
    ("command", "needed"),
    [
        (("replace", "main"), "--reason"),
        (("restore", "main"), "--source and --reason"),
        (("restore", "main", "--source", BACKUP), "--source and --reason"),
        (("restore", "main", "--reason", "x"), "--source and --reason"),
    ],
)
def test_without_its_inputs_a_command_only_shows(
    backed_up: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
    needed: str,
) -> None:
    before = sorted(Path("data").iterdir())
    assert refused(human, *command)
    assert sorted(Path("data").iterdir()) == before
    [output, error] = capsys.readouterr()
    assert "Old ledger: test" in output
    assert error == f"{command[0]} refused: nothing was written, because that needs {needed}\n"


def test_a_restore_without_a_source_lists_what_it_can_restore(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.answer = "no"
    assert human.run(*REPLACE) == 1
    human.answer = "yes"
    assert human.run(*REPLACE) == 0
    backed_up.with_name("main.db.backup-20261201T000000000000Z").write_bytes(b"damaged")
    capsys.readouterr()
    assert refused(human, "restore", "main")
    output = capsys.readouterr().out
    facts = f"test, created {START}, latest entry {START}, 3 entries"
    assert f"It can be restored from:\n  main.db.archive-{LATER_ATTEMPT}: {facts}" in output
    assert f"\n  {BACKUP}: {facts}" in output
    unreadable = (
        "Cannot be restored from main.db.backup-20261201T000000000000Z, because file is not"
    )
    assert f"\n{unreadable} a database" in output


def test_a_restore_says_that_nothing_can_be_restored(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert refused(human, "restore", "main")
    assert "Nothing can be restored" in capsys.readouterr().out


@pytest.mark.parametrize("command", [REPLACE, _restore()])
def test_nothing_changes_without_a_yes_or_a_terminal(
    backed_up: Path, human: Human, command: tuple[str, ...]
) -> None:
    from freelunch.admin.commands import main

    before = backed_up.read_bytes()
    human.answer = "no"
    assert human.run(*command) == 1
    assert human.prompts == 1
    assert main(command, human.clock, interactive=lambda: False, ask=human.ask) == 1
    assert human.prompts == 1
    assert backed_up.read_bytes() == before
    assert _files() == ["main.db", BACKUP]


@pytest.mark.parametrize("command", [REPLACE, _restore()])
@pytest.mark.parametrize("lock", [run_lock, admin_lock])
def test_a_new_ledger_needs_both_locks_until_it_has_its_name(
    backed_up: Path,
    human: Human,
    command: tuple[str, ...],
    lock: Callable[[Path], AbstractContextManager[None]],
) -> None:
    def move(source: Path, target: Path) -> None:
        for held in (run_lock, admin_lock):
            with pytest.raises(LockHeldError), held(backed_up):
                pass
        os.rename(source, target)

    with lock(backed_up):
        assert human.run(*command) == 1
    assert human.prompts == 0
    assert human.run(*command, rename=move) == 0


def test_leftovers_of_earlier_attempts_are_listed_and_kept(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    leftover = path.with_name("main.db.tmp-20261201T000000000000Z")
    leftover.write_bytes(b"earlier")
    assert human.run(*REPLACE) == 0
    assert f"Left from an earlier attempt, and not used: {leftover}" in capsys.readouterr().out
    assert leftover.read_bytes() == b"earlier"


# Moving the files


@pytest.mark.parametrize("name", [f"main.db.tmp-{ATTEMPT}-wal", f"{ARCHIVE}.unrecorded"])
def test_a_name_with_the_timestamp_of_the_attempt_refuses_it(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    path.with_name(name).write_bytes(b"earlier")
    before = path.read_bytes()
    assert human.run(*REPLACE) == 1
    assert "already exist" in capsys.readouterr().err
    assert path.read_bytes() == before
    assert _files() == sorted(["main.db", name])


def test_a_day_that_changes_at_the_prompt_refuses_before_anything_is_moved(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    before = path.read_bytes()
    human.at_prompt = lambda: human.clock.set("2026-12-25T00:00:00Z")
    assert human.run(*REPLACE) == 1
    assert "has changed" in capsys.readouterr().err
    assert path.read_bytes() == before
    assert _files() == ["main.db", "main.db.tmp-20261225T000000000000Z"]


def test_a_companion_of_the_prepared_ledger_refuses_before_anything_is_moved(path: Path) -> None:
    class LeavingClock(TickingClock):
        """Leaves a WAL file beside the prepared ledger while SQLite is writing it."""

        def now(self) -> datetime:
            for prepared in Path("data").glob("main.db.tmp-*Z"):
                prepared.with_name(f"{prepared.name}-shm").touch()
            return super().now()

    before = path.read_bytes()
    assert Human(LeavingClock()).run(*REPLACE) == 1
    assert path.read_bytes() == before


@pytest.mark.parametrize("command", [REPLACE, _restore()], ids=["replace", "restore"])
@pytest.mark.parametrize("suffix", ["", "-journal", "-wal", "-shm"])
def test_a_file_that_appears_at_a_final_name_refuses_the_install(
    backed_up: Path,
    human: Human,
    capsys: pytest.CaptureFixture[str],
    suffix: str,
    command: tuple[str, ...],
) -> None:
    appeared = backed_up.with_name(f"main.db{suffix}")

    def move(source: Path, target: Path) -> None:
        os.rename(source, target)
        if source == backed_up:
            appeared.write_bytes(b"left by a crash")

    assert human.run(*command, rename=move) == 1
    assert appeared.read_bytes() == b"left by a crash"
    assert backed_up.exists() == (suffix == "")
    error = capsys.readouterr().err
    assert "already exist" in error
    assert "run the command again, which keeps the files archived so far" in error


def _files_with_companions(path: Path) -> list[str]:
    """Make the ledger unreadable, with every file that can stand beside it, in moving order."""
    names = ["main.db", "main.db-journal", "main.db-wal", "main.db-shm", "main.db.unrecorded"]
    for name in names:
        path.with_name(name).write_bytes(name.encode())
    return names


@pytest.mark.parametrize("moved", range(6))
def test_a_replacement_that_fails_after_any_move_leaves_no_ledger_and_can_be_repeated(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], moved: int
) -> None:
    names = _files_with_companions(path)
    sources: list[str] = []

    def move(source: Path, target: Path) -> None:
        if len(sources) == moved:
            raise PermissionError(13, "in use")
        sources.append(source.name)
        os.rename(source, target)

    command = (*REPLACE, "--mark", "test")
    assert human.run(*command, rename=move) == 1
    assert sources == names[:moved]
    assert path.exists() == (moved == 0)
    error = capsys.readouterr().err
    assert "in use" in error
    assert "run the command again" in error

    human.clock.advance(seconds=1)
    assert human.run(*command) == 0
    assert len(entries(path, human.clock)) == 3
    for index, name in enumerate(names):  # Nothing is lost or overwritten.
        attempt = ATTEMPT if index < moved else LATER_ATTEMPT
        archived = path.with_name(name.replace("main.db", f"main.db.archive-{attempt}"))
        assert archived.read_bytes() == name.encode()


def test_a_file_that_appears_at_an_archive_name_is_not_overwritten(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_cost(path)
    target = path.with_name(f"{ARCHIVE}.unrecorded")

    def move(source: Path, destination: Path) -> None:
        os.rename(source, destination)
        target.write_bytes(b"appeared")

    assert human.run(*REPLACE, rename=move) == 1
    assert f"these files already exist: {target}" in capsys.readouterr().err
    assert target.read_bytes() == b"appeared"
    assert path.with_name("main.db.unrecorded").exists()


def _crash_before_a_change(path: str, now: str) -> None:
    """Leave a journal, but no change in the ledger."""
    with open_ledger(Path(path), ControlledClock(now)) as ledger, ledger.write() as writer:
        writer.stop("unfinished")
        os._exit(CRASH)


def _crash_after_the_first_move(now: str) -> None:
    def crash(source: Path, target: Path) -> None:
        os.rename(source, target)
        os._exit(CRASH)

    Human(ControlledClock(now)).run(*REPLACE, rename=crash)


def test_an_interrupted_replacement_keeps_the_mark_when_it_is_repeated(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_cost(path)
    assert exit_code(start_worker(_crash_after_the_first_move, START)) == CRASH
    assert not path.exists()
    human.clock.advance(seconds=1)
    assert human.run("create", "main", "--mark", "test") == 1
    assert "use replace or restore" in capsys.readouterr().err
    assert human.run(*REPLACE) == 0
    output = capsys.readouterr().out
    assert f"Old ledger, already archived as {path.with_name(ARCHIVE)}: test, created" in output
    assert "Stop: active since" in output
    assert "Block: active since" in output
    assert "Mark: test" in output
    assert path.with_name(f"main.db.archive-{LATER_ATTEMPT}.unrecorded").exists()


@pytest.mark.parametrize("journal", [f"{ARCHIVE}-journal", "main.db-journal"])
def test_an_archived_ledger_with_a_journal_is_unreadable_and_no_source(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str], journal: str
) -> None:
    path.rename(path.with_name(ARCHIVE))
    path.with_name(journal).write_bytes(b"cut off")
    human.clock.advance(seconds=1)
    assert refused(human, *REPLACE)
    [output, error] = capsys.readouterr()
    assert "may be incomplete" in output
    assert "needs --mark" in error
    assert refused(human, "restore", "main")
    assert "Nothing can be restored" in capsys.readouterr().out
    assert refused(human, *_restore(ARCHIVE), "--mark", "test")
    assert "may be incomplete" in capsys.readouterr().err
    assert human.run(*REPLACE, "--mark", "test") == 0


def test_a_separated_journal_does_not_keep_an_older_archive_from_being_restored(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*REPLACE) == 0
    human.clock.advance(seconds=1)
    path.write_bytes(b"damaged")
    path.with_name("main.db-journal").write_bytes(b"cut off")
    command = (*_restore(ARCHIVE), "--mark", "test")

    def fail_second(source: Path, target: Path) -> None:
        if source.name.endswith("-journal"):
            raise PermissionError(13, "in use")
        os.rename(source, target)

    assert human.run(*command, rename=fail_second) == 1
    assert "run the command again" in capsys.readouterr().err
    human.clock.advance(seconds=1)
    assert human.run(*command) == 0


@pytest.mark.parametrize("command", [REPLACE, _restore()])
def test_archived_files_that_cannot_be_flushed_keep_a_ledger_from_being_installed(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str], command: tuple[str, ...]
) -> None:
    def fail(folder: Path) -> None:
        assert folder == backed_up.parent
        raise OSError(errno.EIO, "I/O error")

    assert human.run(*command, flush=fail) == 1
    assert "I/O error; no ledger was installed, so run the command again" in capsys.readouterr().err
    assert not backed_up.exists()
    human.clock.advance(seconds=1)
    assert human.run(*command) == 0


def test_an_installed_ledger_that_cannot_be_flushed_is_shown_with_a_warning(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    moved: list[bool] = []

    def fail_second(folder: Path) -> None:
        moved.append(path.exists())
        if len(moved) == 2:
            raise OSError(errno.EIO, "I/O error")

    assert human.run(*REPLACE, flush=fail_second) == 0
    assert moved == [False, True]  # After the archive, and after the move.
    output = capsys.readouterr().out
    assert "Replaced. It is stopped and blocked." in output
    assert "WARNING: a power failure could undo this" in output


def test_a_restore_interrupted_before_the_cost_file_moves_still_shows_its_cost(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_cost(backed_up)

    def fail_second(source: Path, target: Path) -> None:
        if source.name.endswith(".unrecorded"):
            raise PermissionError(13, "in use")
        os.rename(source, target)

    assert human.run(*_restore(), rename=fail_second) == 1
    assert not backed_up.exists()
    human.clock.advance(seconds=1)
    assert human.run(*_restore()) == 0
    capsys.readouterr()
    totals = ("--month-total-usd", "0.000005", "--day-total-usd", "0.000005")
    assert human.run("opening-spend", "main", *totals) == 0
    output = capsys.readouterr().out
    assert "Archived costs of 2026-12, 0.000005 in total:" in output
    assert "call 'a'" in output


# Restoring


def test_a_restore_installs_the_history_of_the_backup(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    old = entries(backed_up, human.clock)
    _save_cost(backed_up)
    source = backed_up.with_name(BACKUP).read_bytes()
    assert human.run(*_restore()) == 0
    after = entries(backed_up, human.clock)
    assert after[:3] == old
    assert [(entry.kind, entry.reason) for entry in after[3:]] == [
        (Kind.RESTORE, "lost disk"),
        (Kind.STOP, f"restored from {BACKUP}"),
        (Kind.BLOCK, f"restored from {BACKUP}"),
    ]
    archive = f"main.db.archive-{LATER_ATTEMPT}"
    assert _files() == ["main.db", archive, f"{archive}.unrecorded", BACKUP]
    assert backed_up.with_name(BACKUP).read_bytes() == source
    output = capsys.readouterr().out
    assert f"Restore from {BACKUP}: test, created {START}" in output
    assert "WARNING" not in output  # The backup and the old ledger are the same.
    assert "Restored. It is stopped and blocked." in output


def test_a_restore_shows_the_facts_of_the_backup_and_the_old_ledger_before_it_asks(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(backed_up, human.clock) as ledger, ledger.write() as writer:
        writer.stop("later")
    human.answer = "no"
    assert human.run(*_restore()) == 1
    assert human.prompts == 1
    shown = capsys.readouterr().out.splitlines()
    assert f"Restore from {BACKUP}: test, created {START}, latest entry {START}, 3 entries" in shown
    assert f"Old ledger: test, created {START}, latest entry {LATER}, 4 entries" in shown


def test_a_restore_warns_about_each_difference_from_the_old_ledger(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(backed_up, human.clock) as ledger, ledger.write() as writer:
        writer.stop("later")
    human.answer = "no"
    assert human.run(*_restore()) == 1
    output = capsys.readouterr().out
    assert "WARNING: the creation time differs" not in output
    latest = f"the latest entry time differs: {START} here, and {LATER} in the old ledger"
    assert f"WARNING: {latest}" in output
    assert "WARNING: the entry count differs: 3 here, and 4 in the old ledger" in output


def test_a_restore_lists_the_money_entries_it_leaves_out(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)  # Entries 4 to 7.
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        for call in ("kept open", "kept settled"):
            writer.reserve(call, 9)
        writer.settle("kept settled", 8)
        writer.other_cost(100, ["2026-11"], reason="kept")  # Entry 11.
    assert human.run("backup", "main") == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.correct(11, 10, reason="typo")  # Entry 12.
        writer.settle("kept open", 7)
        writer.reserve("lost", 9)
        writer.correct(writer.settle("lost", 20), 6)  # Entries 15, 16 for its block, and 17.
        writer.reserve("lost open", 5)
        lost = writer.other_cost(30, ["2026-11", "2026-12"], reason="server")
        writer.correct(lost, 40, reason="late bill")
        writer.income(50, "2026-12", reason="sale")
        writer.credit_purchase(60, reason="credits")
        writer.stop("checked")
        writer.opening_spend(1, 1)
    human.clock.advance(seconds=1)
    human.answer = "no"
    capsys.readouterr()
    assert human.run(*_restore()) == 1
    shown = capsys.readouterr().out.splitlines()
    first = shown.index("WARNING: the restored ledger will lack these entries of the old one:")
    end = next(i for i, line in enumerate(shown) if line.startswith("To be archived"))
    day = "on 2026-12-24"
    assert shown[first + 1 : end] == [
        f"Entry 12: correction {day}, of entry 11, because 'typo': -0.000090",
        "  2026-11: -0.000090",
        f"Entry 13: settlement {day}, for call 'kept open': 0.000007",
        "  2026-12: 0.000007",
        f"Entry 19: other_cost {day}, because 'server': 0.000040",
        "  2026-11: 0.000020",
        "  2026-12: 0.000020",
        f"Entry 21: income {day}, because 'sale': 0.000050",
        "  2026-12: 0.000050",
        f"Entry 22: credit_purchase {day}, because 'credits': 0.000060",
        f"Entry 24: opening_spend {day}: 0.000001",
        "Settled model calls of 2026-12: 1, which count as 0.000006",
        f"Open call 'lost open', reserved at {START}: 0.000005 reserved",
    ]


def test_an_entry_that_was_entered_again_is_not_entered_twice_after_restoring_back(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(100, ["2026-12"], reason="server")  # In every ledger.
    assert human.run("backup", "main") == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        kept = [
            writer.other_cost(80, ["2026-12"], reason="server"),
            writer.credit_purchase(60, reason="credits"),
        ]
        writer.correct(kept[0], 100, reason="late bill")
    human.clock.advance(seconds=1)
    capsys.readouterr()
    assert human.run(*_restore()) == 0
    assert "Enter it only if it is not the same" not in capsys.readouterr().out
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(80, ["2026-12"], reason="server")
        writer.other_cost(100, ["2026-11"], reason="server")
        writer.other_cost(100, ["2026-12"], reason="host")
        writer.income(100, "2026-12", reason="server")
        writer.credit_purchase(61, reason="credits")
        again = [
            writer.other_cost(90, ["2026-12"], reason="server"),
            writer.credit_purchase(60, reason="credits"),
        ]
        writer.other_cost(100, ["2026-12"], reason="server")
        writer.correct(again[0], 100, reason="typo")
    human.clock.advance(seconds=1)
    assert human.run(*_restore(f"main.db.archive-{LATER_ATTEMPT}")) == 0
    output = capsys.readouterr().out
    marked = {
        int(line.split()[1].rstrip(":")): int(line.rpartition(" ")[2])
        for line in output.splitlines()
        if "Enter it only if it is not the same" in line
    }
    # Each entry that the restored ledger has is matched only once.
    assert marked == dict(zip(again, kept, strict=True))
    assert LACKING in output


def test_entries_of_a_replacement_may_already_be_in_the_restored_archive(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.clock.advance(seconds=1)
    assert human.run(*REPLACE) == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(80, ["2026-12"], reason="server")
    human.clock.advance(seconds=1)
    capsys.readouterr()
    assert human.run(*_restore(f"main.db.archive-{LATER_ATTEMPT}")) == 0
    assert LACKING in capsys.readouterr().out


def test_a_backup_from_before_the_lost_entries_cannot_have_them_in_another_form(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(backed_up, human.clock) as ledger, ledger.write() as writer:
        writer.other_cost(80, ["2026-12"], reason="server")
    assert human.run(*_restore()) == 0
    output = capsys.readouterr().out
    assert "will lack these entries" in output
    assert LACKING not in output


def test_a_call_that_is_open_in_both_ledgers_is_not_left_out(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 9)
    assert human.run("backup", "main") == 0
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.stop("later")
    human.clock.advance(seconds=1)
    assert human.run(*_restore()) == 0
    assert "will lack" not in capsys.readouterr().out


def test_a_restore_of_the_whole_history_leaves_nothing_out(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    human.answer = "no"
    assert human.run(*_restore()) == 1
    output = capsys.readouterr().out
    assert "will lack" not in output
    assert "has a later entry" not in output


def test_a_restore_warns_about_a_copy_with_a_later_entry(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(backed_up, human.clock) as ledger, ledger.write() as writer:
        writer.stop("later")
    assert human.run("backup", "main") == 0
    backed_up.unlink()
    human.answer = "no"
    capsys.readouterr()
    assert human.run(*_restore()) == 1
    warning = f"WARNING: main.db.backup-{LATER_ATTEMPT} has a later entry, {LATER}, and 4 entries,"
    assert warning in capsys.readouterr().out


def test_a_repeated_restore_does_not_warn_about_the_old_ledger_itself(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_ledger(backed_up, human.clock) as ledger, ledger.write() as writer:
        writer.stop("later")

    def fail(folder: Path) -> None:
        raise OSError(errno.EIO, "I/O error")

    assert human.run(*_restore(), flush=fail) == 1  # Archived, but nothing is installed.
    assert not backed_up.exists()
    capsys.readouterr()
    human.clock.advance(seconds=1)
    assert human.run(*_restore()) == 0
    output = capsys.readouterr().out
    assert "Old ledger, already archived as" in output
    assert "has a later entry" not in output


def test_lost_corrections_and_costs_entered_as_the_text_says_count_once(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    open_for_calls(path, human.clock)
    with open_ledger(path, human.clock) as ledger, ledger.write() as writer:
        writer.reserve("a", 9)
        settled = writer.settle("a", 5)
    assert human.run("backup", "main") == 0
    correct = ("correct", "main", "--original", str(settled), "--amount-usd", "0.000008")
    assert human.run(*correct, "--reason", "checked") == 0
    human.clock.advance(seconds=1)
    source = next(path.parent.glob("*.backup-*")).name
    capsys.readouterr()
    assert human.run(*_restore(source)) == 0
    output = capsys.readouterr().out
    order = ["Next: re-enter the corrections it lacks of entries it has", "Then run opening-spend"]
    order += ["include the model costs of this month, also for a test ledger", "resume and lift"]
    places = [output.index(step) for step in order]
    assert places == sorted(places)
    assert "but use settle for a call that is open in it." in output
    assert human.run(*correct, "--reason", "checked") == 0
    totals = ("--month-total-usd", "0.000008", "--day-total-usd", "0.000008")
    assert human.run("opening-spend", "main", *totals) == 0
    with open_ledger(path, human.clock) as ledger:
        assert ledger.counted_for_limits(START[:10]) == Spending(8, 8)


def test_text_from_a_damaged_ledger_cannot_control_the_terminal(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    with raw(path) as connection:
        damage = "UPDATE entries SET reason = CAST(x'1B5B324AFF' AS TEXT) WHERE id = 2"
        change_protected(connection, "entries", damage)
    assert human.run("backup", "main") == 1
    assert human.run("replace", "main") == 1
    output = "".join(capsys.readouterr())
    assert "\\x1b[2J" in output
    assert "\x1b" not in output
    assert "Mark: unknown" in output


def test_a_restore_warns_if_the_backup_is_from_another_creation(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    assert human.run(*REPLACE) == 0
    human.answer = "no"
    capsys.readouterr()
    assert human.run(*_restore()) == 1
    output = capsys.readouterr().out
    created = f"the creation time differs: {START} here, and {LATER} in the old ledger"
    assert f"WARNING: {created}" in output
    assert "entry count" not in output


def test_a_restore_without_a_readable_old_ledger_warns_that_it_cannot_compare(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    warning = "WARNING: there is no readable old ledger to compare this with"
    backed_up.write_bytes(b"damaged")
    assert refused(human, *_restore())
    [output, error] = capsys.readouterr()
    assert warning in output
    assert "needs --mark" in error
    backed_up.unlink()  # Then only the backup can show the mark.
    assert human.run(*_restore()) == 0
    output = capsys.readouterr().out
    assert "Old ledger: none" in output
    assert warning in output
    assert len(entries(backed_up, human.clock)) == 6


def test_a_replacement_with_only_a_backup_needs_a_stated_mark(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    backed_up.unlink()
    assert refused(human, *REPLACE)
    assert "needs --mark" in capsys.readouterr().err
    assert human.run(*REPLACE, "--mark", "test") == 0


def test_a_backup_with_another_mark_is_refused(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    backup = backed_up.with_name("main.db.backup-20261201T000000000000Z")
    other = ledger_path("other")
    create_ledger(other, human.clock, Mark.LIVE)
    other.rename(backup)
    assert refused(human, *_restore(backup.name))
    assert f"{backup.name} is live, not test" in capsys.readouterr().err


@pytest.mark.parametrize("content", [b"", b"damaged"])
def test_a_backup_that_cannot_be_read_is_refused(
    backed_up: Path, human: Human, content: bytes
) -> None:
    backed_up.with_name(BACKUP).write_bytes(content)
    assert refused(human, *_restore())
    assert _files() == ["main.db", BACKUP]


@pytest.mark.parametrize(
    "source",
    ["main.db", f"other.db.backup-{ATTEMPT}", f"data/{BACKUP}", f"../data/{BACKUP}", "x\x1b[2J"],
)
def test_only_a_backup_or_archive_of_this_ledger_can_be_named(
    backed_up: Path, human: Human, capsys: pytest.CaptureFixture[str], source: str
) -> None:
    other = backed_up.with_name(f"other.db.backup-{ATTEMPT}")
    other.write_bytes(backed_up.with_name(BACKUP).read_bytes())
    assert refused(human, *_restore(source))
    error = capsys.readouterr().err
    assert "has no backup or archived ledger of this name" in error
    assert "\x1b" not in error


def test_an_open_call_of_a_line_the_ledger_lacks_reaches_opening_spend(
    path: Path, human: Human, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_cost(path)
    assert refused(human, "repair", "main")
    assert "run backup, then restore from that backup" in capsys.readouterr().err
    assert human.run("backup", "main") == 0
    human.clock.advance(seconds=1)
    assert human.run(*_restore()) == 0
    capsys.readouterr()
    assert refused(human, "opening-spend", "main")
    output = capsys.readouterr().out
    assert "call 'a', reserved at" in output
    assert "This ledger has the call" not in output
