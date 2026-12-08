import pytest
from numeric_qa import compare_numeric
@pytest.mark.parametrize('source,target,status',[
 ('Discount 5%','Скидка 5','FAIL'),('5%','5 процентов','PASS'),('5 percent','百分之5','PASS'),
 ('5%','6%','FAIL'),('5%','5‰','FAIL'),('5‰','5','FAIL'),('5‱','5‰','FAIL'),
 ('5% and 10','5 и 10%','FAIL'),('5% and 5%','5%','FAIL'),('−5%','-5 процентов','PASS'),
 ('5%','5 процентов и 5%','FAIL'),('SKU-5','SKU-5','PASS'),('5％','5%','PASS'),
])
def test_percent_unit_and_quantity(source,target,status):
 assert compare_numeric(source,target)['status']==status
