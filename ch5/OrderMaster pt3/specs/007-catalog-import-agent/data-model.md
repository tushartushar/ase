# Data Model: Supplier Catalog Import Agent

**Feature**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Research**: [research.md](research.md)

All entities are Pydantic models held in process-local dicts (research R5). Money is `Decimal` quantised to 0.01 (R9). IDs are `uuid4().hex` strings unless stated.

## Catalog (`app/catalog/`)

### Product

| Field | Type | Rules |
|---|---|---|
| `id` | str | Assigned on create |
| `tenant_id` | str | From `X-Tenant-Id`, never from the body |
| `supplier` | str | Non-empty |
| `title` | str | Non-empty |
| `product_type` | str | Non-empty, lower-case slug (e.g. `jacket`, `gloves`) |
| `status` | `DRAFT` \| `ACTIVE` | New products are DRAFT. Only `catalog.service.publish_product` makes one ACTIVE (R15) |
| `variants` | list[Variant] | At least one |
| `created_by` | str | `"manual"`, or `"import:{run_id}"` (FR-006) |
| `batch_id` | str \| None | `"manual:{product_id}"` for hand-made drafts, `run_id` for imported ones. None once ACTIVE |
| `locked` | bool | True while the owning import run is not terminal. Hand edits, deletes and publishes of a locked draft get 409. The catalog does not know about runs: the import host sets and clears this flag, which keeps the dependency one-way (R1) |
| `created_at`, `published_at` | datetime | `published_at` is set on publish |

### Variant

| Field | Type | Rules |
|---|---|---|
| `sku` | str | Non-empty. Unique per tenant among ACTIVE products and within the draft's batch (FR-002) |
| `supplier_sku` | str \| None | |
| `options` | dict[str, str] | Same keys on every variant of a product; no two variants with equal options |
| `cost` | Decimal | Unit cost, > 0 |
| `price` | Decimal | > cost |
| `compare_at` | Decimal \| None | > price when present |

### ValidationProblem

`{product_id, sku | None, rule, values}`, where `rule` is one of `price_not_above_cost`, `compare_at_not_above_price`, `duplicate_sku`, `inconsistent_options`, `duplicate_options`, `missing_field`. A single function, `catalog.validation.validate(product, tenant_id, batch)`, returns the list. Manual and import paths call the same function (FR-002, SC-008).

### PublishLedgerEntry

`{key, product_id, outcome: published | refused, reason | None}`. Keyed by `"manual:{product_id}"` or `"{run_id}:{row_id}"`, so a repeated publish is a no-op (FR-026).

## Import runs (`app/imports/`)

### ImportRun

| Field | Type | Notes |
|---|---|---|
| `id` | str | |
| `tenant_id` | str | |
| `supplier` | str | Free text, matched case-insensitively for approved mappings |
| `instruction` | str | Non-empty |
| `sheet` | Sheet | Parsed at creation (R8) |
| `rung` | Rung | Copied from settings at creation, never changed (FR-030) |
| `status` | RunStatus | Written only by `lifecycle.transition` (R6, R15) |
| `failure_reason` | str \| None | `turn_budget`, `time_budget`, `model_error`, `refusal`, `exit_check_failed` (rungs with no agent) |
| `mapping_versions` | list[ColumnMapping] | Append-only; the last is current |
| `rule_versions` | list[PricingRule] | Append-only; the last is current |
| `overrides` | list[Override] | |
| `merges` | list[Merge] | |
| `exceptions` | list[RowException] | |
| `pending_question` | str \| None | Set by `ask_merchant`, cleared by an answer |
| `comments` | list[{at, text}] | Send-back comments |
| `turns_used` | int | Model turns across all requests; budget 40 (R7) |
| `transcript` | list[TranscriptEntry] | Append-only (R3) |
| `trajectory` | list[TrajectoryEntry] | Append-only (FR-036) |
| `agent_release` | AgentRelease \| None | None on rungs that never call a model |
| `notification` | Notification \| None | Set only when act and notify published the run (FR-034) |
| `reviewed_hash`, `published_hash` | str \| None | FR-038 |
| `publish_outcome` | PublishOutcome \| None | |
| `created_at`, `updated_at` | datetime | |

Drafts are not stored on the run. They are catalog Products with `batch_id == run.id`, and the host rebuilds them after every sandbox write (FR-014).

### RunStatus and transitions (FR-021)

```
WORKING          -> AWAITING_ANSWER | READY_FOR_REVIEW | FAILED | CANCELLED
AWAITING_ANSWER  -> WORKING | CANCELLED
READY_FOR_REVIEW -> PUBLISHING | WORKING | DISCARDED
PUBLISHING       -> PUBLISHED | PARTIALLY_PUBLISHED
```

