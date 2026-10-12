"""Contract-conformance proof for POST /orders/{id}/refund-requests (Principle VII).

Schemathesis generates every request and validates every response against
api/refund-requests.openapi.yaml. A seeded order, matching the contract's
examples, lets the generated cases reach the 200 and 202 responses as well as
the 404s (research R10). The status-code collector checks that the fuzzing
reached those responses; it makes no claim about conformance itself.

Hypothesis rejects function-scoped fixtures such as ``monkeypatch`` in these
generated tests, so the environment is set and restored inside the body.
"""

import os
from datetime import datetime, timezone

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app.main import app as fastapi_app
from app.resolution.models import ReviewerDecision
from app.tests.refund_helpers import make_order, reset_stores, seed_entry

schema = schemathesis.openapi.from_path("api/refund-requests.openapi.yaml")
schema.app = fastapi_app

# The same checks as `schemathesis run --checks all` in scripts/fuzz_contracts.sh.
# call_and_validate() alone runs only the configured defaults, which do not
# include status-code conformance.
load_all_checks()
ALL_CHECKS = CHECKS.get_all()

# Contract runs must not depend on local state: a stale .hypothesis example
# database from an earlier contract version can trip the filter_too_much
# health check (seen by the 004 spec verification). Seeded generation and
# every check still run.
NO_DATABASE = settings(database=None)

SEEN: dict[str, set[int]] = {}
SUCCESS_STATUS = {"rules": 200, "off": 202, "rejected": 409}

# The contract's Idempotency-Key example. A rejected entry seeded under this
# key lets the examples phase reach the 409 response (spec 004 FR-013a).
REJECTED_KEY = "00000000-0000-4000-8000-000000000409"


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    yield
    # Only modes that actually ran are checked, so `-k` selection stays valid.
    assert all(SUCCESS_STATUS[mode] in codes for mode, codes in SEEN.items()), (
        f"fuzzing never reached the success response for some mode: {SEEN}"
    )


def _run(case, mode, label=None, seed=lambda: None):
    saved = dict(os.environ)
    os.environ["ORDERMASTER_ASSESSOR"] = mode
    try:
        reset_stores()
        make_order("fuzz-order-1", tenant_id="fuzz-tenant")
        seed()
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(label or mode, set()).add(response.status_code)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        reset_stores()


def _rejected_entry():
    seed_entry("fuzz-rejected", order_id="fuzz-order-1", tenant_id="fuzz-tenant", idempotency_key=REJECTED_KEY,
               decision=ReviewerDecision(kind="reject", reason="fuzz", decided_at=datetime.now(timezone.utc)))


@schema.parametrize()
@NO_DATABASE
def test_contract_rules_mode(case):
    _run(case, "rules")


@schema.parametrize()
@NO_DATABASE
def test_contract_off_mode(case):
    _run(case, "off")


@schema.parametrize()
@NO_DATABASE
def test_contract_rejected_replay(case):
    _run(case, "rules", label="rejected", seed=_rejected_entry)
