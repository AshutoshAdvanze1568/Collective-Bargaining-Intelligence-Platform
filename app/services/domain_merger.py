"""Consolidate records without overwriting values or merging different groups or periods."""

import json
import re
from copy import deepcopy
from decimal import Decimal
from dataclasses import dataclass, field
from typing import Any

from app.services.domain_schema import ARRAY_CATEGORIES
from app.services.domain_validator import set_status
from app.services.source_index import SourceIndex
from app.services.text_values import normalize, parse_money


_PROVENANCE = {
    "source", "source_clause", "source_page", "source_pages",
    "source_evidence", "extraction_method", "validation_issues",
    "record_validation_status", "approved_for_benchmarking",
    "classification_id", "source_references", "rate_text", "currency",
}

_JOB_KEYS = (
    "job_title", "job_code", "pay_grade", "job_group", "employment_type",
)

_WAGE_IDENTITY_FIELDS = (
    "job_title", "job_code", "pay_grade", "pay_step", "job_group",
    "employment_type", "effective_date", "effective_until",
    "rate_unit", "currency",
)

_OCR_WARNING = "Cited page has possible OCR or numeric extraction damage"
_CURRENCY_REVIEW_WARNING = "Currency supplied by model for the same salary cell; confirm currency from the agreement"
_CURRENCY_CONFLICT_WARNING = "Conflicting currencies for the same salary cell; review required"
_RESOLVED_DATE_WARNING = "Wage period conflict reconciled to deterministic source cell; review required"

_DIFFERENTIAL_LABEL = re.compile(
    r"\b(?:salary|wage|officer|classification|base[- ]rate)\s+(?:differentials?|ratios?|percentages?)\b", re.I,
)
_COMPENSATION_CHANGE = re.compile(
    r"\b(?:increase[ds]?|decrease[ds]?|raise[ds]?|reduction|increment|retroactive|"
    r"lump[\s-]+sum|additional|premium|allowance|bonus|overtime|adjusted\s+by)\b", re.I,
)
_REFERENCE_RATE = re.compile(r"\b(?:salary|wages?|rate|pay)\b", re.I)
_SALARY_RATIO = re.compile(
    r"(?<![\d.,-])(?P<number>\d+(?:\.\d+)?)\s*%\s+of\s+"
    r"(?P<basis>[^.;:\n|%]{1,100}?\b(?:salary|wages?|rate|pay)\b)", re.I,
)
_PERCENT_CELL = re.compile(r"(?P<number>\d+(?:\.\d+)?)\s*%")


@dataclass
class Merged:
    records: dict[str, list[dict]]
    metadata: dict
    bargaining_unit: dict
    conflicts: list[dict] = field(default_factory=list)


def _key(*values) -> str:
    """Generate a normalized identity key."""
    return json.dumps(
        [normalize(v) if isinstance(v, str) else v for v in values],
        sort_keys=True,
        default=str,
    )


def _wage_identity(record: dict) -> str:
    """Identify a contractual wage independently of its amount."""
    return _key(*(record.get(k) for k in _WAGE_IDENTITY_FIELDS))


def _wage_exact_identity(record: dict) -> str:
    """Identify a contractual wage including its monetary amount."""
    return _key(
        *(record.get(k) for k in _WAGE_IDENTITY_FIELDS),
        record.get("rate"),
    )


def _wage_cell_key(record: dict) -> tuple[str, int, int] | None:
    """Return a valid salary-cell identity when available."""
    cell = (record.get("source") or {}).get("cell")

    if not isinstance(cell, dict):
        return None

    table_id = cell.get("table_id")
    row = cell.get("row")
    column = cell.get("column")

    if (
        not isinstance(table_id, str)
        or not table_id
        or type(row) is not int
        or type(column) is not int
        or row < 1
        or column < 0
    ):
        return None

    return table_id, row, column


def _trusted_wage_parser(record: dict) -> bool:
    """Identify deterministic wages without substantive validation issues."""
    if record.get("extraction_method") != "wage_parser":
        return False

    if _wage_cell_key(record) is None:
        return False

    issues = set(record.get("validation_issues") or [])
    return not (issues - {_OCR_WARNING})


