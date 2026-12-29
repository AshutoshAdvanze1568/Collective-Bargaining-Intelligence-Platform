"""Orchestrates: validate -> Adobe extract -> in-memory processing -> normalize -> store."""
import logging
import re
import threading
from time import perf_counter
from importlib.metadata import PackageNotFoundError, version

from app.config import Settings
from app.exceptions import AppError
from app.schemas import StructuredDocument
from app.services.adobe_extraction_service import AdobeExtractionService
from app.services.archive_reader import ExtractionArchive
from app.services.json_normalizer import JsonNormalizer
from app.services.pdf_validator import validate_pdf
from app.services.quality import assess_quality
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)


def safe_filename(name: str) -> str:
    """Keep only the base name and drop control characters; the name is stored as metadata only."""
    base = re.sub(r"[\x00-\x1f\x7f]", "", name.replace("\\", "/").rsplit("/", 1)[-1]).strip()
    return base[:255] or "document.pdf"


class ExtractionPipeline:
    def __init__(self, settings: Settings, adobe: AdobeExtractionService, normalizer: JsonNormalizer,
                 storage: StorageService) -> None:
        self._settings = settings
        self._adobe = adobe
        self._normalizer = normalizer
        self._storage = storage
        self._slots = threading.BoundedSemaphore(settings.max_concurrent_extractions)

    def process(self, document_id: str, filename: str, data: bytes) -> StructuredDocument:
        """Run the full pipeline (blocking). Raises AppError tagged with the document id and name."""
        name = safe_filename(filename)
        try:
            with self._slots:
                return self._run(document_id, name, data)
        except AppError as exc:
            exc.document_id, exc.document_name = document_id, name
            logger.error("Extraction failed document_id=%s file=%s stage=%s code=%s",
                         document_id, name, exc.stage, exc.code)
            raise
        except Exception as exc:
            logger.error("Unexpected failure document_id=%s file=%s type=%s", document_id, name, type(exc).__name__)
            error = AppError("INTERNAL_ERROR", "An unexpected error occurred during extraction.", "unknown")
            error.document_id, error.document_name = document_id, name
            raise error from exc

    def _run(self, document_id: str, name: str, data: bytes) -> StructuredDocument:
        s = self._settings
        started = perf_counter()
        timings: dict[str, float] = {}

        mark = perf_counter()
        pages = validate_pdf(name, data, s)
        timings["validation"] = perf_counter() - mark
        logger.info("Validated document_id=%s file=%s pages=%d", document_id, name, pages)

        response = self._adobe.extract(data)
        timings.update(response.timings)
        if s.save_source_pdf:
            self._storage.save_source(document_id, name, data)

        mark = perf_counter()
        with ExtractionArchive(response.archive, s.max_archive_bytes, s.max_decompressed_bytes) as archive:
            structured = archive.read_structured_data()
            if s.save_raw_adobe_json:
                self._storage.save_raw(document_id, name, archive.read_bytes("structuredData.json"))
            timings["archive_reading"] = perf_counter() - mark
            mark = perf_counter()
            document = self._normalizer.normalize(structured, archive, document_id=document_id,
                                                  document_name=name, file_size_bytes=len(data), expected_pages=pages)
            timings["normalization"] = perf_counter() - mark

        mark = perf_counter()
        document.quality = assess_quality(document, data, pages, s.extract_text)
        timings["quality_validation"] = perf_counter() - mark
        meta = document.metadata
        try:
            meta.adobe_sdk_version = version("pdfservices-sdk")
        except PackageNotFoundError:
            pass
        meta.extraction_options = {"text": s.extract_text, "tables": s.extract_tables,
                                   "styling": s.include_styling, "character_bounds": s.include_character_bounds}
        meta.stage_timings_seconds = {k: round(v, 3) for k, v in timings.items()}
        meta.processing_time_seconds = round(perf_counter() - started, 3)
        self._storage.save(document)

        logger.info("Extraction completed document_id=%s pages=%d blocks=%d tables=%d total=%.2fs quality=%s",
                    document_id, meta.total_pages, meta.total_text_blocks, meta.total_tables,
                    perf_counter() - started, document.quality.status)
        if document.quality.status != "passed":
            logger.warning("Extraction quality requires review document_id=%s", document_id)
        return document
