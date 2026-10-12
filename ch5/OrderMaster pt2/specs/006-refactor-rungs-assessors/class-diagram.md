# Class Diagrams: Rungs, Assessors and the Refund Pipeline

These diagrams reflect the code on branch `006-refactor-rungs-assessors`. There are two of them, so neither gets too crowded to read:

1. **Structure**: what a rung and an assessor are, and how the ladder selects a rung.
2. **Runtime collaboration**: how a request and a reviewer action travel through the modules.

**Notation**
- `<<module>>` marks a Python module made of functions; every other box is a class.
- A solid line with a hollow triangle is inheritance.
- `o--` means "holds" (aggregation), and `*--` means "owns".
- A dashed arrow means "uses, calls or creates", labelled with the call.

## 1. Structure: rungs, assessors and the ladder

```mermaid
classDiagram
    direction TB

    class rungs["app/rungs.py"] {
        <<module>>
        +LADDER: tuple~RungPolicy~
    }
    class RungPolicy {
        <<abstract>>
        +name: str
        +config_values: tuple~str~
        +assessor() RefundAssessor or None
        +before_judging(ctx) Hold or None
        +after_checks(ctx, decision) Hold or None
    }
    class KillSwitch {
        name = "kill_switch", position 1
        +assessor() None
        +before_judging(ctx) Hold
    }
    class Rules {
        name = "rules", position 2
        +assessor() rule_based_assessor
    }
    class Recommend {
        name = "recommend", position 3
        +assessor() agent_assessor
        +after_checks(ctx, decision) Hold with Recommendation
    }
    class Agent {
        name = "agent", position 4
        +assessor() agent_assessor
    }
    class Hold {
        <<dataclass>>
        +trigger: str
        +payload: dict
        +extras: dict
    }
    class RequestContext {
        <<dataclass>>
        +order: Order
        +message: str
        +caption: str
    }
    class ladder["app/ladder.py"] {
        <<module>>
        -_override: str or None
        +position(name) int
        +configured_name() str
        +active_name() str
        +active_policy() RungPolicy
        +set_override_name(name)
        +clear_override()
        +report() dict
    }
    class UpwardOverrideRefused {
        <<exception>>
    }

    class refund_policy["app/refund_policy.py"] {
        <<module>>
        +get_assessor(policy) RefundAssessor
    }
    class refund_assessors["app/refund_assessors.py"] {
        <<module>>
        +rule_based_assessor() RefundAssessor
        +agent_assessor() RefundAssessor
        +no_assessor() RefundAssessor
    }
    class RefundAssessor {
        <<interface>>
        +call(order, reason) RefundAssessment
    }
    class RefundAssessment {
        +ground: RefundGround
        +reasoning: str
        +evidence_products: list
        +assessed: bool
    }

    rungs "1" o-- "4" RungPolicy : LADDER (bottom to top)
    RungPolicy <|-- KillSwitch
    RungPolicy <|-- Rules
    RungPolicy <|-- Recommend
    RungPolicy <|-- Agent

    RungPolicy ..> RequestContext : reads
    RungPolicy ..> Hold : returns

    Rules ..> refund_assessors : rule_based_assessor()
    Recommend ..> refund_assessors : agent_assessor()
    Agent ..> refund_assessors : agent_assessor()
    refund_assessors ..> RefundAssessor : creates
    RefundAssessor ..> RefundAssessment : returns

    ladder ..> rungs : reads LADDER (order and names)
    ladder ..> UpwardOverrideRefused : raises on upward move
    refund_policy ..> RungPolicy : policy.assessor()
    refund_policy ..> refund_assessors : no_assessor() when None
```

## 2. Runtime collaboration: request and reviewer flow

```mermaid
classDiagram
    direction TB

    class refund_router["app/refund_router.py"] {
        <<module>>
        +submit_refund_request()
    }
    class review_router["app/review_router.py"] {
        <<module>>
        +list / approve / reject endpoints
    }
    class ladder_router["app/ladder_router.py"] {
        <<module>>
        +get_ladder()
        +override_rung(body)
    }
    class OverrideBody {
        +rung: str
        validator: name must be in LADDER
    }

    class service["app/resolution/service.py"] {
        <<module>>
        +process_refund_request(...) RefundOutcome
        +approve_entry(...) RefundOutcome
        +reject_entry(...) RefundOutcome
        +list_entries(tenant_id)
        -_review_lock
    }
    class RefundOutcome {
        +kind: refunded, held or rejected
    }

    class ladder["app/ladder.py"] {
        <<module>>
        +active_policy() RungPolicy
        +position(name) int
        +set_override_name(name)
        +report() dict
    }
    class RungPolicy {
        <<abstract>>
        +before_judging(ctx)
        +after_checks(ctx, decision)
    }
    class refund_policy["app/refund_policy.py"] {
        <<module>>
        +get_assessor(policy)
    }
    class escalation["app/resolution/escalation.py"] {
        <<module>>
        +escalate(..., rung_name)
    }
    class order_router["app/order_router.py"] {
        <<module>>
        +update_status(order_id, body, grant)
    }
    class HoldAndReviewEntry {
        +trigger, order_id, tenant_id
        +payload: dict
        +rung_name: str
        +rung() int (derived)
    }
    class ReviewerDecision {
        +kind: approve or reject
        +ground, refund_id, reason
    }
    class Recommendation {
        +ground, amount, reasoning
    }

    refund_router ..> service : process_refund_request()
    review_router ..> service : list / approve / reject
    ladder_router *-- OverrideBody
    ladder_router ..> ladder : set_override_name(), report()

    service ..> ladder : 1. active_policy(), once per request
    service ..> RungPolicy : 2. before_judging() and 4. after_checks()
    service ..> refund_policy : 3. get_assessor(policy)
    service ..> escalation : hold, with rung_name
    service ..> order_router : pay, update_status(grant)
    service ..> RefundOutcome : returns

    escalation ..> HoldAndReviewEntry : creates
    HoldAndReviewEntry o-- Recommendation
    HoldAndReviewEntry o-- ReviewerDecision
    HoldAndReviewEntry ..> ladder : rung = position(rung_name)
```

## Reading the diagrams

- **What a rung is** (diagram 1): `rungs.LADDER` holds four `RungPolicy` subclasses. Each one names its assessor and overrides at most one hook. A hook returns a `Hold` instruction or `None`; it never acts.
- **Assessors** (diagram 1) know nothing about rungs. They implement `RefundAssessor`, a callable that takes an order and a reason (`__call__` in the code) and returns a `RefundAssessment`.
- **Which rung is active** (diagram 1): `ladder` reads `LADDER`'s order and names, the `ORDERMASTER_ASSESSOR` setting, and the downward-only override, and returns `active_policy()`.
- **Who acts** (diagram 2): `service.process_refund_request` reads the policy once (step 1). It calls the policy's `before_judging` hook (step 2), gets the assessor for that same policy (step 3), and calls the `after_checks` hook (step 4). It is the only place that holds a request, through `escalation`, or pays, through `order_router.update_status`.
- **Reviewer decisions** (diagram 2) go through `service.approve_entry` and `service.reject_entry`. They are the same on every rung.
- **Not shown:** the compatibility layer in `ladder` (`Rung`, `NAMES`, `set_override(Rung)`), and the guardrail, extraction and retrieval helpers that the pipeline also calls.
