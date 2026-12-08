import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from docx_translate import Segment
from validation import validate_language

@pytest.mark.parametrize('source',[
    'Hello world / 你好世界', 'This is a test / 这是测试',
    'Please keep the cartons dry / 请保持纸箱干燥',
])
def test_recognizable_english_beyond_captured_fixtures(source):
    with pytest.raises(ValueError,match='untranslated_english'):
        validate_language(source,source.split(' / ')[0]+' / Перевод','ru')

@pytest.mark.parametrize('source',['这是测试','请保持干燥','未翻译的文本'])
@pytest.mark.parametrize('target',['ru','en'])
def test_ordinary_han_beyond_captured_labels(source,target):
    with pytest.raises(ValueError,match='untranslated_han'):
        validate_language(source,source,target)


def test_mixed_language_correction_is_retried_then_cached(tmp_path,monkeypatch):
    source='Keep dry / 保持干燥'
    corrected='Беречь от влаги / Беречь от влаги'
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        text='Keep dry / Беречь от влаги' if len(calls)==1 else corrected
        return json.dumps({'segments':[{'id':1,'text':text}]})
    monkeypatch.setattr(llm,'_chat',chat)
    translator=llm.make_translator('ru',ledger_path=tmp_path/'cache.db',source_hash='hash')
    for _ in range(2):
        s=Segment(1,[],source)
        translator([s],lambda *a:None)
        assert s.result==corrected
    assert len(calls)==2
    assert 'untranslated_english' in calls[1][0]['content']
