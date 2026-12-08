import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from validation import validate_language, validate_text, TranslationRejected
from docx_translate import Segment
from ledger import Ledger, PIPELINE_VERSION
from xlsx_translate import _pieces

@pytest.mark.parametrize('good',[
 '⟦1⟧Спасибо  ⟦/1⟧⟦2⟧вам⟦/2⟧',
 '⟦1⟧Спасибо⟦/1⟧⟦2⟧  вам ⟦/2⟧',
 '⟦1⟧ Спасибо\t⟦/1⟧⟦2⟧вам\n⟦/2⟧',
])
def test_whitespace_preserved_exactly(good):
    source='⟦1⟧Thank ⟦/1⟧⟦2⟧you⟦/2⟧'
    s=Segment(1,[],source,result_validator=lambda text:_pieces(source,text,2))
    llm._validate_result(s,good,'ru')
    assert ''.join(_pieces(source,good,2))==good.replace('⟦1⟧','').replace('⟦/1⟧','').replace('⟦2⟧','').replace('⟦/2⟧','')

@pytest.mark.parametrize('bad',[
 '⟦1⟧Спасибо⟦/1⟧ слово ⟦2⟧вам⟦/2⟧',
 ' ⟦1⟧Спасибо⟦/1⟧⟦2⟧вам⟦/2⟧',
 '⟦1⟧Спасибо⟦/1⟧⟦2⟧вам⟦/2⟧\n',
 '⟦1⟧Спасибо⟦/2⟧⟦2⟧вам⟦/1⟧',
 '⟦1⟧⟦2⟧Спасибо⟦/2⟧⟦/1⟧',
 '⟦1⟧Спасибо⟦/1⟧⟦1⟧вам⟦/1⟧',
 '⟦1⟧Спасибо⟦/1⟧⟦2⟧ ⟦/2⟧',
])
def test_writer_negative_markers(bad):
    source='⟦1⟧Thank ⟦/1⟧⟦2⟧you⟦/2⟧'
    s=Segment(1,[],source,result_validator=lambda text:_pieces(source,text,2))
    with pytest.raises(ValueError): llm._validate_result(s,bad,'ru')

def test_docx_whitespace_only_format_run_still_valid():
    source='⟦1⟧Thank⟦/1⟧⟦2⟧  ⟦/2⟧⟦3⟧you⟦/3⟧'
    validate_text(source,'⟦1⟧Спасибо⟦/1⟧⟦2⟧  ⟦/2⟧⟦3⟧вам⟦/3⟧')

@pytest.mark.parametrize('target',['ru','en','zh'])
def test_language_cache_revalidation(target,tmp_path,monkeypatch):
    source='Keep dry / 保持干燥'
    bad='Беречь от влаги / 保持干燥'
    good={'ru':'Беречь от влаги / Беречь от влаги','en':'Keep dry / Keep dry','zh':'保持干燥 / 保持干燥'}[target]
    s=Segment(1,[],source,result=bad)
    db=tmp_path/'ledger.db'
    ledger=Ledger(db,['hash',target,llm.BASE,llm.MODEL,llm.GLOSSARY,llm.SYSTEM,PIPELINE_VERSION])
    ledger.put_batch([s])
    calls=[]
    def chat(*args,**kw):
        calls.append(1)
        return json.dumps({'segments':[{'id':1,'text':good}]})
    monkeypatch.setattr(llm,'_chat',chat)
    llm.make_translator(target,ledger_path=db,source_hash='hash')([s],lambda *a:None)
    assert s.result==(bad if target=='zh' else good)
    assert len(calls)==(0 if target=='zh' else 1)


def test_single_quoted_source_name_is_exempt():
    validate_language("Supplier '合成发运'", "Поставщик '合成发运'", 'ru')


def test_new_quotes_cannot_hide_untranslated_prose():
    with pytest.raises(ValueError): validate_language('保持干燥', '"保持干燥"', 'ru')


def test_retry_diagnostic_never_copies_untrusted_exception(monkeypatch):
    secret='PRIVATE-SECRET\n' * 1000
    calls=[]
    def chat(messages,**kw):
        calls.append(messages)
        raise TranslationRejected(secret)
    monkeypatch.setattr(llm,'_chat',chat)
    with pytest.raises(ValueError) as exc:
        llm.make_translator('ru')([Segment(1,[],'source')],lambda *a:None)
    assert len(str(exc.value))<150
    assert 'PRIVATE-SECRET' not in str(calls)
    assert len(calls[1][0]['content'])-len(calls[0][0]['content'])<400