PUBLISHED, PARTIALLY_PUBLISHED, FAILED, CANCELLED and DISCARDED are terminal. Every transition appends a `transition` trajectory entry with `from`, `to` and `reason`.

| Trigger | From | To |
|---|---|---|
| Create (all rungs) | (new) | WORKING, then driven to its next stop |
| `ask_merchant` | WORKING | AWAITING_ANSWER |
| Answer | AWAITING_ANSWER | WORKING |
| Exit check passes | WORKING | READY_FOR_REVIEW. On act and notify, when FR-034's conditions hold, the same request continues READY_FOR_REVIEW → PUBLISHING → PUBLISHED or PARTIALLY_PUBLISHED, with every transition recorded (R12) |
| Budget, model error, refusal, failed exit check with no agent | WORKING | FAILED |
| Discard | AWAITING_ANSWER | CANCELLED. A discard while a request holds the run's lock gets 409 "run is busy" (R7), so WORKING → CANCELLED stays in the table but is unused |
| Discard | READY_FOR_REVIEW | DISCARDED |
| Send back | READY_FOR_REVIEW | WORKING |
| Publish | READY_FOR_REVIEW | PUBLISHING, then PUBLISHED or PARTIALLY_PUBLISHED |

### Rung

`off` | `saved_mapping` | `recommend` | `act_with_approval` (default) | `act_and_notify`.

### Sheet and SheetRow

`Sheet{headers: list[str], rows: list[SheetRow], byte_size}`, where `SheetRow{row_id: "r1"…, cells: dict[header, str]}`. Limits are 1 MB, 1 to 2,000 rows, and unique headers (R8).

### ColumnMapping (a version)

