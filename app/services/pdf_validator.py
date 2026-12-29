"""Pre-flight PDF validation (runs before any data is sent to Adobe)."""
from io import BytesIO

from pypdf import PdfReader

from app.config import Settings
from app.exceptions import AppError

STAGE = "validation"


def validate_pdf(filename: str, data: bytes, settings: Settings) -> int:
    """Validate an uploaded PDF and return its page count."""
    if not filename.lower().endswith(".pdf"):
        raise AppError("INVALID_FILE_TYPE", "Only files with a .pdf extension are accepted.", STAGE, 415)
    if not data:
        raise AppError("EMPTY_FILE", "The uploaded file is empty.", STAGE, 400)
    if len(data) > settings.max_upload_bytes:
        raise AppError("FILE_TOO_LARGE", f"File exceeds the {settings.max_upload_size_mb} MB upload limit.",
                       STAGE, 413)
    if b"%PDF-" not in data[:1024]:
        raise AppError("INVALID_FILE_TYPE", "The file does not have a PDF signature.", STAGE, 415)
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise AppError("PASSWORD_PROTECTED_PDF", "Password-protected PDFs are not supported.", STAGE, 422)
        pages = len(reader.pages)
    except AppError:
        raise
    except Exception as exc:  # pypdf raises several unrelated types for damaged files
        raise AppError("CORRUPTED_PDF", "The PDF is corrupted or unreadable.", STAGE, 422) from exc
    if pages < 1:
        raise AppError("CORRUPTED_PDF", "The PDF contains no pages.", STAGE, 422)
    if pages > settings.max_pages:
        raise AppError("PAGE_LIMIT_EXCEEDED", f"PDF has {pages} pages; the configured limit is {settings.max_pages}.",
                       STAGE, 422)
    return pages
