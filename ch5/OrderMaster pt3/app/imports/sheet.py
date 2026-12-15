"""Reading a supplier sheet: limits, profile, rows (research R8)."""

from __future__ import annotations

import csv
import io
import re

from app.imports.models import Sheet, SheetRow

MAX_BYTES = 1_048_576
MAX_ROWS = 2_000
READ_LIMIT = 50


class SheetRejected(Exception):
    """The sheet cannot be used; the request is refused with 409 and no run is created (research R16)."""


def read_sheet(text: str) -> Sheet:
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        raise SheetRejected(f"sheet is {size} bytes; the limit is {MAX_BYTES}")
    try:
        lines = [row for row in csv.reader(io.StringIO(text, newline="")) if any(cell.strip() for cell in row)]
    except csv.Error as unreadable:
        raise SheetRejected(f"the sheet is not readable CSV: {unreadable}")
    if not lines:
        raise SheetRejected("sheet is empty")
    headers = [h.strip() for h in lines[0]]
    if any(not h for h in headers):
        raise SheetRejected("every header cell must be named")
    duplicates = sorted({h for h in headers if headers.count(h) > 1})
    if duplicates:
        raise SheetRejected(f"duplicate headers: {', '.join(duplicates)}")
    body = lines[1:]
    if not body:
        raise SheetRejected("sheet has a header but no rows")
    if len(body) > MAX_ROWS:
        raise SheetRejected(f"sheet has {len(body)} rows; the limit is {MAX_ROWS}")
    rows = [
        SheetRow(row_id=f"r{n}", cells={h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(headers)})
        for n, cells in enumerate(body, start=1)
    ]
    return Sheet(headers=headers, rows=rows, byte_size=size)


_MONEY = re.compile(r"^[$€£]?\s*-?[\d,]*\.\d{1,2}$|^[$€£]?\s*-?[\d,]+$")
_INTEGER = re.compile(r"^-?\d+$")
_NUMBER = re.compile(r"^-?\d*\.\d+$")


def _kind(values: list[str]) -> str:
    if not values:
        return "text"
    if all(_INTEGER.match(v) for v in values):
        return "integer"
    if all(_NUMBER.match(v) for v in values):
        return "number"
    if all(_MONEY.match(v) for v in values):
        return "money"
    if len(set(values)) <= 3 and all(len(v) <= 12 for v in values):
        return "marker"
    return "text"


def profile(sheet: Sheet) -> dict:
    columns = []
    for h in sheet.headers:
        values = [r.cells[h] for r in sheet.rows if r.cells[h]]
        distinct = list(dict.fromkeys(values))
        columns.append({
            "header": h,
            "fill_rate": round(len(values) / len(sheet.rows), 2),
            "kind": _kind(values),
            "samples": distinct[:5],
        })
    return {"rows": len(sheet.rows), "columns": columns}


def rows(sheet: Sheet, start: int, count: int) -> list[dict]:
    """Rows by row_id, starting at 1-based `start`, at most READ_LIMIT of them."""
    chosen = sheet.rows[start - 1:start - 1 + min(count, READ_LIMIT)]
    return [{"row_id": r.row_id, "cells": r.cells} for r in chosen]
