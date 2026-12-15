# Research: Supplier Catalog Import Agent

**Feature**: [spec.md](spec.md) | **Date**: 2026-10-24 | **Code baseline**: branch `007-catalog-import-agent`, which carries feature 006 uncommitted on top of commit `f877310`

The spec has no open clarification markers. The Technical Context in [plan.md](plan.md) had seven open technical choices. Each is settled below as a decision with its rationale and the alternatives rejected. R1 to R5 shape the module layout; R6 to R15 settle behaviour the spec left to planning.

## R1. Module layout: three packages, one direction of dependency

**Decision**:
- `app/catalog/` holds products, validation, search and manual publishing. It knows nothing about imports.
- `app/imports/` is the host side of an import run: the sheet reader, mapping and pricing application, lifecycle, sandbox tools, exit check, summary and batch hash, publisher, tenant settings and routers. It imports `app/catalog/`.
- `app/import_agent/` holds the loop, the model gateway, the prompt and tool dispatch. It imports `app/imports/` and `app/catalog/`. Nothing imports it except `app/main.py`.

**Rationale**: FR-041 ("host modules must not import the agent module"). The tool *implementations* are host functions in `app/imports/tools.py` because they read and write host state. The agent package only maps a model's tool call onto them and records the trajectory.

**Alternatives considered**:
- A single `app/imports/` package with an `agent.py` module inside it. Rejected, because the import rule would then be a convention inside one package rather than a package boundary a test can check.
- Putting the tools in the agent package. Rejected, because the "off" and "saved mapping" rungs run the same host logic with no agent, so that logic must live in the host.

## R2. How a host endpoint drives the agent without importing it

**Decision**: The host defines a protocol, `RunAgent`, in `app/imports/driver.py`, with the method `advance(run, ctx) -> Stop`. It advances a WORKING run until it stops and reports how it stopped; the driver applies the `Stop`. `ImportAgent` inherits from `RunAgent` explicitly, so the conformance is visible in the source. `app/main.py` constructs the real agent (with `AnthropicGateway`) and stores it on `app.state.import_agent`, and the import router reads it from `request.app.state`. Tests replace it with an agent built on `ScriptedGateway`.

**Rationale**: The composition root is the only place that knows both sides, so the boundary in R1 holds and the dependency points one way. This uses no global registry, and tests swap the agent per test without monkeypatching modules.

**Alternatives considered**:
- A FastAPI `Depends` provider defined in the agent package. Rejected, because the host router would then import it.
- A module-level setter in the host. Rejected, because hidden global state leaks between tests.

## R3. The model gateway and the Anthropic implementation

**Decision**: `ModelGateway.complete(system, transcript, tools) -> ModelTurn(text, tool_calls, stop, provider_content)` is a `Protocol` in `app/import_agent/gateway.py`. It has two implementations.

`AnthropicGateway` makes one non-streaming `client.messages.create` call per turn, configured as follows.

| Setting | Value | Reason |
|---|---|---|
| Model | `claude-opus-5-5` | The current default model. The refund agent's `claude-sonnet-5` is left unchanged, since that is out of scope (FR-042) |
| `max_tokens` | 16000 | Non-streaming default |
| `output_config.effort` | `medium`, set explicitly | Opus 5.5's default, written down so it is recorded in the agent release |
| `thinking` | omitted | It is always on for this model |
| `tool_choice` | `auto` | Forced tool choice returns a 400 on Opus 5.5 |
| Tool definitions | `strict: true` and `additionalProperties: false` on every tool | Keeps arguments schema-valid |
| Prompt caching | top-level `cache_control: {"type": "ephemeral"}` | The system prompt and the tool list are fixed and in a deterministic order, so they form a cacheable prefix |
| Client | `timeout=60.0`, `max_retries=0` | The merchant is waiting on the request. The wall-clock budget is in R7 |

Refusals: requests carry the server-side `fallbacks: "default"` parameter with beta `server-side-fallback-2026-07-01`, through `client.beta.messages.create`. A final `stop_reason == "refusal"` becomes `ModelTurn(stop="refusal")`, and the run becomes FAILED with that reason.

