import pytest

from app.exceptions import AppError
from app.services.table_processor import analyze_cells, parse_csv


def test_parse_csv_preserves_empty_cells_quotes_and_formatting():
    raw = '\ufeffRole,"Rate, hourly",Pct\n"Clerk, Sr",$25.00,3.5%\nAide,,\n'.encode("utf-8")
    assert parse_csv(raw) == [["Role", "Rate, hourly", "Pct"], ["Clerk, Sr", "$25.00", "3.5%"], ["Aide", "", ""]]


def test_parse_csv_rejects_undecodable_bytes():
    with pytest.raises(AppError) as err:
        parse_csv(b"\xff\xfe\x00bad")
    assert err.value.code == "TABLE_PROCESSING_FAILED"


def test_multi_level_headers_only_leading_th_rows():
    cells = [{"Path": "//Document/Table/TR/TH/P"}, {"Path": "//Document/Table/TR[2]/TH[3]/P"},
             {"Path": "//Document/Table/TR[3]/TD/P"}, {"Path": "//Document/Table/TR[4]/TH/P"}]
    count, merged = analyze_cells("//Document/Table", cells)
    assert count == 2 and merged == []


def test_indexed_table_path_and_spans():
    cells = [{"Path": "//Document/Table[2]/TR/TH", "attributes": {"RowSpan": 2, "ColSpan": 1}, "Text": "Class"}]
    count, merged = analyze_cells("//Document/Table[2]", cells)
    assert count == 1 and (merged[0].row_span, merged[0].col_span) == (2, 1)


def test_no_header_tagging():
    assert analyze_cells("//Document/Table", [{"Path": "//Document/Table/TR/TD/P"}])[0] == 0
