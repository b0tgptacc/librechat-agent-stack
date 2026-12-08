import sys, io, time, json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
import app as service
import jwt
from docx import Document

@pytest.fixture
def svc(tmp_path,monkeypatch):
    monkeypatch.setattr(service,'JOBS_DIR',tmp_path)
    monkeypatch.setattr(service,'SECRET','fixture-secret-32-characters-long-123')
    monkeypatch.setattr(service,'jobs',{})
    return service

def client(svc,user='alice'):
    c=svc.app.test_client();c.set_cookie('refreshToken',jwt.encode({'id':user},svc.SECRET,algorithm='HS256'));return c

def test_upload_name_never_falls_back(svc,tmp_path,monkeypatch):
    monkeypatch.setattr(svc,'UPLOADS',tmp_path)
    folder=tmp_path/'alice';folder.mkdir();(folder/'id__other.docx').write_bytes(b'x')
    assert svc.find_upload('alice','wanted.docx') is None
    assert svc.find_upload('alice','oth.docx') is None
    assert svc.find_upload('alice','other.pdf') is None
    assert svc.find_upload('alice','other.docx').name=='id__other.docx'

def test_persistent_status_and_owned_resume(svc,tmp_path,monkeypatch):
    class NoThread:
        def __init__(self,*a,**kw):pass
        def start(self):pass
    monkeypatch.setattr(svc.threading,'Thread',NoThread)
    c=client(svc)
    d=Document();d.add_paragraph('hello');stream=io.BytesIO();d.save(stream);stream.seek(0)
    jobid=c.post('/translate/api/jobs',data={'file':(stream,'in.docx'),'target':'ru'}).json['id']
    assert (tmp_path/jobid/'job.json').exists()
    svc.jobs.clear()
    svc.active_jobs.clear()  # simulate loss of process-local state on restart
    assert c.get('/translate/api/jobs/'+jobid).status_code==200
    assert client(svc,'bob').post('/translate/api/jobs/'+jobid+'/resume').status_code==404
    assert c.post('/translate/api/jobs/'+jobid+'/resume').status_code==200
    assert svc.app.test_client().post('/translate/api/jobs/'+jobid+'/resume').status_code==401

def test_xlsx_branch_no_pdf_conversion(svc,tmp_path,monkeypatch):
    from test_xlsx_translation import fixture, translate
    monkeypatch.setattr(svc,'make_translator',lambda *a,**kw:translate)
    monkeypatch.setattr(svc,'to_pdf',lambda *a:pytest.fail('xlsx must not recalculate via LibreOffice'))
    work=tmp_path/'x';work.mkdir();src=work/'in.xlsx';fixture(src)
    svc.jobs['x']={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'target':'ru','name':'in.xlsx','source':src.name}
    svc.run_job('x',src,'ru')
    assert 'xlsx' in svc.jobs['x']['files']
    assert svc.jobs['x']['status']=='done_with_warnings'
    assert src.exists()
    report=json.loads((work/'translation-qa-report.json').read_text())
    assert report['visual_review']=='pending'
