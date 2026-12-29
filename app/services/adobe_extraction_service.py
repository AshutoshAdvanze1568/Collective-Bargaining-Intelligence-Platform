"""Adobe PDF Extract integration built on the official pdfservices-sdk (see Adobe's sample code)."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from time import perf_counter

try:
    from adobe.pdfservices.operation.auth.service_principal_credentials import ServicePrincipalCredentials
    from adobe.pdfservices.operation.config.client_config import ClientConfig
    from adobe.pdfservices.operation.exception.exceptions import ServiceApiException, ServiceUsageException, SdkException
    from adobe.pdfservices.operation.io.cloud_asset import CloudAsset
    from adobe.pdfservices.operation.io.stream_asset import StreamAsset
    from adobe.pdfservices.operation.pdf_services import PDFServices
    from adobe.pdfservices.operation.pdf_services_media_type import PDFServicesMediaType
    from adobe.pdfservices.operation.pdfjobs.jobs.extract_pdf_job import ExtractPDFJob
    from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.extract_element_type import ExtractElementType
    from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.extract_pdf_params import ExtractPDFParams
    from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.extract_renditions_element_type import \
        ExtractRenditionsElementType
    from adobe.pdfservices.operation.pdfjobs.params.extract_pdf.table_structure_type import TableStructureType
    from adobe.pdfservices.operation.pdfjobs.result.extract_pdf_result import ExtractPDFResult
except ModuleNotFoundError as exc:
    if exc.name != "adobe":
        raise
    PDFServices = None

from app.config import Settings
from app.exceptions import AppError

@dataclass
class AdobeResponse:
    """Raw Adobe result archive (kept in memory only) and the duration of each Adobe stage."""
    archive: bytes
    timings: dict[str, float] = field(default_factory=dict)


class AdobeExtractionService:
    """Runs one Adobe Extract job per PDF; the job is never retried automatically (retries cost transactions)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: PDFServices | None = None
        self._lock = threading.Lock()

    def extract(self, pdf_bytes: bytes) -> AdobeResponse:
        if not self._settings.credentials_configured:
            raise AppError("ADOBE_CREDENTIALS_MISSING", "Set Adobe credentials in .env.", "authentication", 500)
        if PDFServices is None:
            raise AppError("ADOBE_SDK_MISSING", "Install pdfservices-sdk in the active environment.", "authentication", 500)
        stage, timings = "authentication", {}
        try:
            client = self._get_client()
            params = self._build_params()

            stage, started = "upload", perf_counter()
            input_asset = client.upload(input_stream=pdf_bytes, mime_type=PDFServicesMediaType.PDF)
            timings["adobe_upload"] = perf_counter() - started

            stage, started = "job_submission", perf_counter()
            location = client.submit(ExtractPDFJob(input_asset=input_asset, extract_pdf_params=params))
            stage = "job_result"
            response = client.get_job_result(location, ExtractPDFResult)
            timings["adobe_processing"] = perf_counter() - started

            stage, started = "result_retrieval", perf_counter()
            result_asset: CloudAsset = response.get_result().get_resource()
            stream_asset: StreamAsset = client.get_content(result_asset)
            archive = stream_asset.get_input_stream()
            timings["result_retrieval"] = perf_counter() - started
            return AdobeResponse(archive=archive, timings=timings)
        except ServiceUsageException as exc:
            quota = "QUOTA" in str(exc.error_code).upper()
            raise self._error("ADOBE_QUOTA_EXCEEDED" if quota else "ADOBE_RATE_LIMITED", exc, stage, 429,
                              retryable=not quota) from exc
        except ServiceApiException as exc:
            auth = exc.status_code in (401, 403)
            raise self._error("ADOBE_AUTH_FAILED" if auth else "ADOBE_EXTRACTION_FAILED", exc, stage, 502,
                              retryable=exc.status_code >= 500) from exc
        except SdkException as exc:
            raise self._error("ADOBE_NETWORK_ERROR", exc, stage, 503, retryable=True) from exc

    def _get_client(self) -> PDFServices:
        if not self._settings.credentials_configured:
            raise AppError("ADOBE_CREDENTIALS_MISSING",
                           "PDF_SERVICES_CLIENT_ID and PDF_SERVICES_CLIENT_SECRET must be set in the environment.",
                           "authentication", 500)
        with self._lock:
            if self._client is None:
                credentials = ServicePrincipalCredentials(client_id=self._settings.client_id,
                                                          client_secret=self._settings.client_secret)
                config = ClientConfig(connect_timeout=self._settings.adobe_connect_timeout_ms,
                                      read_timeout=self._settings.adobe_read_timeout_ms)
                self._client = PDFServices(credentials=credentials, client_config=config)
            return self._client

    def _build_params(self) -> ExtractPDFParams:
        """Combine all requested options into a single job to minimise Adobe transactions."""
        s = self._settings
        elements = ([ExtractElementType.TEXT] if s.extract_text else []) + \
                   ([ExtractElementType.TABLES] if s.extract_tables else [])
        return ExtractPDFParams(
            elements_to_extract=elements,
            # Table renditions are required by the SDK to receive CSV table data; PNGs are discarded in memory.
            elements_to_extract_renditions=[ExtractRenditionsElementType.TABLES] if s.extract_tables else None,
            table_structure_type=TableStructureType.CSV,
            styling_info=s.include_styling,
            add_char_info=s.include_character_bounds)

    def _error(self, code: str, exc: Exception, stage: str, status: int, retryable: bool) -> AppError:
        # Never surface arbitrary SDK exception strings (they can contain tokens or URLs).
        def safe_identifier(value):
            value = str(value or "")
            if any(secret and secret in value for secret in (self._settings.client_id, self._settings.client_secret)):
                return None
            return value if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", value) else None

        details = {"adobe_request_id": safe_identifier(getattr(exc, "request_tracking_id", None))}
        if hasattr(exc, "error_code"):
            details.update(adobe_error_code=safe_identifier(exc.error_code), adobe_status_code=exc.status_code)
        message = {
            "ADOBE_AUTH_FAILED": "Check Adobe credentials and service permissions.",
            "ADOBE_QUOTA_EXCEEDED": "Check the Adobe transaction quota.",
            "ADOBE_RATE_LIMITED": "Check Adobe rate limits before retrying.",
            "ADOBE_NETWORK_ERROR": "Check connectivity and Adobe service availability.",
        }.get(code, "Check the Adobe error code, request ID and document limits.")
        return AppError(code, f"Adobe {stage} failed. {message}", stage, status, retryable, details)
