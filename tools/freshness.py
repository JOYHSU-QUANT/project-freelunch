"""Whether a test report is older than the code and configuration it describes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Files pytest or coverage read at the root in place of pyproject.toml. None may exist
# (tests/test_skips.py), so adding one makes every report stale.
ROOT_CONFIGS = (
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    "tox.ini",
    "setup.cfg",
    "conftest.py",
    ".coveragerc",
)
# What a test run reads: the code, the tests, the checks, the hooks and workflows the
# tests inspect, and their configuration.
WATCHED = [
    ROOT / "src",
    ROOT / "tests",
    ROOT / "tools",
    ROOT / ".github",
    ROOT / ".githooks",
    ROOT / ".claude" / "hooks",
    ROOT / "docs" / "architecture.md",
    ROOT / "pyproject.toml",
    ROOT / "uv.lock",
    ROOT / ".gitleaks.toml",
    *(ROOT / name for name in ROOT_CONFIGS),
]


def newer_sources(report: Path, watched: list[Path]) -> list[Path]:
    """Watched files and folders changed after the report was written.

    A folder changes when a file in it is added, deleted, or renamed, so those count too.
    Bytecode caches do not: running a check writes them after the report.
    """
    if not report.is_file():
        return []
    written = report.stat().st_mtime
    paths = [
        path
        for entry in watched
        for path in ([entry, *entry.rglob("*")] if entry.is_dir() else [entry])
        if path.exists() and "__pycache__" not in path.parts
    ]
    return sorted(path for path in paths if path.stat().st_mtime > written)


def missing_sources(report: Path, watched: list[Path]) -> list[Path]:
    """Watched paths gone since the report was written; a root config may not exist at all."""
    if not report.is_file():
        return []
    return [path for path in watched if not path.exists() and path.name not in ROOT_CONFIGS]


def stale_messages(report: Path, watched: list[Path], root: Path = ROOT) -> list[str]:
    return [
        f"{_shown(path, root)}: changed after {report.name}; run the tests again"
        for path in newer_sources(report, watched)
    ] + [
        f"{_shown(path, root)}: missing; run the tests again"
        for path in missing_sources(report, watched)
    ]


def _shown(path: Path, root: Path) -> str:
    return (path.relative_to(root) if path.is_relative_to(root) else path).as_posix()
