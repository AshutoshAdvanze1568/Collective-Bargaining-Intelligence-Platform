"""Schema and source validation. Matching is exact after normalization; nothing is fuzzy."""
import re
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from app.services.domain_schema import MODELS
from app.services.source_index import SourceIndex, Unit
from app.services.text_values import find_dates, find_numbers, normalize, parse_money
from app.services.wage_extractor import _period_bounds


_RESERVED = ("source", "source_page", "source_pages", "source_clause", "source_evidence",
             "validation_issues", "record_validation_status", "approved_for_benchmarking",
             "classification_id", "field_sources")
_RATE_UNITS = {"hourly": "hour", "per hour": "hour", "hr": "hour", "daily": "day", "weekly": "week",
               "bi-weekly": "biweekly", "monthly": "month", "annual": "year", "annually": "year",
               "yearly": "year", "per annum": "year"}
_CLAUSE = re.compile(r"\d+(?:\.\d+)+")

_GENERIC_JOB_TITLE = re.compile(
    r"^(?:(?:all|eligible|covered|affected|other)\s+)?"
    r"(?:(?:full[- ]time|part[- ]time|permanent|temporary|casual)\s+)?"
    r"(?:employees?|workers?|staff|members?|bargaining unit members?)$",
    re.I,
)

class Rejection(Exception):
    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind, self.reason = kind, reason


def normalize_data(category: str, data: dict) -> dict:
    """Safe format fixes only: no value is added that the candidate did not already state."""
    result: dict[str, Any] = {k: v for k, v in data.items() if k not in _RESERVED and v is not None and v != ""}
    fields = MODELS[category].model_fields
    if "category" in fields:
        result.setdefault("category", category)
    if "title" in fields and "title" not in result and "name" in result:
        result["title"] = result.pop("name")
    if isinstance(result.get("rate_unit"), str):
        unit = result["rate_unit"].strip().casefold()
        result["rate_unit"] = _RATE_UNITS.get(unit, unit)
    for key, value in list(result.items()):
        annotation = str(fields[key].annotation) if key in fields else ""
        if not isinstance(value, str):
            if "list" in annotation and not isinstance(value, list):
                result[key] = [value]
            continue
        text = value.strip()
        if ("float" in annotation or "int" in annotation) and re.fullmatch(r"\$?\s?[\d,]+(\.\d+)?%?", text):
            number = text.strip("$% ").replace(",", "")
            result[key] = float(number) if "." in number else int(number)
        elif "bool" in annotation.lower() and text.casefold() in ("yes", "no", "true", "false"):
            result[key] = text.casefold() in ("yes", "true")
        elif "list" in annotation:
            result[key] = [text]
    return result


def _locate_quote(index: SourceIndex, page: int, block: int, quote: str) -> list[Unit]:
    """Find an exact quotation in the cited block, or spanning adjacent units (also across pages)."""
    wanted = normalize(quote)
    if not wanted:
        return []
    cited = [u for u in index.units if u.page == page and u.block == block]
    for unit in cited:
        if wanted in normalize(unit.text):
            return [unit]
    if not cited:
        return []
    start = index.order[cited[0].sid]
    for first in range(max(start - 3, 0), start + len(cited)):
        joined = ""
        for last in range(first, min(first + len(cited) + 6, len(index.units))):
            joined = (joined + " " + normalize(index.units[last].text)).strip()
            if wanted in joined and last >= start:
                return index.units[first:last + 1]
    return []


def resolve_evidence(index: SourceIndex, candidate: dict) -> list[tuple[Unit, str]]:
    """Return (unit, quote) pairs from source IDs, or from legacy page/block quotations."""
    pairs: dict[str, tuple[Unit, str]] = {}
    for sid in candidate.get("source_ids") or []:
        unit = index.by_id.get(str(sid).strip("[] "))
        if unit is None:
            raise Rejection("evidence", f"Unknown source ID {sid}")
        pairs[unit.sid] = (unit, unit.text)
    for item in candidate.get("evidence") or []:
        try:
            units = _locate_quote(index, int(item["page_number"]), int(item["block_index"]), str(item["quote"]))
        except (KeyError, TypeError, ValueError):
            units = []
        if not units:
            raise Rejection("evidence", f"Unmatched source evidence: {str(item)[:200]}")
        for unit in units:
            pairs[unit.sid] = (unit, str(item["quote"]) if len(units) == 1 else unit.text)
    if not pairs:
        raise Rejection("evidence", "No source evidence cited")
    return sorted(pairs.values(), key=lambda pair: index.order[pair[0].sid])

def _evidence_dates(units: list[Unit]) -> set[date]:
    """Resolve explicit dates and unambiguous shared-year date ranges."""
    dates = set()

    for unit in units:
        dates.update(find_dates(unit.text))

        for text in unit.cells or [unit.text]:
            dates.update(find_dates(text))
            bounds = _period_bounds(text)

            if bounds is not None and bounds[1] is not None:
                start, end = bounds
                dates.add(date.fromisoformat(start))
                dates.add(date.fromisoformat(end))

    return dates

