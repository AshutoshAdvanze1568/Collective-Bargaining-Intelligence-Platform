"""Deterministic wage-grid parsing. A table is mapped completely or left for review."""
import re
from dataclasses import dataclass, field

from app.services.source_index import SourceIndex, Unit
from app.services.text_values import find_dates, parse_money

_TITLE = re.compile(r"classification|position|job title|occupation|^title$", re.I)
_GRADE = re.compile(r"^(?:pay |wage |salary )?(?:grade|band|level)\b", re.I)
_CODE = re.compile(r"^(?:job |class )?code\b", re.I)
_STEP = re.compile(r"\b(?:step\s*\w+|start(?:ing)?|probation\w*|job rate|minimum|maximum|"
                   r"(?:after\s+)?\d+\s*(?:months?|years?|hours)|[1-9](?:st|nd|rd|th) year)\b", re.I)
_UNITS = (("hour", r"hourly|per hour|/\s?hr\b"), ("biweekly", r"bi-?weekly"), ("week", r"weekly|per week"),
          ("month", r"monthly|per month"), ("year", r"annual|per annum|yearly|per year"))


@dataclass
class WageParse:
    candidates: list[dict] = field(default_factory=list)
    mapped_tables: set[str] = field(default_factory=set)
    unmapped_tables: set[str] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Layout:
    title: int
    grade: int | None
    code: int | None
    columns: dict[int, tuple]  # column -> (effective date or None, step or None)
    headers: list[Unit]
    width: int


def _unit_of(texts: list[str]) -> str | None:
    for text in texts:  # nearest text first
        found = {unit for unit, pattern in _UNITS if re.search(pattern, text, re.I)}
        if "biweekly" in found:
            found.discard("week")
        if found:
            return found.pop() if len(found) == 1 else None
    return None


def _spread_merged(table: dict, header_rows: list[Unit]) -> list[list[str]]:
    """Copy a merged header cell across the columns it spans, using explicit cell coordinates only."""
    grid = [list(u.cells) for u in header_rows]
    for cell in table.get("source_cells", []):
        row, column, span = cell.get("row_index"), cell.get("column_index"), cell.get("col_span", 1)
        if span > 1 and column is not None and row is not None and row < len(grid):
            for target in range(column, min(column + span, len(grid[row]))):
                grid[row][target] = grid[row][target] or cell.get("text", "")
    return grid


def _layout(table: dict, rows: list[Unit], caption: list[Unit]) -> _Layout | None:
    first_data = next((i for i, u in enumerate(rows) if any(parse_money(c) is not None for c in u.cells)), 0)
    headers = rows[:first_data]
    if not headers:
        return None
    grid = _spread_merged(table, headers)
    width = max(len(u.cells) for u in rows)
    labels = [[row[i] for row in grid if i < len(row) and row[i]] for i in range(width)]

    def column(pattern: re.Pattern) -> int | None:
        return next((i for i in range(width) if any(pattern.search(t) for t in labels[i])), None)

    title, grade, code = column(_TITLE), column(_GRADE), column(_CODE)
    if title is None:
        return None
    caption_dates = {d for u in caption for d in find_dates(u.text)}
    columns = {}
    for i in range(width):
        if i in (title, grade, code):
            continue
        text = " ".join(labels[i])
        dates = find_dates(text)
        step = _STEP.search(text)
        effective = dates[0] if len(dates) == 1 else \
            next(iter(caption_dates)) if not dates and len(caption_dates) == 1 else None
        if dates or step:
            columns[i] = (effective.isoformat() if effective else None, step.group(0) if step else None)
    return _Layout(title, grade, code, columns, headers, width) if columns else None


def _parse_rows(layout: _Layout, rows: list[Unit], unit: str | None, caption: list[Unit],
                issues: list[str]) -> tuple[list[dict], list[str]]:
    candidates, problems = [], []
    caption_ids = [u.sid for u in caption if find_dates(u.text) or (unit and _unit_of([u.text]))]
    for row in rows:
        if row in layout.headers:
            continue
        cells = row.cells + [""] * (layout.width - len(row.cells))
        title = cells[layout.title].strip()
        values = {i: cells[i].strip() for i in layout.columns if cells[i].strip()}
        unmapped = [c for i, c in enumerate(cells)
                    if parse_money(c) is not None and i not in layout.columns and i not in (layout.grade, layout.code)]
        if unmapped or (values and not title):
            problems.append(f"{row.sid}: amount without a column or classification")
            continue
        for i, text in values.items():
            amount = parse_money(text)
            if amount is None:
                problems.append(f"{row.sid}: unreadable amount '{text}'")
                continue
            effective, step = layout.columns[i]
            data = {"job_title": title, "rate": float(amount), "rate_text": text, "rate_unit": unit,
                    "effective_date": effective, "wage_year": int(effective[:4]) if effective else None,
                    "pay_step": step,
                    "pay_grade": cells[layout.grade].strip() or None if layout.grade is not None else None,
                    "job_code": cells[layout.code].strip() or None if layout.code is not None else None}
            sources = [u.sid for u in layout.headers] + caption_ids + [row.sid]
            candidates.append({"category": "wages", "data": data, "source_ids": list(dict.fromkeys(sources)),
                               "source_clause": None, "origin": "wage_parser", "issues": list(issues),
                               "cell": {"table_id": row.table_id, "row": row.row, "column": i}})
    return candidates, problems


def extract_wages(index: SourceIndex) -> WageParse:
    result = WageParse()
    previous: tuple[_Layout, str | None, int] | None = None
    for table in index.tables:
        rows = [u for u in index.units if u.table_id == table["table_id"] and u.row]
        if not rows:
            continue
        position = index.order[rows[0].sid]
        caption = [u for u in index.units[max(position - 4, 0):position] if not u.table_id][::-1]
        layout = _layout(table, rows, caption)
        unit = _unit_of([" ".join(u.text for u in layout.headers)] + [u.text for u in caption]) if layout else None
        issues = []
        if layout is None and previous and table["page_number"] == previous[2] + 1 \
                and table["block_index"] == 1 and max(len(u.cells) for u in rows) == previous[0].width:
            layout, unit = previous[0], previous[1]
            issues.append("Header inherited from the previous page table; confirm continuation")
        if layout is None:
            money = any(parse_money(c) is not None for u in rows for c in u.cells)
            context = " ".join(u.text for u in caption + rows)
            if money and re.search(r"wage|salar|hourly|rate of pay|classification", context, re.I):
                result.unmapped_tables.add(table["table_id"])
                result.warnings.append(f"Possible wage table {table['table_id']} could not be mapped")
            continue
        if table.get("requires_review") and table.get("header_status") != "unknown":
            issues.append("Level 1 flagged the table structure for review")
        candidates, problems = _parse_rows(layout, rows, unit, caption, issues)
        result.candidates.extend(candidates)
        result.warnings.extend(problems)
        alternative = any(u.table_id == table["table_id"] and not u.row for u in index.units)
        (result.unmapped_tables if problems or alternative or not candidates
         else result.mapped_tables).add(table["table_id"])
        previous = (layout, unit, table["page_number"])
    return result
