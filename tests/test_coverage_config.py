"""The coverage settings exclude only the lines they are meant for and measure child processes."""

from pathlib import Path

import coverage
import pytest

from tests.conftest import run_inner_pytest

ROOT = Path(__file__).resolve().parent.parent

WORKER_MODULE = """\
def only_in_the_worker() -> None:
    total = 1
    total += 1
    assert total == 2
"""

WORKER_TEST = """\
from freelunch.sample import only_in_the_worker
from tests.worker import exit_code, start_worker


def test_worker() -> None:
    assert exit_code(start_worker(only_in_the_worker)) == 0
"""

SOURCE = """\
from typing import TYPE_CHECKING, overload
import typing

if TYPE_CHECKING:
    import os


@overload
def f(x: int) -> int: ...
@typing.overload
def f(x: str) -> str: ...
def f(x):
    return x


def g() -> None:
    ...


def h(x: int) -> None:
    typing.assert_never(x)


a = "if TYPE_CHECKING:"
b = "@overload"
c = "assert_never("
d = 1  # ...


@overloaded
def k() -> None:
    assert_never_x(1)


x=1


@typing_overload
def m() -> None:
    typingXassert_never(1)
"""


def test_code_run_only_in_a_spawned_worker_is_covered(tmp_path: Path) -> None:
    # In a separate project, so the result does not depend on whether this run measures coverage.
    package = tmp_path / "src" / "freelunch"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "sample.py").write_text(WORKER_MODULE, encoding="utf-8")
    run = run_inner_pytest(tmp_path, WORKER_TEST, "--cov", "--cov-fail-under=100")
    # Only the worker calls the sample function, so without its data coverage is below 100%.
    assert run.returncode == 0, run.stdout + run.stderr


def _excluded(tmp_path: Path) -> set[int]:
    module = tmp_path / "sample.py"
    module.write_text(SOURCE, encoding="utf-8")
    cov = coverage.Coverage(data_file=None, config_file=str(ROOT / "pyproject.toml"))
    return set(cov.analysis2(str(module))[2])


def _line(text: str) -> int:
    return SOURCE.splitlines().index(text) + 1


@pytest.mark.parametrize(
    "text",
    [
        "if TYPE_CHECKING:",
        "    import os",
        "@overload",
        "@typing.overload",
        "    ...",
        "    typing.assert_never(x)",
    ],
)
def test_a_pattern_excludes_its_line(tmp_path: Path, text: str) -> None:
    assert _line(text) in _excluded(tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        'a = "if TYPE_CHECKING:"',
        'b = "@overload"',
        'c = "assert_never("',
        "d = 1  # ...",
        "@overloaded",
        "    assert_never_x(1)",
        "x=1",
        "@typing_overload",
        "    typingXassert_never(1)",
    ],
)
def test_a_line_that_only_resembles_a_pattern_is_kept(tmp_path: Path, text: str) -> None:
    assert _line(text) not in _excluded(tmp_path)
