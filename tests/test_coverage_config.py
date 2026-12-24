"""The exclusion patterns in pyproject.toml skip only the lines they are meant for."""

from pathlib import Path

import coverage
import pytest

ROOT = Path(__file__).resolve().parent.parent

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
