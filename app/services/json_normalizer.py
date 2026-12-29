"""Normalize Adobe's ordered elements and styling Kids without dropping readable content."""
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterator

from app.exceptions import AppError
from app.schemas import ContentBlock, Metadata, Page, StructuredDocument, Table
from app.services.archive_reader import ExtractionArchive
from app.services.table_processor import analyze_cells, cell_records, parse_csv, rows_from_cells, is_cell_path

_TABLE_OWNER = re.compile(r"^(.*?/Table(?:\[\d+\])?)/")
_INDEX = re.compile(r"\[\d+\]$")
_HEADING = re.compile(r"^H(\d?)$")
_LIST_ITEM = re.compile(r"^(.*?/(?:LI|Li)(?:\[\d+\])?)(?:/|$)")
_TYPE_BY_TAG = {"Title": "title", "P": "paragraph", "ParagraphSpan": "paragraph", "Lbl": "list_label",
                "LBody": "list_item", "Lbody": "list_item", "Footnote": "footnote", "Figure": "figure"}


def _tag(path: str | None) -> str | None:
    return _INDEX.sub("", path.rsplit("/", 1)[-1]) if path else None


def _parent(path: str | None) -> str | None:
    return path.rsplit("/", 1)[0] if path and "/" in path else None


def _flatten(elements: list, inherited_page: int | None = None) -> Iterator[dict]:
    """Styling mode uses ordered Kids. Inherit a page only from an explicit enclosing element."""
    for item in elements:
        if not isinstance(item, dict):
            raise AppError("INVALID_STRUCTURED_DATA", "Adobe returned a non-object element.", "normalization", 502)
        element = {k: v for k, v in item.items() if k != "Kids"}
        if "Page" not in element and inherited_page is not None:
            element["Page"] = inherited_page
        yield element
        kids = item.get("Kids")
        if kids is not None:
            if not isinstance(kids, list):
                raise AppError("INVALID_STRUCTURED_DATA", "Adobe returned invalid Kids.", "normalization", 502)
            yield from _flatten(kids, element.get("Page") if type(element.get("Page")) is int else None)


