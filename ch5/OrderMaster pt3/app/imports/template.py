"""OrderMaster's fixed import template, read with no model on the "off" rung (FR-031)."""

from __future__ import annotations

from app.imports.models import Discontinued, MappingIn, ProductTypeSource, Sheet
from app.imports.sheet import SheetRejected

TEMPLATE_HEADERS = ["sku", "title", "product_type", "option1", "option2", "cost", "pack_size", "map",
                    "compare_at", "discontinued"]
REQUIRED = {"sku", "title", "product_type", "cost"}


class TemplateMismatch(SheetRejected):
    def __init__(self, missing: list[str], unknown: list[str]) -> None:
        self.missing, self.unknown = missing, unknown
        super().__init__(f"the sheet does not follow the import template; missing: {missing}, unknown: {unknown}")


def check_headers(sheet: Sheet) -> None:
    missing = sorted(REQUIRED - set(sheet.headers))
    unknown = sorted(set(sheet.headers) - set(TEMPLATE_HEADERS))
    if missing or unknown:
        raise TemplateMismatch(missing, unknown)


def template_mapping() -> MappingIn:
    return MappingIn(
        sku_column="sku",
        title_column="title",
        option_columns=["option1", "option2"],
        cost_column="cost",
        cost_per="pack",                 # a blank pack_size is a single unit
        pack_size_column="pack_size",
        map_column="map",
        compare_at_column="compare_at",
        product_type=ProductTypeSource(column="product_type"),
        group_by="title",
        discontinued=Discontinued(column="discontinued", markers=["*"]),
        assumptions=["The sheet follows OrderMaster's fixed import template."],
    )


def present_columns(sheet: Sheet) -> MappingIn:
    """The template mapping, minus optional columns this sheet leaves out."""
    m = template_mapping()
    headers = set(sheet.headers)
    return m.model_copy(update={
        "option_columns": [c for c in m.option_columns if c in headers],
        "cost_per": "pack" if "pack_size" in headers else "unit",
        "pack_size_column": "pack_size" if "pack_size" in headers else None,
        "map_column": "map" if "map" in headers else None,
        "compare_at_column": "compare_at" if "compare_at" in headers else None,
        "discontinued": m.discontinued if "discontinued" in headers else None,
    })
