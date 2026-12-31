"""Generate canonical Level 3 business JSON with extraction diagnostics."""
from collections.abc import Callable
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from app.services.domain_extractor import DomainExtractor
from app.services.storage_service import StorageService
from app.services.domain_assembler import DomainAssembler

ExtractorFactory = Callable[[Path], DomainExtractor]


def run_level3(
    storage: StorageService,
    factory: ExtractorFactory,
    document_id: str,
    replace: bool = False,
) -> dict:
    # Reuse existing Level 1 and Level 2 outputs.
    stored = storage.load(document_id)
    storage.ensure_domain_writable(document_id, replace)
    content = storage.load_content(document_id)
    quality = stored.get("quality") or {}
    content.setdefault("extraction_quality", {"suspect_pages": quality.get("suspect_pages", [])})
    upstream_status = quality.get("status", "not_checked")

    # Keep the current extraction mechanism unchanged.
    extracted = factory(storage.checkpoint_dir(document_id)).extract(
        content, stored["document_name"], upstream_status
    )

    # Carry original upstream diagnostics into the internal report before assembly.
    report = extracted["quality_validation"]
    report["upstream_quality_status"] = upstream_status
    report["upstream_quality_details"] = deepcopy(quality)
    pdf_path = storage.source_pdf_path(document_id)
    report["source_pdf_available"] = pdf_path is not None

    document_context = {}
    if pdf_path is not None:
        pdf_hash = sha256(pdf_path.read_bytes()).hexdigest()
        document_context["content_sha256"] = pdf_hash
        document_context["version_id"] = f"PDF-{pdf_hash}"

    # Persist only canonical, validated V2.0 output.
    result = DomainAssembler().assemble(extracted, document_context=document_context)
    storage.save_domain(document_id, result, replace)
    return result
