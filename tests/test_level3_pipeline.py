"""Wage parsing, segmentation, concurrency, retries, checkpoints, API and storage."""
import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from app.config import Level3Settings
from app.dependencies import get_extractor_factory, get_storage
from app.main import app
from app.services.content_cleaner import build_content_json
from app.services.domain_extractor import DomainExtractionError, DomainExtractor
from app.services.domain_segmenter import segment
from app.services.llm_client import FatalModelError, OpenAIClient
from app.services.source_index import build_index
from app.services.wage_extractor import extract_wages
from tests.conftest import make_pdf
from tests.level3_fixtures import WAGE_ROWS, FakeModel, record, run, table, text_page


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


def test_api_level3_and_versioned_rerun(api, adobe, storage):
    body = upload(api)
    assert body["structured_status"] == "completed", body
    url = body["structured_url"]
    assert api.get(url).json()["schema_version"] == "1.1"
    assert api.get(body["content_url"]).status_code == 200
    assert api.post(url).status_code == 403
    allowed = {"authorize_level3_processing": "true"}
    assert api.post(url, data=allowed).status_code == 409
    assert api.post(url, data={**allowed, "replace": "true"}).status_code == 200
    names = [p.name for p in storage.path_for(body["document_id"]).parent.iterdir()]
    assert {"a_structured.json", "a_structured.v1.json"} <= set(names) and adobe.calls == 1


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
