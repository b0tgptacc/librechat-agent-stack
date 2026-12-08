from pathlib import Path
import sys, hashlib
from zipfile import ZipFile
from lxml import etree
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import convert
from test_pdf_layout_bounds import pdf, FIXTURE, translate

def test_reconstructed_docx_keeps_cyrillic_line_boundary_whitespace(tmp_path):
    source=tmp_path/'translated.pdf'; target=tmp_path/'reconstructed.docx'
    segments=pdf.translate_pdf(str(FIXTURE/'logistics.pdf'),str(source),translate,'ru')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    convert.pdf_to_docx(source,target)
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with ZipFile(target) as z:
        tree=etree.fromstring(z.read('word/document.xml'))
    text=''
    for node in tree.iter():
        if node.tag=='{'+ns['w']+'}t': text+=node.text or ''
        if node.tag in ['{'+ns['w']+'}br','{'+ns['w']+'}tab','{'+ns['w']+'}p']: text+=' '
    normalized=' '.join(text.replace('\u00ad','').split())
    for s in segments[4:]:
        expected=' '.join(pdf.ANY_TAG_RE.sub('',s.result).split())
        assert expected in normalized, (s.id,expected,normalized)
    assert hashlib.sha256(source.read_bytes()).hexdigest()==digest
