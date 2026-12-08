import sys, struct, warnings, time, hashlib, threading
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import artifact_qa as qa
import app as svc
from docx import Document

def bad_zip(path, kind):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        with ZipFile(path,'w',ZIP_DEFLATED) as z:
            z.writestr('word/document.xml', b'<root/>')
            if kind=='ratio':
                # Stream 16 MiB; never allocate an expanded bomb in the test.
                with z.open('word/media/test.bin','w') as f:
                    for _ in range(256): f.write(b'0'*65536)
            if kind=='duplicate': z.writestr('word/document.xml',b'<root/>')
            if kind=='path': z.writestr('../outside.xml',b'<root/>')
            if kind=='entity': z.writestr('word/extra.xml',b'<!DOCTYPE a [<!ENTITY x "safe">]><a>&x;</a>')
    if kind in ('entries','expanded'):
        data=bytearray(path.read_bytes())
        if kind=='entries':
            pos=data.rfind(b'PK\x05\x06');struct.pack_into('<HH',data,pos+8,5000,5000)
        else:
            pos=data.index(b'PK\x01\x02');struct.pack_into('<I',data,pos+24,512*1024*1024)
        path.write_bytes(data)

@pytest.mark.parametrize('kind',['ratio','duplicate','path','entity','entries','expanded'])
def test_docx_preflight_metadata(tmp_path,kind):
    p=tmp_path/'bad.docx';bad_zip(p,kind)
    with pytest.raises(ValueError): qa.docx_package_qa(p,p)

@pytest.mark.parametrize('entry',['translate','images','warning','coverage','render'])
def test_reject_before_consumers(tmp_path,monkeypatch,entry):
    import docx_translate, image_translate, convert
    p=tmp_path/'bad.docx';bad_zip(p,'ratio')
    def forbidden(*a,**k): pytest.fail('unsafe parser/render invoked')
    for module in (docx_translate,image_translate,svc): monkeypatch.setattr(module,'Document',forbidden)
    monkeypatch.setattr(convert.subprocess,'run',forbidden)
    with pytest.raises(ValueError):
        if entry=='translate': docx_translate.translate_docx(p,tmp_path/'out.docx',forbidden)
        if entry=='images': image_translate.translate_docx_images(str(p),'ru',forbidden)
        if entry=='warning': svc._mark_docx_warning(p)
        if entry=='coverage': qa.source_coverage_qa(p,[])
        if entry=='render': convert.to_pdf(p,tmp_path)

def setup_job(tmp_path,monkeypatch):
    monkeypatch.setattr(svc,'JOBS_DIR',tmp_path);monkeypatch.setattr(svc,'jobs',{});monkeypatch.setattr(svc,'active_jobs',set())
    work=tmp_path/'j';work.mkdir();src=work/'in.docx';Document().save(src)
    svc.jobs['j']={'user':'alice','created':time.time(),'status':'queued','notes':[],'files':{},'target':'ru','source':src.name,'source_hash':hashlib.sha256(src.read_bytes()).hexdigest()}
    svc.active_jobs.add('j');return src

