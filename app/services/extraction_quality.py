"""Level 3 quality report. Execution status and extraction quality are reported separately."""
from collections import Counter

from app.services.domain_merger import Merged
from app.services.domain_schema import ARRAY_CATEGORIES
from app.services.source_index import SourceIndex

_CRITICAL_METADATA = ("employer_name", "union_name", "effective_date", "expiry_date")
_CRITICAL_CATEGORIES = ("wages", "job_classifications")


def build_report(index: SourceIndex, merged: Merged, *, routed: set[str], failed_chunks: list[dict],
                 rejected: list[dict], recovered: int, warnings: list[str], upstream_quality: str,
                 processed_units: set[str], wage_tables: tuple[int, int]) -> dict:
    records = [r for rows in merged.records.values() for r in rows]
    scalar_review = len(merged.metadata.get("fields_requiring_review", [])) + \
        len(merged.bargaining_unit.get("fields_requiring_review", []))
    conflicted = {c["category"] for c in merged.conflicts}
    unresolved = {r["candidate"].get("category") for r in rejected if isinstance(r["candidate"], dict)}
    unresolved |= {category for chunk in failed_chunks for category in chunk["categories"]}
    coverage = {}
    for name in ARRAY_CATEGORIES:
        rows = merged.records[name]
        if name in conflicted:
            status = "conflicting"
        elif rows:
            status = "extracted" if all(r["approved_for_benchmarking"] for r in rows) else "requires_verification"
        elif name in unresolved or (name in routed and name != "other_provisions"):
            status = "not_extracted"
        else:
            status = "not_found"
        coverage[name] = status
    missing = [f"agreement_metadata.{n}" for n in _CRITICAL_METADATA if not merged.metadata.get(n)]
    missing += [n for n in _CRITICAL_CATEGORIES if not merged.records[n]]
    approved = sum(r["approved_for_benchmarking"] for r in records)
    pages = sorted({index.by_id[s].page for s in processed_units})
    clauses = {u.clause_id for u in index.units if not u.is_toc}
    repeated = {k: v for k, v in
                Counter(c["clause_number"] for c in index.clauses if c["clause_number"]).items() if v > 1}
    if failed_chunks or missing or upstream_quality == "failed":
        overall = "incomplete"
    elif (rejected or merged.conflicts or approved < len(records) or scalar_review
          or upstream_quality != "passed"):
        overall = "requires_review"
    else:
        overall = "automated_checks_passed"
    return {
        "validation_status": "requires_manual_review", "requires_manual_review": True,
        "generation_status": "partial" if failed_chunks else "completed", "overall_status": overall,
        "upstream_quality_status": upstream_quality, "source_page_count": len(index.page_numbers),
        "pages_processed": pages, "suspect_numeric_pages": sorted(index.suspect_pages),
        "clause_coverage": {"total": len(clauses),
                            "processed": len({index.by_id[s].clause_id for s in processed_units}),
                            "cited_by_records": len({index.by_id[e["source_id"]].clause_id for r in records
                                                     for e in r["source_evidence"]})},
        "table_coverage": {"total": len(index.tables), "wage_tables_parsed": wage_tables[0],
                           "wage_tables_unmapped": wage_tables[1]},
        "category_coverage": coverage, "missing_critical_fields": missing,
        "accepted_record_count": len(records), "approved_record_count": approved,
        "records_requiring_review": len(records) - approved, "scalar_fields_requiring_review": scalar_review,
        "recovered_record_count": recovered, "rejected_record_count": len(rejected),
        "schema_failure_count": sum(r["kind"] == "schema" for r in rejected),
        "evidence_failure_count": sum(r["kind"] == "evidence" for r in rejected),
        "rejected_records": rejected, "failed_chunks": failed_chunks, "conflicts": merged.conflicts,
        "duplicate_printed_clause_numbers": repeated, "warnings": list(dict.fromkeys(warnings)),
        "limitations": [
            "Automated checks confirm that values appear in cited text, not that they are interpreted correctly.",
            "Recall is unknown without a hand-verified reference; see tools/evaluate.py.",
            "OCR damage that yields a plausible number can only be found by comparing with the PDF."],
    }
