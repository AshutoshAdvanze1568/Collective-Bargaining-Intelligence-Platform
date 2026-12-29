"""PDF extraction endpoints."""
import logging
from time import perf_counter
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, UploadFile
from starlette.concurrency import run_in_threadpool

from app.config import Settings, get_settings
from app.dependencies import get_extractor_factory, get_pipeline, get_storage
from app.exceptions import AppError
from app.schemas import (
    BatchResponse,
    BatchSummary,
    ErrorResponse,
    ExtractionResponse,
    StructuredDocument,
)
from app.services.extraction_pipeline import ExtractionPipeline
from app.services.storage_service import StorageService
from app.services.level3_service import ExtractorFactory, run_level3


router = APIRouter(prefix="/extract", tags=["extraction"])

_CHUNK = 1024 * 1024

logger = logging.getLogger(__name__)

_AUTH_DESCRIPTION = (
    "Must be true: confirms you authorize sending the PDF(s) "
    "to Adobe's cloud service for processing."
)

_LEVEL3_DESCRIPTION = (
    "Set true to generate Level 3 and authorize sending "
    "extracted agreement text to OpenAI. "
    "Default false preserves existing behavior."
)


def _require_authorization(authorized: bool) -> None:
    if not authorized:
        raise AppError(
            "ADOBE_PROCESSING_NOT_AUTHORIZED",
            "Set authorize_adobe_processing=true to confirm "
            "the PDF may be sent to Adobe for processing.",
            "authorization",
            403,
        )


async def _process_upload(
    file: UploadFile,
    pipeline: ExtractionPipeline,
    settings: Settings
) -> StructuredDocument:
    """Read the upload with a size cap, release the upload buffer,
    then run the blocking pipeline off the event loop."""

    document_id = str(uuid4())

    try:
        chunks, size = [], 0

        while chunk := await file.read(_CHUNK):
            size += len(chunk)

            if size > settings.max_upload_bytes:
                raise AppError(
                    "FILE_TOO_LARGE",
                    f"File exceeds the {settings.max_upload_size_mb} MB upload limit.",
                    "validation",
                    413,
                )

            chunks.append(chunk)

    except AppError as exc:
        exc.document_id, exc.document_name = document_id, file.filename
        raise

    finally:
        await file.close()

    return await run_in_threadpool(
        pipeline.process,
        document_id,
        file.filename or "",
        b"".join(chunks),
    )


# ==================================================
# LEVEL 3 - DOMAIN-SPECIFIC STRUCTURED EXTRACTION
# ==================================================
def _build_response(
    document: StructuredDocument,
    metadata_only: bool,
    authorize_level3_processing: bool,
    storage: StorageService,
    factory: ExtractorFactory
) -> ExtractionResponse:

    # Generate the existing Level 1 and Level 2 response.
    response = ExtractionResponse.from_document(
        document,
        metadata_only
    )

    # Preserve existing functionality if Level 3 is not requested.
    if not authorize_level3_processing:
        return response

    try:
        logger.info(
            "Starting Level 3 extraction for document_id=%s",
            document.document_id
        )

        structured = run_level3(storage, factory, document.document_id)

        # Populate the Level 3 API response.
        response.structured = (
            None if metadata_only else structured
        )

        response.structured_url = (
            f"{response.result_url}/structured"
        )

        response.structured_download_url = (
            f"{response.structured_url}/download"
        )

        response.structured_status = "completed"

        response.structured_quality_status = (
            structured["quality_validation"]["validation_status"]
        )

        logger.info(
            "Level 3 extraction completed for document_id=%s",
            document.document_id
        )

    except Exception as exc:

        # A Level 3 failure must not affect Levels 1 and 2.
        logger.exception(
            "Level 3 failed document_id=%s type=%s",
            document.document_id,
            type(exc).__name__
        )

        response.structured_status = "failed"

        response.structured_error = (
            "Level 3 extraction failed. "
            "Level 1 and Level 2 remain available. "
            "Check configuration and service logs."
        )

        response.message += "; Level 3 generation failed"

    return response


