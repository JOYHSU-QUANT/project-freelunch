"""Fail on any skip docs/testing.md does not allow, reading pytest's junit XML report.

It runs after pytest, in its own process, so a test cannot change the result it reads.
Run it from the repo root as `python -m tools.check_skips` after
`pytest --junitxml=.pytest-results.xml`.
"""

import ast
import os
import sys
import tokenize
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

from tools.freshness import ROOT, WATCHED, stale_messages

RESULTS = ROOT / ".pytest-results.xml"
TESTS = ROOT / "tests"
SRC = ROOT / "src"
TOOLS = ROOT / "tools"
# Names that keep a test out of the report instead of skipping it, mark an expected
# failure, which passes unseen when it is not strict, or replace how a test runs, which can
# report a pass without running it.
HIDING = frozenset(
    {
        "xfail",
        "collect_ignore",
        "collect_ignore_glob",
        "pytest_collection_modifyitems",
        "pytest_ignore_collect",
        "pytest_deselected",
        "pytest_pyfunc_call",
        "pytest_runtest_protocol",
        "pytest_runtest_setup",
        "pytest_runtest_call",
        "pytest_runtest_makereport",
        "pytest_runtest_logreport",
        "pytest_report_teststatus",
        "pytest_plugins",
        "pluginmanager",
        "hookimpl",
        "_pytest",
    }
)
# Long lists bury the cause, e.g. a partial run that leaves out most tests.
SHOWN = 10


def in_ci() -> bool:
    """Whether this runs in CI, where a missing tool must fail instead of skipping."""
    return os.environ.get("CI", "").strip().lower() not in ("", "false", "0")


@dataclass(frozen=True)
class Skip:
    test: str
    kind: str  # "skip", "xfail", or "collection"
    reason: str


def allowed(skip: Skip, platform: str, ci: bool) -> bool:
    """Each allowed reason holds only where its condition does."""
    if skip.kind != "skip":
        return False
    if skip.reason == "Windows has no socket.sendmsg":
        return platform == "win32"
    if skip.reason == "gitleaks is not installed":
        return not ci
    return False


def _name(case: ElementTree.Element) -> str:
    return ".".join(part for part in (case.get("classname"), case.get("name")) if part)


def read_skips(cases: list[ElementTree.Element]) -> list[Skip]:
    """Every skipped test, expected failure, and skipped module among the test cases."""
    skips = []
    for case in cases:
        test = _name(case)
        for element in case.findall("skipped"):
            message = element.get("message") or ""
            kind = {"pytest.skip": "skip", "pytest.xfail": "xfail"}.get(
                element.get("type") or "", "collection"
            )
            reason = message if kind != "collection" else (element.text or message).strip()
            skips.append(Skip(test, kind, reason))
    return skips


def defined_tests(tests: Path) -> set[str]:
    """Each test function in the test files, named as the junit report names it."""
    found = set()
    for path in sorted([*tests.rglob("test_*.py"), *tests.rglob("*_test.py")]):
        module = ".".join(path.relative_to(tests.parent).with_suffix("").parts)
        for node in ast.parse(path.read_bytes()).body:
            if _is_test(node, "test"):
                found.add(f"{module}.{node.name}")  # type: ignore[attr-defined]
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                found |= {
                    f"{module}.{node.name}.{item.name}"  # type: ignore[attr-defined]
                    for item in node.body
                    if _is_test(item, "test")
                }
    return found


def _is_test(node: ast.stmt, prefix: str) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
        prefix
    )


def _reported(cases: list[ElementTree.Element]) -> set[str]:
    """Each test function in the report, with the parameters dropped from its name."""
    return {
        ".".join(
            part for part in (case.get("classname"), (case.get("name") or "").split("[")[0]) if part
        )
        for case in cases
    }


def check(results: Path, platform: str, ci: bool, expected: set[str] | None = None) -> list[str]:
    """Disallowed skips and failed tests, and, given `expected`, tests the report lacks."""
    if not results.is_file():
        return [f"{results.name} is missing; run pytest with --junitxml={results.name}"]
    try:
        cases = list(ElementTree.parse(results).iter("testcase"))
    except ElementTree.ParseError as error:
        return [f"{results.name} cannot be read: {error}"]
    if not cases:
        return [f"{results.name} holds no tests"]
    failures = [
        f"{skip.test}: {skip.kind} not allowed by docs/testing.md: {skip.reason}"
        for skip in read_skips(cases)
        if not allowed(skip, platform, ci)
    ]
    for case in cases:
        for element in [*case.findall("failure"), *case.findall("error")]:
            message = ((element.get("message") or "").strip() or element.tag).splitlines()[0]
            failures.append(f"{_name(case)}: {element.tag}: {message}")
    if expected is not None:
        reported = _reported(cases)
        failures += _listed(sorted(expected - reported), f"missing from {results.name}")
        failures += _listed(sorted(reported - expected), f"in {results.name} but not in the tests")
    return failures


def _listed(tests: list[str], problem: str) -> list[str]:
    """One line per test, after a count when there are more than SHOWN."""
    if len(tests) <= SHOWN:
        return [f"{test}: {problem}" for test in tests]
    return [
        f"{len(tests)} tests {problem}, e.g.:",
        *(f"  {test}" for test in tests[:SHOWN]),
    ]


def hiding_names(*folders: Path) -> list[str]:
    """Code that uses a name from HIDING; strings and comments do not count.

    A test module can load any importable module as a plugin, so the code it can import
    is scanned too, not only the tests.
    """
    found = []
    for path in sorted(path for folder in folders for path in folder.rglob("*.py")):
        name = next(
            path.relative_to(folder.parent) for folder in folders if path.is_relative_to(folder)
        ).as_posix()
        try:
            with path.open("rb") as source:
                found += [
                    f"{name}:{token.start[0]}: {token.string} is not allowed by docs/testing.md"
                    for token in tokenize.tokenize(source.readline)
                    if token.type == tokenize.NAME and token.string in HIDING
                ]
        except (SyntaxError, tokenize.TokenError) as error:
            found.append(f"{name}: cannot be read: {error}")
    return found


def main(
    results: Path = RESULTS,
    watched: list[Path] = WATCHED,
    tests: Path = TESTS,
    src: Path = SRC,
    tools: Path = TOOLS,
) -> int:
    failures = stale_messages(results, watched) or hiding_names(tests, src, tools)
    if not failures:
        failures = check(results, sys.platform, in_ci(), defined_tests(tests))
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
