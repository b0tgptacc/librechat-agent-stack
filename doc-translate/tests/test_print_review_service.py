import io,json,time
import pytest
from test_core_jobs import svc,client
from test_xlsx_translation import fixture,translate

@pytest.mark.parametrize('requested',[False,True])
def test_review_artifact_is_opt_in_and_owner_scoped(svc,tmp_path,monkeypatch,requested):
 jid='e'*32;work=tmp_path/jid;work.mkdir();src=work/'simple.xlsx';fixture(src);original=src.read_bytes()
 monkeypatch.setattr(svc,'make_translator',lambda *a,**kw:translate)
 svc.jobs[jid]={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'name':src.name,'source':src.name,'target':'ru','print_review':requested}
 svc.run_job(jid,src,'ru');job=svc.jobs[jid]
 assert job['status']=='done_with_warnings',job
 assert src.read_bytes()==original
 report=json.loads((work/job['files']['qa_report']).read_text())
 assert ('review_pdf' in job['files']) is requested
 if requested:
  assert report['print_review']['status']=='GENERATED_REQUIRES_REVIEW'
  assert report['print_review']['canonical_print_fit_verified'] is False
  assert client(svc).get('/translate/api/jobs/'+jid+'/review_pdf').status_code==200
  assert client(svc,'bob').get('/translate/api/jobs/'+jid+'/review_pdf').status_code==404
  assert any('скрытые' in n for n in job['notes'])
 else:
  assert report.get('print_review',{}).get('status') in (None,'NOT_REQUESTED')

def test_optional_review_failure_keeps_canonical_and_safe_diagnostic(svc,tmp_path,monkeypatch):
 import xlsx_review_pdf
 def fail(*a,**kw):raise RuntimeError('SECRET_SENTINEL')
 monkeypatch.setattr(xlsx_review_pdf,'generate_xlsx_review_pdf',fail)
 monkeypatch.setattr(svc,'make_translator',lambda *a,**kw:translate)
 jid='f'*32;work=tmp_path/jid;work.mkdir();src=work/'simple.xlsx';fixture(src)
 svc.jobs[jid]={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'name':src.name,'source':src.name,'target':'ru','print_review':True}
 svc.run_job(jid,src,'ru');job=svc.jobs[jid]
 assert job['status']=='done_with_warnings',job
 assert 'xlsx' in job['files'] and 'review_pdf' not in job['files']
 report=json.loads((work/job['files']['qa_report']).read_text())
 assert report['print_review']['status']=='UNAVAILABLE'
 assert 'SECRET_SENTINEL' not in json.dumps(report) and 'SECRET_SENTINEL' not in json.dumps(job)

def test_create_job_passes_explicit_optin(svc,tmp_path,monkeypatch):
 calls=[]
 monkeypatch.setattr(svc,'start_job',lambda *args,**kwargs:calls.append(kwargs) or 'test')
 c=client(svc)
 assert c.post('/translate/api/jobs',data={'file':(io.BytesIO(b'test'),'a.xlsx'),'target':'ru','print_review':'true'}).status_code==200
 assert calls[-1]['print_review'] is True
 assert c.post('/translate/api/jobs',data={'file':(io.BytesIO(b'test'),'a.xlsx'),'target':'ru','print_review':'not_bool'}).status_code==400
 assert c.post('/translate/api/jobs',data={'file':(io.BytesIO(b'test'),'a.pdf'),'target':'ru','print_review':'true'}).status_code==400
