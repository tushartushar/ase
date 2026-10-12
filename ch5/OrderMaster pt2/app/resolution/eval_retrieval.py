"""The retrieval-quality "deploy gate" (FR-013). No CI workflow exists in
this repo, so a passing pytest run against run_eval() *is* the gate
(research.md §8) — a regression here fails app/tests/test_resolution_eval_gate.py.
"""

from __future__ import annotations

from dataclasses import dataclass

import app.resolution.store as store
from app.resolution.models import RetrievalEvalCase
from app.resolution.retrieval import ingest_policy_chunk, retrieve_policy

_FIXTURE_DOCS: dict[str, list[tuple[str, str]]] = {
    "eval-acme": [
        ("acme-returns", "Acme allows returns within 30 days for damaged or defective items."),
        ("acme-shipping", "Acme ships orders within 5 business days via standard carrier."),
    ],
    "eval-globex": [
        ("globex-returns", "Globex offers a full refund if the item never arrived."),
        ("globex-exchange", "Globex allows exchanges for wrong item shipments within 14 days."),
    ],
}

_QUERIES: list[tuple[str, str, str]] = [  # (tenant_id, query, doc_key)
    ("eval-acme", "damaged defective return policy", "acme-returns"),
    ("eval-globex", "item never arrived refund", "globex-returns"),
]


def _seed() -> dict[str, str]:
    """Idempotent: seeds fixture chunks once, returns doc_key -> chunk_id."""
    doc_ids: dict[str, str] = {}
    for tenant_id, docs in _FIXTURE_DOCS.items():
        existing = store.policy_chunks.get(tenant_id, [])
        existing_by_text = {chunk.text: chunk.chunk_id for chunk in existing}
        for key, text in docs:
            if text in existing_by_text:
                doc_ids[key] = existing_by_text[text]
            else:
                chunk = ingest_policy_chunk(tenant_id, text, version="v1")
                doc_ids[key] = chunk.chunk_id
    return doc_ids


def build_eval_cases() -> list[RetrievalEvalCase]:
    doc_ids = _seed()
    return [
        RetrievalEvalCase(tenant_id=tenant_id, query=query, expected_chunk_id=doc_ids[doc_key])
        for tenant_id, query, doc_key in _QUERIES
    ]


@dataclass(frozen=True)
class EvalResult:
    total: int
    hits: int

    @property
    def precision(self) -> float:
        return self.hits / self.total if self.total else 1.0

    @property
    def regressed(self) -> bool:
        return self.precision < 1.0


def run_eval() -> EvalResult:
    cases = build_eval_cases()
    hits = 0
    for case in cases:
        results = retrieve_policy(case.tenant_id, case.query)
        if results and results[0].chunk_id == case.expected_chunk_id:
            hits += 1
    return EvalResult(total=len(cases), hits=hits)
