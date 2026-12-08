import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from docx_translate import Segment
import llm
import pytest

def test_persistent_resume_and_scope(tmp_path,monkeypatch):
    import json
    calls=[]
    def chat(messages,**kw):
        data=json.loads(messages[-1]['content']); calls.append(data)
        for s in data['segments']: s['text']=s['text'].upper()
        return json.dumps(data)
    monkeypatch.setattr(llm,'_chat',chat)
    assert 'ledger_path' in __import__('inspect').signature(llm.make_translator).parameters
    def run(source_hash='hash',coordinate='part/p1',source='hello'):
        s=Segment(1,[],source); s.coordinate=coordinate
        llm.make_translator('ru',ledger_path=tmp_path/'ledger.db',source_hash=source_hash)([s],lambda *a:None)
        assert s.result==source.upper()
    run(); run(); assert len(calls)==1
    run(coordinate='part/p2'); run(source_hash='other'); run(source='changed')
    assert len(calls)==4

def test_verified_chunk_survives_later_failure(tmp_path,monkeypatch):
    import json
    assert 'ledger_path' in __import__('inspect').signature(llm.make_translator).parameters
    monkeypatch.setattr(llm,'BATCH_ITEMS',1); monkeypatch.setattr(llm,'PARALLEL',1)
    calls=[]
    def chat(messages,**kw):
        data=json.loads(messages[-1]['content']); calls.append(data['segments'][0]['id'])
        if calls[-1]==2: return '{}'
        return json.dumps(data)
    monkeypatch.setattr(llm,'_chat',chat)
    for _ in range(2):
        with pytest.raises(ValueError):
            llm.make_translator('ru',ledger_path=tmp_path/'ledger.db',source_hash='x')([Segment(1,[],'hello'),Segment(2,[],'world')],lambda *a:None)
    assert calls.count(1)==1
