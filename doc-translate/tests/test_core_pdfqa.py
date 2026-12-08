import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pymupdf
import artifact_qa

def pdf(path,texts):
    d=pymupdf.open()
    for text in texts:
        p=d.new_page()
        if text:p.insert_text((30,40),text)
    d.save(path);d.close()

def test_pdf_blank_and_missing_text(tmp_path):
    assert hasattr(artifact_qa,'pdf_artifact_qa')
    a=tmp_path/'in.pdf';b=tmp_path/'out.pdf';pdf(a,['source']);pdf(b,[''])
    r=artifact_qa.pdf_artifact_qa(a,b,['translated'])
    assert r['status']=='FAIL' and r['unexpected_blank_pages']==[1]
    assert r['missing_text_units']==[0]

def test_pdf_repagination_is_manual_not_false_pass(tmp_path):
    assert hasattr(artifact_qa,'pdf_artifact_qa')
    a=tmp_path/'in.pdf';b=tmp_path/'out.pdf';pdf(a,['source']);pdf(b,['translated','more'])
    r=artifact_qa.pdf_artifact_qa(a,b,['translated','more'])
    assert r['status']=='REVIEW_REQUIRED'
    assert r['source_pages']==1 and r['output_pages']==2
    assert r['render_checklist'] and r['visual_review']=='pending'


def test_pdf_engine_rejects_missing_translation(tmp_path):
    import pytest
    from pdf_translate import translate_pdf
    a=tmp_path/'in.pdf';b=tmp_path/'out.pdf';pdf(a,['source words'])
    with pytest.raises(ValueError):
        translate_pdf(str(a),str(b),lambda *a:None,'en')
    assert not b.exists()


def test_uncollected_source_text_is_reported(tmp_path):
    assert hasattr(artifact_qa,'source_coverage_qa')
    from docx_translate import Segment
    a=tmp_path/'in.pdf';pdf(a,['visible missingunit'])
    r=artifact_qa.source_coverage_qa(a,[Segment(1,[],'visible')])
    assert r['status']=='FAIL' and 'missingunit' in r['uncollected_source_tokens']
