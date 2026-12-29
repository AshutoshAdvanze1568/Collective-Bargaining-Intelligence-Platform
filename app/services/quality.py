"""Lightweight completeness checks; the PDF text layer is used for validation only."""
import re
import unicodedata
from collections import Counter
from io import BytesIO

from pypdf import PdfReader

from app.schemas import QualityReport, StructuredDocument
from app.services.text_values import suspect_amounts

_AMOUNT = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\b\d+\.\d+\b|\b\d+(?:\.\d+)?\s?%")


def _amounts(text: str) -> Counter:
    return Counter(re.sub(r"[\s,$]", "", a) for a in _AMOUNT.findall(text))


def _check_numbers(report: QualityReport, number: int, extracted: str, source: str | None, scanned: bool) -> None:
    """Targeted OCR check: flag pages whose amounts are damaged or cannot be confirmed. Never correct them."""
    problems = [f"damaged: {a}" for a in suspect_amounts(extracted)]
    if source and not scanned:
        found, expected = _amounts(extracted), _amounts(source)
        problems += [f"missing or altered: {a}" for a in sorted(expected - found)]
        problems += [f"not in PDF text: {a}" for a in sorted(set(found) - set(expected))]
    elif _amounts(extracted):
        problems.append("amounts read by OCR cannot be verified against a PDF text layer")
    if problems:
        report.suspect_pages.append(number)
        report.numeric_mismatches[number] = problems[:20]


def _tokens(text: str) -> Counter:
    return Counter(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def assess_quality(document: StructuredDocument, pdf: bytes, expected_pages: int,
                   extract_text: bool = True) -> QualityReport:
    reported = (document.metadata.adobe_metadata or {}).get("page_count")
    report = QualityReport(expected_pages=expected_pages,
                           adobe_reported_pages=reported if type(reported) is int else None)
    issues = report.warnings
    failed = False
    if len(document.pages) != expected_pages or (reported is not None and reported != expected_pages):
        issues.append("Adobe page count or normalized page count differs from the validated PDF.")
        failed = True
    try:
        reader = PdfReader(BytesIO(pdf))
        if reader.is_encrypted:
            reader.decrypt("")
    except Exception:
        reader = None
        issues.append("PDF text-layer validation unavailable.")
    all_orders: list[int] = []
    if not extract_text:
        issues.append("Text extraction disabled; full document completeness cannot be assessed.")
    for page in document.pages:
        texts = [b.text or "" for b in page.content_blocks]
        for table in page.tables:
            texts.extend(cell for row in table.header_rows + table.rows for cell in row)
            if table.requires_review:
                report.tables_requiring_review.append(table.table_id)
        page_text = " ".join(texts)
        layer = None
        if reader is not None:
            try:
                layer = reader.pages[page.page_number - 1].extract_text() or ""
            except Exception:
                layer = None
        _check_numbers(report, page.page_number, page_text, layer, page.is_scanned is True)
        extracted = _tokens(page_text)
        if extracted:
            report.pages_with_text += 1
        else:
            report.empty_pages.append(page.page_number)
        order = [(b.reading_order, b.block_id) for b in page.content_blocks]
        order += [(t.reading_order, t.table_id) for t in page.tables]
        all_orders.extend(o for o, _ in order)
        if [id_ for _, id_ in sorted(order)] != page.ordered_content_ids:
            issues.append(f"Page {page.page_number}: inconsistent content order.")
            failed = True
        if not extract_text:
            continue
        if page.is_scanned is True:
            if not extracted:
                report.unexpected_empty_pages.append(page.page_number)
                issues.append(f"Scanned page {page.page_number}: no text; visual review required.")
            continue
        source = None
        if reader is not None:
            try:
                source = _tokens(reader.pages[page.page_number - 1].extract_text() or "")
            except Exception:
                issues.append(f"Page {page.page_number}: text-layer validation unavailable.")
        if source:
            coverage = sum((source & extracted).values()) / sum(source.values())
            report.page_text_coverage[page.page_number] = round(coverage, 4)
            if not extracted:
                report.unexpected_empty_pages.append(page.page_number)
                failed = True
            if coverage < .99:
                issues.append(f"Page {page.page_number}: approximate source token recall {coverage:.1%}; review.")
                if coverage < .80:
                    failed = True
        elif not extracted and source is None:
            report.unexpected_empty_pages.append(page.page_number)
            issues.append(f"Page {page.page_number}: empty extraction could not be verified.")
        elif not source and reader is not None:
            # Truly blank pages are allowed; image-only or vector pages need visual review.
            try:
                if reader.pages[page.page_number - 1].get_contents() is not None:
                    if not extracted:
                        report.unexpected_empty_pages.append(page.page_number)
                    issues.append(f"Page {page.page_number}: no usable PDF text layer; review visually.")
            except Exception:
                issues.append(f"Page {page.page_number}: blank-page status could not be established.")
    if extract_text and any(p.is_scanned for p in document.pages):
        issues.append("Scanned pages require visual/OCR accuracy review; token recall is not measured for them.")
    if extract_text and not report.pages_with_text:
        issues.append("No extracted text anywhere in the document; confirm whether it is blank.")
    if report.suspect_pages:
        issues.append("Numeric values on some pages need verification against the PDF.")
    if report.tables_requiring_review:
        issues.append("One or more tables have uncertain headers, dimensions or data source.")
    if document.unassigned_blocks or document.unassigned_tables:
        issues.append("Unassigned content retained; source page needs review.")
    page_sequence = [p.page_number for p in document.pages
                     for _ in p.ordered_content_ids]
    page_order_pairs = [(b.reading_order, p.page_number) for p in document.pages for b in p.content_blocks]
    page_order_pairs += [(t.reading_order, p.page_number) for p in document.pages for t in p.tables]
    if [p for _, p in sorted(page_order_pairs)] != page_sequence:
        issues.append("Adobe reading order crosses back to an earlier page; review continuity.")
    all_orders += [b.reading_order for b in document.unassigned_blocks]
    all_orders += [t.reading_order for t in document.unassigned_tables]
    if sorted(all_orders) != list(range(1, len(all_orders) + 1)):
        issues.append("Document reading order is incomplete or duplicated.")
        failed = True
    if any("Unmatched table" in w or "no page dimensions" in w for w in document.warnings):
        issues.append("Some Adobe source structure requires review.")
    report.status = "failed" if failed else "needs_review" if issues else "passed"
    return report
