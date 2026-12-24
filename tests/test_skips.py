"""The skip rules in docs/testing.md, which tools/check_skips.py enforces after a run."""

import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

from tools.check_skips import (
    HIDING,
    Skip,
    allowed,
    check,
    defined_tests,
    hiding_names,
    in_ci,
    main,
)
from tools.freshness import ROOT_CONFIGS

ROOT = Path(__file__).resolve().parent.parent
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
        (" FALSE ", False),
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
        (
            'pytest.skip("not today", allow_module_level=True)\n',
            ("test_sample: collection not allowed", "'Skipped: not today')"),
        ),
        (
            'pytest.importorskip("no_such_module_here")\n',
            (
                "test_sample: collection not allowed",
                "Skipped: could not import 'no_such_module_here'",
            ),
        ),
        (
            '@pytest.mark.skipif(True, reason="not today")\ndef test_x() -> None:\n    pass\n',
            ("test_x: skip not allowed by docs/testing.md: not today",),
        ),
        (
            'def test_x() -> None:\n    pytest.skip("not today")\n',
            ("test_x: skip not allowed by docs/testing.md: not today",),
        ),
        (
            '@pytest.mark.xfail(reason="later")\ndef test_x() -> None:\n    raise AssertionError\n',
            ("test_x: xfail not allowed by docs/testing.md: later",),
        ),
    ],
)
def test_each_kind_of_skip_in_a_real_run_is_reported(
    tmp_path: Path, body: str, expected: tuple[str, ...]
) -> None:
    failures = check(_report(tmp_path, {"test_sample.py": body}), "linux", ci=True)
    assert len(failures) == 1
    assert all(part in failures[0] for part in expected), failures[0]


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


def test_a_report_without_tests_fails(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text("<testsuites><testsuite tests='0'/></testsuites>", encoding="utf-8")
    assert check(results, "linux", ci=True) == ["results.xml holds no tests"]


def _passing(tmp_path: Path, skipped: str = "", name: str = "test_x") -> Path:
    results = tmp_path / "results.xml"
    results.write_text(
        "<testsuites><testsuite>"
        f"<testcase classname='tests.test_a' name='{name}'>{skipped}</testcase>"
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    return results


AHEAD = time.time() + 1000


def _main(tmp_path: Path, results: Path, source: str = "def test_x():\n    pass\n") -> int:
    tests = tmp_path / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_a.py").write_text(source, encoding="utf-8")
    # Dated after the setup, as a real report is written after the code it tests.
    os.utime(results, (AHEAD, AHEAD))
    return main(results, [tests], tests, tmp_path / "src", tmp_path / "tools")


def test_main_rejects_a_report_older_than_the_code(tmp_path: Path) -> None:
    results = _passing(tmp_path)
    (tmp_path / "tests").mkdir()
    source = tmp_path / "tests" / "test_code.py"
    source.write_text("", encoding="utf-8")
    os.utime(source, (AHEAD + 10, AHEAD + 10))
    assert _main(tmp_path, results) == 1


def test_main_rejects_a_test_missing_from_the_report(tmp_path: Path) -> None:
    source = "def test_x():\n    pass\n\n\ndef test_hidden():\n    pass\n"
    assert _main(tmp_path, _passing(tmp_path), source) == 1


def test_main_rejects_a_report_naming_a_test_no_longer_in_the_code(tmp_path: Path) -> None:
    assert _main(tmp_path, _passing(tmp_path, name="test_gone")) == 1


def test_main_accepts_parameters_in_reported_names(tmp_path: Path) -> None:
    assert _main(tmp_path, _passing(tmp_path, name="test_x[a-1]")) == 0


def test_main_passes_a_fresh_clean_report(tmp_path: Path) -> None:
    assert _main(tmp_path, _passing(tmp_path)) == 0


def _skipped(reason: str) -> str:
    return f"<skipped type='pytest.skip' message='{reason}'/>"


@pytest.mark.parametrize(("platform", "expected"), [("win32", 0), ("linux", 1)])
def test_main_judges_a_platform_skip_by_the_running_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, expected: int
) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    assert _main(tmp_path, _passing(tmp_path, _skipped(PLATFORM))) == expected


@pytest.mark.parametrize(("ci", "expected"), [("", 0), ("true", 1)])
def test_main_judges_a_missing_tool_by_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ci: str, expected: int
) -> None:
    monkeypatch.setenv("CI", ci)
    assert _main(tmp_path, _passing(tmp_path, _skipped(MISSING_TOOL))) == expected


