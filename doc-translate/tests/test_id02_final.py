"""ID-02: explicit declarations, prose, translated labels and real cache paths."""
import json
import pytest
import llm
from docx_translate import Segment
from numeric_qa import compare_numeric
from validation import TranslationRejected

PROSE = [
    ('The container is empty.', 'Контейнер пуст.'),
    ('Please scan the code before shipping.', 'Пожалуйста, отсканируйте код перед отправкой.'),
    ('Container type', 'Тип контейнера'),
    ('Product code description', 'Описание кода товара'),
    ('Code of conduct', 'Правила поведения'),
    ('The code BEFORE shipping is checked.', 'Код проверяется перед отправкой.'),
]
GOOD = PROSE + [
    ('ID ABC', 'Идентификатор ABC'),
    ('SKU ABC', '货号ABC'),
    ('货号ABC', 'Артикул ABC'),
    ('货号：ABC', 'ID ABC'),
    ('货号ABC', '货号：ABC'),
    ('SKU abc', 'Идентификатор abc'),
    ('code: abc', 'Код: abc'),
    ('container# abc', 'Контейнер: abc'),
    ('SKU AB-CD', '货号AB-CD'),
    ('SKU ABC SKU ABC', 'Идентификаторы ABC, ABC'),
    ('SKU ABC', 'Stock reference ABC'),
    ('product code ABC', '货号ABC'),
]
BAD = [
    ('货号ABC', '货号DEF'),
    ('货号：ABC', '货号DEF'),
    ('编号abc', '编号def'),
    ('ID ABC', 'Идентификатор DEF'),
    ('SKU abc', '货号ABC'),
    ('code: abc', 'Код: def'),
    ('container# abc', 'Контейнер: def'),
    ('SKU AB-CD', '货号AB-CDX'),
    ('SKU ABC', 'Идентификатор XABC'),
    ('SKU ABC', 'Идентификатор ABC-X'),
    ('SKU ABC', 'Идентификатор ABC ABC'),
    ('SKU ABC SKU ABC', 'Идентификатор ABC'),
    ('SKU ABC', '货号DEFABC'),
]

@pytest.mark.parametrize('source,target', GOOD)
def test_valid_direct_validator_fresh_cache(tmp_path, monkeypatch, source, target):
    assert compare_numeric(source, target)['status'] == 'PASS'
    llm._validate_result(Segment(1, [], source), target, 'ru')
    calls = []
    def chat(*a, **k):
        calls.append(1)
        return json.dumps({'segments': [{'id': 1, 'text': target}]})
    monkeypatch.setattr(llm, '_chat', chat)
    translator = llm.make_translator('ru', ledger_path=tmp_path / 'ledger.db', source_hash='id02')
    segment = Segment(1, [], source)
    translator([segment], lambda *a: None)
    assert segment.result == target and len(calls) == 1
    monkeypatch.setattr(llm, '_chat', lambda *a, **k: pytest.fail('cache miss'))
    translator = llm.make_translator('ru', ledger_path=tmp_path / 'ledger.db', source_hash='id02')
    segment = Segment(1, [], source)
    translator([segment], lambda *a: None)
    assert segment.result == target

@pytest.mark.parametrize('source,target', BAD)
def test_invalid_direct_and_validator(source, target):
    assert compare_numeric(source, target)['status'] == 'FAIL'
    with pytest.raises(TranslationRejected, match='numeric_contract'):
        llm._validate_result(Segment(1, [], source), target, 'ru')

@pytest.mark.parametrize('source,target', BAD)
@pytest.mark.parametrize('poisoned', [False, True])
def test_invalid_fresh_and_poisoned_cache(tmp_path, monkeypatch, source, target, poisoned):
    from ledger import Ledger, PIPELINE_VERSION
    db = tmp_path / 'ledger.db'
    ledger = Ledger(db, ['id02bad', 'ru', llm.BASE, llm.MODEL,
                         llm.GLOSSARY, llm.SYSTEM, PIPELINE_VERSION])
    segment = Segment(1, [], source, result=target if poisoned else None)
    if poisoned:
        ledger.put_batch([segment])
    calls = []
    def chat(*a, **k):
        calls.append(1)
        return json.dumps({'segments': [{'id': 1, 'text': target}]})
    monkeypatch.setattr(llm, '_chat', chat)
    translator = llm.make_translator('ru', ledger_path=db, source_hash='id02bad')
    with pytest.raises(ValueError, match='3 attempts: numeric_contract'):
        translator([segment], lambda *a: None)
    assert len(calls) == 3
    assert segment.result is None and ledger.get(segment) is None
