"""Synthetic regression tests for evidence-based compensation reconciliation."""
from copy import deepcopy

import pytest

from app.services.domain_assembler import DomainAssembler
from app.services.domain_merger import (
    _combine, _resolve_wage_cell, _OCR_WARNING, merge,
)
from app.services.domain_validator import set_status
from app.services.source_index import build_index


@pytest.fixture
def grid():
    index = build_index({"pages": [
        {"page_number": 1, "content": [{"text": "Annual salary schedule"}]},
        {"page_number": 2, "content": [{"table": {
            "headers": [["Classification", "January 1, 2025", "January 1, 2026"]],
            "rows": [
                ["Salary differential", "", ""],
                ["Supervisor", "116%", "118%"],
                ["Supervisor", "$116,000", "$118,000"],
                ["Clerk", "$90,000", "$90,000"],
            ],
        }}]},
        {"page_number": 3, "content": [{"text": "Supplemental salary reference"}]},
    ]})
    return index, {u.row: u for u in index.units if u.table_id and u.row}


def _record(units, data, method="llm", cell=None, issues=()):
    pages = sorted({u.page for u in units})
    source = {"page_start": pages[0], "page_end": pages[-1], "clause_id": None}
    if cell is not None:
        source["cell"] = cell
    tables = sorted({u.table_id for u in units if u.table_id})
    if tables:
        source["table_ids"] = tables
    result = {
        **data, "source": source, "source_page": pages[0], "source_pages": pages,
        "source_clause": None, "extraction_method": method,
        "validation_issues": list(issues),
        "source_evidence": [
            {"source_id": u.sid, "page_number": u.page, "block_index": u.block,
             "quote": u.text} for u in units
        ],
    }
    set_status(result)
    return result


def _wage(grid, **overrides):
    index, rows = grid
    data = {"job_title": "Supervisor", "rate": 116000, "rate_unit": "year",
            "effective_date": "2025-01-01"}
    data.update(overrides)
    return _record([index.units[0], rows[1], rows[4]], data, "wage_parser",
                   {"table_id": rows[4].table_id, "row": 4, "column": 1},
                   [_OCR_WARNING])


def _model_wage(grid, **overrides):
    _, rows = grid
    data = {"job_title": "Supervisor", "rate": 116000, "rate_unit": "year",
            "effective_date": "2025-01-01"}
    data.update(overrides)
    return _record([rows[1], rows[4]], data)


def _adjustment(grid, **overrides):
    _, rows = grid
    data = {"category": "Stated salary", "summary": "Stated salary of $116,000",
            "adjustment_amount": 116000, "rate_unit": "year",
            "effective_date": "2025-01-01", "eligibility": "Supervisor"}
    data.update(overrides)
    return _record([rows[1], rows[4]], data)


def _differential(grid, **overrides):
    _, rows = grid
    data = {"category": "Salary differential", "summary": "Supervisor salary differential",
            "adjustment_percentage": 116, "effective_date": "2025-01-01",
            "eligibility": "Supervisor", "applies_to": "Clerk salary"}
    data.update(overrides)
    return _record([rows[1], rows[2], rows[3], rows[4]], data)


def test_parser_priority_with_ocr_warning(grid):
    index, _ = grid
    result = merge(index, [("wages", _model_wage(grid)), ("wages", _wage(grid))])
    wage, = result.records["wages"]
    assert wage["extraction_method"] == "wage_parser"
    assert _OCR_WARNING in wage["validation_issues"]


def test_wrong_date_reconciled_and_flagged(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, effective_date="2025-12-30"))])
    wage, = result.records["wages"]
    assert wage["effective_date"] == "2025-01-01"
    assert not wage["approved_for_benchmarking"]
    assert any(c["field"] == "effective_date" and
               c["resolution"] == "deterministic_source_cell" for c in result.conflicts)
    assert any("period conflict" in issue for issue in wage["validation_issues"])


def test_missing_unit_reconciled(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, rate_unit=None))])
    wage, = result.records["wages"]
    assert wage["rate_unit"] == "year"


@pytest.mark.parametrize("overrides", [
    {"job_title": "Other classification"}, {"job_code": "SUP-01"},
    {"rate_unit": "hour"},
])
def test_distinct_scope_preserved(grid, overrides):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, **overrides))])
    assert len(result.records["wages"]) == 2


def test_ambiguous_monetary_cell_not_guessed(grid):
    index, rows = grid
    record = _record([rows[5]], {"job_title": "Clerk", "rate": 90000})
    assert _resolve_wage_cell(record, index) is None


def test_distinct_explicit_cells_preserved(grid):
    index, rows = grid
    records = []
    for column in (1, 2):
        records.append(_record([rows[5]], {"job_title": "Clerk", "rate": 90000,
                               "rate_unit": "year", "effective_date": "2025-01-01"},
                               "wage_parser", {"table_id": rows[5].table_id,
                               "row": 5, "column": column}))
    result = merge(index, [("wages", record) for record in records])
    assert len(result.records["wages"]) == 2


def test_model_only_wage_preserved(grid):
    index, _ = grid
    result = merge(index, [("wages", _model_wage(grid))])
    assert len(result.records["wages"]) == 1


def test_absolute_salary_duplicate_removed(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)), ("wage_adjustments", _adjustment(grid))])
    assert len(result.records["wages"]) == 1
    assert result.records["wage_adjustments"] == []