| Field | Type | Notes |
|---|---|---|
| `version` | int | 1-based within the run |
| `sku_column` | str \| None | Exactly one of `sku_column` and `sku_template` |
| `sku_template` | str \| None | e.g. `{Style}-{colour}-{size}`: placeholders are headers or option names; values are upper-cased with spaces and symbols removed. Needed when a sheet has no SKU column (the messy seed sheet) |
| `title_column` | str | Must name a header |
| `option_columns` | list[str] | Cells written `name=value` (the fixed template's `option1`, `option2`) |
| `variant_column` | str \| None | |
| `variant_pattern` | str \| None | Regex with named groups, e.g. `(?P<colour>[^/]+)/(?P<size>.+)`; group names become option names |
| `cost_column` | str | |
| `cost_per` | `unit` \| `pack` | |
| `pack_size_column` | str \| None | Required when `cost_per == pack`; a blank cell counts as a pack of 1 |
| `map_column`, `compare_at_column` | str \| None | `compare_at_column` may equal `map_column` |
| `supplier_sku_column` | str \| None | |
| `product_type` | `{column?, title_patterns?: list[{pattern, type}], default?}` | At least one source; tried in that order (FR-013a) |
| `group_by` | str \| None | Column whose equal values make variants of one product (e.g. Style); else one product per row |
| `discontinued` | `{column, markers: list[str]}` \| None | Rows whose cell contains a marker (case-insensitive) become `discontinued` exceptions; the marker `*` matches any non-empty cell |
| `assumptions` | list[str] | Shown in the summary |

Every column named must exist in the sheet, and every regex must compile, or `set_mapping` returns an error observation.

### PricingRule (a version)

| Field | Type | Notes |
|---|---|---|
| `version` | int | |
| `by_type` | dict[product_type, {markup: Decimal > 1, rounding: cents \| end_99 \| end_95 \| whole}] | |
| `fallback` | {markup, rounding} \| None | |
| `respect_map` | bool | |
| `assumptions` | list[str] | |

### Override

`{row_id, field, value, reason}`. `field` is one of `title`, `sku`, `supplier_sku`, `cost`, `pack_size`, `options`, `product_type`, `compare_at`. **Never `price`** (FR-013): a schema-level `Literal` excludes it. `reason` must be non-empty.

### Merge

`{row_ids, product_id, kind: new_variants | cost_refresh}`. `product_id` must be an ACTIVE product of the run's tenant and supplier. `cost_refresh` re-prices the matching variant by SKU or supplier SKU from the run's rule.

### RowException

`{row_id, reason_code, note}`, where `reason_code` is one of `discontinued`, `unreadable`, `duplicate_in_sheet`, `out_of_scope`, `merchant_excluded`.

### Accounting rule (exit check, FR-019)

Every `row_id` appears exactly once across three places: the rows of drafts (rows mapped and not excepted or merged), `merges[*].row_ids` and `exceptions[*].row_id`. The exit check returns `ExitCheckResult{passed, problems: list[{code, row_ids?, detail}]}`. The problem codes are:
- `unaccounted_rows`
- `rows_accounted_twice`
- `draft_invalid`
- `price_mismatch`
- `no_pricing_for_type`
- `exception_without_reason`
- `question_pending`
- `no_mapping`
- `no_rule`
- `merge_invalid`: a merged row that cannot be parsed or priced, or a merge whose resulting product would fail catalog validation or cannot apply. The cases are inconsistent option names, a cost refresh with no matching SKU, and a target that is gone or no longer ACTIVE. The sandbox builds the merged product with the same function the publisher uses (`sandbox.merge_variants`), so a merge is checked before review exactly as it is applied at publish. Added in implementation.

`exception_without_reason` is not a runtime check: `RowException.reason_code` is a required `Literal`, so `mark_exception` refuses a call without one before it reaches the run.

On "recommend", the codes `draft_invalid` and `price_mismatch` are not checked (FR-033).

### Summary (FR-023)

`{mapping, rule, assumptions[], counts{rows, drafts, merges, exceptions_by_reason, overrides, failing_rows}, overrides[], exceptions[{row_id, reason_code, note}], samples{most_expensive, least_expensive, largest_compare_at_gap}, preview?[] (recommend only), batch_hash}`. It is built only from the run record and the catalog. Counts are in rows: `drafts + merges + sum(exceptions_by_reason)` equals `rows` when every row is accounted for.

### PublishOutcome

`{went_live: [{row_ids, product_id}], not_published: [{row_ids, reason}], merges_applied: [...]}`.

### TranscriptEntry

`{role: system_note | user | assistant | tool_results, content, provider_content?}`. The agent appends; nothing edits (R3).

### TrajectoryEntry (FR-036)

`{seq, at, kind, data}`, where `kind` is one of `model_turn`, `tool_call`, `tool_result`, `mapping_version`, `rule_version`, `exit_check`, `transition`, `merchant_input`. A rejected tool call is recorded as `tool_call` with `valid: false` and the validation error.

### AgentRelease (FR-037)

`{release_id, model, prompt_version, tool_schema_sha256}`. `release_id` is the first 12 hex characters of SHA-256 over the other three fields.

### ImportSettings

`{tenant_id, rung}`, default `act_with_approval`.

### MerchantPreferences

`{tenant_id, rounding_by_type: dict, markup_by_type: dict, default_rule: PricingRule}`. Seeded; there is no endpoint.

### ApprovedMapping

`{tenant_id, supplier_key (lower-cased), mapping: ColumnMapping, from_run_id, approved_at}`. Written on PUBLISHED or PARTIALLY_PUBLISHED (FR-035).

### Notification

`{at, published_count}`, stored on `ImportRun.notification` (act and notify only, otherwise None) and returned in the run's `notification` field. There is no separate store or list.

## Fixed import template (rung "off", FR-031)

| Header | Required | Meaning |
|---|---|---|
| `sku` | yes | Variant SKU |
| `title` | yes | Product title; equal titles group as variants |
| `product_type` | yes | Slug |
| `option1`, `option2` | no | `name=value`, e.g. `colour=Black` |
| `cost` | yes | Per unit, or per pack when `pack_size` is set |
| `pack_size` | no | Integer ≥ 1 |
| `map` | no | Minimum advertised price |
| `compare_at` | no | |
| `discontinued` | no | Any non-empty value marks the row discontinued |

## Agent (`app/import_agent/`)

### ModelTurn

`{text: str, tool_calls: list[{id, name, arguments: dict}], stop: tool_use | end_turn | max_tokens | refusal, provider_content: Any}`.

### Tools (FR-009)

| Tool | Arguments (extra fields forbidden) | Result |
|---|---|---|
| `profile_sheet` | none | Columns with fill rate, kind and samples; row count |
| `read_rows` | `start: int ≥ 1`, `count: 1..50` | Rows by `row_id` |
| `search_catalog` | `text?`, `supplier?`, `supplier_skus?: list ≤ 50`, `product_type?` | ACTIVE products: `id`, `title`, `type`, SKUs, supplier SKUs |
| `pricing_profile` | `product_type` | Count, median and IQR of price/cost, and the share of each rounding ending, over ACTIVE products |
| `get_merchant_preferences` | none | The tenant's preferences |
| `set_mapping` | ColumnMapping without `version` | Sandbox summary (FR-014) |
| `set_pricing` | PricingRule without `version` | Sandbox summary |
| `override_row` | `row_id`, `field`, `value`, `reason` | Sandbox summary |
| `merge_into` | `row_ids`, `product_id`, `kind` | Sandbox summary |
| `mark_exception` | `row_ids`, `reason_code`, `note?` | Sandbox summary |
| `ask_merchant` | `question` | The run pauses; no result until the answer arrives |
| `finish` | none | `{passed: true}` (the run stops), or the problems (FR-020) |

Sandbox summary: `{rows, parsed, drafts, merges, exceptions, overrides, failing: [{row_id, problems}] (first 20), failing_count}`.
