
"""Stable source identifiers and clause catalog over Level 2 content."""

import re
from collections import Counter
from dataclasses import dataclass, field

from app.services.text_values import normalize, suspect_amounts


# Document structure patterns
_HEADING = re.compile(
    r"^ARTICLE\s+(\d+(?:\.\d+)*[A-Z]?)\s*[-–—:]?\s*(.*)$", re.I
)
_NUMBER = re.compile(r"^(\d{1,3}\.\d{1,3}(?:\.\d{1,3})*)(?:\s+|$)")
_APPENDIX = re.compile(
    r"""^(?:APPENDIX|SCHEDULE|ANNEX|ATTACHMENT)\s*["'“”‘’]?[A-Z0-9]+"""
    r"""["'“”‘’]?(?:\s*[-–—:]?\s*.*)?$""", re.I
)
_SUPPLEMENT = re.compile(
    r"^(?:LETTER OF (?:AGREEMENT|UNDERSTANDING|INTENT)|"
    r"MEMORANDUM OF (?:AGREEMENT|UNDERSTANDING|SETTLEMENT))\b.{0,100}$",
    re.I
)
_SIGNATURE = re.compile(
    r"^(?:SIGNED AT|SIGNED ON|DATED AT|DATED THIS|"
    r"IN WITNESS WHEREOF|EXECUTED AT)\b", re.I
)
_TOC_LINE = re.compile(r"\.{4,}\s*\d+\s*$")
_TOC_HEADING = re.compile(r"^(?:TABLE OF CONTENTS|CONTENTS|INDEX)$", re.I)
_TOC_ENTRY = re.compile(
    r"^(?:ARTICLE|APPENDIX|SCHEDULE|ANNEX)\s*.+?\s*\d{1,3}\s*$", re.I
)


class SourceError(ValueError):
    """Level 2 content cannot be indexed."""


