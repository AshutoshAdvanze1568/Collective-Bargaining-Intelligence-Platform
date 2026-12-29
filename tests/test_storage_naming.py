"""Regression tests for filename-based JSON storage."""
from uuid import uuid4

import pytest

from app.exceptions import AppError
from app.schemas import Metadata, StructuredDocument
from app.services.storage_service import StorageService


def make_document(name):
    return StructuredDocument(document_id=str(uuid4()), document_name=name,
                              metadata=Metadata(), pages=[])


def test_named_json_and_duplicate_pdf_names(tmp_path):
    storage = StorageService(tmp_path)
    first, second = [make_document('183347 - AA.pdf') for _ in range(2)]
    for document in (first, second):
        storage.save(document)
        path = storage.path_for(document.document_id)
        assert path.name == '183347 - AA_adobe.json'
        assert path.parent.name == f'183347 - AA_{document.document_id}'
        assert storage.load(document.document_id)['document_name'] == document.document_name
    assert storage.path_for(first.document_id) != storage.path_for(second.document_id)
    assert len(list(tmp_path.rglob('*.json'))) == 4


def test_legacy_uuid_folder_still_readable(tmp_path):
    document = make_document('old.pdf')
    folder = tmp_path / document.document_id
    folder.mkdir()
    (folder / 'structured_output.json').write_text(document.model_dump_json(), encoding='utf-8')
    assert StorageService(tmp_path).load(document.document_id)['document_name'] == 'old.pdf'


@pytest.mark.parametrize('name', ['../../CON.pdf', 'a:b?.pdf', 'normal.pdf'])
def test_safe_filename(tmp_path, name):
    storage = StorageService(tmp_path)
    document = make_document(name)
    storage.save(document)
    path = storage.path_for(document.document_id)
    assert path.is_relative_to(tmp_path)
    assert ':' not in path.name and '?' not in path.name
    assert path.name.upper() != 'CON_ADOBE.JSON'


def test_invalid_document_id(tmp_path):
    with pytest.raises(AppError) as exc:
        StorageService(tmp_path).path_for('../bad')
    assert exc.value.code == 'INVALID_DOCUMENT_ID'
