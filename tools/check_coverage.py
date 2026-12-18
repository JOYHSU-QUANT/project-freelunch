"""Require 100% coverage, with no exclusion pragmas, in each money module that exists.

Run it after `pytest --cov`, which writes the coverage data it reads.
"""

import os
import sys
from pathlib import Path
from typing import TextIO

import coverage
from coverage.exceptions import NoDataError

ROOT = Path(__file__).resolve().parent.parent
MONEY_MODULES = ("ledger", "budget", "admin")


def module_files(package: Path, name: str) -> list[Path]:
    """The source files of one module, whether it is a package or a single file."""
    folder = package / name
    if folder.is_dir():
        return sorted(folder.rglob("*.py"))
    single = package / f"{name}.py"
    return [single] if single.is_file() else []


def check(
    package: Path, data_file: Path, config_file: Path | bool, out: TextIO = sys.stdout
) -> list[str]:
    """Return one failure message per problem, after printing each module's report."""
    cov = coverage.Coverage(data_file=str(data_file), config_file=config_file)
    cov.load()
    failures: list[str] = []
    for name in MONEY_MODULES:
        files = module_files(package, name)
        if not files:
            print(f"{name}: not added yet", file=out)
            continue
        failures += [
            f"{path.name} in {name}: `pragma: no cover` is not allowed in money modules"
            for path in files
            if "pragma: no cover" in path.read_text(encoding="utf-8")
        ]
        try:
            percent = cov.report(include=[str(path) for path in files], file=out, precision=2)
        except NoDataError:
            failures.append(f"{name}: no coverage data")
            continue
        if percent < 100:
            failures.append(f"{name}: {percent:.2f}% covered, 100% required")
    return failures


def main() -> int:
    data_file = Path(os.environ.get("COVERAGE_FILE", ROOT / ".coverage"))
    failures = check(ROOT / "src" / "freelunch", data_file, ROOT / "pyproject.toml")
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
