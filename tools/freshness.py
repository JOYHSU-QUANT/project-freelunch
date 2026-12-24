"""Whether a test report is older than the code and configuration it describes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
]


def newer_sources(report: Path, watched: list[Path]) -> list[Path]:
    """Files under a watched folder, or listed, changed after the report was written.

    Bytecode caches do not count: running a check writes them after the report.
    """
    if not report.is_file():
        return []
    written = report.stat().st_mtime
    files = [
        path
        for entry in watched
        for path in (entry.rglob("*") if entry.is_dir() else [entry])
        if path.is_file() and "__pycache__" not in path.parts
    ]
    return sorted(path for path in files if path.stat().st_mtime > written)


def stale_messages(report: Path, watched: list[Path], root: Path = ROOT) -> list[str]:
    return [
        f"{_shown(path, root)}: changed after {report.name}; run the tests again"
        for path in newer_sources(report, watched)
    ]


def _shown(path: Path, root: Path) -> str:
    return (path.relative_to(root) if path.is_relative_to(root) else path).as_posix()
