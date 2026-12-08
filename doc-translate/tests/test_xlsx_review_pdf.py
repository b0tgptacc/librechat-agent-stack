import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
import fitz
from test_xlsx_translation import fixture, N


class ReviewTests(unittest.TestCase):
    def test_readable_review_retains_cells_and_source(self):
        self.assertIsNotNone(importlib.util.find_spec('xlsx_review_pdf'), 'review generator missing')
        from xlsx_review_pdf import generate_xlsx_review_pdf
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'translated.xlsx', Path(d)/'translated.printable-cell-review.pdf'
            parts = fixture(src)
            long = ' '.join('Строка%04d: Проверка длинного русского текста 中文 日本語 한국어.' % i for i in range(160))
            sheet = parts['xl/worksheets/sheet1.xml'].replace('width="20"', 'width="2"')
            sheet = sheet.replace('</sheetData>', '<row r="2"><c r="A2" t="inlineStr"><is><t>'+long+'</t></is></c></row></sheetData>')
            fixture(src, {'xl/worksheets/sheet1.xml': sheet})
            before = src.read_bytes()
            report = generate_xlsx_review_pdf(src, dst)
            self.assertEqual(before, src.read_bytes())
            self.assertEqual(report['source_sha256'], hashlib.sha256(before).hexdigest())
            doc = fitz.open(dst)
            text = ''.join(p.get_text() for p in doc)
            for token in ['printable cell review, not original sheet layout', 'Original', 'A2', 'hidden-in-source', '45200', 'raw value', 'IF(1,"Formula text","")', 'cached value', 'Good morning', 'Thank you', 'A2:B2', 'Строка0159', '中文', '日本語', '한국어']:
                self.assertIn(token, text)
            self.assertGreater(len(doc), 3)
            content_only = text.replace('printable cell review | continuation\n', '').replace('Original!A2\n', '')
            self.assertIn(''.join(long.split()), ''.join(content_only.split()))
            for continuation in list(doc)[1:]:
                self.assertIn('Original!A2', continuation.get_text())
                self.assertIn('printable cell review', continuation.get_text())
            payload = json.loads(doc.embfile_get('cell-review.json'))
            self.assertEqual(next(c for c in payload['cells'] if c['coordinate']=='A2')['value'], long)
            self.assertEqual(payload['source_sha256'], report['source_sha256'])
            for page in doc:
                pix = page.get_pixmap(matrix=fitz.Matrix(1,1))
                self.assertGreater(len(pix.samples), 1000)
                for block in page.get_text('dict')['blocks']:
                    for line in block.get('lines', []):
                        for span in line['spans']:
                            self.assertGreaterEqual(span['size'], 10.9)
                            self.assertGreaterEqual(span['bbox'][0], 25)
                            self.assertLessEqual(span['bbox'][2], page.rect.width-25)
                            self.assertLessEqual(span['bbox'][3], page.rect.height-25)
            artifact = os.environ.get('REVIEW_ARTIFACT_DIR')
            if artifact:
                out = Path(artifact); out.mkdir(exist_ok=True)
                (out/src.name).write_bytes(before)
                (out/dst.name).write_bytes(dst.read_bytes())
                (out/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
                for i, page in enumerate(doc):
                    page.get_pixmap(matrix=fitz.Matrix(1,1)).save(out/f'page-{i+1:03d}.png')

    def test_empty_hidden_rows_are_explicit(self):
        from xlsx_review_pdf import generate_xlsx_review_pdf
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'in.xlsx', Path(d)/'out.pdf'
            parts = fixture(src)
            sheet = parts['xl/worksheets/sheet1.xml'].replace('</sheetData>', '<row r="9" hidden="1"/></sheetData>')
            fixture(src, {'xl/worksheets/sheet1.xml': sheet})
            generate_xlsx_review_pdf(src, dst)
            with fitz.open(dst) as doc:
                self.assertIn('Row 9 hidden-in-source', ''.join(p.get_text() for p in doc))

    def test_limits_reject_without_partial_output(self):
        from xlsx_review_pdf import generate_xlsx_review_pdf
        from xlsx_translate import XlsxTranslationError
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'in.xlsx', Path(d)/'out.pdf'
            fixture(src)
            for limits in ({'max_cells': 1}, {'max_rows': 0}, {'max_text_chars': 10}, {'max_pages': 0}):
                dst.write_bytes(b'previous')
                with self.subTest(limits=limits), self.assertRaises(XlsxTranslationError):
                    generate_xlsx_review_pdf(src, dst, **limits)
                self.assertEqual(dst.read_bytes(), b'previous')

    def test_existing_preflight_rejects_unsafe_inputs(self):
        from xlsx_review_pdf import generate_xlsx_review_pdf
        from xlsx_translate import XlsxTranslationError
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d)/'in.xlsx', Path(d)/'out.pdf'
            for extra in ({'evil.xml': '<!DOCTYPE a [<!ENTITY e SYSTEM "file:///etc/passwd">]><a>&e;</a>'}, {'xl/vbaProject.bin': 'active'}, {'../bad.xml': '<x/>'}):
                fixture(src, extra)
                before = src.read_bytes()
                with self.assertRaises(XlsxTranslationError):
                    generate_xlsx_review_pdf(src, dst)
                self.assertFalse(dst.exists())
                self.assertEqual(src.read_bytes(), before)
