# Testing

The [architecture](architecture.md#tests) lists the cases that must be tested. This document
defines how to write and run tests.

## Writing tests

| Area | Rule |
|---|---|
| Layout | Put tests for `src/freelunch/<module>/` under `tests/<module>/`. |
| Repo tooling | Keep tests for hooks, workflows, and `tools/` in top-level `tests/` files. |
| Packages | Give every test folder an `__init__.py`, so test files may share names across folders. |
| Imports | Import test helpers by package path, e.g. `from tests.conftest import NetworkBlockedError`. |
| Names | Name each test after the behavior it proves, e.g. `test_reservation_at_exact_limit_is_allowed`. |
| Scope | Each test proves one behavior. |
| Shared fixtures | Put fixtures used by several modules in `tests/conftest.py`. |
| Module fixtures | Put fixtures used by one module in `tests/<module>/conftest.py`. |
| Types | Annotate tests fully, because strict mypy checks `tests/`. |

## Isolation

| Area | Rule |
|---|---|
| Real API | Never call one, and never put a real key in tests or fixtures. |
| Network guard | From startup, `tests/conftest.py` blocks connections, UDP sends, and name lookups for every host except loopback. |
| Guard limits | It patches the `socket` module, so direct `_socket` use and functions imported before startup are not blocked. |
| Child processes | Start test workers from one entry point under `tests/` that installs the same guard. |
| Files | Each test runs in its own temporary directory, which `tests/conftest.py` makes the working directory. |
| Ledgers | Create them only under `tmp_path`, never inside the repo. |
| Model | Use the fake model from `llm` instead of mocking an HTTP client. |

## Time and faults

| Area | Rule |
|---|---|
| Clock module | `freelunch.clock` provides the clock interface, the UTC clock, and the monotonic clock. |
| Product code | Code under `src/` reads time only from an injected clock. |
| Controlled clock | Tests pass a clock they control, and child processes receive a fixed UTC time as text. |
| Waiting | Tests never sleep to wait for an outcome. |
| Watchdogs | Every join, wait, and socket in a test has a bounded timeout. |
| Test switches | Code under `src/` contains no fault or test switches. |
| Fault injection | Tests pass failing versions of collaborators the code already accepts, such as the connection factory or file writer. |
| Monkeypatch | Use it only on collaborators the code already accepts. |

## Hard cases

| Case | Method |
|---|---|
| Start method | Start every child process with `multiprocessing.get_context("spawn")` on every platform. |
| Concurrency | Release workers on one ledger file together with a barrier, then check the totals. |
| Lock contention | Hold `BEGIN IMMEDIATE` in one connection and assert that a second caller cannot reserve. |
| Busy database | Wait a bounded time, then reject with a typed reason. |
| Crash | End a child process with `os._exit` at a chosen step, then reopen the ledger as a new process would. |
| Day and month rollover | Move the controlled clock across the boundary. |
| Write failure | Inject a failing collaborator, then check what was refused and saved. |

## Platforms and skips

| Rule | Detail |
|---|---|
| CI platforms | Every check runs on Linux and Windows. |
| Missing tool | A test may skip locally, but must fail in CI. |
| Missing platform feature | A test may skip on a platform that lacks the feature, such as `socket.sendmsg` on Windows. |
| Other skips | Not allowed. |
| Expected failures | `xfail` counts as a skip, so it is not allowed. |
| Skip check | `tests/conftest.py` fails the run on any skip these rules do not allow, using its list of allowed reasons. |
| New allowed reason | Add it to that list in the same PR as the skip. |
| Reporting | Run pytest with `-rs` and report every skipped test. |

## Coverage

| Code | Required coverage |
|---|---|
| `ledger`, `budget`, `admin` | 100% of lines and branches in the whole module |
| All of `src/freelunch/` | At least 90% |

| Rule | Detail |
|---|---|
| Overall threshold | `pyproject.toml` sets it, and CI fails below it. |
| Empty code | The threshold passes trivially until `src/` has statements. |
| Money modules | `tools/check_coverage.py` enforces 100% for each money module that exists. |
| Unreachable code | `pyproject.toml` lists the code patterns excluded everywhere, such as `if TYPE_CHECKING:`. |
| Pattern test | `tests/test_coverage_config.py` proves each pattern excludes only lines that start with it. |
| Money module pragmas | No `pragma: no cover` or `pragma: no branch` in any spelling is allowed in `ledger`, `budget`, or `admin`. |
| Pragma detection | `tools/check_coverage.py` reads pragmas only from comments, not from strings. |
| Money module files | Every file in a money module must have coverage data, even if no test imports it. |
| Fresh data | `tools/check_coverage.py` fails if any file in `src/` or `tests/` changed after the coverage data was written. |
| Other pragmas | Each needs a reason after it in the same comment, e.g. `# pragma: no cover - Windows only`, which `tools/check_coverage.py` checks. |
| Child processes | Coverage includes subprocesses and `multiprocessing` workers. |
| Crash paths | A child ended with `os._exit` saves no coverage, so cover the same code in-process too. |

Run both from the repo root, because coverage finds its configuration and data there.

```bash
uv run pytest -q -rs --cov
uv run python tools/check_coverage.py
```
