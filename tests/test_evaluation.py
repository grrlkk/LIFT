from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from writing_feedback.evaluation import SharedBudget, final_text, harmonic, input_payload, judge_payload, normalized
from writing_feedback.store import read_json


def test_independent_scoring_has_no_method_or_other_score():
    assert judge_payload('Q', '글') == {'question': 'Q', 'essay': '글'}
    case={'question':'Q', 'essay':'글', 'row':42, 'selection_note':'expected winner',
          'topic_en':'tag', 'original_kanana_scorer':{'rubric_scores':[1]}}
    assert input_payload(case)=={'question':'Q','document':'글','rubric_scores':[1]}


def test_common_scale_and_harmonic_missing_values():
    assert normalized([1]*8)==0
    assert normalized([9]*8)==100
    assert normalized([5]*8)==50
    assert harmonic(50,100)==pytest.approx(200/3)
    assert harmonic(0,0)==0
    assert harmonic(None,100) is None
    assert normalized(None) is None
    with pytest.raises(ValueError): normalized([5]*7)


def test_failure_keeps_last_saved_text():
    assert final_text(SimpleNamespace(current_text='마지막 수정본',status='failed'), '원문')=='마지막 수정본'
    assert final_text(None,'원문')=='원문'


def test_concurrent_reservations_cannot_overrun_budget(tmp_path):
    path=tmp_path/'budget.json'
    def reserve(_):
        try: return SharedBudget(path,1).reserve(.3,'test')
        except RuntimeError: return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        keys=list(filter(None,pool.map(reserve,range(20))))
    assert len(keys)==3
    budget=SharedBudget(path,1)
    budget.settle(keys[0],.1,True)
    budget.settle(keys[1],None,True)
    budget.settle(keys[2],None,False)
    state=read_json(path)
    assert state['actual_usd']==pytest.approx(.1)
    assert state['unknown_upper_usd']==pytest.approx(.3)
    assert not state['pending']
    # A later process preserves unknown charges and the approved ceiling.
    SharedBudget(path,1).reserve(.5,'next')
    with pytest.raises(RuntimeError): SharedBudget(path,1).reserve(.2,'over')
    with pytest.raises(ValueError): SharedBudget(path,2).reserve(.1,'changed cap')
