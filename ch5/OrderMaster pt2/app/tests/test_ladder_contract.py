"""Contract-conformance proof for the ladder endpoints (Principle VII, spec 004 FR-020).

Each case starts from configured `agent` with no override, so every
schema-valid override moves down (200) and the report is deterministic. The
collector only checks that the fuzzing reached the 200 responses.
"""

import os

import pytest
import schemathesis
from hypothesis import settings
from schemathesis.checks import CHECKS, load_all_checks

from app import ladder
from app.main import app as fastapi_app

schema = schemathesis.openapi.from_path("api/ladder.openapi.yaml")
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
def test_ladder_contract(case):
    saved = dict(os.environ)
    os.environ["ORDERMASTER_ASSESSOR"] = "agent"
    try:
        ladder.clear_override()
        response = case.call_and_validate(checks=ALL_CHECKS)
        SEEN.setdefault(case.operation.label, set()).add(response.status_code)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        ladder.clear_override()
