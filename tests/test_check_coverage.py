"""tools/check_coverage.py, which enforces 100% coverage in money modules."""

import io
from pathlib import Path

from coverage import CoverageData

from tools.check_coverage import check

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
    assert _check(package, tmp_path / ".coverage") == ["ledger: no coverage data"]


def test_an_exclusion_pragma_fails_even_with_full_coverage(tmp_path: Path) -> None:
    package = _package(tmp_path, "x = 1  # pragma: no cover\n")
    failures = _check(package, _record(tmp_path, package, [1]))
    assert failures == ["__init__.py in ledger: `pragma: no cover` is not allowed in money modules"]
