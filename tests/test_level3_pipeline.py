"""Wage parsing, segmentation, concurrency, retries, checkpoints, API and storage."""

import asyncio
import json
from datetime import date
from uuid import uuid4

import httpx
import pytest

from app.services.domain_validator import _wage_cell_issues
from tests.level3_fixtures import table

from app.config import Level3Settings
from app.dependencies import get_extractor_factory, get_storage
from app.main import app
from app.services.content_cleaner import build_content_json
from app.services.domain_extractor import DomainExtractionError, DomainExtractor
from app.services.domain_segmenter import segment
from app.services.domain_validator import Rejection, validate, _evidence_dates
from app.services.llm_client import FatalModelError, OpenAIClient
from app.services.source_index import build_index
from app.services.wage_extractor import extract_wages
from tests.conftest import make_pdf
from tests.level3_fixtures import WAGE_ROWS, FakeModel, record, run, table, text_page
from app.services.domain_validator import _wage_association_issues
from app.services.wage_extractor import extract_wages, build_wage_cell_index
from decimal import Decimal

from app.services.domain_validator import (
    _value_issues,
    _wage_adjustment_issues,
)

def wage_page(rows, number=1, caption="Hourly wage rates", **extra):
    return {"page_number": number, "content": [{"text": caption}, table(rows, **extra)]}


def test_wage_grid_is_parsed_without_any_model_call_for_the_table():
    output, model = run([wage_page(WAGE_ROWS)])
    rates = {(w["job_title"], w["effective_date"]): w["rate"] for w in output["wages"]}
    assert len(rates) == 6 and rates[("Water Operator", "2025-01-01")] == 32.03
    assert all(w["approved_for_benchmarking"] and w["rate_unit"] == "hour" for w in output["wages"])
    assert [j["job_title"] for j in output["job_classifications"]] == ["Clerk", "Water Operator"]
    assert output["wages"][1]["source"]["cell"] == {"table_id": "T-1-2", "row": 2, "column": 2}
    assert not any("25.75" in prompt for prompt in model.prompts)


def test_merged_date_header_over_step_columns():
    rows = [["Classification", "January 1, 2025", ""], ["", "Start", "After 6 months"],
            ["Clerk", "$20.00", "$21.00"]]
    cells = [{"row_index": 0, "column_index": 1, "col_span": 2, "text": "January 1, 2025"}]
    parsed = extract_wages(build_index({"pages": [wage_page(rows, source_cells=cells)]}))
    assert [(c["data"]["pay_step"], c["data"]["effective_date"]) for c in parsed.candidates] == [
        ("Start", "2025-01-01"), ("After 6 months", "2025-01-01")]


def test_damaged_cell_is_never_guessed():
    rows = [["Classification", "January 1, 2025"], ["Clerk", "$25.00"], ["Driver", "$2S.00"]]
    parsed = extract_wages(build_index({"pages": [wage_page(rows)]}))
    assert [c["data"]["job_title"] for c in parsed.candidates] == ["Clerk"]
    assert parsed.unmapped_tables and "unreadable" in parsed.warnings[0]


def test_continuation_table_is_parsed_but_needs_review():
    pages = [wage_page(WAGE_ROWS), {"page_number": 2, "content": [table([["Driver", "$27.00", "$28.00", "$29.00"]])]}]
    output, _ = run(pages)
    driver = [w for w in output["wages"] if w["job_title"] == "Driver"]
    assert len(driver) == 3 and not any(w["approved_for_benchmarking"] for w in driver)


def test_benefit_money_table_is_not_read_as_wages():
    rows = [["Benefit", "January 1, 2025"], ["Vision care", "$400.00"]]
    assert not extract_wages(build_index({"pages": [wage_page(rows, caption="Benefit limits")]})).candidates