@pytest.mark.parametrize("overrides", [
    {"category": "Wage increase", "summary": "Negotiated wage increase"},
    {"effective_date": "2026-01-01"}, {"eligibility": "Clerk"},
    {"conditions": ["Subject to ratification"]},
])
def test_distinct_adjustment_preserved(grid, overrides):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wage_adjustments", _adjustment(grid, **overrides))])
    assert len(result.records["wage_adjustments"]) == 1


def test_salary_differential_reclassified(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wage_adjustments", _differential(grid))])
    assert result.records["wage_adjustments"] == []
    provision, = result.records["other_provisions"]
    assert provision["topic"] == "Salary differential"
    assert provision["measures"][0]["value"] == 116
    assert provision["applies_to"] == "Supervisor"
    assert provision["source"]["cell"]["row"] == 3
    assert not provision["approved_for_benchmarking"]


@pytest.mark.parametrize("percentage", [0, 3])
def test_negotiated_percentage_preserved(grid, percentage):
    index, _ = grid
    adjustment = _differential(grid, category="Negotiated wage increase",
                               summary="Negotiated wage increase", adjustment_percentage=percentage)
    result = merge(index, [("wages", _wage(grid)), ("wage_adjustments", adjustment)])
    assert result.records["wage_adjustments"][0]["adjustment_percentage"] == percentage
    assert result.records["other_provisions"] == []


def test_unmatched_differential_retained_for_review(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wage_adjustments", _differential(grid, effective_date="2027-01-01"))])
    assert len(result.records["wage_adjustments"]) == 1
    assert not result.records["wage_adjustments"][0]["approved_for_benchmarking"]
    assert result.records["other_provisions"] == []


def test_source_combination_is_idempotent(grid):
    index, _ = grid
    target = _wage(grid)
    secondary = _record([index.units[-1]], {"job_title": "Supervisor"})
    _combine(target, secondary)
    first = deepcopy(target)
    _combine(target, secondary)
    assert target == first
    assert target["source_pages"] == [1, 2, 3]
    assert secondary["source"] in target["source_references"]


def test_canonical_reconciliation_and_source_mapping(grid):
    index, _ = grid
    wage = _wage(grid)
    wage["source_references"] = [{"page_start": 3, "page_end": 3}]
    merged = merge(index, [("wages", wage), ("wage_adjustments", _differential(grid))])
    extracted = {"schema_version": "1.1", "agreement_metadata": {"agreement_id": "SYNTHETIC"},
                 **merged.records, "source_tables": index.tables,
                 "quality_validation": {"conflicts": merged.conflicts}}
    result = DomainAssembler().assemble(extracted)
    assert result["wage_adjustments"] == []
    provision, = result["workplace_provisions"]
    assert provision["measures"][0]["value"] == 116
    wage, = result["wages"]
    refs = {s["source_id"]: s for s in result["sources"]}
    sources = [refs[sid] for sid in wage["source_refs"]]
    assert any(s["cell"] == {"row": 4, "column": 1} and
               s["page_start"] == s["page_end"] == 2 for s in sources)
    assert any(s["page_start"] == 3 for s in sources)
    DomainAssembler().validate(result)


def test_missing_currency_enriched_from_same_cell(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)), ("wages", _model_wage(grid, currency="CAD"))])
    wage, = result.records["wages"]
    assert wage["currency"] == "CAD"
    assert wage["extraction_method"] == "wage_parser"
    assert not wage["approved_for_benchmarking"]
    assert any("Currency supplied by model" in issue for issue in wage["validation_issues"])
    assert len(wage["source_references"]) == 2


def test_conflicting_populated_currencies_preserved(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid, currency="USD")),
                           ("wages", _model_wage(grid, currency="CAD"))])
    assert {w["currency"] for w in result.records["wages"]} == {"USD", "CAD"}
    assert all(not w["approved_for_benchmarking"] for w in result.records["wages"])


def test_competing_currency_claims_not_guessed(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, currency="CAD")),
                           ("wages", _model_wage(grid, currency="USD"))])
    assert len(result.records["wages"]) == 3
    assert any(w.get("currency") is None for w in result.records["wages"])


def test_currency_enrichment_requires_same_date(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, currency="CAD", effective_date="2026-01-01"))])
    assert len(result.records["wages"]) == 2


def test_currency_enrichment_preserves_extra_contractual_fields(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, currency="CAD", conditions=["Subject to ratification"]))])
    assert len(result.records["wages"]) == 2


def test_currency_enrichment_does_not_guess_ambiguous_cell(grid):
    index, rows = grid
    data = {"job_title": "Clerk", "rate": 90000, "rate_unit": "year", "effective_date": "2025-01-01"}
    parser = _record([rows[5]], data, "wage_parser", {"table_id": rows[5].table_id, "row": 5, "column": 1})
    model = _record([rows[5]], {**data, "currency": "CAD"})
    result = merge(index, [("wages", parser), ("wages", model)])
    assert len(result.records["wages"]) == 2


def test_invalid_currency_claim_not_enriched(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, currency="$"))])
    assert len(result.records["wages"]) == 2


def test_currency_enrichment_preserves_differential_reconciliation(grid):
    index, _ = grid
    result = merge(index, [("wages", _wage(grid)),
                           ("wages", _model_wage(grid, currency="CAD")),
                           ("wage_adjustments", _differential(grid))])
    assert len(result.records["wages"]) == 1
    assert result.records["wages"][0]["currency"] == "CAD"
    assert not result.records["wage_adjustments"]
    assert result.records["other_provisions"][0]["measures"][0]["value"] == 116
