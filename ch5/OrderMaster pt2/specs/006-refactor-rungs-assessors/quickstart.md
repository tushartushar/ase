# Quickstart: Validating the Rung and Assessor Refactor

**Feature**: [spec.md](spec.md) | **Interface**: [contracts/rung-policy.md](contracts/rung-policy.md) | **Baseline**: [research.md](research.md#baseline)

Run every command from `src/OrderMaster`. Record each result, with the commit, in `validation.md`.

## 1. Behaviour unchanged (FR-001, SC-001, SC-002)

```bash
.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing -p no:cacheprovider
shasum -a 256 api/*.yaml
.venv/bin/python -m pytest -q -p no:cacheprovider app/tests/test_refund_requests_contract.py app/tests/test_review_contract.py app/tests/test_ladder_contract.py --hypothesis-seed=20261010
PATH=.venv/bin:$PATH ./scripts/fuzz_contracts.sh
git diff --diff-filter=M f877310 -- app/tests | grep -E '^[-+]\s*assert' || echo "no assertion lines changed"
```

Expected:
- All tests pass with 100% branch coverage. That is 330 plus the new extensibility and policy tests.
- The three contract hashes equal the baseline.
- The contract proofs and the live fuzz pass.
- The `git diff` command prints "no assertion lines changed" for tests that existed before this feature. Set-up lines, such as the six `get_assessor` patches, may change.

## 2. One place per rung, none in the pipeline (FR-003, SC-004, SC-005)

```bash
grep -n "Rung\." app/resolution/service.py || echo "pipeline has no rung references"
```

Then read each policy class in `app/rungs.py`. Each must state its name, configuration value(s), assessor, and any hook it overrides, in at most 25 lines excluding comments.

## 3. Easy to extend (FR-007, FR-008, SC-003)

```bash
.venv/bin/python -m pytest -q -p no:cacheprovider app/tests/test_extensibility.py -v
```

Expected:
- The throwaway assessor is used after one policy reference changes.
- The throwaway `shadow` rung, inserted between `rules` and `recommend`, refunds a request. Existing entries keep their names, and positions shift as Clarification Q2 accepted.
- The upward override is still refused.

## 4. Live spot-check (optional)

Repeat 004 quickstart rows 4a–4m against `uvicorn app.main:app --port 8000`. The results must be identical to the ones recorded in `specs/004-refund-allocation-ladder/validation.md`.