def _record_priority(record: dict, category: str) -> tuple[int, int]:
    """Rank equivalent records by evidence quality."""
    trusted_parser = (
        category == "wages" and _trusted_wage_parser(record)
    )
    clean = not record.get("validation_issues")
    return int(trusted_parser), int(clean)


def _source_ids(record: dict) -> set[str]:
    """Return cited source identifiers."""
    return {
        e["source_id"]
        for e in record.get("source_evidence", [])
    }


def _resolve_wage_cell(
    record: dict,
    index: SourceIndex,
) -> tuple[str, int, int] | None:
    """Resolve a wage to a unique cited monetary cell."""
    explicit = _wage_cell_key(record)
    matches = set()

    for sid in _source_ids(record):
        unit = index.by_id.get(sid)

        if unit is None or not unit.table_id or not unit.row or unit.is_header:
            continue

        for column, value in enumerate(unit.cells or []):
            cell = (unit.table_id, unit.row, column)

            if explicit is not None and cell != explicit:
                continue

            cell_text = str(value or "").strip()

            if "%" in cell_text:
                continue

            amount = parse_money(cell_text)

            if amount is not None and amount == record.get("rate"):
                matches.add(cell)

    return next(iter(matches)) if len(matches) == 1 else None


def _same_wage_source(
    first: dict,
    second: dict,
    index: SourceIndex | None,
) -> bool:
    """Distinguish matching salary cells from shared table headers."""
    if not (_source_ids(first) & _source_ids(second)):
        return False

    first_cell = _wage_cell_key(first)
    second_cell = _wage_cell_key(second)

    if first_cell and second_cell:
        return first_cell == second_cell

    if not first_cell and not second_cell:
        return True

    if index is None:
        return False

    resolved_first = _resolve_wage_cell(first, index)
    resolved_second = _resolve_wage_cell(second, index)

    return resolved_first is not None and resolved_first == resolved_second


def _compatible_wage_scope(first: dict, second: dict) -> bool:
    """Allow missing fields but prevent reconciliation across distinct scopes."""
    if _key(first.get("job_title")) != _key(second.get("job_title")):
        return False

    if first.get("rate") != second.get("rate"):
        return False

    fields = (
        "job_code", "pay_grade", "pay_step", "job_group",
        "employment_type", "currency", "rate_unit",
    )

    return all(
        first.get(k) is None or _key(first[k]) == _key(second.get(k))
        for k in fields
    )


def _reconcile_wage_variants(
    rows: list[dict],
    index: SourceIndex,
    conflicts: list[dict],
) -> list[dict]:
    """Reconcile date and completeness variants backed by the same source cell."""
    mappings: dict[tuple[str, int, int], list[dict]] = {}

    for record in rows:
        if record.get("extraction_method") == "wage_parser":
            cell = _resolve_wage_cell(record, index)

            if cell is not None:
                mappings.setdefault(cell, []).append(record)

    retained = []

    for record in rows:
        if record.get("extraction_method") == "wage_parser":
            retained.append(record)
            continue

        cell = _resolve_wage_cell(record, index)
        candidates = mappings.get(cell, []) if cell else []

        if len(candidates) != 1:
            retained.append(record)
            continue

        preferred = candidates[0]

        if (
            not _trusted_wage_parser(preferred)
            or not _same_wage_source(record, preferred, index)
            or not _compatible_wage_scope(record, preferred)
        ):
            retained.append(record)
            continue

        differences = [
            k for k in _WAGE_IDENTITY_FIELDS
            if _key(record.get(k)) != _key(preferred.get(k))
        ]

        if any(
            record.get(k) is not None and preferred.get(k) is None
            for k in differences
        ):
            retained.append(record)
            continue

        conflicting_fields = [
            k for k in differences
            if record.get(k) is not None
            and preferred.get(k) is not None
        ]

        if conflicting_fields:
            for k in conflicting_fields:
                conflicts.append({
                    "category": "wages",
                    "field": k,
                    "values": [record[k], preferred[k]],
                    "sources": _unique_dicts([
                        *record["source_evidence"],
                        *preferred["source_evidence"],
                    ]),
                    "resolution": "deterministic_source_cell",
                    "retained_cell": dict(preferred["source"]["cell"]),
                })
        else:
            _combine(preferred, record)

    return retained


