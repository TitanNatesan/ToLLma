"""OCR quality eval (6.5): CER/WER/completeness/reading-order/table/
provenance/validity/latency over representative fixtures.

Never claims production-readiness from API-only success: ``readiness``
stays ``insufficient-evidence`` unless multi-fixture coverage (text +
scanned + image) with per-kind minimums is supplied.
"""

from __future__ import annotations

from typing import Any


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    # ponytail: O(min) two-row DP; fixtures are small, no lib needed
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(hypothesis: str, reference: str) -> float:
    """Character error rate. Empty reference + empty hyp = 0; empty ref = 1."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return _levenshtein(hypothesis, reference) / max(1, len(reference))


def wer(hypothesis: str, reference: str) -> float:
    """Word error rate over whitespace tokens."""
    ref, hyp = reference.split(), hypothesis.split()
    if not ref:
        return 0.0 if not hyp else 1.0
    return _seq_error(hyp, ref)


def _seq_error(hyp: list[str], ref: list[str]) -> float:
    m, n = len(hyp), len(ref)
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        cur = [i]
        for j in range(1, n + 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (hyp[i - 1] != ref[j - 1])))
        prev = cur
    return prev[n] / max(1, n)


def completeness(hypothesis: str, expected_keywords: list[str]) -> float:
    """Fraction of expected keywords present (case-insensitive)."""
    if not expected_keywords:
        return 1.0
    text = (hypothesis or "").lower()
    hit = sum(1 for kw in expected_keywords if kw.lower() in text)
    return hit / len(expected_keywords)


def reading_order_score(predicted: list[int], expected: list[int]) -> float:
    """Pairwise concordance of page order (1.0 = identical order)."""
    if not expected or len(expected) < 2:
        return 1.0
    pos = {page: i for i, page in enumerate(predicted)}
    pairs = [(expected[i], expected[j])
             for i in range(len(expected)) for j in range(i + 1, len(expected))]
    ok = sum(1 for a, b in pairs
             if a in pos and b in pos and pos[a] < pos[b])
    return ok / max(1, len(pairs))


def _norm_cell(cell: Any) -> str:
    return " ".join(str(cell or "").split()).lower()


def table_fidelity(predicted: list[dict[str, Any]],
                   expected: list[dict[str, Any]]) -> dict[str, float]:
    """Cell-level precision/recall/F1 over normalized cell strings."""
    pred_cells = {_norm_cell(c) for t in predicted for row in (t.get("rows") or [])
                  for c in row}
    exp_cells = {_norm_cell(c) for t in expected for row in (t.get("rows") or [])
                 for c in row}
    pred_cells.discard("")
    exp_cells.discard("")
    if not exp_cells:
        return {"precision": 1.0 if not pred_cells else 0.0,
                "recall": 1.0, "f1": 1.0 if not pred_cells else 0.0}
    tp = len(pred_cells & exp_cells)
    precision = tp / max(1, len(pred_cells))
    recall = tp / len(exp_cells)
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}


def provenance_check(provenance: dict[str, Any] | None) -> dict[str, Any]:
    """Every OCR result must carry method/model/page_count refs (6.7)."""
    provenance = provenance or {}
    missing = [k for k in ("method", "model", "page_count")
               if k not in provenance]
    return {"complete": not missing, "missing": missing}


def validity_check(result: dict[str, Any]) -> dict[str, Any]:
    """Schema sanity: non-empty text, confidence in [0,1], pages consistent."""
    issues = []
    if not (result.get("text") or "").strip():
        issues.append("empty-text")
    conf = result.get("confidence")
    if conf is not None and not (0.0 <= float(conf) <= 1.0):
        issues.append("confidence-out-of-range")
    pages = result.get("pages") or []
    order = result.get("reading_order") or []
    if order and sorted(order) != sorted(range(1, len(pages) + 1)):
        issues.append("reading-order-mismatch")
    return {"valid": not issues, "issues": issues}


def evaluate_ocr_case(predicted: dict[str, Any], expected: dict[str, Any],
                      latency_ms: float | None = None) -> dict[str, Any]:
    """Full per-case OCR metric bundle (all 6.5 dimensions)."""
    ref_text = expected.get("text", "")
    hyp_text = predicted.get("text", "")
    tables = table_fidelity(predicted.get("tables") or [],
                            expected.get("tables") or [])
    prov = provenance_check(predicted.get("provenance"))
    validity = validity_check(predicted)
    out = {
        "cer": cer(hyp_text, ref_text),
        "wer": wer(hyp_text, ref_text),
        "completeness": completeness(hyp_text, expected.get("keywords") or []),
        "reading_order": reading_order_score(
            predicted.get("reading_order") or [], expected.get("reading_order") or []),
        "table": tables,
        "provenance": prov,
        "validity": validity,
    }
    if latency_ms is not None:
        out["latency_ms"] = latency_ms
    passed = (out["cer"] <= float(expected.get("max_cer", 0.1))
              and prov["complete"] and validity["valid"])
    out["passed"] = passed
    out["score"] = max(0.0, 1.0 - out["cer"]) if (prov["complete"]
                                                  and validity["valid"]) else 0.0
    return out


# Minimum cases per fixture kind before any readiness claim is allowed.
MIN_COVERAGE = {"text": 5, "scanned": 5, "image": 5}


def readiness(coverage: dict[str, int], api_only: bool,
              mean_cer: float | None = None) -> dict[str, Any]:
    """Production-readiness gate. API-only success (even CER 0) is NEVER
    enough: without multi-fixture coverage the verdict is
    ``insufficient-evidence``. Thresholds apply only after coverage holds."""
    missing = [k for k, minimum in MIN_COVERAGE.items()
               if coverage.get(k, 0) < minimum]
    if api_only or missing:
        return {"readiness": "insufficient-evidence",
                "reason": "API-only success proves nothing about production; "
                          f"missing fixture coverage: {missing or 'api-only run'}",
                "missing": missing, "api_only": api_only}
    if mean_cer is not None and mean_cer > 0.1:
        return {"readiness": "not-ready",
                "reason": f"mean CER {mean_cer:.3f} above 0.10 bar",
                "missing": [], "api_only": False}
    return {"readiness": "ready", "reason": "coverage + quality bars met",
            "missing": [], "api_only": False}