# ==================================================
# SINGLE PDF EXTRACTION
# ==================================================

@router.post(
    "",
    response_model=ExtractionResponse,
    summary="Extract a single PDF"
)
async def extract_single(
    file: UploadFile = File(
        ...,
        description="PDF document to extract"
    ),
    authorize_adobe_processing: bool = Form(
        False,
        description=_AUTH_DESCRIPTION
    ),
    metadata_only: bool = Form(
        False,
        description=(
            "Omit page content from the response "
            "(full JSON is still stored)."
        )
    ),
    authorize_level3_processing: bool = Form(
        False,
        description=_LEVEL3_DESCRIPTION
    ),
    pipeline: ExtractionPipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
    storage: StorageService = Depends(get_storage),
    factory: ExtractorFactory = Depends(get_extractor_factory)
) -> ExtractionResponse:

    _require_authorization(
        authorize_adobe_processing
    )

    # Existing Level 1 and Level 2 pipeline.
    document = await _process_upload(
        file,
        pipeline,
        settings
    )

    # Generate Level 3 and return the combined response.
    return await run_in_threadpool(
        _build_response,
        document,
        metadata_only,
        authorize_level3_processing,
        storage,
        factory
    )


# ==================================================
# BATCH PDF EXTRACTION
# ==================================================

@router.post(
    "/batch",
    response_model=BatchResponse,
    summary="Extract multiple PDFs sequentially"
)
async def extract_batch(
    files: list[UploadFile] = File(
        ...,
        description="PDF documents to extract"
    ),
    authorize_adobe_processing: bool = Form(
        False,
        description=_AUTH_DESCRIPTION
    ),
    metadata_only: bool = Form(
        False,
        description=(
            "Omit page content from the response "
            "(full JSON is still stored)."
        )
    ),
    authorize_level3_processing: bool = Form(
        False,
        description=_LEVEL3_DESCRIPTION
    ),
    pipeline: ExtractionPipeline = Depends(get_pipeline),
    settings: Settings = Depends(get_settings),
    storage: StorageService = Depends(get_storage),
    factory: ExtractorFactory = Depends(get_extractor_factory)
) -> BatchResponse:

    _require_authorization(
        authorize_adobe_processing
    )

    if len(files) > settings.max_batch_files:
        raise AppError(
            "BATCH_LIMIT_EXCEEDED",
            f"At most {settings.max_batch_files} files are allowed per batch.",
            "validation",
            400,
        )

    started = perf_counter()

    results: list[ExtractionResponse | ErrorResponse] = []

    # Sequential processing: one failure never stops the batch.
    for file in files:

        try:
            # Existing Level 1 and Level 2 extraction.
            document = await _process_upload(
                file,
                pipeline,
                settings
            )

            # Generate Level 3 for the current document.
            response = await run_in_threadpool(
                _build_response,
                document,
                metadata_only,
                authorize_level3_processing,
                storage,
                factory
            )

            results.append(response)

        except AppError as exc:
            results.append(
                ErrorResponse.from_error(exc)
            )

    failed = sum(
        isinstance(r, ErrorResponse)
        for r in results
    )

    level3_failed = sum(
        isinstance(r, ExtractionResponse)
        and r.structured_status == "failed"
        for r in results
    )

    message = (
        "Batch completed"
        if not failed
        else f"Batch completed with {failed} PDF extraction failure(s)"
    )

    if level3_failed:
        message += f"; {level3_failed} Level 3 failure(s)"

    return BatchResponse(
        success=failed == 0,
        message=message,
        summary=BatchSummary(
            total=len(results),
            succeeded=len(results) - failed,
            failed=failed,
            processing_time_seconds=round(
                perf_counter() - started,
                3
            ),
        ),
        results=results,
    )
