import tempfile
import unittest
import zipfile
from pathlib import Path
from lxml import etree

N = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def fixture(path, extra=None):
    parts = {
        '[Content_Types].xml': '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        '_rels/.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'+R+'/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml': f'<workbook xmlns="{N}" xmlns:r="{R}"><sheets><sheet name="Original" sheetId="1" state="hidden" r:id="rId1"/></sheets><definedNames><definedName name="Price">Original!$D$1</definedName></definedNames><externalReferences><externalReference r:id="rId4"/></externalReferences></workbook>',
        'xl/_rels/workbook.xml.rels': '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+''.join(f'<Relationship Id="rId{i}" Type="{R}/{kind}" Target="{target}"/>' for i,kind,target in [(1,'worksheet','worksheets/sheet1.xml'),(2,'sharedStrings','sharedStrings.xml'),(3,'styles','styles.xml'),(4,'externalLink','externalLinks/externalLink1.xml')])+'</Relationships>',
        'xl/styles.xml': f'<styleSheet xmlns="{N}"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="1"><xf numFmtId="14" fontId="0" fillId="0" borderId="0"/></cellXfs></styleSheet>',
        'xl/sharedStrings.xml': f'<sst xmlns="{N}" count="3" uniqueCount="2"><si><t>Hello world</t></si><si><r><rPr><b/></rPr><t>Good </t></r><r><t>morning</t></r></si></sst>',
        'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{N}"><sheetViews><sheetView workbookViewId="0"/></sheetViews><cols><col min="1" max="8" width="20" customWidth="1"/></cols><sheetData><row r="1" hidden="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><r><rPr><i/></rPr><t>Thank </t></r><r><t>you</t></r></is></c><c r="D1" s="0"><v>45200</v></c><c r="E1" t="str"><f>IF(1,"Formula text","")</f><v>Formula text</v></c><c r="F1" t="inlineStr"><is><t>SKU-123</t></is></c><c r="G1" t="s"><v>0</v></c></row></sheetData><mergeCells count="1"><mergeCell ref="A2:B2"/></mergeCells><pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/></worksheet>',
        'xl/externalLinks/externalLink1.xml': f'<externalLink xmlns="{N}" xmlns:r="{R}"><externalBook r:id="rId1"><sheetNames><sheetName val="Remote"/></sheetNames></externalBook></externalLink>',
        'xl/externalLinks/_rels/externalLink1.xml.rels': f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{R}/externalLinkPath" Target="file:///not-accessed.xlsx" TargetMode="External"/></Relationships>',
    }
    parts.update(extra or {})
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return parts


def translate(segments, progress):
    for s in segments:
        s.result = s.source.replace('Hello world', 'Привет мир').replace('Good ', 'Доброе ').replace('morning', 'утро').replace('Thank ', 'Спасибо ').replace('you', 'вам')
    progress(len(segments), len(segments))