`ScriptedGateway(turns)` replays a fixed list of `ModelTurn`s, records each call it received, and raises `ScriptExhausted` when called past the end. `ScriptedGateway([])` is the gateway that "fails if called" in the saved-mapping test (SC-006).

**Thinking blocks and append-only history**: On Opus 5.5, thinking blocks must be passed back unchanged, and editing earlier turns invalidates them. So `ModelTurn.provider_content` carries the provider's raw assistant content. The transcript only ever grows, and every entry is appended and never rewritten. This also holds across a send-back or an answer, which append a new user message. `ScriptedGateway` leaves `provider_content` empty.

**Rationale**: FR-018. A hand-written loop is what the description asks for. The Messages API manual loop pattern fits it exactly, with tool calls in `tool_use` blocks and results returned as `tool_result` blocks in one user message.

**Coverage without a live model (SC-009)**: `AnthropicGateway` takes its client as a constructor argument. Its tests pass a fake client object that returns canned responses or raises `anthropic` error types, the same approach `test_agent_assessor.py` takes with `call_model`.

**Alternatives considered**:
- The SDK's beta tool runner. Rejected, because the description asks for a hand-written loop, and the exit check and turn budget need control the runner would hide.
- Reusing `refund_assessors.call_model`. Rejected, because it is text-only, with no tools, and has a 400-token cap.

## R4. Tool argument validation and the tenant rule

**Decision**: Each tool's arguments are a Pydantic model with `model_config = ConfigDict(extra="forbid")`. The JSON Schema sent to the model is generated from the same model. Dispatch validates the raw arguments, so a call naming `tenant_id`, or any other unknown field, fails validation and the agent receives `{"error": "invalid_arguments", "details": [...]}`. The tenant is read only from `RunContext`, which the host builds from the run record.

**Rationale**: FR-011 and the required test "tool call carrying a tenant_id rejected". `strict: true` makes such a call unlikely from the real model. The host check is still required, because the scripted test and any provider bug must be stopped by the host and not by the provider.

## R5. Where state lives

**Decision**: New in-memory dicts in two modules, following the precedent of `app/resolution/store.py`:
- `app/catalog/store.py` holds `products` (keyed by id) and a publish ledger keyed by idempotency key.
- `app/imports/store.py` holds `runs`, `settings`, `approved_mappings` and `preferences`. Notifications live on the run itself (FR-034).

Neither module has methods; they are plain dicts and lists.

**Rationale**: Principle V and the constitution reading in spec Clarifications. Keeping each package's state next to it keeps `app/store.py` (orders) unchanged (FR-042).

**Alternatives considered**: Adding the dicts to `app/store.py`. Rejected, because it couples orders to two unrelated packages.

## R6. One transition function for runs

**Decision**: `app/imports/lifecycle.py` holds `RUN_TRANSITIONS: dict[RunStatus, set[RunStatus]]`, a copy of FR-021, and `transition(run, to, reason=None)`. That function is the only code that writes a run's status, and it appends a `transition` entry to the trajectory. A disallowed move raises `TransitionRefused`, which routers map to 409. A test walks the AST of `app/` and checks that an assignment to a run's status attribute appears only in `lifecycle.py`, mirroring Principle I for orders.

**Rationale**: The description says the lifecycle should work "like orders". The order state machine's single enforcement point is the pattern.

## R7. Turn budget, wall-clock budget and concurrent requests

**Decision**:
- **Turn budget**: 40 model turns per run (FR-017), counted across all requests for the run. Exceeding it moves the run to FAILED with reason `turn_budget`.
- **Wall-clock budget**: 180 seconds per request. The loop checks an injected clock before each model call. Exceeding the budget moves the run to FAILED with reason `time_budget`, with drafts kept. A run whose request was cut off cannot otherwise be resumed, because there is no "continue" endpoint.
- **One request per run at a time**: each run has a `threading.Lock`, kept in a dict beside the runs. A request that cannot take the lock at once gets 409 "run is busy". Nothing blocks behind a long model loop.

**Rationale**: Each request drives the run synchronously to its next stop (no background jobs). The longest possible request has to be bounded and stated: 40 turns at a 60-second timeout per call is far too long to wait on. FastAPI runs sync endpoints in a thread pool, so two requests on one run can overlap, which is the same problem `_review_lock` solved in 004.

