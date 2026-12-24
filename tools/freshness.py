"""Whether a test report is older than the code and configuration it describes."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What a test run depends on: the code, the tests, the checks, and their configuration.
WATCHED = [ROOT / "src", ROOT / "tests", ROOT / "tools", ROOT / "pyproject.toml"]


def newer_sources(report: Path, watched: list[Path]) -> list[Path]:
    """Python files and listed files changed after the report was written."""
    if not report.is_file():
        return []
    written = report.stat().st_mtime
    files = [
        path
        for entry in watched
        for path in (entry.rglob("*.py") if entry.is_dir() else [entry])
        if path.is_file()
    ]
    return sorted(path for path in files if path.stat().st_mtime > written)


def stale_messages(report: Path, watched: list[Path], root: Path = ROOT) -> list[str]:
    return [
        f"{_shown(path, root)}: changed after {report.name}; run the tests again"
        for path in newer_sources(report, watched)
    ]


def _shown(path: Path, root: Path) -> str:
    return (path.relative_to(root) if path.is_relative_to(root) else path).as_posix()
