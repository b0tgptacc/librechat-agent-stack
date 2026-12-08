import pytest
from numeric_qa import compare_numeric
SOURCE='SYNTHETIC logistics evaluation / 合成物 流测试1i'
@pytest.mark.parametrize('target',[
 'СИНТЕТИЧЕСКАЯ оценка логистики / Синтетическое тестирование логистики1i',
 'Synthetic logistics evaluation1i',
])
def test_retained_fused_heading_reference(target):
 assert compare_numeric(SOURCE,target)['status']=='PASS'
@pytest.mark.parametrize('target',['Синтетическое тестирование логистики','Синтетическое тестирование логистики2i','Синтетическое тестирование SKU-1i'])
def test_missing_or_corrupted_heading_reference(target):
 assert compare_numeric(SOURCE,target)['status']=='FAIL'
@pytest.mark.parametrize('source,target',[('SKU1i','Артикул1i'),('SKU-1i','SKU-2i')])
def test_identifiers_not_generalized_to_heading_refs(source,target):
 assert compare_numeric(source,target)['status']=='FAIL'
