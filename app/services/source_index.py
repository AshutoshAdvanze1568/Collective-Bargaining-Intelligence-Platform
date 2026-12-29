"""Stable source identifiers and a clause catalog over Level 2 content."""
import re
from collections import Counter
from dataclasses import dataclass, field

from app.services.text_values import normalize, suspect_amounts

_HEADING = re.compile(r"^ARTICLE\s+(\d+[A-Z]?)\s*[-–—:]?\s*(.*)$", re.I)
_NUMBER = re.compile(r"^(\d{1,3}\.\d{1,3}(?:\.\d{1,3})*)(?:\s+|$)")
_SUPPLEMENT = re.compile(r"^(?:LETTER OF (?:AGREEMENT|UNDERSTANDING|INTENT)|MEMORANDUM OF "
                         r"(?:AGREEMENT|UNDERSTANDING|SETTLEMENT))\b.{0,80}$", re.I)
_TOC_LINE = re.compile(r"\.{4,}\s*\d*\s*$")


class SourceError(ValueError):
    """Level 2 content cannot be indexed."""


@dataclass
class Unit:
    """Smallest citable piece: a text block, a table row, or an extra table cell."""

    sid: str
    page: int
    block: int
    text: str
    row: int | None = None
    table_id: str | None = None
    clause_id: str | None = None
    cells: list[str] = field(default_factory=list)
    is_toc: bool = False


@dataclass
class SourceIndex:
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


def _table_units(table: dict, page: int, block: int, table_id: str) -> list[Unit]:
    prefix = f"P{page:03d}-B{block:03d}"
    rows = table.get("headers", []) + table.get("rows", [])
    units = [Unit(f"{prefix}-R{i:02d}", page, block, " | ".join(str(c).strip() for c in row),
                  row=i, table_id=table_id, cells=[str(c).strip() for c in row])
             for i, row in enumerate(rows, 1)]
    # Keep text that only exists in alternative cell representations.
    known = normalize(" ".join(u.text for u in units))
    extras = [t for c in table.get("source_cells", []) + table.get("merged_cells", [])
              for t in [c.get("text", ""), *c.get("text_fragments", [])]]
    extras += [" | ".join(row) for group in table.get("additional_rows", []) for row in group]
    for text in extras:
        if isinstance(text, str) and text.strip() and normalize(text) not in known:
            known += " " + normalize(text)
            units.append(Unit(f"{prefix}-A{len(units) + 1:02d}", page, block, text.strip(), table_id=table_id))
    return units


def _read_units(content: dict) -> tuple[list[Unit], list[dict], list[int]]:
    pages = content.get("pages")
    if not isinstance(pages, list) or not pages:
        raise SourceError("Level 2 has no pages")
    numbers = [p.get("page_number") for p in pages]
    if any(type(n) is not int or n < 1 for n in numbers) or len(set(numbers)) != len(numbers):
        raise SourceError("Invalid or duplicate page number")
    units, tables = [], []
    for page in sorted(pages, key=lambda p: p["page_number"]):
        number = page["page_number"]
        for index, block in enumerate(page["content"], 1):
            if "table" in block:
                table_id = f"T-{number}-{index}"
                tables.append({"table_id": table_id, "page_number": number, "block_index": index,
                               **block["table"]})
                units.extend(_table_units(block["table"], number, index, table_id))
            elif "text" in block:
                units.append(Unit(f"P{number:03d}-B{index:03d}", number, index, block["text"],
                                  is_toc=bool(_TOC_LINE.search(block["text"]))))
            else:
                raise SourceError("Unknown Level 2 content block type")
    return units, tables, sorted(numbers)


def _assign_clauses(units: list[Unit]) -> list[dict]:
    """Conservative clause index; also records the clause of every unit."""
    clauses: list[dict] = []
    counts: Counter = Counter()
    article: str | None = None
    title: str | None = None
    supplement = False
    current: dict | None = None

    def start(number: str | None, unit: Unit, kind: str) -> dict:
        base = f"CL-{number}" if number else f"CL-{kind}-{unit.page}-{unit.block}"
        counts[base] += 1
        clause: dict = {"clause_id": base if counts[base] == 1 else f"{base}-{counts[base]}",
                  "article_number": article, "article_title": title, "clause_number": number, "kind": kind,
                  "in_supplement": supplement, "page_start": unit.page, "page_end": unit.page,
                  "original_text": "", "source_blocks": [], "table_ids": []}
        clauses.append(clause)
        return clause

    for unit in units:
        stripped = unit.text.strip()
        heading = None if unit.table_id or unit.is_toc else _HEADING.fullmatch(stripped)
        first = unit.cells[0] if unit.cells else stripped
        numbered = _NUMBER.match(first) if article and not supplement and not unit.is_toc else None
        if not unit.table_id and not unit.is_toc and _SUPPLEMENT.fullmatch(stripped):
            article, title, supplement = None, stripped, True
            current = start(None, unit, "supplement")
        elif heading:
            article, title, supplement = heading.group(1), heading.group(2), False
            current = start(None, unit, "article_heading")
        elif numbered and numbered.group(1).split(".")[0] == article:
            current = start(numbered.group(1), unit, "numbered")
        elif current is None:
            current = start(None, unit, "unclassified")
        unit.clause_id = current["clause_id"]
        current["page_end"] = unit.page
        current["original_text"] += ("\n" if current["original_text"] else "") + unit.text
        ref = {"page_number": unit.page, "block_index": unit.block}
        if ref not in current["source_blocks"]:
            current["source_blocks"].append(ref)
        if unit.table_id and unit.table_id not in current["table_ids"]:
            current["table_ids"].append(unit.table_id)
    return clauses


def build_index(content: dict) -> SourceIndex:
    units, tables, numbers = _read_units(content)
    suspect = set(content.get("extraction_quality", {}).get("suspect_pages", []))
    suspect |= {u.page for u in units if suspect_amounts(u.text)}
    return SourceIndex(units, tables, _assign_clauses(units), numbers, suspect)