def _safe_text(value: object) -> str:
    """Normalize cell values without introducing artificial null text."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return ""


@dataclass
class Unit:
    """Smallest citable piece of extracted content."""

    sid: str
    page: int
    block: int
    text: str
    row: int | None = None
    table_id: str | None = None
    clause_id: str | None = None
    cells: list[str] = field(default_factory=list)
    is_toc: bool = False
    is_header: bool = False
    section_type: str | None = None
    section_title: str | None = None


@dataclass
class SourceIndex:
    """Indexed document content and source lookup mappings."""

    units: list[Unit]
    tables: list[dict]
    clauses: list[dict]
    page_numbers: list[int]
    suspect_pages: set[int]

    def __post_init__(self) -> None:
        self.by_id = {u.sid: u for u in self.units}
        self.table_by_id = {t["table_id"]: t for t in self.tables}
        self.order = {u.sid: i for i, u in enumerate(self.units)}
        self.clause_by_id = {c["clause_id"]: c for c in self.clauses}


def _table_units(
    table: dict, page: int, block: int, table_id: str
) -> list[Unit]:
    """Index table rows while preserving headers and additional cell text."""
    prefix = f"P{page:03d}-B{block:03d}"
    headers = table.get("headers") or []
    rows = headers + (table.get("rows") or [])
    header_count = len(headers)
    units = []

    for i, row in enumerate(rows, 1):
        cells = [_safe_text(cell) for cell in row]
        units.append(
            Unit(
                sid=f"{prefix}-R{i:02d}",
                page=page,
                block=block,
                text=" | ".join(cells),
                row=i,
                table_id=table_id,
                cells=cells,
                is_header=i <= header_count,
            )
        )

    # Preserve text available only in alternative cell representations.
    known = normalize(" ".join(u.text for u in units))
    extras = []

    source_cells = table.get("source_cells") or []
    merged_cells = table.get("merged_cells") or []

    for cell in source_cells + merged_cells:
        if isinstance(cell, dict):
            extras.append(cell.get("text"))
            extras.extend(cell.get("text_fragments") or [])

    for group in table.get("additional_rows") or []:
        for row in group or []:
            extras.append(" | ".join(_safe_text(cell) for cell in row))

    for value in extras:
        text = _safe_text(value)
        normalized = normalize(text)

        if normalized and normalized not in known:
            known += " " + normalized
            units.append(
                Unit(
                    sid=f"{prefix}-A{len(units) + 1:02d}",
                    page=page,
                    block=block,
                    text=text,
                    table_id=table_id,
                )
            )

    return units


def _detect_toc_pages(pages: list[dict]) -> set[int]:
    """Identify contents pages using headings and entry density."""
    toc_pages = set()
    toc_active = False

    for page in sorted(pages, key=lambda p: p["page_number"]):
        number = page["page_number"]
        texts = [
            _safe_text(block.get("text"))
            for block in page.get("content", [])
            if "text" in block
        ]
        texts = [text for text in texts if text]

        if not texts:
            continue

        explicit_heading = any(_TOC_HEADING.fullmatch(t) for t in texts)
        toc_entries = sum(
            bool(_TOC_ENTRY.fullmatch(t)) or bool(_TOC_LINE.search(t))
            for t in texts
        )
        entry_ratio = toc_entries / len(texts)
        has_clause_body = any(_NUMBER.match(t) for t in texts)

        if explicit_heading and not has_clause_body:
            toc_pages.add(number)
            toc_active = True
        elif (
            not has_clause_body
            and toc_entries >= 4
            and entry_ratio >= 0.5
            and (toc_active or number <= 5)
        ):
            toc_pages.add(number)
            toc_active = True
        else:
            toc_active = False

    return toc_pages


def _read_units(content: dict) -> tuple[list[Unit], list[dict], list[int]]:
    """Convert Level 2 pages into ordered text and table units."""
    pages = content.get("pages")

    if not isinstance(pages, list) or not pages:
        raise SourceError("Level 2 has no pages")

    numbers = [p.get("page_number") for p in pages]

    if (
        any(type(n) is not int or n < 1 for n in numbers)
        or len(set(numbers)) != len(numbers)
    ):
        raise SourceError("Invalid or duplicate page number")

    units, tables = [], []
    toc_pages = _detect_toc_pages(pages)

    for page in sorted(pages, key=lambda p: p["page_number"]):
        number = page["page_number"]

        for index, block in enumerate(page["content"], 1):
            if "table" in block:
                table_id = f"T-{number}-{index}"
                table = block["table"]

                tables.append({
                    **table,
                    "table_id": table_id,
                    "page_number": number,
                    "block_index": index,
                })

                table_units = _table_units(table, number, index, table_id)

                if number in toc_pages:
                    for unit in table_units:
                        unit.is_toc = True

                units.extend(table_units)

            elif "text" in block:
                raw_text = block["text"]
                text = (
                    raw_text if isinstance(raw_text, str)
                    else _safe_text(raw_text)
                )

                units.append(
                    Unit(
                        sid=f"P{number:03d}-B{index:03d}",
                        page=number,
                        block=index,
                        text=text,
                        is_toc=number in toc_pages,
                    )
                )
            else:
                raise SourceError("Unknown Level 2 content block type")

    return units, tables, sorted(numbers)


def _assign_clauses(units: list[Unit]) -> list[dict]:
    """Reconstruct document sections and assign source units to clauses."""
    clauses: list[dict] = []
    counts: Counter = Counter()

    article: str | None = None
    title: str | None = None
    current: dict | None = None

    supplement = False
    section_type = "unclassified"

    def start(number: str | None, unit: Unit, kind: str) -> dict:
        base = (
            f"CL-{number}" if number
            else f"CL-{kind}-{unit.page}-{unit.block}"
        )
        counts[base] += 1

        clause = {
            "clause_id": (
                base if counts[base] == 1
                else f"{base}-{counts[base]}"
            ),
            "article_number": article,
            "article_title": title,
            "clause_number": number,
            "kind": kind,
            "in_supplement": supplement,
            "page_start": unit.page,
            "page_end": unit.page,
            "original_text": "",
            "source_blocks": [],
            "table_ids": [],
        }
        clauses.append(clause)
        return clause

    for unit in units:
        stripped = unit.text.strip()
        heading_candidate = not unit.table_id and not unit.is_toc
        heading = _HEADING.fullmatch(stripped) if heading_candidate else None
        first = unit.cells[0] if unit.cells else stripped

        numbered = (
            _NUMBER.match(first)
            if article and not supplement
            and not unit.is_toc and not unit.is_header
            else None
        )

        if unit.is_toc:
            article, title, supplement = None, "Table of Contents", False
            section_type = "toc"

            if current is None or current["article_title"] != title:
                current = start(None, unit, "unclassified")

        elif heading_candidate and _SUPPLEMENT.fullmatch(stripped):
            article, title, supplement = None, stripped, True
            section_type = "supplement"
            current = start(None, unit, "supplement")

        elif heading_candidate and _APPENDIX.fullmatch(stripped):
            article, title, supplement = None, stripped, False
            section_type = "appendix"
            current = start(None, unit, "unclassified")

        elif heading_candidate and _SIGNATURE.match(stripped):
            article, title, supplement = None, "Signature Section", False
            section_type = "signature"
            current = start(None, unit, "unclassified")

        elif heading:
            article, title, supplement = heading.group(1), heading.group(2), False
            section_type = "article"
            current = start(None, unit, "article_heading")

        elif numbered:
            clause_number = numbered.group(1)

            if clause_number == article or clause_number.startswith(f"{article}."):
                current = start(clause_number, unit, "numbered")

        elif current is None or section_type == "toc":
            article, title, supplement = None, None, False
            section_type = "unclassified"
            current = start(None, unit, "unclassified")

        # Associate each source unit with its active document section.
        unit.clause_id = current["clause_id"]
        unit.section_type = section_type
        unit.section_title = title

        current["page_end"] = unit.page
        current["original_text"] += (
            "\n" if current["original_text"] else ""
        ) + unit.text

        ref = {"page_number": unit.page, "block_index": unit.block}

        if ref not in current["source_blocks"]:
            current["source_blocks"].append(ref)

        if unit.table_id and unit.table_id not in current["table_ids"]:
            current["table_ids"].append(unit.table_id)

    return clauses


def build_index(content: dict) -> SourceIndex:
    """Build the document source index used by Level 3 extraction."""
    units, tables, numbers = _read_units(content)

    suspect = set(
        (content.get("extraction_quality") or {}).get("suspect_pages", [])
    )
    suspect |= {u.page for u in units if suspect_amounts(u.text)}

    return SourceIndex(
        units=units,
        tables=tables,
        clauses=_assign_clauses(units),
        page_numbers=numbers,
        suspect_pages=suspect,
    )
