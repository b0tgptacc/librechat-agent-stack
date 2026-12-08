import json
from pathlib import Path
import pytest
from test_core_jobs import svc, client
from test_core_acceptance import InlineThread
from docx import Document


def run_doc(svc,tmp_path,monkeypatch,invalid=False):
    import time
    import pymupdf
    work=tmp_path/'j';work.mkdir();src=work/'in.docx'
    d=Document();d.add_paragraph('hello world');d.save(src)
    def tr(*a,**kw):
        def translate(segments,progress):
            for s in segments:s.result='HELLO WORLD'
        return translate
    monkeypatch.setattr(svc,'make_translator',tr)
    monkeypatch.setattr(svc,'translate_docx_images',lambda *a:[])
    def pdf(src,work):
        p=work/'out.pdf'
        with pymupdf.open() as d:
            page=d.new_page();page.insert_text((50,100),'WRONG' if invalid else 'HELLO WORLD');d.save(p)
        return p
    monkeypatch.setattr(svc,'to_pdf',pdf)
    svc.jobs['j']={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'target':'ru','name':'in.docx','source':src.name}
    svc.run_job('j',src,'ru')
    return work,svc.jobs['j']


def test_structurally_valid_artifacts_clean_manual_review(svc,tmp_path,monkeypatch):
    work,job=run_doc(svc,tmp_path,monkeypatch)
    report=json.loads((work/job['files']['qa_report']).read_text())
    assert report['status']=='REVIEW_REQUIRED'
    assert job['status']=='done_with_warnings'
    assert not job['files']['docx'].endswith('.uncertain.docx')
    assert not Document(work/job['files']['docx']).sections[0].header.paragraphs[0].text
    assert report['semantic_review']=='not_performed'


def test_failed_artifact_is_error_diagnostic_only(svc,tmp_path,monkeypatch):
    work,job=run_doc(svc,tmp_path,monkeypatch,True)
    assert job['status']=='error'
    assert json.loads((work/job['files']['qa_report']).read_text())['status']=='FAIL'
    assert job['files']['docx'].endswith('.uncertain.docx')
    assert job['files']['pdf'].endswith('.uncertain.pdf')


def test_ambiguous_upload_name_rejected(svc,tmp_path,monkeypatch):
    monkeypatch.setattr(svc,'UPLOADS',tmp_path)
    folder=tmp_path/'alice';folder.mkdir()
    (folder/'id1__file.docx').write_bytes(b'a');(folder/'id2__file.docx').write_bytes(b'b')
    assert svc.find_upload('alice','file.docx') is None


def test_real_xlsx_provenance_notes_do_not_fail_delivery(svc,tmp_path,monkeypatch):
    from test_xlsx_translation import fixture, translate
    import time
    work=tmp_path/'xlsx';work.mkdir();src=work/'in.xlsx';fixture(src)
    monkeypatch.setattr(svc,'make_translator',lambda *a,**kw:translate)
    monkeypatch.setattr(svc,'to_pdf',lambda *a:pytest.fail('no XLSX conversion'))
    svc.jobs['xlsx']={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'target':'ru','name':src.name,'source':src.name}
    svc.run_job('xlsx',src,'ru')
    job=svc.jobs['xlsx']
    assert job['status']=='done_with_warnings'
    assert job['files']['xlsx']=='in.ru.xlsx'
    report=json.loads((work/job['files']['qa_report']).read_text())
    assert report['status']=='REVIEW_REQUIRED'
    assert all(u['coordinate'] for u in report['units'])
    assert all(not u.get('failure_diagnostics') for u in report['units'])


def test_oversize_unit_rejected_before_request(monkeypatch):
    import llm
    from docx_translate import Segment
    monkeypatch.setattr(llm,'BATCH_CHARS',10)
    monkeypatch.setattr(llm,'_chat',lambda *a,**kw:pytest.fail('oversize request'))
    with pytest.raises(ValueError,match='limit'):
        llm.make_translator('ru')([Segment(1,[],'x'*11)],lambda *a:None)
