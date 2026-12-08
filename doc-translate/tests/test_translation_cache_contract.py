import json
import sqlite3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from docx_translate import Segment
from ledger import Ledger, PIPELINE_VERSION
from xlsx_translate import _pieces, translate_xlsx


def test_invalid_cache_is_revalidated_and_evicted_on_failure(tmp_path, monkeypatch):
    source='⟦1⟧Thank ⟦/1⟧⟦2⟧you⟦/2⟧'
    bad='⟦1⟧Спасибо⟦/1⟧ ⟦2⟧вам⟦/2⟧'
    s=Segment(1,[],source,result=bad)
    db=tmp_path/'cache.db'
    ledger=Ledger(db,['hash','ru',llm.BASE,llm.MODEL,llm.GLOSSARY,llm.SYSTEM,PIPELINE_VERSION])
    ledger.put_batch([s])  # simulate an older, structurally accepted record
    checked=[]
    def validate(text):
        checked.append(text)
        _pieces(source,text,2)
    s.result_validator=validate
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        return json.dumps({'segments':[{'id':1,'text':bad}]})
    monkeypatch.setattr(llm,'_chat',chat)
    with pytest.raises(ValueError,match='3 attempts'):
        llm.make_translator('ru',ledger_path=db,source_hash='hash')([s],lambda *a:None)
    assert checked==[bad]*4
    assert len(calls)==3
    assert s.result is None
    assert ledger.get(s) is None


def test_real_xlsx_installs_writer_validation(tmp_path,monkeypatch):
    fixture=Path(__file__).parent/'fixtures/captured-rich-control.xlsx'
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        data=json.loads(messages[-1]['content'])
        for s in data['segments']:
            if 'Thank' in s['text']:
                s['text']='⟦1⟧Спасибо⟦/1⟧ ⟦2⟧вам⟦/2⟧' if len(calls)==1 else '⟦1⟧Спасибо ⟦/1⟧⟦2⟧вам⟦/2⟧'
            elif 'Good' in s['text']:
                s['text']='⟦1⟧Доброе ⟦/1⟧⟦2⟧утро⟦/2⟧'
            else: s['text']='Привет, мир'
        return json.dumps(data)
    monkeypatch.setattr(llm,'_chat',chat)
    dst=tmp_path/'out.xlsx'
    segments=translate_xlsx(str(fixture),str(dst),llm.make_translator('ru'))
    assert len(calls)==2
    assert all(s.result_validator for s in segments)
    assert dst.is_file()
