"""User Story 1: a merchant manages catalog drafts by hand (spec 007 FR-001 to FR-007).

These cover the endpoints' delegation and behaviour. Contract conformance is
proven by schema fuzzing in test_catalog_contract.py (Principle VII).
"""

import pytest
from fastapi.testclient import TestClient

import app.catalog.store as catalog_store
from app.catalog import service
from app.catalog.models import ProductStatus
from app.main import app
from app.tests.catalog_helpers import TENANT, catalog, make_product, product_in, reset_catalog, seed_active

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean():
    reset_catalog()
    yield
    reset_catalog()


def create(**overrides):
    r = catalog(client, "POST", "/products", body=product_in(**overrides))
    assert 201 == r.status_code, r.text
    return r.json()


def test_a_new_product_is_a_valid_manual_draft():
    product = create()
    assert ("DRAFT", "manual", f"manual:{product['id']}") == (product["status"], product["created_by"], product["batch_id"])
    assert 87.99 == product["variants"][0]["price"]
    r = catalog(client, "POST", f"/products/{product['id']}/validate")
    assert {"valid": True, "problems": []} == r.json()


def test_price_at_cost_is_reported_and_publishing_is_refused():
    body = product_in()
    body["variants"][1]["price"] = 40.0
    product = create(**body)

    report = catalog(client, "POST", f"/products/{product['id']}/validate").json()
    refused = catalog(client, "POST", f"/products/{product['id']}/publish")

    assert [("price_not_above_cost", "RS-BLK-L")] == [(p["rule"], p["sku"]) for p in report["problems"]]
    assert 409 == refused.status_code
    assert report == refused.json()["detail"]
    assert "DRAFT" == catalog(client, "GET", f"/products/{product['id']}").json()["status"]


def test_fixing_and_publishing_makes_the_product_visible():
    body = product_in()
    body["variants"][1]["price"] = 40.0
    product = create(**body)
    body["variants"][1]["price"] = 89.99

    replaced = catalog(client, "PUT", f"/products/{product['id']}", body=body)
    before = catalog(client, "GET", "/products", params={"text": "ridge"}).json()
    published = catalog(client, "POST", f"/products/{product['id']}/publish")
    after = catalog(client, "GET", "/products", params={"text": "ridge"}).json()

    assert 200 == replaced.status_code
    assert ([], 200, "ACTIVE") == (before, published.status_code, published.json()["status"])
    assert [product["id"]] == [p["id"] for p in after]
    assert published.json()["batch_id"] is None


def test_publishing_twice_changes_nothing():
    product = create()
    first = catalog(client, "POST", f"/products/{product['id']}/publish").json()
    second = catalog(client, "POST", f"/products/{product['id']}/publish")
    assert (200, first) == (second.status_code, second.json())
    assert {"product_id": product["id"], "outcome": "published", "reason": None} == \
        catalog_store.publish_ledger[f"manual:{product['id']}"]


def test_a_sku_active_in_the_tenant_is_a_duplicate_but_not_in_another_tenant():
    seed_active(sku="RS-BLK-M")
    mine = create()
    theirs = catalog(client, "POST", "/products", tenant="other", body=product_in()).json()

    mine_report = catalog(client, "POST", f"/products/{mine['id']}/validate").json()
    their_report = catalog(client, "POST", f"/products/{theirs['id']}/validate", tenant="other").json()

    assert ["duplicate_sku"] == [p["rule"] for p in mine_report["problems"]]
    assert their_report["valid"]


def test_mixed_option_names_are_inconsistent():
    body = product_in()
    body["variants"][1]["options"] = {"size": "L"}
    product = create(**body)
    report = catalog(client, "POST", f"/products/{product['id']}/validate").json()
    assert ["inconsistent_options"] == [p["rule"] for p in report["problems"]]


def test_drafts_are_found_only_when_asked_for():
    product = create()
    seed_active(sku="X-1", title="Ridge Hat", product_type="hat")
    plain = catalog(client, "GET", "/products").json()
    with_drafts = catalog(client, "GET", "/products", params={"include_drafts": "true"}).json()
    assert ["Ridge Hat"] == [p["title"] for p in plain]
    assert {product["id"]} < {p["id"] for p in with_drafts}


