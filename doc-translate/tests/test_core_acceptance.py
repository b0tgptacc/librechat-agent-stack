"""Offline acceptance of durable error/resume and settings-scoped checkpoints."""
import hashlib
import io
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from docx import Document
from docx_translate import Segment
from test_core_jobs import svc, client

class InlineThread:
    def __init__(self, target, args, **kw): self.target, self.args = target, args
    def start(self): pass

original_thread = __import__('threading').Thread


def test_serial_error_restart_resume_retains_verified_work(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(svc.threading, 'Thread', InlineThread)
    monkeypatch.setattr(llm, 'PARALLEL', 1)
    monkeypatch.setattr(llm, 'BATCH_ITEMS', 1)
    calls = []
    broken = [True]
    def chat(messages, **kw):
        data = json.loads(messages[-1]['content'])
        calls.append(data['segments'][0]['id'])
        if broken[0] and calls[-1] == 2: return '{}'
        for s in data['segments']: s['text'] = s['text'].upper()
        return json.dumps(data)
    monkeypatch.setattr(llm, '_chat', chat)
    monkeypatch.setattr(svc, 'translate_docx_images', lambda *a: [])
    def pdf(src, work):
        import pymupdf
        p = work/'translated.pdf'
        with pymupdf.open() as doc:
            page = doc.new_page(); page.insert_text((40,80),'HELLO WORLD\nSECOND PARAGRAPH')
            doc.save(p)
        return p
    monkeypatch.setattr(svc, 'to_pdf', pdf)
    doc = Document(); doc.add_paragraph('hello world'); doc.add_paragraph('second paragraph')
    stream = io.BytesIO(); doc.save(stream); stream.seek(0)
    c = client(svc)
    # Uppercase-English mock tests resume mechanics, not Russian translation.
    jid = c.post('/translate/api/jobs', data={'file':(stream,'source.docx'),'target':'en'}).json['id']
    work = tmp_path/jid
    monkeypatch.setattr(svc.threading, 'Thread', original_thread)
    svc.run_job(jid, work/'source.docx', 'en')
    before = (work/'source.docx').read_bytes()
    persisted = json.loads((work/'job.json').read_text())
    assert persisted['status'] == 'error'
    assert persisted['files']['docx'].endswith('.uncertain.docx')
    assert 'НЕПОЛНЫЙ' in Document(work/persisted['files']['docx']).sections[0].header.paragraphs[0].text
    assert json.loads((work/persisted['files']['qa_report']).read_text())['status'] == 'FAIL'
    assert c.get(f'/translate/api/jobs/{jid}/qa_report').status_code == 200
    assert client(svc,'bob').get(f'/translate/api/jobs/{jid}/docx').status_code == 404
    svc.jobs.clear(); svc.active_jobs.clear()
    broken[0] = False
    monkeypatch.setattr(svc.threading, 'Thread', InlineThread)
    assert c.post(f'/translate/api/jobs/{jid}/resume').status_code == 200
    monkeypatch.setattr(svc.threading, 'Thread', original_thread)
    svc.run_job(jid, work/'source.docx', 'en')
    assert svc.jobs[jid]['status'] == 'done_with_warnings'
    assert calls.count(1) == 1  # verified first batch survives process-state loss
    assert calls.count(2) == 4  # three bounded failures, then one resumed call
    assert (work/'source.docx').read_bytes() == before
    assert json.loads((work/'job.json').read_text())['status'] == 'done_with_warnings'
    svc.jobs.clear(); svc.active_jobs.clear()
    (work/'source.docx').write_bytes(b'changed')
    assert c.post(f'/translate/api/jobs/{jid}/resume').status_code == 409
    (work/'source.docx').unlink()
    assert c.post(f'/translate/api/jobs/{jid}/resume').status_code == 409
    assert len(calls) == 5


@pytest.mark.parametrize('setting', ['MODEL','SYSTEM','GLOSSARY','BASE'])
def test_checkpoint_invalidated_by_model_prompt_and_endpoint(tmp_path, monkeypatch, setting):
    calls=[]
    def chat(messages, **kw):
        calls.append(1)
        return json.dumps({'segments':[{'id':1,'text':'TRANSLATED'}]})
    monkeypatch.setattr(llm, '_chat', chat)
    def run(target='ru'):
        llm.make_translator(target, ledger_path=tmp_path/'ledger.sqlite3',source_hash='source')([Segment(1,[],'original')],lambda *a:None)
    run(); run(); assert len(calls)==1
    if setting=='GLOSSARY': monkeypatch.setattr(llm, setting, dict(llm.GLOSSARY,ru='new glossary'))
    else: monkeypatch.setattr(llm, setting, getattr(llm,setting)+' changed')
    run(); assert len(calls)==2
    run('en'); assert len(calls)==3


def test_empty_source_units_fail_closed():
    with pytest.raises(ValueError, match='empty'):
        llm.make_translator('ru')([], lambda *a:None)
