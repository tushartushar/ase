"""Applying a column mapping to every row (FR-013, FR-013a).

The host reads the rows; the agent only declares how. Overrides replace a
row's raw value before it is parsed, so a corrected cell goes through the same
parsing as every other cell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Optional, Union

from app.imports.models import MappingIn, Override, Sheet, SheetRow
from app.imports.pricing import CENT, unit_cost

MAX_MONEY = Decimal("1000000")


class MappingRejected(Exception):
    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass
class ParsedRow:
    row_id: str
    sku: str
    title: str
    product_type: str
    cost: Decimal                     # unit cost, rounded to cents
    group_key: str
    options: dict[str, str] = field(default_factory=dict)
    supplier_sku: Optional[str] = None
    map_price: Optional[Decimal] = None
    compare_at: Optional[Decimal] = None


@dataclass
class RowProblem:
    row_id: str
    code: str


@dataclass
class DiscontinuedRow:
    row_id: str


Parsed = Union[ParsedRow, RowProblem, DiscontinuedRow]


def check_mapping(sheet: Sheet, mapping: MappingIn) -> None:
    problems = []
    named = [mapping.sku_column, mapping.title_column, *mapping.option_columns, mapping.cost_column, mapping.variant_column,
             mapping.pack_size_column, mapping.map_column, mapping.compare_at_column,
             mapping.supplier_sku_column, mapping.product_type.column, mapping.group_by,
             mapping.discontinued.column if mapping.discontinued else None]
    for column in named:
        if column is not None and column not in sheet.headers:
            problems.append(f"no column named {column!r}")
    if mapping.sku_template is not None:
        fields = set(re.findall(r"{([^{}]+)}", mapping.sku_template))
        options = set(re.compile(mapping.variant_pattern).groupindex) if _compiles(mapping.variant_pattern) else set()
        unknown = sorted(f for f in fields if f not in sheet.headers and f not in options)
        if not fields:
            problems.append("sku_template needs at least one {placeholder}")
        if unknown:
            problems.append(f"sku_template placeholders not found: {', '.join(unknown)}")
    if mapping.cost_per == "pack" and mapping.pack_size_column is None:
        problems.append("cost_per 'pack' needs pack_size_column")
    if mapping.variant_pattern is not None:
        if mapping.variant_column is None:
            problems.append("variant_pattern needs variant_column")
        try:
            if not re.compile(mapping.variant_pattern).groupindex:
                problems.append("variant_pattern needs named groups, e.g. (?P<size>...)")
        except re.error as e:
            problems.append(f"variant_pattern does not compile: {e}")
    for tp in mapping.product_type.title_patterns:
        try:
            re.compile(tp.pattern)
        except re.error as e:
            problems.append(f"title pattern {tp.pattern!r} does not compile: {e}")
    if problems:
        raise MappingRejected(problems)


def _compiles(pattern: Optional[str]) -> bool:
    if pattern is None:
        return False
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def money(text: Optional[str]) -> Optional[Decimal]:
    """'$1,234.50' -> Decimal('1234.50'); None for blank; raises ValueError if unreadable."""
    if text is None or not text.strip():
        return None
    cleaned = re.sub(r"[$€£,\s]", "", text)
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(text)
    if not value.is_finite():
        raise ValueError(text)
    return value


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")


def _product_type(mapping: MappingIn, cells: dict[str, str], title: str, forced: Optional[str]) -> Optional[str]:
    if forced:
        return _slug(forced) or None
    source = mapping.product_type
    if source.column and cells.get(source.column, "").strip():
        return _slug(cells[source.column]) or None
    for tp in source.title_patterns:
        if re.search(tp.pattern, title):
            return tp.type
    return source.default


def _is_discontinued(mapping: MappingIn, cells: dict[str, str]) -> bool:
    d = mapping.discontinued
    if d is None:
        return False
    cell = cells.get(d.column, "").lower()
    if "*" in d.markers and cell.strip():
        return True
    return any(marker.lower() in cell for marker in d.markers if marker.strip() and marker != "*")


def parse_row(row: SheetRow, mapping: MappingIn, overrides: list[Override]) -> Parsed:
    cells = row.cells
    if _is_discontinued(mapping, cells):
        return DiscontinuedRow(row.row_id)

    raw = {
        "sku": cells.get(mapping.sku_column, "") if mapping.sku_column else None,
        "title": cells.get(mapping.title_column, ""),
        "supplier_sku": cells.get(mapping.supplier_sku_column, "") if mapping.supplier_sku_column else "",
        "cost": cells.get(mapping.cost_column, ""),
        "pack_size": cells.get(mapping.pack_size_column, "") if mapping.pack_size_column else "",
        "compare_at": cells.get(mapping.compare_at_column, "") if mapping.compare_at_column else "",
        "options": None,
        "product_type": None,
    }
    for o in overrides:
        if o.row_id == row.row_id:
            raw[o.field] = o.value

    def problem(code):
        return RowProblem(row.row_id, code)

    title = str(raw["title"]).strip()
    if not title:
        return problem("missing_title")

    try:
        cost = money(raw["cost"])
        map_price = money(cells.get(mapping.map_column)) if mapping.map_column else None
        compare_at = money(raw["compare_at"])
    except ValueError:
        return problem("unreadable_money")
    if cost is None:
        return problem("missing_cost")
    for price_like in (map_price, compare_at):
        if price_like is not None and not (0 < price_like <= MAX_MONEY and price_like == price_like.quantize(CENT)):
            return problem("unreadable_money")

    pack_size = None
    if mapping.cost_per == "pack":
        text = str(raw["pack_size"]).strip() or "1"  # a blank pack size is a single unit
        if not text.isdigit() or int(text) < 1:
            return problem("unreadable_pack_size")
        pack_size = int(text)

    unit = unit_cost(cost, mapping.cost_per, pack_size)
    if unit <= 0 or unit > MAX_MONEY:
        return problem("cost_out_of_range")
    if isinstance(raw["options"], dict):
        options = {k.strip(): v.strip() for k, v in raw["options"].items()}
    elif mapping.variant_column:
        value = cells.get(mapping.variant_column, "").strip()
        if mapping.variant_pattern:
            m = re.fullmatch(mapping.variant_pattern, value)
            if m is None:
                return problem("unreadable_variant")
            options = {k: (v or "").strip() for k, v in m.groupdict().items()}
        else:
            options = {mapping.variant_column: value} if value else {}
    else:
        options = {}
    if not isinstance(raw["options"], dict):
        for column in mapping.option_columns:
            cell = cells.get(column, "").strip()
            if not cell:
                continue
            name, sep, value = cell.partition("=")
            if not sep or not name.strip() or not value.strip():
                return problem("unreadable_option")
            options[name.strip()] = value.strip()

    sku = str(raw["sku"]).strip() if raw["sku"] is not None else _from_template(mapping.sku_template, cells, options)
    if not sku:
        return problem("missing_sku")

    product_type = _product_type(mapping, cells, title, raw["product_type"])
    if not product_type:
        return problem("no_product_type")

    group = cells.get(mapping.group_by, "").strip() if mapping.group_by else ""
    return ParsedRow(
        row_id=row.row_id, sku=sku, title=title, product_type=product_type, cost=unit,
        group_key=group or row.row_id, options=options,
        supplier_sku=str(raw["supplier_sku"]).strip() or None,
        map_price=map_price, compare_at=compare_at,
    )


def _from_template(template: str, cells: dict[str, str], options: dict[str, str]) -> str:
    def value(match):
        name = match.group(1)
        text = options.get(name, cells.get(name, ""))
        return re.sub(r"[^A-Za-z0-9-]", "", text).upper()

    sku = re.sub(r"{([^{}]+)}", value, template)
    return "" if re.search(r"(^|-)-|-$", sku) or not re.sub(r"[^A-Z0-9]", "", sku) else sku


def apply(sheet: Sheet, mapping: MappingIn, overrides: list[Override]) -> list[Parsed]:
    return [parse_row(row, mapping, overrides) for row in sheet.rows]
