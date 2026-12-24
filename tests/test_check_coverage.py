"""tools/check_coverage.py, which enforces 100% coverage in money modules."""

import io
import os
from pathlib import Path

import pytest
from coverage import CoverageData

from tools.check_coverage import check, newer_sources

LEDGER = "x = 1\nif x:\n    y = 2\n"


def _package(root: Path, source: str) -> Path:
    package = root / "freelunch"
    (package / "ledger").mkdir(parents=True)
    (package / "ledger" / "__init__.py").write_text(source, encoding="utf-8")
    return package


def _record(root: Path, package: Path, lines: list[int]) -> Path:
    data_file = root / ".coverage"
    data = CoverageData(basename=str(data_file))
    data.add_lines({str(package / "ledger" / "__init__.py"): lines})
    data.write()
    return data_file


def _check(package: Path, data_file: Path) -> list[str]:
    return check(package, data_file, config_file=False, out=io.StringIO())


def test_modules_not_added_yet_pass(tmp_path: Path) -> None:
    (tmp_path / "freelunch").mkdir()
    assert _check(tmp_path / "freelunch", tmp_path / ".coverage") == []


def test_full_coverage_passes(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    assert _check(package, _record(tmp_path, package, [1, 2, 3])) == []


def test_partial_coverage_fails(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    failures = _check(package, _record(tmp_path, package, [1, 2]))
    assert failures == ["ledger: 66.67% covered, 100% required"]


def test_a_module_without_data_fails(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    assert _check(package, tmp_path / ".coverage") == ["__init__.py in ledger: no coverage data"]


@pytest.mark.parametrize(
    "pragma",
    ["# pragma: no cover", "#pragma:no cover", "# PRAGMA: NOCOVER", "# pragma: no branch"],
)
def test_a_coverage_pragma_fails_even_with_full_coverage(tmp_path: Path, pragma: str) -> None:
    package = _package(tmp_path, f"x = 1  {pragma}\n")
    failures = _check(package, _record(tmp_path, package, [1]))
    assert "__init__.py in ledger: coverage pragmas are not allowed in money modules" in failures


def test_a_file_without_data_fails_even_if_the_rest_is_covered(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    (package / "ledger" / "sub").mkdir()
    (package / "ledger" / "sub" / "rules.py").write_text("z = 3\n", encoding="utf-8")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures == ["rules.py in ledger: no coverage data"]


def test_a_pragma_in_a_string_is_not_a_pragma(tmp_path: Path) -> None:
    package = _package(tmp_path, 'x = "# pragma: no cover"\n')
    assert _check(package, _record(tmp_path, package, [1])) == []


def _other_module(package: Path, source: str) -> None:
    (package / "llm.py").write_text(source, encoding="utf-8")


@pytest.mark.parametrize("pragma", ["# pragma: no cover", "# pragma: no branch -  "])
def test_a_pragma_outside_money_modules_needs_a_reason(tmp_path: Path, pragma: str) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, f"x = 1\nif x:  {pragma}\n    y = 2\n")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures == ["llm.py:2: pragma needs a reason"]


def test_a_pragma_with_a_reason_passes_outside_money_modules(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, "x = 1  # pragma: no cover - only on Windows\n")
    assert _check(package, _record(tmp_path, package, [1, 2, 3])) == []


def test_sources_changed_after_the_data_are_reported(tmp_path: Path) -> None:
    data_file = tmp_path / ".coverage"
    data_file.write_text("", encoding="utf-8")
    old, new = tmp_path / "old.py", tmp_path / "new.py"
    old.write_text("", encoding="utf-8")
    new.write_text("", encoding="utf-8")
    written = data_file.stat().st_mtime
    os.utime(old, (written - 10, written - 10))
    os.utime(new, (written + 10, written + 10))
    assert newer_sources(data_file, [tmp_path]) == [new]


def test_missing_data_has_no_newer_sources(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("", encoding="utf-8")
    assert newer_sources(tmp_path / ".coverage", [tmp_path]) == []
