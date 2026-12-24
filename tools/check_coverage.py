"""Enforce the coverage rules in docs/testing.md that coverage itself cannot.

Each money module that exists needs 100% coverage and no exclusion pragma anywhere in its
text, every other pragma comment in `src/` needs a reason, and the data must be newer than
the code it measures.
Run it from the repo root as `python -m tools.check_coverage` after `pytest --cov`,
which writes the coverage data it reads.
"""

import os
import re
import sys
import tokenize
from pathlib import Path
from typing import TextIO

import coverage

from tools.freshness import ROOT, WATCHED, stale_messages

MONEY_MODULES = ("ledger", "budget", "admin")
# Every spelling coverage accepts, e.g. "#pragma:no cover", "# PRAGMA: NOCOVER", "no branch".
PRAGMA = re.compile(r"#\s*pragma\s*:?\s*no\s*(cover|branch)", re.IGNORECASE)
# A reason needs a word, e.g. "# pragma: no cover - Windows only". A later `#` directive,
# such as a linter code, is not a reason.
REASON = re.compile(r"[^\W_]")


def module_files(package: Path, name: str) -> list[Path]:
    """The source files of one module, whether it is a package or a single file."""
    folder = package / name
    if folder.is_dir():
        return sorted(folder.rglob("*.py"))
    single = package / f"{name}.py"
    return [single] if single.is_file() else []


def has_pragma_text(path: Path) -> bool:
    """Whether any line holds a pragma, even inside a string, as coverage itself reads it."""
    return bool(PRAGMA.search(path.read_text(encoding="utf-8")))


def unexplained_pragmas(path: Path) -> list[int]:
    """Lines whose pragma comment gives no reason before any further `#` directive."""
    lines = []
    with path.open("rb") as source:
        for token in tokenize.tokenize(source.readline):
            if token.type != tokenize.COMMENT:
                continue
            for match in PRAGMA.finditer(token.string):
                reason = token.string[match.end() :].split("#", 1)[0]
                if not REASON.search(reason):
                    lines.append(token.start[0])
    return lines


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
        for path in files:
            try:
                if has_pragma_text(path):
                    failures.append(
                        f"{path.name} in {name}: coverage pragmas are not allowed in money modules"
                    )
            except UnicodeDecodeError as error:
                failures.append(f"{path.name} in {name}: cannot be read: {error}")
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
        name = path.relative_to(package).as_posix()
        try:
            failures += [
                f"{name}:{line}: pragma needs a reason" for line in unexplained_pragmas(path)
            ]
        except (SyntaxError, tokenize.TokenError, UnicodeDecodeError) as error:
            failures.append(f"{name}: cannot be read: {error}")
    return failures


def _has_branch_data(data_file: Path) -> bool:
    data = coverage.CoverageData(basename=str(data_file))
    data.read()
    return data.has_arcs() or not data.measured_files()


def main(root: Path = ROOT, watched: list[Path] = WATCHED) -> int:
    data_file = Path(os.environ.get("COVERAGE_FILE", root / ".coverage"))
    if not data_file.is_file():
        failures = [f"{data_file.name} is missing; run pytest with --cov"]
    elif not _has_branch_data(data_file):
        # Another coverage config, e.g. a .coveragerc, can turn branch coverage off.
        failures = [f"{data_file.name} holds no branch data; branch = true must apply"]
    else:
        failures = stale_messages(data_file, watched, root) or check(
            root / "src" / "freelunch", data_file, root / "pyproject.toml"
        )
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
