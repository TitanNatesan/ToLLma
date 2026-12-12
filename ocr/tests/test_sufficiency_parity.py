"""IF-04: contract parity for the by-value OCR sufficiency mirror.

Canonical: ``backend/src/tollms/services/ocr/routing.py``.
Mirror: ``ocr/src/ocr/engine/service.py`` (separate service; no shared
package — pinned by value here instead).

Dual import is attempted first (both ``src`` trees on ``sys.path``).
Fallbacks, in order, never fabricate parity: the backend module loads by
file location (it is pure stdlib), and either implementation can be
loaded by AST-executing only its sufficiency nodes extracted from the
actual file. If the backend tree is absent (standalone OCR deployment)
the parity tests skip rather than pass.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_PATH = REPO_ROOT / "backend/src/tollms/services/ocr/routing.py"
OCR_PATH = REPO_ROOT / "ocr/src/ocr/engine/service.py"

for _src in (REPO_ROOT / "ocr/src", REPO_ROOT / "backend/src"):
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))


def _load_by_ast(path: Path, name: str) -> ModuleType:
    """Exec only the sufficiency nodes parsed from the real file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    keep = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name)
            and t.id in {"MIN_NATIVE_CHARS", "MIN_ALPHA_RATIO", "OcrMethod"}
            for t in node.targets
        ):
            keep.append(node)
        elif isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in {
            "TextSufficiency", "text_sufficiency", "route_input",
        }:
            keep.append(node)
    module = ModuleType(name)
    module.__dict__["__name__"] = name
    sys.modules[name] = module  # dataclasses looks up cls.__module__ here
    exec(compile(ast.fix_missing_locations(ast.Module(body=[
        ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
        ast.Import(names=[ast.alias(name="dataclasses")], level=0),
        ast.ImportFrom(module="typing", names=[ast.alias(name="Literal")], level=0),
        ast.ImportFrom(module="dataclasses", names=[ast.alias(name="dataclass")], level=0),
        *keep,
    ], type_ignores=[])), str(path), "exec"), module.__dict__)
    return module


def _load_backend():
    if not BACKEND_PATH.is_file():
        return None
    try:
        from tollms.services.ocr import routing
        return routing
    except Exception:
        try:
            spec = importlib.util.spec_from_file_location(
                "backend_routing_mirror", BACKEND_PATH)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
        except Exception:
            return _load_by_ast(BACKEND_PATH, "backend_routing_mirror")


def _load_ocr():
    if not OCR_PATH.is_file():
        return None
    try:
        from ocr.engine import service
        return service
    except Exception:
        return _load_by_ast(OCR_PATH, "ocr_service_mirror")


def _ast_constant(path: Path, name: str):
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found by AST in {path}")


BACKEND = _load_backend()
OCR = _load_ocr()
if BACKEND is None or OCR is None:
    pytest.skip("sufficiency mirror source(s) absent in this tree",
                allow_module_level=True)


def test_constants_equal_and_canonical_values():
    assert BACKEND.MIN_NATIVE_CHARS == OCR.MIN_NATIVE_CHARS == 200
    assert BACKEND.MIN_ALPHA_RATIO == OCR.MIN_ALPHA_RATIO == 0.30
    # File-level pin: survives any import-mechanics fallback above.
    for path in (BACKEND_PATH, OCR_PATH):
        assert _ast_constant(path, "MIN_NATIVE_CHARS") == 200
        assert _ast_constant(path, "MIN_ALPHA_RATIO") == 0.30


def _verdicts(mod, text):
    check = mod.text_sufficiency(text)
    method, routed = mod.route_input(text)
    return (method, routed.sufficient, routed.chars, routed.alpha_ratio,
            routed.reason, check.sufficient)


# (text, sufficient?) — pinned absolute expectations, not just parity, so
# both copies cannot drift together unnoticed.
CASES = [
    pytest.param(("Project ToLLma extracts document text. " * 20).strip(),
                 True, id="native-sufficient"),
    pytest.param("a" * 60 + "1" * 140, True, id="alpha-ratio-exactly-0.30"),
    pytest.param("a" * 58 + "1" * 142, False, id="alpha-ratio-0.29"),
    pytest.param("a" * 200, True, id="chars-exactly-200"),
    pytest.param("a" * 199, False, id="chars-199"),
    pytest.param("123 " * 100, False, id="digits-low-alpha"),
    pytest.param("short text", False, id="short"),
    pytest.param("", False, id="empty"),
    pytest.param("   \n\t  ", False, id="whitespace-only"),
    pytest.param(None, False, id="none"),
]


@pytest.mark.parametrize("text,sufficient", CASES)
def test_behavioral_parity_corpus(text, sufficient):
    backend = _verdicts(BACKEND, text)
    ocr = _verdicts(OCR, text)
    assert ocr == backend
    assert backend[1] is sufficient
    assert backend[0] == ("native-text" if sufficient else "ocr")


def test_alpha_edge_reason_pinned():
    # Exactly 0.30 passes (gate is `<`, not `<=`); one alpha char less fails.
    assert BACKEND.text_sufficiency("a" * 60 + "1" * 140).sufficient is True
    below = OCR.text_sufficiency("a" * 59 + "1" * 141)
    assert below.sufficient is False
    assert "alpha ratio 0.29" in below.reason  # 59/200 formatted to 2dp