class XlsxTests(unittest.TestCase):
    def test_text_only_roundtrip(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'in.xlsx', Path(d)/'out.xlsx'
            original = fixture(src)
            before = src.read_bytes()
            events = []
            segments = x.translate_xlsx(str(src), str(dst), translate, lambda a,b: events.append((a,b)))
            self.assertEqual(len(segments), 3)
            self.assertTrue(all(s.notes for s in segments))
            self.assertEqual(src.read_bytes(), before)
            self.assertEqual(events[-1], (3,3))
            with zipfile.ZipFile(dst) as z:
                for name, data in original.items():
                    if name not in ('xl/sharedStrings.xml', 'xl/worksheets/sheet1.xml'):
                        self.assertEqual(z.read(name), data.encode())
                sheet = etree.fromstring(z.read('xl/worksheets/sheet1.xml'))
                self.assertEqual(sheet.find(f'.//{{{N}}}f').text, 'IF(1,"Formula text","")')
                self.assertIn('SKU-123', z.read('xl/worksheets/sheet1.xml').decode())
                self.assertIn('Привет мир', z.read('xl/sharedStrings.xml').decode())
                # Everything other than permitted t values is structurally identical.
                for name in ('xl/sharedStrings.xml','xl/worksheets/sheet1.xml'):
                    a,b = etree.fromstring(original[name].encode()), etree.fromstring(z.read(name))
                    for root in (a,b):
                        for t in root.iter(f'{{{N}}}t'):
                            t.text = 'TEXT'
                    self.assertEqual(etree.tostring(a), etree.tostring(b))


    def test_fail_closed_results_and_atomic_destination(self):
        import xlsx_translate as x
        for mode in ('empty', 'unchanged', 'markers', 'outside', 'duplicate', 'source'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                src, dst = Path(d)/'in.xlsx', Path(d)/'out.xlsx'
                fixture(src)
                original = src.read_bytes()
                dst.write_bytes(b'previous result')
                def bad(segments, progress):
                    translate(segments, progress)
                    rich = next(s for s in segments if '⟦' in s.source)
                    if mode == 'empty': rich.result = ''
                    if mode == 'unchanged': rich.result = rich.source
                    if mode == 'markers': rich.result = 'No markers'
                    if mode == 'outside': rich.result += ' outside'
                    if mode == 'duplicate': rich.result += rich.result
                    if mode == 'source': rich.source = 'mutated'
                with self.assertRaises(x.XlsxTranslationError):
                    x.translate_xlsx(str(src), str(dst), bad)
                self.assertEqual(dst.read_bytes(), b'previous result')
                self.assertEqual(src.read_bytes(), original)
                self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ['in.xlsx','out.xlsx'])

    def test_unsafe_and_unsupported_packages(self):
        import xlsx_translate as x
        cases = {
            'path': {'../evil.xml':'<x/>'},
            'absolute': {'/evil.xml':'<x/>'},
            'backslash': {'bad\\evil.xml':'<x/>'},
            'entity': {'custom.xml':'<!DOCTYPE a [<!ENTITY e SYSTEM "file:///etc/passwd">]><a>&e;</a>'},
            'expansion': {'large.bin': 'a'*100000},
            'comments': {'xl/comments1.xml': f'<comments xmlns="{N}"><commentList/></comments>'},
            'drawing': {'xl/drawings/drawing1.xml':'<x/>'},
            'macro': {'xl/vbaProject.bin':'blocked'},
            'disguised_comment': {'xl/unusual.xml': f'<comments xmlns="{N}"><commentList><comment ref="A1" authorId="0"><text><t>Hello</t></text></comment></commentList></comments>'},
            'disguised_drawing': {'xl/unusual.xml':'<a:txBody xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>Hello</a:t></a:r></a:p></a:txBody>'},
        }
        for label, extra in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as d:
                src, dst = Path(d)/'in.xlsx', Path(d)/'out.xlsx'
                fixture(src, extra)
                def never(*args): self.fail('translator called for unsafe input')
                with self.assertRaises(x.XlsxTranslationError):
                    x.translate_xlsx(str(src), str(dst), never)
                self.assertFalse(dst.exists())

    def test_duplicate_and_encrypted_zip(self):
        import xlsx_translate as x
        import warnings
        import struct
        for mode in ('duplicate','encrypted'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                src, dst = Path(d)/'in.xlsx', Path(d)/'out.xlsx'
                fixture(src)
                if mode == 'duplicate':
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore', UserWarning)
                        with zipfile.ZipFile(src, 'a') as z: z.writestr('xl/workbook.xml','<x/>')
                else:
                    data = bytearray(src.read_bytes())
                    pos = data.index(b'PK\x01\x02')
                    flags = struct.unpack_from('<H', data, pos+8)[0]
                    struct.pack_into('<H',data,pos+8,flags|1)
                    src.write_bytes(data)
                with self.assertRaises(x.XlsxTranslationError):
                    x.translate_xlsx(str(src), str(dst), translate)
                self.assertFalse(dst.exists())

    def test_formula_shared_cache_never_translated(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'in.xlsx', Path(d)/'out.xlsx'
            parts = fixture(src)
            parts['xl/worksheets/sheet1.xml'] = parts['xl/worksheets/sheet1.xml'].replace('<c r="A1" t="s"><v>0</v>', '<c r="A1" t="s"><f>CONCAT("Hello"," world")</f><v>0</v>')
            fixture(src, parts)
            segments = x.translate_xlsx(str(src),str(dst),translate)
            self.assertFalse(any('Hello world' in s.source for s in segments))
            with zipfile.ZipFile(dst) as z:
                self.assertIn(b'Hello world',z.read('xl/sharedStrings.xml'))

    def test_same_source_and_xlsm_rejected(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)/'in.xlsx'
            fixture(src)
            for dst in (src,Path(d)/'out.xlsm'):
                with self.assertRaises(x.XlsxTranslationError):
                    x.translate_xlsx(str(src),str(dst),translate)


    def test_zip_resource_limits(self):
        import xlsx_translate as x
        from unittest.mock import patch
        for setting, value in [('MAX_ENTRIES',2),('MAX_ENTRY',10),('MAX_TOTAL',100)]:
            with self.subTest(limit=setting), tempfile.TemporaryDirectory() as d:
                src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
                fixture(src)
                with patch.object(x,setting,value), self.assertRaises(x.XlsxTranslationError):
                    x.translate_xlsx(str(src),str(dst),translate)
                self.assertFalse(dst.exists())

    def test_reject_nonstandard_shared_string_part(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
            parts = fixture(src)
            parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace('Target="sharedStrings.xml"','Target="differentStrings.xml"')
            parts['xl/differentStrings.xml'] = parts['xl/sharedStrings.xml']
            fixture(src,parts)
            with self.assertRaises(x.XlsxTranslationError):
                x.translate_xlsx(str(src),str(dst),translate)
            self.assertFalse(dst.exists())

    def test_prose_with_numbers_and_identifiers(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
            parts = fixture(src)
            parts['xl/sharedStrings.xml'] = parts['xl/sharedStrings.xml'].replace('Hello world','Delivery within 12 days')
            fixture(src,parts)
            def tr(segments,progress):
                translate(segments,progress)
                for s in segments:
                    s.result = s.result.replace('Delivery within 12 days','Доставка в течение 12 дней')
            segments = x.translate_xlsx(str(src),str(dst),tr)
            self.assertTrue(any('Delivery within 12 days' == s.source for s in segments))
            with zipfile.ZipFile(dst) as z:
                self.assertIn('Доставка в течение 12 дней',z.read('xl/sharedStrings.xml').decode())
            dst.unlink()
            def bad(segments,progress):
                tr(segments,progress)
                for s in segments: s.result = s.result.replace('12','21')
            with self.assertRaises(x.XlsxTranslationError):
                x.translate_xlsx(str(src),str(dst),bad)
            self.assertFalse(dst.exists())


    def test_xml_document_siblings_not_silently_removed(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
            parts = fixture(src)
            parts['xl/sharedStrings.xml'] = '<?preserve original?>'+parts['xl/sharedStrings.xml']+'<!--keep-->'
            fixture(src,parts)
            with self.assertRaises(x.XlsxTranslationError):
                x.translate_xlsx(str(src),str(dst),translate)
            self.assertFalse(dst.exists())

    def test_protected_structure_guard_rejects_serialization_damage(self):
        import xlsx_translate as x
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
            fixture(src)
            real = x._patch_xml
            def damage(data, edits):
                return real(data, edits).replace(b'hidden="1"', b'hidden="0"')
            with patch.object(x,'_patch_xml',damage), self.assertRaises(x.XlsxTranslationError):
                x.translate_xlsx(str(src),str(dst),translate)
            self.assertFalse(dst.exists())

    def test_raw_cell_types_preserved(self):
        import xlsx_translate as x
        with tempfile.TemporaryDirectory() as d:
            src,dst = Path(d)/'in.xlsx',Path(d)/'out.xlsx'
            parts = fixture(src)
            cells = '<c r="H1" t="b"><v>1</v></c><c r="I1" t="d"><v>2026-11-10T00:00:00Z</v></c><c r="J1" t="e"><v>#VALUE!</v></c><c r="K1" t="n"><v>123.456</v></c>'
            parts['xl/worksheets/sheet1.xml'] = parts['xl/worksheets/sheet1.xml'].replace('</row>',cells+'</row>')
            fixture(src,parts)
            x.translate_xlsx(str(src),str(dst),translate)
            with zipfile.ZipFile(dst) as z:
                root = etree.fromstring(z.read('xl/worksheets/sheet1.xml'))
                before = etree.fromstring(parts['xl/worksheets/sheet1.xml'].encode())
                for coord in ('D1','E1','F1','H1','I1','J1','K1'):
                    a = before.find(f'.//{{{N}}}c[@r="{coord}"]')
                    b = root.find(f'.//{{{N}}}c[@r="{coord}"]')
                    self.assertEqual(etree.tostring(a),etree.tostring(b))


if __name__ == '__main__':
    unittest.main()
