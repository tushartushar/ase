"""User Story 3: the retrieval evaluation set is the "deploy gate" — no CI
workflow exists in this repo, so this test failing IS the gate (FR-013,
research.md §8). A deliberately broken tenant filter must fail this test."""

import pytest

import app.resolution.retrieval as retrieval
import app.resolution.store as resolution_store
from app.resolution.eval_retrieval import run_eval


@pytest.fixture(autouse=True)
def clear_stores():
    resolution_store.policy_chunks.clear()
    yield
    resolution_store.policy_chunks.clear()


def test_retrieval_eval_passes_at_baseline():
    result = run_eval()
    assert result.regressed is False
    assert result.hits == result.total


def test_retrieval_eval_seeding_is_idempotent_across_repeated_runs():
    first = run_eval()
    second = run_eval()  # seeds are already present the second time
    assert first.hits == second.hits == second.total


def test_a_broken_tenant_filter_fails_the_eval_gate(monkeypatch):
    """Simulates a regression: retrieval that ignores the tenant filter and
    returns nothing scoped correctly (here: nothing at all). The eval gate
    must catch it."""

    def broken_retrieve_policy(tenant_id, query):
        return []

    monkeypatch.setattr(retrieval, "retrieve_policy", broken_retrieve_policy)

    # eval_retrieval imported retrieve_policy by name, so patch it there too
    import app.resolution.eval_retrieval as eval_retrieval

    monkeypatch.setattr(eval_retrieval, "retrieve_policy", broken_retrieve_policy)

    result = run_eval()

    assert result.regressed is True
