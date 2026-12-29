"""Optional live test. Consumes real Adobe transactions: runs only with explicit opt-in.

    set RUN_LIVE_ADOBE_TEST=1
    set LIVE_TEST_PDF=C:\\path\\to\\sample.pdf
(and valid PDF_SERVICES_CLIENT_ID / PDF_SERVICES_CLIENT_SECRET in .env)
"""
import os
from pathlib import Path

import pytest

from app.config import Settings
from app.services.adobe_extraction_service import AdobeExtractionService
from app.services.archive_reader import ExtractionArchive

PDF = os.getenv("LIVE_TEST_PDF", "")


@pytest.mark.skipif(os.getenv("RUN_LIVE_ADOBE_TEST") != "1" or not Path(PDF).is_file(),
                    reason="Set RUN_LIVE_ADOBE_TEST=1 and LIVE_TEST_PDF to run the live Adobe test")
def test_live_extraction():
    settings = Settings.from_env()
    assert settings.credentials_configured
    response = AdobeExtractionService(settings).extract(Path(PDF).read_bytes())
    with ExtractionArchive(response.archive, settings.max_archive_bytes, settings.max_decompressed_bytes) as archive:
        assert "elements" in archive.read_structured_data()
