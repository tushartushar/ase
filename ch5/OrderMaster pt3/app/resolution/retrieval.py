from datetime import datetime, timezone
from uuid import uuid4

import app.resolution.store as store
from app.resolution.models import PolicyChunk


def ingest_policy_chunk(tenant_id: str, text: str, version: str) -> PolicyChunk:
    """Stamp provenance and store a policy chunk for this tenant (FR-011)."""
    chunk = PolicyChunk(
        chunk_id=str(uuid4()),
        text=text,
        tenant_id=tenant_id,
        version=version,
        ingested_at=datetime.now(timezone.utc),
    )
    store.policy_chunks.setdefault(tenant_id, []).append(chunk)
    return chunk


def _has_provenance(chunk: PolicyChunk) -> bool:
    return chunk.tenant_id is not None and chunk.version is not None and chunk.ingested_at is not None


def retrieve_policy(tenant_id: str, query: str) -> list[PolicyChunk]:
    """Tenant-scoped, provenance-fail-closed keyword lookup over policy chunks.

    The tenant filter is the dict-key lookup itself — a mandatory condition
    of the query, not a post-query filter (FR-004). Chunks missing
    tenant_id/version/ingested_at are dropped before scoring (FR-012).
    """
    candidates = store.policy_chunks.get(tenant_id, [])
    query_words = {w.lower() for w in query.split() if w}

    scored: list[tuple[int, PolicyChunk]] = []
    for chunk in candidates:
        if not _has_provenance(chunk):
            continue
        if chunk.tenant_id != tenant_id:
            continue
        chunk_words = {w.lower() for w in chunk.text.split() if w}
        score = len(query_words & chunk_words)
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [chunk for _, chunk in scored]
