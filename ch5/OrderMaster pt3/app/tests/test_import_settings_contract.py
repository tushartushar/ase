"""Contract-conformance proof for the import-settings endpoints (Principle VII, spec 007 FR-040)."""

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app.main import app as fastapi_app
from app.tests.import_helpers import reset_import_stores

schema = schemathesis.openapi.from_path("api/import-settings.openapi.yaml")
schema.app = fastapi_app

load_all_checks()
ALL_CHECKS = CHECKS.get_all()
NO_DATABASE = settings(database=None)  # see test_review_contract.py

SEEN: dict[str, set[int]] = {}


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    yield
    assert all(200 in codes for codes in SEEN.values()), f"some operation never reached a 200: {SEEN}"


@schema.parametrize()
@NO_DATABASE
def test_import_settings_contract(case):
    try:
        reset_import_stores()
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(case.operation.label, set()).add(response.status_code)
    finally:
        reset_import_stores()
