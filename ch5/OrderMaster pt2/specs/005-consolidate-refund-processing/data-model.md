# Data Model: Consolidate Refund Processing

**Feature**: [spec.md](spec.md) | **Research**: [research.md](research.md)

All state stays in the two existing in-memory stores: `app/store.py` (`orders`) and `app/resolution/store.py` (`hold_and_review`, `policy_chunks`). No new store is added (Principle V).

## Refund (existing model `app/models.py:Refund`, extended)

This is the refund record stored on `Order.refund`. It is written only inside `update_status` (Principle I).

| Field | Type | Status | Rule |
|---|---|---|---|
| `refund_id` | str | existing | UUID4, assigned in `update_status` |
| `amount` | float | existing | Taken from the grant. Always `compute_amount(ground, order)`, with 0 < amount ≤ order total |
| `refunded_at` | datetime (UTC) | existing | Time of the transition |
| `idempotency_key` | Optional[str] | existing | The replay key of the request that issued the refund, if one was supplied |
| `ground` | RefundGround | **new** | Never `NO_GROUND`, which is held before execution (research R4) |
| `reply` | str | **new** | The screened customer reply, stored so replays are exact (spec FR-008) |

The two new fields also appear wherever `Order` is serialised (GET `/orders`, GET `/orders/{id}`, PATCH responses). These routes have no published contract, and adding fields does not break existing clients.

## RefundGrant (new, internal; `app/models.py`)

This is the pre-decided refund that the refund service hands to `update_status`. It is never accepted over HTTP (research R1).

| Field | Type | Rule |
|---|---|---|
| `amount` | float | > 0. Guaranteed by eligibility, which refuses totals below 0.01 (research R7). The smallest price factor (0.80) on a 0.01 total rounds to 0.01 |
| `ground` | RefundGround | Not `NO_GROUND` |
| `reply` | str | Already screened |
| `idempotency_key` | Optional[str] | Copied to `Refund.idempotency_key` |

`update_status` accepts a grant only for CONFIRMED → CANCELLED or SHIPPED → CANCELLED. Any other transition carrying a grant is a programming error, and `update_status` raises 422 without writing anything.

## UpdateStatusRequest (existing, behaviour changed)

| Field | Change |
|---|---|
| `status` | unchanged |
| `refunded` | Kept only so it can be rejected. `true` returns 422 on every status (spec FR-004) |
| `reason` | Removed. Its only use was feeding the assessor on the PATCH refund path, which no longer exists |
| `idempotency_key` | Removed, for the same reason |

Because pydantic ignores unknown fields, an old client that still sends `reason` or `idempotency_key` gets no error. Those fields had no effect except on a refund, and a refund is refused anyway through `refunded: true`.

## RefundRequestBody (new; replaces `RefundRequest` and `ResolutionRequest`)

| Field | Type | Rule |
|---|---|---|
| `message` | Optional[str] | When present, at least 1 character. When absent, steps 5–8 are skipped (research R8) |
| `caption` | Optional[str] | Ignored when `message` is absent |

The whole body is optional.

## HoldAndReviewEntry (existing, `app/resolution/models.py`, extended)

| Field | Type | Status | Rule |
|---|---|---|---|
| `id` | str | existing | UUID4. Returned to the caller as `review_id` |
| `created_at` | datetime | existing | |
| `trigger` | Literal | **extended** | Adds `assessment_unusable` to `input_guardrail`, `output_guardrail`, `schema_guardrail`, `authorization`, `low_confidence_retrieval` |
| `order_id` | Optional[str] | existing | |
| `tenant_id` | Optional[str] | existing | |
| `payload` | dict | existing | For `output_guardrail` and `assessment_unusable`, it includes the decision (ground and amount, when priced) and the blocked reply, so a reviewer can see what was withheld (spec edge case) |
| `idempotency_key` | Optional[str] | **new** | The replay key (`Idempotency-Key` header) of the request that created the entry. It has the same name as `Refund.idempotency_key`. Lookup for same-key replay is a linear scan matching (`order_id`, `idempotency_key`) (spec FR-008a) |

Entries are never updated or removed by this feature. No reviewer actions exist (spec FR-012).

## RefundOutcome (new, internal; replaces `ResolutionResult`)

This is what `process_refund_request` returns to the router.

| Variant | Fields | HTTP |
|---|---|---|
| refunded | `refund_id`, `amount`, `ground`, `reply` | 200 |
| held | `review_id`, `trigger` | 202 |

Not found (404) and invalid (422) are raised as exceptions, as they are today. They are not outcome variants.

## State transitions

The order state machine is unchanged:

```
PENDING ──► CONFIRMED ──► SHIPPED ──► DELIVERED
   │            │            │
   └────────────┴────────────┴──► CANCELLED
```

What changes is which caller may attach a refund to the move into CANCELLED:

| Transition | Via PATCH (no grant) | Via refund service (grant) |
|---|---|---|
| PENDING → CANCELLED | Allowed, no refund | Not reached: the refund service refuses PENDING at eligibility |
| CONFIRMED → CANCELLED | 422, message names `/orders/{id}/refund-requests` | Allowed, records `Refund` from the grant |
| SHIPPED → CANCELLED | 422, same message | Allowed, records `Refund` from the grant |
| any, with `refunded: true` | 422, same message | n/a |

A request flows through these states:

```
received ─► not found (404) | invalid (422)
        ─► replayed (200 refunded | 202 held)
        ─► held (202) ─────────────── terminal for this request; entry stays in the queue
        ─► refunded (200) ─────────── order is CANCELLED with Refund
```