def _currency_code(record: dict) -> str | None:
    """Return a normalized currency claim, not a verified currency."""
    value = record.get("currency")
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z]{3}", value.strip()):
        return value.strip().upper()
    return None


def _same_wage_except_currency(model: dict, parser: dict) -> bool:
    """Require identical wage identity and preserve additional business fields."""
    if model.get("rate") != parser.get("rate"):
        return False
    if any(_key(model.get(k)) != _key(parser.get(k))
           for k in _WAGE_IDENTITY_FIELDS if k != "currency"):
        return False
    for key, value in model.items():
        if key in _PROVENANCE or key in _WAGE_IDENTITY_FIELDS or key == "rate":
            continue
        if value is not None and _key(value) != _key(parser.get(key)):
            return False
    return True


def _reconcile_currency_variants(rows: list[dict], index: SourceIndex) -> list[dict]:
    """Enrich only uniquely supported salary duplicates; never guess currency."""
    parsers: dict[tuple[str, int, int], list[dict]] = {}
    models: dict[tuple[str, int, int], list[tuple[int, dict]]] = {}
    for position, record in enumerate(rows):
        cell = _resolve_wage_cell(record, index)
        if cell is None:
            continue
        if record.get("extraction_method") == "wage_parser":
            parsers.setdefault(cell, []).append(record)
        elif record.get("extraction_method") in ("llm", "llm_recovery"):
            models.setdefault(cell, []).append((position, record))

    removed: set[int] = set()
    for cell, candidates in parsers.items():
        if len(candidates) != 1:
            continue
        preferred = candidates[0]
        if not _trusted_wage_parser(preferred):
            continue
        matches = [(position, model) for position, model in models.get(cell, [])
                   if _same_wage_except_currency(model, preferred)
                   and _same_wage_source(model, preferred, index)]
        if not matches:
            continue

        claims = [preferred, *(model for _, model in matches)]
        codes = {_currency_code(record) for record in claims if record.get("currency") is not None}
        if None in codes:
            continue
        if len(codes) > 1:
            for record in claims:
                _flag(record, _CURRENCY_CONFLICT_WARNING)
            continue
        if preferred.get("currency") is not None or len(codes) != 1:
            continue

        currency = next(iter(codes))
        for position, model in matches:
            if _currency_code(model) != currency:
                continue
            _combine(preferred, model)
            removed.add(position)
        preferred["currency"] = currency
        _flag(preferred, _CURRENCY_REVIEW_WARNING)

    return [record for position, record in enumerate(rows) if position not in removed]


def _is_absolute_salary_adjustment(record: dict) -> bool:
    """Identify potential absolute salaries misclassified as adjustments."""
    if record.get("adjustment_amount") is None:
        return False
    if record.get("adjustment_percentage") is not None:
        return False
    if record.get("adjustment_type") not in (None, "other", "unknown"):
        return False

    description = " ".join(
        str(record.get(k) or "") for k in ("category", "summary")
    ).casefold()

    if re.search(
        r"\b(?:increase[ds]?|decrease[ds]?|raise[ds]?|reduction|increment|"
        r"retroactive|lump[\s-]+sum|additional|premium|allowance|bonus|"
        r"adjusted\s+by)\b",
        description,
    ):
        return False

    return bool(re.search(
        r"\b(?:stated\s+salary|annual\s+salary|base\s+salary|"
        r"salary\s+rate|wage\s+rate|hourly\s+rate|salary\s+amount|"
        r"stated\s+rate)\b",
        description,
    ))