def test_search_filters():
    seed_active(sku="A", title="Down Parka", supplier="Larkspur Outdoor", product_type="jacket")
    seed_active(sku="B", title="Wool Hat", supplier="Fjell", product_type="hat")
    hat = seed_active(sku="C", title="Cap", supplier="Fjell", product_type="hat")
    hat.variants[0].supplier_sku = "FJ-9"

    def titles(**params):
        return [p["title"] for p in catalog(client, "GET", "/products", params=params).json()]

    assert ["Down Parka"] == titles(text="PARKA")
    assert ["Cap", "Wool Hat"] == titles(supplier="fjell")
    assert ["Cap"] == titles(supplier_sku="FJ-9")
    assert ["Cap", "Wool Hat"] == titles(product_type="hat")
    assert [] == titles(text="parka", product_type="hat")


@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None),
    ("PUT", "", product_in()),
    ("DELETE", "", None),
    ("POST", "/validate", None),
    ("POST", "/publish", None),
])
def test_another_tenants_product_is_not_found(method, suffix, body):
    product = create()
    r = catalog(client, method, f"/products/{product['id']}{suffix}", tenant="other", body=body)
    assert 404 == r.status_code


@pytest.mark.parametrize("method,suffix,body", [
    ("PUT", "", product_in()),
    ("DELETE", "", None),
    ("POST", "/publish", None),
])
def test_a_locked_draft_cannot_be_changed_by_hand(method, suffix, body):
    product = create()
    service.set_locked([product["id"]], True)
    r = catalog(client, method, f"/products/{product['id']}{suffix}", body=body)
    assert 409 == r.status_code
    assert ProductStatus.DRAFT == catalog_store.products[product["id"]].status


def test_an_active_product_cannot_be_replaced_or_deleted():
    product = seed_active()
    assert 409 == catalog(client, "PUT", f"/products/{product.id}", body=product_in()).status_code
    assert 409 == catalog(client, "DELETE", f"/products/{product.id}").status_code


def test_a_draft_can_be_deleted():
    product = create()
    assert 204 == catalog(client, "DELETE", f"/products/{product['id']}").status_code
    assert 404 == catalog(client, "GET", f"/products/{product['id']}").status_code


def test_replacing_keeps_identity_and_creation_time():
    product = create()
    created_at = catalog_store.products[product["id"]].created_at
    replaced = catalog(client, "PUT", f"/products/{product['id']}", body=product_in(title="Ridge Shell II")).json()
    assert (product["id"], "Ridge Shell II", "manual") == (replaced["id"], replaced["title"], replaced["created_by"])
    assert created_at == catalog_store.products[product["id"]].created_at


@pytest.mark.parametrize("tenant", [None, "  "])
def test_a_missing_or_blank_tenant_is_malformed(tenant):
    assert 422 == catalog(client, "GET", "/products", tenant=tenant).status_code


@pytest.mark.parametrize("change", [
    {"cost": 0.005},
    {"cost": 0},
    {"price": -1},
    {"sku": ""},
    {"unexpected": 1},
])
def test_malformed_variants_are_refused(change):
    body = product_in()
    body["variants"][0].update(change)
    assert 422 == catalog(client, "POST", "/products", body=body).status_code


def test_a_product_type_must_be_a_slug():
    assert 422 == catalog(client, "POST", "/products", body=product_in(product_type="Rain Jacket")).status_code


def test_store_drafts_and_delete_batch_are_the_import_hosts_entry_points():
    a = make_product(batch_id="run-1")
    b = make_product(batch_id="run-1")
    keep = make_product(batch_id="run-2")
    service.store_drafts([a, b, keep])
    assert {a.id, b.id} == {p.id for p in service.batch("run-1")}
    service.delete_batch("run-1")
    assert [keep.id] == list(catalog_store.products)
    assert TENANT == keep.tenant_id


def test_an_unknown_search_parameter_is_refused():
    r = catalog(client, "GET", "/products", params={"include_draft": "true"})
    assert 422 == r.status_code
    assert "include_draft" in r.json()["detail"]
