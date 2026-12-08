import sys,io
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image
from docx import Document
import image_translate as images

def picture(size=(120,120)):
    b=io.BytesIO();Image.new('RGB',size,'white').save(b,'PNG');return b.getvalue()

def test_small_image_is_unverified_not_silent():
    original=picture((20,20))
    out,notes=images.translate_raster_image(original,'en',lambda *a:None)
    assert out==original and notes

def test_header_image_is_visited(tmp_path):
    src=tmp_path/'in.docx'; d=Document();d.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(picture()));d.save(src)
    seen=[]
    def recognize(data):seen.append(1);return []
    notes=images.translate_docx_images(str(src),'en',lambda *a:None,recognize)
    assert seen==[1]
    assert notes  # OCR no lines does not establish absence of text

def test_font_can_shrink_to_configured_minimum():
    assert images._font(3).size==3


def test_oversize_image_translation_has_bounded_font_attempts(monkeypatch):
    original_font=images._font
    sizes=[]
    def font(size):
        sizes.append(size)
        assert len(sizes)<=150, 'unbounded fitting loop'
        return original_font(size)
    monkeypatch.setattr(images,'_font',font)
    def translate(segments,progress):
        for s in segments:s.result='longword'*1000
    out,notes=images.translate_raster_image(picture(),'en',translate,lambda data:[{'text':'hi','bbox':[10,10,30,30]}])
    assert notes and sizes[-1]==images.MIN_RENDER_FONT
