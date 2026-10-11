"""User Story 3: ingestion stamps provenance, and retrieval fails closed on
anything missing it (FR-011, FR-012)."""

import pytest

from datetime import datetime, timezone

import app.resolution.store as resolution_store
from app.resolution.models import PolicyChunk
from app.resolution.retrieval import ingest_policy_chunk, retrieve_policy


@pytest.fixture(autouse=True)
def clear_stores():
    resolution_store.policy_chunks.clear()
    yield
    resolution_store.policy_chunks.clear()


def test_ingest_policy_chunk_stamps_all_three_provenance_fields():
    chunk = ingest_policy_chunk("acme", "Refunds are issued within 30 days.", "v1")

    assert chunk.tenant_id == "acme"
    assert chunk.version == "v1"
    assert chunk.ingested_at is not None


def test_retrieval_excludes_a_chunk_missing_any_provenance_field():
    # constructed directly, bypassing ingest_policy_chunk() entirely
    missing_tenant = PolicyChunk(chunk_id="c1", text="refund policy text", tenant_id=None, version="v1")
    missing_version = PolicyChunk(chunk_id="c2", text="refund policy text", tenant_id="acme", version=None)
    missing_timestamp = PolicyChunk(
        chunk_id="c3", text="refund policy text", tenant_id="acme", version="v1", ingested_at=None
    )
    resolution_store.policy_chunks["acme"] = [missing_tenant, missing_version, missing_timestamp]

    results = retrieve_policy("acme", "refund policy")

    assert results == []


def test_retrieval_excludes_a_provenanced_chunk_whose_tenant_id_does_not_match_its_bucket():
    # has full provenance, but is filed under a bucket that isn't its own tenant_id
    mismatched = PolicyChunk(
        chunk_id="mismatched",
        text="refund policy text",
        tenant_id="globex",
        version="v1",
        ingested_at=datetime.now(timezone.utc),
    )
    resolution_store.policy_chunks["acme"] = [mismatched]

    results = retrieve_policy("acme", "refund policy")

    assert results == []


def test_retrieval_includes_a_properly_provenanced_chunk_alongside_excluded_ones():
    good = ingest_policy_chunk("acme", "refund policy text for widgets", "v1")
    bad = PolicyChunk(chunk_id="bad", text="refund policy text for widgets", tenant_id=None)
    resolution_store.policy_chunks["acme"].append(bad)

    results = retrieve_policy("acme", "refund policy widgets")

    result_ids = [chunk.chunk_id for chunk in results]
    assert good.chunk_id in result_ids
    assert "bad" not in result_ids
