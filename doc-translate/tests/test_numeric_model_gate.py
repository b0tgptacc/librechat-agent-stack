import json
import pytest
import llm
from docx_translate import Segment
from ledger import Ledger, PIPELINE_VERSION

@pytest.mark.parametrize('source,target',[
 ('Ship 12 units; SKU-00123; 2026-11-12','Отгрузить 13 единиц; SKU-00123; 12 ноября 2026 г.'),
 ('Ship 12 units; SKU-00123; 2026-11-12','Отгрузить 12 единиц; SKU-00124; 12 ноября 2026 г.'),
 ('Ship 12 units; SKU-00123; 2026-11-12','Отгрузить 12 единиц; SKU-00123; 13 ноября 2026 г.'),
 ('1Synthetic footnote: freight excludes insurance.','Синтетическая сноска: фрахт не включает страхование.'),
])
def test_corrupt_numbers_never_eligible_for_cache(source,target):
 with pytest.raises(ValueError): llm._validate_result(Segment(1,[],source),target,'ru')

def test_numeric_repair_happens_before_cache(tmp_path,monkeypatch):
 s=Segment(1,[],'Ship 12 units; SKU-00123; 2026-11-12')
 bad='Отгрузить 13 единиц; SKU-00123; 12 ноября 2026 г.'
 good='Отгрузить 12 единиц; SKU-00123; 12 ноября 2026 г.'
 ledger=Ledger(tmp_path/'segments.db',['synthetic','ru',llm.BASE,llm.MODEL,llm.GLOSSARY,llm.SYSTEM,PIPELINE_VERSION])
 calls=[]
 def chat(messages,**kwargs):
  calls.append(messages)
  return json.dumps({'segments':[{'id':1,'text':bad if len(calls)==1 else good}]})
 monkeypatch.setattr(llm,'_chat',chat)
 llm.make_translator('ru',ledger_path=tmp_path/'segments.db',source_hash='synthetic')([s],lambda *a:None)
 assert len(calls)==2
 assert 'numeric_contract' in calls[1][0]['content']
 assert s.result==good and ledger.get(s)==good

def test_bad_numeric_cached_record_is_evicted(tmp_path,monkeypatch):
 s=Segment(1,[],'Ship 12 units',result='Отгрузить 13 единиц')
 ledger=Ledger(tmp_path/'segments.db',['synthetic','ru',llm.BASE,llm.MODEL,llm.GLOSSARY,llm.SYSTEM,PIPELINE_VERSION]);ledger.put_batch([s])
 calls=[]
 def chat(*a,**kw):
  calls.append(1)
  return json.dumps({'segments':[{'id':1,'text':'Отгрузить 13 единиц'}]})
 monkeypatch.setattr(llm,'_chat',chat)
 with pytest.raises(ValueError):llm.make_translator('ru',ledger_path=tmp_path/'segments.db',source_hash='synthetic')([s],lambda *a:None)
 assert len(calls)==3 and s.result is None and ledger.get(s) is None
