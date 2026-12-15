"""Applying a column mapping to rows (spec 007 FR-013, FR-013a)."""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.imports import seed
from app.imports.mapping import (DiscontinuedRow, MappingRejected, ParsedRow, RowProblem, apply, check_mapping, money,
                                 parse_row)
from app.imports.models import MappingIn, Override, ProductTypeSource
from app.imports.sheet import read_sheet
from app.imports.template import present_columns
from app.tests.import_helpers import CLEAN_MAPPING, MESSY_MAPPING

MESSY = read_sheet(seed.MESSY_SHEET)


def messy(**changes):
    return MappingIn(**{**MESSY_MAPPING, **changes})


def by_id(parsed):
    return {p.row_id: p for p in parsed}


def test_the_messy_sheet_parses_with_types_options_pack_costs_and_map():
    rows = by_id(apply(MESSY, messy(), []))
    jacket, glove, beanie = rows["r1"], rows["r18"], rows["r21"]
    assert ("LK-210-BLACK-S", "jacket", {"colour": "Black", "size": "S"}) == (jacket.sku, jacket.product_type, jacket.options)
    assert (D("62.00"), D("159.99"), D("159.99"), "LK-210") == (jacket.cost, jacket.map_price, jacket.compare_at, jacket.group_key)
    assert ("gloves", D("4.50")) == (glove.product_type, glove.cost)
    assert "hat" == beanie.product_type
    assert {"r15", "r16", "r17"} == {r for r, p in rows.items() if isinstance(p, DiscontinuedRow)}
    assert "LK-210" == jacket.supplier_sku


def test_check_mapping_names_every_problem():
    bad = messy(sku_template="{Style}-{shade}", variant_pattern="(?P<colour>", cost_per="pack", pack_size_column=None,
                group_by="Nope", product_type={"title_patterns": [{"pattern": "(", "type": "x"}]})
    with pytest.raises(MappingRejected) as rejected:
        check_mapping(MESSY, bad)
    problems = rejected.value.problems
    assert "no column named 'Nope'" in problems
    assert "cost_per 'pack' needs pack_size_column" in problems
    assert any(p.startswith("variant_pattern does not compile") for p in problems)
    assert any(p.startswith("title pattern '(' does not compile") for p in problems)
    assert "sku_template placeholders not found: shade" in problems


def test_check_mapping_other_problems():
    with pytest.raises(MappingRejected) as rejected:
        check_mapping(MESSY, messy(variant_column=None, variant_pattern="(.+)", sku_template="Fixed"))
    assert {"variant_pattern needs variant_column", "variant_pattern needs named groups, e.g. (?P<size>...)",
            "sku_template needs at least one {placeholder}"} <= set(rejected.value.problems)
    check_mapping(MESSY, messy())
    check_mapping(read_sheet(seed.CLEAN_SHEET), MappingIn(**CLEAN_MAPPING))


def test_a_mapping_needs_exactly_one_sku_source_and_one_type_source():
    with pytest.raises(ValidationError, match="exactly one of sku_column and sku_template"):
        MappingIn(**{**MESSY_MAPPING, "sku_column": "Style"})
    with pytest.raises(ValidationError, match="give a column, title patterns or a default"):
        ProductTypeSource()


@pytest.mark.parametrize("text,expected", [("$1,234.50", D("1234.50")), (" 12 ", D("12")), ("", None), (None, None)])
def test_money_reads_currency_formats(text, expected):
    assert expected == money(text)


@pytest.mark.parametrize("text", ["twelve", "NaN", "1.2.3"])
def test_unreadable_money_raises(text):
    with pytest.raises(ValueError):
        money(text)


def sheet_of(*lines):
    return read_sheet("\n".join(("Style,Desc,Clr/Size,Whsl,MAP,Pk,Notes",) + lines) + "\n")


@pytest.mark.parametrize("line,code", [
    ("LK-1,,Black / M,$10,,1,", "missing_title"),
    ("LK-1,Shell Jacket,Black / M,ten,,1,", "unreadable_money"),
    ("LK-1,Shell Jacket,Black / M,,,1,", "missing_cost"),
    ("LK-1,Shell Jacket,Black / M,$10,12.345,1,", "unreadable_money"),
    ("LK-1,Shell Jacket,Black / M,$10,0,1,", "unreadable_money"),
    ("LK-1,Shell Jacket,Black / M,$10,,x,", "unreadable_pack_size"),
    ("LK-1,Shell Jacket,Black / M,$10,,0,", "unreadable_pack_size"),
    ("LK-1,Shell Jacket,Black / M,$0.04,,12,", "cost_out_of_range"),
    ("LK-1,Shell Jacket,Black / M,$2000000,,1,", "cost_out_of_range"),
    ("LK-1,Shell Jacket,BlackM,$10,,1,", "unreadable_variant"),
    ("LK-1,Gizmo Thing,Black / M,$10,,1,", "no_product_type"),
    (",Shell Jacket,Black / M,$10,,1,", "missing_sku"),
])
def test_unreadable_rows_are_problems_with_a_code(line, code):
    [parsed] = apply(sheet_of(line), messy(), [])
    assert RowProblem("r1", code) == parsed


