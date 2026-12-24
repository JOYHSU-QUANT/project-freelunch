"""Enforce the coverage rules in docs/testing.md that coverage itself cannot.

Each money module that exists needs 100% coverage and no exclusion pragmas, every other
pragma in `src/` needs a reason, and the data must be newer than the code it measures.
Run it after `pytest --cov`, which writes the coverage data it reads.
"""

import os
import re
import sys
import tokenize
from pathlib import Path
from typing import TextIO

import coverage

ROOT = Path(__file__).resolve().parent.parent
MONEY_MODULES = ("ledger", "budget", "admin")
# Every spelling coverage accepts, e.g. "#pragma:no cover", "# PRAGMA: NOCOVER", "no branch".
PRAGMA = re.compile(r"#\s*pragma\s*:?\s*no\s*(cover|branch)", re.IGNORECASE)
# What may separate a pragma from its reason, e.g. "# pragma: no cover - Windows only".
REASON_SEPARATORS = " \t-:;,()"


def module_files(package: Path, name: str) -> list[Path]:
    """The source files of one module, whether it is a package or a single file."""
    folder = package / name
    if folder.is_dir():
        return sorted(folder.rglob("*.py"))
    single = package / f"{name}.py"
    return [single] if single.is_file() else []


def pragma_comments(path: Path) -> list[tuple[int, str]]:
    """Each pragma in a comment, as its line number and the text after it."""
    found = []
    with path.open("rb") as source:
        for token in tokenize.tokenize(source.readline):
            if token.type != tokenize.COMMENT:
                continue
            match = PRAGMA.search(token.string)
            if match:
                found.append((token.start[0], token.string[match.end() :]))
    return found


def _normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(path))


def check(
    package: Path, data_file: Path, config_file: Path | bool, out: TextIO = sys.stdout
) -> list[str]:
    """Return one failure message per problem, after printing each money module's report."""
    cov = coverage.Coverage(data_file=str(data_file), config_file=config_file)
    cov.load()
    measured = {_normalized(f) for f in cov.get_data().measured_files()}
    failures: list[str] = []
    money_files: set[str] = set()
    for name in MONEY_MODULES:
        files = module_files(package, name)
        if not files:
            print(f"{name}: not added yet", file=out)
            continue
        money_files |= {_normalized(path) for path in files}
        failures += [
            f"{path.name} in {name}: coverage pragmas are not allowed in money modules"
            for path in files
            if pragma_comments(path)
        ]
        unmeasured = [path for path in files if _normalized(path) not in measured]
        failures += [f"{path.name} in {name}: no coverage data" for path in unmeasured]
        if unmeasured:
            continue
        percent = cov.report(include=[str(path) for path in files], file=out, precision=2)
        if percent < 100:
            failures.append(f"{name}: {percent:.2f}% covered, 100% required")
    for path in sorted(package.rglob("*.py")):
        if _normalized(path) in money_files:
            continue
        failures += [
            f"{path.relative_to(package).as_posix()}:{line}: pragma needs a reason"
            for line, rest in pragma_comments(path)
            if not rest.strip(REASON_SEPARATORS)
        ]
    return failures


def newer_sources(data_file: Path, roots: list[Path]) -> list[Path]:
    """Python files changed after the coverage data was written."""
    if not data_file.is_file():
        return []
    written = data_file.stat().st_mtime
    return sorted(
        path
        for root in roots
        for path in root.rglob("*.py")
        if "__pycache__" not in path.parts and path.stat().st_mtime > written
    )


def main() -> int:
    data_file = Path(os.environ.get("COVERAGE_FILE", ROOT / ".coverage"))
    stale = newer_sources(data_file, [ROOT / "src", ROOT / "tests"])
    failures = [
        f"{path.relative_to(ROOT).as_posix()}: changed after the coverage data; run pytest --cov"
        for path in stale
    ]
    if not failures:
        failures = check(ROOT / "src" / "freelunch", data_file, ROOT / "pyproject.toml")
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