def _adjustment_matches_wage(
    adjustment: dict,
    wage: dict,
    index: SourceIndex,
) -> bool:
    """Establish that an adjustment duplicates a trusted salary fact."""
    if not _trusted_wage_parser(wage):
        return False
    if adjustment.get("adjustment_amount") != wage.get("rate"):
        return False
    if not adjustment.get("effective_date"):
        return False
    if adjustment["effective_date"] != wage.get("effective_date"):
        return False

    for key in ("effective_until", "rate_unit", "currency"):
        value = adjustment.get(key)
        if value is not None and _key(value) != _key(wage.get(key)):
            return False

    scopes = [
        adjustment[k] for k in ("applies_to", "eligibility")
        if adjustment.get(k)
    ]
    if not scopes or any(_key(scope) != _key(wage["job_title"]) for scope in scopes):
        return False

    protected_fields = (
        "conditions", "exceptions", "time_limit_value", "time_limit_unit",
        "effective_date_rule", "calculation_basis", "compounding", "sequence",
        "scope", "measures",
    )
    if any(
        adjustment.get(k) is not None and adjustment[k] not in ("", [], {})
        for k in protected_fields
    ):
        return False

    proxy = {**adjustment, "rate": adjustment["adjustment_amount"]}
    adjustment_cell = _resolve_wage_cell(proxy, index)
    wage_cell = _resolve_wage_cell(wage, index)

    return (
        adjustment_cell is not None
        and adjustment_cell == wage_cell
        and bool(_source_ids(adjustment) & _source_ids(wage))
    )


def _reconcile_salary_adjustments(
    records: dict[str, list[dict]],
    index: SourceIndex,
) -> None:
    """Remove proven cross-category salary duplicates."""
    wage_lookup: dict[Any, list[dict]] = {}

    for wage in records["wages"]:
        if _trusted_wage_parser(wage):
            wage_lookup.setdefault(wage["rate"], []).append(wage)

    retained = []
    for adjustment in records["wage_adjustments"]:
        if not _is_absolute_salary_adjustment(adjustment):
            retained.append(adjustment)
            continue

        candidates = wage_lookup.get(adjustment["adjustment_amount"], [])
        matches = [
            wage for wage in candidates
            if _adjustment_matches_wage(adjustment, wage, index)
        ]
        if len(matches) != 1:
            retained.append(adjustment)
            continue

        _combine(matches[0], adjustment)

    records["wage_adjustments"] = retained


def _is_salary_differential_adjustment(record: dict) -> bool:
    """Select percentage-only adjustments that explicitly describe salary ratios."""
    if record.get("adjustment_percentage") is None:
        return False
    if record.get("adjustment_amount") is not None:
        return False
    if record.get("adjustment_type") not in (None, "other", "unknown"):
        return False

    # Do not discard populated fields that the destination cannot represent.
    supported = (_PROVENANCE - {"currency", "rate_text", "classification_id"}) | {
        "category", "summary", "eligibility", "applies_to", "conditions",
        "exceptions", "effective_date", "effective_until", "effective_date_rule",
        "time_limit_value", "time_limit_unit", "adjustment_percentage",
        "adjustment_amount", "adjustment_type",
    }
    if any(k not in supported and v not in (None, "", [], {}) for k, v in record.items()):
        return False

    description = normalize(" ".join(str(record.get(k) or "") for k in (
        "category", "summary", "conditions", "exceptions",
    )))
    return bool(_DIFFERENTIAL_LABEL.search(description) or _SALARY_RATIO.search(description)) and not bool(
        _COMPENSATION_CHANGE.search(description)
    )


