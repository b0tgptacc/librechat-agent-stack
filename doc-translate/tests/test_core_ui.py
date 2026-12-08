import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

def test_mcp_xlsx_link_and_error_not_success():
    from mcp_server import format_job_result
    out=format_job_result('in.xlsx','id',{'status':'done_with_warnings','files':{'xlsx':'x.uncertain.xlsx','qa_report':'qa.json'}})
    assert '/xlsx' in out and 'XLSX' in out
    out=format_job_result('in.xlsx','id',{'status':'error','files':{'qa_report':'qa.json'}})
    assert 'готов' not in out.lower() and '/qa_report' in out

def test_ui_xlsx_and_resume_affordance():
    text=(Path(__file__).resolve().parents[1]/'page.html').read_text()
    assert '.xlsx' in text and 'xlsx:' in text
    assert '/resume' in text