def test_segments_keep_clauses_together_and_add_headings():
    pages = [text_page(n, f"ARTICLE {n} - TOPIC", f"{n}.01 " + "leave " * 80, f"{n}.02 " + "vacation " * 60)
             for n in range(1, 7)]
    index = build_index({"pages": pages})
    chunks = segment(index, 400)
    primary = [u.sid for c in chunks for u in c.primary]
    assert primary == [u.sid for u in index.units]  # every unit exactly once, in order
    assert any(c.context and c.context[0].text.startswith("ARTICLE") for c in chunks)


def long_pages(count=12):
    return [text_page(n, f"ARTICLE {n} - LEAVE", f"{n}.01 " + "sick leave " * 90) for n in range(1, count + 1)]


def test_calls_are_concurrent_bounded_and_deterministic():
    model = FakeModel(delay=0.01)
    extractor = DomainExtractor(Level3Settings(target_chunk_tokens=300, max_concurrency=3), model)
    first = extractor.extract({"pages": long_pages()}, "a.pdf")
    second = extractor.extract({"pages": long_pages()}, "a.pdf")
    assert model.peak == 3 and first["contractual_clauses"] == second["contractual_clauses"]
    assert first["quality_validation"]["input_tokens"] == 100 * first["quality_validation"]["llm_calls"]


def test_failed_chunk_is_reported_and_only_it_is_repeated(tmp_path):
    broken = {"on": True}

    def respond(user):
        if broken["on"] and "7.01" in user:
            raise DomainExtractionError("boom")
        return []

    output, first = run(long_pages(), respond, checkpoint_dir=tmp_path / "c", target_chunk_tokens=300)
    assert output["quality_validation"]["overall_status"] == "incomplete"
    assert output["quality_validation"]["failed_chunks"][0]["pages"] == [7]
    broken["on"] = False
    output, second = run(long_pages(), respond, checkpoint_dir=tmp_path / "c", target_chunk_tokens=300)
    assert len(second.prompts) == 1 and not output["quality_validation"]["failed_chunks"]
    assert not (tmp_path / "c").exists()


def test_all_failures_raise():
    def respond(user):
        raise DomainExtractionError("down")

    with pytest.raises(DomainExtractionError):
        run(long_pages(2), respond)


def test_one_targeted_recovery_request():
    def respond(user):
        sid = "P001-B001" if "CORRECT THESE" in user else "P009-B001"
        return [record("overtime", {"multiplier": 1.5}, sid)]

    output, model = run([text_page(1, "Overtime is paid at 1.5 times.")], respond)
    report = output["quality_validation"]
    assert len(model.prompts) == 2 and report["recovered_record_count"] == 1
    assert report["rejected_records"][0]["recovery_attempted"] and len(output["overtime"]) == 1


def call_client(handler, **settings):
    async def go():
        client = OpenAIClient(Level3Settings(**settings), "key", httpx.MockTransport(handler), backoff_seconds=0)
        async with client:
            try:
                return await client.complete("s", "u", {"type": "object"}), client.requests
            except DomainExtractionError as exc:
                return exc, client.requests

    return asyncio.run(go())


def ok_response():
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]})


def test_rate_limit_and_timeout_are_retried():
    replies = iter([httpx.Response(429, headers={"retry-after": "0"}, json={"error": {}}), None, ok_response()])

    def handler(request):
        assert json.loads(request.content)["response_format"]["json_schema"]["strict"] is True
        reply = next(replies)
        if reply is None:
            raise httpx.ReadTimeout("slow", request=request)
        return reply

    result, requests = call_client(handler)
    assert requests == 3 and result[0] == {}


@pytest.mark.parametrize("status, code", [(401, "invalid_api_key"), (429, "insufficient_quota"),
                                          (404, "model_not_found")])
def test_permanent_errors_are_not_retried(status, code):
    error, requests = call_client(lambda r: httpx.Response(status, json={"error": {"code": code}}))
    assert isinstance(error, FatalModelError) and requests == 1


