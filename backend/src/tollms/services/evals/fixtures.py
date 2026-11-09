"""Representative eval fixtures (6.5 OCR + 6.6 embedding).

Kinds cover clean text, noisy scanned pages, and rotated image captures so
readiness gates (``ocr_eval.readiness``) can demand multi-fixture coverage.
Hermetic: pure in-memory data, no providers, no disk.
"""

from __future__ import annotations

from typing import Any

OCR_FIXTURES: list[dict[str, Any]] = [
    {
        "fixture_id": "ocr-text-clean",
        "kind": "text",
        "description": "clean digital text page",
        "expected": {
            "text": "Quarterly revenue grew twelve percent year over year.",
            "keywords": ["revenue", "twelve percent"],
            "max_cer": 0.05,
            "reading_order": [1],
        },
    },
    {
        "fixture_id": "ocr-scanned-noisy",
        "kind": "scanned",
        "description": "noisy deskewed scan with a two-row table",
        "expected": {
            "text": "Invoice total 42.50 due Friday",
            "keywords": ["invoice", "42.50"],
            "max_cer": 0.15,
            "reading_order": [1, 2],
            "tables": [{"rows": [["item", "price"], ["paper", "42.50"]]}],
        },
    },
    {
        "fixture_id": "ocr-image-rotated",
        "kind": "image",
        "description": "phone photo, slight rotation, single column",
        "expected": {
            "text": "Gate B12 boards at 18:40",
            "keywords": ["gate", "18:40"],
            "max_cer": 0.15,
            "reading_order": [1],
        },
    },
]

RETRIEVAL_FIXTURES: list[dict[str, Any]] = [
    {
        "fixture_id": "ret-refund-policy",
        "query": "how do I get a refund",
        "relevant_ids": ["doc-refund", "doc-billing"],
        "corpus_ids": ["doc-refund", "doc-billing", "doc-shipping",
                       "doc-careers", "doc-security"],
    },
    {
        "fixture_id": "ret-password-reset",
        "query": "reset my password",
        "relevant_ids": ["doc-password"],
        "corpus_ids": ["doc-password", "doc-login", "doc-billing",
                       "doc-careers", "doc-security"],
    },
]


def ocr_fixture(fixture_id: str) -> dict[str, Any]:
    for fix in OCR_FIXTURES:
        if fix["fixture_id"] == fixture_id:
            return fix
    raise KeyError(f"unknown OCR fixture {fixture_id!r}")


def retrieval_fixture(fixture_id: str) -> dict[str, Any]:
    for fix in RETRIEVAL_FIXTURES:
        if fix["fixture_id"] == fixture_id:
            return fix
    raise KeyError(f"unknown retrieval fixture {fixture_id!r}")