**Alternatives considered**:
- A "continue" endpoint for runs cut off by time. Rejected, because the spec's endpoint list is fixed and a FAILED run keeps its drafts for inspection anyway.
- Blocking on the lock. Rejected, because a second request could wait minutes.

## R8. Reading the sheet

**Decision**: The sheet is read with `csv.reader` over `io.StringIO(text)`. The first non-empty row is the header, and header cells are stripped. Limits are checked when the run is created and fail with 422: at most 1 MB of text, at most 2,000 data rows, at least one data row, and no duplicate header names. Each row gets a stable `row_id` (`r{n}`, 1-based over data rows).

`profile_sheet` returns, per column: the header, the share of non-empty cells, an inferred kind (`number`, `money`, `integer`, `text`, `marker`), up to five distinct sample values, and the row count. `read_rows(start, count)` returns at most 50 rows by `row_id`.

**Rationale**: The description fixes CSV text in the request body and no file storage. The standard library needs no new dependency.

## R9. Pricing arithmetic

**Decision**: All money is `Decimal`, quantised to 0.01 with `ROUND_HALF_UP` and stored as numbers in JSON.

- `unit_cost = cost / pack_size` when the mapping says cost is per pack, otherwise `cost`. It is quantised to 0.01 **before** the markup is applied, and the quantised value is both the one stored on the variant and the one priced. Since markup > 1 and rounding only goes up, the computed price is always greater than the stored cost, so the import path can never produce `price_not_above_cost`. Validation still checks it, as a defence (tasks T044a). If the unquantised cost were priced instead, a unit cost such as 0.085 (1.02 per pack of 12) would be stored as 0.09 and could be priced at 0.09.
- `raw = unit_cost × markup`, where markup is the rule's entry for the row's product type, or the fallback (FR-013a).
- Rounding modes, each giving the smallest value that is at least `raw` and of the stated form: `cents` (no change beyond 0.01), `end_99` (x.99), `end_95` (x.95), `whole` (x.00).
- With `respect_map` and a mapped MAP: `price = max(price, MAP)`.
- Compare-at is the mapped compare-at column, or MAP when the mapping maps MAP as compare-at.

A variant stores its unit cost as `cost`. Validation (FR-002) compares price with unit cost.

**Rationale**: Each draft's price must be a pure function of the row, the mapping and the rule, so the exit check can recompute it exactly (FR-019). Rounding up keeps a rounded price at or above the raw markup.

## R10. Batch hash

**Decision**: SHA-256 over canonical JSON (`sort_keys=True`, `separators=(",", ":")`, Decimals as strings) of: the mapping version, the rule version, drafts sorted by `row_id` (fields only, no timestamps or ids), merges, overrides and exceptions. On "recommend" (FR-024) the drafts are left out, because they are determined by the rest. The host sets `reviewed_hash` when the run enters READY_FOR_REVIEW: it is the hash in that summary, and it is set again on each later entry after a send-back. In READY_FOR_REVIEW the drafts are locked and no agent runs, so the batch cannot change and the hash needs no refreshing. Publishing checks the client's hash against `reviewed_hash`, then recomputes the hash of the current batch and checks it too; either mismatch is 409 with nothing published (FR-025). `published_hash` is computed from the batch actually published. The FR-038 test therefore compares two independently computed values.

**Rationale**: A fingerprint must change when any input to publishing changes, and must not change for a cosmetic reason such as a timestamp.

## R11. Publishing and partial publish

**Decision**: `publish(run, batch_hash)` does the following, in order:
1. Takes the run lock.
2. Checks the client's hash against `reviewed_hash`, and the recomputed hash of the current batch against `reviewed_hash`; either mismatch is 409 (R10).
3. Moves the run to PUBLISHING.
4. On "recommend", builds the drafts.
5. Re-validates each draft against the *current* ACTIVE catalog.
6. Publishes each valid draft, and applies each merge, under the idempotency key `"{run_id}:{row_id}"` recorded in the catalog's publish ledger.
7. Moves the run to PUBLISHED, or to PARTIALLY_PUBLISHED with `went_live` and `not_published` lists (each with reasons).
8. Saves the run's mapping as the approved mapping for that supplier (FR-035).

