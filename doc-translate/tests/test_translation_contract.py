import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
import llm
from docx_translate import Segment
from xlsx_translate import _pieces

@pytest.mark.parametrize("source,bad,good", [
 ("⟦1⟧Thank ⟦/1⟧⟦2⟧you⟦/2⟧", "⟦1⟧Спасибо⟦/1⟧ ⟦2⟧вам⟦/2⟧", "⟦1⟧Спасибо ⟦/1⟧⟦2⟧вам⟦/2⟧"),
 ("⟦1⟧Good ⟦/1⟧⟦2⟧morning⟦/2⟧", "⟦1⟧Доброе⟦/1⟧ ⟦2⟧утро⟦/2⟧", "⟦1⟧Доброе ⟦/1⟧⟦2⟧утро⟦/2⟧"),
])
def test_writer_callback_before_checkpoint_and_retry(tmp_path, monkeypatch, source, bad, good):
    import sqlite3
    s=Segment(1, [], source)
    s.result_validator=lambda text: _pieces(source, text, 2)
    calls=[]
    def chat(messages, **kw):
        calls.append(messages)
        return json.dumps({'segments':[{'id':1,'text':bad if len(calls)==1 else good}]})
    monkeypatch.setattr(llm, '_chat', chat)
    db=tmp_path/'ledger.db'
    llm.make_translator('ru', ledger_path=db, source_hash='source')([s],lambda *a:None)
    assert s.result==good
    assert len(calls)==2
    assert calls[1]!=calls[0]
    assert 'whitespace' in str(calls[1]).lower()
    with sqlite3.connect(db) as conn:
        assert conn.execute('select result from verified').fetchall()==[(good,)]
