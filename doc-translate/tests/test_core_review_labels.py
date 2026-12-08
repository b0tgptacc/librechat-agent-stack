from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_review_labels_distinguish_review_from_failure():
    import mcp_server
    text=mcp_server.format_job_result('source.docx','id',{'status':'done_with_warnings','files':{'docx':'source.ru.docx'}})
    assert 'ручная проверка смысла и вёрстки' in text
    assert 'НЕПОЛНЫЙ' not in text
    page=(Path(__file__).resolve().parents[1]/'page.html').read_text()
    assert 'ручная проверка смысла и вёрстки' in page