def _salary_differential_match(
    record: dict, wages: list[dict], index: SourceIndex,
) -> dict | None:
    """Require explicit prose evidence or a unique percentage-to-salary table association."""
    percentage = Decimal(str(record["adjustment_percentage"]))
    ids = _source_ids(record)
    units = [index.by_id[sid] for sid in sorted(ids) if sid in index.by_id]
    scope = [record[k] for k in ("eligibility", "applies_to") if record.get(k)]
    if not scope or not all(isinstance(value, str) for value in scope):
        return None

    matches = []
    for unit in units:
        if unit.table_id or _COMPENSATION_CHANGE.search(unit.text):
            continue
        for ratio in _SALARY_RATIO.finditer(unit.text):
            if Decimal(ratio.group("number")) != percentage:
                continue
            basis = ratio.group("basis").strip()
            affected = [value for value in scope if normalize(value) in normalize(unit.text)
                        and normalize(value) not in normalize(basis)]
            affected = list(dict.fromkeys(affected))
            if len(affected) != 1:
                continue
            if any(_key(value) not in (_key(affected[0]), _key(basis)) for value in scope):
                continue
            matches.append({"applies_to": affected[0], "basis": basis,
                            "raw_text": ratio.group(0), "cell": None})

    headings = {(u.table_id, u.row) for u in units if u.table_id and u.row
                and _DIFFERENTIAL_LABEL.search(u.text)
                and not _COMPENSATION_CHANGE.search(u.text)}
    for unit in units:
        if not unit.table_id or not unit.row or unit.is_header:
            continue
        if not any(table_id == unit.table_id and row < unit.row for table_id, row in headings):
            continue
        for column, raw in enumerate(unit.cells or []):
            printed = str(raw or "").strip()
            match = _PERCENT_CELL.fullmatch(printed)
            if not match or Decimal(match.group("number")) != percentage:
                continue
            cell = (unit.table_id, unit.row, column)
            explicit = _wage_cell_key(record)
            if explicit is not None and explicit != cell:
                continue

            for wage in wages:
                if not _trusted_wage_parser(wage) or not record.get("effective_date"):
                    continue
                if wage.get("effective_date") != record["effective_date"]:
                    continue
                if record.get("effective_until") and record["effective_until"] != wage.get("effective_until"):
                    continue
                wage_cell = _resolve_wage_cell(wage, index)
                if not wage_cell or wage_cell[0] != cell[0] or wage_cell[2] != column:
                    continue
                if abs(wage_cell[1] - cell[1]) != 1:
                    continue
                if not any(u.table_id == wage_cell[0] and u.row == wage_cell[1] for u in units):
                    continue
                title = wage["job_title"]
                if not any(_key(value) == _key(title) for value in scope):
                    continue
                references = list(dict.fromkeys(value for value in scope if _key(value) != _key(title)))
                if len(references) > 1 or any(not _REFERENCE_RATE.search(value) for value in references):
                    continue
                matches.append({"applies_to": title, "basis": references[0] if references else None,
                                "raw_text": printed, "cell": cell})

    # A repeated percentage is not sufficient to choose a classification or period.
    return matches[0] if len(matches) == 1 else None


def _reconcile_salary_differentials(
    records: dict[str, list[dict]], index: SourceIndex,
) -> None:
    """Preserve supported salary ratios as provisions without inventing monetary increases."""
    retained = []
    provisions = records["other_provisions"]
    for adjustment in records["wage_adjustments"]:
        if not _is_salary_differential_adjustment(adjustment):
            retained.append(adjustment)
            continue
        match = _salary_differential_match(adjustment, records["wages"], index)
        if match is None:
            _flag(adjustment, "Salary differential association is not uniquely established")
            retained.append(adjustment)
            continue

        provision = deepcopy(adjustment)
        percentage = provision.pop("adjustment_percentage")
        for key in ("adjustment_amount", "adjustment_type", "rate_unit"):
            provision.pop(key, None)
        provision.update(
            category="other_provisions", topic="Salary differential",
            summary=provision.get("summary") or adjustment["category"],
            applies_to=match["applies_to"],
            measures=[{"metric": "salary_differential", "value": percentage,
                       "unit": "percent", "basis": match["basis"],
                       "raw_text": match["raw_text"]}],
        )
        if match["cell"] is not None:
            table_id, row, column = match["cell"]
            provision["source"]["cell"] = {"table_id": table_id, "row": row, "column": column}
        _flag(provision, "Reclassified salary differential; confirm reference basis, scope and effective period")
        provisions.append(provision)

    records["wage_adjustments"] = retained
    records["other_provisions"] = _deduplicate(provisions, "other_provisions", index)


