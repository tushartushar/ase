"""Contract-conformance proof for POST /orders/{id}/refund (constitution Principle VII).

Fuzzes the endpoint against api/refund.openapi.yaml — the published, binding
contract (Principle VI) — using Schemathesis. This is what proves the
endpoint conforms to its contract; hand-written tests in test_order_router.py
cover internal business logic instead (see the note at the top of that
file's refund-endpoint section).
"""

import schemathesis

from app.main import app as fastapi_app

schema = schemathesis.openapi.from_path("api/refund.openapi.yaml")
schema.app = fastapi_app


@schema.parametrize()
def test_refund_contract(case):
    case.call_and_validate()