def test_a_blank_pack_size_is_one_unit():
    [parsed] = apply(sheet_of("LK-1,Shell Jacket,Black / M,$10,,,"), messy(), [])
    assert D("10.00") == parsed.cost


def test_overrides_replace_raw_values_before_parsing():
    sheet = sheet_of("LK-1,Shell Gizmo,Black / M,ten,,1,")
    overrides = [Override(row_id="r1", field="cost", value="$11.00", reason="typo in sheet"),
                 Override(row_id="r1", field="product_type", value="Rain Jacket", reason="gizmo is a jacket"),
                 Override(row_id="r1", field="options", value={" colour ": " Red ", "size": "M"}, reason="wrong colour"),
                 Override(row_id="r1", field="sku", value="LK-1-RED-M", reason="matches options"),
                 Override(row_id="r2", field="title", value="ignored", reason="another row")]
    [parsed] = apply(sheet, messy(), overrides)
    assert ("LK-1-RED-M", D("11.00"), "rain_jacket", {"colour": "Red", "size": "M"}) == \
        (parsed.sku, parsed.cost, parsed.product_type, parsed.options)


def test_a_type_column_wins_and_a_default_is_last():
    sheet = read_sheet("sku,title,kind,cost\nA,Thing,Head Wear,5\nB,Thing,,5\n")
    mapping = MappingIn(sku_column="sku", title_column="title", cost_column="cost",
                        product_type={"column": "kind", "default": "misc"})
    a, b = apply(sheet, mapping, [])
    assert ("head_wear", "misc") == (a.product_type, b.product_type)
    assert ("r1", {}) == (a.group_key, a.options)


def test_an_unpatterned_variant_column_is_one_option():
    sheet = read_sheet("sku,title,size,cost\nA,Thing,M,5\nB,Thing,,5\n")
    mapping = MappingIn(sku_column="sku", title_column="title", cost_column="cost", variant_column="size",
                        product_type={"default": "misc"}, group_by="title")
    a, b = apply(sheet, mapping, [])
    assert ({"size": "M"}, {}, "Thing") == (a.options, b.options, a.group_key)


def test_option_columns_read_name_equals_value():
    sheet = read_sheet(seed.TEMPLATE_SHEET)
    rows = by_id(apply(sheet, present_columns(sheet), []))
    assert {"colour": "Black", "size": "M"} == rows["r1"].options
    assert D("4.00") == rows["r6"].cost
    assert {"r11", "r12"} == {r for r, p in rows.items() if isinstance(p, DiscontinuedRow)}
    bad = read_sheet("sku,title,product_type,option1,cost\nA,T,hat,colour,5\n")
    assert [RowProblem("r1", "unreadable_option")] == apply(bad, present_columns(bad), [])


def test_a_template_sku_with_an_empty_part_is_missing():
    sheet = sheet_of("LK-1,Shell Jacket, / M,$10,,1,")
    mapping = messy(variant_pattern=r"(?P<colour>[^/]*?)\s*/\s*(?P<size>.+)")
    assert [RowProblem("r1", "missing_sku")] == apply(sheet, mapping, [])


def test_parse_row_is_what_apply_does_per_row():
    row = MESSY.rows[0]
    assert isinstance(parse_row(row, messy(), []), ParsedRow)


def test_a_star_marker_matches_any_non_empty_cell():
    sheet = read_sheet(seed.TEMPLATE_SHEET)
    mapping = present_columns(sheet)
    assert ["*"] == mapping.discontinued.markers
    no_notes = read_sheet("sku,title,product_type,cost\nA,T,hat,5\n")
    assert present_columns(no_notes).discontinued is None


def test_a_sku_template_can_use_headers_alone():
    sheet = read_sheet("Style,Name,Cost\nLK-1,Hat,5\n")
    mapping = MappingIn(sku_template="{Style}-X", title_column="Name", cost_column="Cost",
                        product_type={"default": "hat"})
    check_mapping(sheet, mapping)
    [parsed] = apply(sheet, mapping, [])
    assert "LK-1-X" == parsed.sku