class JsonNormalizer:
    def __init__(self, include_char_bounds: bool = False) -> None:
        self._include_char_bounds = include_char_bounds

    def normalize(self, structured: dict[str, Any], archive: ExtractionArchive, *, document_id: str,
                  document_name: str, file_size_bytes: int, expected_pages: int | None = None) -> StructuredDocument:
        raw = structured.get("elements")
        if not isinstance(raw, list):
            raise AppError("INVALID_STRUCTURED_DATA", "structuredData.json has no 'elements' list.", "normalization", 502)
        elements = list(_flatten(raw))
        warnings: list[str] = []
        metadata = structured.get("extended_metadata")
        pages = self._init_pages(structured.get("pages"), metadata, warnings, expected_pages)
        # Associate table descendants only with an unambiguous table on the same source page.
        tables_by_path: dict[str, list[int]] = defaultdict(list)
        for i, el in enumerate(elements):
            if _tag(el.get("Path")) == "Table":
                tables_by_path[el["Path"]].append(i)
        cells: dict[int, list[dict]] = defaultdict(list)
        consumed: set[int] = set()
        for i, el in enumerate(elements):
            path = el.get("Path") or ""
            owner = _parent(path)
            while owner and owner not in tables_by_path:
                owner = _parent(owner)
            if not owner or not is_cell_path(path[len(owner):]):
                continue
            candidates = tables_by_path[owner]
            matches = [j for j in candidates if elements[j].get("Page") == el.get("Page")]
            # A page-less child can be associated only with a unique owner.
            if not matches and el.get("Page") is None and len(candidates) == 1:
                matches = candidates
            if len(matches) == 1 and _tag(el.get("Path")) != "Table":
                cells[matches[0]].append(el)
                consumed.add(i)
        order = blocks_n = tables_n = 0
        sections: list[tuple[int, str]] = []
        emitted: dict[tuple[int | None, str], list[str]] = defaultdict(list)
        unassigned_blocks: list[ContentBlock] = []
        unassigned_tables: list[Table] = []
        skipped_empty = duplicates = orphan_cells = 0
        for i, el in enumerate(elements):
            if i in consumed:
                continue
            path = el.get("Path")
            raw_page = el.get("Page")
            number = raw_page + 1 if type(raw_page) is int and raw_page >= 0 else None
            if number is not None and expected_pages is not None and number > expected_pages:
                number = None
            page = pages.setdefault(number, Page(page_number=number)) if number is not None else None
            tag, text = _tag(path), el.get("Text")
            section = sections[-1][1] if sections else None
            if tag == "Table":
                order, tables_n = order + 1, tables_n + 1
                table = self._build_table(el, number, tables_n, order, section, cells.get(i, []), archive, warnings)
                if page is None:
                    unassigned_tables.append(table)
                else:
                    page.tables.append(table)
                    page.ordered_content_ids.append(table.table_id)
                continue
            if tag != "Figure" and not (isinstance(text, str) and text.strip()):
                skipped_empty += 1
                continue
            # Only suppress text proven redundant within the same page and path ancestry.
            ancestor = _parent(path)
            redundant = False
            while number is not None and ancestor and isinstance(text, str):
                if any(text.strip() == parent_text.strip() or
                       (tag == "StyleSpan" and text.strip() in parent_text)
                       for parent_text in emitted.get((number, ancestor), [])):
                    redundant = True
                    break
                ancestor = _parent(ancestor)
            if redundant:
                duplicates += 1
                continue
            if path and _TABLE_OWNER.match(path):
                orphan_cells += 1
            order, blocks_n = order + 1, blocks_n + 1
            block_type, level = self._classify(tag)
            parent_section = None
            if block_type == "heading" and page is not None:
                level = level or 1
                while sections and sections[-1][0] >= level:
                    sections.pop()
                parent_section = sections[-1][1] if sections else None
                sections.append((level, text))
                section = None
            list_item = _LIST_ITEM.match(path or "")
            block = ContentBlock(
                block_id=f"block_{blocks_n:03d}", type=block_type, adobe_tag=tag, heading_level=level,
                text=text, section_heading=section, parent_section=parent_section, reading_order=order,
                bounds=el.get("Bounds"), source_path=path, parent_path=_parent(path), source_page=number,
                attributes=el.get("attributes"), font=el.get("Font"), text_size=el.get("TextSize"),
                lang=el.get("Lang"), char_bounds=el.get("CharBounds") if self._include_char_bounds else None,
                continuation_key=_parent(path) if tag == "ParagraphSpan" else path if tag == "P" else None,
                list_item_path=list_item.group(1) if list_item else None)
            if page is None:
                unassigned_blocks.append(block)
            else:
                page.content_blocks.append(block)
                page.ordered_content_ids.append(block.block_id)
            if isinstance(text, str) and path:
                emitted[(number, path)].append(text)
        if skipped_empty:
            warnings.append(f"{skipped_empty} element(s) without text or table data were structural/empty; Kids were visited.")
        if duplicates:
            warnings.append(f"{duplicates} element(s) duplicated by a parent/child element were suppressed.")
        if unassigned_blocks or unassigned_tables:
            warnings.append("Content without a valid source page was retained as unassigned.")
        if orphan_cells:
            warnings.append("Unmatched table descendants were retained as content blocks.")
        if not elements:
            warnings.append("Adobe returned no elements for this document.")
        ordered = [pages[number] for number in sorted(pages)]
        return StructuredDocument(document_id=document_id, document_name=document_name,
            metadata=Metadata(file_size_bytes=file_size_bytes, total_pages=len(ordered), total_text_blocks=blocks_n,
                total_tables=tables_n, extraction_timestamp=datetime.now(timezone.utc).isoformat(),
                adobe_metadata=metadata if isinstance(metadata, dict) else None,
                adobe_output_version=structured.get("version") if isinstance(structured.get("version"), dict) else None),
            pages=ordered, warnings=warnings, unassigned_blocks=unassigned_blocks, unassigned_tables=unassigned_tables)

    @staticmethod
    def _classify(tag: str | None) -> tuple[str, int | None]:
        heading = _HEADING.match(tag or "")
        if heading:
            return "heading", int(heading.group(1)) if heading.group(1) else None
        return _TYPE_BY_TAG.get(tag, "other"), None

    @staticmethod
    def _init_pages(raw_pages: Any, metadata: Any, warnings: list[str], expected: int | None) -> dict[int, Page]:
        count = metadata.get("page_count") if isinstance(metadata, dict) else None
        total = expected if expected is not None else count
        pages = {n: Page(page_number=n) for n in range(1, total + 1)} if type(total) is int and 0 < total <= 10000 else {}
        for raw in raw_pages if isinstance(raw_pages, list) else []:
            if type(raw.get("page_number")) is int and raw["page_number"] >= 0:
                number = raw["page_number"] + 1
                if expected is None or number <= expected:
                    pages[number] = Page(page_number=number, width=raw.get("width"), height=raw.get("height"),
                                         rotation=raw.get("rotation"), is_scanned=raw.get("is_scanned"))
        if not raw_pages and pages:
            warnings.append("Adobe returned no page dimensions; pages were created from the page count.")
        return pages

    @staticmethod
    def _build_table(el: dict, page_number: int | None, number: int, order: int, section: str | None,
                     cells: list[dict], archive: ExtractionArchive, warnings: list[str]) -> Table:
        path = el["Path"]
        csv_files = [p for p in el.get("filePaths") or [] if isinstance(p, str) and p.lower().endswith(".csv")]
        records = cell_records(path, cells)
        header_count, merged = analyze_cells(path, cells)
        rows = []
        review = False
        source = "csv"
        if csv_files:
            try:
                rows = parse_csv(archive.read_bytes(csv_files[0]))
            except AppError:
                review = True
                warnings.append(f"CSV unavailable or invalid for table {number}; attempting source-cell fallback.")
        if not rows:
            source = "source_cells" if records else "unavailable"
            rows = rows_from_cells(records)
            review = True
            warnings.append(f"Table '{path}' on page {page_number} has no usable CSV; source cells retained where available.")
        additional_rows = {}
        if len(csv_files) > 1:
            review = True
            warnings.append(f"Table {number} references multiple CSVs; additional renditions retained separately.")
            for filename in csv_files[1:]:
                try:
                    additional_rows[filename] = parse_csv(archive.read_bytes(filename))
                except AppError:
                    warnings.append(f"Additional CSV for table {number} could not be read.")
        # All-TH tables and inconsistent tags are ambiguous. Never move every row into headers.
        header_status = "tagged" if 0 < header_count < len(rows) else "unknown"
        if header_status == "unknown":
            header_count = 0
            review = True
        if rows and not any(cell.strip() for row in rows for cell in row):
            review = True
        attrs = el.get("attributes") or {}
        if type(attrs.get("NumRow")) is int and attrs["NumRow"] != len(rows):
            review = True
        if type(attrs.get("NumCol")) is int and attrs["NumCol"] != max((len(r) for r in rows), default=0):
            review = True
        return Table(table_id=f"table_{number:03d}", source_page=page_number, reading_order=order,
            section_heading=section, source_path=path, source_file=csv_files[0] if csv_files else None,
            bounds=el.get("Bounds"), header_rows=rows[:header_count], rows=rows[header_count:], row_count=len(rows),
            column_count=max((len(r) for r in rows), default=0), merged_cells=merged, attributes=attrs,
            source_cells=records, header_status=header_status, row_source=source, requires_review=review,
            additional_csv_rows=additional_rows)
