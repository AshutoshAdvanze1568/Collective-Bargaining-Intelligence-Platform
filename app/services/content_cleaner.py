"""Project normalized Adobe JSON into ordered document content only."""
from collections import Counter
import logging
from typing import Any

from app.exceptions import AppError

logger = logging.getLogger(__name__)


def _has_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _clean_table(table: dict) -> dict:
    # Keep alternative table representations: they can contain different text.
    result = {"headers": table["header_rows"], "rows": table["rows"]}
    cells = []
    for cell in table.get("source_cells", []):
        item = {k: cell[k] for k in ("row_index", "column_index", "row_span", "col_span", "text") if k in cell}
        fragments = [f["text"] for f in cell.get("text_fragments", []) if _has_text(f.get("text"))]
        if fragments:
            item["text_fragments"] = fragments
        cells.append(item)
    if cells:
        result["source_cells"] = cells
    merged = [{k: cell[k] for k in ("row_span", "col_span", "text") if k in cell}
              for cell in table.get("merged_cells", [])]
    if merged:
        result["merged_cells"] = merged
    if table.get("additional_csv_rows"):
        result["additional_rows"] = list(table["additional_csv_rows"].values())
    return {"table": result}


def _strings(value: Any):
    """All nonblank string values in a content-only structure, with duplicates."""
    if _has_text(value):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)


def _content(blocks: list, tables: list, order: list | None = None) -> list:
    entries = [(b["block_id"], b["reading_order"], {"text": b["text"]})
               for b in blocks if _has_text(b.get("text"))]
    entries.extend((t["table_id"], t["reading_order"], _clean_table(t)) for t in tables)
    ids = [e[0] for e in entries]
    if (order is not None and len(set(ids)) == len(ids)
            and len(set(order)) == len(order) and set(ids).issubset(order)):
        lookup = {e[0]: e[2] for e in entries}
        output = [lookup[i] for i in order if i in lookup]
    else:
        if entries and order is not None:
            logger.warning("Invalid ordered_content_ids; using reading_order")
        output = [e[2] for e in sorted(entries, key=lambda e: e[1])]

    # Independent check against source fields, not just the generated entries.
    expected = Counter(b["text"] for b in blocks if _has_text(b.get("text")))
    for t in tables:
        for key in ("header_rows", "rows", "additional_csv_rows"):
            expected.update(_strings(t.get(key, [])))
        for cell in t.get("source_cells", []):
            expected.update(_strings(cell.get("text")))
            expected.update(f["text"] for f in cell.get("text_fragments", []) if _has_text(f.get("text")))
        for cell in t.get("merged_cells", []):
            expected.update(_strings(cell.get("text")))
    if expected != Counter(_strings(output)):
        raise AppError("CONTENT_VALIDATION_FAILED", "Cleaned JSON changed extracted text.", "content_cleaning", 500)
    return output


def _add_references(cleaned: list[dict], originals: list[dict]) -> None:
    """Add stable IDs and table warnings after the text retention check; no text changes."""
    flags = {p["page_number"]: (p["tables"], p.get("ordered_content_ids")) for p in originals}
    for page in cleaned:
        source_tables, order = flags[page["page_number"]]
        ids = [t["table_id"] for t in source_tables]
        rank = order.index if order and set(ids) <= set(order) else None
        tables = iter(sorted(source_tables, key=lambda t: rank(t["table_id"]) if rank else t["reading_order"]))
        for index, item in enumerate(page["content"], 1):
            item["block_id"] = f"P{page['page_number']:03d}-B{index:03d}"
            if "table" in item:
                source = next(tables)
                item["table"]["requires_review"] = bool(source.get("requires_review"))
                item["table"]["header_status"] = source.get("header_status", "unknown")


def build_content_json(extracted: dict) -> dict:
    """Preserve all extracted nonblank text verbatim, not PDF completeness."""
    try:
        pages = extracted["pages"]
        numbers = [p["page_number"] for p in pages]
        if any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
            raise ValueError("Invalid page numbers")
        result: dict[str, Any] = {"pages": [
            {"page_number": p["page_number"],
             "content": _content(p["content_blocks"], p["tables"], p.get("ordered_content_ids"))}
            for p in sorted(pages, key=lambda p: p["page_number"])
        ]}
        _add_references(result["pages"], pages)
        quality = extracted.get("quality") or {}
        if quality:
            result["extraction_quality"] = {key: quality.get(key, default) for key, default in (
                ("status", "not_checked"), ("suspect_pages", []), ("warnings", []))}
        unassigned = _content(extracted.get("unassigned_blocks", []), extracted.get("unassigned_tables", []))
        if unassigned:
            result["unassigned_content"] = unassigned
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise AppError("CONTENT_CLEANING_FAILED", "Invalid normalized extraction JSON.", "content_cleaning", 500) from exc
