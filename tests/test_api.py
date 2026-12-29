from uuid import uuid4

from app.exceptions import AppError
from tests.conftest import make_pdf

URL = "/api/v1/extract"


def post_pdf(client, data=None, name="agreement.pdf", authorize="true", **fields):
    return client.post(URL, files={"file": (name, make_pdf() if data is None else data, "application/pdf")},
                       data={"authorize_adobe_processing": authorize, **fields})


def stored_files(settings):
    return [p for p in settings.storage_dir.rglob("*") if p.is_file()]


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"


def test_single_extraction_success_and_storage(client, settings):
    res = post_pdf(client)
    assert res.status_code == 200
    body = res.json()
    assert body["success"] and body["total_pages"] == 3 and body["total_tables"] == 1
    assert body["data"]["pages"][0]["content_blocks"][0]["text"] == "ARTICLE 1 - PURPOSE"
    assert body["data"]["document_name"] == "agreement.pdf"
    # Only the PDF-named JSON is persisted: no PDF, ZIP, CSV, PNG or temp files.
    assert sorted(p.name for p in stored_files(settings)) == [
        "agreement_adobe.json", "agreement_content_only.json", "raw_adobe.json"]


def test_authorization_required(client, adobe, settings):
    res = post_pdf(client, authorize="false")
    assert res.status_code == 403
    assert res.json()["error"]["code"] == "ADOBE_PROCESSING_NOT_AUTHORIZED"
    assert adobe.calls == 0 and not stored_files(settings)


def test_invalid_pdf_rejected_before_adobe(client, adobe):
    res = post_pdf(client, data=b"not a pdf")
    assert res.status_code == 415 and adobe.calls == 0
    res = post_pdf(client, data=b"%PDF-1.4 garbage")
    assert res.json()["error"]["code"] == "CORRUPTED_PDF" and adobe.calls == 0
    assert post_pdf(client, name="x.txt").status_code == 415


def test_oversized_upload_rejected(client, settings, monkeypatch):
    monkeypatch.setattr(type(settings), "max_upload_bytes", property(lambda self: 10))
    res = post_pdf(client)
    assert res.status_code == 413 and res.json()["document_id"]


def test_missing_credentials_error(client, settings):
    from app.config import Settings
    from app.dependencies import get_pipeline
    from app.main import app
    from app.services.adobe_extraction_service import AdobeExtractionService
    from app.services.extraction_pipeline import ExtractionPipeline
    from app.services.json_normalizer import JsonNormalizer
    from app.services.storage_service import StorageService
    bare = Settings(storage_dir=settings.storage_dir)
    app.dependency_overrides[get_pipeline] = lambda: ExtractionPipeline(
        bare, AdobeExtractionService(bare), JsonNormalizer(), StorageService(bare.storage_dir))
    res = post_pdf(client)
    assert res.status_code == 500
    assert res.json()["error"]["code"] == "ADOBE_CREDENTIALS_MISSING"


def test_adobe_failure_returns_structured_error_and_stores_nothing(client, adobe, settings):
    adobe.error = AppError("ADOBE_QUOTA_EXCEEDED", "quota", "job_submission", 429, details={"adobe_request_id": "r1"})
    res = post_pdf(client)
    body = res.json()
    assert res.status_code == 429 and not body["success"]
    assert body["error"] == {"code": "ADOBE_QUOTA_EXCEEDED", "stage": "job_submission", "message": "quota",
                             "retryable": False, "details": {"adobe_request_id": "r1"}}
    assert body["document_id"] and not stored_files(settings)


def test_invalid_archive_from_adobe(client, adobe, settings):
    adobe.archive = b"not a zip"
    assert post_pdf(client).json()["error"]["code"] == "INVALID_ARCHIVE"
    assert not stored_files(settings)


def test_metadata_only(client):
    body = post_pdf(client, metadata_only="true").json()
    assert "pages" not in body["data"] and body["data"]["metadata"]["total_pages"] == 3


def test_retrieve_and_download_without_adobe_call(client, adobe):
    doc_id = post_pdf(client).json()["document_id"]
    calls = adobe.calls
    stored = client.get(f"/api/v1/documents/{doc_id}")
    assert stored.status_code == 200 and stored.json()["document_id"] == doc_id
    assert "pages" not in client.get(f"/api/v1/documents/{doc_id}?metadata_only=true").json()
    download = client.get(f"/api/v1/documents/{doc_id}/download")
    assert download.status_code == 200 and download.headers["content-type"] == "application/json"
    assert adobe.calls == calls


def test_document_not_found_and_invalid_id(client):
    assert client.get(f"/api/v1/documents/{uuid4()}").status_code == 404
    assert client.get(f"/api/v1/documents/{uuid4()}/download").status_code == 404
    assert client.get("/api/v1/documents/..%2F..%2Fsecret").status_code in (400, 404)
    assert client.get("/api/v1/documents/not-a-uuid").json()["error"]["code"] == "INVALID_DOCUMENT_ID"


def test_batch_partial_failure(client, settings):
    files = [("files", ("a.pdf", make_pdf(), "application/pdf")),
             ("files", ("bad.pdf", b"nope", "application/pdf")),
             ("files", ("c.pdf", make_pdf(2), "application/pdf"))]
    res = client.post(f"{URL}/batch", files=files, data={"authorize_adobe_processing": "true"})
    body = res.json()
    assert res.status_code == 200 and not body["success"]
    assert body["summary"] == {**body["summary"], "total": 3, "succeeded": 2, "failed": 1}
    assert [r["success"] for r in body["results"]] == [True, False, True]
    assert len({r["document_id"] for r in body["results"]}) == 3
    assert len(list(settings.storage_dir.rglob("*_adobe.json"))) - len(list(settings.storage_dir.rglob("raw_adobe.json"))) == 2


def test_batch_limit(client):
    files = [("files", (f"{i}.pdf", make_pdf(), "application/pdf")) for i in range(4)]
    res = client.post(f"{URL}/batch", files=files, data={"authorize_adobe_processing": "true"})
    assert res.status_code == 400 and res.json()["error"]["code"] == "BATCH_LIMIT_EXCEEDED"


def test_storage_failure_not_reported_as_success(client, settings, monkeypatch):
    monkeypatch.setattr("os.replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    res = post_pdf(client)
    assert res.status_code == 500 and res.json()["error"]["code"] == "STORAGE_FAILED"
    assert not stored_files(settings)
