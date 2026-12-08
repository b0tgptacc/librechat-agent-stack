"""ID-03: bounded strong-label hyphens, actual fresh/cache validation."""
import json
import pytest
import llm
from docx_translate import Segment
from ledger import Ledger, PIPELINE_VERSION
from numeric_qa import compare_numeric
from validation import TranslationRejected

CASES = [(f'{label}{gap}{value}', f'Идентификатор {value}', 'Идентификатор EF-GH')
         for label in ('SKU', 'ID', 'артикул')
         for gap in (' - ', '\t-\t', ' -', '- ')
         for value in ('ABC', 'AB-CD', 'abc')]
CASES += [
    ('SKU - ABC', '货号ABC', '货号DEF'),
    ('货号ABC', 'SKU - ABC', 'SKU - DEF'),
    ('编号abc', 'артикул - abc', 'артикул - def'),
    ('SKU - ABC', 'Идентификатор ABC', 'Идентификатор abc'),
    ('SKU - ABC SKU - ABC', 'Идентификатор ABC ABC', 'Идентификатор ABC'),
    ('SKU - ABC', 'Идентификатор ABC', 'Идентификатор ABC ABC'),
    ('SKU - AB-CD', 'Идентификатор AB-CD', 'Идентификатор AB-CDX'),
]

@pytest.mark.parametrize('source,good,bad', CASES)
def test_direct_and_validator(source, good, bad):
    assert compare_numeric(source, good)['status'] == 'PASS'
    llm._validate_result(Segment(1, [], source), good, 'ru')
    assert compare_numeric(source, bad)['status'] == 'FAIL'
    with pytest.raises(TranslationRejected, match='numeric_contract'):
        llm._validate_result(Segment(1, [], source), bad, 'ru')

@pytest.mark.parametrize('source,good,bad', CASES)
@pytest.mark.parametrize('poisoned', [False, True])
def test_actual_fresh_cache_reject_repair_reuse(tmp_path, monkeypatch, source, good, bad, poisoned):
    db = tmp_path / 'ledger.db'
    ledger = Ledger(db, ['id03', 'ru', llm.BASE, llm.MODEL,
                         llm.GLOSSARY, llm.SYSTEM, PIPELINE_VERSION])
    segment = Segment(1, [], source, result=bad if poisoned else None)
    if poisoned:
        ledger.put_batch([segment])
    calls = []
    def chat(messages, **kwargs):
        calls.append(messages)
        return json.dumps({'segments': [{'id': 1, 'text': bad}]})
    monkeypatch.setattr(llm, '_chat', chat)
    translator = llm.make_translator('ru', ledger_path=db, source_hash='id03')
    with pytest.raises(ValueError, match='3 attempts: numeric_contract'):
        translator([segment], lambda *a: None)
    assert len(calls) == 3
    assert all('numeric_contract' in m[0]['content'] for m in calls[1:])
    assert segment.result is None and ledger.get(segment) is None
    monkeypatch.setattr(llm, '_chat', lambda *a, **k: json.dumps({'segments': [{'id': 1, 'text': good}]}))
    translator([segment], lambda *a: None)
    assert segment.result == good and ledger.get(segment) == good
    monkeypatch.setattr(llm, '_chat', lambda *a, **k: pytest.fail('valid cache miss'))
    translator = llm.make_translator('ru', ledger_path=db, source_hash='id03')
    segment = Segment(1, [], source)
    translator([segment], lambda *a: None)
    assert segment.result == good

@pytest.mark.parametrize('source,target', [
    ('The code - before shipping - is checked.', 'Код проверяется перед отправкой.'),
    ('Container - empty', 'Контейнер пуст.'),
    ('код - описание', 'Описание кода'),
    ('контейнер - пустой', 'Пустой контейнер'),
    ('product code - description', 'Описание кода товара'),
    ('SKU\n- ABC', 'Описание'),
    ('SKU -- ABC', 'Описание'),
    ('XSKU - ABC', 'Описание'),
])
def test_prose_and_separator_boundaries(source, target):
    assert compare_numeric(source, target)['status'] == 'PASS'
