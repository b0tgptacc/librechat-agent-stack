"""Artifact evidence, not linguistic approval. Rendering always needs human review."""
import re
from zipfile import ZipFile
from lxml import etree

TEXT_PART = re.compile(r'^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$')
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
SPACE = '{http://www.w3.org/XML/1998/namespace}space'


# Limits apply before ZIP directory allocation, decompression or XML consumers.
DOCX_MAX_INPUT = 50 * 1024 * 1024
DOCX_MAX_ENTRIES = 4096
DOCX_MAX_EXPANDED = 128 * 1024 * 1024
DOCX_MAX_PART = 32 * 1024 * 1024
DOCX_MAX_RATIO = 200

def docx_preflight(path):
    import struct
    from pathlib import Path
    from zipfile import BadZipFile
    path = Path(path)
    size = path.stat().st_size
    if size > DOCX_MAX_INPUT or size < 22:
        raise ValueError('DOCX input size limit')
    with path.open('rb') as handle:
        handle.seek(max(0, size - 65557))
        tail = handle.read(65557)
        pos = tail.rfind(b'PK\x05\x06')
        if pos < 0 or len(tail) - pos < 22:
            raise ValueError('DOCX ZIP end record missing')
        _, disk, cd_disk, on_disk, count, cd_size, cd_offset, comment = struct.unpack_from('<4s4H2IH', tail, pos)
        if (disk or cd_disk or on_disk != count or not count or count > DOCX_MAX_ENTRIES
                or cd_size > 4 * 1024 * 1024 or cd_offset + cd_size != size - len(tail) + pos
                or pos + 22 + comment != len(tail)):
            raise ValueError('DOCX ZIP directory limits or unsupported ZIP64/multidisk')
    try:
        with ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) != count:
                raise ValueError('DOCX entry count mismatch')
            seen = set(); total = 0
            for info in infos:
                name = info.filename
                if (name in seen or not name or name.startswith('/') or '\\' in name or ':' in name
                        or any(part in ('', '.', '..') for part in name.rstrip('/').split('/'))
                        or info.orig_filename != name):
                    raise ValueError('DOCX duplicate or unsafe path')
                lower = name.lower()
                if any(token in lower for token in ('embeddings/', 'activex/', 'vbaproject', 'afchunk', 'altchunk')):
                    raise ValueError('DOCX active embedded part forbidden')
                seen.add(name); total += info.file_size
                if (info.flag_bits & 1 or info.compress_type not in (0, 8)
                        or info.file_size > DOCX_MAX_PART or total > DOCX_MAX_EXPANDED
                        or info.file_size > max(1, info.compress_size) * DOCX_MAX_RATIO):
                    raise ValueError('DOCX expanded size/compression limit')
            # Streaming scan is bounded; reject DTDs/entities before python-docx/lxml.
            # Strip NULs to recognize UTF-16/32 declarations as well as UTF-8.
            for info in infos:
                if not info.filename.lower().endswith(('.xml', '.rels')):
                    continue
                previous = b''; actual = 0
                with archive.open(info) as member:
                    while True:
                        chunk = member.read(65536)
                        if not chunk: break
                        actual += len(chunk)
                        if actual > info.file_size or actual > DOCX_MAX_PART:
                            raise ValueError('DOCX expanded size mismatch')
                        data = previous + chunk.replace(b'\x00', b'').upper()
                        if b'<!DOCTYPE' in data or b'<!ENTITY' in data:
                            raise ValueError('DOCX DTD/entity forbidden')
                        previous = data[-32:]
                with archive.open(info) as member:
                    for _, node in etree.iterparse(member, events=('end',), resolve_entities=False, no_network=True, load_dtd=False):
                        local = etree.QName(node).localname if isinstance(node.tag, str) else ''
                        if local == 'Relationship':
                            kind = node.get('Type', '').rsplit('/', 1)[-1].lower()
                            if (kind in ('oleobject', 'package', 'afchunk', 'attachedtemplate', 'control', 'vbaproject')
                                    or (node.get('TargetMode', '').lower() == 'external' and kind != 'hyperlink')):
                                raise ValueError('DOCX active/external relationship forbidden')
                        if local in ('altChunk', 'object', 'OLEObject', 'control'):
                            raise ValueError('DOCX active XML forbidden')
                        if local in ('Override', 'Default') and any(x in node.get('ContentType', '').lower() for x in ('macroenabled', 'vbaproject', 'oleobject', 'activex')):
                            raise ValueError('DOCX active content type forbidden')
                        node.clear()
                        while node.getprevious() is not None:
                            del node.getparent()[0]

    except (BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError('Invalid DOCX ZIP') from exc


def _content_type_key(data):
    """Only unordered, unique OPC Default/Override declarations are equivalent."""
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    ns = '{http://schemas.openxmlformats.org/package/2006/content-types}'
    if root.tag != ns+'Types' or root.attrib or (root.text or '').strip():
        raise ValueError('invalid content types')
    rows = []; keys = set()
    for child in root:
        field = {ns+'Default':'Extension', ns+'Override':'PartName'}.get(child.tag)
        if (field is None or set(child.attrib) != {field, 'ContentType'} or len(child)
                or (child.text or '').strip() or (child.tail or '').strip()):
            raise ValueError('invalid content type declaration')
        key = (child.tag, child.get(field))
        if key in keys: raise ValueError('duplicate content type declaration')
        keys.add(key); rows.append((child.tag, tuple(sorted(child.attrib.items()))))
    return sorted(rows)


def restore_content_types(original, dst):
    """Restore exact protected bytes ONLY when the declarations are equivalent."""
    from pathlib import Path
    docx_preflight(dst)
    with ZipFile(dst) as archive:
        current = archive.read('[Content_Types].xml')
        if current == original: return
        if _content_type_key(current) != _content_type_key(original):
            return  # strict package QA will reject substantive changes
        tmp = Path(dst).with_suffix('.restore.tmp')
        try:
            with ZipFile(tmp, 'w') as output:
                for info in archive.infolist():
                    output.writestr(info, original if info.filename == '[Content_Types].xml' else archive.read(info))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    tmp.replace(dst)


def _structure(data):
    root = etree.fromstring(data)
    for t in root.iter(W+'t'):
        t.text = None
        t.attrib.pop(SPACE, None)
    return etree.tostring(root, method='c14n')

def docx_package_qa(src, dst, allowed_images=()):
    """Only text values and explicitly approved image blobs may change."""
    docx_preflight(src)
    docx_preflight(dst)
    allowed = set(allowed_images)
    protected, structural, unsupported = [], [], []
    with ZipFile(src) as a, ZipFile(dst) as b:
        an, bn = set(a.namelist()), set(b.namelist())
        missing = sorted(an-bn); added = sorted(bn-an)
        for name in sorted(an & bn):
            before, after = a.read(name), b.read(name)
            if TEXT_PART.match(name):
                if _structure(before) != _structure(after):
                    structural.append(name)
            elif name in allowed and name.startswith('word/media/'):
                continue
            elif before != after:
                protected.append(name)
            if name.endswith('.xml') and not TEXT_PART.match(name):
                try:
                    root = etree.fromstring(before)
                    if any((t.text or '').strip() for t in root.iter() if t.tag in (W+'t','{http://schemas.openxmlformats.org/drawingml/2006/main}t')):
                        unsupported.append(name)
                except etree.XMLSyntaxError:
                    unsupported.append(name)
    return {'status':'FAIL' if missing or added or protected or structural or unsupported else 'PASS',
            'missing_parts':missing,'added_parts':added,'protected_changes':protected,
            'structural_changes':structural,'unsupported_text_parts':unsupported,
            'allowed_image_changes':sorted(allowed)}


def pdf_artifact_qa(src, dst, expected_texts):
    import pymupdf
    def normalize(text):
        return re.sub(r"\s+", "", re.sub(r"⟦/?\d+⟧", "", text)).casefold()
    source_pages = None
    source_blank = set()
    if src and str(src).lower().endswith('.pdf'):
        with pymupdf.open(src) as doc:
            source_pages = len(doc)
            source_blank = {i+1 for i,p in enumerate(doc) if not p.get_text().strip() and not p.get_images() and not p.get_drawings()}
    blank, outside, tiny, render_errors, page_evidence = [], [], [], [], []
    texts = []
    with pymupdf.open(dst) as doc:
        count = len(doc)
        for i, page in enumerate(doc, 1):
            text = page.get_text()
            texts.append(text)
            images = len(page.get_images())
            if not text.strip() and not images and not page.get_drawings() and i not in source_blank:
                blank.append(i)
            for block in page.get_text('dict')['blocks']:
                for line in block.get('lines', []):
                    for span in line.get('spans', []):
                        if not page.rect.contains(pymupdf.Rect(span['bbox'])):
                            outside.append({'page':i,'bbox':list(span['bbox'])})
                        if span['size'] < 5:
                            tiny.append({'page':i,'size':span['size']})
            try:
                pix = page.get_pixmap(matrix=pymupdf.Matrix(0.5,0.5), alpha=False)
                page_evidence.append({'page':i,'text_chars':len(text.strip()),'images':images,'render_size':[pix.width,pix.height]})
            except Exception as exc:
                render_errors.append({'page':i,'error':type(exc).__name__})
    remaining = normalize('\n'.join(texts))
    missing = []
    for i, text in enumerate(expected_texts):
        needle = normalize(text)
        if needle and needle in remaining:
            remaining = remaining.replace(needle, '', 1)
        elif needle:
            missing.append(i)
    failed = not count or blank or outside or missing or render_errors
    return {'status':'FAIL' if failed else 'REVIEW_REQUIRED', 'visual_review':'pending',
            'source_pages':source_pages,'output_pages':count,'unexpected_blank_pages':blank,
            'missing_text_units':missing,'out_of_page_spans':outside,'tiny_text_spans':tiny,
            'render_errors':render_errors,'pages':page_evidence,
            'limitations':['Text extraction cannot prove no clipping, overlap, semantic omissions or image OCR completeness.'],
            'render_checklist':['Compare every rendered page with source', 'Inspect tables, headers, footnotes and image text',
                                'Check clipping, overlap, font substitution, pagination and reading order',
                                'Verify numbers, dates, terminology and translation meaning']}


def source_coverage_qa(src, segments):
    """Conservative token inventory; omissions block delivery, never linguistic PASS."""
    from collections import Counter
    import pymupdf
    if str(src).lower().endswith('.pdf'):
        with pymupdf.open(src) as doc:
            source = '\n'.join(p.get_text() for p in doc)
    elif str(src).lower().endswith('.docx'):
        docx_preflight(src)
        parts = []
        with ZipFile(src) as archive:
            for name in archive.namelist():
                if TEXT_PART.match(name):
                    root = etree.fromstring(archive.read(name))
                    # Preserve split runs inside words, but never concatenate
                    # adjacent paragraphs/cells into nonexistent source words.
                    for paragraph in root.iter(W+'p'):
                        texts = []
                        for t in paragraph.iter():
                            if t.tag not in (W+'t','{http://schemas.openxmlformats.org/drawingml/2006/main}t'):
                                continue
                            owner = next((a for a in t.iterancestors() if a.tag == W+'p'), None)
                            if owner is paragraph:
                                texts.append(t.text or '')
                        parts.append(''.join(texts))
        source = '\n'.join(parts)
    else:
        return {'status':'REVIEW_REQUIRED','uncollected_source_tokens':[],'method':'unsupported source inventory'}
    def tokens(text):
        return Counter(re.findall(r'[^\W\d_]+', re.sub(r'⟦/?\d+⟧','',text).casefold()))
    missing = tokens(source) - tokens('\n'.join(s.source for s in segments))
    return {'status':'FAIL' if missing else 'REVIEW_REQUIRED', 'uncollected_source_tokens':list(missing.elements()),
            'method':'alphabetic token multiset; OCR/semantic completeness not established'}
