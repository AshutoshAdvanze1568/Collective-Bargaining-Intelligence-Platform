"""Schema, evidence, merge and recovery rules, including the defects found in the earlier release."""
import pytest

from app.services.domain_schema import CATEGORIES, response_schema
from app.services.domain_validator import Rejection, validate
from app.services.record_recovery import replay
from app.services.source_index import build_index
from tests.level3_fixtures import WAGE_ROWS, record, run, table, text_page


def check(pages, candidate):
    return validate(build_index({"pages": pages}), candidate)


def legacy(category, data, *quotes, clause=None):
    return {"category": category, "data": data, "source_clause": clause,
            "evidence": [{"page_number": p, "block_index": b, "quote": q} for p, b, q in quotes]}


def test_strict_schema_closes_every_object():
    def walk(node):
        if isinstance(node, dict):
            if "properties" in node:
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(response_schema(CATEGORIES))


def test_missing_category_and_unit_synonym_are_normalized():
    overtime = check([text_page(1, "Overtime is paid at 1.5 times.")],
                     record("overtime", {"multiplier": 1.5}, "P001-B001"))
    assert overtime["category"] == "overtime" and overtime["approved_for_benchmarking"]
    wage = check([text_page(1, "Clerk 25.00 per hour from January 1, 2025")],
                 record("wages", {"job_title": "Clerk", "rate": "25.00", "rate_unit": "hourly",
                                  "effective_date": "2025-01-01"}, "P001-B001"))
    assert wage["rate_unit"] == "hour" and wage["approved_for_benchmarking"]


def test_quote_spanning_two_blocks_and_pages():
    pages = [text_page(1, "An employee shall receive"), text_page(2, "three weeks vacation.")]
    result = check(pages, legacy("vacation_entitlements", {"entitlement_weeks": 3},
                                 (1, 1, "An employee shall receive three weeks vacation.")))
    assert result["source_pages"] == [1, 2] and result["approved_for_benchmarking"]


def test_printed_article_reference_resolves():
    pages = [text_page(1, "ARTICLE 12 - LEAVE", "12.01 Bereavement leave is paid.")]
    result = check(pages, record("leave_entitlements", {"leave_type": "bereavement"}, "P001-B002",
                                 clause="Article 12.01"))
    assert result["source_clause"] == "12.01" and result["approved_for_benchmarking"]


@pytest.mark.parametrize("candidate, kind", [
    (legacy("benefits", {"category": "vision"}, (1, 1, "Vision care is $500")), "evidence"),
    (record("benefits", {"category": "vision"}, "P009-B001"), "evidence"),
    (record("wages", {"job_title": "Clerk"}, "P001-B001"), "schema"),
])
def test_unsupported_candidates_stay_rejected(candidate, kind):
    with pytest.raises(Rejection) as error:
        check([text_page(1, "Vision care is $400 every 24 months.")], candidate)
    assert error.value.kind == kind


@pytest.mark.parametrize("data", [{"category": "vision", "coverage_amount": 500},
                                  {"category": "vision", "effective_date": "2025-01-01"}])
def test_invented_numbers_and_dates_are_not_approved(data):
    result = check([text_page(1, "Vision care is $400 every 24 months.")], record("benefits", data, "P001-B001"))
    assert not result["approved_for_benchmarking"]


def test_ocr_damaged_amount_blocks_approval():
    result = check([text_page(1, "Boot allowance is $2O0 and 100 in stores.")],
                   record("premiums_and_allowances", {"amount": 100}, "P001-B001"))
    assert "OCR" in " ".join(result["validation_issues"])


def test_complementary_bargaining_unit_values_are_kept_and_conflicts_preserved():
    pages = [text_page(1, "Includes all clerks.", "Excludes managers.", "Vision is $400.", "Vision is $500.")]
    output, _ = run(pages, lambda user: [
        record("bargaining_unit", {"description": "Includes all clerks."}, "P001-B001"),
        record("bargaining_unit", {"description": "Excludes managers."}, "P001-B002"),
        record("agreement_metadata", {"employer_name": "City A"}, "P001-B001"),
        record("agreement_metadata", {"employer_name": "City B"}, "P001-B002")])
    assert output["bargaining_unit"]["description"] == "Includes all clerks.\nExcludes managers."
    assert output["agreement_metadata"]["employer_name"] is None
    assert output["quality_validation"]["conflicts"][0]["values"] == ["City A", "City B"]


def test_offline_replay_of_old_rejections():
    content = {"pages": [text_page(1, "Overtime is paid at 1.5 times."),
                         {"page_number": 2, "content": [table(WAGE_ROWS)]}]}
    old = {"quality_validation": {"rejected_records": [
        {"reason": "schema", "candidate": legacy("overtime", {"multiplier": 1.5},
                                                 (1, 1, "Overtime is paid at 1.5 times."))},
        {"reason": "evidence", "candidate": legacy("overtime", {"multiplier": 2}, (1, 1, "double time"))}]}}
    report = replay(old, content)
    assert (report["recovered_approved"], report["still_rejected"]) == (1, 1)
    assert report["unresolved"][0]["original"]["reason"] == "evidence"
