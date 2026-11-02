"""Read-only saved-record checks; no new LLM or scorer execution."""
from pathlib import Path

import pytest

from writing_feedback.paper_scenarios import checked_quote, paper_scenarios
from writing_feedback.prescription_comparison import tree_hashes
from writing_feedback.store import read_json


def test_excerpt_must_be_present_in_its_document():
    assert checked_quote('앞 문장. 정확한 근거. 뒤 문장.', '정확한 근거.') == '정확한 근거.'
    with pytest.raises(ValueError): checked_quote('실제 글', '만든 근거')
    with pytest.raises(ValueError): checked_quote('실제 글', '')


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1]/'runs/random30_20261017').exists(),
                    reason='Requires the saved live study; never substitutes fixtures')
def test_paper_views_match_saved_live_records_and_do_not_modify_them():
    root = Path(__file__).resolve().parents[1]
    source = root/'runs/random30_20261017/cases/6252'
    before = tree_hashes(source)
    result = paper_scenarios(root)
    assert result['mode'] == 'recorded_live_runs'
    strong, weak = result['initial']['drafts']
    assert strong['question'] == weak['question']
    assert strong['strategy']['stage']=='micro' and weak['strategy']['stage']=='macro'
    assert strong['score']['total'] > weak['score']['total']
    for draft in [strong, weak]:
        assert all(r['satisfaction']=='met' for r in draft['requirements'])
        assert all(q in draft['original'] for q in draft['quotes'])
    turns = result['replanning']['turns']
    for turn in turns:
        raw=read_json(root/turn['source']/'review.json')
        assert turn['review']==raw
        assert turn['assessment'] in raw['assessments']
        assert any(f['task_id']==turn['assessment']['task_id'] for f in turn['feedback'])
        assert turn['before_quote'] in turn['before_text']
        assert turn['after_quote'] in turn['after_text']
    assert turns[1]['assessment']['uptake']=='partial'
    assert turns[1]['assessment']['outcome']=='partial'
    assert turns[1]['after']['stage']=='mixed'
    assert turns[2]['review']['next_action']=='stop'
    assert tree_hashes(source)==before
