"""Contract-conformance proof for the catalog endpoints (Principle VII, spec 007 FR-040).

Schemathesis generates every request and validates every response against
api/catalog.openapi.yaml, with all checks. Each case seeds a valid draft whose
id and tenant match the contract's examples, so every operation can reach its
success code. The collector only checks that the fuzzing reached them.
"""

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app.catalog import service
from app.catalog.models import ProductIn
from app.main import app as fastapi_app
from app.tests.catalog_helpers import product_in, reset_catalog

schema = schemathesis.openapi.from_path("api/catalog.openapi.yaml")
schema.app = fastapi_app

load_all_checks()
ALL_CHECKS = CHECKS.get_all()
NO_DATABASE = settings(database=None)  # see test_review_contract.py

SUCCESS = {"POST /products": 201, "DELETE /products/{id}": 204}
SEEN: dict[str, set[int]] = {}


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    yield
    missed = {op: codes for op, codes in SEEN.items() if SUCCESS.get(op, 200) not in codes}
    assert not missed, f"some operation never reached its success code: {missed}"


@schema.parametrize()
@NO_DATABASE
def test_catalog_contract(case):
    try:
        reset_catalog()
        draft = service.new_product("fuzz-tenant", ProductIn(**product_in()), created_by="manual",
                                    product_id="fuzz-product-draft")
        service.store_drafts([draft])
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(case.operation.label, set()).add(response.status_code)
    finally:
        reset_catalog()