def test_level2_adds_references_without_changing_text():
    extracted = {"quality": {"status": "needs_review", "suspect_pages": [1]}, "pages": [{
        "page_number": 1, "ordered_content_ids": ["b1", "t1"],
        "content_blocks": [{"block_id": "b1", "reading_order": 1, "text": "Rates $25.00"}],
        "tables": [{"table_id": "t1", "reading_order": 2, "header_rows": [], "rows": [["Clerk", "$25.00"]],
                    "requires_review": True, "header_status": "unknown"}]}]}
    result = build_content_json(extracted)
    content = result["pages"][0]["content"]
    assert [c["block_id"] for c in content] == ["P001-B001", "P001-B002"]
    assert content[0]["text"] == "Rates $25.00" and content[1]["table"]["requires_review"]
    assert result["extraction_quality"]["suspect_pages"] == [1]


@pytest.fixture
def api(client, storage):
    app.dependency_overrides[get_extractor_factory] = lambda: (
        lambda directory: DomainExtractor(Level3Settings(), FakeModel(), directory))
    return client


def upload(api):
    return api.post("/api/v1/extract", files={"file": ("a.pdf", make_pdf(), "application/pdf")},
                    data={"authorize_adobe_processing": "true", "authorize_level3_processing": "true"}).json()


def test_api_level3_and_rerun_without_backup(api, adobe, storage):
    body = upload(api)
    assert body["structured_status"] == "completed", body
    url = body["structured_url"]
    assert api.get(url).json()["schema_version"] == "2.0"
    assert api.get(body["content_url"]).status_code == 200
    assert api.post(url).status_code == 403
    allowed = {"authorize_level3_processing": "true"}
    assert api.post(url, data=allowed).status_code == 409
    assert api.post(url, data={**allowed, "replace": "true"}).status_code == 200
    names = [p.name for p in storage.path_for(body["document_id"]).parent.iterdir()]
    assert "a_structured.json" in names
    assert not any(name.startswith("a_structured.v") for name in names)
    assert adobe.calls == 1

def test_document_saved_without_level2_file_can_still_run(api, storage):
    body = upload(api)
    storage.content_path_for(body["document_id"]).unlink()
    response = api.post(body["structured_url"], data={"authorize_level3_processing": "true", "replace": "true"})
    assert response.status_code == 200


def test_real_dependencies_use_a_storage_with_level3_support():
    assert all(hasattr(get_storage(), name) for name in ("load_content", "save_domain", "load_domain"))


def test_unknown_document_rerun_is_404(api):
    response = api.post(f"/api/v1/documents/{uuid4()}/structured", data={"authorize_level3_processing": "true"})
    assert response.status_code == 404


def test_evaluation_scores_against_reference():
    from tools.evaluate import score

    output, _ = run([wage_page(WAGE_ROWS)])
    result = score(output, {"wages": [{"job_title": "clerk", "effective_date": "2025-01-01", "rate": 25.75},
                                      {"job_title": "Clerk", "effective_date": "2025-01-01", "rate": 99}]})
    assert result["wages"]["approved"]["correct"] == 1 and result["wages"]["approved"]["recall"] == 0.5


def test_batch_endpoint_runs_level3(api):
    files = [("files", (f"{name}.pdf", make_pdf(), "application/pdf")) for name in "ab"]
    body = api.post("/api/v1/extract/batch", files=files, data={
        "authorize_adobe_processing": "true", "authorize_level3_processing": "true"}).json()
    assert [r["structured_status"] for r in body["results"]] == ["completed", "completed"]


@pytest.mark.parametrize("category, data", [
    ("wages", {"job_title": "Captain", "rate": 0, "rate_unit": "hour"}),
    ("wages", {"job_title": "All employees", "rate": 25}),
    ("job_classifications", {"job_title": "All employees"}),
    ("job_classifications", {"job_title": "Eligible employees"}),
])
def test_invalid_business_records_are_rejected(category, data):
    index = build_index({
        "pages": [text_page(1, "Employees receive compensation.")]
    })
    candidate = record(category, data, "P001-B001")

    with pytest.raises(Rejection) as error:
        validate(index, candidate)

    assert error.value.kind == "semantic"


