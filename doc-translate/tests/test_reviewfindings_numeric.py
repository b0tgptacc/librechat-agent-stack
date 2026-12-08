"""NUM-01 / ID-01: deterministic regressions, real translator and ledger."""
import json
import pytest
import llm
from docx_translate import Segment
from ledger import Ledger, PIPELINE_VERSION
from numeric_qa import compare_numeric
from validation import TranslationRejected

CASES = [
    ('Amount -.5 USD', 'Сумма .5 USD', 'Сумма -.5 USD'),
    ('Amount −.5 USD', 'Сумма .5 USD', 'Сумма −.5 USD'),
    ('Rate -.5%', 'Ставка .5%', 'Ставка -.5%'),
    ('Amount -,5 USD', 'Сумма ,5 USD', 'Сумма -,5 USD'),
    ('Amount −,5 USD', 'Сумма ,5 USD', 'Сумма −,5 USD'),
    ('Rate -,5%', 'Ставка ,5%', 'Ставка -,5%'),
    ('SKU ABC', 'Артикул DEF', 'Артикул ABC'),
    ('SKU AB-CD', 'Артикул EF-GH', 'Артикул AB-CD'),
]

@pytest.mark.parametrize('source,bad,good', CASES)
def test_direct_and_real_validator(source, bad, good):
    assert compare_numeric(source, bad)['status'] == 'FAIL'
    with pytest.raises(TranslationRejected, match='numeric_contract'):
        llm._validate_result(Segment(1, [], source), bad, 'ru')
    assert compare_numeric(source, good)['status'] == 'PASS'
    llm._validate_result(Segment(1, [], source), good, 'ru')

@pytest.mark.parametrize('source,bad,good', CASES)
@pytest.mark.parametrize('poisoned', [False, True])
def test_fresh_and_poisoned_cache_reject_exhaust_evict(tmp_path, monkeypatch, source, bad, good, poisoned):
    db = tmp_path / 'segments.db'
    ledger = Ledger(db, ['synthetic', 'ru', llm.BASE, llm.MODEL,
                         llm.GLOSSARY, llm.SYSTEM, PIPELINE_VERSION])
    segment = Segment(1, [], source, result=bad if poisoned else None)
    if poisoned:
        ledger.put_batch([segment])
    calls = []
    def chat(messages, **kwargs):
        calls.append(messages)
        return json.dumps({'segments': [{'id': 1, 'text': bad}]})
    monkeypatch.setattr(llm, '_chat', chat)
    translate = llm.make_translator('ru', ledger_path=db, source_hash='synthetic')
    with pytest.raises(ValueError, match='3 attempts: numeric_contract'):
        translate([segment], lambda *a: None)
    assert len(calls) == 3
    assert all('numeric_contract' in m[0]['content'] for m in calls[1:])
    assert segment.result is None
    assert ledger.get(segment) is None
    # Good fresh output persists and can subsequently be reused without a call.
    monkeypatch.setattr(llm, '_chat', lambda *a, **k: json.dumps({'segments': [{'id': 1, 'text': good}]}))
    translate([segment], lambda *a: None)
    assert segment.result == good and ledger.get(segment) == good
    def no_chat(*a, **k):
        pytest.fail('valid cache must be reused')
    monkeypatch.setattr(llm, '_chat', no_chat)
    segment.result = None
    translate([segment], lambda *a: None)
    assert segment.result == good

@pytest.mark.parametrize('source,target,status', [
    ('SKU ABC', 'Артикул abc', 'FAIL'),
    ('SKU abc', 'Артикул def', 'FAIL'),
    ('SKU ABC SKU ABC', 'Артикул ABC', 'FAIL'),
    ('SKU ABC', 'Артикул ABC Артикул ABC', 'FAIL'),
    ('SKU: AB-CD', 'Артикул: AB-CD', 'PASS'),
    ('HS code ABC', 'Код ABC', 'PASS'),
    ('product code ABC', 'Код ABC', 'PASS'),
    ('HS code ABC', 'Код DEF', 'FAIL'),
    ('product code ABC', 'Код DEF', 'FAIL'),
    ('HS code', 'Код ТН ВЭД', 'PASS'),
    ('product code', 'Код товара', 'PASS'),
    ('PRODUCT DESCRIPTION', 'ОПИСАНИЕ ТОВАРА', 'PASS'),
    ('Please check the labels', 'Проверьте метки', 'PASS'),
    ('Amount +.5 USD', 'Сумма .5 USD', 'FAIL'),
    ('Rate −.5%', 'Ставка −.5%', 'PASS'),
])
def test_exactness_and_non_identifier_controls(source, target, status):
    assert compare_numeric(source, target)['status'] == status