def _unique_dicts(items: list[dict]) -> list[dict]:
    """Preserve distinct evidence and locations in their original order."""
    seen = set()
    result = []
    for item in items:
        key = json.dumps(item, sort_keys=True, default=str)
        if key not in seen:
            seen.add(key)
            result.append(deepcopy(item))
    return result


def _combine(target: dict, other: dict) -> None:
    """Preserve equivalent facts' quotations and source locations."""
    target["source_evidence"] = _unique_dicts([
        *target.get("source_evidence", []), *other.get("source_evidence", []),
    ])
    pages = sorted(set(target.get("source_pages", [])) | set(other.get("source_pages", [])))
    target["source_pages"] = pages
    if pages:
        target["source_page"] = pages[0]

    locations = []
    for record in (target, other):
        if record.get("source"):
            locations.append(record["source"])
        locations.extend(record.get("source_references") or [])
    target["source_references"] = _unique_dicts(locations)


def _flag(record: dict, issue: str) -> None:
    """Mark a record for review."""
    if issue not in record["validation_issues"]:
        record["validation_issues"].append(issue)
    set_status(record)


def _deduplicate(
    rows: list[dict],
    category: str,
    index: SourceIndex | None = None,
) -> list[dict]:
    """Merge equivalent records using evidence-based prioritization."""
    kept: dict[str, list[dict]] = {}

    for record in rows:
        if category == "wages":
            identity = _wage_exact_identity(record)
        else:
            fields = sorted(
                (k, v) for k, v in record.items()
                if k not in _PROVENANCE
            )
            identity = _key(*fields)

        group = kept.setdefault(identity, [])

        if category == "wages":
            twin = next(
                (
                    existing for existing in group
                    if _same_wage_source(record, existing, index)
                ),
                None,
            )
        else:
            ids = _source_ids(record)
            twin = next(
                (
                    existing for existing in group
                    if ids & _source_ids(existing)
                ),
                None,
            )

        if twin is None:
            group.append(record)
            continue

        if _record_priority(record, category) > _record_priority(twin, category):
            _combine(record, twin)
            group[group.index(twin)] = record
        else:
            _combine(twin, record)

    return [record for group in kept.values() for record in group]


def _merge_scalar(
    rows: list[dict],
    category: str,
    conflicts: list[dict],
) -> tuple[dict, dict]:
    """Consolidate scalar fields while preserving conflicting values."""
    values: dict[str, dict[str, list]] = {}

    for record in rows:
        for name, value in record.items():
            if name not in _PROVENANCE - {"currency"}:
                normalized = (
                    value.removeprefix("The ").removeprefix("THE ")
                    if isinstance(value, str) else value
                )
                values.setdefault(name, {}).setdefault(
                    _key(normalized), []
                ).append((value, record))

    merged: dict[str, Any] = {}
    sources: dict[str, list] = {}

    for name, variants in values.items():
        entries = [entry for group in variants.values() for entry in group]

        sources[name] = [
            e for _, record in entries for e in record["source_evidence"]
        ]

        approved = all(
            record["approved_for_benchmarking"] for _, record in entries
        )

        if name in ("inclusions", "exclusions"):
            merged[name] = list(dict.fromkeys(
                item for value, _ in entries for item in value
            ))
        elif len(variants) == 1:
            merged[name] = entries[0][0]
        elif category == "bargaining_unit" and name == "description":
            merged[name] = "\n".join(dict.fromkeys(
                value for value, _ in entries
            ))
        else:
            merged[name] = None
            conflicts.append({
                "category": category,
                "field": name,
                "values": [group[0][0] for group in variants.values()],
                "sources": sources[name],
            })

        if not approved:
            merged.setdefault("fields_requiring_review", []).append(name)

    merged["field_sources"] = sources
    return merged, sources


