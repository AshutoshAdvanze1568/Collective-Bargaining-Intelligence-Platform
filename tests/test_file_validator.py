import pytest

from app.exceptions import AppError
from app.services.pdf_validator import validate_pdf
from tests.conftest import make_pdf


def code_of(*args):
    with pytest.raises(AppError) as err:
        validate_pdf(*args)
    return err.value.code


def test_valid_pdf_returns_page_count(settings):
    assert validate_pdf("a.PDF", make_pdf(3), settings) == 3


def test_rejections(settings):
    assert code_of("a.docx", make_pdf(), settings) == "INVALID_FILE_TYPE"
    assert code_of("a.pdf", b"", settings) == "EMPTY_FILE"
    assert code_of("a.pdf", b"hello", settings) == "INVALID_FILE_TYPE"
    assert code_of("a.pdf", b"%PDF-1.7 truncated", settings) == "CORRUPTED_PDF"
    assert code_of("a.pdf", make_pdf(password="pw"), settings) == "PASSWORD_PROTECTED_PDF"


def test_size_and_page_limits(settings):
    from dataclasses import replace
    assert code_of("a.pdf", make_pdf(3), replace(settings, max_pages=2)) == "PAGE_LIMIT_EXCEEDED"
    assert code_of("a.pdf", b"%PDF-" + b"0" * 2_000_000, replace(settings, max_upload_size_mb=1)) == "FILE_TOO_LARGE"
