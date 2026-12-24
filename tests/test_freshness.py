"""tools/freshness.py, which rejects test reports older than what they describe."""

import os
from pathlib import Path

from tools.freshness import WATCHED, newer_sources, stale_messages


def _at(path: Path, offset: float, reference: Path) -> Path:
    path.write_text("", encoding="utf-8")
    written = reference.stat().st_mtime
    os.utime(path, (written + offset, written + offset))
    return path


def _report(tmp_path: Path) -> Path:
    report = tmp_path / "report.xml"
    report.write_text("", encoding="utf-8")
    return report


def test_files_changed_after_the_report_are_found_in_every_root(tmp_path: Path) -> None:
    report = _report(tmp_path)
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    newer = [_at(second / "z.py", 10, report), _at(first / "y.py", 10, report)]
    _at(first / "old.py", -10, report)
    assert newer_sources(report, [second, first]) == sorted(newer)


def test_a_listed_file_counts_as_well(tmp_path: Path) -> None:
    report = _report(tmp_path)
    config = _at(tmp_path / "pyproject.toml", 10, report)
    assert newer_sources(report, [config]) == [config]


def test_a_missing_report_has_nothing_newer(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    assert newer_sources(tmp_path / "report.xml", [tmp_path]) == []


def test_messages_name_each_changed_file(tmp_path: Path) -> None:
    report = _report(tmp_path)
    _at(tmp_path / "a.py", 10, report)
    assert stale_messages(report, [tmp_path], tmp_path) == [
        "a.py: changed after report.xml; run the tests again"
    ]


def test_the_watched_paths_cover_code_tests_tools_and_configuration() -> None:
    assert [path.name for path in WATCHED] == ["src", "tests", "tools", "pyproject.toml"]
