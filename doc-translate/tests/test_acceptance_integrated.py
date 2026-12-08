"""Deterministic integration controls; no model responses claimed."""
import json
import shutil
import time
from pathlib import Path
from zipfile import ZipFile
import pytest
from test_core_jobs import svc, client

TRANSLATIONS={
 'Keep dry / 保持干燥; SKU-00123; FOB; 2026-11-12':'Хранить в сухом месте / Хранить в сухом месте; SKU-00123; FOB; 12 ноября 2026 г.',
 'Hidden inspection / 隐藏检验':'Скрытая проверка / Скрытая проверка',
 'Synthetic audit / 合成审核':'Синтетический аудит / Синтетический аудит',
 '⟦1⟧SYNTHETIC ⟦/1⟧⟦2⟧shipment / 合成发运⟦/2⟧':'⟦1⟧СИНТЕТИЧЕСКАЯ ⟦/1⟧⟦2⟧отгрузка / Синтетическая отгрузка⟦/2⟧',
}

def test_real_xlsx_job_localized_date_and_complete_bilingual_target(svc,tmp_path,monkeypatch):
 jobid='c'*32;work=tmp_path/jobid;work.mkdir();src=work/'logistics.xlsx'
 shutil.copy2(Path(__file__).parent/'fixtures/resumed_logistics.xlsx',src)
 original=src.read_bytes()
 def translator(segments,progress):
  for s in segments:
   assert s.source in TRANSLATIONS
   s.result=TRANSLATIONS[s.source]
  progress(len(segments),len(segments))
 monkeypatch.setattr(svc,'make_translator',lambda *a,**kw:translator)
 svc.jobs[jobid]={'user':'alice','created':time.time(),'status':'queued','stage':'','done':0,'total':0,'notes':[],'files':{},'target':'ru','name':src.name,'source':src.name}
 svc.active_jobs.add(jobid);svc.run_job(jobid,src,'ru')
 job=svc.jobs[jobid]
 assert job['status']=='done_with_warnings',job
 assert jobid not in svc.active_jobs
 report=json.loads((work/job['files']['qa_report']).read_text())
 assert report['status']=='REVIEW_REQUIRED',report
 assert report['missing_dates']==[] and report['missing_numbers']==[]
 assert report['semantic_review']=='not_performed'
 assert len(report['xlsx']['inventory'])==8
 assert report['xlsx']['translated_segments']==4
 assert src.read_bytes()==original
 out=work/job['files']['xlsx']
 with ZipFile(src) as a,ZipFile(out) as b:
  assert a.namelist()==b.namelist()
  allowed={'xl/sharedStrings.xml','xl/worksheets/sheet1.xml','xl/worksheets/sheet2.xml'}
  for n in a.namelist():
   if n not in allowed:assert a.read(n)==b.read(n)
  assert b'<f>SUM(B2:D2)</f>' in b.read('xl/worksheets/sheet1.xml')
 assert client(svc).get('/translate/api/jobs/'+jobid+'/xlsx').status_code==200
 assert client(svc,'bob').get('/translate/api/jobs/'+jobid+'/xlsx').status_code==404

@pytest.mark.parametrize('bad', ['13 паллет', 'SKU-123', '13 ноября 2026 г.'])
def test_qa_still_rejects_material_numeric_changes(svc,tmp_path,bad):
 src='12 паллет; SKU-00123; 2026-11-12'
 target='12 паллет; SKU-00123; 12 ноября 2026 г.'
 if 'паллет' in bad:target=target.replace('12 паллет',bad)
 elif bad.startswith('SKU'):target=target.replace('SKU-00123',bad)
 else:target=target.replace('12 ноября 2026 г.',bad)
 artifact=tmp_path/'exists.txt';artifact.write_text('ok')
 assert svc._qa_report(src,target,{'result':artifact})['status']=='FAIL'
