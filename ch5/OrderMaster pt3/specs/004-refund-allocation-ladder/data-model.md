# Data Model: Refund Allocation Ladder

**Feature**: [spec.md](spec.md) | **Research**: [research.md](research.md)

All state is in memory: entries in `app/resolution/store.py` (`hold_and_review`), and the rung override in `app/ladder.py`. Order data stays in `app/store.py` (Principle V).

## Rung (new, `app/ladder.py`)

IntEnum. A higher value means more agent participation (spec, ladder order).

| Value | Name | Configured by `ORDERMASTER_ASSESSOR` | Pipeline behaviour |
|---|---|---|---|
| 4 | `agent` | `agent` | Steps 1–14; executes |
| 3 | `recommend` | `recommend` | Steps 1–12, then held as `recommendation` |
| 2 | `rules` | unset or `rules` | Steps 1–14 with the rules assessor; executes |
| 1 | `kill_switch` | `off`, or any other value | Steps 1–4, then held as `kill_switch` |

## Ladder state (new, `app/ladder.py`)

| Field | Type | Rule |
|---|---|---|
| override | Optional[Rung] | `None` at start-up. Set only to a rung no higher than the active rung. Cleared on restart |
| active (derived) | Rung | `min(configured, override)` if the override is set, otherwise configured |

## Recommendation (new, `app/resolution/models.py`)

| Field | Type | Rule |
|---|---|---|
| ground | RefundGround | Never `NO_GROUND` (unusable assessments are held earlier) |
| amount | float | `compute_amount(ground, order)`; greater than 0 |
| reasoning | str | From the assessment |
| evidence_products | list[str] | From the assessment; all on the order (passed `verify`) |

## ReviewerDecision (new, `app/resolution/models.py`)

| Field | Type | Rule |
|---|---|---|
| kind | Literal["approve", "reject"] | |
| ground | Optional[RefundGround] | Set for approvals |
| refund_id | Optional[str] | Set for approvals; the refund the approval created |
| reason | Optional[str] | Set for rejections, at least 1 character. Internal: never returned to the requester |
| decided_at | datetime (UTC) | |

## HoldAndReviewEntry (existing, extended)

| Field | Status | Rule |
|---|---|---|
| `trigger` | extended | Adds `recommendation` and `kill_switch` to the six from 005 |
| `rung` | **new**, Optional[int] | The active rung when the entry was created. `None` for entries created before this feature |
| `recommendation` | **new**, Optional[Recommendation] | Set only for `recommendation` entries |
| `suspected_injection` | **new**, Optional[bool] | Set only for `kill_switch` entries |
| `decision` | **new**, Optional[ReviewerDecision] | `None` until decided; set at most once |
| `payload` | existing | For `kill_switch` and `recommendation` entries it holds the raw `message` and `caption`, so the reviewer sees the request as sent (FR-007) |

Which entries can be approved:

| Trigger | Approve | Reject |
|---|---|---|
| `kill_switch`, `recommendation`, `assessment_unusable`, `low_confidence_retrieval`, `schema_guardrail`, `output_guardrail` | yes | yes |
| `input_guardrail`, `authorization` | no (409, research R12) | yes |

The review list returns this as a derived `approvable` boolean on each entry. It is computed from the trigger and is not stored.

## RefundOutcome (existing, extended)

`kind` gains `"rejected"`, carrying `review_id`. The router maps it to 409.

## Entry lifecycle

```
created (decision = None)
   ├── approve ──► decision = approve  (order CANCELLED with Refund; entry closed)
   │      └── refused (409, or 422 for an invalid order transition): entry stays undecided
   └── reject  ──► decision = reject   (order unchanged; entry closed)

repeat the same decision ──► returns the stored outcome, changes nothing
the other decision       ──► 409, changes nothing
```

## What a refund request returns, per entry state (same `Idempotency-Key`)

| Entry state | Order | Response |
|---|---|---|
| undecided | unchanged | 202 held (005) |
| approved | refunded | 200 refunded, the stored refund (005 step 2) |
| rejected | unchanged | 409 rejected, review_id only |
