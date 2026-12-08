import json
import sys
from pathlib import Path
import pymupdf as fitz
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pdf_translate as pdf

FIXTURE = Path(__file__).parent/'fixtures/layout-bounds'

def translate(segments, progress):
    rows = {r['id']:r for r in json.loads((FIXTURE/'human-review.json').read_text()) if r['format']=='pdf'}
    for s in segments:
        assert s.source == rows[s.id]['source']
        s.result = rows[s.id]['target']


def test_captured_nested_cell_room_is_bounded():
    with fitz.open(FIXTURE/'logistics.pdf') as doc:
        blocks = pdf.collect(doc)
        damaged, nested = blocks[7:9]
        assert tuple(damaged.rect) == pytest.approx((306.100006,229.420013,470.100006,252.699982))
        assert nested.rect.y0 == pytest.approx(252.639999)
        everything = [pdf._rect(c) for c in pdf._chunks(doc[0])]
        content = fitz.Rect(min(r.x0 for r in everything),0,max(r.x1 for r in everything),doc[0].rect.y1)
        room = pdf._room(doc[0],damaged,[r for r in everything if not damaged.rect.contains(r)],pdf._drawn(doc[0]),content)
        assert room.y1 <= nested.rect.y0 - pdf.GAP, f'overlapping room: {room}; next={nested.rect}'


def test_overflow_fails_without_emitting_or_replacing_artifact(tmp_path):
    src=tmp_path/'source.pdf'; dst=tmp_path/'out.pdf'
    with fitz.open() as d:
        p=d.new_page(width=200,height=100)
        p.insert_text((25,30),'First sentence',fontsize=10)
        p.insert_text((25,46),'Second sentence',fontsize=10)
        d.save(src)
    def huge(segments, progress):
        for s in segments: s.result='Complete translated sentence. '*400
    dst.write_bytes(b'existing artifact must remain')
    with pytest.raises(ValueError,match='PDF layout overflow'):
        pdf.translate_pdf(str(src),str(dst),huge,'en')
    assert dst.read_bytes()==b'existing artifact must remain'


def test_captured_translation_retention_readability_and_nested_separation(tmp_path):
    dst=tmp_path/'translated.pdf'
    segments=pdf.translate_pdf(str(FIXTURE/'logistics.pdf'),str(dst),translate,'ru')
    norm=lambda s: ''.join(pdf.ANY_TAG_RE.sub('',s).split()).replace('\u00ad','')
    with fitz.open(dst) as d:
        full=norm(''.join(p.get_text() for p in d))
        for s in segments: assert norm(s.result) in full, s.id
        spans=[s for p in d for b in p.get_text('dict')['blocks'] for l in b.get('lines',[]) for s in l['spans']]
        assert min(s['size'] for s in spans)>=7.99
        damaged=d[0].get_text(clip=fitz.Rect(305,229,516,251.14))
        nested=d[0].get_text(clip=fitz.Rect(310,252.64,516,289))
        assert norm(segments[7].result) in norm(damaged)
        assert norm(segments[8].result) in norm(nested)
        upper=[fitz.Rect(s['bbox']) for s in spans if 305<s['bbox'][0]<516 and 229<s['bbox'][1]<251.14]
        lower=[fitz.Rect(s['bbox']) for s in spans if 310<s['bbox'][0]<516 and 252.64<s['bbox'][1]<289]
        assert upper and lower
        assert max(r.y1 for r in upper) < min(r.y0 for r in lower)
        positions=[full.index(norm(s.result)) for s in segments]
        assert positions==sorted(positions), 'translation reading order changed'


def test_conflicting_rooms_fail_instead_of_printing_overlapping_blocks(tmp_path):
    src=tmp_path/'close-lines.pdf'; dst=tmp_path/'out.pdf'
    with fitz.open() as d:
        p=d.new_page(width=200,height=100)
        p.insert_text((25,30),'First',fontsize=10)
        p.insert_text((25,41),'Second',fontsize=11)
        d.save(src)
    def identity(segments, progress):
        assert len(segments)==2
        for s in segments: s.result=s.source
    with pytest.raises(ValueError,match='PDF layout (collision|overflow)'):
        pdf.translate_pdf(str(src),str(dst),identity,'en')
    assert not dst.exists()


def test_side_by_side_growth_does_not_compete_for_same_whitespace(tmp_path):
    src=tmp_path/'columns.pdf';dst=tmp_path/'out.pdf'
    with fitz.open() as d:
        p=d.new_page(width=220,height=100)
        p.insert_text((25,30),'Left',fontsize=10)
        p.insert_text((150,30),'Right',fontsize=10)
        d.save(src)
    def identity(segments,progress):
        for s in segments:s.result=s.source
    pdf.translate_pdf(str(src),str(dst),identity,'en')
    with fitz.open(dst) as d:
        spans=[s for b in d[0].get_text('dict')['blocks'] for l in b.get('lines',[]) for s in l['spans']]
        assert len(spans)==2
        assert not fitz.Rect(spans[0]['bbox']).intersects(fitz.Rect(spans[1]['bbox']))


def test_source_crossref_characters_are_not_formatting_tags(tmp_path):
    dst=tmp_path/'with-crossrefs.pdf'
    def retained(segments,progress):
        translate(segments,progress)
        segments[9].result='i'+segments[9].result
        segments[10].result='1'+segments[10].result
    segments=pdf.translate_pdf(str(FIXTURE/'logistics.pdf'),str(dst),retained,'ru')
    assert segments[9].source.startswith('iSynthetic')
    assert segments[10].source.startswith('1Synthetic')
    with fitz.open(dst) as doc: text=' '.join(doc[0].get_text().split())
    assert 'iСинтетическая концевая' in text
    assert '1Синтетическая нижняя' in text

