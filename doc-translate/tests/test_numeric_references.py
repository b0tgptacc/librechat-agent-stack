"""Known PDF reference identity/count is mandatory, not review-only."""
import pytest
from numeric_qa import compare_numeric

@pytest.mark.parametrize('marker,label', [('i','Synthetic endnote'), ('1','Synthetic footnote')])
@pytest.mark.parametrize('replacement', ['', '2', 'ii'])
def test_missing_changed_note_fails(marker,label,replacement):
    if replacement == marker:
        return
    result = compare_numeric(marker + label + ': retain.', replacement + ' Синтетическая сноска: сохранить.')
    assert result['status'] == 'FAIL'
    assert result['missing_references']

@pytest.mark.parametrize('source,target', [
    ('iSynthetic endnote: retain.', 'iСинтетическая концевая сноска: сохранить.'),
    ('iSynthetic endnote: retain.', 'i Синтетическая концевая сноска: сохранить.'),
    ('1Synthetic footnote: retain.', '1 Синтетическая сноска: сохранить.'),
    ('1Synthetic footnote: retain.', '1Синтетическая нижняя сноска: сохранить.'),
    ('iSynthetic endnote: retain.', 'i合成尾注：保留。'),
    ('1Synthetic footnote: retain.', '1 合成脚注：保留。'),
    ('iSynthetic endnote: retain.', 'i Synthetic endnote: retain.'),
    ('1Synthetic footnote: retain.', '1 Synthetic footnote: retain.'),
    ('物流测试1i', 'Проверка логистики 1i'),
    ('物流测试1i', 'Logistics testing 1 i'),
])
def test_retained_reference_passes(source,target):
    result = compare_numeric(source,target)
    assert result['status'] == 'PASS', result
    assert result['references']['source'] == result['references']['target']

@pytest.mark.parametrize('target', ['Проверка', 'Проверка 2i', 'Проверка 1ii', 'Проверка 1', 'Проверка i'])
def test_missing_changed_heading_refs_fail(target):
    assert compare_numeric('物流测试1i', target)['status'] == 'FAIL'

@pytest.mark.parametrize('source,target', [
    ('iSynthetic endnote\niSynthetic endnote', 'i Синтетическая сноска'),
    ('iSynthetic endnote', 'i Синтетическая сноска\ni Синтетическая сноска'),
    ('Heading 1i\n1Synthetic footnote\niSynthetic endnote', 'Heading 1i\n1 Синтетическая сноска'),
])
def test_reference_counts_fail(source,target):
    assert compare_numeric(source,target)['status'] == 'FAIL'

@pytest.mark.parametrize('source,target', [
    ('mix civil vivid', 'обычный текст'), ('i is a variable', 'переменная'),
    ('12 pallets', '12 паллет'), ('SKU-1i', 'SKU-1i'),
    ('i' + 'A'*90 + ' endnote', 'обычный текст'),
])
def test_no_blanket_roman_or_number_reclassification(source,target):
    result = compare_numeric(source,target)
    assert result['status'] == 'PASS'
    assert result.get('references', {'source': []})['source'] == []
