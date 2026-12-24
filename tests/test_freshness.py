"""tools/freshness.py, which rejects test reports older than what they describe."""

import os
from pathlib import Path

from tools.freshness import ROOT, WATCHED, newer_sources, stale_messages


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


def test_nested_and_non_python_files_count(tmp_path: Path) -> None:
    report = _report(tmp_path)
    (tmp_path / "a" / "b").mkdir(parents=True)
    folder = tmp_path / "a"
    newer = [_at(folder / "b" / "c.py", 10, report), _at(folder / "ci.yml", 10, report)]
    assert newer_sources(report, [tmp_path / "a"]) == sorted(newer)


def test_bytecode_caches_and_missing_files_do_not_count(tmp_path: Path) -> None:
    report = _report(tmp_path)
    (tmp_path / "a" / "__pycache__").mkdir(parents=True)
    _at(tmp_path / "a" / "__pycache__" / "c.cpython-312.pyc", 10, report)
    assert newer_sources(report, [tmp_path / "a", tmp_path / "gone.toml"]) == []


def test_a_file_written_with_the_report_is_not_newer(tmp_path: Path) -> None:
    report = _report(tmp_path)
    _at(tmp_path / "a.py", 0, report)
    assert newer_sources(report, [tmp_path]) == []


def test_messages_show_nested_and_outside_paths(tmp_path: Path) -> None:
    report = _report(tmp_path)
    (tmp_path / "root" / "src").mkdir(parents=True)
    nested = _at(tmp_path / "root" / "src" / "a.py", 10, report)
    outside = _at(tmp_path / "b.py", 10, report)
    assert stale_messages(report, [nested, outside], tmp_path / "root") == [
        f"{outside.as_posix()}: changed after report.xml; run the tests again",
        "src/a.py: changed after report.xml; run the tests again",
    ]


def test_the_watched_paths_cover_what_the_tests_read() -> None:
    assert [path.relative_to(ROOT).as_posix() for path in WATCHED] == [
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
    assert all(path.exists() for path in WATCHED)
