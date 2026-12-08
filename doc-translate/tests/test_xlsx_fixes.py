import tempfile
import zipfile
from pathlib import Path
import pytest
import xlsx_translate as x
from test_xlsx_translation import fixture, translate, N, R

S = 'xl/worksheets/sheet1.xml'
SS = 'xl/sharedStrings.xml'

def run(tmp_path, parts, tr=translate):
    src, dst = tmp_path/'in.xlsx', tmp_path/'out.xlsx'
    fixture(src, parts)
    segments = x.translate_xlsx(str(src), str(dst), tr)
    with zipfile.ZipFile(dst) as z:
        return segments, {n:z.read(n) for n in z.namelist()}

@pytest.mark.parametrize('text', ['Keep dry / 保持干燥', 'Delivery: urgent', 'FRAGILE', 'IMPORTANT', 'Item 12', 'well-known'])
def test_prose_not_silently_skipped(tmp_path, text):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('Hello world', text)
    def tr(segments, progress):
        translate(segments, progress)
        for s in segments:
            if s.source == text: s.result = 'Перевод '+text
    segments, output = run(tmp_path, parts, tr)
    assert any(s.source == text for s in segments)

@pytest.mark.parametrize('text', ['SKU-123', 'ABC_123', 'EXW', 'DAP', 'a@example.com', 'https://example.com/a:b'])
def test_explicit_identifiers_stay_exact(tmp_path, text):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('Hello world', text)
    segments, output = run(tmp_path, parts)
    assert not any(s.source == text for s in segments)
    assert text.encode() in output[SS]

@pytest.mark.parametrize('encoding', ['utf-8', 'utf-16', 'utf-16-be'])
def test_exact_bytes_outside_text(tmp_path, encoding):
    parts = fixture(tmp_path/'base.xlsx')
    for name in (S, SS):
        raw = parts[name].replace('Hello world', 'Hello&#32;world').replace('<f>IF(1,"Formula text","")</f>', "<f ca='0'><![CDATA[IF(1,\"Formula text\",\"\")]]></f>")
        raw = raw.replace('<v>Formula text</v>', '<v>Formula&#32;text</v>')
        raw = '<?xml version="1.0" encoding="'+('UTF-8' if encoding == 'utf-8' else 'UTF-16')+'" standalone="yes"?>'+raw
        parts[name] = raw.encode(encoding)
    segments, output = run(tmp_path, parts)
    for name in (S, SS):
        expected = parts[name]
        for a,b in [('Hello&#32;world','Привет мир'),('Good ','Доброе '),('morning','утро'),('Thank ','Спасибо '),('you','вам')]:
            codec = 'utf-16-le' if encoding == 'utf-16' else encoding
            expected = expected.replace(a.encode(codec), b.encode(codec))
        assert output[name] == expected

@pytest.mark.parametrize('blank', ['<r><t/></r>', '<r><t xml:space="preserve"> &#32; </t></r>'])
def test_blank_runs_keep_exact_positions(tmp_path, blank):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('<t>morning</t>', '<t>morning</t>').replace('<r><t>morning', blank+'<r><t>morning')
    segments, output = run(tmp_path, parts)
    expected = parts[SS].replace('Hello world','Привет мир').replace('Good ','Доброе ').replace('morning','утро')
    assert output[SS] == expected.encode()


@pytest.mark.parametrize('mode', ['root', 'child', 'foreign_si', 'ole_tag', 'ole_rel', 'ole_default', 'package_rel', 'active_content'])
def test_disguised_content_and_sst_qnames(tmp_path, mode):
    parts = fixture(tmp_path/'base.xlsx')
    if mode == 'root': parts[SS] = parts[SS].replace('sst','wrong')
    if mode == 'child': parts[SS] = parts[SS].replace('<si>', '<wrong>').replace('</si>', '</wrong>')
    if mode == 'foreign_si': parts[SS] = parts[SS].replace('<si>', '<si xmlns="urn:wrong">')
    if mode == 'ole_tag': parts[S] = parts[S].replace('</worksheet>', '<oleObjects><oleObject/></oleObjects></worksheet>')
    if mode in ('ole_rel','package_rel'):
        kind = 'oleObject' if mode == 'ole_rel' else 'package'
        parts['xl/worksheets/_rels/sheet1.xml.rels'] = f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rX" Type="{R}/{kind}" Target="../innocent.bin"/></Relationships>'
    if mode in ('ole_default','active_content'):
        ct = 'application/vnd.openxmlformats-officedocument.oleObject' if mode == 'ole_default' else 'application/vnd.ms-office.activeX'
        parts['[Content_Types].xml'] = parts['[Content_Types].xml'].replace('</Types>', f'<Default Extension="bin" ContentType="{ct}"/></Types>')
    parts['xl/innocent.bin'] = b'not executable'
    def never(*args): pytest.fail('unsafe package reached translator')
    with pytest.raises(x.XlsxTranslationError): run(tmp_path, parts, never)
    assert not (tmp_path/'out.xlsx').exists()


def test_inventory_formula_and_raw_cells(tmp_path):
    segments, output = run(tmp_path, {})
    inventory = x.xlsx_metadata(segments)['inventory']
    assert any(i['reason'] == 'formula_or_cached_value' and S+'!E1' in i['locations'] for i in inventory)
    assert any(i['reason'] == 'non_text_cell' and S+'!D1' in i['locations'] for i in inventory)

@pytest.mark.parametrize('source', ['Hello &amp; world', '<![CDATA[Hello & world]]>', 'Hello&#13;world'])
def test_unescaped_parser_offsets_prefixed_qnames(tmp_path, source):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('<t>Hello world</t>', '<s:t xmlns:s="'+N+'" data-test="a>b">'+source+'</s:t>')
    def tr(segments, progress):
        translate(segments, progress)
        for s in segments:
            if s.source.startswith('Hello'): s.result = 'Привет & мир'
    segments, output = run(tmp_path, parts, tr)
    expected = parts[SS].replace(source, 'Привет &amp; мир').replace('Good ','Доброе ').replace('morning','утро')
    assert output[SS] == expected.encode()

@pytest.mark.parametrize('token', ['EXW', 'a@example.com', 'https://example.com/a'])
def test_identifiers_in_prose_cannot_change(tmp_path, token):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('Hello world', 'Delivery: '+token)
    def tr(segments, progress):
        translate(segments, progress)
        for s in segments:
            if s.source.startswith('Delivery:'): s.result = 'Доставка: удалено'
    with pytest.raises(x.XlsxTranslationError): run(tmp_path, parts, tr)


def test_inventory_no_translation_not_pass(tmp_path):
    parts = fixture(tmp_path/'base.xlsx')
    parts[SS] = parts[SS].replace('Hello world','EXW').replace('Good ','').replace('morning','')
    parts[S] = parts[S].replace('Thank ','').replace('you','')
    segments, output = run(tmp_path, parts)
    report = x.xlsx_metadata(segments)
    assert report['status'] == 'no_translatable_text'
    assert report['translated_segments'] == 0
    assert report['inventory'] and all(i['reason'] for i in report['inventory'] if i['status'] == 'skipped')