def test_main_rejects_a_test_that_uses_a_hiding_name(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text("collect_ignore = []\n", encoding="utf-8")
    assert _main(tmp_path, _passing(tmp_path)) == 1


def test_the_hiding_names_are_those_docs_testing_lists() -> None:
    assert HIDING == {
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


@pytest.mark.parametrize("name", sorted(HIDING))
def test_each_hiding_name_in_code_is_reported(tmp_path: Path, name: str) -> None:
    (tmp_path / "tests" / "deep").mkdir(parents=True)
    (tmp_path / "tests" / "deep" / "test_a.py").write_text(f"x = 1\n{name} = 2\n", encoding="utf-8")
    assert hiding_names(tmp_path / "tests") == [
        f"tests/deep/test_a.py:2: {name} is not allowed by docs/testing.md"
    ]


def test_a_hiding_name_in_a_string_or_comment_passes(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text(
        'x = "pytest.mark.xfail"  # xfail\n', encoding="utf-8"
    )
    assert hiding_names(tmp_path / "tests") == []


def test_an_unreadable_test_file_is_reported(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("x = (\n", encoding="utf-8")
    failures = hiding_names(tmp_path / "tests")
    assert len(failures) == 1
    assert failures[0].startswith("tests/test_a.py: cannot be read")


def test_the_report_is_compared_with_the_defined_tests(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text(
        "<testsuites><testsuite>"
        "<testcase classname='tests.test_a' name='test_x[1]'/>"
        "<testcase classname='tests.test_a' name='test_x[2]'/>"
        "<testcase classname='tests.test_a' name='test_old'/>"
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    expected = {"tests.test_a.test_x", "tests.test_a.test_new", "tests.test_a.test_newer"}
    assert check(results, "linux", ci=True, expected=expected) == [
        "tests.test_a.test_new: missing from results.xml",
        "tests.test_a.test_newer: missing from results.xml",
        "tests.test_a.test_old: in results.xml but not in the tests",
    ]


@pytest.mark.parametrize(
    ("element", "expected"),
    [
        ("<failure message='assert 1 == 2&#10;more'/>", "failure: assert 1 == 2"),
        ("<error message='fixture broke'/>", "error: fixture broke"),
        ("<failure/>", "failure: failure"),
        ("<failure message='&#10;  '/>", "failure: failure"),
        ("<failure message='&#10;why'/>", "failure: why"),
    ],
)
def test_a_failed_test_in_the_report_fails(tmp_path: Path, element: str, expected: str) -> None:
    assert check(_passing(tmp_path, element), "linux", ci=True) == [
        f"tests.test_a.test_x: {expected}"
    ]


def test_a_long_list_of_missing_tests_starts_with_a_count(tmp_path: Path) -> None:
    expected = {f"tests.test_a.test_{n:02}" for n in range(12)} | {"tests.test_a.test_x"}
    failures = check(_passing(tmp_path), "linux", ci=True, expected=expected)
    assert failures[0] == "12 tests missing from results.xml, e.g.:"
    assert failures[1:] == [f"  tests.test_a.test_{n:02}" for n in range(10)]


def test_defined_tests_are_named_as_junit_names_them(tmp_path: Path) -> None:
    (tmp_path / "tests" / "deep").mkdir(parents=True)
    (tmp_path / "tests" / "deep" / "test_a.py").write_text(
        "def test_x():\n    pass\n\n\nasync def test_y():\n    pass\n\n\n"
        "def helper():\n    pass\n\n\n"
        "class TestGroup:\n    def test_z(self):\n        pass\n\n    def setup(self):\n"
        "        pass\n\n\nclass Helper:\n    def test_no(self):\n        pass\n\n\n"
        "class Thing:\n    def test_no(self):\n        pass\n\n\n"
        "def tes_x():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "b_test.py").write_text("def test_b():\n    pass\n", encoding="utf-8")
    (tmp_path / "tests" / "conftest.py").write_text("def test_c():\n    pass\n", encoding="utf-8")
    assert defined_tests(tmp_path / "tests") == {
        "tests.deep.test_a.test_x",
        "tests.deep.test_a.test_y",
        "tests.deep.test_a.TestGroup.test_z",
        "tests.b_test.test_b",
    }


def test_a_real_run_matches_its_defined_tests(tmp_path: Path) -> None:
    body = "@pytest.mark.parametrize('n', [1, 2])\ndef test_x(n: int) -> None:\n    pass\n"
    results = _report(tmp_path, {"test_sample.py": body})
    assert check(results, "linux", ci=True, expected={"test_sample.test_x"}) == []


def test_pytest_is_configured_to_run_every_test() -> None:
    """Options that select or ignore tests would drop them from the report unseen."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    options = pyproject["tool"]["pytest"]["ini_options"]
    assert set(options) == {"testpaths", "pythonpath", "addopts", "xfail_strict"}
    assert options["testpaths"] == ["tests"]
    assert options["pythonpath"] == ["src"]
    assert options["addopts"].split() == ["--strict-markers"]
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    lines = [line for line in workflow.splitlines() if " pytest " in line]
    runs = [line.split(" pytest ", 1)[1].split() for line in lines]
    assert runs == [["-q", "-rs", "--cov", "--junitxml=.pytest-results.xml"]]
    # pytest and coverage read these in place of pyproject.toml.
    assert [name for name in ROOT_CONFIGS if (ROOT / name).exists()] == []
    # The root is importable from the tests, and the hiding-name scan does not read it.
    assert [path.name for pattern in ("*.py", "*.pyw") for path in ROOT.glob(pattern)] == []
    workflows = [path.read_text(encoding="utf-8") for path in (ROOT / ".github").rglob("*.y*ml")]
    assert [line for text in workflows for line in overriding_lines(text)] == []


# Variables that add pytest or coverage options, and a CI value that would allow CI skips.
OVERRIDES = re.compile(r"PYTEST_|COVERAGE_|^\s*CI\s*:", re.MULTILINE)


def overriding_lines(workflow: str) -> list[str]:
    return [line for line in workflow.splitlines() if OVERRIDES.search(line)]


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("        env:\n          PYTEST_ADDOPTS: -k fast", True),
        ("          COVERAGE_RCFILE: other.cfg", True),
        ("          CI: false", True),
        ("        run: uv run --no-sync pytest -q", False),
        ("          CIRCLE: 1", False),
    ],
)
def test_a_workflow_overriding_test_options_is_found(line: str, found: bool) -> None:
    assert bool(overriding_lines(line)) is found


def test_an_empty_expected_set_still_compares(tmp_path: Path) -> None:
    assert check(_passing(tmp_path), "linux", ci=True, expected=set()) == [
        "tests.test_a.test_x: in results.xml but not in the tests"
    ]


def test_exactly_ten_missing_tests_are_listed_without_a_count(tmp_path: Path) -> None:
    expected = {f"tests.test_a.test_{n:02}" for n in range(10)} | {"tests.test_a.test_x"}
    failures = check(_passing(tmp_path), "linux", ci=True, expected=expected)
    assert failures == [f"tests.test_a.test_{n:02}: missing from results.xml" for n in range(10)]


def test_extra_tests_are_listed_in_order(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text(
        "<testsuites><testsuite>"
        "<testcase classname='tests.test_a' name='test_z'/>"
        "<testcase classname='tests.test_a' name='test_b'/>"
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert check(results, "linux", ci=True, expected=set()) == [
        "tests.test_a.test_b: in results.xml but not in the tests",
        "tests.test_a.test_z: in results.xml but not in the tests",
    ]


def test_a_case_without_a_classname_is_named_by_its_name(tmp_path: Path) -> None:
    results = tmp_path / "results.xml"
    results.write_text(
        "<testsuites><testsuite><testcase name='tests.test_a'>"
        "<error message='collection failed'/></testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    assert check(results, "linux", ci=True) == ["tests.test_a: error: collection failed"]


def test_hiding_names_are_found_in_the_code_tests_can_import(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "freelunch").mkdir(parents=True)
    (tmp_path / "tests" / "test_a.py").write_text("pytest_plugins = ['x']\n", encoding="utf-8")
    (tmp_path / "src" / "freelunch" / "helper.py").write_text(
        "def pytest_runtest_logreport(report):\n    pass\n", encoding="utf-8"
    )
    assert hiding_names(tmp_path / "tests", tmp_path / "src") == [
        "src/freelunch/helper.py:1: pytest_runtest_logreport is not allowed by docs/testing.md",
        "tests/test_a.py:1: pytest_plugins is not allowed by docs/testing.md",
    ]


def test_a_plugin_that_rewrites_results_is_caught_in_a_real_run(tmp_path: Path) -> None:
    """The bypass from review: a test module registers a plugin that turns a failure into a pass."""
    body = (
        "class _Rewrite:\n"
        "    @pytest.hookimpl(tryfirst=True)\n"
        "    def pytest_runtest_logreport(self, report):\n"
        "        report.outcome = 'passed'\n\n\n"
        "@pytest.fixture(autouse=True, scope='session')\n"
        "def _install(request):\n"
        "    request.config.pluginmanager.register(_Rewrite())\n\n\n"
        "def test_broken() -> None:\n"
        "    assert 1 == 2\n"
    )
    results = _report(tmp_path, {"test_sample.py": body})
    # The report alone is fooled: the failing test shows as a pass.
    assert check(results, "linux", ci=True) == []
    names = {line.split(": ")[1].split()[0] for line in hiding_names(tmp_path / "suite")}
    assert names == {"hookimpl", "pytest_runtest_logreport", "pluginmanager"}


@pytest.mark.parametrize("folder", ["src", "tools"])
def test_main_rejects_a_hiding_name_in_importable_code(tmp_path: Path, folder: str) -> None:
    (tmp_path / folder).mkdir()
    (tmp_path / folder / "helper.py").write_text(
        "def pytest_pyfunc_call(pyfuncitem):\n    return True\n", encoding="utf-8"
    )
    assert _main(tmp_path, _passing(tmp_path)) == 1
