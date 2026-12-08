from pathlib import Path

def test_mcp_print_review_link_is_separate_and_explicit():
 from mcp_server import format_job_result
 s=format_job_result('test.xlsx','a'*32,{'status':'done_with_warnings','files':{'xlsx':'test.ru.xlsx','review_pdf':'test.ru.review.pdf'},'notes':[]})
 assert '/'+('a'*32)+'/review_pdf' in s
 assert 'Печатная проверочная копия' in s
 assert 'требуется ручная проверка' in s
 assert '/'+('a'*32)+'/xlsx' in s

def test_ui_print_review_link_is_not_original_layout_claim():
 page=Path(__file__).parents[1].joinpath('page.html').read_text()
 assert 'review_pdf:' in page
 assert 'Печатная проверочная копия' in page
