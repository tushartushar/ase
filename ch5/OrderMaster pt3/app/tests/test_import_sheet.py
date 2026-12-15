"""Reading a sheet: limits, profile and rows (spec 007 research R8)."""

import pytest

from app.imports import seed
from app.imports.sheet import MAX_ROWS, SheetRejected, profile, read_sheet, rows


def test_headers_are_stripped_and_rows_get_stable_ids():
    sheet = read_sheet(" sku , title \nA-1, Hat \n\nA-2,Cap,extra\nA-3\n")
    assert ["sku", "title"] == sheet.headers
    assert ["r1", "r2", "r3"] == [r.row_id for r in sheet.rows]
    assert {"sku": "A-1", "title": "Hat"} == sheet.rows[0].cells
    assert {"sku": "A-3", "title": ""} == sheet.rows[2].cells


@pytest.mark.parametrize("text,message", [
    ("", "empty"),
    ("\n , \n", "empty"),
    ("sku,title\n", "no rows"),
    ("sku,sku\n1,2\n", "duplicate headers: sku"),
    ("sku,\n1,2\n", "every header cell must be named"),
    ("sku\n" + "x\n" * (MAX_ROWS + 1), "the limit is 2000"),
    ("sku\n" + "x" * 1_048_577, "the limit is 1048576"),
])
def test_sheets_outside_the_limits_are_refused(text, message):
    with pytest.raises(SheetRejected, match=message):
        read_sheet(text)


def test_profile_reports_fill_rate_kind_and_samples():
    columns = {c["header"]: c for c in profile(read_sheet(seed.MESSY_SHEET))["columns"]}
    assert ("money", 1.0) == (columns["Whsl"]["kind"], columns["Whsl"]["fill_rate"])
    assert "integer" == columns["Pk"]["kind"]
    assert "number" == columns["MAP"]["kind"]
    assert "text" == columns["Desc"]["kind"]
    assert ["Ridgeline Down Jacket", "Alpine Shell Jacket", "Summit Parka", "Trail Rain Jacket", "Storm Anorak"] == \
        columns["Desc"]["samples"]
    assert 24 == profile(read_sheet(seed.MESSY_SHEET))["rows"]


def test_a_short_column_of_few_values_is_a_marker_and_an_empty_one_is_text():
    columns = {c["header"]: c for c in profile(read_sheet("a,b,c\nyes,,x\n,,y\n"))["columns"]}
    assert ("marker", 0.5) == (columns["a"]["kind"], columns["a"]["fill_rate"])
    assert "text" == columns["b"]["kind"]


def test_rows_are_read_by_position_and_capped_at_fifty():
    sheet = read_sheet("sku\n" + "".join(f"S{i}\n" for i in range(80)))
    assert ["r3", "r4"] == [r["row_id"] for r in rows(sheet, 3, 2)]
    assert 50 == len(rows(sheet, 1, 500))
    assert [] == rows(sheet, 81, 5)


def test_carriage_returns_are_line_breaks_and_unreadable_csv_is_refused():
    """Found by live stateful fuzzing: a bare CR inside a field used to escape as a 500."""
    assert ["r1", "r2"] == [r.row_id for r in read_sheet("sku\r\nA\rB\r\n").rows]
    with pytest.raises(SheetRejected, match="not readable CSV"):
        read_sheet("sku\n" + "x" * 200_000 + "\n")  # longer than the csv module's field limit
