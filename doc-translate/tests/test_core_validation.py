import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import pytest
import llm
from docx_translate import Segment

@pytest.mark.parametrize('items', [
 [{'id':1,'text':'ok'},{'id':1,'text':'duplicate'}],
 [{'id':'1','text':'ok'}], [{'id':True,'text':'ok'}],
 [{'id':2,'text':'unknown'}], [], [{'id':1,'text':'  '}],
 [{'id':1,'text':'⟦1⟧broken'}],
])
def test_invalid_response_fails_closed(monkeypatch, items):
    calls=[]
    def chat(*a, **kw):
        calls.append(1)
        return json.dumps({'segments':items})
    monkeypatch.setattr(llm,'_chat',chat)
    s=Segment(1, [], '⟦1⟧source⟦/1⟧')
    with pytest.raises(ValueError):
        llm.make_translator('ru')([s],lambda *a:None)
    assert 1 <= len(calls) <= 3
    assert s.result is None

@pytest.mark.parametrize('bad',['⟦1⟧a⟦/2⟧','⟦1⟧a⟦/1⟧⟦1⟧b⟦/1⟧','⟦1⟧a⟦/1⟧⟦junk⟧','⟦1⟧⟦2⟧a⟦/1⟧⟦/2⟧'])
def test_markers_reject_malformed(bad):
    assert not llm._markers_ok(Segment(1,[],'⟦1⟧a⟦/1⟧'),bad)
