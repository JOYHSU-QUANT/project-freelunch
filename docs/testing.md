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
| Child processes | Start test workers only with `start_worker` in `tests/worker.py`, which installs the same guard in the child before it loads the test's code. |
| Worker results | Read each worker's result with `exit_code`. A test that leaves one unread fails, because the worker may have crashed or hung. |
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
| Expected failures | `xfail` counts as a skip, so it is not allowed, and `xfail_strict` fails an unexpected pass. |
| Hidden tests | Code in `tests/`, `src/`, and `tools/` never uses `xfail`, `collect_ignore`, `collect_ignore_glob`, `pytest_collection_modifyitems`, `pytest_ignore_collect`, `pytest_deselected`, `pytest_pyfunc_call`, `pytest_runtest_protocol`, `pytest_runtest_setup`, `pytest_runtest_call`, `pytest_runtest_makereport`, `pytest_runtest_logreport`, `pytest_report_teststatus`, `pytest_plugins`, `pluginmanager`, `hookimpl`, or `_pytest`, which keep a test out of the report, load a plugin, or can pass a test without running it. `src/` and `tools/` count because a test module can load any module it imports as a plugin, and the repo root holds no `.py` file for the same reason. The skip check fails on any of them. |
| Known limit | The scan reads names as written. It cannot see a hook whose name is built at run time, e.g. `globals()["pytest_" + name]`, or test code that changes pytest's own objects, e.g. `request.node.obj = ...` or `pytest.Function.runtest = ...`, which can pass a test without running it. Review every change to `tests/`, `src/`, and `tools/` for code that builds names or changes how pytest runs. |
| Collection skips | Skipping a whole module, e.g. with `pytest.importorskip`, is not allowed. |
| Skip check | `tools/check_skips.py` reads pytest's junit report after the run and fails on any skip these rules do not allow, any failed test, or a report with no tests. |
| Every test reported | The skip check also fails if a test function in `tests/` is missing from the report, or the report names one that no longer exists, so a hidden test or a partial run fails. |
| Test definitions | Define each test with `def` at module level or directly in a `Test*` class, never by assignment, import, inheritance, nesting, or inside an `if`, so the check finds it. |
| pytest options | `tests/test_skips.py` pins the pytest settings and CI's pytest command. It rejects `pytest.ini`, `.pytest.ini`, `pytest.toml`, `.pytest.toml`, `tox.ini`, `setup.cfg`, `.coveragerc`, and a root `conftest.py`, which pytest or coverage read in place of `pyproject.toml`, and `PYTEST_` and `COVERAGE_` variables or a `CI` value in workflows. |
| Separate process | The check runs outside pytest, so a test cannot change the result it reads. |
| Old reports | A pytest run deletes each report it will not rewrite, so the checks read only the last run's. |
| Order | Run the commands below in order and stop at the first failure. The coverage check does not read the junit report, so it counts only after pytest and the skip check pass. |
| Allowed reasons | Each allowed reason in `tools/check_skips.py` counts only under its condition, such as the platform. |
| New allowed reason | Add it with its condition in the same PR as the skip. |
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
| Money pragma check | `tools/check_coverage.py` searches the whole text of each money module file, strings included, as coverage does. |
| Other pragma check | Outside money modules, it reads pragmas from comments only. |
| Money module files | Every file in a money module must have coverage data, even if no test imports it. |
| Fresh data | Both checks fail if their report is missing, or if anything the tests read changed after it was written: `src/`, `tests/`, `tools/`, `.github/`, `.githooks/`, `.claude/hooks/`, `docs/architecture.md`, `pyproject.toml`, `uv.lock`, `.gitleaks.toml`, or a root config file listed under pytest options. A folder counts as changed when a file in it is added, deleted, or renamed, and a listed file counts when it is deleted. |
| Branch data | The coverage check fails if the data measured any file but holds no branch data, as when another config turns `branch = true` off. |
| Other pragmas | Each needs a worded reason after it in the same comment, e.g. `# pragma: no cover - Windows only`. |
| Child processes | Coverage includes subprocesses and `multiprocessing` workers. |
| Crash paths | A child ended with `os._exit` saves no coverage, so cover the same code in-process too. |

Run them from the repo root, because coverage and the checks find their configuration and data there.

```bash
uv run pytest -q -rs --cov --junitxml=.pytest-results.xml
uv run python -m tools.check_skips
uv run python -m tools.check_coverage
```
