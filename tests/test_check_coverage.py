"""tools/check_coverage.py, which enforces 100% coverage in money modules."""

import io
import os
import time
from pathlib import Path

import pytest
from coverage import CoverageData

from tools.check_coverage import MONEY_MODULES, check, main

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
    [
        "# pragma: no cover",
        "#pragma:no cover",
        "# PRAGMA: NOCOVER",
        "# pragma: no branch",
        "# pragma no cover",
    ],
)
def test_a_coverage_pragma_fails_even_with_full_coverage(tmp_path: Path, pragma: str) -> None:
    package = _package(tmp_path, f"x = 1  {pragma}\n")
    failures = _check(package, _record(tmp_path, package, [1]))
    assert failures == ["__init__.py in ledger: coverage pragmas are not allowed in money modules"]


def test_a_file_without_data_fails_even_if_the_rest_is_covered(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    (package / "ledger" / "sub").mkdir()
    (package / "ledger" / "sub" / "rules.py").write_text("z = 3\n", encoding="utf-8")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures == ["rules.py in ledger: no coverage data"]


def test_a_pragma_in_a_string_still_fails_in_a_money_module(tmp_path: Path) -> None:
    # Coverage matches the raw line, so a string can exclude code just as a comment can.
    package = _package(tmp_path, 'if 1 and "# pragma: no cover":\n    y = 2\n')
    failures = _check(package, _record(tmp_path, package, [1, 2]))
    assert failures == ["__init__.py in ledger: coverage pragmas are not allowed in money modules"]


def test_a_pragma_in_a_string_is_ignored_outside_money_modules(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, 'x = "# pragma: no cover"\n')
    assert _check(package, _record(tmp_path, package, [1, 2, 3])) == []


def _other_module(package: Path, source: str) -> None:
    (package / "llm.py").write_text(source, encoding="utf-8")


@pytest.mark.parametrize(
    "pragma",
    [
        "# pragma: no cover",
        "# pragma: no branch -  ",
        "# pragma: no cover  # noqa: E501",
        "# pragma: no cover ...",
    ],
)
def test_a_pragma_outside_money_modules_needs_a_reason(tmp_path: Path, pragma: str) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, f"x = 1\nif x:  {pragma}\n    y = 2\n")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures == ["llm.py:2: pragma needs a reason"]


def test_a_pragma_with_a_reason_passes_outside_money_modules(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, "x = 1  # pragma: no cover - only on Windows\n")
    assert _check(package, _record(tmp_path, package, [1, 2, 3])) == []


def test_an_unreadable_file_outside_money_modules_fails(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, "x = (\n")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert len(failures) == 1
    assert failures[0].startswith("llm.py: cannot be read")


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "freelunch").mkdir(parents=True)
    (root / "pyproject.toml").write_text("", encoding="utf-8")
    return root


def test_main_rejects_data_older_than_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    data_file = root / ".coverage"
    data_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("COVERAGE_FILE", str(data_file))
    source = root / "src" / "freelunch" / "llm.py"
    source.write_text("", encoding="utf-8")
    written = data_file.stat().st_mtime
    os.utime(source, (written + 10, written + 10))
    assert main(root, [root / "src"]) == 1


def test_main_passes_fresh_data_without_money_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    data_file = root / ".coverage"
    data = CoverageData(basename=str(data_file))
    data.add_lines({})
    data.write()
    assert data_file.is_file()
    _date_ahead(data_file)
    monkeypatch.setenv("COVERAGE_FILE", str(data_file))
    assert main(root, [root / "src"]) == 0


def _date_ahead(path: Path) -> None:
    """Date a report after the setup, as a real one is written after the code it measures."""
    ahead = time.time() + 1000
    os.utime(path, (ahead, ahead))


@pytest.mark.parametrize(("arcs", "expected"), [(False, 1), (True, 0)])
def test_main_rejects_measured_data_without_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arcs: bool, expected: int
) -> None:
    # e.g. a .coveragerc that turns `branch = true` off.
    root = _repo(tmp_path)
    module = root / "src" / "freelunch" / "llm.py"
    module.write_text("x = 1\n", encoding="utf-8")
    data_file = root / ".coverage"
    data = CoverageData(basename=str(data_file))
    if arcs:
        data.add_arcs({str(module): [(-1, 1), (1, -1)]})
    else:
        data.add_lines({str(module): [1]})
    data.write()
    _date_ahead(data_file)
    monkeypatch.setenv("COVERAGE_FILE", str(data_file))
    assert main(root, [root / "src"]) == expected


def test_main_rejects_a_missing_data_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path)
    monkeypatch.delenv("COVERAGE_FILE", raising=False)
    assert main(root, [root / "src"]) == 1


def test_the_money_modules_are_ledger_budget_and_admin() -> None:
    assert MONEY_MODULES == ("ledger", "budget", "admin")


@pytest.mark.parametrize("name", MONEY_MODULES)
def test_a_single_file_money_module_is_checked(tmp_path: Path, name: str) -> None:
    package = tmp_path / "freelunch"
    package.mkdir()
    module = package / f"{name}.py"
    module.write_text(LEDGER, encoding="utf-8")
    data_file = tmp_path / ".coverage"
    data = CoverageData(basename=str(data_file))
    data.add_lines({str(module): [1, 2]})
    data.write()
    assert _check(package, data_file) == [f"{name}: 66.67% covered, 100% required"]


def test_one_missed_line_in_two_hundred_fails(tmp_path: Path) -> None:
    package = _package(tmp_path, "".join(f"x{n} = {n}\n" for n in range(200)))
    failures = _check(package, _record(tmp_path, package, list(range(1, 200))))
    assert failures == ["ledger: 99.50% covered, 100% required"]


def test_an_undecodable_money_file_fails(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    (package / "ledger" / "bad.py").write_bytes(b"x = '\xff'\n")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures[0].startswith("bad.py in ledger: cannot be read")


def test_a_pragma_in_a_nested_module_needs_a_reason(tmp_path: Path) -> None:
    package = _package(tmp_path, LEDGER)
    (package / "agent").mkdir()
    (package / "agent" / "loop.py").write_text("x = 1  # pragma: no cover\n", encoding="utf-8")
    assert _check(package, _record(tmp_path, package, [1, 2, 3])) == [
        "agent/loop.py:1: pragma needs a reason"
    ]


@pytest.mark.parametrize(
    ("reason", "passes"), [("_", False), ("7", True), ("nur unter Windows", True), ("Ü", True)]
)
def test_a_reason_needs_a_letter_or_digit(tmp_path: Path, reason: str, passes: bool) -> None:
    package = _package(tmp_path, LEDGER)
    _other_module(package, f"x = 1  # pragma: no cover {reason}\n")
    failures = _check(package, _record(tmp_path, package, [1, 2, 3]))
    assert failures == ([] if passes else ["llm.py:1: pragma needs a reason"])
