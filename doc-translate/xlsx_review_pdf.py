"""Opt-in static cell review, never an XLSX layout reconstruction.

No workbook writes, recalculation, model calls, network, or active PDF content.
The existing translator's validation is reached with an aborting callback, before
any translation/output. This adapter can be replaced by a shared public preflight
when available; do not weaken it to an independent ZIP/XML validator.
"""
import hashlib
import json
import os
from pathlib import Path
import tempfile

import pymupdf as fitz
from xlsx_translate import Q, _read, _xml, translate_xlsx, XlsxTranslationError

WARNING = 'printable cell review, not original sheet layout'
LIMITATIONS = ('All stored cells, including hidden-in-source content, are listed. '
               'Blank unstored cells are not expanded. Rich-text styling, sheet geometry, '
               'print areas and numeric display formats are not reproduced. Raw numeric '
               'values are not interpreted as dates. Formulas are not recalculated; caches '
               'may be stale or absent. External references are not fetched. Line wraps '
               'are added for readability; exact parsed values are attached in cell-review.json. '
               'This is not proof that the canonical workbook prints without clipping.')


def generate_xlsx_review_pdf(src, dst, *, max_cells=10000, max_rows=10000,
                             max_text_chars=1000000, max_pages=500):
    """Return JSON-serializable report; atomically publish a separate review PDF.

    Suggested filename: <translated-stem>.printable-cell-review.pdf.
    Raises XlsxTranslationError on unsafe input, missing glyphs, or exceeded limits;
    no partial/truncated review is published. Source bytes are never modified.
    """
    src, dst = Path(src), Path(dst)
    if src.suffix.lower() != '.xlsx' or dst.suffix.lower() != '.pdf':
        raise XlsxTranslationError('Expected .xlsx input and separate .pdf output')
    if src.resolve() == dst.resolve() or (dst.exists() and os.path.samefile(src, dst)):
        raise XlsxTranslationError('Source and output must differ')
    with src.open('rb') as stream:
        original = stream.read(32 * 1024 * 1024 + 1)
    if len(original) > 32 * 1024 * 1024:
        raise XlsxTranslationError('Review input size limit')
    with tempfile.TemporaryDirectory(prefix='xlsx-review-') as scratch:
        snapshot = Path(scratch)/'snapshot.xlsx'
        snapshot.write_bytes(original)
        class Validated(Exception):
            pass
        def stop_before_translation(*args):
            raise Validated()
        try:
            translate_xlsx(str(snapshot), str(Path(scratch)/'unused.xlsx'), stop_before_translation)
        except Validated:
            pass
        else:
            raise XlsxTranslationError('Preflight did not reach validation boundary')
        data, _, _ = _read(snapshot)
    roots = {n: _xml(b) for n, b in data.items() if n.endswith(('.xml', '.rels'))}
    rels = {r.get('Id'): r.get('Target') for r in roots['xl/_rels/workbook.xml.rels']}
    strings = roots.get('xl/sharedStrings.xml', [])
    cells, sections = [], []
    row_count = text_count = 0
    for value, ceiling in ((max_cells, 10000), (max_rows, 10000),
                           (max_text_chars, 1000000), (max_pages, 500)):
        if not isinstance(value, int) or not 0 <= value <= ceiling:
            raise XlsxTranslationError('Invalid review limit')
    styles = roots.get('xl/styles.xml')
    xfs = list(styles.find(Q('cellXfs'))) if styles is not None and styles.find(Q('cellXfs')) is not None else []
    for sheet in roots['xl/workbook.xml'].findall(Q('sheets')+'/'+Q('sheet')):
        target = rels.get(sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'))
        part = target.lstrip('/') if target and target.startswith('/') else 'xl/'+(target or '')
        if part not in roots or roots[part].tag != Q('worksheet'):
            raise XlsxTranslationError('Missing sheet part')
        root = roots[part]
        hidden_columns = bytearray(16385)
        for column in root.findall(Q('cols')+'/'+Q('col')):
            if column.get('hidden') in ('1', 'true'):
                try:
                    first, last = int(column.get('min')), int(column.get('max'))
                except (TypeError, ValueError):
                    raise XlsxTranslationError('Invalid hidden column range') from None
                if not 1 <= first <= last <= 16384:
                    raise XlsxTranslationError('Invalid hidden column range')
                hidden_columns[first:last+1] = b'\x01' * (last-first+1)
        section = {'sheet': sheet.get('name', ''), 'state': sheet.get('state', 'visible'),
                   'hidden_rows': [row.get('r', '[unspecified]') for row in root.findall(Q('sheetData')+'/'+Q('row')) if row.get('hidden') in ('1', 'true')],
                   'merges': [m.get('ref', '') for m in root.iter(Q('mergeCell'))]}
        sections.append(section)
        for row in root.findall(Q('sheetData')+'/'+Q('row')):
            row_count += 1
            if row_count > max_rows:
                raise XlsxTranslationError('Review row limit')
            for cell in row.findall(Q('c')):
                if len(cells) >= max_cells:
                    raise XlsxTranslationError('Review cell limit')
                typ = cell.get('t', 'n')
                raw = cell.findtext(Q('v'))
                value = raw
                if typ == 's':
                    value = ''.join(t.text or '' for t in strings[int(raw)].iter(Q('t')))
                elif typ == 'inlineStr':
                    value = ''.join(t.text or '' for t in cell.iter(Q('t')))
                formula = cell.find(Q('f'))
                text_count += len(value or '') + len(raw or '') + (len(formula.text or '') if formula is not None else 0)
                if text_count > max_text_chars:
                    raise XlsxTranslationError('Review text limit')
                style_id = cell.get('s', '0')
                fmt = xfs[int(style_id)].get('numFmtId', '0') if style_id.isdigit() and int(style_id) < len(xfs) else 'unknown'
                column_index = 0
                for letter in cell.get('r', ''):
                    if not 'A' <= letter <= 'Z':
                        break
                    column_index = column_index * 26 + ord(letter) - ord('A') + 1
                if not 1 <= column_index <= 16384:
                    raise XlsxTranslationError('Invalid cell column')
                cells.append({'sheet': section['sheet'], 'sheet_state': section['state'],
                              'column_hidden': bool(hidden_columns[column_index]),
                              'coordinate': cell.get('r'), 'row_hidden': row.get('hidden') in ('1', 'true'),
                              'type': typ, 'style_id': style_id, 'numFmtId': fmt,
                              'value': value, 'raw_v': raw,
                              'formula': None if formula is None else (formula.text or ''),
                              'formula_attributes': {} if formula is None else dict(formula.attrib)})
    report = {'kind': WARNING, 'warning': LIMITATIONS, 'source_sha256': hashlib.sha256(original).hexdigest(),
              'source_bytes': len(original), 'sheets': sections, 'cells': cells,
              'source_unchanged': True, 'canonical_print_fit_verified': False,
              'filename': dst.name, 'font_size_pt': 11}
    fonts = [fitz.Font(fontfile='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
             fitz.Font(fontfile='/usr/share/fonts/truetype/wqy/wqy-microhei.ttc')]
    doc = fitz.open()
    page = None
    y = 0
    glyphs = {}
    context = ''
    def emit(text):
        nonlocal page, y
        # Fixed 11pt, character-aware wrap: even unbroken long cells paginate.
        line = []
        width = 0
        def flush():
            nonlocal page, y, line, width
            if page is None or y > 790:
                if len(doc) >= max_pages:
                    raise XlsxTranslationError('Review page limit')
                page = doc.new_page(width=595, height=842)
                y = 46
                if len(doc) > 1:
                    emit('printable cell review | continuation')
                    emit(context)
            writer = fitz.TextWriter(page.rect)
            x = 36
            for ch, font, advance in line:
                writer.append((x, y), ch, font=font, fontsize=11)
                x += advance
            writer.write_text(page)
            y += 17
            line, width = [], 0
        for ch in str(text).replace('\r\n', '\n').replace('\r', '\n').expandtabs(4):
            if ch == '\n':
                flush()
                continue
            if ch not in glyphs:
                font = next((f for f in fonts if f.has_glyph(ord(ch))), None)
                if font is None:
                    raise XlsxTranslationError('Unsupported review glyph U+%04X' % ord(ch))
                glyphs[ch] = (font, font.text_length(ch, fontsize=11))
            font, advance = glyphs[ch]
            if width + advance > 523:
                flush()
            line.append((ch, font, advance))
            width += advance
        flush()
    try:
        emit(WARNING)
        emit(LIMITATIONS)
        emit('Source SHA256: '+report['source_sha256'])
        for section in sections:
            context = section['sheet']
            if len(context) > 31:
                raise XlsxTranslationError('Invalid sheet name length')
            emit('Sheet: '+section['sheet']+' | '+('hidden-in-source ('+section['state']+')' if section['state']!='visible' else 'visible'))
            emit('Merged ranges (not reconstructed): '+(', '.join(section['merges']) or 'none'))
            for row_id in section['hidden_rows']:
                emit('Row '+row_id+' hidden-in-source (including empty stored rows)')
            for cell in cells:
                if cell['sheet'] != section['sheet']:
                    continue
                context = section['sheet']+'!'+cell['coordinate']
                emit('Cell '+cell['coordinate']+' | '+('row hidden-in-source' if cell['row_hidden'] else 'row visible')+' | '+('column hidden-in-source' if cell['column_hidden'] else 'column visible'))
                emit('type='+cell['type']+'; style='+cell['style_id']+'; numFmtId='+cell['numFmtId']+' (not formatted)')
                if cell['formula'] is not None:
                    emit('formula (stored, not recalculated): '+cell['formula'])
                    emit('formula attributes: '+json.dumps(cell['formula_attributes'], ensure_ascii=False))
                    emit('cached value (may be stale): '+(cell['value'] if cell['value'] is not None else '[absent]'))
                    emit('raw cached v: '+(cell['raw_v'] if cell['raw_v'] is not None else '[absent]'))
                else:
                    emit('text value:' if cell['type'] in ('s', 'inlineStr', 'str') else 'raw value:')
                    emit(cell['value'] if cell['value'] is not None else '[absent]')
        report['pages'] = len(doc)
        doc.set_metadata({'title': WARNING, 'subject': LIMITATIONS, 'keywords': 'source_sha256='+report['source_sha256'], 'creator': 'xlsx_review_pdf; static cell review'})
        doc.embfile_add('cell-review.json', json.dumps(report, ensure_ascii=False, indent=2).encode('utf-8'), filename='cell-review.json', desc='Exact parsed cell strings and provenance; no executable content')
        with tempfile.NamedTemporaryFile(prefix='.cell-review-', suffix='.pdf', dir=dst.parent, delete=False) as tmp:
            temp = Path(tmp.name)
        try:
            doc.save(temp, garbage=4, deflate=True)
            os.replace(temp, dst)
        finally:
            temp.unlink(missing_ok=True)
    finally:
        doc.close()
    return report
