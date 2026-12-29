import zipfile
from io import BytesIO

import pytest

from app.exceptions import AppError
from app.services.archive_reader import ExtractionArchive
from tests.conftest import make_archive


def code_of(fn):
    with pytest.raises(AppError) as err:
        fn()
    return err.value.code


def test_invalid_zip():
    assert code_of(lambda: ExtractionArchive(b"junk", 10**6, 10**6)) == "INVALID_ARCHIVE"


def test_compressed_and_decompressed_limits():
    raw = make_archive()
    assert code_of(lambda: ExtractionArchive(raw, 10, 10**6)) == "ARCHIVE_LIMIT_EXCEEDED"
    assert code_of(lambda: ExtractionArchive(raw, 10**6, 10)) == "ARCHIVE_LIMIT_EXCEEDED"


def test_zip_bomb_style_archive_rejected():
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("structuredData.json", b"0" * 5_000_000)
    assert len(buffer.getvalue()) < 100_000
    assert code_of(lambda: ExtractionArchive(buffer.getvalue(), 10**6, 1_000_000)) == "ARCHIVE_LIMIT_EXCEEDED"


def test_missing_and_malformed_structured_data():
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("other.txt", "x")
    with ExtractionArchive(buffer.getvalue(), 10**6, 10**6) as archive:
        assert code_of(archive.read_structured_data) == "MISSING_STRUCTURED_DATA"

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("structuredData.json", "{not json")
    with ExtractionArchive(buffer.getvalue(), 10**6, 10**6) as archive:
        assert code_of(archive.read_structured_data) == "INVALID_STRUCTURED_DATA"
