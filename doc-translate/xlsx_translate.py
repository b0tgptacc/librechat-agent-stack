"""Fail-closed, text-only XLSX translation. No recalculation or layout changes.

Shared strings are translated once with all referring cell coordinates in notes.
Rich text uses the existing Segment marker contract. A visual/print check is
still required: preserving layout settings does not guarantee translated fit.
"""
import copy
import os
import re
import tempfile
import zipfile
from xml.parsers import expat
from xml.sax.saxutils import escape
from pathlib import Path, PurePosixPath

from lxml import etree
from docx_translate import Segment

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
Q = lambda local: '{' + NS + '}' + local
MAX_ENTRIES = 4096
MAX_ENTRY = 32 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
MAX_RATIO = 200
MARKER = re.compile(r'⟦(\d+)⟧(.*?)⟦/\1⟧', re.S)


class XlsxTranslationError(ValueError):
    """Unsafe, unsupported, or incompletely translated workbook; no output."""


def _xml(data):
    parser = etree.XMLParser(resolve_entities=False, load_dtd=False,
                             no_network=True, huge_tree=False, remove_blank_text=False)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise XlsxTranslationError('Invalid or unsafe XML') from exc
    if root.getprevious() is not None or root.getnext() is not None:
        raise XlsxTranslationError('XML document-level siblings unsupported')
    if root.getroottree().docinfo.doctype or any(isinstance(n, etree._Entity) for n in root.iter()):
        raise XlsxTranslationError('DTD/entities are unsupported')
    return root


def _read(path):
    data, infos = {}, []
    try:
        with zipfile.ZipFile(path) as z:
            entries = z.infolist()
            if len(entries) > MAX_ENTRIES:
                raise XlsxTranslationError('ZIP entry limit')
            total = 0
            seen = set()
            for info in entries:
                name = info.filename
                p = PurePosixPath(name)
                if (name in data or name.casefold() in seen or '\\' in name or ':' in name
                        or '\x00' in name or p.is_absolute() or '..' in p.parts
                        or str(p) != name.rstrip('/') or info.flag_bits & 1
                        or (info.external_attr >> 16) & 0o170000 == 0o120000):
                    raise XlsxTranslationError('Unsafe/duplicate/encrypted ZIP entry')
                seen.add(name.casefold())
                total += info.file_size
                if (info.file_size > MAX_ENTRY or total > MAX_TOTAL
                        or info.file_size > MAX_RATIO * max(info.compress_size, 1)):
                    raise XlsxTranslationError('ZIP expansion limit')
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise XlsxTranslationError('Unsupported ZIP compression')
                with z.open(info) as f:
                    blob = f.read(MAX_ENTRY + 1)
                if len(blob) != info.file_size or len(blob) > MAX_ENTRY:
                    raise XlsxTranslationError('ZIP size mismatch')
                data[name] = blob
                infos.append(info)
            comment = z.comment
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise XlsxTranslationError('Invalid ZIP package') from exc
    return data, infos, comment


PROTECTED = re.compile(r'https?://[^\s<>]+|www\.[^\s<>]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\b(?:EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)\b|\b[A-Z][A-Z0-9]*[-_][A-Z0-9_-]*\d[A-Z0-9_-]*\b')


def _skip_reason(text):
    value = text.strip()
    if not value:
        return 'empty_or_whitespace'
    if not any(c.isalpha() for c in value):
        return 'nonlinguistic_numeric_or_symbols'
    if PROTECTED.fullmatch(value):
        return 'explicit_protected_identifier'
    return None


def _human(text):
    return _skip_reason(text) is None


class XlsxSegments(list):
    """List-compatible result carrying source coverage, including zero segments."""
    def __init__(self):
        super().__init__()
        self.inventory = []


def xlsx_metadata(segments):
    inventory = copy.deepcopy(getattr(segments, 'inventory', []))
    return {'status': 'translated_text_requires_review' if segments else 'no_translatable_text',
            'translated_segments': len(segments), 'inventory': inventory,
            'visual_review_required': True}


def _fingerprint(root, allowed):
    clone = copy.deepcopy(root)
    for index, node in enumerate(clone.iter()):
        if index in allowed:
            node.text = 'ALLOWED-TEXT'
    return etree.tostring(clone, method='c14n', with_comments=True)


