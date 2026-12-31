"""Retrieval of previously extracted documents (no Adobe call)."""

from typing import Any

from fastapi import APIRouter, Depends, Form, Query
from fastapi.responses import FileResponse

from app.dependencies import get_extractor_factory, get_storage
from app.exceptions import AppError
from app.services.domain_extractor import DomainExtractionError
from app.services.level3_service import ExtractorFactory, run_level3
from app.services.storage_service import StorageService


router = APIRouter(
    prefix="/documents",
    tags=["documents"]
)


# ==================================================
# LEVEL 1 - ADOBE JSON
# ==================================================

@router.get(
    "/{document_id}",
    summary="Retrieve stored Adobe JSON"
)
def get_document(
    document_id: str,
    metadata_only: bool = Query(
        False,
        description="Omit page content."
    ),
    storage: StorageService = Depends(get_storage)
) -> dict[str, Any]:

    document = storage.load(document_id)

    if metadata_only:
        for key in (
            "pages",
            "unassigned_blocks",
            "unassigned_tables"
        ):
            document.pop(key, None)

    return document


@router.get(
    "/{document_id}/download",
    summary="Download Adobe JSON file"
)
def download_document(
    document_id: str,
    storage: StorageService = Depends(get_storage)
) -> FileResponse:

    path = storage.path_for(document_id)

    return FileResponse(
        path,
        media_type="application/json",
        filename=path.name
    )


# ==================================================
# LEVEL 2 - CONTENT-ONLY JSON
# ==================================================

@router.get(
    "/{document_id}/content",
    summary="Retrieve content-only JSON"
)
def get_content(
    document_id: str,
    storage: StorageService = Depends(get_storage)
) -> dict[str, Any]:

    return storage.load_content(document_id)


@router.get(
    "/{document_id}/content/download",
    summary="Download content-only JSON file"
)
def download_content(
    document_id: str,
    storage: StorageService = Depends(get_storage)
) -> FileResponse:

    path = storage.content_path_for(document_id)

    return FileResponse(
        path,
        media_type="application/json",
        filename=path.name
    )


# ==================================================
# LEVEL 3 - DOMAIN-SPECIFIC STRUCTURED JSON
# ==================================================

@router.get(
    "/{document_id}/structured",
    summary="Retrieve domain-specific structured JSON"
)
def get_structured(
    document_id: str,
    storage: StorageService = Depends(get_storage)
) -> dict[str, Any]:

    return storage.load_domain(document_id)


@router.get(
    "/{document_id}/structured/download",
    summary="Download domain-specific structured JSON file"
)
def download_structured(
    document_id: str,
    storage: StorageService = Depends(get_storage)
) -> FileResponse:

    path = storage.domain_path_for(document_id)

    return FileResponse(
        path,
        media_type="application/json",
        filename=path.name
    )


@router.post(
    "/{document_id}/structured",
    summary="Run Level 3 again from stored Level 2 JSON (no Adobe call)"
)
def rerun_structured(
    document_id: str,
    authorize_level3_processing: bool = Form(False, description="Authorize sending agreement text to OpenAI."),
    replace: bool = Form(False,     description="Replace existing Level 3 output with the newly generated canonical V2.0 JSON. No backup copy is retained."),
    storage: StorageService = Depends(get_storage),
    factory: ExtractorFactory = Depends(get_extractor_factory)
) -> dict[str, Any]:

    if not authorize_level3_processing:
        raise AppError("OPENAI_PROCESSING_NOT_AUTHORIZED",
                       "Set authorize_level3_processing=true.", "authorization", 403)

    try:
        return run_level3(storage, factory, document_id, replace)
    except DomainExtractionError as exc:
        raise AppError("LEVEL3_FAILED", str(exc), "domain_extraction", 502) from exc
