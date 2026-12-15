"""Contract-conformance proof for the review queue endpoints (Principle VII, spec 004 FR-020).

Schemathesis generates every request and validates every response against
api/review.openapi.yaml, with all checks. Each case seeds a SHIPPED order and
an undecided kill-switch entry whose id and tenant match the contract's
examples, so approve and reject can reach 200. The collector only checks that
the fuzzing reached those responses.
"""

import os

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app.main import app as fastapi_app
from app.tests.refund_helpers import make_order, reset_stores, seed_entry

schema = schemathesis.openapi.from_path("api/review.openapi.yaml")
schema.app = fastapi_app

load_all_checks()
ALL_CHECKS = CHECKS.get_all()

# Contract runs must not depend on local state: a stale .hypothesis example
# database from an earlier contract version can trip the filter_too_much
# health check (seen by the 004 spec verification). Seeded generation and
# every check still run.
NO_DATABASE = settings(database=None)

SEEN: dict[str, set[int]] = {}


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    yield
    assert all(200 in codes for codes in SEEN.values()), f"some operation never reached a 200: {SEEN}"


@schema.parametrize()
@NO_DATABASE
def test_review_contract(case):
    saved = dict(os.environ)
    os.environ["ORDERMASTER_ASSESSOR"] = "off"
    try:
        reset_stores()
        make_order("fuzz-order-1", tenant_id="fuzz-tenant")
        seed_entry("fuzz-entry-1", trigger="kill_switch", order_id="fuzz-order-1", tenant_id="fuzz-tenant")
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(case.operation.label, set()).add(response.status_code)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        reset_stores()
