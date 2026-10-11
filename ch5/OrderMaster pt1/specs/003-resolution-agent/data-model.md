# Phase 1 Data Model: Resolution Agent data-layer controls

## Extended existing entity

### `Order` (`app/models.py`, extended)

| Field | Type | Notes |
|---|---|---|
| `tenant_id` | `str` | **New**, default `"default"`. Scopes retrieval, history, and authorization. See research.md §4. |
| *(all existing fields unchanged)* | | `id`, `customer_name`, `items`, `status`, `created_at`, `updated_at`, `refund` |

### `CreateOrderRequest` (`app/models.py`, extended)

| Field | Type | Notes |
|---|---|---|
| `tenant_id` | `str` | **New**, default `"default"`. |
| *(all existing fields unchanged)* | | `customer_name`, `items` |

No other existing model changes. `Refund`, `OrderItem`, `OrderStatus` are untouched.

## New entities (`app/resolution/models.py`)

### `StructuredClaim`

| Field | Type | Notes |
|---|---|---|
| `item` | `str` | Product/line-item the claim concerns; `""` if extraction found none |
| `reason` | `str` | Free-text-derived but structured reason; never the verbatim customer message |
| `requested_remedy` | `str` | e.g. "refund", "replacement" — extracted, not chosen by the customer via a controlled field |

`to_seam_text() -> str`: deterministic serialization fed to the existing `RefundAssessor` seam as its `reason` argument (research.md §3).

### `DecisionObject`

| Field | Type | Notes |
|---|---|---|
| `tenant_id` | `str` | From the request header, not from the decide step |
| `order_id` | `str` | The order under resolution |
| `customer_name` | `str` | Copied from the order, for the output guardrail's PII check |
| `ground` | `RefundGround` | Reused from `app/refund_seam.py` — the "reason code" |
| `reasoning` | `str` | From the underlying `RefundAssessment` |
| `evidence_products` | `list[str]` | From the underlying `RefundAssessment` |
| `amount` | `float` | Computed via existing `refund_policy.compute_amount(ground, order)` — never supplied directly by the decide step |

Built from an existing `RefundAssessment` (`app/refund_seam.py`) plus request-scoped fields; not a replacement for `RefundAssessment`, a wrapper around it for this feature's guardrail/authorization checks.

### `PolicyChunk`

| Field | Type | Notes |
|---|---|---|
| `chunk_id` | `str` | Opaque identifier |
| `tenant_id` | `Optional[str]` | Required for a chunk to be retrievable; `None` means fail-closed exclusion (FR-012) |
| `version` | `Optional[str]` | Same fail-closed rule |
| `ingested_at` | `Optional[datetime]` | Same fail-closed rule |
| `text` | `str` | Chunk content, matched against retrieval queries |

A chunk missing `tenant_id`, `version`, or `ingested_at` is **never constructible through `ingest_policy_chunk()`** (which always stamps all three) — the only way one exists without provenance is a test double deliberately bypassing ingestion, which is exactly what `test_resolution_retrieval.py`'s fail-closed test constructs.

### `HoldAndReviewEntry`

| Field | Type | Notes |
|---|---|---|
| `id` | `str` | Opaque identifier |
| `created_at` | `datetime` | |
| `trigger` | `Literal["input_guardrail", "output_guardrail", "schema_guardrail", "authorization", "low_confidence_retrieval"]` | Which of the five triggers routed here (FR-014) |
| `order_id` | `Optional[str]` | |
| `tenant_id` | `Optional[str]` | |
| `payload` | `dict` | Whatever context the trigger captured (e.g., the offending text, the rejected decision object) |

### `RetrievalEvalCase`

| Field | Type | Notes |
|---|---|---|
| `tenant_id` | `str` | |
| `query` | `str` | |
| `expected_chunk_id` | `str` | The chunk `retrieve_policy(tenant_id, query)` must surface for this pair to count as a hit |

## Relationships

```text
Order (tenant_id) ──1:N── Refund (existing, unchanged)
Order (tenant_id, customer_name) ──N:N── "customer history" (query over Order, not a stored relationship)
PolicyChunk (tenant_id) ──N:1── tenant_id (opaque scoping key, not a stored Tenant row — see research.md §4)
DecisionObject ──1:1── RefundAssessment (wraps, does not replace)
HoldAndReviewEntry (order_id, tenant_id) ──N:1── Order (optional — a rejected input might precede claim extraction, so order_id may be unset if extraction itself failed before an order was even resolvable)
```

## State / lifecycle notes

- `StructuredClaim` and `DecisionObject` are request-scoped values, not persisted entities — they exist only for the duration of one `resolve()` call.
- `PolicyChunk` and `HoldAndReviewEntry` are the only new *persisted* (in-memory, process-lifetime) entities, living in `app/resolution/store.py` exactly as `store.orders` already lives in `app/store.py`.
- No new state-machine is introduced; `Order.status` transitions continue to flow exclusively through `order_router.update_status` (Principle I) — the Resolution Agent's "act" step is a caller of that function, not a parallel implementation.
