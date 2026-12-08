from pathlib import Path
import pymupdf
from xlsx_review_pdf import generate_xlsx_review_pdf

def test_hidden_column_is_labelled_not_silently_exposed(tmp_path):
 source=Path(__file__).parent/'fixtures/resumed_logistics.xlsx'
 report=generate_xlsx_review_pdf(source,tmp_path/'review.pdf')
 cell=next(c for c in report['cells'] if c['sheet']=='Logistics' and c['coordinate']=='D2')
 assert cell['column_hidden'] is True
 assert next(c for c in report['cells'] if c['coordinate']=='B2')['column_hidden'] is False
 with pymupdf.open(tmp_path/'review.pdf') as d:
  text=''.join(p.get_text() for p in d)
 assert 'column hidden-in-source' in text
