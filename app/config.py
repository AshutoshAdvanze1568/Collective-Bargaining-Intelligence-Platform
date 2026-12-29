"""Centralised, environment-based configuration."""
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

_MB = 1024 * 1024


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    return default if not value else value in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


@dataclass(frozen=True)
class Settings:
    app_name: str = "Adobe PDF Extraction API"
    app_version: str = "1.0.0"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "INFO"
    storage_dir: Path = Path("storage/documents")

    client_id: str = field(default="", repr=False)
    client_secret: str = field(default="", repr=False)

    max_upload_size_mb: int = 50
    max_batch_files: int = 5
    max_concurrent_extractions: int = 1
    max_pages: int = 400
    max_response_archive_size_mb: int = 100
    max_decompressed_size_mb: int = 500
    adobe_connect_timeout_ms: int = 10_000
    adobe_read_timeout_ms: int = 120_000

    save_raw_adobe_json: bool = True
    save_source_pdf: bool = False
    extract_text: bool = True
    extract_tables: bool = True
    include_styling: bool = True
    include_character_bounds: bool = False

    def __post_init__(self) -> None:
        if not (self.extract_text or self.extract_tables):
            raise ValueError("At least one of EXTRACT_TEXT / EXTRACT_TABLES must be true")
        for name in ("max_upload_size_mb", "max_batch_files", "max_concurrent_extractions", "max_pages",
                     "max_response_archive_size_mb", "max_decompressed_size_mb"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name.upper()} must be >= 1")

    @property
    def credentials_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * _MB

    @property
    def max_archive_bytes(self) -> int:
        return self.max_response_archive_size_mb * _MB

    @property
    def max_decompressed_bytes(self) -> int:
        return self.max_decompressed_size_mb * _MB

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        d = cls()
        return cls(
            app_name=os.getenv("APP_NAME") or d.app_name,
            app_version=os.getenv("APP_VERSION") or d.app_version,
            app_host=os.getenv("APP_HOST") or d.app_host,
            app_port=_env_int("APP_PORT", d.app_port),
            log_level=(os.getenv("LOG_LEVEL") or d.log_level).upper(),
            storage_dir=Path(os.getenv("STORAGE_DIR") or d.storage_dir),
            client_id=os.getenv("PDF_SERVICES_CLIENT_ID", "").strip(),
            client_secret=os.getenv("PDF_SERVICES_CLIENT_SECRET", "").strip(),
            max_upload_size_mb=_env_int("MAX_UPLOAD_SIZE_MB", d.max_upload_size_mb),
            max_batch_files=_env_int("MAX_BATCH_FILES", d.max_batch_files),
            max_concurrent_extractions=_env_int("MAX_CONCURRENT_EXTRACTIONS", d.max_concurrent_extractions),
            max_pages=_env_int("MAX_PAGES", d.max_pages),
            max_response_archive_size_mb=_env_int("MAX_RESPONSE_ARCHIVE_SIZE_MB", d.max_response_archive_size_mb),
            max_decompressed_size_mb=_env_int("MAX_DECOMPRESSED_SIZE_MB", d.max_decompressed_size_mb),
            adobe_connect_timeout_ms=_env_int("ADOBE_CONNECT_TIMEOUT_MS", d.adobe_connect_timeout_ms),
            adobe_read_timeout_ms=_env_int("ADOBE_READ_TIMEOUT_MS", d.adobe_read_timeout_ms),
            save_raw_adobe_json=_env_bool("SAVE_RAW_ADOBE_JSON", d.save_raw_adobe_json),
            save_source_pdf=_env_bool("SAVE_SOURCE_PDF", d.save_source_pdf),
            extract_text=_env_bool("EXTRACT_TEXT", d.extract_text),
            extract_tables=_env_bool("EXTRACT_TABLES", d.extract_tables),
            include_styling=_env_bool("INCLUDE_STYLING", d.include_styling),
            include_character_bounds=_env_bool("INCLUDE_CHARACTER_BOUNDS", d.include_character_bounds),
        )


@lru_cache
def get_settings() -> Settings:
    return Settings.from_env()


class Level3Settings(BaseModel):
    """Level 3 extraction settings; every value can be overridden with LEVEL3_<NAME>."""

    model: str = Field("gpt-6-luna", min_length=1)
    reasoning_effort: str = "none"
    max_concurrency: int = Field(3, ge=1, le=20)
    target_chunk_tokens: int = Field(6000, ge=200)
    max_output_tokens: int = Field(12000, ge=1000)
    timeout_seconds: float = Field(120, gt=0)
    max_retries: int = Field(3, ge=0, le=8)
    enable_checkpoints: bool = True
    enable_record_recovery: bool = True
    enable_wage_parser: bool = True
    input_cost_per_million: float = Field(0.10, ge=0)
    output_cost_per_million: float = Field(0.50, ge=0)

    @classmethod
    def from_env(cls) -> "Level3Settings":
        load_dotenv()
        values = {name: os.getenv(f"LEVEL3_{name.upper()}", "").strip() for name in cls.model_fields}
        return cls.model_validate({name: value for name, value in values.items() if value})
