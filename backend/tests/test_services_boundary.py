"""V2 Phase 1 (1.6): services/api boundary — services/ never imports tollms.api.

Dependency direction is api -> services, never the reverse. Docstring
mentions (``tollms.api``) are fine; real import statements are not.
AST-based so comments/docstrings cannot trip it.
"""

import ast
from pathlib import Path

import tollms.services


def _service_files() -> list[Path]:
    return sorted(Path(tollms.services.__file__).parent.rglob("*.py"))


def _is_api_import(path: Path, node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[:2] == ["tollms", "api"] for a in node.names)
    if isinstance(node, ast.ImportFrom):
        if node.level == 0:
            return (node.module or "").split(".")[:2] == ["tollms", "api"]
        # Relative: resolve against the file's package (tollms.services...).
        root = Path(tollms.services.__file__).parent
        pkg = ["tollms", "services"] + list(path.parent.relative_to(root).parts)
        base = pkg[: len(pkg) - node.level + 1]
        mod = (node.module or "").split(".") if node.module else []
        return (base + mod)[:2] == ["tollms", "api"]
    return False


def test_services_never_import_tollms_api() -> None:
    offenders = [
        f"{path}:{node.lineno}"
        for path in _service_files()
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path)))
        if isinstance(node, (ast.Import, ast.ImportFrom)) and _is_api_import(path, node)
    ]
    assert not offenders, f"services/ must not import tollms.api: {offenders}"
