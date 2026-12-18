# Testing

The [architecture](architecture.md#tests) lists the cases that must be tested. This document
defines how to write and run tests.

## Writing tests

| Area | Rule |
|---|---|
| Layout | Put tests for `src/freelunch/<module>/` under `tests/<module>/`. |
| Packages | Give every test folder an `__init__.py`, so test files may share names across folders. |
| Imports | Import test helpers by package path, e.g. `from tests.conftest import NetworkBlockedError`. |
| Repo tooling | Keep tests for hooks and workflows in top-level `tests/` files. |
| Names | Name each test after the behavior it proves, e.g. `test_reservation_at_exact_limit_is_allowed`. |
| Scope | Each test proves one behavior. |
| Shared fixtures | Put fixtures used by several modules in `tests/conftest.py`. |
| Module fixtures | Put fixtures used by one module in `tests/<module>/conftest.py`. |
| Types | Annotate tests fully, because strict mypy checks `tests/`. |

## Isolation

| Area | Rule |
|---|---|
| Real API | Never call one, and never put a real key in tests or fixtures. |
| Network | `tests/conftest.py` blocks connections, UDP sends, and name lookups for every host except loopback. |
| Child processes | They are not guarded, so they must not open network connections. |
| Files | Each test runs in its own temporary directory, which `tests/conftest.py` makes the working directory. |
| Ledgers | Create them only under `tmp_path`, never inside the repo. |
| Clock | Inject a controlled clock, and never sleep or read the system time. |
| Model | Use the fake model from `llm` instead of mocking an HTTP client. |

## Hard cases

| Case | Method |
|---|---|
| Concurrency | Start separate processes on one ledger file together, then check the totals. |
| Crash | Raise at a chosen step through an injected fault point, then reopen the ledger as a new process would. |
| Day and month rollover | Move the controlled clock across the boundary. |
| Write failure | Inject a failing write, then check what was refused and saved. |

## Skips

| Rule | Detail |
|---|---|
| Allowed reason | Only a missing local tool or platform feature, such as gitleaks or `socket.sendmsg` on Windows |
| CI | The same test must fail in CI instead of skipping. |
| Reporting | Run pytest with `-rs` and report every skipped test. |

## Coverage

| Code | Branch coverage |
|---|---|
| `ledger`, `budget`, `admin` | 100% |
| All of `src/freelunch/` | At least 90% |

| Rule | Detail |
|---|---|
| Overall threshold | `pyproject.toml` sets it, and CI fails below it. |
| Child processes | Coverage includes code run in subprocesses and `multiprocessing` workers. |
| Module threshold | The PR that adds `ledger`, `budget`, or `admin` adds a CI check for 100% on that module. |
| Exclusions | Each `# pragma: no cover` needs a reason on the same line. |
| Money and permission code | Never exclude it from coverage. |

```bash
uv run pytest -q -rs --cov
```
