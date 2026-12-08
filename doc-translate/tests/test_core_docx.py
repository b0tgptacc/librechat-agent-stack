import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx_translate import translate_docx
from zipfile import ZipFile
from lxml import etree
import pytest

def upper(segs,progress):
    for s in segs: s.result=s.source.upper()

def test_invalid_markers_do_not_write(tmp_path):
    src=tmp_path/'in.docx'; dst=tmp_path/'out.docx'
    d=Document(); p=d.add_paragraph('normal'); p.add_run('bold').bold=True; d.save(src)
    def bad(segs,p):
        for s in segs: s.result='broken'
    with pytest.raises(ValueError): translate_docx(src,dst,bad)
    assert not dst.exists()

def test_split_text_and_nested_paragraphs_preserved(tmp_path):
    src=tmp_path/'in.docx'; dst=tmp_path/'out.docx'
    d=Document(); p=d.add_paragraph(); r=p.add_run('outer')._r
    t=OxmlElement('w:t'); t.text=' split'; r.append(t)
    box=OxmlElement('w:txbxContent'); nested=OxmlElement('w:p'); nr=OxmlElement('w:r'); nt=OxmlElement('w:t'); nt.text='nested'; nr.append(nt); nested.append(nr); box.append(nested); r.append(box)
    d.sections[0].header.paragraphs[0].text='header'; d.save(src)
    segs=translate_docx(src,dst,upper)
    assert [s.source for s in segs].count('nested')==1
    assert 'outer split' in [s.source for s in segs]
    with ZipFile(src) as a,ZipFile(dst) as b:
        x=etree.fromstring(a.read('word/document.xml')); y=etree.fromstring(b.read('word/document.xml'))
        assert len(list(x.iter(qn('w:t'))))==len(list(y.iter(qn('w:t'))))
        assert [t.text for t in y.iter(qn('w:t'))]==['OUTER SPLIT',None,'NESTED']
    assert all(s.coordinate for s in segs)

def test_package_guard_rejects_protected_changes(tmp_path):
    import importlib.util
    assert importlib.util.find_spec('artifact_qa') is not None
    from artifact_qa import docx_package_qa
    a=tmp_path/'a.docx'; b=tmp_path/'b.docx'; d=Document();d.add_paragraph('hello');d.save(a)
    with ZipFile(a) as z, ZipFile(b,'w') as out:
        for n in z.namelist():
            data=z.read(n)
            if n=='word/styles.xml': data=data.replace(b'</w:styles>',b'<!-- protected mutation --></w:styles>')
            out.writestr(n,data)
    report=docx_package_qa(a,b)
    assert report['status']=='FAIL'
    assert 'word/styles.xml' in report['protected_changes']
