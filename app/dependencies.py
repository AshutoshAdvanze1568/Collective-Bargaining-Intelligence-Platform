"""Shared FastAPI dependencies (overridable in tests)."""
from functools import lru_cache
from pathlib import Path

from app.config import get_settings
from app.services.adobe_extraction_service import AdobeExtractionService
from app.services.domain_extractor import DomainExtractor
from app.services.extraction_pipeline import ExtractionPipeline
from app.services.json_normalizer import JsonNormalizer
from app.services.level3_service import ExtractorFactory
from app.services.storage_service import StorageService


@lru_cache
def get_storage() -> StorageService:
    return StorageService(get_settings().storage_dir)


@lru_cache
def get_pipeline() -> ExtractionPipeline:
    settings = get_settings()
    return ExtractionPipeline(settings, AdobeExtractionService(settings),
                              JsonNormalizer(settings.include_character_bounds), get_storage())


def get_extractor_factory() -> ExtractorFactory:
    def create(checkpoint_dir: Path) -> DomainExtractor:
        return DomainExtractor(checkpoint_dir=checkpoint_dir)

    return create
