"""Safe, purely in-memory reader for the Adobe Extract result archive."""
import json
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from typing import Any

from app.exceptions import AppError

STAGE = "archive_processing"
STRUCTURED_DATA_NAME = "structuredData.json"


class ExtractionArchive:
    """Context manager over the Adobe result ZIP bytes; nothing is ever written to disk."""

    def __init__(self, data: bytes, max_archive_bytes: int, max_decompressed_bytes: int) -> None:
        if len(data) > max_archive_bytes:
            raise AppError("ARCHIVE_LIMIT_EXCEEDED",
                           f"Adobe response archive exceeds the {max_archive_bytes} byte limit.", STAGE, 502)
        try:
            self._zip = zipfile.ZipFile(BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise AppError("INVALID_ARCHIVE", "Adobe response is not a valid ZIP archive.", STAGE, 502) from exc
        names: set[str] = set()
        for info in self._zip.infolist():
            name = info.filename
            path = PurePosixPath(name)
            if (name in names or path.is_absolute() or ".." in path.parts or "\\" in name
                    or ":" in name or info.flag_bits & 1):
                self._zip.close()
                raise AppError("INVALID_ARCHIVE", "Unsafe or duplicate archive member.", STAGE, 502)
            names.add(name)
        if sum(info.file_size for info in self._zip.infolist()) > max_decompressed_bytes:
            self._zip.close()
            raise AppError("ARCHIVE_LIMIT_EXCEEDED",
                           f"Decompressed archive size exceeds the {max_decompressed_bytes} byte limit.", STAGE, 502)

    def __enter__(self) -> "ExtractionArchive":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._zip.close()

    def read_bytes(self, name: str) -> bytes:
        try:
            return self._zip.read(name)
        except KeyError as exc:
            raise AppError("ARCHIVE_MEMBER_MISSING", f"Archive entry '{name}' was not found.", STAGE, 502) from exc
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise AppError("INVALID_ARCHIVE", f"Archive entry '{name}' could not be read.", STAGE, 502) from exc

    def read_structured_data(self) -> dict[str, Any]:
        if STRUCTURED_DATA_NAME not in self._zip.namelist():
            raise AppError("MISSING_STRUCTURED_DATA", f"{STRUCTURED_DATA_NAME} is missing from the Adobe response.",
                           STAGE, 502)
        try:
            data = json.loads(self.read_bytes(STRUCTURED_DATA_NAME).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise AppError("INVALID_STRUCTURED_DATA", f"{STRUCTURED_DATA_NAME} could not be parsed as JSON.",
                           STAGE, 502) from exc
        if not isinstance(data, dict):
            raise AppError("INVALID_STRUCTURED_DATA", f"{STRUCTURED_DATA_NAME} has an unexpected structure.",
                           STAGE, 502)
        return data
