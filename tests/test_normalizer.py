import copy

import pytest

from app.exceptions import AppError
from app.services.archive_reader import ExtractionArchive
from app.services.json_normalizer import JsonNormalizer
from tests.conftest import STRUCTURED, make_archive


def normalize(structured=None, **archive_kwargs):
    raw = make_archive(structured, **archive_kwargs)
    with ExtractionArchive(raw, 10**7, 10**8) as archive:
        data = archive.read_structured_data()
        return JsonNormalizer().normalize(data, archive, document_id="d", document_name="a.pdf", file_size_bytes=1)


def test_pages_are_one_based_and_empty_pages_preserved():
    doc = normalize()
    assert [p.page_number for p in doc.pages] == [1, 2, 3]
    assert doc.pages[2].content_blocks == [] and doc.pages[2].tables == []
    assert (doc.pages[0].width, doc.pages[0].height) == (612, 792)


def test_reading_order_and_text_preserved():
    doc = normalize()
    blocks = [b for p in doc.pages for b in p.content_blocks]
    tables = [t for p in doc.pages for t in p.tables]
    orders = sorted([b.reading_order for b in blocks] + [t.reading_order for t in tables])
    assert orders == list(range(1, len(orders) + 1))
    assert tables[0].reading_order == 3  # H1, P, then the table
    assert blocks[1].text == "Rates are 3.50% from 2024-01-01."


def test_duplicate_child_text_and_table_cells_not_repeated():
    doc = normalize()
    texts = [b.text for p in doc.pages for b in p.content_blocks]
    assert texts.count("Rates are 3.50% from 2024-01-01.") == 1
    assert "Classification" not in texts and "Clerk" not in texts
    assert any("duplicated" in w for w in doc.warnings) and any("without text" in w for w in doc.warnings)


def test_headings_sections_and_unknown_types():
    doc = normalize()
    h1, para = doc.pages[0].content_blocks
    assert (h1.type, h1.heading_level, h1.parent_section) == ("heading", 1, None)
    assert para.section_heading == "ARTICLE 1 - PURPOSE" and para.parent_path == "//Document"
    h2, odd = doc.pages[1].content_blocks
    assert h2.parent_section == "ARTICLE 1 - PURPOSE"
    assert (odd.type, odd.adobe_tag, odd.source_path) == ("other", "Aside", "//Document/Sect/Aside")
    assert h1.font == {"name": "Arial"} and h1.text_size == 12.5 and h1.bounds == [1, 2, 3, 4]


def test_table_structure():
    table = normalize().pages[1].tables[0]
    assert table.source_page == 2 and table.source_path == "//Document/Table"
    assert table.source_file == "tables/fileoutpart0.csv" and table.bounds == [5, 6, 7, 8]
    assert table.header_rows == [["Classification", "Hourly Rate"]]
    assert table.rows == [["Clerk", "$25.00"], ["Analyst", ""]]  # empty cell and "$" formatting preserved
    assert (table.row_count, table.column_count) == (3, 2)
    assert table.section_heading == "ARTICLE 1 - PURPOSE"
    assert [(m.col_span, m.text) for m in table.merged_cells] == [(2, "Clerk")]


def test_no_header_rows_when_adobe_did_not_tag_th():
    data = copy.deepcopy(STRUCTURED)
    data["elements"] = [e for e in data["elements"] if "/TH" not in e["Path"]]
    table = normalize(data).pages[1].tables[0]
    assert table.header_rows == [] and len(table.rows) == 3


def test_table_without_csv_gets_warning():
    data = copy.deepcopy(STRUCTURED)
    data["elements"][3]["filePaths"] = []
    doc = normalize(data)
    assert doc.pages[1].tables[0].rows and any("no usable CSV" in w for w in doc.warnings)


def test_missing_referenced_csv_fails():
    doc = normalize(with_csv=False)
    assert doc.pages[1].tables[0].requires_review
    assert doc.pages[1].tables[0].row_source == "source_cells"


def test_metadata_counts():
    doc = normalize()
    assert (doc.metadata.total_pages, doc.metadata.total_tables, doc.metadata.total_text_blocks) == (3, 1, 4)
    assert doc.metadata.adobe_metadata["language"] == "en-US"


def test_missing_elements_list_rejected():
    with pytest.raises(AppError) as err:
        normalize({"pages": []})
    assert err.value.code == "INVALID_STRUCTURED_DATA"


def test_pages_created_from_page_count_when_missing():
    doc = normalize({"extended_metadata": {"page_count": 2}, "elements": []})
    assert [p.page_number for p in doc.pages] == [1, 2] and doc.warnings
