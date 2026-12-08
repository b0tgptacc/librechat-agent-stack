import sys
from pathlib import Path
import pymupdf as fitz
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as svc

@pytest.mark.parametrize('rotation',[0,90,180,270])
def test_warning_page_preserves_all_original_pixels_boxes_annotations_links(tmp_path,rotation):
    path=tmp_path/'diagnostic.pdf'
    with fitz.open() as d:
        for i in range(2):
            p=d.new_page(width=400,height=500)
            p.insert_text((40,42),'Original header - NEVER MASK')
            p.insert_text((40,150),'Original body '+str(i))
            p.set_cropbox(fitz.Rect(20,20,380,480))
            p.set_trimbox(fitz.Rect(25,25,375,475))
            p.set_bleedbox(fitz.Rect(22,22,378,478))
            p.set_artbox(fitz.Rect(30,30,370,470))
            p.add_text_annot((100,100),'Annotation retained')
            p.set_rotation(rotation)
        d[0].insert_link({'kind':fitz.LINK_GOTO,'from':fitz.Rect(40,150,150,170),'page':1,'to':fitz.Point(40,150)})
        d.set_toc([[1,'Original destination',2]])
        d.save(path)
    def snapshot(p):
        return (p.get_pixmap().samples,p.get_text(),tuple(p.mediabox),tuple(p.cropbox),tuple(p.trimbox),tuple(p.bleedbox),tuple(p.artbox),p.rotation,[(tuple(a.rect),a.info) for a in p.annots()])
    with fitz.open(path) as d: before=[snapshot(p) for p in d]
    svc._mark_pdf_warning(path)
    with fitz.open(path) as d:
        assert len(d)==3, 'warning must have its own page, not cover original content'
        assert 'UNCERTAIN / INCOMPLETE TRANSLATION' in d[0].get_text()
        assert [snapshot(d[i+1]) for i in range(2)]==before
        assert d[1].get_links()[0]['page']==2
        assert d.get_toc()==[[1,'Original destination',3]]
