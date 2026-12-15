"""Shared fixtures for the import-run tests (spec 007). No test calls a live model."""

from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

import app.imports.store as import_store
from app.import_agent.gateway import ScriptedGateway, ToolCall, turn
from app.import_agent.import_agent import ImportAgent
from app.imports import lifecycle, rungs, seed
from app.imports.driver import context
from app.imports.models import ImportRun, MappingIn, PricingIn
from app.imports.sheet import read_sheet
from app.main import app
from app.tests.catalog_helpers import reset_catalog

TENANT = seed.DEMO
INSTRUCTION = ("Add the new products from Larkspur Outdoor's sheet. Price them the way I price my other "
               "jackets, and skip anything they've discontinued.")

_ids = iter(range(1, 10**6))


def reset_import_stores():
    reset_catalog()
    import_store.runs.clear()
    import_store.settings.clear()
    import_store.approved_mappings.clear()
    import_store.preferences.clear()
    import_store.run_locks.clear()


def call(name, **arguments) -> ToolCall:
    return ToolCall(id=f"call-{next(_ids)}", name=name, arguments=arguments)


@contextmanager
def scripted(*turns, **agent_options):
    """A TestClient whose import agent replays `turns`. Yields (client, gateway)."""
    gateway = ScriptedGateway(list(turns))
    previous = app.state.import_agent
    app.state.import_agent = ImportAgent(gateway, **agent_options)
    try:
        yield TestClient(app), gateway
    finally:
        app.state.import_agent = previous


def create_run(client, sheet, tenant=TENANT, supplier=seed.LARKSPUR, instruction=INSTRUCTION):
    return client.post("/import-runs", headers={"X-Tenant-Id": tenant},
                       json={"supplier": supplier, "instruction": instruction, "sheet_csv": sheet})


def act(client, run_id, action, tenant=TENANT, body=None):
    return client.post(f"/import-runs/{run_id}/{action}", headers={"X-Tenant-Id": tenant}, json=body)


def get(client, run_id, tenant=TENANT, suffix=""):
    return client.get(f"/import-runs/{run_id}{suffix}", headers={"X-Tenant-Id": tenant})


def set_rung(client, rung, tenant=TENANT):
    return client.put("/import-settings", headers={"X-Tenant-Id": tenant}, json={"rung": rung})


# --- The agent's decisions for the seed sheets --------------------------------------

MESSY_MAPPING = {
    "sku_template": "{Style}-{colour}-{size}",
    "title_column": "Desc",
    "variant_column": "Clr/Size",
    "variant_pattern": r"(?P<colour>[^/]+?)\s*/\s*(?P<size>.+)",
    "cost_column": "Whsl",
    "cost_per": "pack",
    "pack_size_column": "Pk",
    "map_column": "MAP",
    "compare_at_column": "MAP",
    "supplier_sku_column": "Style",
    "product_type": {"title_patterns": [
        {"pattern": "(?i)jacket|shell|parka|anorak|windbreaker", "type": "jacket"},
        {"pattern": "(?i)glove", "type": "gloves"},
        {"pattern": "(?i)beanie|cap", "type": "hat"},
    ]},
    "group_by": "Style",
    "discontinued": {"column": "Notes", "markers": ["disc."]},
    "assumptions": ["Whsl is the cost of a pack of Pk units.", "MAP is shown as the compare-at price."],
}

MESSY_RULE = {
    "by_type": {"jacket": {"markup": 2.2, "rounding": "end_99"},
                "gloves": {"markup": 2.5, "rounding": "end_99"},
                "hat": {"markup": 2.0, "rounding": "end_99"}},
    "respect_map": False,
    "assumptions": ["Jackets at 2.2x cost ending in .99, as the merchant's other jackets."],
}

CLEAN_MAPPING = {
    "sku_column": "SKU", "title_column": "Product Name", "variant_column": "Variant",
    "variant_pattern": r"(?P<colour>[^/]+?)\s*/\s*(?P<size>.+)", "cost_column": "Cost",
    "supplier_sku_column": "Supplier SKU", "product_type": {"column": "Category"}, "group_by": "Product Name",
}

CLEAN_RULE = {"by_type": {}, "fallback": {"markup": 2.0, "rounding": "end_99"}}


def ridge_shell_id() -> str:
    return next(p.id for p in seed.demo_products() if p.title == "Ridge Shell")


def messy_script():
    """The scripted agent for the MAP case on MESSY_SHEET (quickstart A1)."""
    shell = ridge_shell_id()
    return [
        turn(call("profile_sheet"), call("pricing_profile", product_type="jacket")),
        turn(call("set_mapping", **MESSY_MAPPING), call("set_pricing", **MESSY_RULE)),
        turn(call("merge_into", row_ids=["r23"], product_id=shell, kind="cost_refresh"),
             call("merge_into", row_ids=["r24"], product_id=shell, kind="new_variants")),
        turn(call("finish")),
    ]


def clean_script():
    return [
        turn(call("profile_sheet")),
        turn(call("set_mapping", **CLEAN_MAPPING), call("set_pricing", **CLEAN_RULE)),
        turn(call("finish")),
    ]


def make_run(sheet_text, rung="act_with_approval", tenant=TENANT, supplier=seed.LARKSPUR, run_id=None,
             mapping=None, rule=None):
    """A stored run built without HTTP; mapping and rule are declared as the agent would."""
    now = datetime.now(timezone.utc)
    run = ImportRun(id=run_id or uuid4().hex, tenant_id=tenant, supplier=supplier, instruction=INSTRUCTION,
                    sheet=read_sheet(sheet_text), rung=rung, created_at=now, updated_at=now)
    import_store.runs[run.id] = run
    lifecycle.start(run)
    if mapping is not None:
        rungs.declare(run, MappingIn(**mapping), None if rule is None else PricingIn(**rule))
    return run


def ctx_of(run):
    return context(run)