def test_lock_failure_releases_active(tmp_path,monkeypatch):
    import fcntl
    src=setup_job(tmp_path,monkeypatch)
    with (src.parent/'.run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        svc.run_job('j',src,'ru')
    assert 'j' not in svc.active_jobs
    assert svc.jobs['j']['status']!='queued'

def test_finish_closes_lock_before_active_release(tmp_path,monkeypatch):
    import fcntl
    src=setup_job(tmp_path,monkeypatch)
    monkeypatch.setattr(svc,'make_translator',lambda *a,**k: (_ for _ in ()).throw(ValueError('offline')))
    class ProbeSet(set):
        def discard(self,key):
            assert svc.state_lock._is_owned(), 'finish must hold resume mutex'
            with (src.parent/'.run.lock').open('a') as probe:
                fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
            super().discard(key)
    monkeypatch.setattr(svc,'active_jobs',ProbeSet(['j']))
    svc.run_job('j',src,'ru')
    assert not svc.active_jobs

def test_warning_all_header_variants(tmp_path):
    p=tmp_path/'diagnostic.docx';d=Document();d.add_paragraph('body');s=d.sections[0]
    s.different_first_page_header_footer=True;d.settings.odd_and_even_pages_header_footer=True
    s.first_page_header.paragraphs[0].text='first';s.even_page_header.paragraphs[0].text='even';d.save(p)
    svc._mark_docx_warning(p);s=Document(p).sections[0]
    for h in (s.header,s.first_page_header,s.even_page_header): assert svc.WARNING_RU in '\n'.join(p.text for p in h.paragraphs)

def test_real_notes_fixture_content_types_bytes(tmp_path):
    from docx_translate import translate_docx
    from lxml import etree
    src=Path(__file__).parent/'fixtures/core-review/logistics.docx';assert src.exists()
    dst=tmp_path/'ru.docx'
    # Reuse the already reviewed dictionary, not a model or identity translator.
    ns={'__name__':'layout_dictionary'}
    text=(src.parent/'layout_dictionary.py').read_text().split("if sys.argv[1]=='run':")[0]
    text=text.replace("ROOT=Path('/work'); OUT=ROOT/'artifacts'; OUT.mkdir(exist_ok=True)","ROOT=Path('/tmp'); OUT=ROOT/'core-layout'; OUT.mkdir(exist_ok=True)")
    exec(text,ns)
    segs=translate_docx(src,dst,ns['translate']);assert len(segs)==10
    with ZipFile(src) as a,ZipFile(dst) as b:
        for n in a.namelist():
            if not qa.TEXT_PART.match(n): assert a.read(n)==b.read(n),n
    assert qa.docx_package_qa(src,dst)['status']=='PASS'
    assert svc.WARNING_RU not in '\n'.join(p.text for p in Document(dst).paragraphs)

def test_arbitrary_content_type_change_still_rejected(tmp_path):
    a=tmp_path/'a.docx';b=tmp_path/'b.docx';Document().save(a)
    with ZipFile(a) as z,ZipFile(b,'w') as o:
        for n in z.namelist():
            data=z.read(n)
            if n=='[Content_Types].xml': data=data.replace(b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml',b'application/changed')
            o.writestr(n,data)
    assert '[Content_Types].xml' in qa.docx_package_qa(a,b)['protected_changes']


def test_input_size_before_zip_allocation(tmp_path,monkeypatch):
    p=tmp_path/'large.docx'
    with p.open('wb') as f: f.truncate(qa.DOCX_MAX_INPUT+1)
    monkeypatch.setattr(qa,'ZipFile',lambda *a:pytest.fail('ZIP allocated before input limit'))
    with pytest.raises(ValueError): qa.docx_preflight(p)

def test_total_expansion_metadata_before_decompression(tmp_path,monkeypatch):
    p=tmp_path/'total.docx'
    with ZipFile(p,'w') as z:
        for i in range(7): z.writestr(str(i)+'.xml',b'<a/>')
    raw=bytearray(p.read_bytes());pos=0
    while True:
        pos=raw.find(b'PK\x01\x02',pos)
        if pos<0: break
        struct.pack_into('<II',raw,pos+20,20*1024*1024,20*1024*1024);pos+=4
    p.write_bytes(raw)
    monkeypatch.setattr(ZipFile,'open',lambda *a,**k:pytest.fail('decompressed before total limit'))
    with pytest.raises(ValueError,match='expanded'): qa.docx_preflight(p)

@pytest.mark.parametrize('encoding',['utf-16','utf-32'])
def test_encoded_entity_rejected(tmp_path,encoding):
    p=tmp_path/'entity.docx'
    with ZipFile(p,'w') as z: z.writestr('word/document.xml','<!DOCTYPE a [<!ENTITY x "safe">]><a>&x;</a>'.encode(encoding))
    with pytest.raises(ValueError,match='entity'): qa.docx_preflight(p)

def test_lock_open_failure_releases_active(tmp_path,monkeypatch):
    src=setup_job(tmp_path,monkeypatch);original=Path.open
    def denied(self,*a,**k):
        if self.name=='.run.lock': raise PermissionError('test')
        return original(self,*a,**k)
    monkeypatch.setattr(Path,'open',denied)
    svc.run_job('j',src,'ru')
    assert 'j' not in svc.active_jobs
    assert svc.jobs['j']['status']=='error'

def test_restore_does_not_hide_content_type_mutations(tmp_path):
    a=tmp_path/'a.docx';b=tmp_path/'b.docx';Document().save(a)
    with ZipFile(a) as z,ZipFile(b,'w') as o:
        original=z.read('[Content_Types].xml')
        for n in z.namelist():
            data=z.read(n)
            if n=='[Content_Types].xml': data=data.replace(b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml',b'application/changed')
            o.writestr(n,data)
    qa.restore_content_types(original,b)
    assert '[Content_Types].xml' in qa.docx_package_qa(a,b)['protected_changes']


@pytest.mark.parametrize('kind',['image','oleObject','aFChunk','attachedTemplate','package'])
def test_active_relationships_rejected(tmp_path,kind):
    p=tmp_path/'active.docx'
    with ZipFile(p,'w') as z:
        z.writestr('word/_rels/document.xml.rels',f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="https://example.invalid/resource" TargetMode="External"/></Relationships>')
    with pytest.raises(ValueError): qa.docx_preflight(p)

def test_embedded_active_parts_rejected(tmp_path):
    p=tmp_path/'active.docx'
    with ZipFile(p,'w') as z:z.writestr('word/embeddings/object.bin',b'synthetic')
    with pytest.raises(ValueError): qa.docx_preflight(p)

def test_external_hyperlinks_remain_inert(tmp_path):
    p=tmp_path/'link.docx'
    with ZipFile(p,'w') as z:z.writestr('word/_rels/document.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.invalid" TargetMode="External"/></Relationships>')
    qa.docx_preflight(p)

def test_resume_oversized_before_hash(tmp_path,monkeypatch):
    src=setup_job(tmp_path,monkeypatch);svc.active_jobs.clear()
    monkeypatch.setitem(svc.app.config,'MAX_CONTENT_LENGTH',1024)
    monkeypatch.setattr(Path,'read_bytes',lambda *a:pytest.fail('oversized read/hash'))
    with svc.app.test_request_context():
        from werkzeug.exceptions import RequestEntityTooLarge
        with pytest.raises(RequestEntityTooLarge):svc._resume('j','alice')

def test_internal_oversized_before_copy(tmp_path,monkeypatch):
    src=tmp_path/'large.docx';src.write_bytes(b'x'*2048)
    monkeypatch.setitem(svc.app.config,'MAX_CONTENT_LENGTH',1024)
    monkeypatch.setattr(svc,'_internal',lambda *a:None)
    monkeypatch.setattr(svc,'find_upload',lambda *a:src)
    monkeypatch.setattr(svc.shutil,'copyfile',lambda *a:pytest.fail('oversized copy'))
    assert svc.app.test_client().post('/internal/jobs',json={'user':'alice','filename':'large.docx'}).status_code==413
