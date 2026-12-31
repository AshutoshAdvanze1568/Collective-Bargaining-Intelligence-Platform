import pytest

from app.services.domain_assembler import DomainAssembler


@pytest.fixture
def extracted_document():
    return {
        "schema_version": "1.1",
        "agreement_metadata": {
            "agreement_id": "TEST-001",
        },
        "other_provisions": [
            {
                "category": "other_provisions",
                "topic": "Salary differential",
                "summary": (
                    "Classification A receives 116% "
                    "of the reference classification salary."
                ),
                "applies_to": "Classification A",
                "effective_date": "2025-01-01",
                "effective_until": "2025-12-31",
                "measures": [
                    {
                        "metric": "salary_differential",
                        "value": 116,
                        "unit": "percent",
                    }
                ],
                "source_evidence": [
                    {
                        "page_number": 1,
                        "block_index": 1,
                        "source_id": "P001-B001",
                        "quote": (
                            "Classification A receives 116% "
                            "of the reference classification salary."
                        ),
                    }
                ],
            }
        ],
        "quality_validation": {},
    }


@pytest.fixture
def assembled_document(extracted_document):
    return DomainAssembler().assemble(extracted_document)


def test_canonical_measure_schema(assembled_document):
    measure = assembled_document[
        "workplace_provisions"
    ][0]["measures"][0]

    assert measure == {
        "metric": "salary_differential",
        "value": 116,
        "unit": "percent",
        "period_value": None,
        "period_unit": None,
        "basis": None,
        "raw_text": None,
    }


def test_differential_not_mapped_to_wage_adjustments(
    assembled_document,
):
    assert assembled_document["wage_adjustments"] == []
    assert assembled_document["wages"] == []

    provision = assembled_document["workplace_provisions"][0]

    assert provision["category"] == "other_provisions"
    assert provision["topic"] == "Salary differential"


def test_differential_effective_period(assembled_document):
    provision = assembled_document["workplace_provisions"][0]

    assert provision["effective_date"] == "2025-01-01"
    assert provision["effective_until"] == "2025-12-31"


def test_differential_applicability(assembled_document):
    provision = assembled_document["workplace_provisions"][0]

    assert provision["scope"]["applies_to"] == "Classification A"


def test_differential_source_references(assembled_document):
    provision = assembled_document["workplace_provisions"][0]

    source_refs = provision["source_refs"]

    registered_sources = {
        source["source_id"]
        for source in assembled_document["sources"]
    }

    assert source_refs
    assert set(source_refs) <= registered_sources


def test_canonical_schema_validation(assembled_document):
    assembler = DomainAssembler()

    assert assembled_document["schema_version"] == "2.0"

    assembler.validate(assembled_document)


def test_measure_optional_fields_preserved(extracted_document):
    measure = extracted_document[
        "other_provisions"
    ][0]["measures"][0]

    measure["basis"] = "Reference classification salary"
    measure["raw_text"] = "116%"

    result = DomainAssembler().assemble(extracted_document)

    mapped = result["workplace_provisions"][0]["measures"][0]

    assert mapped["basis"] == "Reference classification salary"
    assert mapped["raw_text"] == "116%"