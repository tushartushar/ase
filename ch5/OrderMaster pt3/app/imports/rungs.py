"""The import ladder's host paths (FR-030 to FR-035, research R12).

"off" and "saved mapping" set the mapping and rule without a model; "act and
notify" publishes without review when its conditions hold. Every rung uses
the same sandbox, exit check and publisher.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import app.imports.store as store
from app.imports import mapping as mapping_module, sandbox
from app.imports.models import ApprovedMapping, ColumnMapping, ImportRun, MappingIn, Notification, PricingIn, PricingRule, Rung
from app.imports.sandbox import compute
from app.imports.sheet import SheetRejected
from app.imports.template import check_headers, present_columns
from app.imports.trajectory import record

PARSE_PROBLEMS_EXCLUDED = ("draft_invalid", "no_pricing_for_type", "no_rule", "price_out_of_range")


class NoPreferences(SheetRejected):
    """The off rung prices from the merchant's default rule, and there is none (422)."""


def default_rule(tenant_id: str) -> Optional[PricingIn]:
    prefs = store.preferences.get(tenant_id)
    return None if prefs is None else prefs.default_rule


def approved_for(tenant_id: str, supplier: str) -> Optional[ApprovedMapping]:
    return store.approved_mappings.get((tenant_id, supplier.strip().lower()))


def check_off_rung(run_tenant: str, sheet) -> None:
    """Before a run is created on "off": the template, and a rule to price with."""
    check_headers(sheet)
    if default_rule(run_tenant) is None:
        raise NoPreferences("the off rung needs the merchant's default pricing rule")


def declare(run: ImportRun, mapping: MappingIn, rule: Optional[PricingIn]) -> None:
    """The host sets the mapping and rule itself, as the agent would with tools."""
    version = ColumnMapping(**mapping.model_dump(exclude={"version"}), version=len(run.mapping_versions) + 1)
    run.mapping_versions.append(version)
    record(run, "mapping_version", **version.model_dump(mode="json"))
    if rule is not None:
        rule_version = PricingRule(**rule.model_dump(exclude={"version"}), version=len(run.rule_versions) + 1)
        run.rule_versions.append(rule_version)
        record(run, "rule_version", **rule_version.model_dump(mode="json"))
    sandbox.rebuild(run)


def set_up_off(run: ImportRun) -> None:
    declare(run, present_columns(run.sheet), default_rule(run.tenant_id))


def set_up_saved(run: ImportRun, approved: ApprovedMapping) -> bool:
    """Apply the supplier's approved mapping. False if it does not fit this sheet."""
    try:
        mapping_module.check_mapping(run.sheet, approved.mapping)
    except mapping_module.MappingRejected:
        return False
    declare(run, approved.mapping, default_rule(run.tenant_id))
    run.approved_mapping_used = True
    return True


def rows_needing_agent(run: ImportRun) -> list[str]:
    """Rows the host could not finish alone: every row with a problem, plus any row not accounted for."""
    state = compute(run)
    problem_rows = {r for r, codes in state.row_problems.items() if codes}
    return [r for r in state.rows if r in problem_rows or r in sandbox.unaccounted(state)]


def act_and_notify_ready(run: ImportRun) -> bool:
    """FR-034: an approved mapping used unchanged, no overrides, no exceptions."""
    if Rung.ACT_AND_NOTIFY != run.rung or not run.approved_mapping_used or run.overrides:
        return False
    return not compute(run).exceptions


def notify(run: ImportRun) -> None:
    run.notification = Notification(at=datetime.now(timezone.utc),
                                    published_count=len(run.publish_outcome.went_live))
