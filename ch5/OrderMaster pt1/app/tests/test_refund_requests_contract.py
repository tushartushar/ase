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

import pytest
import schemathesis
from schemathesis.checks import CHECKS, load_all_checks

from app.main import app as fastapi_app
from app.tests.refund_helpers import make_order, reset_stores

schema = schemathesis.openapi.from_path("api/refund-requests.openapi.yaml")
schema.app = fastapi_app

# The same checks as `schemathesis run --checks all` in scripts/fuzz_contracts.sh.
# call_and_validate() alone runs only the configured defaults, which do not
# include status-code conformance.
load_all_checks()
ALL_CHECKS = CHECKS.get_all()

SEEN: dict[str, set[int]] = {}
SUCCESS_STATUS = {"rules": 200, "off": 202}


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    yield
    # Only modes that actually ran are checked, so `-k` selection stays valid.
    assert all(SUCCESS_STATUS[mode] in codes for mode, codes in SEEN.items()), (
        f"fuzzing never reached the success response for some mode: {SEEN}"
    )


def _run(case, mode):
    saved = dict(os.environ)
    os.environ["ORDERMASTER_ASSESSOR"] = mode
    try:
        reset_stores()
        make_order("fuzz-order-1", tenant_id="fuzz-tenant")
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(mode, set()).add(response.status_code)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        reset_stores()


@schema.parametrize()
def test_contract_rules_mode(case):
    _run(case, "rules")


@schema.parametrize()
def test_contract_off_mode(case):
    _run(case, "off")
