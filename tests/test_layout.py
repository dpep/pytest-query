"""Each ORM's code lives in its backend module; the rest of the package goes
through ``pytest_query.backends``."""

import ast
import pathlib

import pytest

PACKAGE = pathlib.Path(__file__).parent.parent / "src" / "pytest_query"
BACKENDS = {"django", "sqlalchemy"}


def _backend_imports(path):
    """Backend modules a file imports: `from .backends import django`,
    `from .backends.django import x`, `import pytest_query.backends.django`."""
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".")
            if module[-1] in BACKENDS and "backends" in module:
                yield ".".join(module)
            elif module[-1:] == ["backends"]:
                yield from (alias.name for alias in node.names if alias.name in BACKENDS)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if "backends" in parts and parts[-1] in BACKENDS:
                    yield alias.name


@pytest.mark.parametrize(
    "path",
    [p for p in PACKAGE.rglob("*.py") if p.parent.name != "backends"],
    ids=lambda p: p.name,
)
def test_backend_modules_are_imported_only_by_the_backends_package(path):
    assert list(_backend_imports(path)) == []