def test_valid_job_title_and_positive_wage_are_preserved():
    index = build_index({
        "pages": [
            text_page(
                1,
                "Maintenance Worker $30.00 per hour from January 1, 2025."
            )
        ]
    })
    candidate = record("wages", {
        "job_title": "Maintenance Worker",
        "rate": 30,
        "rate_unit": "hour",
        "effective_date": "2025-01-01",
    }, "P001-B001")

    result = validate(index, candidate)

    assert result["rate"] == 30
    assert result["approved_for_benchmarking"] is True


def test_zero_wage_adjustment_is_preserved():
    index = build_index({
        "pages": [text_page(1, "The negotiated wage increase is 0%.")]
    })
    candidate = record("wage_adjustments", {
        "category": "general wage increase",
        "adjustment_percentage": 0,
    }, "P001-B001")

    result = validate(index, candidate)

    assert result["adjustment_percentage"] == 0


@pytest.mark.parametrize("text, expected", [
    (
        "January 1 to December 30, 2023",
        {date(2023, 1, 1), date(2023, 12, 30)},
    ),
    (
        "January 1 to December 30, 2025",
        {date(2025, 1, 1), date(2025, 12, 30)},
    ),
    (
        "Effective January 1, 2024",
        {date(2024, 1, 1)},
    ),
    (
        "No effective date specified",
        set(),
    ),
])

def test_evidence_date_resolution(text, expected):
    index = build_index({"pages": [text_page(1, text)]})

    assert _evidence_dates(index.units) == expected


def test_salary_period_dates_are_supported():
    index = build_index({
        "pages": [
            text_page(
                1,
                "January 1 to December 30, 2025",
                "Maintenance Worker $30.00 per hour",
            )
        ]
    })
    candidate = {
        "category": "wages",
        "data": {
            "job_title": "Maintenance Worker",
            "rate": 30,
            "rate_unit": "hour",
            "effective_date": "2025-01-01",
        },
        "source_ids": ["P001-B001", "P001-B002"],
    }

    result = validate(index, candidate)

    assert result["effective_date"] == "2025-01-01"
    assert result["approved_for_benchmarking"] is True

    candidate["data"]["effective_date"] = "2026-01-01"
    result = validate(index, candidate)

    assert result["approved_for_benchmarking"] is False
    assert any(
        "effective_date" in issue
        for issue in result["validation_issues"]
    )

@pytest.mark.parametrize("rate, row, column, table_id, expected_valid", [
    (30, 2, 1, "T-1-2", True),
    (35, 2, 1, "T-1-2", False),
    (30, 2, 2, "T-1-2", False),
    (30, 99, 1, "T-1-2", False),
    (30, 2, 99, "T-1-2", False),
    (30, 2, -1, "T-1-2", False),
    (30, 2, 1, "T-99-99", False),
    (90, 2, 3, "T-1-2", False),
])
def test_wage_source_cell_validation(
    rate, row, column, table_id, expected_valid
):
    rows = [
        ["Classification", "2025", "2026", "Differential"],
        ["Maintenance Worker", "$30.00", "$32.00", "90%"],
    ]

    index = build_index({
        "pages": [{
            "page_number": 1,
            "content": [
                {"text": "Hourly wage rates"},
                table(rows),
            ],
        }]
    })

    wage = {
        "job_title": "Maintenance Worker",
        "rate": rate,
    }

    cell = {
        "table_id": table_id,
        "row": row,
        "column": column,
    }

    issues = _wage_cell_issues(wage, index.units, cell)

    assert (not issues) == expected_valid


def test_missing_wage_source_cell():
    issues = _wage_cell_issues({"rate": 30}, [], None)

    assert issues == ["Wage source cell not established"]

@pytest.fixture
def wage_association_fixture():
    rows = [
        ["Classification", "January 1, 2025", "January 1, 2026"],
        ["Maintenance Worker", "$30.00", "$32.00"],
        ["Supervisor", "$40.00", "$42.00"],
    ]

    index = build_index({
        "pages": [{
            "page_number": 1,
            "content": [
                {"text": "Hourly wage rates"},
                table(rows),
            ],
        }]
    })

    parsed = extract_wages(index)
    lookup = build_wage_cell_index(parsed)

    assert len(parsed.candidates) == 4

    return index, parsed.candidates[0], lookup


