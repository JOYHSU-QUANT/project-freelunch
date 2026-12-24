"""tools/freshness.py, which rejects test reports older than what they describe."""

import os
import time
from pathlib import Path

from tools.freshness import (
    ROOT,
    ROOT_CONFIGS,
    WATCHED,
    missing_sources,
    newer_sources,
    stale_messages,
)

# The report's time, ahead of everything a test sets up, so setup alone never looks newer.
WRITTEN = time.time() + 1000


def _report(tmp_path: Path) -> Path:
    report = tmp_path / "report.xml"
    report.write_text("", encoding="utf-8")
    os.utime(report, (WRITTEN, WRITTEN))
    return report


def _at(path: Path, offset: float) -> Path:
    """Write the file, then date it `offset` seconds after the report."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    os.utime(path, (WRITTEN + offset, WRITTEN + offset))
    return path


def test_files_changed_after_the_report_are_found_in_every_root(tmp_path: Path) -> None:
    report = _report(tmp_path)
    first, second = tmp_path / "a", tmp_path / "b"
    newer = [_at(second / "z.py", 10), _at(first / "y.py", 10)]
    _at(first / "old.py", -10)
    assert newer_sources(report, [second, first]) == sorted(newer)


def test_a_listed_file_counts_as_well(tmp_path: Path) -> None:
    report = _report(tmp_path)
    config = _at(tmp_path / "pyproject.toml", 10)
    assert newer_sources(report, [config]) == [config]


def test_a_missing_report_has_nothing_newer(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    assert newer_sources(tmp_path / "report.xml", [tmp_path]) == []


def test_messages_name_each_changed_file(tmp_path: Path) -> None:
    report = _report(tmp_path)
    _at(tmp_path / "a.py", 10)
    assert stale_messages(report, [tmp_path], tmp_path) == [
        "a.py: changed after report.xml; run the tests again"
    ]


def test_nested_and_non_python_files_count(tmp_path: Path) -> None:
    report = _report(tmp_path)
    folder = tmp_path / "a"
    newer = [_at(folder / "b" / "c.py", 10), _at(folder / "ci.yml", 10)]
    assert newer_sources(report, [folder]) == sorted(newer)


def test_bytecode_caches_and_missing_files_do_not_count(tmp_path: Path) -> None:
    report = _report(tmp_path)
    cache = _at(tmp_path / "a" / "__pycache__" / "c.cpython-312.pyc", 10)
    os.utime(cache.parent, (WRITTEN + 10, WRITTEN + 10))
    assert newer_sources(report, [tmp_path / "a", tmp_path / "gone.toml"]) == []


def test_a_file_written_with_the_report_is_not_newer(tmp_path: Path) -> None:
    report = _report(tmp_path)
    _at(tmp_path / "a.py", 0)
    assert newer_sources(report, [tmp_path]) == []


def test_a_deleted_file_makes_its_folder_newer(tmp_path: Path) -> None:
    code = _at(tmp_path / "src" / "gone.py", -10)
    report = _report(tmp_path)
    code.unlink()
    folder = tmp_path / "src"
    # The deletion dates the folder now; move it past the report as a later deletion would.
    os.utime(folder, (WRITTEN + 10, WRITTEN + 10))
    assert newer_sources(report, [folder]) == [folder]


def test_a_real_deletion_changes_the_folder_time(tmp_path: Path) -> None:
    folder = tmp_path / "src"
    folder.mkdir()
    (folder / "gone.py").write_text("", encoding="utf-8")
    os.utime(folder, (0, 0))
    (folder / "gone.py").unlink()
    assert folder.stat().st_mtime > 0


def test_messages_show_nested_and_outside_paths(tmp_path: Path) -> None:
    report = _report(tmp_path)
    nested = _at(tmp_path / "root" / "src" / "a.py", 10)
    outside = _at(tmp_path / "b.py", 10)
    assert stale_messages(report, [nested, outside], tmp_path / "root") == [
        f"{outside.as_posix()}: changed after report.xml; run the tests again",
        "src/a.py: changed after report.xml; run the tests again",
    ]


def test_the_watched_paths_cover_what_the_tests_read() -> None:
    core = [
        "src",
        "tests",
        "tools",
        ".github",
        ".githooks",
        ".claude/hooks",
        "docs/architecture.md",
        "pyproject.toml",
        "uv.lock",
        ".gitleaks.toml",
    ]
    assert [path.relative_to(ROOT).as_posix() for path in WATCHED] == [*core, *ROOT_CONFIGS]
    assert all((ROOT / name).exists() for name in core)
    assert ROOT_CONFIGS == (
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "tox.ini",
        "setup.cfg",
        "conftest.py",
        ".coveragerc",
    )


def test_a_watched_file_deleted_after_the_report_is_stale(tmp_path: Path) -> None:
    report = _report(tmp_path)
    gone = tmp_path / "uv.lock"
    assert missing_sources(report, [gone]) == [gone]
    assert stale_messages(report, [gone], tmp_path) == ["uv.lock: missing; run the tests again"]


def test_a_root_config_may_be_absent(tmp_path: Path) -> None:
    report = _report(tmp_path)
    assert missing_sources(report, [tmp_path / name for name in ROOT_CONFIGS]) == []


def test_nothing_is_missing_without_a_report(tmp_path: Path) -> None:
    assert missing_sources(tmp_path / "report.xml", [tmp_path / "uv.lock"]) == []