A repeat publish of a run already PUBLISHED or PARTIALLY_PUBLISHED returns the stored outcome with 200, and its ledger keys make re-publishing a no-op.

**Rationale**: FR-026 and FR-027, and scenario US3-4. The cross-batch SKU conflict in the spec's Edge Cases is the realistic way to fail midway in an in-memory system, and the quickstart reproduces it.

## R12. Ladder rungs without a model

**Decision**:
- **off**: `app/imports/template.py` checks the headers against the fixed template (FR-031) at creation. A mismatch is 422, with `missing` and `unknown` header lists. The host builds a fixed mapping and the tenant's default rule from preferences, then runs the same exit check. On success the run moves to READY_FOR_REVIEW. On failure it moves to FAILED with the problems listed, since there is no agent to fix them.
- **saved mapping**: The supplier's approved mapping is applied. Rows it cannot read are those whose required fields fail to parse. If there are none, the run goes as "off" does. If there are some, the agent is started with a first user message naming only those rows, and the mapping and rule are already set.
- **act and notify**: After the exit check passes, the host checks three conditions: an approved mapping exists and was used unchanged, there are no overrides, and there are no exceptions. The run always moves to READY_FOR_REVIEW first, as on every rung. If all three conditions hold, the same request then publishes through the same publisher, so the run goes READY_FOR_REVIEW → PUBLISHING → PUBLISHED or PARTIALLY_PUBLISHED with no new transition in FR-021, and records a notification. Otherwise the run stops at READY_FOR_REVIEW. The trajectory shows both transitions, so an audit can see that no human reviewed the batch.

**Rationale**: FR-030 to FR-035. Every rung uses the same exit check and publisher, so the rungs differ only in who supplies the mapping and rule and whether a human gate exists, as with the refund ladder's rung policies.

## R13. Status codes

| Situation | Code |
|---|---|
| Malformed body or headers, unknown rung | 422 |
| A well-formed sheet the host cannot use: limits, unnamed or duplicate headers, template mismatch, no default rule on "off" (R16) | 409 |
| Undecodable JSON body | 400 (declared in contracts, as in 004 R13) |
| Missing, or another tenant's, run or product | 404 |
| Action not allowed in the current run status, stale batch hash, run busy, publishing an invalid draft by hand | 409 |

**Rationale**: These are the same meanings 004 and 005 settled. 409 means "refused because of current state" and 422 means "the request itself is malformed", which keeps schema fuzzing's positive-data checks honest (004 R12).

## R14. Contract fuzzing with stateful resources

**Decision**: There are three contract files: `api/catalog.openapi.yaml`, `api/import-runs.openapi.yaml` and `api/import-settings.openapi.yaml`, each with an in-process Schemathesis test per the 005 and 006 pattern (`checks=CHECKS.get_all()`, `settings(database=None)`). The import-runs test seeds runs in fixed states with fixed ids (`fuzz-run-review`, `fuzz-run-awaiting`, ...), which match the contract's path examples, and the app uses an agent on `ScriptedGateway` that answers `finish` at once. With that, every operation can reach its success code, and a collector asserts that it did. `scripts/fuzz_contracts.sh` already fuzzes every `api/*.openapi.yaml` against a live server.

**Rationale**: Principle VII. Lessons from 004 and 005: fuzzing never reached 2xx without seeded data, and a stale hypothesis database caused false health-check failures.

**Live fuzzing caveat**: With no seed and no agent stub, a live server returns 404 or 409 for most run operations. To reach success responses, the live script needs `ORDERMASTER_SEED_DEMO=1`, which seeds the demo tenant and the fuzz runs, and `ORDERMASTER_IMPORT_AGENT=scripted-finish`, which makes `app/main.py` install the finishing scripted agent. This is the only behaviour those two variables change.

## R15. The repository hook that guards order status (needs the user's decision)

**Finding**: `.claude/hooks/block_direct_status_writes.py` rejects any file write that contains an assignment to a `status` attribute, except in `app/order_router.py`. The rule exists for orders (Principle I). The run lifecycle's single transition function (R6) must write a run's status, and the hook will block that in `app/imports/lifecycle.py`. It will also block the catalog code that makes a product ACTIVE.