@pytest.mark.parametrize("field, value", [
    ("job_title", "Supervisor"),
    ("rate", 40),
    ("effective_date", "2026-01-01"),
    ("effective_until", "2027-12-31"),
    ("rate_unit", "year"),
    ("pay_step", "Step 2"),
    ("pay_grade", "Grade 3"),
    ("job_code", "ABC123"),
])
def test_incorrect_wage_association(
    wage_association_fixture, field, value
):
    _, candidate, lookup = wage_association_fixture

    data = dict(candidate["data"])
    data[field] = value

    issues = _wage_association_issues(
        data, candidate["cell"], lookup
    )

    assert any(field in issue for issue in issues)


def test_correct_wage_association(wage_association_fixture):
    _, candidate, lookup = wage_association_fixture

    issues = _wage_association_issues(
        candidate["data"], candidate["cell"], lookup
    )

    assert issues == []


def test_ambiguous_wage_association(wage_association_fixture):
    _, candidate, lookup = wage_association_fixture

    cell = candidate["cell"]
    key = (cell["table_id"], cell["row"], cell["column"])

    lookup[key].append(candidate)

    issues = _wage_association_issues(
        candidate["data"], cell, lookup
    )

    assert issues == ["Ambiguous deterministic wage cell mapping"]


def test_wage_association_validator_integration(
    wage_association_fixture
):
    index, candidate, lookup = wage_association_fixture

    candidate = {
        **candidate,
        "data": {
            **candidate["data"],
            "effective_date": "2026-01-01",
            "wage_year": 2026,
        },
    }

    result = validate(
        index, candidate, wage_cell_index=lookup
    )

    assert result["approved_for_benchmarking"] is False
    assert any(
        "effective_date conflicts" in issue
        for issue in result["validation_issues"]
    )

@pytest.mark.parametrize("percentage", [0, 3, 5.5])
def test_valid_negotiated_wage_increase(percentage):
    record = {
        "category": "Negotiated wage increase",
        "adjustment_percentage": percentage,
    }

    assert _wage_adjustment_issues(record, []) == []


@pytest.mark.parametrize("description", [
    "Salary differential",
    "Officer differential",
    "116% of the reference salary",
    "Classification differential",
    "Base rate percentage",
])
def test_salary_differential_misclassification(description):
    record = {
        "category": description,
        "adjustment_percentage": 116,
    }

    issues = _wage_adjustment_issues(record, [])

    assert any(
        "salary differential classified as a wage adjustment" in issue
        for issue in issues
    )


def test_adjustment_without_amount_or_percentage():
    record = {
        "category": "Wage adjustment",
    }

    issues = _wage_adjustment_issues(record, [])

    assert "Wage adjustment amount or percentage not established" in issues


@pytest.mark.parametrize("percentage", [90, 100, 116, 120])
def test_valid_structured_salary_differential(percentage):
    record = {
        "measures": [
            {
                "metric": "salary_differential",
                "value": percentage,
                "unit": "percent",
            }
        ]
    }

    issues = _value_issues(
        record,
        {Decimal(str(percentage))},
        set(),
    )

    assert issues == []


def test_unsupported_structured_salary_differential():
    record = {
        "measures": [
            {
                "metric": "salary_differential",
                "value": 125,
                "unit": "percent",
            }
        ]
    }

    issues = _value_issues(
        record,
        {Decimal("116")},
        set(),
    )

    assert issues == [
        "measures[0].value=125 is not stated in the cited text"
    ]


def test_multiple_structured_measures():
    record = {
        "measures": [
            {
                "metric": "salary_differential",
                "value": 116,
                "unit": "percent",
            },
            {
                "metric": "weekly_hours",
                "value": 45,
                "unit": "hour",
            },
        ]
    }

    issues = _value_issues(
        record,
        {Decimal("116"), Decimal("40")},
        set(),
    )

    assert issues == [
        "measures[1].value=45 is not stated in the cited text"
    ]