def _value_issues(
    data: Any,
    numbers: set[Decimal],
    dates: set[date],
    path: str = "",
) -> list[str]:
    """Validate numerical values and dates against cited source evidence."""

    if isinstance(data, dict):
        return [
            issue
            for key, value in data.items()
            if key not in ("wage_year", "rate_text")
            for issue in _value_issues(
                value,
                numbers,
                dates,
                f"{path}.{key}" if path else key,
            )
        ]

    if isinstance(data, list):
        return [
            issue
            for index, item in enumerate(data)
            if isinstance(item, (dict, list))
            for issue in _value_issues(
                item,
                numbers,
                dates,
                f"{path}[{index}]",
            )
        ]

    if isinstance(data, (int, float)) and not isinstance(data, bool):

        if path == "coverage_period.value" and data == 1:
            return []

        if Decimal(str(data)) not in numbers:
            return [
                f"{path}={data:g} is not stated in the cited text"
            ]

        return []

    if isinstance(data, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}", data
    ):
        try:
            parsed_date = date.fromisoformat(data)
        except ValueError:
            return [f"{path}={data} is not a valid date"]

        if parsed_date not in dates:
            return [
                f"{path}={data} is not stated in the cited text"
            ]

    return []

def _wage_cell_issues(record: dict, units: list[Unit], cell: Any) -> list[str]:
    """Verify the exact monetary value in the cited salary cell."""
    if not isinstance(cell, dict):
        return ["Wage source cell not established"]

    table_id = cell.get("table_id")
    row = cell.get("row")
    column = cell.get("column")

    if not table_id or type(row) is not int or type(column) is not int:
        return ["Invalid wage source cell reference"]

    if row < 1 or column < 0:
        return ["Invalid wage source cell coordinates"]

    matches = [
        unit for unit in units
        if unit.table_id == table_id and unit.row == row
    ]

    if len(matches) != 1:
        return ["Wage source row not established in cited evidence"]

    cells = matches[0].cells or []

    if column >= len(cells):
        return ["Wage source column is outside the cited row"]

    cell_text = str(cells[column]).strip()

    if "%" in cell_text:
        return ["Percentage cell cannot establish a monetary wage"]

    amount = parse_money(cell_text)

    if amount is None:
        return ["Wage source cell does not contain a valid monetary rate"]

    if Decimal(str(amount)) != Decimal(str(record["rate"])):
        return ["Wage amount does not match the cited source cell"]

    return []

def _wage_issues(record: dict, units: list[Unit], from_parser: bool) -> list[str]:
    issues = []
    if not record.get("rate_unit"):
        issues.append("Wage unit not established")
    if not record.get("effective_date"):
        issues.append("Wage effective date not established")
    elif record.get("wage_year") and int(record["effective_date"][:4]) != record["wage_year"]:
        issues.append("Wage year conflicts with effective date")
    if from_parser:
        return issues
    if any(u.table_id for u in units):
        issues.append("Wage read by the model from a table; verify column alignment")
    title, rate = normalize(record["job_title"]), Decimal(str(record["rate"]))
    if not any(title in normalize(u.text) and rate in find_numbers(u.text) for u in units):
        issues.append("Job title and wage are not stated together")
    return issues

def _wage_association_issues(
    record: dict,
    cell: dict,
    wage_cell_index: dict,
) -> list[str]:
    """Check wage fields against the deterministic cell mapping."""
    if not isinstance(cell, dict):
        return ["Wage source cell not established"]

    table_id = cell.get("table_id")
    row = cell.get("row")
    column = cell.get("column")

    if (
        not isinstance(table_id, str)
        or type(row) is not int
        or type(column) is not int
        or row < 1
        or column < 0
    ):
        return ["Invalid wage source cell reference"]

    matches = wage_cell_index.get((table_id, row, column), [])

    if not matches:
        return ["No deterministic mapping for the cited wage cell"]

    if len(matches) != 1:
        return ["Ambiguous deterministic wage cell mapping"]

    expected = matches[0]["data"]
    issues = []

    fields = (
        "job_title",
        "rate",
        "effective_date",
        "effective_until",
        "rate_unit",
        "pay_step",
        "pay_grade",
        "job_code",
    )

    for field in fields:
        actual = record.get(field)
        reference = expected.get(field)

        if field == "job_title":
            actual = normalize(actual or "")
            reference = normalize(reference or "")

        if actual != reference:
            issues.append(
                f"Wage {field} conflicts with deterministic cell mapping"
            )

    return issues

def _wage_adjustment_issues(record: dict, units: list[Unit]) -> list[str]:
    """Detect compensation provisions incorrectly classified as adjustments."""
    issues = []

    description = " ".join(
        str(record.get(field) or "")
        for field in ("category", "summary", "applies_to")
    ).casefold()

    differential = re.search(
        r"\b(?:salary|wage|officer|classification|pay)\s+differentials?\b"
        r"|\b(?:base|reference)\s+rate\s+(?:ratio|percentage)\b"
        r"|\b\d+(?:\.\d+)?\s*%\s+of\b",
        description,
    )

    if differential:
        issues.append(
            "Possible salary differential classified as a wage adjustment"
        )

    amount = record.get("adjustment_amount")
    percentage = record.get("adjustment_percentage")

    if amount is not None and any(u.table_id for u in units):
        issues.append(
            "Monetary adjustment extracted from a table; "
            "verify that the amount is a change rather than a salary"
        )

    if amount is None and percentage is None:
        issues.append("Wage adjustment amount or percentage not established")

    return issues

