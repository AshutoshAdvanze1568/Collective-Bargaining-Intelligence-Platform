"""Pydantic models for the structured document and the API responses."""
from typing import Any

from pydantic import BaseModel

from app.exceptions import AppError
from app.services.content_cleaner import build_content_json

API_PREFIX = "/api/v1"


class ContentBlock(BaseModel):
    block_id: str
    type: str
    adobe_tag: str | None = None
    heading_level: int | None = None
    text: str | None = None
    section_heading: str | None = None
    parent_section: str | None = None
    reading_order: int
    bounds: list[float] | None = None
    source_path: str | None = None
    parent_path: str | None = None
    attributes: dict[str, Any] | None = None
    font: dict[str, Any] | None = None
    text_size: float | None = None
    lang: str | None = None
    char_bounds: list[Any] | None = None
    continuation_key: str | None = None
    list_item_path: str | None = None
    source_page: int | None = None


class MergedCell(BaseModel):
    source_path: str
    row_span: int
    col_span: int
    text: str | None = None


class Table(BaseModel):
    table_id: str
    source_page: int | None
    reading_order: int
    section_heading: str | None = None
    source_path: str | None = None
    source_file: str | None = None
    bounds: list[float] | None = None
    header_rows: list[list[str]] = []
    rows: list[list[str]] = []
    row_count: int = 0
    column_count: int = 0
    merged_cells: list[MergedCell] = []
    header_status: str = "unknown"
    row_source: str = "csv"
    source_cells: list[dict[str, Any]] = []
    additional_csv_rows: dict[str, list[list[str]]] = {}
    requires_review: bool = False
    attributes: dict[str, Any] | None = None


class Page(BaseModel):
    page_number: int
    width: float | None = None
    height: float | None = None
    rotation: int | None = None
    is_scanned: bool | None = None
    content_blocks: list[ContentBlock] = []
    tables: list[Table] = []
    ordered_content_ids: list[str] = []


class Metadata(BaseModel):
    file_size_bytes: int | None = None
    total_pages: int | None = None
    total_text_blocks: int | None = None
    total_tables: int | None = None
    extraction_timestamp: str | None = None
    processing_time_seconds: float | None = None
    stage_timings_seconds: dict[str, float] = {}
    extraction_options: dict[str, bool] = {}
    adobe_metadata: dict[str, Any] | None = None
    adobe_sdk_version: str | None = None
    adobe_output_version: dict[str, Any] | None = None


class QualityReport(BaseModel):
    status: str = "not_checked"
    expected_pages: int | None = None
    adobe_reported_pages: int | None = None
    pages_with_text: int = 0
    empty_pages: list[int] = []
    unexpected_empty_pages: list[int] = []
    page_text_coverage: dict[int, float] = {}
    tables_requiring_review: list[str] = []
    suspect_pages: list[int] = []
    numeric_mismatches: dict[int, list[str]] = {}
    warnings: list[str] = []


class StructuredDocument(BaseModel):
    schema_version: str = "1.1"
    document_id: str
    document_name: str
    extraction_engine: str = "Adobe PDF Extract API"
    status: str = "success"
    metadata: Metadata
    pages: list[Page]
    unassigned_blocks: list[ContentBlock] = []
    unassigned_tables: list[Table] = []
    quality: QualityReport = QualityReport()
    warnings: list[str] = []
    errors: list[str] = []


class ErrorInfo(BaseModel):
    code: str
    stage: str
    message: str
    retryable: bool = False
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    success: bool = False
    document_id: str | None = None
    document_name: str | None = None
    error: ErrorInfo

    @classmethod
    def from_error(cls, exc: AppError) -> "ErrorResponse":
        return cls(document_id=exc.document_id, document_name=exc.document_name,
                   error=ErrorInfo(code=exc.code, stage=exc.stage, message=exc.message,
                                   retryable=exc.retryable, details=exc.details))


class ExtractionResponse(BaseModel):
    success: bool = True
    message: str = "PDF extraction completed successfully"
    document_id: str
    document_name: str
    processing_time_seconds: float | None = None
    total_pages: int | None = None
    total_tables: int | None = None
    quality_status: str = "not_checked"
    result_url: str
    download_url: str
    data: dict[str, Any]
    content_only: dict[str, Any] | None = None
    content_url: str
    content_download_url: str

    # ==========================================
    # LEVEL 3 - DOMAIN-SPECIFIC STRUCTURED JSON
    # ==========================================

    structured: dict[str, Any] | None = None
    structured_url: str | None = None
    structured_download_url: str | None = None
    structured_status: str = "not_requested"
    structured_quality_status: str | None = None
    structured_error: str | None = None

    @classmethod
    def from_document(cls, doc: StructuredDocument, metadata_only: bool = False) -> "ExtractionResponse":
        url = f"{API_PREFIX}/documents/{doc.document_id}"
        return cls(document_id=doc.document_id, document_name=doc.document_name,
                   quality_status=doc.quality.status,
                   message="PDF extraction completed" if doc.quality.status == "passed" else
                   "PDF extraction completed; review extraction quality before use",
                   processing_time_seconds=doc.metadata.processing_time_seconds,
                   total_pages=doc.metadata.total_pages, total_tables=doc.metadata.total_tables,
                   result_url=url, download_url=f"{url}/download",
                   content_url=f"{url}/content",
                   content_download_url=f"{url}/content/download",
                   content_only=None if metadata_only else build_content_json(doc.model_dump(mode="json")),
                   data=doc.model_dump(mode="json", exclude={"pages", "unassigned_blocks", "unassigned_tables"} if metadata_only else None))


class BatchSummary(BaseModel):
    total: int
    succeeded: int
    failed: int
    processing_time_seconds: float


class BatchResponse(BaseModel):
    success: bool
    message: str
    summary: BatchSummary
    results: list[ExtractionResponse | ErrorResponse]
