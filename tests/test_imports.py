"""Every module in src/freelunch/ imports only what docs/architecture.md allows.

The test finds the modules itself and reads the allowed imports from the module table,
so a new module is checked without anyone adding it here.
"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "freelunch"
TABLE_HEADER = "| Module | Responsibility | May import |"
CLOCK = "clock"  # Every module may import it.
NAMES = re.compile(r"`[^`]+`(, `[^`]+`)*")  # e.g. "`ledger`, `llm`"
ROOT_INIT = "freelunch/__init__.py"
DYNAMIC = "a dynamic import"
# Modules and names that import or run code by name, out of sight of the table.
DYNAMIC_MODULES = {"importlib", "runpy", "pkgutil", "builtins"}
DYNAMIC_NAMES = {"__import__", "__builtins__", "exec", "eval"}
# Reached as attributes, e.g. `builtins.__import__`; `exec` and `eval` only count as names,
# so a method such as `model.eval()` is not flagged.
DYNAMIC_ATTRIBUTES = {"__import__", "__builtins__"}


def allowed_imports(architecture: str) -> dict[str, set[str]]:
    """The module table, as each module's name and the project modules it may import."""
    lines = architecture.splitlines()
    start = lines.index(TABLE_HEADER) + 2
    rows: dict[str, str] = {}
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        name = cells[0].strip("`")
        if name in rows:
            raise ValueError(f"{name}: listed twice")
        rows[name] = cells[2]
    allowed = {}
    for name, rule in rows.items():
        named = set(re.findall(r"`([^`]+)`", rule))
        unknown = named - set(rows)
        if unknown:
            raise ValueError(f"{name}: unknown modules {sorted(unknown)} in {rule!r}")
        if rule == "—":
            targets: set[str] = set()
        elif NAMES.fullmatch(rule.removeprefix("All except ")) and rule.startswith("All except "):
            targets = set(rows) - {name} - named
        elif NAMES.fullmatch(rule):
            targets = named
        else:
            raise ValueError(f"{name}: cannot read the rule {rule!r}")
        allowed[name] = targets | ({CLOCK} - {name})
    return allowed


def modules(package: Path) -> dict[str, list[Path]]:
    """Each module in the package, as its name and source files."""
    found = {}
    for entry in sorted(package.iterdir()):
        # A folder counts even without __init__.py, so a namespace package is still checked.
        if entry.is_dir() and entry.name != "__pycache__":
            found[entry.name] = sorted(entry.rglob("*.py"))
        elif entry.suffix == ".py" and entry.name != "__init__.py":
            found[entry.stem] = [entry]
    return found


