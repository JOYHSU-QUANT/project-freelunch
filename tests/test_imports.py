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


def allowed_imports(architecture: str) -> dict[str, set[str]]:
    """The module table, as each module's name and the project modules it may import."""
    lines = architecture.splitlines()
    start = lines.index(TABLE_HEADER) + 2
    rows: dict[str, str] = {}
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        rows[cells[0].strip("`")] = cells[2]
    allowed = {}
    for name, rule in rows.items():
        if rule == "—":
            targets: set[str] = set()
        elif rule.startswith("All except"):
            targets = set(rows) - {name} - set(re.findall(r"`([^`]+)`", rule))
        else:
            targets = set(re.findall(r"`([^`]+)`", rule))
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
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names = alias.name.split(".")
                if names[0] == top and len(names) > 1:
                    found.add(names[1])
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
                if names[0] != top:
                    continue
                if len(names) > 1:
                    found.add(names[1])
                else:
                    found |= {alias.name for alias in node.names}
    return found


def violations(package: Path, allowed: dict[str, set[str]]) -> list[str]:
    """Every module missing from the table and every import the table does not allow."""
    problems = []
    for name, files in modules(package).items():
        if name not in allowed:
            problems.append(f"{name}: not in the module table")
            continue
        for path in files:
            for target in sorted(imported_modules(path, package) - allowed[name] - {name}):
                problems.append(f"{path.relative_to(package).as_posix()}: imports {target}")
    return problems


ARCHITECTURE = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")


def test_src_follows_the_module_table() -> None:
    assert violations(PACKAGE, allowed_imports(ARCHITECTURE)) == []


def test_the_table_is_read_as_written() -> None:
    allowed = allowed_imports(ARCHITECTURE)
    assert allowed["ledger"] == {CLOCK}
    assert allowed["clock"] == set()
    assert allowed["budget"] == {"ledger", "llm", CLOCK}
    assert allowed["__main__"] == set(allowed) - {"__main__", "admin"}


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
    ("relative", "source"),
    [
        ("ledger/__init__.py", "import freelunch.budget\n"),
        ("ledger/store.py", "from freelunch.budget import limits\n"),
        ("ledger/store.py", "from freelunch import budget\n"),
        ("ledger/store.py", "from ..budget import limits\n"),
        ("ledger/store.py", "from .. import budget\n"),
        ("ledger/deep/rules.py", "from ...budget import limits\n"),
        ("__main__.py", "from . import ledger\n"),
    ],
)
def test_a_forbidden_import_is_reported(package: Path, relative: str, source: str) -> None:
    _write(package, "budget/__init__.py")
    _write(package, relative, source)
    assert violations(package, ALLOWED) != []


@pytest.mark.parametrize(
    ("relative", "source"),
    [
        ("budget/gate.py", "from freelunch.ledger import store\nfrom freelunch import clock\n"),
        ("budget/gate.py", "from ..ledger import store\nfrom . import limits\n"),
        ("ledger/store.py", "from .rules import check\nimport sqlite3\n"),
        ("__main__.py", "from .budget import gate\n"),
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
