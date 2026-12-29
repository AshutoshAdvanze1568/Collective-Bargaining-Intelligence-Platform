import json
import zipfile
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.config import Settings, get_settings
from app.dependencies import get_pipeline, get_storage
from app.main import app
from app.services.adobe_extraction_service import AdobeResponse
from app.services.extraction_pipeline import ExtractionPipeline
from app.services.json_normalizer import JsonNormalizer
from app.services.storage_service import StorageService

CSV = "Classification,Hourly Rate\r\nClerk,$25.00\r\nAnalyst,\r\n"

STRUCTURED = {
    "extended_metadata": {"page_count": 3, "language": "en-US"},
    "pages": [{"page_number": 0, "width": 612, "height": 792}, {"page_number": 1, "width": 612, "height": 792},
              {"page_number": 2, "width": 612, "height": 792}],
    "elements": [
        {"Path": "//Document/H1", "Page": 0, "Text": "ARTICLE 1 - PURPOSE", "Bounds": [1, 2, 3, 4],
         "Font": {"name": "Arial"}, "TextSize": 12.5},
        {"Path": "//Document/P", "Page": 0, "Text": "Rates are 3.50% from 2024-01-01."},
        {"Path": "//Document/P/ParagraphSpan", "Page": 0, "Text": "Rates are 3.50% from 2024-01-01."},
        {"Path": "//Document/Table", "Page": 1, "Bounds": [5, 6, 7, 8],
         "filePaths": ["tables/fileoutpart0.csv", "tables/fileoutpart1.png"]},
        {"Path": "//Document/Table/TR/TH/P", "Page": 1, "Text": "Classification"},
        {"Path": "//Document/Table/TR/TH[2]/P", "Page": 1, "Text": "Hourly Rate"},
        {"Path": "//Document/Table/TR[2]/TD", "Page": 1, "Text": "Clerk", "attributes": {"ColSpan": 2}},
        {"Path": "//Document/Table/TR[2]/TD/P", "Page": 1, "Text": "Clerk"},
        {"Path": "//Document/H2", "Page": 1, "Text": "Section 1.1"},
        {"Path": "//Document/Sect/Aside", "Page": 1, "Text": "Odd element"},
        {"Path": "//Document/P[2]", "Page": 1, "Text": "   "},
    ],
}


def make_archive(structured=None, csv_text=CSV, with_csv=True) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("structuredData.json", json.dumps(STRUCTURED if structured is None else structured))
        if with_csv:
            z.writestr("tables/fileoutpart0.csv", csv_text)
        z.writestr("tables/fileoutpart1.png", b"\x89PNG fake")
    return buffer.getvalue()


def make_pdf(pages=3, password=None) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(612, 792)
    if password:
        writer.encrypt(password)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class FakeAdobe:
    """Stands in for AdobeExtractionService; never contacts Adobe."""

    def __init__(self, archive=None, error=None):
        self.archive, self.error, self.calls = archive or make_archive(), error, 0

    def extract(self, pdf_bytes):
        self.calls += 1
        if self.error:
            raise self.error
        return AdobeResponse(self.archive, {"adobe_upload": 0.1, "adobe_processing": 0.2, "result_retrieval": 0.3})


@pytest.fixture
def settings(tmp_path):
    return Settings(storage_dir=tmp_path / "documents", client_id="id", client_secret="secret", max_batch_files=3)


@pytest.fixture
def storage(settings):
    return StorageService(settings.storage_dir)


@pytest.fixture
def adobe():
    return FakeAdobe()


@pytest.fixture
def pipeline(settings, adobe, storage):
    return ExtractionPipeline(settings, adobe, JsonNormalizer(), storage)


@pytest.fixture
def client(settings, pipeline, storage):
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_pipeline] = lambda: pipeline
    app.dependency_overrides[get_storage] = lambda: storage
    yield TestClient(app)
    app.dependency_overrides.clear()
