"""Adobe SDK integration tests with the SDK client mocked (no network, no transactions)."""
from unittest.mock import patch

import pytest

pytest.importorskip("adobe.pdfservices", reason="Official SDK is not installed")
from adobe.pdfservices.operation.exception.exceptions import ServiceApiException, ServiceUsageException, SdkException
from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.extract_element_type import ExtractElementType
from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.extract_renditions_element_type import \
    ExtractRenditionsElementType
from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.table_structure_type import TableStructureType

from app.config import Settings
from app.exceptions import AppError
from app.services.adobe_extraction_service import AdobeExtractionService

PATH = "app.services.adobe_extraction_service"


@pytest.fixture
def mock_client():
    with patch(f"{PATH}.PDFServices") as services, patch(f"{PATH}.ServicePrincipalCredentials") as creds, \
            patch(f"{PATH}.ExtractPDFJob") as job:
        client = services.return_value
        client.get_content.return_value.get_input_stream.return_value = b"zip-bytes"
        yield client, creds, job


def service(**kw):
    return AdobeExtractionService(Settings(client_id="my-id", client_secret="my-secret", **kw))


def test_successful_extraction_single_job(mock_client):
    client, creds, job = mock_client
    result = service().extract(b"%PDF")
    assert result.archive == b"zip-bytes"
    assert set(result.timings) == {"adobe_upload", "adobe_processing", "result_retrieval"}
    creds.assert_called_once_with(client_id="my-id", client_secret="my-secret")
    client.upload.assert_called_once()
    client.submit.assert_called_once()  # exactly one Adobe job per PDF


def test_default_params_text_tables_styling_csv(mock_client):
    params = service()._build_params()
    assert params.get_elements_to_extract() == [ExtractElementType.TEXT.value, ExtractElementType.TABLES.value]
    assert params.get_elements_to_extract_renditions() == [ExtractRenditionsElementType.TABLES.value]
    assert params.get_table_structure_type() == TableStructureType.CSV
    assert params.get_styling_info() is True and params.get_add_char_info() is False


def test_params_without_tables_request_no_renditions(mock_client):
    params = service(extract_tables=False, include_character_bounds=True)._build_params()
    assert params.get_elements_to_extract() == [ExtractElementType.TEXT.value]
    assert not params.get_elements_to_extract_renditions() and params.get_add_char_info() is True


def test_missing_credentials():
    with pytest.raises(AppError) as err:
        AdobeExtractionService(Settings()).extract(b"%PDF")
    assert err.value.code == "ADOBE_CREDENTIALS_MISSING"


@pytest.mark.parametrize("exc, code, status, retryable", [
    (ServiceUsageException("limit", "req-1", 429, "QUOTA_EXCEEDED"), "ADOBE_QUOTA_EXCEEDED", 429, False),
    (ServiceUsageException("slow down", "req-1", 429, "TOO_MANY_REQUESTS"), "ADOBE_RATE_LIMITED", 429, True),
    (ServiceApiException("bad creds", "req-1", 401, "UNAUTHORIZED"), "ADOBE_AUTH_FAILED", 502, False),
    (ServiceApiException("bad pdf", "req-1", 400, "BAD_PDF"), "ADOBE_EXTRACTION_FAILED", 502, False),
    (SdkException("connection reset"), "ADOBE_NETWORK_ERROR", 503, True),
])
def test_adobe_errors_are_mapped(mock_client, exc, code, status, retryable):
    client, _, _ = mock_client
    client.submit.side_effect = exc
    with pytest.raises(AppError) as err:
        service().extract(b"%PDF")
    e = err.value
    assert (e.code, e.status_code, e.retryable, e.stage) == (code, status, retryable, "job_submission")
    client.submit.assert_called_once()  # no automatic retry
    if hasattr(exc, "error_code"):
        assert e.details["adobe_request_id"] == "req-1"


def test_secrets_are_scrubbed_from_error_messages(mock_client):
    client, _, _ = mock_client
    client.upload.side_effect = ServiceApiException("token my-secret rejected", "r", 400, "X")
    with pytest.raises(AppError) as err:
        service().extract(b"%PDF")
    assert "my-secret" not in err.value.message and err.value.stage == "upload"
