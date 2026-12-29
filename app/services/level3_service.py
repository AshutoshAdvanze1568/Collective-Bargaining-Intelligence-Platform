"""Run Level 3 for a stored document. Levels 1 and 2 are read, never written."""
from collections.abc import Callable
from pathlib import Path

from app.services.domain_extractor import DomainExtractor
from app.services.storage_service import StorageService

ExtractorFactory = Callable[[Path], DomainExtractor]


def run_level3(storage: StorageService, factory: ExtractorFactory, document_id: str,
               replace: bool = False) -> dict:
    stored = storage.load(document_id)
    storage.ensure_domain_writable(document_id, replace)  # fail before paying for model calls
    content = storage.load_content(document_id)
    # Files written by older releases carry no quality block in Level 2; take it from Level 1.
    quality = stored.get("quality") or {}
    content.setdefault("extraction_quality", {"suspect_pages": quality.get("suspect_pages", [])})
    result = factory(storage.checkpoint_dir(document_id)).extract(
        content, stored["document_name"], quality.get("status", "not_checked"))
    result["quality_validation"]["source_pdf_available"] = storage.source_pdf_path(document_id) is not None
    storage.save_domain(document_id, result, replace)
    return result