def _link_jobs(records: dict[str, list[dict]]) -> None:
    """Establish job classifications and link monetary wages."""
    jobs: dict[str, dict] = {}
    listed = records["job_classifications"]

    derived = [
        {
            **{k: wage[k] for k in _JOB_KEYS if wage.get(k)},
            **{
                k: wage[k]
                for k in _PROVENANCE - {
                    "rate_text", "currency", "classification_id",
                }
                if k in wage
            },
        }
        for wage in records["wages"]
    ]

    derived_jobs = [
        dict(
            job,
            source_evidence=list(job["source_evidence"]),
            validation_issues=[
                issue for issue in job["validation_issues"]
                if "Wage" not in issue
            ],
        )
        for job in derived
    ]

    for job in listed + derived_jobs:
        set_status(job)
        identity = _key(*(job.get(k) or "" for k in _JOB_KEYS))

        if identity in jobs:
            _combine(jobs[identity], job)
            continue

        job.update(
            classification_id=f"JOB-{len(jobs) + 1:03d}",
            source_references=_unique_dicts([job["source"], *(job.get("source_references") or [])]),
        )
        jobs[identity] = job

    records["job_classifications"] = list(jobs.values())

    for wage in records["wages"]:
        matches = [
            job for job in jobs.values()
            if _key(job["job_title"]) == _key(wage["job_title"])
            and all(
                not wage.get(k) or _key(wage[k]) == _key(job.get(k) or "")
                for k in _JOB_KEYS[1:]
            )
        ]

        wage["classification_id"] = (
            matches[0]["classification_id"] if len(matches) == 1 else None
        )

        if len(matches) != 1:
            _flag(wage, "Job classification is ambiguous; no ID guessed")


def merge(index: SourceIndex, accepted: list[tuple[str, dict]]) -> Merged:
    """Reconcile validated records, identify conflicts and link classifications."""
    records: dict[str, list[dict]] = {
        name: [] for name in ARRAY_CATEGORIES
    }
    scalar: dict[str, list[dict]] = {
        "agreement_metadata": [],
        "bargaining_unit": [],
    }
    conflicts: list[dict] = []

    ordered = sorted(
        accepted,
        key=lambda item: index.order[item[1]["source_evidence"][0]["source_id"]],
    )

    for category, record in ordered:
        if category == "agreement_metadata":
            source_id = record["source_evidence"][0]["source_id"]
            clause = index.clause_by_id.get(
                index.by_id[source_id].clause_id, {}
            )

            if clause.get("in_supplement"):
                continue

        target = scalar[category] if category in scalar else records[category]
        target.append(record)

    records["wages"] = _reconcile_wage_variants(
        records["wages"], index, conflicts
    )

    records = {
        name: _deduplicate(rows, name, index)
        for name, rows in records.items()
    }

    _reconcile_salary_adjustments(records, index)
    _reconcile_salary_differentials(records, index)
    records["wages"] = _reconcile_currency_variants(records["wages"], index)

    # Apply review status only after source-based reconciliation is complete.
    resolved_cells = {
        (cell["table_id"], cell["row"], cell["column"])
        for conflict in conflicts
        if conflict.get("resolution") == "deterministic_source_cell"
        and (cell := conflict.get("retained_cell"))
    }
    for wage in records["wages"]:
        if _wage_cell_key(wage) in resolved_cells:
            _flag(wage, _RESOLVED_DATE_WARNING)

    wage_groups: dict[str, list[dict]] = {}

    for wage in records["wages"]:
        identity = _wage_identity(wage)
        wage_groups.setdefault(identity, []).append(wage)

    for group in wage_groups.values():
        if len({wage["rate"] for wage in group}) > 1:
            conflicts.append({
                "category": "wages",
                "field": "rate",
                "values": [wage["rate"] for wage in group],
                "sources": _unique_dicts([
                    e for wage in group for e in wage["source_evidence"]
                ]),
            })

            for wage in group:
                _flag(
                    wage,
                    "Conflicting rates for the same classification, step and date",
                )

    _link_jobs(records)

    metadata, _ = _merge_scalar(
        scalar["agreement_metadata"], "agreement_metadata", conflicts
    )
    unit, _ = _merge_scalar(
        scalar["bargaining_unit"], "bargaining_unit", conflicts
    )

    return Merged(records, metadata, unit, conflicts)
