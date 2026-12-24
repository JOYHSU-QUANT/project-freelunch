"""The skip rules in docs/testing.md, which tools/check_skips.py enforces after a run."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.check_skips import Skip, allowed, check, in_ci, main

PLATFORM = "Windows has no socket.sendmsg"
MISSING_TOOL = "gitleaks is not installed"


@pytest.mark.parametrize(("platform", "expected"), [("win32", True), ("linux", False)])
def test_the_platform_reason_counts_only_on_that_platform(platform: str, expected: bool) -> None:
    assert allowed(Skip("t", "skip", PLATFORM), platform, ci=True) is expected


@pytest.mark.parametrize(("ci", "expected"), [(False, True), (True, False)])
def test_the_missing_tool_reason_counts_only_outside_ci(ci: bool, expected: bool) -> None:
    assert allowed(Skip("t", "skip", MISSING_TOOL), "linux", ci) is expected


@pytest.mark.parametrize(
    "skip",
    [
        Skip("t", "skip", "flaky on Tuesdays"),
        Skip("t", "xfail", PLATFORM),
        Skip("t", "collection", PLATFORM),
    ],
)
def test_other_skips_are_not_allowed(skip: Skip) -> None:
    assert not allowed(skip, "win32", ci=False)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("true", True),
        ("1", True),
        ("yes", True),
        (" True ", True),
        ("", False),
        ("false", False),
        ("0", False),
    ],
)
def test_ci_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.setenv("CI", value)
    assert in_ci() is expected


def test_ci_is_off_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    assert in_ci() is False


def _report(tmp_path: Path, files: dict[str, str]) -> Path:
    """Run pytest on generated test files and return its junit report."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "pytest.ini").write_text("[pytest]\nxfail_strict = true\n", encoding="utf-8")
    for name, body in files.items():
        (suite / name).write_text(f"import pytest\n\n{body}", encoding="utf-8")
    results = tmp_path / "results.xml"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("COV")}
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={results}"],
        cwd=suite,
        capture_output=True,
        env=environment,
        timeout=120,
        check=False,
    )
    return results


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('pytest.skip("not today", allow_module_level=True)\n', "collection not allowed"),
        ('pytest.importorskip("no_such_module_here")\n', "collection not allowed"),
        (
            '@pytest.mark.skipif(True, reason="not today")\ndef test_x() -> None:\n    pass\n',
            "test_x: skip not allowed by docs/testing.md: not today",
        ),
        (
            'def test_x() -> None:\n    pytest.skip("not today")\n',
            "test_x: skip not allowed by docs/testing.md: not today",
        ),
        (
            '@pytest.mark.xfail(reason="later")\ndef test_x() -> None:\n    raise AssertionError\n',
            "test_x: xfail not allowed by docs/testing.md: later",
        ),
    ],
)
def test_each_kind_of_skip_in_a_real_run_is_reported(
    tmp_path: Path, body: str, expected: str
) -> None:
    failures = check(_report(tmp_path, {"test_sample.py": body}), "linux", ci=True)
    assert len(failures) == 1
    assert expected in failures[0]


def test_an_allowed_skip_in_a_real_run_passes(tmp_path: Path) -> None:
    body = (
        f"def test_x() -> None:\n    pytest.skip({PLATFORM!r})\n\n\n"
        "def test_y() -> None:\n    pass\n"
    )
    assert check(_report(tmp_path, {"test_sample.py": body}), "win32", ci=True) == []


def test_a_missing_report_fails(tmp_path: Path) -> None:
    assert check(tmp_path / "results.xml", "linux", ci=True) == [
        "results.xml is missing; run pytest with --junitxml=results.xml"
    ]


def test_an_unreadable_report_fails(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text("<testsuites", encoding="utf-8")
    assert check(results, "linux", ci=True)[0].startswith("results.xml cannot be read")


def test_main_rejects_a_report_older_than_the_code(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text("<testsuites/>", encoding="utf-8")
    source = tmp_path / "code.py"
    source.write_text("", encoding="utf-8")
    written = results.stat().st_mtime
    os.utime(source, (written + 10, written + 10))
    assert main(results, [tmp_path]) == 1


def test_main_passes_a_fresh_clean_report(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text("<testsuites/>", encoding="utf-8")
    assert main(results, [tmp_path]) == 0
