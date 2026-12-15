#!/usr/bin/env python
"""PreToolUse hook: block `git commit` unless /commit-ready ran first.

/commit-ready writes ``commit-ready.token`` in the git dir right before it
commits. The token is valid for a short window, so a commit that fails on the
first attempt can be retried; after that, commits are blocked again.

``--no-verify`` is always blocked, because it would skip the secret scan.

This guards Claude's tool calls against skipping a step by accident. It is not
a security boundary, and commits made in a person's own terminal do not pass
through it.
"""

import json
import os
import re
import subprocess
import sys
import time

TOKEN_NAME = "commit-ready.token"
TOKEN_TTL_SECONDS = 600

# One shell word, quotes included, so `-C "path with spaces"` is one value.
_WORD = r"""(?:"[^"]*"|'[^']*'|[^\s"'])+"""

# `git commit` with any global options in between: `git -C . commit`, ...
# `commit(?![\w-])` leaves `git commit-tree` and `git commit-graph` alone.
COMMIT_RE = re.compile(
    rf"\bgit(?:\.exe)?(?:\s+-{_WORD}(?:\s+(?!-){_WORD})?)*\s+commit(?![\w-])"
)

# Only as the first argument. Searching the whole command would let a message
# such as "add long-horizon plan" through, because it contains "-h".
BENIGN_RE = re.compile(r"\s+(?:--dry-run|--help|-h)(?=[\s;&|)]|$)")


# `--no-verify`, the abbreviations git accepts, and `-n` alone or after other
# flags that take no value (`-an`, but not `-mn`, whose message is "n").
NO_VERIFY_RE = re.compile(r"\s(?:--no-v[a-z]*|-[aeiopqsvz]*n[A-Za-z]*)(?=\s|$)")


def skips_verification(command: str) -> bool:
    """Whether a `git commit` in ``command`` is told to skip the pre-commit hook."""
    for match in COMMIT_RE.finditer(command):
        arguments = command[match.end() :].replace("\\\n", " ")
        # Quoted text is a message or a path, not a flag.
        arguments = re.sub(r"\"[^\"]*\"|'[^']*'", "_", arguments)
        arguments = re.split(r"[;&|\n]", arguments, maxsplit=1)[0]
        if NO_VERIFY_RE.search(arguments):
            return True
    return False


def token_path(cwd: str) -> str | None:
    """The token's path for this checkout; a linked worktree has its own."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--absolute-git-dir"],
            capture_output=True,
            text=True,
            timeout=5,
            cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    git_dir = result.stdout.strip()
    if result.returncode != 0 or not git_dir:
        return None
    return os.path.join(git_dir, TOKEN_NAME)


def is_commit(command: str) -> bool:
    """Whether ``command`` holds at least one real `git commit`."""
    return any(
        not BENIGN_RE.match(command, match.end()) for match in COMMIT_RE.finditer(command)
    )


def token_is_fresh(path: str | None) -> bool:
    if path is None:
        return False
    try:
        return time.time() - os.path.getmtime(path) <= TOKEN_TTL_SECONDS
    except OSError:
        return False


def main() -> int:
    try:
        data = json.load(sys.stdin)
        command = data["tool_input"]["command"]
    except (ValueError, KeyError, TypeError):
        return 0  # not a shell call this hook understands

    if not isinstance(command, str) or not is_commit(command):
        return 0

    if skips_verification(command):
        print(
            "Blocked: --no-verify would skip the secret scan. "
            "Fix what the pre-commit hook reported instead.",
            file=sys.stderr,
        )
        return 2

    if token_is_fresh(token_path(data.get("cwd") or os.getcwd())):
        return 0

    print(
        "Direct git commit blocked.\n"
        "Run the /commit-ready workflow first; it commits at its final step.",
        file=sys.stderr,
    )
    return 2  # blocks the tool call and shows stderr to Claude


if __name__ == "__main__":
    sys.exit(main())
