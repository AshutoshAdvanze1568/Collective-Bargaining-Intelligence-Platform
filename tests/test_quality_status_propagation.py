"""Regression tests for quality diagnostics at the canonical boundary."""
from copy import deepcopy

import pytest
from jsonschema.exceptions import ValidationError

from app.services.domain_assembler import DomainAssembler


def legacy(report):
    return {
        "schema_version": "1.1",
        "agreement_metadata": {"agreement_id": "quality-fixture"},
        "benefits": [{"benefit_name": "Dental", "category": "health",
                      "coverage_amount": 50, "source_evidence": [
                          {"source_id": "P001-B001", "page_number": 1, "quote": "Dental $50"}]}],
        "quality_validation": report,
    }


@pytest.fixture
def assembler():
    return DomainAssembler()


def test_full_report_preserved_without_mutating_input(assembler):
    report = {
        "generation_status": "partial", "overall_status": "incomplete",
        "upstream_quality_status": "failed", "requires_manual_review": True,
        "upstream_quality_details": {"status": "failed", "unexpected_empty_pages": [2]},
        "source_page_count": 3, "pages_processed": [1, 3], "suspect_numeric_pages": [3],
        "clause_coverage": {"total": 5, "processed": 3, "cited_by_records": 1},
        "table_coverage": {"total": 2, "wage_tables_parsed": 1, "wage_tables_unmapped": 1},
        "category_coverage": {"benefits": "requires_verification", "wages": "not_extracted"},
        "missing_critical_fields": ["agreement_metadata.union_name"],
        "accepted_record_count": 1, "approved_record_count": 0,
        "records_requiring_review": 1, "rejected_record_count": 1,
        "rejected_records": [{"kind": "evidence", "candidate": {"source_refs": ["legacy-unknown"]}}],
        "failed_chunks": [{"categories": ["wages"], "reason": "timeout"}],
        "source_pdf_available": False, "warnings": ["Upstream failed"],
        "llm_calls": 2, "stage_timings_seconds": {"total": 1.2},
    }
    original = legacy(report)
    snapshot = deepcopy(original)
    output = assembler.assemble(original)
    quality = output["quality_validation"]
    assert original == snapshot
    assert quality["extraction_diagnostics"] == report
    assert quality["status"] == "needs_review"
    assert quality["category_status"]["wages"] == "needs_review"
    assert output["benefits"][0]["coverage_amount"] == 50
    assert output["benefits"][0]["source_refs"]
    assert assembler.assemble(output) == output


@pytest.mark.parametrize("report", [
    {"upstream_quality_status": "failed"}, {"overall_status": "incomplete"},
    {"overall_status": "requires_review"}, {"generation_status": "partial"},
    {"rejected_record_count": 1}, {"failed_chunks": [{"reason": "timeout"}]},
    {"source_pdf_available": False}, {"requires_manual_review": True},
    {"missing_critical_fields": ["agreement_metadata.union_name"]},
])
def test_blocking_diagnostics_cannot_be_verified(assembler, report):
    output = assembler.assemble(legacy(report), document_context={"version_id": "fixture-version"})
    assert output["quality_validation"]["status"] == "needs_review"
    output["quality_validation"]["status"] = "verified"
    with pytest.raises(ValidationError):
        assembler.validate(output)


def test_category_mapping_is_conservative(assembler):
    result = assembler.assemble(legacy({"category_coverage": {
        "wages": "not_extracted", "benefits": "conflicting", "pension_and_retirement": "not_found",
        "working_conditions": "extracted", "other_provisions": "requires_verification"}}))
    status = result["quality_validation"]["category_status"]
    assert status["wages"] == "needs_review"
    assert status["benefits"] == "conflict"
    assert status["pension_and_retirement"] == "unverified"
    assert status["workplace_provisions"] == "needs_review"


def test_old_canonical_output_still_valid(assembler):
    result = assembler.assemble(legacy({}))
    assert "extraction_diagnostics" not in result["quality_validation"]
    assert assembler.assemble(result) == result


def test_diagnostics_do_not_disable_canonical_reference_validation(assembler):
    result = assembler.assemble(legacy({"rejected_records": [{"candidate": {"table_id": "old-table"}}]}))
    result["benefits"][0]["source_refs"] = ["nonexistent-canonical-source"]
    with pytest.raises(ValueError, match="Unresolved source reference"):
        assembler.validate(result)


def test_automated_checks_do_not_imply_verified(assembler):
    result = assembler.assemble(legacy({"generation_status": "completed", "overall_status": "automated_checks_passed",
                                        "upstream_quality_status": "passed", "approved_record_count": 1}),
                                document_context={"version_id": "fixture-version"})
    assert result["quality_validation"]["status"] == "unverified"
    assert result["benefits"][0]["verification_status"] == "unverified"


def test_wrong_diagnostic_type_rejected(assembler):
    with pytest.raises(ValidationError):
        assembler.assemble(legacy({"rejected_record_count": "1"}))


@pytest.mark.parametrize("retain_pdf", [False, True])
def test_service_preserves_upstream_diagnostics(tmp_path, retain_pdf):
    from hashlib import sha256
    from app.services.level3_service import run_level3

    upstream = {"status": "failed", "suspect_pages": [1], "unexpected_empty_pages": [2]}
    pdf = tmp_path / "source.pdf"
    if retain_pdf:
        pdf.write_bytes(b"test source bytes")

    class Storage:
        def load(self, document_id):
            return {"document_name": "fixture.pdf", "quality": upstream}

        def ensure_domain_writable(self, document_id, replace):
            assert replace is True

        def load_content(self, document_id):
            return {}

        def checkpoint_dir(self, document_id):
            return tmp_path

        def source_pdf_path(self, document_id):
            return pdf if retain_pdf else None

        def save_domain(self, document_id, result, replace):
            assert replace is True
            self.saved = result

    class Extractor:
        def extract(self, content, filename, quality):
            assert content["extraction_quality"]["suspect_pages"] == [1]
            assert quality == "failed"
            return legacy({"overall_status": "incomplete", "generation_status": "completed"})

    storage = Storage()
    result = run_level3(storage, lambda path: Extractor(), "fixture", replace=True)
    assert storage.saved == result
    report = result["quality_validation"]["extraction_diagnostics"]
    assert report["upstream_quality_details"] == upstream
    assert report["upstream_quality_status"] == "failed"
    assert report["source_pdf_available"] is retain_pdf
    assert result["quality_validation"]["status"] == "needs_review"
    assert result["document_version"]["content_sha256"] == (sha256(pdf.read_bytes()).hexdigest() if retain_pdf else None)