def _pieces(source, result, count):
    if not isinstance(result, str) or not result.strip() or result == source:
        raise XlsxTranslationError('Empty or untranslated segment')
    if count == 1:
        if '⟦' in result or '⟧' in result:
            raise XlsxTranslationError('Unexpected markers')
        return [result]
    matches = list(MARKER.finditer(result))
    if (''.join(m.group(0) for m in matches) != result
            or [m.group(1) for m in matches] != [str(i) for i in range(1, count + 1)]):
        raise XlsxTranslationError('Rich text markers mismatch')
    values = [m.group(2) for m in matches]
    if any(not v.strip() or '⟦' in v or '⟧' in v for v in values):
        raise XlsxTranslationError('Empty rich text or nested markers')
    return values


def _text_spans(data):
    """Expat byte offsets + namespace QNames; never locate text by global search.

    Only a leaf t's inner XML is writable. A quote-aware code-unit scan locates
    its opening delimiter from the parser's exact start offset. Entity decoding
    and newline normalization are delegated to Expat, independently of lxml.
    """
    if data.startswith((b'\xff\xfe', b'<\x00')):
        codec, width = 'utf-16-le', 2
    elif data.startswith((b'\xfe\xff', b'\x00<')):
        codec, width = 'utf-16-be', 2
    else:
        codec, width = 'utf-8', 1
    parser = expat.ParserCreate(namespace_separator='}')
    stack, spans = [], []
    def declaration(version, encoding, standalone):
        if encoding and encoding.lower().replace('_', '-') not in ('utf-8', 'utf-16', 'utf-16le', 'utf-16be', 'utf-16-le', 'utf-16-be'):
            raise XlsxTranslationError('Unsupported text patch encoding')
    def start(name, attrs):
        if stack and stack[-1]['name'] == NS+'}t':
            raise XlsxTranslationError('Non-leaf text node unsupported')
        pos = parser.CurrentByteIndex
        quote = None
        while pos < len(data):
            unit = data[pos:pos+width]
            if unit in ("'".encode(codec), '"'.encode(codec)):
                if quote is None: quote = unit
                elif quote == unit: quote = None
            if unit == '>'.encode(codec) and quote is None:
                break
            pos += width
        stack.append({'name': name, 'start': pos+width, 'empty': data[pos-width:pos] == '/'.encode(codec), 'text': []})
    def chars(value):
        if stack: stack[-1]['text'].append(value)
    def end(name):
        item = stack.pop()
        if name == NS+'}t':
            spans.append((item['start'], item['start'] if item['empty'] else parser.CurrentByteIndex, ''.join(item['text'])))
    def markup(*args):
        if stack and stack[-1]['name'] == NS+'}t':
            raise XlsxTranslationError('Comments/PI inside text unsupported')
    def deny(*args):
        raise XlsxTranslationError('DTD/entities unsupported')
    parser.XmlDeclHandler = declaration
    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler = chars
    parser.CommentHandler = parser.ProcessingInstructionHandler = markup
    parser.StartDoctypeDeclHandler = deny
    parser.ExternalEntityRefHandler = deny
    try:
        parser.Parse(data, True)
    except (expat.ExpatError, UnicodeError) as exc:
        raise XlsxTranslationError('Unsafe text span parse') from exc
    return spans, codec


def _patch_xml(data, edits):
    chunks, position = [], 0
    for start, end, replacement in edits:
        if not position <= start <= end <= len(data):
            raise XlsxTranslationError('Overlapping text spans')
        chunks.extend((data[position:start], replacement))
        position = end
    chunks.append(data[position:])
    return b''.join(chunks)


def _verify_protected_bytes(before, after, edits):
    a = b = 0
    for start, end, replacement in edits:
        length = start-a
        if before[a:start] != after[b:b+length] or after[b+length:b+length+len(replacement)] != replacement:
            raise XlsxTranslationError('Protected XML bytes changed')
        a, b = end, b+length+len(replacement)
    if before[a:] != after[b:]:
        raise XlsxTranslationError('Protected XML bytes changed')


