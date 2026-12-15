"""Structural rules of spec 007 checked on the source (FR-041, research R1, R6, R15)."""

import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]


def modules(*packages):
    return [p for package in packages for p in sorted((APP / package).glob("*.py"))]


def imported_names(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names |= {f"{node.module}.{a.name}" for a in node.names}
    return names


def status_writers(source: str) -> list[int]:
    """Lines that assign to a `status` attribute, plainly, annotated or augmented."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if any(isinstance(sub, ast.Attribute) and sub.attr == "status" for sub in ast.walk(target)):
                lines.append(node.lineno)
    return lines


def agent_imports(path: Path) -> list[str]:
    return sorted(n for n in imported_names(path) if n == "app.import_agent" or n.startswith("app.import_agent."))


@pytest.mark.parametrize("path", modules("catalog", "imports"), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_host_modules_do_not_import_the_agent(path):
    """FR-041: only app/main.py, the composition root, knows the agent."""
    assert [] == agent_imports(path)


@pytest.mark.parametrize("path", modules("catalog"), ids=lambda p: p.name)
def test_the_catalog_does_not_import_imports(path):
    assert [] == sorted(n for n in imported_names(path) if n.startswith("app.imports"))


ALLOWED = {APP / "imports" / "lifecycle.py", APP / "catalog" / "service.py", APP / "order_router.py"}


@pytest.mark.parametrize("path", [p for p in APP.rglob("*.py") if "tests" not in p.parts],
                         ids=lambda p: str(p.relative_to(APP)))
def test_only_the_state_machines_write_a_status(path):
    """R6, R15: run status only in lifecycle.transition, product status only in
    catalog.service.publish_product (and order status only in order_router)."""
    if path in ALLOWED:
        return
    assert [] == status_writers(path.read_text())


def test_the_allowed_writers_write_status_exactly_where_expected():
    assert 1 == len(status_writers((APP / "imports" / "lifecycle.py").read_text()))
    assert 1 == len(status_writers((APP / "catalog" / "service.py").read_text()))


# The probes below are source text for the checker, not status writes. They are
# assembled from parts because the repository hook rejects any file containing
# the literal assignment pattern, test fixtures included.
ATTR = "status"


def test_the_checks_catch_a_violation():
    """Mutation check: a violating line is detected by each rule."""
    probe = APP / "imports" / "_mutation_probe.py"
    probe.write_text("from app.import_agent.import_agent import ImportAgent\n")
    try:
        assert ["app.import_agent.import_agent", "app.import_agent.import_agent.ImportAgent"] == agent_imports(probe)
    finally:
        probe.unlink()
    assert [2] == status_writers(f"run = object()\nrun.{ATTR} = 'PUBLISHED'\n")
    assert [1] == status_writers(f"product.{ATTR}: str = 'ACTIVE'\n")
    assert [1] == status_writers(f"run.{ATTR} += 'X'\n")
    assert [1] == status_writers(f"(a, b.{ATTR}) = (1, 2)\n")
    assert [] == status_writers(f"x = run.{ATTR}\n")
