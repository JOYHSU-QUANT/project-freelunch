"""The two gates in front of a commit: the Claude Code hook and git's pre-commit."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from tools.check_skips import in_ci

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / ".claude" / "hooks" / "require_commit_ready.py"
NOREPLY = "1+tester@users.noreply.github.com"


def _run(args: list[str], cwd: Path, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
        **kwargs,
    )


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # An identity in the environment would override the one a test configures.
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.delenv(f"GIT_{role}_EMAIL", raising=False)
    _run(["git", "init", "-q"], tmp_path)
    _run(["git", "config", "user.name", "tester"], tmp_path)
    return tmp_path


def _hook(command: str, repo: Path) -> int:
    payload = json.dumps({"tool_input": {"command": command}, "cwd": str(repo)})
    return _run([sys.executable, str(HOOK)], repo, input=payload).returncode


@pytest.mark.parametrize(
    "command",
    [
        "git commit",
        'git commit -m "add long-horizon plan"',
        'git commit -m "document --dry-run"',
        "git commit --dry-run && git commit -m x",
        'git -C "C:/a b/c" commit -m x',
        'git -c user.name="A B" commit -m x',
        "cd x && git commit -am x",
    ],
)
def test_commit_without_token_is_blocked(repo: Path, command: str) -> None:
    assert _hook(command, repo) == 2


@pytest.mark.parametrize(
    "command",
    ["git commit --dry-run", "git commit --help", "git commit-tree abc", "git status"],
)
def test_other_commands_pass(repo: Path, command: str) -> None:
    assert _hook(command, repo) == 0


def test_token_allows_a_commit_until_it_expires(repo: Path) -> None:
    token = repo / ".git" / "commit-ready.token"
    token.touch()
    assert _hook("git commit -m x", repo) == 0
    expired = time.time() - 601
    os.utime(token, (expired, expired))
    assert _hook("git commit -m x", repo) == 2


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git commit --no-verify -m x", 2),
        ("git commit --no-ver -m x", 2),
        ("git commit -n -m x", 2),
        ("git commit -anm x", 2),
        ('git commit -m "x" -n', 2),
        ("git commit -m x && git commit -n -m y", 2),
        ('git commit -m "explain --no-verify and -n"', 0),
        ("git commit -m x && head -n 1 a.txt", 0),
    ],
)
def test_skipping_the_scan_is_blocked_even_with_a_token(
    repo: Path, command: str, expected: int
) -> None:
    (repo / ".git" / "commit-ready.token").touch()
    assert _hook(command, repo) == expected


def _commit(
    repo: Path, name: str, text: str, email: str = NOREPLY, hooks: Path = ROOT / ".githooks"
) -> tuple[int, str]:
    shutil.copy(ROOT / ".gitleaks.toml", repo)
    _run(["git", "config", "core.hooksPath", hooks.as_posix()], repo)
    _run(["git", "config", "user.email", email], repo)
    (repo / name).write_text(text, encoding="utf-8")
    _run(["git", "add", "-f", name], repo)
    result = _run(["git", "commit", "-m", "x"], repo)
    return result.returncode, result.stdout + result.stderr


# In CI a missing gitleaks must fail these tests, not skip them.
needs_gitleaks = pytest.mark.skipif(
    shutil.which("gitleaks") is None and not in_ci(),
    reason="gitleaks is not installed",
)


def test_pre_commit_blocks_a_public_email(repo: Path) -> None:
    code, output = _commit(repo, "a.txt", "hi", email="tester@example.com")
    assert code != 0
    assert "noreply" in output


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.local",
        "settings.local.json",
        "server.pem",
        "設定/.env",
        "ledger.db",
        "ledger.db-wal",
        "data/ledger.sqlite3",
        "ledger.sqlite-journal",
        "LEDGER.DB",
        "ledger.db-backup",
        "ledger.db.bak",
        "ledger.db~",
        "ledger.sqlite3.bak",
    ],
)
def test_pre_commit_blocks_files_by_name(repo: Path, name: str) -> None:
    (repo / name).parent.mkdir(exist_ok=True)
    code, output = _commit(repo, name, "x")
    assert code != 0
    assert "must not be committed" in output


@needs_gitleaks
@pytest.mark.parametrize("name", ["a.txt", ".env.example", "database.md"])
def test_pre_commit_lets_clean_files_through(repo: Path, name: str) -> None:
    code, output = _commit(repo, name, "hi")
    assert code == 0, output


@needs_gitleaks
def test_pre_commit_blocks_a_key_without_printing_it(repo: Path) -> None:
    key = "sk-or-v1-" + secrets.token_hex(32)
    code, output = _commit(repo, "a.txt", f"KEY={key}")
    assert code != 0
    assert "openrouter-api-key" in output
    assert key not in output


PINNED = re.search(
    r'GITLEAKS_VERSION:\s*"([0-9.]+)"',
    (ROOT / ".github" / "actions" / "install-gitleaks" / "action.yml").read_text(encoding="utf-8"),
)


def _fake_gitleaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    """Put a gitleaks first on PATH that reports `version` and finds nothing."""
    fake = tmp_path / "bin"
    fake.mkdir()
    # Git runs the hook with its own sh, which finds a script by its shebang on every platform.
    script = f'#!/bin/sh\nif [ "$1" = version ]; then echo {version}; fi\nexit 0\n'
    (fake / "gitleaks").write_text(script, encoding="utf-8", newline="\n")
    (fake / "gitleaks").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")


def _hooks_without_pin(tmp_path: Path, action: str | None) -> Path:
    """A copy of the hooks folder next to an action.yml with `action` as its text, or none."""
    copy = tmp_path / "copy"
    shutil.copytree(ROOT / ".githooks", copy / ".githooks")
    if action is not None:
        folder = copy / ".github" / "actions" / "install-gitleaks"
        folder.mkdir(parents=True)
        (folder / "action.yml").write_bytes(action.encode())
    return copy / ".githooks"


def test_the_pinned_gitleaks_version_is_found() -> None:
    assert PINNED


@pytest.mark.parametrize("prefix", ["", "v"])
def test_pre_commit_accepts_the_pinned_gitleaks_version(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prefix: str
) -> None:
    assert PINNED
    _fake_gitleaks(tmp_path, monkeypatch, prefix + PINNED.group(1))
    code, output = _commit(repo, "a.txt", "hi")
    assert code == 0, output


def test_pre_commit_blocks_a_gitleaks_version_other_than_the_pinned_one(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gitleaks(tmp_path, monkeypatch, "0.0.1")
    code, output = _commit(repo, "a.txt", "hi")
    assert code != 0
    assert "gitleaks 0.0.1 does not match the pinned" in output


@pytest.mark.parametrize("action", [None, "runs:\n  using: composite\n"])
def test_pre_commit_blocks_when_no_pinned_version_is_found(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str | None
) -> None:
    _fake_gitleaks(tmp_path, monkeypatch, "")
    hooks = _hooks_without_pin(tmp_path, action)
    code, output = _commit(repo, "a.txt", "hi", hooks=hooks)
    assert code != 0
    assert "does not match the pinned unknown" in output


def test_pre_commit_reads_a_pin_from_a_crlf_action_file(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_gitleaks(tmp_path, monkeypatch, "1.2.3")
    hooks = _hooks_without_pin(tmp_path, 'env:\r\n  GITLEAKS_VERSION: "1.2.3"\r\n')
    code, output = _commit(repo, "a.txt", "hi", hooks=hooks)
    assert code == 0, output