def imported_modules(path: Path, package: Path, top: str = "freelunch") -> set[str]:
    """The project modules a source file imports, absolute or relative."""
    here = path.relative_to(package).parts[:-1]  # the package the file is in
    found = set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    # Every name `sys` is bound to, so `import sys as s; s.modules` is caught as well.
    sys_names = {"sys"} | {
        alias.asname
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "sys" and alias.asname
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names = alias.name.split(".")
                if names[0] in DYNAMIC_MODULES:
                    found.add(DYNAMIC)
                elif names[0] == top:
                    # A bare `import freelunch` reaches every module through attributes.
                    found.add(names[1] if len(names) > 1 else top)
        elif isinstance(node, ast.Name) and node.id in DYNAMIC_NAMES:
            found.add(DYNAMIC)
        elif isinstance(node, ast.Attribute) and (
            node.attr in DYNAMIC_ATTRIBUTES
            or (
                node.attr == "modules"
                and isinstance(node.value, ast.Name)
                and node.value.id in sys_names
            )
        ):
            # `builtins.__import__`, `sys.modules`, and the like.
            found.add(DYNAMIC)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                up = node.level - 1
                if up > len(here):
                    found.add("<outside the package>")
                    continue
                target = list(here[: len(here) - up]) + (
                    node.module.split(".") if node.module else []
                )
                if target:
                    found.add(target[0])
                else:
                    found |= {alias.name for alias in node.names}
            elif node.module:
                names = node.module.split(".")
                if names[0] in DYNAMIC_MODULES or (
                    node.module == "sys" and any(alias.name == "modules" for alias in node.names)
                ):
                    found.add(DYNAMIC)
                    continue
                if names[0] != top:
                    continue
                if len(names) > 1:
                    found.add(names[1])
                else:
                    found |= {alias.name for alias in node.names}
    return found


def violations(package: Path, allowed: dict[str, set[str]]) -> list[str]:
    """Every module missing from the table and every import the table does not allow."""
    problems = [
        f"{ROOT_INIT}: imports {target}"
        for target in sorted(imported_modules(package / "__init__.py", package))
    ]
    for name, files in modules(package).items():
        if name not in allowed:
            problems.append(f"{name}: not in the module table")
            continue
        for path in files:
            for target in sorted(imported_modules(path, package) - allowed[name] - {name}):
                problems.append(f"{path.relative_to(package).as_posix()}: imports {target}")
    return problems


def ways_past_the_limits(source: str) -> list[str]:
    """Every name that could reach past a run's step and time limits, or change them."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            found.append(node.attr)  # Such as the counters of a run.
        for field in ("id", "attr", "name", "module"):
            name = getattr(node, field, None)
            if isinstance(name, str) and (
                name in {"getattr", "setattr", "vars"}
                or any(part in name.lower() for part in ("gateway", "limits"))
            ):
                found.append(name)
    return found


ARCHITECTURE = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")


def test_src_follows_the_module_table() -> None:
    assert violations(PACKAGE, allowed_imports(ARCHITECTURE)) == []


def test_the_clock_exists_and_is_in_the_live_table() -> None:
    # Every module may import it: see test_the_table_rules_are_read_as_written.
    assert CLOCK in modules(PACKAGE)
    assert CLOCK in allowed_imports(ARCHITECTURE)


def test_the_agent_gets_only_a_run_of_the_budget() -> None:
    files = modules(PACKAGE)["agent"]
    assert files
    assert {
        file.name: ways_past_the_limits(file.read_text(encoding="utf-8")) for file in files
    } == {file.name: [] for file in files}


@pytest.mark.parametrize(
    "source",
    [
        "from freelunch.budget import Gateway\n",
        "from freelunch.budget.gateway import Reason\n",
        "import freelunch.budget.gateway as budget\n",
        "def f(run):\n    return getattr(run, '_gateway')\n",
        "def f(run):\n    run._steps = 0\n",
        "def f(run):\n    vars(run)['_steps'] = 0\n",
        "from freelunch.budget import limits\n",
        "from freelunch.budget import run as budget\nbudget.limits.STEPS_PER_RUN = 99\n",
    ],
)
def test_a_way_past_the_limits_is_reported(source: str) -> None:
    assert ways_past_the_limits(source)


def _table(*rows: str) -> str:
    return "\n".join([TABLE_HEADER, "|---|---|---|", *rows, ""])


def test_the_table_rules_are_read_as_written() -> None:
    allowed = allowed_imports(
        _table(
            "| `ledger` | Money | — |",
            "| `clock` | Time | — |",
            "| `budget` | Limits | `ledger` |",
            "| `admin` | Commands | `ledger`, `budget` |",
            "| `__main__` | Start | All except `admin` |",
        )
    )
    assert allowed == {
        "ledger": {CLOCK},
        CLOCK: set(),
        "budget": {"ledger", CLOCK},
        "admin": {"ledger", "budget", CLOCK},
        "__main__": {"ledger", "budget", CLOCK},
    }


@pytest.mark.parametrize(
    "rule",
    [
        "All Except `ledger`",
        "All but `ledger`",
        "Any",
        "`ledger` and `clock`",
        "`ledgr`",
        "All except `ledger`, junk",
    ],
)
def test_an_unreadable_rule_is_an_error(rule: str) -> None:
    with pytest.raises(ValueError):
        allowed_imports(
            _table("| `ledger` | Money | — |", "| `clock` | Time | — |", f"| `x` | X | {rule} |")
        )


def _write(package: Path, relative: str, source: str = "") -> None:
    path = package / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


@pytest.fixture
def package(tmp_path: Path) -> Path:
    root = tmp_path / "freelunch"
    _write(root, "__init__.py")
    return root


ALLOWED = {"ledger": {CLOCK}, "budget": {"ledger", CLOCK}, CLOCK: set(), "__main__": {"budget"}}


@pytest.mark.parametrize(
    ("relative", "source", "target"),
    [
        ("ledger/__init__.py", "import freelunch.budget\n", "budget"),
        ("ledger/store.py", "from freelunch.budget import limits\n", "budget"),
        ("ledger/store.py", "from freelunch import budget\n", "budget"),
        ("ledger/store.py", "from ..budget import limits\n", "budget"),
        ("ledger/store.py", "from .. import budget\n", "budget"),
        ("ledger/deep/rules.py", "from ...budget import limits\n", "budget"),
        ("__main__.py", "from . import ledger\n", "ledger"),
        ("ledger/store.py", "import freelunch\n", "freelunch"),
        ("ledger/store.py", "import importlib\n", DYNAMIC),
        ("ledger/store.py", "from importlib import import_module\n", DYNAMIC),
        ("ledger/store.py", "x = __import__('freelunch.budget')\n", DYNAMIC),
        ("ledger/store.py", "load = __import__\n", DYNAMIC),
        ("ledger/store.py", "import builtins\n", DYNAMIC),
        ("ledger/store.py", "import runpy\n", DYNAMIC),
        ("ledger/store.py", "from pkgutil import resolve_name\n", DYNAMIC),
        ("ledger/store.py", "import sys\nx = sys.modules['freelunch.budget']\n", DYNAMIC),
        ("ledger/store.py", "exec('import freelunch.budget')\n", DYNAMIC),
        ("ledger/store.py", "x = getattr(__builtins__, 'x')\n", DYNAMIC),
        ("ledger/store.py", "import sys as s\nx = s.modules['freelunch.budget']\n", DYNAMIC),
        ("ledger/store.py", "from sys import modules\n", DYNAMIC),
        ("ledger/store.py", "import builtins as b\n", DYNAMIC),
    ],
)
def test_a_forbidden_import_is_reported(
    package: Path, relative: str, source: str, target: str
) -> None:
    _write(package, "budget/__init__.py")
    _write(package, relative, source)
    assert violations(package, ALLOWED) == [f"{relative}: imports {target}"]


@pytest.mark.parametrize(
    ("relative", "source"),
    [
        ("budget/gate.py", "from freelunch.ledger import store\nfrom freelunch import clock\n"),
        ("budget/gate.py", "from ..ledger import store\nfrom . import limits\n"),
        ("ledger/store.py", "from .rules import check\nimport sqlite3\n"),
        ("__main__.py", "from .budget import gate\n"),
        # Methods that share a builtin's name are not dynamic imports.
        ("ledger/store.py", "def f(model, sys):\n    model.eval()\n    return sys.path\n"),
    ],
)
def test_an_allowed_import_passes(package: Path, relative: str, source: str) -> None:
    _write(package, "ledger/__init__.py")
    _write(package, "budget/__init__.py")
    _write(package, "clock.py")
    _write(package, relative, source)
    assert violations(package, ALLOWED) == []


def test_a_module_missing_from_the_table_is_reported(package: Path) -> None:
    _write(package, "wallet.py")
    assert violations(package, ALLOWED) == ["wallet: not in the module table"]


def test_a_folder_without_init_is_still_checked(package: Path) -> None:
    _write(package, "budget/__init__.py")
    _write(package, "ledger/store.py", "import freelunch.budget\n")
    assert violations(package, ALLOWED) == ["ledger/store.py: imports budget"]


def test_a_relative_import_above_the_package_is_reported(package: Path) -> None:
    _write(package, "ledger/store.py", "from ... import secrets\n")
    assert violations(package, ALLOWED) == ["ledger/store.py: imports <outside the package>"]


def test_the_package_root_may_import_no_project_module(package: Path) -> None:
    _write(package, "__init__.py", "from . import ledger\n")
    _write(package, "ledger/__init__.py")
    assert violations(package, ALLOWED) == [f"{ROOT_INIT}: imports ledger"]


def test_a_module_listed_twice_is_an_error() -> None:
    with pytest.raises(ValueError, match="ledger: listed twice"):
        allowed_imports(_table("| `ledger` | Money | — |", "| `ledger` | Money | `clock` |"))