def translate_xlsx(src: str, dst: str, translator, progress=lambda done, total: None) -> list:
    """Populate Segment.result through translator(segments, progress), validate, publish.

    No output is published on rejection; existing destination is left untouched.
    Only transitional, non-macro XLSX cell strings are supported. Comments,
    drawing/chart text, phonetic strings and signed packages fail closed.
    """
    source, target = Path(src), Path(dst)
    if source.suffix.lower() != '.xlsx' or target.suffix.lower() != '.xlsx':
        raise XlsxTranslationError('Only .xlsx is supported')
    if source.resolve() == target.resolve() or (target.exists() and os.path.samefile(source, target)):
        raise XlsxTranslationError('Source and output must differ')
    data, infos, comment = _read(source)
    roots = {name: _xml(blob) for name, blob in data.items()
             if name.endswith(('.xml', '.rels'))}
    required = ('[Content_Types].xml', 'xl/workbook.xml', '_rels/.rels', 'xl/_rels/workbook.xml.rels')
    if any(n not in roots for n in required) or roots['xl/workbook.xml'].tag != Q('workbook'):
        raise XlsxTranslationError('Unsupported workbook structure')
    for name, blob in data.items():
        lower = name.lower()
        if (any(token in lower for token in ('comments', 'drawings/', 'charts/', 'vbaproject', '_xmlsignatures/', 'activex/', 'embeddings/'))
                or (name == '[Content_Types].xml' and (b'macroEnabled' in blob or b'vbaProject' in blob))):
            raise XlsxTranslationError('Unsupported comments/drawings/macros/active or signed content: ' + name)
    for name, root in roots.items():
        for node in root.iter():
            if not isinstance(node.tag, str):
                continue
            tag = etree.QName(node)
            if (tag.localname in ('comments', 'threadedComments', 'comment', 'rPh', 'oleObject', 'oleObjects', 'control', 'controls', 'ocx', 'objectPr')
                    or (tag.localname == 't' and tag.namespace != NS)
                    or (tag.localname == 'Relationship' and any(
                        token in node.get('Type', '').lower()
                        for token in ('comments', 'drawing', 'chart', 'vba', 'signature', 'oleobject', 'activex', '/package', '/control')))
                    or (tag.localname in ('Override', 'Default') and any(
                        token in node.get('ContentType', '').lower()
                        for token in ('comments', 'drawing', 'chart', 'macroenabled', 'vbaproject', 'oleobject', 'activex', 'embedded', 'vnd.ms-office.control', 'vnd.openxmlformats-officedocument.package')))):
                raise XlsxTranslationError('Unsupported text/active content: ' + name)
    workbook_rels = roots['xl/_rels/workbook.xml.rels']
    for rel in workbook_rels:
        kind = rel.get('Type', '').rsplit('/', 1)[-1]
        location = rel.get('Target', '')
        if kind == 'sharedStrings' and (location not in ('sharedStrings.xml', '/xl/sharedStrings.xml')
                                        or rel.get('TargetMode') == 'External'):
            raise XlsxTranslationError('Unsupported shared string part location')
        if kind == 'worksheet' and (not re.fullmatch(r'(?:/xl/)?worksheets/[^/]+\.xml', location)
                                   or rel.get('TargetMode') == 'External'):
            raise XlsxTranslationError('Unsupported worksheet part location')
    sst = roots.get('xl/sharedStrings.xml')
    if sst is not None and (sst.tag != Q('sst') or any(child.tag != Q('si') for child in sst)):
        raise XlsxTranslationError('Invalid shared string QName structure')
    shared = list(sst) if sst is not None else []
    refs, blocked, candidates = {}, set(), []
    excluded_cells = []
    for name, root in roots.items():
        if not name.startswith('xl/worksheets/') or not name.endswith('.xml'):
            continue
        if root.tag != Q('worksheet'):
            raise XlsxTranslationError('Unsupported worksheet')
        for cell in root.iter(Q('c')):
            coord = cell.get('r')
            if not coord or not re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]*', coord):
                raise XlsxTranslationError('Missing/invalid cell coordinate')
            location = name + '!' + coord
            if cell.get('t') == 's':
                try:
                    index = int(cell.findtext(Q('v')))
                    if index < 0 or index >= len(shared):
                        raise ValueError()
                except (ValueError, TypeError) as exc:
                    raise XlsxTranslationError('Invalid shared string reference') from exc
                refs.setdefault(index, []).append(location)
                if cell.find(Q('f')) is not None:
                    blocked.add(index)
            elif cell.get('t') == 'inlineStr' and cell.find(Q('f')) is None:
                inline = cell.find(Q('is'))
                if inline is None:
                    raise XlsxTranslationError('Missing inline string')
                candidates.append((name, inline, [location]))
            else:
                excluded_cells.append({'part': name, 'locations': [location], 'source': cell.findtext(Q('v')) or '',
                                       'status': 'skipped', 'reason': 'formula_or_cached_value' if cell.find(Q('f')) is not None or cell.get('t') == 'str' else 'non_text_cell'})
    for index, locations in refs.items():
        if index not in blocked:
            candidates.append(('xl/sharedStrings.xml', shared[index], locations))
    segments, bindings, allowed = XlsxSegments(), [], {}
    segments.inventory.extend(excluded_cells)
    for index, container in enumerate(shared):
        if index in blocked or index not in refs:
            segments.inventory.append({'part': 'xl/sharedStrings.xml', 'locations': refs.get(index, []), 'source': ''.join(container.itertext()), 'status': 'skipped', 'reason': 'formula_shared_cache' if index in blocked else 'unreferenced_shared_string'})
    for name, container, locations in candidates:
        if container.find('.//' + Q('rPh')) is not None:
            raise XlsxTranslationError('Unsupported phonetic text')
        nodes = list(container.iter(Q('t')))
        full = ''.join(t.text or '' for t in nodes)
        reason = _skip_reason(full)
        segments.inventory.append({'part': name, 'locations': locations, 'source': full,
                                   'status': 'skipped' if reason else 'selected', 'reason': reason})
        if reason:
            continue
        if '⟦' in full or '⟧' in full:
            raise XlsxTranslationError('Reserved markers in source')
        nodes = [t for t in nodes if _human(t.text or '')]
        if not nodes:
            segments.inventory[-1].update(status='skipped', reason='protected_runs_only')
            continue
        text = nodes[0].text if len(nodes) == 1 else ''.join(f'⟦{i}⟧{t.text}⟦/{i}⟧' for i,t in enumerate(nodes,1))
        segment = Segment(len(segments)+1, [], text)
        # Bind immutable writer inputs, not the loop variables or mutable Segment.
        segment.result_validator = lambda result, source=text, count=len(nodes): _pieces(source, result, count)
        segment.notes.extend(locations + ['Layout settings preserved; visual/print fit check required.'])
        segments.append(segment)
        bindings.append((segment, text, nodes))
        indices = {node: i for i,node in enumerate(roots[name].iter())}
        allowed.setdefault(name, set()).update(indices[t] for t in nodes)
    before = {name: _fingerprint(roots[name], indices) for name,indices in allowed.items()}
    span_maps = {}
    for name in allowed:
        spans, codec = _text_spans(data[name])
        nodes = list(roots[name].iter(Q('t')))
        if len(spans) != len(nodes) or any(text != (node.text or '') for node, (_, _, text) in zip(nodes, spans)):
            raise XlsxTranslationError('XML unescaped text mismatch')
        span_maps[name] = (dict(zip(nodes, spans)), codec)
    translator(segments, progress)
    if len(segments) != len(bindings) or any(s is not b[0] for s,b in zip(segments,bindings)):
        raise XlsxTranslationError('Translator changed segment list')
    for segment, original, nodes in bindings:
        if segment.source != original:
            raise XlsxTranslationError('Translator changed source')
        values = _pieces(original, segment.result, len(nodes))
        if PROTECTED.findall(''.join(n.text or '' for n in nodes)) != PROTECTED.findall(''.join(values)):
            raise XlsxTranslationError('Protected identifier changed')
        from numeric_qa import compare_numeric
        if compare_numeric(''.join(n.text or '' for n in nodes), ''.join(values))['status'] == 'FAIL':
            raise XlsxTranslationError('Numeric/identifier tokens changed')
        for node, value in zip(nodes, values):
            node.text = value
    output = dict(data)
    for name, indices in allowed.items():
        spans, codec = span_maps[name]
        edits = []
        for index, node in enumerate(roots[name].iter()):
            if index in indices:
                start, end, original = spans[node]
                edits.append((start, end, escape(node.text).replace('\r', '&#13;').encode(codec)))
        edits.sort()
        output[name] = _patch_xml(data[name], edits)
        _verify_protected_bytes(data[name], output[name], edits)
        parsed = _xml(output[name])
        if [n.text for n in parsed.iter(Q('t'))] != [n.text for n in roots[name].iter(Q('t'))]:
            raise XlsxTranslationError('Final translated text mismatch')
        if _fingerprint(parsed, indices) != before[name]:
            raise XlsxTranslationError('Protected XML structure changed')
    temp = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.xlsx-', suffix='.tmp', dir=target.parent, delete=False) as f:
            temp = Path(f.name)
        with zipfile.ZipFile(temp, 'w') as z:
            z.comment = comment
            for info in infos:
                z.writestr(info, output[info.filename])
        verified, _, _ = _read(temp)
        if verified != output or any(verified[n] != blob for n,blob in data.items() if n not in allowed):
            raise XlsxTranslationError('Protected package bytes changed')
        with open(temp, 'rb') as f:
            os.fsync(f.fileno())
        os.replace(temp, target)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return segments
