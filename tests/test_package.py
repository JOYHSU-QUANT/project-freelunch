"""The package imports, which also lets coverage find it before any module exists."""

import freelunch


def test_package_imports() -> None:
    assert freelunch.__doc__
