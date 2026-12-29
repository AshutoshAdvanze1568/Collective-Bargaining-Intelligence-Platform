"""Read table data without guessing away rows or losing source cell text."""
import csv
import re
from collections import defaultdict
from io import StringIO
from typing import Any

from app.exceptions import AppError
from app.schemas import MergedCell

_CELL = re.compile(r"/TR(?:\[(\d+)\])?/(TH|TD)(?:\[\d+\])?(?=/|$)")


def is_cell_path(relative_path: str) -> bool:
    return _CELL.match(relative_path) is not None


def parse_csv(raw: bytes) -> list[list[str]]:
    try:
        return list(csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True))
    except (csv.Error, UnicodeDecodeError) as exc:
        raise AppError("TABLE_PROCESSING_FAILED", "A table CSV could not be parsed.", "table_processing", 502) from exc


def cell_records(table_path: str, elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Retain cell paths, all distinct text fragments, spans and explicit coordinates."""
    cells: dict[str, dict[str, Any]] = {}
    for element in elements:
        path = element.get("Path") or ""
        match = _CELL.search(path[len(table_path):])
        if not match:
            continue
        cell_path = path[:len(table_path) + match.end()]
        cell = cells.setdefault(cell_path, {"source_path": cell_path, "tag": match.group(2),
                                           "row_index": int(match.group(1) or 1) - 1,
                                           "column_index": None, "row_span": 1, "col_span": 1,
                                           "text_fragments": [], "text": ""})
        if path == cell_path:
            attrs = element.get("attributes") or {}
            for dest, source in (("row_index", "RowIndex"), ("column_index", "ColIndex"),
                                 ("row_span", "RowSpan"), ("col_span", "ColSpan")):
                if type(attrs.get(source)) is int and attrs[source] >= (1 if "span" in dest else 0):
                    cell[dest] = attrs[source]
        text = element.get("Text")
        if isinstance(text, str) and text.strip():
            cell["text_fragments"].append({"source_path": path, "text": text})
    for cell in cells.values():
        selected: list[dict] = []
        for fragment in cell["text_fragments"]:
            if not any(fragment["source_path"].startswith(p["source_path"] + "/") and
                       fragment["text"].strip() in p["text"] for p in selected):
                selected.append(fragment)
        cell["text"] = " ".join(f["text"] for f in selected)
    return list(cells.values())


def analyze_cells(table_path: str, cells: list[dict[str, Any]]) -> tuple[int, list[MergedCell]]:
    records = cell_records(table_path, cells)
    tags: dict[int, set[str]] = defaultdict(set)
    merged = []
    for cell in records:
        tags[cell["row_index"]].add(cell["tag"])
        if cell["row_span"] > 1 or cell["col_span"] > 1:
            merged.append(MergedCell(source_path=cell["source_path"], row_span=cell["row_span"],
                                     col_span=cell["col_span"], text=cell["text"] or None))
    leading = 0
    while tags.get(leading) == {"TH"}:
        leading += 1
    return leading, merged


def rows_from_cells(cells: list[dict[str, Any]]) -> list[list[str]]:
    """Fallback: use explicit column coordinates when available, otherwise source cell order."""
    grouped: dict[int, list[dict]] = defaultdict(list)
    for cell in cells:
        grouped[cell["row_index"]].append(cell)
    if not grouped or max(grouped) >= 10000:
        return []
    rows = []
    total_cells = 0
    for i in range(max(grouped) + 1):
        row: list[str] = []
        for cell in grouped[i]:
            col = cell["column_index"]
            if col is None:
                col = len(row)
            if col >= 10000 or cell["col_span"] > 10000:
                return []
            if len(row) < col + cell["col_span"]:
                count = col + cell["col_span"] - len(row)
                total_cells += count
                if total_cells > 1_000_000:
                    return []
                row.extend([""] * count)
            if row[col]:  # conflicting coordinates: keep both, also retain source records
                row[col] += "\n" + cell["text"]
            else:
                row[col] = cell["text"]
        rows.append(row)
    return rows
