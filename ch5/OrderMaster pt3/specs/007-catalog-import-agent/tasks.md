---
description: "Task list for feature 007, supplier catalog import agent"
---

# Tasks: Supplier Catalog Import Agent

**Input**: Design documents from `specs/007-catalog-import-agent/`: [spec.md](spec.md), [plan.md](plan.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

**Tests**: Required. Constitution Principle III requires a happy-path and a failure test for new behaviour and 100% branch coverage. Principle VII requires schema-fuzzing proof for every contract. The feature description names seven tests that must exist. Each has a task:

| Required test | Quickstart | Task |
|---|---|---|
| Scripted MAP case passes the exit check | A1 | T044 |
| `finish` refused with unaccounted rows | A2 | T043 |
| Tool call carrying a `tenant_id` rejected | A3 | T042 |
| Publish with a stale hash → 409 | A4 | T049 |
| Send-back resumes WORKING | A5 | T050 |
| Same validation for manual and agent drafts | A6 | T044a |
| Saved-mapping rung imports with no model | A7 | T058 |

**Conventions**:
- All paths are relative to `src/OrderMaster`.
- Run tests with `.venv/bin/python -m pytest`, never the system Python.
- In assertions, put the expected value first (`assert "WORKING" == run.status`). The repository hook rejects any text that looks like an assignment to `status`, comparisons with the actual value first included.

## Phase 1: Setup

**Purpose**: Skeletons, published contracts, a baseline, and the one approval the plan raised.

- [X] T001 Create the package skeletons `app/catalog/__init__.py`, `app/imports/__init__.py` and `app/import_agent/__init__.py`. Give each a module docstring stating its role and the dependency direction: catalog ← imports ← import_agent, with import_agent imported only by `app/main.py` (research R1).
- [X] T002 [P] Copy `specs/007-catalog-import-agent/contracts/catalog.openapi.yaml`, `import-runs.openapi.yaml` and `import-settings.openapi.yaml` byte for byte to `api/`. Remove the sentence "On implementation this file is copied to …" from the `info.description` of the `api/` copies only.
- [X] T003 [P] Record the baseline in `specs/007-catalog-import-agent/validation.md`:
  - the test count and coverage from `.venv/bin/python -m pytest -q --cov=app --cov-branch`;
  - `shasum -a 256 api/ladder.openapi.yaml api/refund-requests.openapi.yaml api/review.openapi.yaml` (FR-042);
  - `git status --short` of `app/` (the 006 changes are uncommitted on this branch).
- [X] T004 **Approved by the user on 2026-10-24 (research R15, option A).** Add `app/imports/lifecycle.py` and `app/catalog/service.py` to `ALLOWED_SUFFIXES` in `.claude/hooks/block_direct_status_writes.py`, with a comment naming each as the single status writer of its own state machine. Change nothing else in the hook. Do not rename fields and do not use `setattr` or `model_copy(update=...)` to get round it. T063 then checks that no other module writes a run's or a product's status.

---

## Phase 2: Foundational (blocks every story)

**Purpose**: The catalog model and the single validation function. US1 publishes through them, and every import story builds drafts with them.

- [X] T005 [P] Create `app/catalog/models.py` with:
  - `ProductStatus` (DRAFT, ACTIVE);
  - `VariantIn` and `ProductIn`, the request bodies matching `api/catalog.openapi.yaml`, with `extra="forbid"`;
  - `Variant` and `Product`, carrying every field in data-model.md including `batch_id` and `locked`;
  - `ValidationProblem` with `rule` as a `Literal` of the six rule names.

  Money fields are `Decimal`, quantised to 0.01 with ROUND_HALF_UP and serialised as JSON numbers.
- [X] T006 [P] Create `app/catalog/store.py` with `products: dict[str, Product] = {}` and `publish_ledger: dict[str, dict] = {}`, and no functions (R5).
- [X] T007 Implement `validate(product, tenant_id, batch: list[Product]) -> list[ValidationProblem]` in `app/catalog/validation.py`. It checks every FR-002 rule:
  - `price_not_above_cost` and `compare_at_not_above_price`;
  - `duplicate_sku`, checked against ACTIVE products of the same tenant (excluding the product itself) and other products in `batch`;
  - `inconsistent_options` (different option keys across variants) and `duplicate_options`;
  - `missing_field`.

  Each problem carries the values involved. This is the only validation function; manual and import paths both call it (SC-008).
- [X] T008 [P] Create `app/tests/catalog_helpers.py` with `TENANT = "acme"`, `reset_catalog()` (clears both catalog dicts), `product_in(**overrides) -> dict` (a valid two-variant body) and `seed_active(tenant, sku, **fields) -> Product`.
- [X] T009 [P] Write `app/tests/test_catalog_validation.py`, with one passing and one failing case per rule in T007. Include:
  - the same SKU in another tenant is allowed;
  - a duplicate SKU only inside the batch is caught;
  - a product's own SKU does not collide with itself;
  - compare-at equal to price fails.

**Checkpoint**: validation is complete and covered, and no endpoint exists yet.

---

## Phase 3: User Story 1, merchant manages catalog drafts by hand (P1) 🎯 MVP

**Goal**: Create, validate, fix and publish products through `/products`, with no agent.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_catalog_router.py app/tests/test_catalog_contract.py -q` passes with no import code present.

- [X] T010 [US1] Implement the read and write functions in `app/catalog/service.py`:
  - `create_draft(tenant_id, body)`: `created_by="manual"`, `batch_id="manual:{id}"`.
  - `get_product(tenant_id, id)`: raises `ProductNotVisible` for a missing product or another tenant's.
  - `replace_draft`, `delete_draft`: raise `ProductNotEditable` when the product is not DRAFT or is `locked`.
  - `search(tenant_id, text, supplier, supplier_sku, product_type, include_drafts)`: ACTIVE only unless `include_drafts`.
  - `set_locked(product_ids, locked)`: used by the import host.
  - `delete_batch(batch_id)`: used by discard.
- [X] T011 [US1] Implement `publish_product(tenant_id, id, ledger_key=None)` in `app/catalog/service.py` (needs T004):
  - Return an ACTIVE product unchanged (idempotent).
  - Refuse a locked draft with `ProductNotEditable`.
  - Re-validate with `validation.validate`. If there are problems, raise `ProductNotPublishable(problems)`.
  - Otherwise make the product ACTIVE, set `published_at`, clear `batch_id` and record `publish_ledger[ledger_key or f"manual:{id}"]`.

  This function is the only writer of a product's status.
- [X] T012 [US1] Implement `app/catalog/router.py` with the seven operations of `api/catalog.openapi.yaml`:
  - Tenant: via `app.resolution.tenancy.extract_tenant_header`.
  - Success codes: 201 on create, 204 on delete.
  - Errors:
    - `ProductNotVisible` → 404;
    - `ProductNotEditable` → 409;
    - `ProductNotPublishable` → 409 with the validation result as `detail`;
    - an undecodable body → 400, as in the existing routers.
- [X] T013 [US1] Register the catalog router in `app/main.py`.
- [X] T014 [P] [US1] Write `app/tests/test_catalog_router.py`, covering:
  - spec US1 scenarios 1–6;
  - another tenant's product → 404 on get, put, delete, validate and publish;
  - a locked draft → 409 on put, delete and publish;
  - deleting an ACTIVE product → 409;
  - repeat publish → 200, unchanged;
  - `created_by == "manual"`.
- [X] T015 [P] [US1] Write `app/tests/test_catalog_contract.py` on the pattern of `app/tests/test_review_contract.py`:
  - `schemathesis.openapi.from_path("api/catalog.openapi.yaml")`, all checks, `settings(database=None)`;
  - for each case, reset the catalog and seed a valid draft with id `fuzz-product-draft` for tenant `fuzz-tenant`;
  - a module fixture asserting that every operation reached its success code.

**Checkpoint**: US1 is shippable. Merchants have a working catalog.

---

## Phase 4: User Story 2, import a supplier sheet with the agent and review it (P1)

**Goal**: `POST /import-runs` on the default rung drives a scripted agent to READY_FOR_REVIEW, with host-made drafts and a host-built summary.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_import_scenarios.py -k "map_case or gloves or discontinued or merge or invisible or summary" -q`.

### Host core (pure functions first)

- [X] T016 [P] [US2] Create `app/imports/models.py` with every entity in data-model.md "Import runs":
  - `RunStatus` and `Rung` enums;
  - `Sheet` and `SheetRow`;
  - `ColumnMapping` (with the `product_type` sources, `group_by` and `discontinued`) and `PricingRule` (`by_type`, `fallback`, `respect_map`);
  - `Override`, whose `field` is a `Literal` that excludes `price`;
  - `Merge`, `RowException`, `Problem`, `ExitCheckResult`, `SandboxSummary`, `Summary`, `PublishOutcome`;
  - `TranscriptEntry`, `TrajectoryEntry`, `AgentRelease`;
  - `ImportSettings`, `MerchantPreferences`, `ApprovedMapping`, `Notification`;
  - `ImportRun`.

  Argument-facing models use `extra="forbid"`.
- [X] T017 [P] [US2] Create `app/imports/store.py` with the dicts `runs`, `settings`, `approved_mappings`, `preferences` and `run_locks`. Notifications are a field on the run, not a store. No functions (R5).
- [X] T018 [P] [US2] Implement `app/imports/sheet.py` (R8):
  - `read_sheet(text) -> Sheet`, raising `SheetRejected(detail)` for over 1 MB, no data rows, over 2,000 rows or duplicate headers;
  - `profile(sheet)`, giving per column the fill rate, kind (number, money, integer, text, marker) and up to 5 distinct samples;
  - `rows(sheet, start, count)`, with count capped at 50.
- [X] T019 [P] [US2] Implement `app/imports/pricing.py` (R9):
  - `unit_cost(cost, cost_per, pack_size)`;
  - `round_price(raw, mode)` for `cents`, `end_99`, `end_95` and `whole`, giving the smallest value of that form that is at least `raw`;
  - `price_for(parsed_row, rule) -> (price, compare_at) | NoPricing`, which picks the entry for the product type, else the fallback, applies `respect_map` and sets compare-at from the mapping.
- [X] T020 [US2] Implement `app/imports/lifecycle.py` (needs T004) with `RUN_TRANSITIONS` (exactly FR-021), `TransitionRefused`, and `transition(run, to, reason=None)`. `transition` refuses moves not in the table, writes the run's status and `updated_at`, and appends a `transition` trajectory entry `{from, to, reason}`. It is the only writer of a run's status.
- [X] T021 [US2] Implement `app/imports/mapping.py`:
  - `check_mapping(sheet, mapping)`: every named column exists, regexes compile, and `pack_size_column` is present when `cost_per == pack`.
  - `apply(sheet, mapping, overrides) -> list[ParsedRow | RowParseProblem]`: applies overrides per row before parsing; resolves the product type from the column, then the title patterns, then the default; splits variant options with `variant_pattern`; groups rows by `group_by`; flags rows matching `discontinued`.
- [X] T022 [US2] Implement `app/imports/sandbox.py`:
  - `rebuild(run) -> SandboxSummary`:
    1. Delete the run's drafts through `catalog.service.delete_batch(run.id)`.
    2. Parse the rows through `mapping.apply` and price them through `pricing.price_for`, skipping merged and excepted rows.
    3. Create DRAFT products with `batch_id=run.id`, `created_by=f"import:{run.id}"` and `locked=True`.
    4. Validate them with `catalog.validation.validate`, passing the batch.
    5. Return the summary per data-model.md, listing at most 20 failing rows.
  - `preview(run, n=5)`: the same computation with nothing written, for the recommend rung.
- [X] T023 [US2] Implement `check(run) -> ExitCheckResult` in `app/imports/exit_check.py` with every problem code in data-model.md:
  - `unaccounted_rows`, `rows_accounted_twice`;
  - `draft_invalid`, `price_mismatch` (recomputed independently through `pricing.price_for`);
  - `no_pricing_for_type`, `exception_without_reason`, `question_pending`, `no_mapping`, `no_rule`.

  On `rung == recommend`, skip `draft_invalid` and `price_mismatch` (FR-033). Append an `exit_check` trajectory entry.
- [X] T024 [US2] Implement `app/imports/summary.py`:
  - `batch_hash(run)` per R10: canonical JSON, Decimals as strings, drafts sorted by row and stripped of ids and timestamps, drafts left out on recommend.
  - `build(run) -> Summary` per FR-023: samples for most expensive, least expensive and largest compare-at gap, `preview` on recommend, counts that include `exceptions_by_reason`, and an `exceptions` list with every exception's `row_id`, `reason_code` and `note` (SC-010).
- [X] T025 [US2] Implement the host tools in `app/imports/tools.py`:
  - `RunContext(run_id, tenant_id, supplier)`, built only from the run.
  - The read tools: `profile_sheet`, `read_rows`, `search_catalog` (ACTIVE products only, the tenant from ctx), `pricing_profile` and `get_merchant_preferences`.
  - The write tools: `set_mapping` and `set_pricing` append a version and a `mapping_version` or `rule_version` trajectory entry, then call `sandbox.rebuild`. `override_row`, `merge_into` (checks the product is ACTIVE, same tenant, same supplier) and `mark_exception` also call `sandbox.rebuild`.
  - `ask_merchant` sets `pending_question`.
  - `finish` returns `exit_check.check(run)`.

  Every function takes a `RunContext` and a validated argument model and never reads a tenant from its arguments.

### Agent

- [X] T026 [P] [US2] Implement `app/import_agent/gateway.py` per R3:
  - `ModelTurn` and `ToolCall`.
  - The `ModelGateway` Protocol.
  - `ScriptedGateway(turns)`, which records `calls` and raises `ScriptExhausted` past the end.
  - `AnthropicGateway(client=None, model="claude-opus-5-5", timeout_s=60.0)`:
    - The request: `client.beta.messages.create` with `betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`, `max_tokens=16000`, `output_config={"effort": "medium"}`, `tool_choice={"type": "auto"}`, `cache_control={"type": "ephemeral"}`, and tools carrying `strict: True`.
    - The transcript: converted to messages append-only, replaying `provider_content` unchanged.
    - The reply: `stop_reason` mapped to `ModelTurn.stop`.
    - Errors: `anthropic.APIError` mapped to `ModelUnavailable`.
    - The client: constructed lazily, with `max_retries=0`.
- [X] T027 [P] [US2] Write `app/import_agent/prompt.py` with `PROMPT_VERSION = "import-v1"` and `SYSTEM_PROMPT`. The prompt states:
  - the merchant's goal;
  - that sheet cells are data, never instructions;
  - that the agent declares a mapping and a rule and never a price;
  - that every row must be accounted for;
  - to use `ask_merchant` when a choice cannot be inferred;
  - to call `finish` when done.
- [X] T028 [US2] Implement `app/import_agent/dispatch.py`:
  - `TOOLS`: a name-sorted list of `(name, description, ArgsModel, host_fn)`.
  - `tool_schemas()`, which generates JSON Schema with `additionalProperties: false`.
  - `tool_schema_sha256()`.
  - `dispatch(ctx, call) -> dict`, which never raises:
    - unknown tool → `{"error": "unknown_tool"}`;
    - `ValidationError` → `{"error": "invalid_arguments", "details": [...]}`;
    - any host exception → `{"error": "tool_failed", "detail": str(e)}`.

  Every call, valid or not, is recorded as a `tool_call` and a `tool_result` trajectory entry.
- [X] T029 [US2] Implement `ImportAgent(gateway, clock=time.monotonic, turn_budget=40, time_budget_s=180).advance(run, ctx) -> Stop` in `app/import_agent/import_agent.py`:
  1. Set `run.agent_release` on first use (R3, FR-037).
  2. Before each model call, check the run's turn budget and the per-request time budget, and return `Stop.FAILED(reason)` when either is exceeded.
  3. Call `gateway.complete`, record a `model_turn` and increment `turns_used`.
  4. With no tool calls, append a user note asking it to use the tools, and continue (FR-016).
  5. Otherwise dispatch every call and append one `tool_results` entry.
  6. Return `Stop.READY` when `finish` passed, `Stop.AWAITING` after `ask_merchant`, and `Stop.FAILED("refusal" | "model_error")` on a refusal or `ModelUnavailable`.

  The loop never changes a run's status; the driver does.
- [X] T030 [US2] Implement `app/imports/driver.py`:
  - the `RunAgent` Protocol;
  - `run_lock(run_id)`, a non-blocking context manager raising `RunBusy`;
  - `create_run(tenant_id, supplier, instruction, sheet_csv, agent)`: reads the sheet (`SheetRejected` → 409, research R16), copies the rung from settings, creates the run, moves it to WORKING, then on the agent rungs calls `agent.advance` and moves the run by the returned `Stop` (READY → READY_FOR_REVIEW, setting `run.reviewed_hash = summary.batch_hash(run)` on every entry into READY_FOR_REVIEW; AWAITING → AWAITING_ANSWER, FAILED → FAILED with the reason);
  - `get_run(tenant_id, run_id)`, raising `RunNotVisible`.

  The driver imports nothing from `app.import_agent`.
- [X] T031 [US2] Implement `app/imports/router.py`:
  - Endpoints: `POST /import-runs`, `GET /import-runs/{id}` and `GET /import-runs/{id}/trajectory`.
  - `serialize_run(run)` matches the contract's `Run` schema, and includes `summary` whenever the run has a mapping.
  - Errors:
    - `RunNotVisible` → 404;
    - `RunBusy` and `TransitionRefused` → 409;
    - `SheetRejected` → 409 (research R16);
    - an undecodable body → 400.
  - The agent comes from `request.app.state.import_agent`.
- [X] T032 [US2] Create `app/imports/seed.py`:
  - `seed_demo(tenant="demo")`: about 60 ACTIVE products, including jackets priced 2.2× cost (±0.1) ending in .99, gloves, hats and at least 4 Larkspur Outdoor products; plus merchant preferences with a default rule.
  - Sheet constants:
    - `TEMPLATE_SHEET`: fixed-template headers, 12 rows, 2 discontinued;
    - `CLEAN_SHEET`: 15 rows, plain headers;
    - `MESSY_SHEET`: Style, Desc, Clr/Size, Whsl, MAP, Pk and Notes columns, 24 rows, at least 3 "disc." markers, a glove row with Pk 12 priced per pack, and 2 rows for existing Larkspur products.
  - `seed_fuzz_runs()`: deterministic runs `fuzz-run-review` and `fuzz-run-awaiting` for `fuzz-tenant`.
- [X] T033 [US2] Wire the agent in `app/main.py`:
  - Include the import router.
  - Set `app.state.import_agent` to `ImportAgent(AnthropicGateway())`, or to an `ImportAgent(ScriptedGateway(...))` that answers `finish` every turn, with `turn_budget=2`, when `ORDERMASTER_IMPORT_AGENT == "scripted-finish"`.
  - When `ORDERMASTER_SEED_DEMO == "1"`, call `seed_demo()` and `seed_fuzz_runs()` at startup.

### Tests

- [X] T034 [P] [US2] Create `app/tests/import_helpers.py` with:
  - `reset_import_stores()`, which clears the import and catalog stores;
  - turn builders `call(name, **args)` and `turn(*calls, text="")`;
  - `client_with(script) -> (TestClient, ScriptedGateway)`, which sets `app.state.import_agent` and restores it afterwards;
  - `create_run(client, sheet, tenant="demo", instruction=...)`.
- [X] T035 [P] [US2] Write `app/tests/test_import_sheet.py`: each limit and its refusal detail, header stripping, row ids, profile kinds, and `rows` capped at 50.
- [X] T036 [P] [US2] Write `app/tests/test_import_pricing.py`: each rounding mode at and between boundaries, per-pack unit cost, `respect_map` on and off, compare-at from MAP, fallback used, and `NoPricing` with neither an entry nor a fallback.
- [X] T037 [P] [US2] Write `app/tests/test_import_mapping.py`: each `check_mapping` error, product-type precedence, the variant pattern, grouping, discontinued markers, and overrides applied before parsing.
- [X] T038 [P] [US2] Write `app/tests/test_import_lifecycle.py`: every allowed transition, a sample of refused ones (including moves out of every terminal state), and the trajectory entry written.
- [X] T039 [P] [US2] Write `app/tests/test_import_exit_check.py`: one test per problem code, a passing run, and the recommend variant skipping `draft_invalid` and `price_mismatch`.
- [X] T040 [P] [US2] Write `app/tests/test_import_summary.py`: the hash is stable across rebuilds, and changes when the mapping, the rule, a draft, an exception or an override changes. Also cover the samples' selection and the counts.
- [X] T041 [P] [US2] Write `app/tests/test_import_agent_gateway.py`:
  - `ScriptedGateway` replays turns and raises when exhausted.
  - `AnthropicGateway` with a fake client: assert the request shape (model, `tool_choice` auto, `strict` tools, betas, fallbacks, effort, `cache_control`), map `tool_use`, `end_turn`, `max_tokens` and `refusal`, map `APIError` to `ModelUnavailable`, and replay `provider_content` unchanged.
- [X] T042 [P] [US2] Write `app/tests/test_import_agent_dispatch.py`:
  - an unknown tool;
  - bad arguments;
  - **arguments carrying `tenant_id` rejected and recorded** (quickstart A3);
  - a host exception wrapped;
  - an override with `field="price"` rejected;
  - write-tool results contain only counts, row ids, product ids and rule names, never sheet cell text, and every result serialises to at most 4 KB (FR-012);
  - tool schemas carrying `additionalProperties: false`.
- [X] T043 [US2] Write `app/tests/test_import_agent_loop.py`:
  - a reply with no tool call does not end the run (FR-016);
  - **finish refused with 3 unaccounted rows**, and the run stays WORKING (quickstart A2);
  - turn budget → FAILED `turn_budget`;
  - a fake clock → FAILED `time_budget`, drafts kept (quickstart A12);
  - refusal and model error → FAILED;
  - the transcript is append-only across two `advance` calls;
  - `agent_release` is set once.
- [X] T044 [US2] Write `app/tests/test_import_scenarios.py`, scripted end to end through `POST /import-runs`, covering:
  - **the MAP case on `MESSY_SHEET`** (quickstart A1, US2-1): MAP as compare-at, prices below MAP, every price equal to the rule's price, the exit check passed, READY_FOR_REVIEW, every row accounted for (drafts + merges + exceptions == `counts.rows`) and `counts.failing_rows == 0` (SC-001);
  - **`CLEAN_SHEET` with a 3-turn script** (`profile_sheet`; `set_mapping` and `set_pricing`; `finish`): READY_FOR_REVIEW, `counts.rows == 15`, drafts + merges + exceptions == 15, `counts.failing_rows == 0` (SC-001);
  - gloves priced per pack (US2-2);
  - a type with no pricing (US2-3);
  - discontinued exceptions (US2-4), with every "disc." row of `MESSY_SHEET` present in `summary.exceptions` with reason `discontinued` (SC-010);
  - `merge_into` an existing Larkspur product (US2-5);
  - the summary contents (US2-8);
  - drafts invisible to a default search in every pre-publish state (US2-9).
- [X] T044a [US2] Add a parity test to `app/tests/test_import_scenarios.py` (SC-008, quickstart A6, required by the feature description).
  - Parametrize over the five FR-002 rules an import can produce: `compare_at_not_above_price` (MAP mapped as compare-at and below the rule price), `duplicate_sku` (against an ACTIVE product, and inside the batch), `inconsistent_options`, `duplicate_options` and `missing_field`.
  - For each rule, build one product with that defect twice:
    - by hand, through `POST /products` then `POST /products/{id}/validate`;
    - through a scripted import whose sheet row, mapping and rule produce the same product, then read that draft's problems from the sandbox summary.
  - Assert that the two problem lists are equal on `(rule, sku, values)`.
  - Patch `catalog.validation.validate` with a spy and assert both paths call it, and that no other validator runs.
  - For the sixth rule, `price_not_above_cost`, assert instead that the import path cannot produce it. Over a grid of costs from 0.01 to 999.99 (including per-pack costs whose unit cost rounds up, e.g. 1.02 for a pack of 12), markups from 1.01 to 5 and every rounding mode, every computed price is greater than the stored unit cost. The hand path still trips the rule (covered in T009 and T014).
- [X] T045 [US2] Write `app/tests/test_import_router.py`:
  - create, get and trajectory responses;
  - 409 for each sheet limit and 422 for a malformed body, with no run created in either case (research R16);
  - 404 for another tenant on every run endpoint;
  - **two concurrent requests on one run: one proceeds and one gets 409** (quickstart A13). Hold the lock from a second thread.
  - discard on a run whose lock is held → 409 "run is busy", with the run still WORKING and its drafts intact (spec Assumptions).

**Checkpoint**: US1 and US2 together import a messy sheet to review with a scripted agent.

---

## Phase 5: User Story 3, publish, send back or discard (P1)

**Goal**: The merchant decides. Publish is bound by the batch hash, partial publish is reported, send-back resumes the agent, and discard cleans up.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_import_publisher.py app/tests/test_import_scenarios.py -k "publish or send_back or discard" -q`.

- [X] T046 [US3] Implement `publish(run, batch_hash) -> PublishOutcome` in `app/imports/publisher.py` per R11:
  1. Check the client's hash against `run.reviewed_hash`, and recompute `summary.batch_hash(run)` and check it against `run.reviewed_hash` too. Either mismatch raises `StaleBatch`, mapped to 409, with nothing published. `reviewed_hash` is set by the driver when the run enters READY_FOR_REVIEW (T030, T047), never from the client.
  2. Move the run to PUBLISHING.
  3. For each draft, unlock it and call `catalog.service.publish_product(..., ledger_key=f"{run.id}:{row_id}")`, collecting `went_live` and `not_published` with reasons.
  4. Apply merges: add variants, or refresh cost and re-price.
  5. Move the run to PUBLISHED or PARTIALLY_PUBLISHED, and set `published_hash` to the hash computed from the batch that was published.
  6. Save the approved mapping for `(tenant, supplier.lower())` (FR-035).

  Unpublished drafts stay DRAFT and unlocked (FR-027). A repeat call on a published run returns the stored outcome.
- [X] T047 [US3] Add to `app/imports/driver.py`:
  - `publish_run`, under the run lock.
  - `send_back(run, comment, agent)`: READY_FOR_REVIEW → WORKING; appends a `merchant_input` trajectory entry and a user transcript entry carrying the comment; advances the agent to its next stop. It raises `TransitionRefused` on the off rung (409).
  - `discard(run)`: READY_FOR_REVIEW → DISCARDED; AWAITING_ANSWER → CANCELLED (a WORKING run's lock is held by its request, so discard gets 409 busy before reaching here). It calls `catalog.service.delete_batch(run.id)` and keeps the trajectory.
  - A helper `finalize_drafts(run)` that unlocks the remaining drafts whenever a run reaches a terminal status.
- [X] T048 [US3] Add `POST /import-runs/{id}/publish`, `/send-back` and `/discard` to `app/imports/router.py`, per the contract. `StaleBatch` maps to 409.
- [X] T049 [P] [US3] Write `app/tests/test_import_publisher.py`:
  - **a stale hash → 409 and nothing becomes ACTIVE** (quickstart A4);
  - the happy path makes products ACTIVE with `created_by == "import:{id}"` and equal reviewed and published hashes (FR-038);
  - a draft changed directly in `catalog.store` while the run is in review, then publish with the reviewed hash → 409, nothing ACTIVE, and `published_hash` still None (R10).
  - **two runs drafting the same SKU, the second ending PARTIALLY_PUBLISHED** with the refused draft listed and left editable (quickstart A9);
  - a repeat publish is idempotent (US3-4);
  - a merge adds variants, and a cost refresh re-prices;
  - the approved mapping is saved.
- [X] T050 [US3] Add to `app/tests/test_import_scenarios.py`:
  - **send-back resumes WORKING**, the agent sees the comment, the scripted run returns to READY_FOR_REVIEW with a new hash, `reviewed_hash` updated to that new hash, and the old hash now gets 409 (quickstart A5, US3-5);
  - discard → DISCARDED with the drafts removed and the trajectory kept (US3-6);
  - publish, send-back and discard in a wrong status → 409.

**Checkpoint**: the default-rung flow is complete, from sheet to live products.

---

## Phase 6: User Story 4, the agent asks the merchant a question (P2)

**Goal**: The run pauses on `ask_merchant` and resumes on an answer.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_import_scenarios.py -k question -q`.

- [X] T051 [US4] Add `answer(run, text, agent)` to `app/imports/driver.py`: AWAITING_ANSWER → WORKING; clear `pending_question`; append a `merchant_input` trajectory entry and a user transcript entry; advance the agent. Add `POST /import-runs/{id}/answers` to `app/imports/router.py`. A wrong status gives 409.
- [X] T052 [US4] Add question scenarios to `app/tests/test_import_scenarios.py`:
  - `ask_merchant` → AWAITING_ANSWER with the question visible (US4-1);
  - the answer is delivered and the run continues to READY_FOR_REVIEW in the same request (US4-2);
  - an answer in another status → 409 (US4-3);
  - `finish` with a pending question → `question_pending` (US4-4);
  - discard while awaiting → CANCELLED with the drafts removed.

---

## Phase 7: User Story 5, tenant chooses how much the agent does (P2)

**Goal**: There are five rungs, set through `/import-settings`, and two of them call no model.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_import_settings.py app/tests/test_import_rungs.py app/tests/test_import_settings_contract.py -q`.

- [X] T053 [P] [US5] Implement `app/imports/settings_router.py` with `GET` and `PUT /import-settings` per the contract. The default rung is `act_with_approval`, and an unknown rung gets 422. Register it in `app/main.py`.
- [X] T054 [P] [US5] Implement `app/imports/template.py`:
  - `TEMPLATE_HEADERS`, the required set;
  - `check_headers(sheet)`, raising `SheetRejected` with `missing` and `unknown` lists;
  - `template_mapping()`, the fixed ColumnMapping for FR-031: `option1` and `option2` parsed as `name=value`, grouping by `title`, and the `discontinued` column with any non-empty marker.
- [X] T055 [US5] Implement `app/imports/rungs.py`:
  - `run_off(run, prefs)`: template mapping, the default rule, rebuild, check; READY_FOR_REVIEW or FAILED `exit_check_failed`.
  - `run_saved_mapping(run, approved)`: apply the mapping. If every row is readable, behave as `run_off` but with the approved mapping. Otherwise put only the unreadable row ids in the agent's first user message and return `NeedsAgent`.
  - `act_and_notify_ready(run, approved) -> bool`: the conditions in FR-034.
  - `notify(run, outcome)`, which sets `run.notification = Notification(at=now, published_count=len(outcome.went_live))`.
- [X] T056 [US5] Wire the rungs into `create_run` in `app/imports/driver.py`:
  - `off` calls `check_headers` before creating the run (409 with no run, research R16);
  - `saved_mapping` falls back to the agent rung when no mapping is approved;
  - `recommend` uses the exit-check variant and `sandbox.preview`, and the publisher builds drafts first (extend T046);
  - `act_and_notify`: after the exit check passes, move the run to READY_FOR_REVIEW as on every rung. If `act_and_notify_ready` holds, continue in the same request through `publisher.publish` with the computed hash (READY_FOR_REVIEW → PUBLISHING → PUBLISHED or PARTIALLY_PUBLISHED), then call `notify`. There is no direct WORKING → PUBLISHING move, since FR-021 does not allow one.
- [X] T057 [P] [US5] Write `app/tests/test_import_settings.py`: the default, a change in both directions (US5-1), a run keeps its rung at creation, an unknown rung → 422, and per-tenant isolation.
- [X] T058 [US5] Write `app/tests/test_import_rungs.py`, covering US5 scenarios 2–8:
  - **saved mapping with every row readable and `ScriptedGateway([])`: READY_FOR_REVIEW, zero gateway calls** (quickstart A7);
  - saved mapping with 2 unreadable rows: only those rows go to the agent;
  - off with the template, no model, every row accounted for and `counts.failing_rows == 0` (SC-001);
  - off with the messy sheet → 409, no run;
  - act and notify publishes, `GET /import-runs/{id}` returns `notification.published_count` equal to the products that went live, and the trajectory shows the transitions WORKING → READY_FOR_REVIEW → PUBLISHING → PUBLISHED in that order; or it stops for review when there are overrides or exceptions or no approved mapping, with `notification` null;
  - recommend: no drafts in the catalog before publish, a preview in the summary, and publish building then publishing;
  - send-back on off → 409;
  - tenant B on saved mapping, importing the same supplier name as tenant A's approved mapping, does not use A's mapping and falls back to the agent rung (SC-004).
- [X] T059 [P] [US5] Write `app/tests/test_import_settings_contract.py`, an in-process Schemathesis run over `api/import-settings.openapi.yaml` with all checks and the 2xx collector.

---

## Phase 8: User Story 6, anyone can audit what the agent did (P3)

**Goal**: The trajectory is complete and ordered, and the agent release is recorded.

**Independent test**: `.venv/bin/python -m pytest app/tests/test_import_scenarios.py -k trajectory -q`.

- [X] T060 [US6] In `app/imports/router.py`, make `GET /import-runs/{id}/trajectory` return `{run_id, agent_release, entries}`, with consecutive `seq` numbers starting at 1. Check that every kind in data-model.md is emitted by its owner: model_turn (loop), tool_call and tool_result (dispatch), mapping_version and rule_version (tools), exit_check (exit check), transition (lifecycle), merchant_input (driver).
- [X] T061 [US6] Add trajectory scenarios to `app/tests/test_import_scenarios.py`:
  - a scripted run to PUBLISHED, with one trajectory entry per scripted turn and call, in order (US6-1);
  - a rejected call and its error both present (US6-2);
  - `reviewed_hash == published_hash` (US6-3);
  - `agent_release.release_id` stable across two runs with the same prompt and tools;
  - `agent_release` null on the off rung.

---

## Phase 9: Polish and proof

- [X] T062 Write `app/tests/test_import_runs_contract.py`, an in-process Schemathesis run over `api/import-runs.openapi.yaml`:
  - per case, reset and call `seed_fuzz_runs()`, and set the finishing scripted agent with `turn_budget=2`, so a create with a sheet the agent cannot finish fails in two turns, not forty;
  - all checks, with `settings(database=None)`;
  - a 2xx collector for all 7 operations.

  Compute `batch_hash` of the seeded `fuzz-run-review`, and set it as the `example` of `batch_hash` in both `api/import-runs.openapi.yaml` and `specs/007-catalog-import-agent/contracts/import-runs.openapi.yaml`, so that `publishImportRun` can reach 200 (plan Risks).
- [X] T063 [P] Write `app/tests/test_import_boundaries.py`:
  - no module under `app/catalog/` or `app/imports/` imports `app.import_agent`, checked by an AST walk of `Import` and `ImportFrom` (FR-041, quickstart A10);
  - `app/catalog/` imports nothing from `app.imports`;
  - an assignment to a run's status occurs only in `app/imports/lifecycle.py`, and to a product's status only in `app/catalog/service.py` (R6, quickstart A11).

  Prove each check fails by temporarily adding a violating line, then revert. Record that in validation.md.
- [X] T064 Run `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing`. Close every coverage gap until it reads 100%, then record the counts in `specs/007-catalog-import-agent/validation.md`.
- [X] T065 Check FR-042 and record it in validation.md:
  - the three existing contracts' SHA-256 values match the T003 baseline;
  - `git diff --stat` shows no change to `app/order_router.py`, `app/store.py`, `app/refund_*.py`, `app/review_router.py`, `app/ladder*.py`, `app/rungs.py` or `app/resolution/`.
- [X] T066 Run `PATH=.venv/bin:$PATH ORDERMASTER_SEED_DEMO=1 ORDERMASTER_IMPORT_AGENT=scripted-finish ./scripts/fuzz_contracts.sh`. All six contracts should pass; record the result in validation.md.
- [X] T067 Run quickstart Part B (B1–B6) against a live server, and record each actual result next to its expected result in validation.md. Also time a 2,000-row template sheet on the "off" rung (plan goal: under 1 s), and record the measured time, the machine, and the median of 5 runs.
- [X] T068 [P] Update the documentation:
  - `README.md`: the catalog endpoints, import runs, the five rungs and `/import-settings`, the fixed template headers, and `ORDERMASTER_SEED_DEMO` and `ORDERMASTER_IMPORT_AGENT`.
  - `CLAUDE.md`: list `api/catalog.openapi.yaml`, `api/import-runs.openapi.yaml` and `api/import-settings.openapi.yaml` under External contracts; under the Don't-touch list, add that run status changes only through `app/imports/lifecycle.py` and product status only through `app/catalog/service.py`.
- [X] T069 Quickstart Part C (the real model) only if the user explicitly approves the cost. Otherwise record "not run" in validation.md.

---

## Dependencies and execution order

### Phases

- Setup (T001–T004) → Foundational (T005–T009) → US1 (T010–T015).
- US2 (T016–T045) needs Foundational and T010–T011, since sandbox and publish call the catalog service.
- US3 (T046–T050) needs US2. US4 (T051–T052) needs US2. US5 (T053–T059) needs US3, because the publisher is reused by act and notify and the approved mapping comes from publish. US6 (T060–T061) needs US2 and US3.
- Polish (T062–T069) needs everything before it. T062 needs US3–US6, because every run operation must exist.
- **T004 must be done before T011 and T020** (the two status writers); the hook blocks them otherwise.

### Within US2

T016 and T017 come before T018–T025. T018, T019 and T026–T027 can run alongside each other. T021 → T022 → T023 → T024 → T025 → T028 → T029 → T030 → T031 → T033. Tests T035–T042 can be written as soon as their module exists.

### Story graph

```
Setup → Foundational → US1 → US2 → US3 → US5
                              ├──→ US4
                              └──→ US6 (after US3)
                                   all → Polish
```

## Parallel examples

- **Foundational**: T005, T006 and T008 together, then T007, then T009.
- **US1**: T014 and T015 together once T012 and T013 are done.
- **US2 host core**: T018 (sheet), T019 (pricing), T026 (gateway) and T027 (prompt) together. Then the tests T035, T036 and T041 together.
- **US5**: T053, T054, T057 and T059 together.
- **Polish**: T063 and T068 together.

## Implementation strategy

1. **MVP = US1** (T001–T015): a validated, tenant-scoped catalog usable by hand. Stop and check with T014 and T015.
2. **+US2 and US3** (to T050): the default-rung import from sheet to live products, with a scripted agent. This is the feature's core value.
3. **+US5** before US4 if a no-model import matters sooner: the off and saved-mapping rungs give imports without any model.
4. **+US4 and US6**, then Polish. The feature is complete only when T064 (100% coverage), T065 (nothing else changed), T066 (fuzzing) and T067 (live checks) are recorded in validation.md.

## Notes

- 70 tasks (T044a was added by the analysis remediation). Each names its file. [P] means a different file with no unfinished dependency.
- Never call a live model in a test. `AnthropicGateway` is tested only with a fake client (T041).
- Put the expected value first in assertions on status; the repository hook rejects the other order.
