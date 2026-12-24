"""The pinning rules in docs/architecture.md (Dependencies and checks)."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPI = "https://pypi.org/simple"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(.*)$", re.MULTILINE)
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
UV_VERSION = re.compile(r"setup-uv@\S+.*?\n(?:\s+.*\n)*?\s+version:\s*\"([0-9.]+)\"")
GITLEAKS_VERSION = re.compile(r'GITLEAKS_VERSION:\s*"([0-9.]+)"')
UV_BUILD = re.compile(r"^uv_build>=([0-9.]+),<([0-9.]+)$")


def unpinned_actions(text: str) -> list[str]:
    """Each `uses:` that is not local and not a full commit SHA with a version comment."""
    return [
        ref
        for ref, rest in USES.findall(text)
        if not ref.startswith("./") and not (PINNED.match(ref) and re.search(r"#\s*v\d", rest))
    ]


def foreign_sources(lock: dict[str, Any]) -> list[str]:
    """Packages in uv.lock from anywhere but PyPI, apart from the project itself."""
    return [
        str(package["name"])
        for package in lock["package"]
        if package["source"] not in ({"registry": PYPI}, {"editable": "."})
    ]


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def build_backend_allows(requires: list[str], uv_version: str) -> bool:
    """Whether the `uv_build` requirement includes the uv version that CI pins."""
    bounds = [UV_BUILD.match(requirement) for requirement in requires]
    matches = [match for match in bounds if match]
    if len(matches) != 1 or len(requires) != 1:
        return False
    low, high = matches[0].groups()
    return _version(low) <= _version(uv_version) < _version(high)


def _workflow_files() -> list[Path]:
    return sorted((ROOT / ".github").rglob("*.yml"))


def test_every_action_is_pinned_to_a_commit() -> None:
    assert _workflow_files()
    for path in _workflow_files():
        assert unpinned_actions(path.read_text(encoding="utf-8")) == [], path.name


def test_every_locked_package_comes_from_pypi() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert foreign_sources(lock) == []


def test_the_build_backend_matches_the_ci_uv_version() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    uv_version = UV_VERSION.search(ci)
    assert uv_version, "ci.yml does not pin a uv version for setup-uv"
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert build_backend_allows(pyproject["build-system"]["requires"], uv_version.group(1))


def test_both_gitleaks_installs_pin_one_version() -> None:
    action = ROOT / ".github" / "actions" / "install-gitleaks" / "action.yml"
    assert len(set(GITLEAKS_VERSION.findall(action.read_text(encoding="utf-8")))) == 1


@pytest.mark.parametrize(
    "line",
    [
        "      - uses: actions/checkout@v4",
        "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262",
        "      - uses: actions/checkout@11d5960a # v4.4.0",
        "        uses: owner/repo/path@main # v1",
    ],
)
def test_an_unpinned_action_is_reported(line: str) -> None:
    assert unpinned_actions(line + "\n") != []


@pytest.mark.parametrize(
    "line",
    [
        "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0",
        "      - uses: ./.github/actions/install-gitleaks",
    ],
)
def test_a_pinned_or_local_action_passes(line: str) -> None:
    assert unpinned_actions(line + "\n") == []


def test_a_package_from_another_index_is_reported() -> None:
    lock = {
        "package": [
            {"name": "ok", "source": {"registry": PYPI}},
            {"name": "self", "source": {"editable": "."}},
            {"name": "bad", "source": {"registry": "https://example.invalid/simple"}},
            {"name": "git", "source": {"git": "https://example.invalid/repo"}},
        ]
    }
    assert foreign_sources(lock) == ["bad", "git"]


@pytest.mark.parametrize(
    ("requires", "uv_version", "allowed"),
    [
        (["uv_build>=0.11.18,<0.12"], "0.11.18", True),
        (["uv_build>=0.11.18,<0.12"], "0.12.0", False),
        (["uv_build>=0.11.18,<0.12"], "0.11.17", False),
        (["uv_build"], "0.11.18", False),
        (["hatchling"], "0.11.18", False),
        (["uv_build>=0.11.18,<0.12", "hatchling"], "0.11.18", False),
    ],
)
def test_the_build_backend_check(requires: list[str], uv_version: str, allowed: bool) -> None:
    assert build_backend_allows(requires, uv_version) is allowed