def _validate_semantics(category: str, record: dict) -> None:
    """Reject records that violate essential business rules."""
    if category in {"wages", "job_classifications"}:
        title = normalize(record.get("job_title") or "")

        if not title:
            raise Rejection("semantic", "Job title is missing")

        if _GENERIC_JOB_TITLE.fullmatch(title):
            raise Rejection(
                "semantic",
                "Employee applicability group is not a job classification",
            )

    if category == "wages":
        rate = record.get("rate")

        if rate is None or rate <= 0:
            raise Rejection(
                "semantic",
                "A benchmarkable wage must have a positive monetary rate",
            )
def validate(
    index: SourceIndex,
    candidate: Any,
    allowed: set[str] | None = None,
    primary: set[str] | None = None,
    wage_cell_index: dict | None = None,
) -> dict:
    """Return a record (approved or needing review) or raise Rejection."""
    if (
        not isinstance(candidate, dict)
        or candidate.get("category") not in MODELS
        or not isinstance(candidate.get("data"), dict)
    ):
        raise Rejection(
            "schema",
            "Candidate needs a known category and a data object",
        )

    category = candidate["category"]
    pairs = resolve_evidence(index, candidate)
    units = [u for u, _ in pairs]
    ids = {u.sid for u in units}

    if allowed is not None and not ids <= allowed:
        raise Rejection("evidence", "Cited source was not part of this request")

    if primary is not None and not ids & primary:
        raise Rejection("evidence", "Record is supported by context only")

    try:
        data = normalize_data(category, candidate["data"])
        record = MODELS[category].model_validate(data).model_dump(
            mode="json", exclude_none=True
        )
    except (ValidationError, ValueError) as exc:
        raise Rejection("schema", str(exc)[:1000]) from None

    text = "\n".join(u.text for u in units)

    _validate_semantics(category, record)

    issues = list(candidate.get("issues", []))
    issues += _value_issues(
        record, find_numbers(text), _evidence_dates(units)
    )

    if category == "wages":
        from_parser = candidate.get("origin") == "wage_parser"
        cell = candidate.get("cell")

        issues += _wage_issues(record, units, from_parser)

        if from_parser or cell is not None:
            issues += _wage_cell_issues(record, units, cell)

            if wage_cell_index is not None:
                issues += _wage_association_issues(
                    record, cell, wage_cell_index
                )

    if category == "wage_adjustments":
        issues += _wage_adjustment_issues(record, units)

    if (
        category == "job_classifications"
        and normalize(record["job_title"]) not in normalize(text)
    ):
        issues.append("Job title is not stated in the cited text")

    for start, end in (
        ("effective_date", "expiry_date"),
        ("effective_date", "effective_until"),
    ):
        if record.get(start) and record.get(end) and record[end] < record[start]:
            issues.append(f"{end} is earlier than {start}")

    pages = sorted({u.page for u in units})

    if set(pages) & index.suspect_pages:
        issues.append("Cited page has possible OCR or numeric extraction damage")

    clause_ids = list(
        dict.fromkeys(u.clause_id for u in units if u.clause_id)
    )
    numbered = [
        c for c in clause_ids
        if index.clause_by_id[c]["clause_number"]
    ]

    clause_id = numbered[0] if len(numbered) == 1 else None
    printed = _CLAUSE.search(str(candidate.get("source_clause") or ""))

    if printed:
        matches = [
            c for c in numbered
            if index.clause_by_id[c]["clause_number"] == printed.group(0)
        ]
        clause_id = matches[0] if len(matches) == 1 else None

        if not matches:
            issues.append("Printed clause reference does not match the cited source")

    source: dict[str, Any] = {
        "clause_id": clause_id,
        "page_start": pages[0],
        "page_end": pages[-1],
    }

    table_ids = sorted({u.table_id for u in units if u.table_id})

    if table_ids:
        source["table_ids"] = table_ids

    if candidate.get("cell"):
        source["cell"] = candidate["cell"]

    record.update(
        source=source,
        source_clause=(
            index.clause_by_id[clause_id]["clause_number"]
            if clause_id else None
        ),
        source_page=pages[0],
        source_pages=pages,
        source_evidence=[
            {
                "page_number": u.page,
                "block_index": u.block,
                "source_id": u.sid,
                "quote": quote,
            }
            for u, quote in pairs
        ],
        extraction_method=candidate.get("origin", "llm"),
        validation_issues=list(dict.fromkeys(issues)),
    )

    set_status(record)
    return record

def set_status(record: dict) -> None:
    approved = not record["validation_issues"]
    record["record_validation_status"] = "evidence_matched" if approved else "requires_review"
    record["approved_for_benchmarking"] = approved
