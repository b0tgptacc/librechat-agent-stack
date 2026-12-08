"""Service evidence from synthetic workbooks; never call a model or spawn a job thread."""
import io
import json
import time
from zipfile import ZipFile

import pytest
from test_core_jobs import svc, client
from test_xlsx_translation import fixture, translate

SHEET = 'xl/worksheets/sheet1.xml'
SHARED = 'xl/sharedStrings.xml'
JOB_ID = 'a' * 32


def run_workbook(svc, tmp_path, monkeypatch, parts=None, translator=translate):
    work = tmp_path / JOB_ID
    work.mkdir()
    src = work / 'synthetic.xlsx'
    fixture(src, parts)
    original = src.read_bytes()
    monkeypatch.setattr(svc, 'active_jobs', {JOB_ID})
    monkeypatch.setattr(svc, 'make_translator', lambda *a, **kw: translator)
    monkeypatch.setattr(svc, 'to_pdf', lambda *a: pytest.fail('XLSX must not be converted'))
    monkeypatch.setattr(svc, 'to_docx', lambda *a: pytest.fail('XLSX must not be converted'))
    svc.jobs[JOB_ID] = dict(user='alice', created=time.time(), status='queued', stage='',
                          done=0, total=0, notes=[], files={}, target='ru', name=src.name, source=src.name)
    svc.run_job(JOB_ID, src, 'ru')
    assert src.read_bytes() == original
    assert JOB_ID not in svc.active_jobs
    persisted = json.loads((work / 'job.json').read_text())
    assert persisted == svc.jobs[JOB_ID]
    c = client(svc)
    status = c.get('/translate/api/jobs/' + JOB_ID)
    assert status.status_code == 200
    assert status.json['files'] == persisted['files']
    response = c.get('/translate/api/jobs/' + JOB_ID + '/qa_report')
    assert response.status_code == 200
    report = json.loads(response.data)
    assert report == json.loads((work / 'translation-qa-report.json').read_text())
    assert client(svc, 'bob').get('/translate/api/jobs/' + JOB_ID + '/qa_report').status_code == 404
    assert svc.app.test_client().get('/translate/api/jobs/' + JOB_ID + '/qa_report').status_code == 401
    return c, persisted, report, src


def test_downloaded_qa_has_translator_inventory_not_independent_coverage(svc, tmp_path, monkeypatch):
    c, job, report, src = run_workbook(svc, tmp_path, monkeypatch)
    assert job['status'] == 'done_with_warnings'
    assert report['status'] == 'REVIEW_REQUIRED'
    assert report['visual_review'] == 'pending'
    assert report['semantic_review'] == 'not_performed'
    assert 'xlsx' in report, 'service QA must publish the XLSX inventory, including skipped reasons'
    metadata = report['xlsx']
    assert metadata['translated_segments'] == 3
    assert metadata['status'] == 'translated_text_requires_review'
    assert metadata['visual_review_required'] is True
    inventory = metadata['inventory']
    by_locations = {tuple(row['locations']): row for row in inventory}
    assert len(inventory) == 6
    for cell, reason in [('D1', 'non_text_cell'), ('E1', 'formula_or_cached_value'),
                         ('F1', 'explicit_protected_identifier')]:
        row = by_locations[(SHEET + '!' + cell,)]
        assert row['status'] == 'skipped'
        assert row['reason'] == reason
    shared = by_locations[(SHEET + '!A1', SHEET + '!G1')]
    assert shared == dict(part=SHARED, locations=[SHEET + '!A1', SHEET + '!G1'],
                          source='Hello world', status='selected', reason=None)
    assert len([row for row in inventory if row['status'] == 'selected']) == 3
    coverage = report['source_coverage']
    assert coverage['status'] == 'NOT_PERFORMED'
    assert coverage['independent'] is False
    assert 'translator-derived' in coverage['method']
    assert 'uncollected_source_tokens' not in coverage
    response = c.get('/translate/api/jobs/' + JOB_ID + '/xlsx')
    assert response.status_code == 200
    with ZipFile(src) as before, ZipFile(io.BytesIO(response.data)) as after:
        assert before.namelist() == after.namelist()
        for name in before.namelist():
            expected = before.read(name)
            if name in (SHEET, SHARED):
                for old, new in [('Hello world', 'Привет мир'), ('Good ', 'Доброе '),
                                 ('morning', 'утро'), ('Thank ', 'Спасибо '), ('you', 'вам')]:
                    expected = expected.replace(old.encode(), new.encode())
            assert after.read(name) == expected


def test_no_translatable_text_keeps_skip_inventory_without_releasing_workbook(svc, tmp_path, monkeypatch):
    parts = fixture(tmp_path / 'template.xlsx')
    parts[SHARED] = parts[SHARED].replace('Hello world', 'EXW').replace('Good ', '').replace('morning', '')
    parts[SHEET] = parts[SHEET].replace('Thank ', '').replace('you', '')
    c, job, report, src = run_workbook(svc, tmp_path, monkeypatch, parts)
    assert job['status'] == 'error'
    assert set(job['files']) == {'qa_report'}
    assert report['status'] == 'FAIL'
    assert report['failure_type'] == 'artifact_incomplete'
    assert report['semantic_review'] == 'not_performed'
    assert report['xlsx']['status'] == 'no_translatable_text'
    assert report['xlsx']['translated_segments'] == 0
    inventory = report['xlsx']['inventory']
    assert len(inventory) == 6
    assert all(row['status'] == 'skipped' and row['reason'] for row in inventory)
    assert {row['reason'] for row in inventory} == {
        'empty_or_whitespace', 'explicit_protected_identifier', 'non_text_cell', 'formula_or_cached_value'}
    assert report['source_coverage']['status'] == 'NOT_PERFORMED'
    assert report['source_coverage']['independent'] is False
    assert c.get('/translate/api/jobs/' + JOB_ID + '/xlsx').status_code == 404


@pytest.mark.parametrize('mode', ['unsafe', 'invalid_translation', 'translator_error'])
def test_rejected_xlsx_never_fabricates_inventory_or_download(svc, tmp_path, monkeypatch, mode):
    parts = {'../unsafe.xml': '<x/>'} if mode == 'unsafe' else None
    calls = []
    def translator(segments, progress):
        calls.append(len(segments))
        if mode == 'unsafe':
            pytest.fail('unsafe package must not reach translator')
        if mode == 'translator_error':
            raise RuntimeError('synthetic translator failure')
        translate(segments, progress)
        segments[0].result = ''
    c, job, report, src = run_workbook(svc, tmp_path, monkeypatch, parts, translator)
    assert calls == ([] if mode == 'unsafe' else [3])
    assert job['status'] == 'error'
    assert set(job['files']) == {'qa_report'}
    assert report['status'] == 'FAIL'
    assert report['visual_review'] == 'pending'
    assert report['failure_type'] == 'translation_error'
    assert report['error_class'] == ('RuntimeError' if mode == 'translator_error' else 'XlsxTranslationError')
    # translate_xlsx did not return: there is no trustworthy completed inventory.
    assert 'xlsx' not in report
    assert 'source_coverage' not in report
    assert not src.with_name('synthetic.ru.xlsx').exists()
    assert c.get('/translate/api/jobs/' + JOB_ID + '/xlsx').status_code == 404
