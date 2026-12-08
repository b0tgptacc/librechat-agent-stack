import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from docx_translate import Segment

ROWS=json.loads((Path(__file__).parent/'fixtures/captured-xlsx-targets.json').read_text())

@pytest.mark.parametrize('row',ROWS,ids=lambda row:'captured-'+str(row['id']))
@pytest.mark.parametrize('target',['ru','en'])
def test_captured_ordinary_han_rejected_before_cache(tmp_path,monkeypatch,row,target):
    import sqlite3
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        return json.dumps({'segments':[{'id':row['id'],'text':row['target']}]})
    monkeypatch.setattr(llm,'_chat',chat)
    s=Segment(row['id'],[],row['source'])
    db=tmp_path/'ledger.db'
    with pytest.raises(ValueError,match='untranslated_han'):
        llm.make_translator(target,ledger_path=db,source_hash='hash')([s],lambda *a:None)
    assert len(calls)==3
    assert s.result is None
    assert 'BOTH languages' in calls[1][0]['content']
    with sqlite3.connect(db) as conn: assert not conn.execute('select * from verified').fetchall()

@pytest.mark.parametrize('source,result',[
 ('Keep dry / 保持干燥','Keep dry / Беречь от влаги'),
 ('The supplier shall deliver the goods / 供应商须交付货物','The supplier shall deliver the goods / Поставщик обязуется поставить товар'),
 ('Hidden inspection / 隐藏检验','Hidden inspection / Скрытая проверка'),
])
def test_retained_english_prose_retries(monkeypatch,source,result):
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        return json.dumps({'segments':[{'id':1,'text':result}]})
    monkeypatch.setattr(llm,'_chat',chat)
    with pytest.raises(ValueError,match='untranslated_english'):
        llm.make_translator('ru')([Segment(1,[],source)],lambda *a:None)
    assert len(calls)==3

@pytest.mark.parametrize('target,source,result',[
 ('zh','Keep dry / 保持干燥','保持干燥 / 保持干燥'),
 ('en','保持干燥 / Keep dry','Keep dry / Keep dry'),
 ('ru','Keep dry / 保持干燥','Беречь от влаги / Беречь от влаги'),
 ('ru','FOB Shanghai SKU-00123 HS 123456','FOB Shanghai SKU-00123 HS 123456'),
 ('ru','Supplier 王明 in 上海','Поставщик 王明 в 上海'),
 ('en','供应商 "合成发运"','Supplier "合成发运"'),
 ('ru','"Keep Dry" LLC / 上海','"Keep Dry" ООО / 上海'),
])
def test_target_and_protected_name_exceptions(monkeypatch,target,source,result):
    monkeypatch.setattr(llm,'_chat',lambda *a,**k:json.dumps({'segments':[{'id':1,'text':result}]}))
    s=Segment(1,[],source)
    llm.make_translator(target)([s],lambda *a:None)
    assert s.result==result
