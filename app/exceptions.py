"""Single application error type carrying everything the API needs to report a failure."""
from typing import Any


class AppError(Exception):
    """A sanitized, actionable failure raised at any pipeline stage."""

    def __init__(self, code: str, message: str, stage: str, status_code: int = 500,
                 retryable: bool = False, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage
        self.status_code = status_code
        self.retryable = retryable
        self.details = details
        self.document_id: str | None = None
        self.document_name: str | None = None
