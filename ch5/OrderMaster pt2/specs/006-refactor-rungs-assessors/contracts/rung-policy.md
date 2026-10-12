# Internal Interface: RungPolicy

This feature changes no published HTTP contract. `api/refund-requests.openapi.yaml`, `api/review.openapi.yaml` and `api/ladder.openapi.yaml` must be byte-identical before and after (spec SC-002). This file describes the one new *internal* interface: what a developer writes to add a rung.

## Adding a rung

```python
class Shadow(Rules):                      # 1. Subclass a rung, or RungPolicy
    name = "shadow"                       # 2. Identity
    config_values = ("shadow",)           # 3. Configuration value(s)

    def after_checks(self, ctx, decision):  # 4. Override only what differs
        return None                       #    (None = continue to the reply and execution)

LADDER = (KillSwitch(), Rules(), Shadow(), Recommend(), Agent())  # 5. Position
```

Rules a policy must follow:

| Rule | Why |
|---|---|
| Hooks return a `Hold` or `None`, and have no side effects | The pipeline stays the only place that holds or writes (005 ordering guarantee) |
| `assessor()` returns a judgment source, never an action | `RefundAssessment` is "a value, never an action" |
| No policy handles reviewer approval | Approvals run on every rung (004 FR-012) |
| A new hold trigger must be added to the trigger lists and to the published contracts | Triggers are public (004 FR-020) |

## Adding an assessor

Write a function `(order, reason) -> RefundAssessment`, then return it from one policy's `assessor()`. Nothing else changes.

## Pipeline call points (fixed)

| Point | Pipeline step | Hook |
|---|---|---|
| After eligibility, before any screening or judging | after step 4 | `before_judging(ctx)` |
| After authorization, before the reply and execution | after step 12 | `after_checks(ctx, decision)` |

A rung that needs to act anywhere else requires a new call point in the single pipeline template. That is a deliberate edit, never a per-rung copy of the pipeline.
