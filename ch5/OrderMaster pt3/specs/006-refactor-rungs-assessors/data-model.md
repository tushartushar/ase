# Data Model: Refactor Rungs and Assessors

**Feature**: [spec.md](spec.md) | **Research**: [research.md](research.md)

No stored order data changes. There is one internal field change on held entries (R6), and no published contract changes.

## RungPolicy (new, `app/rungs.py`)

| Member | Type | Rule |
|---|---|---|
| `name` | str | Unique. This is the rung's identity, independent of its position |
| `config_values` | tuple[str, ...] | `ORDERMASTER_ASSESSOR` values that select this rung. Unset selects `rules` |
| `assessor()` | Optional[RefundAssessor] | `None` only for a rung that holds before judging |
| `before_judging(ctx)` | Optional[Hold] | Called after eligibility (pipeline step 4). The default is `None` |
| `after_checks(ctx, decision)` | Optional[Hold] | Called after authorization (pipeline step 12), before the reply. The default is `None` |

The four rungs, as defined in `LADDER` from bottom to top:

| Position | Policy | `name` | `config_values` | `assessor()` | Hook it overrides |
|---|---|---|---|---|---|
| 1 | `KillSwitch` | `kill_switch` | `off` | `None` | `before_judging`: returns a `kill_switch` hold with the message, caption and `suspected_injection` |
| 2 | `Rules` | `rules` | `rules`, or unset | `rule_based_assessor()` | none |
| 3 | `Recommend` | `recommend` | `recommend` | `agent_assessor()` | `after_checks`: returns a `recommendation` hold with the `Recommendation` |
| 4 | `Agent` | `agent` | `agent` | `agent_assessor()` | none |

An unrecognised configured value resolves to position 1 (fail closed).

## Hold (new)

A frozen instruction from a policy hook to the pipeline.

| Field | Type |
|---|---|
| `trigger` | `"kill_switch"` or `"recommendation"` (or another existing trigger value) |
| `payload` | dict |
| `extras` | dict, forwarded to `escalate`: `suspected_injection`, `recommendation` |

## RequestContext (new)

A frozen record of what a policy hook may read: `order`, `message`, `caption`.

## HoldAndReviewEntry (changed)

| Field | Before | After |
|---|---|---|
| `rung` | stored `Optional[int]` | **read-only property**, `ladder.position(rung_name)` |
| `rung_name` | not present | stored `Optional[str]`, set by the pipeline from `policy.name` |

## Ladder state (changed representation)

| Field | Before | After |
|---|---|---|
| override | `Optional[Rung]` | `Optional[str]`, a rung name |
| order | `Rung` IntEnum values | the index in `rungs.LADDER` (plus 1) |

`Rung` stays available as an IntEnum generated from the default `LADDER`, for compatibility.
