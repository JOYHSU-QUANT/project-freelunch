"""tools/check_coverage.py, which enforces 100% coverage in money modules."""

import io
import os
from pathlib import Path

import pytest
from coverage import CoverageData

from tools.check_coverage import check, main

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
    CoverageData(basename=str(data_file)).write()
    monkeypatch.setenv("COVERAGE_FILE", str(data_file))
    assert main(root, [root / "src"]) == 0