**Decision (approved by the user on 2026-10-24, option A)**: Add `app/imports/lifecycle.py` and `app/catalog/service.py` to the hook's `ALLOWED_SUFFIXES`, in the same change that creates them. Each of them is the single enforcement point for its own state machine, as `app/order_router.py` is for orders. The AST tests in R6 and in the catalog tests then check that no other module writes those fields. The hook also matches this text in documents, so these spec files describe the assignment in words.

**Rationale**: The hook enforces the "one place changes status" rule, and the new state machines follow the same rule. Renaming the field to dodge the pattern, or writing it through `setattr`, would defeat a guard the user put in place on purpose.

**Alternatives considered**:
- Naming the fields `state`. Rejected: it obeys the hook's text while defeating its purpose, and it splits the vocabulary from orders.
- Leaving the hook unchanged and asking at implementation time. Rejected: the plan should surface the conflict now.

## R16. Deviation found during implementation: an unusable sheet is 409, not 422

**What happened**: R8, R12 and R13 planned 422 for a sheet outside the limits and for a template mismatch on "off". In T062, the import-runs contract fuzz failed Schemathesis's `positive_data_acceptance` check. The request `{"sheet_csv": "00", ...}` is schema-valid, but `00` is a header with no rows, and the API answered 422. JSON Schema cannot express "at least one data row", "no duplicate headers" or "follows the template", so any limit the host enforces looks to the fuzzer like a valid request refused.

**Decision (the user's, 2026-10-25)**: Return 409 with the reason, and create no run, as feature 004 did for its state-dependent refusals (004 R12). 422 stays for malformed requests. Contract (both copies), spec (FR-031, US5 scenario 4, Edge Cases, Assumptions and a Clarifications entry), quickstart B2 and the tests changed together.

**Alternatives offered**: 201 with a FAILED run (an audit record, but it contradicts "no run is created"); keeping 422 and letting the fuzz check accept it for this one operation (a weaker proof for exactly this case).

## R17. Implementation notes (2026-10-25): changes to decisions above

Each of these was found or decided while implementing. All are covered by tests.

- **R3, the request to the provider**: the gateway calls plain `client.messages.create`. The fallback beta header goes in `extra_headers`; `fallbacks`, `output_config` and `cache_control` go in `extra_body`. Every SDK version passes those through, whereas named arguments would fail on an SDK that predates them. Tools are sent without `strict: true`, because strict mode's schema requirements could not be checked without a live call, and a schema it refused would fail every real run. Unknown fields are still refused, by the host (R4), and every tool schema still says `additionalProperties: false`. None of this was exercised against the live API (quickstart Part C, not run).
- **Mapping**: the messy seed sheet has no SKU column and the fixed template has two `name=value` option columns, so `ColumnMapping` gained `sku_template` and `option_columns`. A `*` discontinued marker matches any non-empty cell, and a blank pack size is one unit (data-model.md).
- **Catalog contract**: schema fuzzing found two defects, now fixed. Money had no upper bound, and `1e26` crashed the cents check: `Money` now has `maximum: 1000000` in the contract and `le=1_000_000` in the model. Unknown search parameters were silently ignored: `GET /products` now refuses them with 422, so a typo such as `include_draft=true` cannot change results unnoticed. Publishing a locked draft returns 409 with a message, and the contract documents both 409 shapes.
- **Live stateful fuzzing**: it found a 500. A bare carriage return inside an unquoted CSV field made `csv` raise. The sheet is now read with universal newlines, and any remaining `csv.Error` is a 409 unusable sheet. It also found that Schemathesis 4.24's link inference fills `X-Tenant-Id` from a product's `id`. The catalog and import-runs contracts now declare explicit `links`, and `scripts/fuzz_contracts.sh` turns inference off for contracts that declare links (`scripts/explicit-links.schemathesis.toml`). The existing contracts still use inference, as before.
- **Seed size**: the demo catalog has 60 products: 24 jackets, and 12 each of gloves, hats and bags.
- **After the real-model run** (validation.md, Part C):
  - Merges are validated in the sandbox, not only at publish (data-model.md, `merge_invalid`). Before this, the exit check passed a batch whose Black/XL merge would have been refused at publish.
  - A failed model call is recorded as `model_error: <ErrorType> (<status>)`, so a rejected key is told apart from an outage.

