"""Fail on any skip docs/testing.md does not allow, reading pytest's junit XML report.

It runs after pytest, in its own process, so no test can change what it checks.
Run it from the repo root as `python -m tools.check_skips` after
`pytest --junitxml=.pytest-results.xml`.
"""

import os
import sys
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

from tools.freshness import WATCHED, stale_messages

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / ".pytest-results.xml"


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


def read_skips(results: Path) -> list[Skip]:
    """Every skipped test, expected failure, and skipped module in the report."""
    skips = []
    for case in ElementTree.parse(results).iter("testcase"):
        test = ".".join(part for part in (case.get("classname"), case.get("name")) if part)
        for element in case.findall("skipped"):
            message = element.get("message") or ""
            kind = {"pytest.skip": "skip", "pytest.xfail": "xfail"}.get(
                element.get("type") or "", "collection"
            )
            reason = message if kind != "collection" else (element.text or message).strip()
            skips.append(Skip(test, kind, reason))
    return skips


def check(results: Path, platform: str, ci: bool) -> list[str]:
    if not results.is_file():
        return [f"{results.name} is missing; run pytest with --junitxml={results.name}"]
    try:
        skips = read_skips(results)
    except ElementTree.ParseError as error:
        return [f"{results.name} cannot be read: {error}"]
    return [
        f"{skip.test}: {skip.kind} not allowed by docs/testing.md: {skip.reason}"
        for skip in skips
        if not allowed(skip, platform, ci)
    ]


def main(results: Path = RESULTS, watched: list[Path] = WATCHED) -> int:
    failures = stale_messages(results, watched) or check(results, sys.platform, in_ci())
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
