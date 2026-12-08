import asyncio
import io
import json
from pathlib import Path

import pytest
from test_core_jobs import svc, client
from test_xlsx_translation import fixture, translate


@pytest.mark.parametrize('value', [None, 'false', 'true'])
def test_optin_persisted_and_retained_on_resume(svc, tmp_path, monkeypatch, value):
    class NoThread:
        def __init__(self, *a, **kw): pass
        def start(self): pass
    monkeypatch.setattr(svc.threading, 'Thread', NoThread)
    data = {'file': (io.BytesIO(b'fixture'), 'book.xlsx'), 'target': 'ru'}
    if value is not None:
        data['print_review'] = value
    c = client(svc)
    jid = c.post('/translate/api/jobs', data=data).json['id']
    assert json.loads((tmp_path/jid/'job.json').read_text())['print_review'] is (value == 'true')
    svc.jobs.clear()
    svc.active_jobs.clear()
    assert c.post('/translate/api/jobs/'+jid+'/resume').status_code == 200
    assert svc.jobs[jid]['print_review'] is (value == 'true')
    svc.active_jobs.clear()


@pytest.mark.parametrize('value', ['true', 1, None, [], {}])
def test_internal_rejects_non_boolean(svc, monkeypatch, value):
    monkeypatch.setattr(svc, 'INTERNAL_KEY', 'fixture-key')
    monkeypatch.setattr(svc, 'find_upload', lambda *a: pytest.fail('must validate first'))
    r = svc.app.test_client().post('/internal/jobs', headers={'X-Internal-Key': 'fixture-key'},
        json={'user': 'a'*24, 'filename': 'book.xlsx', 'print_review': value})
    assert r.status_code == 400


@pytest.mark.parametrize('suffix,value,status', [('.xlsx', True, 200), ('.xlsx', False, 200), ('.pdf', True, 400), ('.pdf', False, 200)])
def test_internal_forwards_explicit_bool(svc, tmp_path, monkeypatch, suffix, value, status):
    monkeypatch.setattr(svc, 'INTERNAL_KEY', 'fixture-key')
    src = tmp_path/('book'+suffix); src.write_bytes(b'fixture')
    monkeypatch.setattr(svc, 'find_upload', lambda *a: src)
    calls=[]
    monkeypatch.setattr(svc, 'start_job', lambda *a, **kw: calls.append(kw) or 'job')
    r=svc.app.test_client().post('/internal/jobs', headers={'X-Internal-Key':'fixture-key'},
        json={'user':'a'*24, 'filename':src.name, 'print_review':value})
    assert r.status_code == status
    if status == 200: assert calls[-1]['print_review'] is value
    else: assert not calls


def test_partial_review_removed_and_canonical_kept(svc, tmp_path, monkeypatch):
    import time
    import xlsx_review_pdf
    def fail(src, dst):
        Path(dst).write_bytes(b'partial SECRET_SENTINEL')
        raise RuntimeError('SECRET_SENTINEL')
    monkeypatch.setattr(xlsx_review_pdf, 'generate_xlsx_review_pdf', fail)
    monkeypatch.setattr(svc, 'make_translator', lambda *a, **kw: translate)
    jid='b'*32; work=tmp_path/jid; work.mkdir(); src=work/'book.xlsx'; fixture(src)
    svc.jobs[jid]={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'name':src.name,'source':src.name,'target':'ru','print_review':True}
    svc.run_job(jid,src,'ru')
    job=svc.jobs[jid]
    assert job['status']=='done_with_warnings' and 'xlsx' in job['files']
    assert 'review_pdf' not in job['files']
    assert not list(work.glob('*.printable-cell-review.pdf'))
    report=json.loads((work/job['files']['qa_report']).read_text())
    assert report['print_review']['error_class']=='RuntimeError'
    assert report['print_review']['canonical_print_fit_verified'] is False
    assert 'SECRET_SENTINEL' not in json.dumps(report)+json.dumps(job)


@pytest.mark.parametrize('value', [False, True, 'true', 1, None])
def test_mcp_explicit_bool_only(monkeypatch, value):
    import mcp_server as m
    calls=[]
    class Response:
        status_code=200
        def json(self): return {'id':'fixture','name':'book.xlsx'}
    class Web:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, path, json): calls.append(json); return Response()
    monkeypatch.setattr(m, '_caller', lambda ctx:'a'*24)
    monkeypatch.setattr(m, 'WAIT', 0)
    monkeypatch.setattr(m.httpx, 'AsyncClient', Web)
    if type(value) is bool:
        asyncio.run(m.translate_document('book.xlsx','ru',None,printable_review=value))
        assert calls[-1].get('print_review',False) is value
    else:
        with pytest.raises(ValueError):
            asyncio.run(m.translate_document('book.xlsx','ru',None,printable_review=value))
        assert not calls


@pytest.mark.parametrize('value', ['true', 1])
def test_mcp_schema_does_not_coerce_optin(value):
    import mcp_server as m
    from pydantic import ValidationError
    tool=m.mcp._tool_manager.get_tool('translate_document')
    with pytest.raises(ValidationError):
        tool.fn_metadata.arg_model.model_validate({'filename':'book.xlsx', 'target_language':'ru', 'printable_review':value})


def test_ui_checkbox_defaults_hidden_unchecked_and_warning():
    page=Path(__file__).parents[1].joinpath('page.html').read_text()
    from html.parser import HTMLParser
    class Elements(HTMLParser):
        def __init__(self): super().__init__(); self.ids={}
        def handle_starttag(self, tag, attrs):
            attrs=dict(attrs)
            if 'id' in attrs: self.ids[attrs['id']]=attrs
    elements=Elements(); elements.feed(page)
    checkbox=elements.ids.get('print-review')
    assert checkbox is not None and checkbox.get('type')=='checkbox'
    assert 'checked' not in checkbox
    assert 'hidden' in elements.ids['print-review-option']
    assert 'print-review-warning' in elements.ids
    assert 'скрытые' in page and 'не исходная вёрстка' in page
    assert 'fd.append("print_review"' in page
