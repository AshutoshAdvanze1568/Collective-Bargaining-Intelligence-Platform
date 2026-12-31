"""Local JSON-only storage: one PDF-named JSON file per successfully processed document."""
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

from app.exceptions import AppError
from app.schemas import StructuredDocument
from app.services.content_cleaner import build_content_json

import logging

logger = logging.getLogger(__name__)

FILE_NAME = "structured_output.json"


class StorageService:
    def __init__(self, root: Path) -> None:
        self._root = root

    @staticmethod
    def _document_id(document_id: str) -> str:
        try:
            normalized = str(UUID(document_id))  # only canonical UUIDs reach the filesystem
        except ValueError as exc:
            raise AppError("INVALID_DOCUMENT_ID", "document_id must be a valid UUID.", "retrieval", 400) from exc
        return normalized

    @staticmethod
    def _filename_stem(name: str) -> str:
        stem = Path(name.replace("\\", "/").rsplit("/", 1)[-1]).stem
        stem = re.sub(r'[^\w .-]', "_", stem).strip(" .")[:80].rstrip(" .")
        if not stem or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", stem, re.I):
            stem = f"document_{stem}" if stem else "document"
        return stem

    def _target(self, document_id: str, document_name: str) -> Path:
        document_id = self._document_id(document_id)
        stem = self._filename_stem(document_name)
        return self._root / f"{stem}_{document_id}" / f"{stem}_adobe.json"

    def save(self, document: StructuredDocument) -> None:
        adobe = self._target(document.document_id, document.document_name)
        clean = adobe.with_name(f"{self._filename_stem(document.document_name)}_content_only.json")
        data = document.model_dump(mode="json")
        cleaned = build_content_json(data)

        if adobe.exists() or clean.exists():
            raise AppError("DOCUMENT_ALREADY_EXISTS", "Document output already exists.", "storage", 409)

        # Save clean first; the Adobe file is the retrieval/commit marker.
        self._write(clean, json.dumps(cleaned, ensure_ascii=False, indent=2, allow_nan=False))

        try:
            self._write(adobe, document.model_dump_json(indent=2))
        except Exception:
            try:
                clean.unlink(missing_ok=True)
                if not any(clean.parent.iterdir()):
                    clean.parent.rmdir()
            except OSError:
                logger.exception("Could not remove incomplete output for %s", document.document_id)
            raise

        logger.info("Saved Adobe and content JSON for document_id=%s", document.document_id)

    def save_source(self, document_id: str, document_name: str, pdf: bytes) -> None:
        self._write(self._target(document_id, document_name).parent / "source.pdf", pdf)

    def save_raw(self, document_id: str, document_name: str, raw: bytes) -> None:
        target = self._target(document_id, document_name).parent / "raw_adobe.json"

        if target == self._target(document_id, document_name):
            target = target.with_name("raw_adobe_diagnostic.json")

        self._write(target, raw)  # byte-for-byte, unchanged

    @staticmethod
    def _write(target: Path, data: str | bytes) -> None:
        tmp_name = None

        try:
            target.parent.mkdir(parents=True, exist_ok=True)

            if target.parent.is_symlink() or target.is_symlink():
                raise OSError("Unsafe storage path")

            fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")

            with os.fdopen(fd, "wb") as handle:
                handle.write(data.encode("utf-8") if isinstance(data, str) else data)

            os.replace(tmp_name, target)

        except OSError as exc:
            if tmp_name:
                Path(tmp_name).unlink(missing_ok=True)

            try:
                target.parent.rmdir()
            except OSError:
                pass

            raise AppError("STORAGE_FAILED", "The JSON could not be saved locally.", "storage", 500) from exc

    def path_for(self, document_id: str) -> Path:
        normalized = self._document_id(document_id)
        legacy = self._root / normalized / FILE_NAME

        if legacy.is_file() and not legacy.is_symlink() and not legacy.parent.is_symlink():
            return legacy

        suffix = f"_{normalized}"

        for folder in self._root.glob(f"*{suffix}"):
            if not folder.is_dir() or folder.is_symlink():
                continue

            stem = folder.name[:-len(suffix)]

            for filename in (f"{stem}_adobe.json", f"{stem}.json"):
                path = folder / filename

                if path.is_file() and not path.is_symlink():
                    return path

        raise AppError("DOCUMENT_NOT_FOUND", f"No stored document with id '{document_id}'.", "retrieval", 404)

    def load(self, document_id: str) -> dict[str, Any]:
        path = self.path_for(document_id)

        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AppError("STORAGE_FAILED", "The stored document could not be read.", "retrieval", 500) from exc

    def content_path_for(self, document_id: str) -> Path:
        adobe = self.path_for(document_id)
        suffix = f"_{self._document_id(document_id)}"
        stem = adobe.parent.name[:-len(suffix)] if adobe.parent.name.endswith(suffix) else None

        if stem:
            path = adobe.with_name(f"{stem}_content_only.json")

            if path.is_file() and not path.is_symlink():
                return path

        raise AppError("CONTENT_NOT_FOUND", "No cleaned JSON stored for this document.", "retrieval", 404)

    def load_content(self, document_id: str) -> dict[str, Any]:
        try:
            path = self.content_path_for(document_id)
        except AppError as exc:
            if exc.code != "CONTENT_NOT_FOUND":
                raise
            # Documents saved without a Level 2 file: derive it from the stored Level 1 JSON.
            return build_content_json(self.load(document_id))

        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AppError("STORAGE_FAILED", "The cleaned JSON could not be read.", "retrieval", 500) from exc

    # ==================================================
    # LEVEL 3 - DOMAIN-SPECIFIC STRUCTURED JSON STORAGE
    # ==================================================

    def _domain_target(self, document_id: str) -> Path:
        adobe = self.path_for(document_id)
        suffix = f"_{self._document_id(document_id)}"
        stem = adobe.parent.name.removesuffix(suffix)
        return adobe.with_name(f"{stem}_structured.json")

    def checkpoint_dir(self, document_id: str) -> Path:
        return self.path_for(document_id).parent / "level3_checkpoints"

    def source_pdf_path(self, document_id: str) -> Path | None:
        path = self.path_for(document_id).parent / "source.pdf"
        return path if path.is_file() and not path.is_symlink() else None

    def ensure_domain_writable(self, document_id: str, replace: bool = False) -> None:
        target = self._domain_target(document_id)
        if target.is_symlink() or (target.exists() and not replace):
            raise AppError("DOMAIN_ALREADY_EXISTS", "Level 3 output already exists.", "domain_storage", 409)


    def save_domain(
        self,
        document_id: str,
        data: dict[str, Any],
        replace: bool = False
    ) -> Path:
        """Persist only the latest Level 3 V2.0 JSON."""

        self.ensure_domain_writable(document_id, replace)

        target = self._domain_target(document_id)

        if data.get("schema_version") != "2.0":
            raise AppError(
                "INVALID_DOMAIN_SCHEMA",
                "Only Level 3 schema version 2.0 is supported.",
                "domain_storage",
                500
            )

        text = json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
            allow_nan=False
        )

        self._write(target, text)

        return target

    def domain_path_for(self, document_id: str) -> Path:
        """Retrieve the Level 3 structured JSON file path."""

        target = self._domain_target(document_id)

        if target.is_file() and not target.is_symlink():
            return target

        raise AppError(
            "DOMAIN_NOT_FOUND",
            "No Level 3 JSON stored for this document.",
            "retrieval",
            404
        )

    def load_domain(self, document_id: str) -> dict[str, Any]:
        """Load the Level 3 structured JSON content."""

        try:
            return json.loads(
                self.domain_path_for(document_id).read_text(
                    encoding="utf-8"
                )
            )

        except (OSError, json.JSONDecodeError) as exc:
            raise AppError(
                "STORAGE_FAILED",
                "The Level 3 JSON could not be read.",
                "retrieval",
                500
            ) from exc
