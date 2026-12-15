"""Contract-conformance proof for the import-run endpoints (Principle VII, spec 007 FR-040).

Schemathesis generates every request and validates every response against
api/import-runs.openapi.yaml, with all checks. Each case seeds the demo
tenant and two fixed runs whose ids, tenant and batch hash match the
contract's examples, and the app's agent only ever calls finish, with a turn
budget of 2 (research R14). The collector only checks that fuzzing reached
every operation's success code.
"""

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app.main import app as fastapi_app, build_import_agent
from app.imports import seed
from app.tests.import_helpers import reset_import_stores

schema = schemathesis.openapi.from_path("api/import-runs.openapi.yaml")
schema.app = fastapi_app

load_all_checks()
ALL_CHECKS = CHECKS.get_all()
NO_DATABASE = settings(database=None)  # see test_review_contract.py

SUCCESS = {"POST /import-runs": 201}
SEEN: dict[str, set[int]] = {}


@pytest.fixture(scope="module", autouse=True)
def fuzzing_reached_the_success_responses():
    previous = fastapi_app.state.import_agent
    fastapi_app.state.import_agent = build_import_agent({"ORDERMASTER_IMPORT_AGENT": "scripted-finish"})
    yield
    fastapi_app.state.import_agent = previous
    missed = {op: codes for op, codes in SEEN.items() if SUCCESS.get(op, 200) not in codes}
    assert not missed, f"some operation never reached its success code: {missed}"


@schema.parametrize()
@NO_DATABASE
def test_import_runs_contract(case):
    try:
        reset_import_stores()
        seed.seed_demo(seed.FUZZ_TENANT)
        seed.seed_fuzz_runs()
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(case.operation.label, set()).add(response.status_code)
    finally:
        reset_import_stores()
