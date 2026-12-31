"""Regression coverage for optional legacy labels at the canonical boundary."""
from copy import deepcopy

import pytest
from jsonschema.exceptions import ValidationError

from app.services.domain_assembler import DomainAssembler


@pytest.fixture
def assembler():
    return DomainAssembler()


def legacy(category, label, value, *, omit=False):
    record = {
        "category": "Test provision",
        "source_evidence": [{"source_id": "P001-B001", "page_number": 1,
                             "quote": "A payment of $50 applies."}],
        "source": {"page_start": 1, "page_end": 1},
        "validation_issues": [],
    }
    record.update({"amount": 50, "summary": "A payment of $50 applies."}
                  if category == "premiums_and_allowances" else {"coverage_amount": 50})
    if not omit:
        record[label] = value
    return {"schema_version": "1.1", "agreement_metadata": {"agreement_id": "fixture"},
            category: [record], "quality_validation": {}}


LABELS = [("premiums_and_allowances", "premium_type", "amount"),
          ("benefits", "benefit_name", "coverage_amount")]


@pytest.mark.parametrize("category,label,amount", LABELS)
@pytest.mark.parametrize("value,omit", [(None, False), (None, True), ("  ", False)])
def test_missing_label_preserves_fact_and_evidence(assembler, category, label, amount, value, omit):
    data = legacy(category, label, value, omit=omit)
    before = deepcopy(data)
    result = assembler.assemble(data)
    assert data == before
    assert len(result[category]) == 1
    row = result[category][0]
    assert row[label] is None
    assert row[amount] == 50
    assert row["category"] == "Test provision"
    assert row["verification_status"] == "needs_review"
    assert row["source_refs"]
    assert set(row["source_refs"]) <= {s["source_id"] for s in result["sources"]}
    assert any(s["quote"] == "A payment of $50 applies." for s in result["sources"])
    quality = result["quality_validation"]
    assert quality["status"] == "needs_review"
    assert quality["category_status"][category] == "needs_review"
    issues = [i for i in quality["issues"] if i["field"] == label]
    assert len(issues) == 1
    assert issues[0]["record_id"] == row["record_id"]
    assert issues[0]["source_refs"] == row["source_refs"]


@pytest.mark.parametrize("category,label,amount", LABELS)
def test_known_label_unchanged(assembler, category, label, amount):
    result = assembler.assemble(legacy(category, label, "Known label"))
    row = result[category][0]
    assert row[label] == "Known label"
    assert row[amount] == 50
    assert row["verification_status"] == "unverified"
    assert not any(i["field"] == label for i in result["quality_validation"]["issues"])


@pytest.mark.parametrize("category,label,amount", LABELS)
def test_null_label_cannot_be_verified(assembler, category, label, amount):
    result = assembler.assemble(legacy(category, label, None))
    result[category][0]["verification_status"] = "verified"
    with pytest.raises(ValidationError):
        assembler.assemble(result)


@pytest.mark.parametrize("category,label,amount", LABELS)
def test_wrong_label_type_still_rejected(assembler, category, label, amount):
    with pytest.raises(ValidationError):
        assembler.assemble(legacy(category, label, 123))


def test_valid_and_missing_labels_can_coexist(assembler):
    category, label, _ = LABELS[0]
    data = legacy(category, label, None)
    data[category].extend(legacy(category, label, "Shift premium")[category])
    result = assembler.assemble(data)
    assert [r[label] for r in result[category]] == [None, "Shift premium"]
    assert len({r["record_id"] for r in result[category]}) == 2
    assert assembler.assemble(result) == result


def test_unrelated_required_category_still_strict(assembler):
    data = legacy("premiums_and_allowances", "premium_type", None)
    data["premiums_and_allowances"][0]["category"] = None
    with pytest.raises(ValidationError):
        assembler.assemble(data)
