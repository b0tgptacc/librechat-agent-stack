import pytest
from numeric_qa import compare_numeric
@pytest.mark.parametrize('source,target,expected',[
 ('Amount −12.50 USD','Сумма 12.50 USD','FAIL'),
 ('Amount −12.50 USD','Сумма -12.50 USD','PASS'),
 ('Amount -12.50 USD','Сумма −12.50 USD','PASS'),
 ('SKU−00123','SKU-00123','FAIL'),
 ('SKU−00123','SKU−00123','PASS'),
 ('ID −00123','ID -00123','FAIL'),
])
def test_sign_retention(source,target,expected):
 assert compare_numeric(source,target)['status']==expected
