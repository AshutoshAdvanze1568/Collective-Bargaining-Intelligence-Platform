"""Regressions for the observed missing clauses, empty pages and all-header wage tables.
Fixtures are synthetic (not actual Adobe raw output). No live Adobe transactions.
"""
import json
import zipfile
from dataclasses import replace
from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.exceptions import AppError
from app.services.archive_reader import ExtractionArchive
from app.services.extraction_pipeline import ExtractionPipeline
from app.services.json_normalizer import JsonNormalizer
from app.services.quality import assess_quality
from tests.conftest import FakeAdobe, make_archive, make_pdf


def normalize(elements, expected_pages=5, csv_text="Job,2025\nParamedic,3.95%\n"):
    raw = {"elements": elements, "extended_metadata": {"page_count": expected_pages}}
    with ExtractionArchive(make_archive(raw, csv_text), 10**7, 10**8) as archive:
        return JsonNormalizer().normalize(raw, archive, document_id="d", document_name="a.pdf",
                                          file_size_bytes=1, expected_pages=expected_pages)


def test_nested_kids_and_cross_page_numbered_clauses():
    doc = normalize([
        {"Path": "//Document/H1", "Page": 0, "Text": "INTRODUCTION"},
        {"Path": "//Document/L/LI", "Page": 0, "Kids": [
            {"Path": "//Document/L/LI/Lbl", "Text": "1."},
            {"Path": "//Document/L/LI/LBody/P/ParagraphSpan", "Page": 0, "Text": "Beginning"},
            {"Path": "//Document/L/LI/LBody/P/ParagraphSpan[2]", "Page": 1, "Text": "Continuation"},
            {"Path": "//Document/L/LI/LBody/P[2]", "Page": 2, "Text": "Another clause"},
        ]},
    ])
    assert [b.text for p in doc.pages for b in p.content_blocks] == [
        "INTRODUCTION", "1.", "Beginning", "Continuation", "Another clause"]
    begin, continuation = doc.pages[0].content_blocks[-1], doc.pages[1].content_blocks[0]
    assert begin.continuation_key == continuation.continuation_key
    assert begin.list_item_path == continuation.list_item_path
    assert continuation.section_heading == "INTRODUCTION"
    assert len(doc.pages) == 5


def test_parent_text_and_nested_unique_child_not_lost():
    doc = normalize([{"Path": "//Document/P", "Page": 0, "Text": "Parent text", "Kids": [
        {"Path": "//Document/P/StyleSpan", "Text": "Parent text"},
        {"Path": "//Document/P/StyleSpan[2]", "Text": "Additional clause"},
    ]}])
    assert [b.text for b in doc.pages[0].content_blocks] == ["Parent text", "Additional clause"]


def test_missing_and_invalid_page_content_retained():
    doc = normalize([{"Path": "//Document/P", "Text": "Unknown page"},
                     {"Path": "//Document/P[2]", "Page": 99, "Text": "Invalid page"}])
    assert [b.text for b in doc.unassigned_blocks] == ["Unknown page", "Invalid page"]
    assert len(doc.pages) == 5


def test_all_th_wage_rows_retained_and_flagged():
    path = "//Document/Table"
    doc = normalize([{"Path": path, "Page": 4, "filePaths": ["tables/fileoutpart0.csv"]},
                     {"Path": path + "/TR/TH", "Page": 4, "Text": "Job"},
                     {"Path": path + "/TR[2]/TH", "Page": 4, "Text": "Paramedic"}])
    table = doc.pages[4].tables[0]
    assert table.header_rows == [] and table.rows == [["Job", "2025"], ["Paramedic", "3.95%"]]
    assert table.requires_review and table.header_status == "unknown"


def test_row_label_th_does_not_turn_data_row_into_header():
    path = "//Document/Table"
    doc = normalize([{"Path": path, "Page": 0, "filePaths": ["tables/fileoutpart0.csv"]},
                     {"Path": path + "/TR/TH", "Page": 0, "Text": "Job"},
                     {"Path": path + "/TR/TH[2]", "Page": 0, "Text": "2025"},
                     {"Path": path + "/TR[2]/TH", "Page": 0, "Text": "Paramedic"},
                     {"Path": path + "/TR[2]/TD", "Page": 0, "Text": "3.95%"}])
    table = doc.pages[0].tables[0]
    assert table.header_rows == [["Job", "2025"]] and table.rows == [["Paramedic", "3.95%"]]


def test_same_table_path_on_two_pages_keeps_distinct_cells_and_order():
    path = "//Document/Table"
    elements = []
    for page, value in [(0, "$25.00"), (1, "$30.00")]:
        elements += [{"Path": "//Document/H1", "Page": page, "Text": "Rates"},
                     {"Path": path, "Page": page},
                     {"Path": path + "/TR/TD/P", "Page": page, "Text": value},
                     {"Path": "//Document/P", "Page": page, "Text": "After table"}]
    doc = normalize(elements)
    assert [p.tables[0].rows for p in doc.pages[:2]] == [[["$25.00"]], [["$30.00"]]]
    assert doc.pages[0].ordered_content_ids == ["block_001", "table_001", "block_002"]
    assert doc.pages[1].ordered_content_ids == ["block_003", "table_002", "block_004"]


def text_pdf(texts):
    """Create a small real text-layer PDF for validation tests, using pypdf only."""
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(612, 792)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
                NameObject("/F1"): writer._add_object(font)})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_quality_detects_empty_nonblank_page_and_does_not_fail_blank_page():
    doc = normalize([{"Path": "//Document/P", "Page": 0, "Text": "First clause"}], expected_pages=3)
    report = assess_quality(doc, text_pdf(["First clause", "Missing legal clause", ""]), 3)
    assert report.status == "failed"
    assert report.unexpected_empty_pages == [2]
    assert report.page_text_coverage == {1: 1.0, 2: 0.0}


def test_quality_pass_is_not_accuracy_certification():
    doc = normalize([{"Path": "//Document/P", "Page": 0, "Text": "Exact clause"}], expected_pages=1)
    # Adobe omitted page dimensions, so inject available metadata for this fixture.
    doc.warnings.clear()
    assert assess_quality(doc, text_pdf(["Exact clause"]), 1).status == "passed"


def test_diagnostic_opt_in_and_normalized_file_names(settings, storage):
    from uuid import uuid4
    s = replace(settings, save_raw_adobe_json=True)
    pipeline = ExtractionPipeline(s, FakeAdobe(), JsonNormalizer(), storage)
    doc = pipeline.process(str(uuid4()), "agreement.pdf", make_pdf())
    folder = storage.path_for(doc.document_id).parent
    assert sorted(p.name for p in folder.iterdir()) == ["agreement_adobe.json", "agreement_content_only.json", "raw_adobe.json"]
    assert "elements" in json.loads((folder / "raw_adobe.json").read_text())
    assert "quality" in storage.load(doc.document_id)


def test_archive_duplicate_and_unsafe_members():
    for names in [["structuredData.json", "structuredData.json"], ["../escape"]]:
        out = BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for name in names:
                z.writestr(name, "{}")
        with pytest.raises(AppError) as exc:
            ExtractionArchive(out.getvalue(), 10**6, 10**6)
        assert exc.value.code == "INVALID_ARCHIVE"
