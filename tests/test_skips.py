"""The skip rules in docs/testing.md, which tests/conftest.py enforces."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import PLATFORM_SKIPS, disallowed_skips

ROOT = Path(__file__).resolve().parent.parent
PLATFORM = next(iter(PLATFORM_SKIPS))
MISSING_TOOL = "gitleaks is not installed"


@pytest.mark.parametrize("ci", [False, True])
def test_a_missing_platform_feature_may_skip_anywhere(ci: bool) -> None:
    assert disallowed_skips([PLATFORM], ci) == []


def test_a_missing_tool_may_skip_only_outside_ci() -> None:
    assert disallowed_skips([MISSING_TOOL], ci=False) == []
    assert disallowed_skips([MISSING_TOOL], ci=True) == [MISSING_TOOL]


@pytest.mark.parametrize("ci", [False, True])
def test_any_other_skip_is_not_allowed(ci: bool) -> None:
    assert disallowed_skips(["flaky on Tuesdays"], ci) == ["flaky on Tuesdays"]


def _run_suite(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    suite = tmp_path / "suite"
    (suite / "tests").mkdir(parents=True)
    shutil.copy(ROOT / "tests" / "conftest.py", suite / "tests" / "conftest.py")
    (suite / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (suite / "tests" / "test_sample.py").write_text(f"import pytest\n\n\n{body}", encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=suite,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_a_run_with_a_disallowed_skip_fails(tmp_path: Path) -> None:
    result = _run_suite(tmp_path, 'def test_x() -> None:\n    pytest.skip("not today")\n')
    assert result.returncode == pytest.ExitCode.TESTS_FAILED, result.stdout + result.stderr
    assert "skip not allowed by docs/testing.md: not today" in result.stderr


def test_a_run_with_an_allowed_skip_passes(tmp_path: Path) -> None:
    result = _run_suite(tmp_path, f"def test_x() -> None:\n    pytest.skip({PLATFORM!r})\n")
    assert result.returncode == pytest.ExitCode.OK, result.stdout + result.stderr


def test_an_xfail_counts_as_a_disallowed_skip(tmp_path: Path) -> None:
    result = _run_suite(
        tmp_path,
        '@pytest.mark.xfail(reason="later")\ndef test_x() -> None:\n    raise AssertionError\n',
    )
    assert result.returncode == pytest.ExitCode.TESTS_FAILED, result.stdout + result.stderr
