"""Deterministic numeric contract, AST seam avoids service startup/Thread patches."""
import ast
import json
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]

def qa(source, target):
    tree = ast.parse((ROOT/'app.py').read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_qa_report')
    ns = {'Path': Path}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'app.py', 'exec'), ns)
    return ns['_qa_report'](source, target, {})

@pytest.mark.parametrize('source,target', [('１２','１３'), ('АБ-001','АВ-001'), ('123/456','456/123'), ('.50','50'), ('HS 1234.50','HS 1234,50'), ('⟦1⟧12⟦/1⟧','⟦2⟧12⟦/2⟧'), ('1.234','1,234')])
def test_opaque_forms_fail_closed(source,target):
    assert qa(source,target)['status'] == 'FAIL'

@pytest.mark.parametrize('source,target', [('1st shipment','1-я отгрузка'), ('12th shipment','12-я отгрузка')])
def test_ordinal_morphology(source,target):
    assert qa(source,target)['status'] == 'PASS'

@pytest.mark.parametrize('source,target', [('12th shipment','13-я отгрузка'), ('See note 1','См. сноску 2'), ('1Synthetic item','Синтетический товар'), ('See [1]','См. [2]')])
def test_real_crossrefs_not_ignored(source,target):
    assert qa(source,target)['status'] == 'FAIL'

def test_merged_footnote_loss_fails_not_quantity_loss():
    # Requirement correction: known missing references are FAIL, not review.
    result = qa('1Synthetic footnote: freight excludes insurance.', 'Синтетическая сноска: фрахт не включает страхование.')
    assert result['status'] == 'FAIL'
    assert not result['missing_numbers']
    assert result['missing_references'] == ['note:1']
    assert result['references']['target'] == []

def test_changed_merged_footnote_still_fails():
    assert qa('1Synthetic footnote: insurance.', '2Synthetic footnote: insurance.')['status'] == 'FAIL'

def test_date_shaped_identifier_remains_exact():
    assert qa('ID 2026-11-12', 'ID 12 ноября 2026')['status'] == 'FAIL'

def test_captured_pairs_numeric_gate(tmp_path):
    rows = json.loads((Path(__file__).parent/'fixtures/captured-after-human-review.json').read_text())
    results = []
    for row in rows:
        if row['format'] not in ('docx', 'pdf'):
            continue
        result = qa(row['source'], row['target'])
        # Captured evidence is immutable. PDF 10/11 actually dropped markers;
        # correcting the old permissive expectation must not repair the input.
        expected = 'FAIL' if row['format'] == 'pdf' and row['id'] in (10, 11) else 'PASS'
        assert result['status'] == expected, (row['format'],row['id'],result)
        if expected == 'FAIL':
            assert result['missing_references']
        results.append({'format':row['format'],'id':row['id'],'qa':result})
    assert sum(r['qa']['status'] == 'FAIL' for r in results) == 2

@pytest.mark.parametrize('source,target', [
    ('12个托盘、240箱和1200件货物。','12 паллет, 240 коробок и 1200 единиц.'),
    ('Total 1,234.56 USD','Итого 1 234,56 USD'),
    ('1234.50','1234,50'), ('1\u202f234,56','1234.56'),
    ('9007199254740993.01','9007199254740993,01'), ('12,','12，'),
    ('-12.50','-12,50'), ('1,234,567.89','1 234 567,89')])
def test_quantity_equivalence(source,target):
    assert qa(source,target)['status'] == 'PASS'

@pytest.mark.parametrize('source,target', [
    ('12个托盘','13个托盘'), ('12 units 12 units','12 units'), ('12 units','12 units 12 units'),
    ('9007199254740993.01','9007199254740993.02'), ('-12','12'),
    ('1,234','1234'), ('1.234','1234'), ('00123','123'),
    ('HS 1234.50','HS 1234,50'), ('ID 1234.50','ID 1234.5')])
def test_quantity_changes_fail(source,target):
    assert qa(source,target)['status'] == 'FAIL'

@pytest.mark.parametrize('punct', [',', '，', ';', '.', '。'])
def test_sku_punctuation_equivalence(punct):
    assert qa('SKU-00123，', 'SKU-00123' + punct)['status'] == 'PASS'

@pytest.mark.parametrize('source,target', [('SKU-00123','SKU-123'), ('ABCU1234567','ABCU1234568'), ('ABC_123','ABD_123'), ('SKU-00123 SKU-00123','SKU-00123'), ('00123','123'), ('HS 0101.21','HS 101.21')])
def test_identifiers_exact_occurrences(source,target):
    assert qa(source,target)['status'] == 'FAIL'

@pytest.mark.parametrize('source,target', [('2026-11-12','November 12, 2026'), ('12 November 2026','2026年11月12日'), ('2026年11月12日','12 ноября 2026'), ('2024-02-29','February 29, 2024'), ('12 NOVEMBER 2026','12.11.2026')])
def test_date_all_target_languages(source,target):
    assert qa(source,target)['status'] == 'PASS'

@pytest.mark.parametrize('source,target', [('February 29, 2026','2026-03-01'), ('2026年13月1日','2027-01-01'), ('11/12/2026','November 12, 2026'), ('2026-11-12','December 11, 2026'), ('ID-2026-11-12','ID-12 ноября 2026')])
def test_date_languages_negatives(source,target):
    assert qa(source,target)['status'] == 'FAIL'

def test_date_calendar_equivalence():
    assert qa('2026-11-12; 2026-11-12; 2024-02-29',
              '12 ноября 2026 г.; 12.11.2026; 29 февраля 2024')['status'] == 'PASS'

@pytest.mark.parametrize('target', ['13 ноября 2026', '', '12 ноября 2026; 12 ноября 2026'])
def test_date_changed_missing_extra(target):
    assert qa('2026-11-12', target)['status'] == 'FAIL'

@pytest.mark.parametrize('source,target', [('2026-02-29','1 марта 2026'), ('01/02/2026','2026-02-01'), ('2026-13-01','2027-01-01'), ('2026-11-12;2026-11-12','12 ноября 2026')])
def test_date_invalid_ambiguous_duplicate(source,target):
    assert qa(source,target)['status'] == 'FAIL'
