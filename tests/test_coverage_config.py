"""The exclusion patterns in pyproject.toml skip only the lines they are meant for."""

from pathlib import Path

import coverage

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
"""


def _excluded(tmp_path: Path) -> set[int]:
    module = tmp_path / "sample.py"
    module.write_text(SOURCE, encoding="utf-8")
    cov = coverage.Coverage(data_file=None, config_file=str(ROOT / "pyproject.toml"))
    return set(cov.analysis2(str(module))[2])


def _line(text: str) -> int:
    return SOURCE.splitlines().index(text) + 1


def test_patterns_exclude_the_intended_lines(tmp_path: Path) -> None:
    excluded = _excluded(tmp_path)
    for text in [
        "if TYPE_CHECKING:",
        "    import os",
        "@overload",
        "@typing.overload",
        "    ...",
        "    typing.assert_never(x)",
    ]:
        assert _line(text) in excluded, text


def test_patterns_keep_lines_that_only_mention_them(tmp_path: Path) -> None:
    excluded = _excluded(tmp_path)
    for text in [
        'a = "if TYPE_CHECKING:"',
        'b = "@overload"',
        'c = "assert_never("',
        "d = 1  # ...",
    ]:
        assert _line(text) not in excluded, text
