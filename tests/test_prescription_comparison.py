from copy import deepcopy

import pytest

from writing_feedback.prescription_comparison import (
    FeedbackRevision, generate_one, initial_input, tree_hashes, verify_parent)
from writing_feedback.schemas import Config
from writing_feedback.store import Store, data, read_json


def initial(tmp_path):
    case = {'row': 1, 'question': '문항', 'essay': '학생 원문'}
    prescription = {'current_text': case['essay'], 'original_text': case['essay'],
        'meta': {'question': case['question']}, 'current_document': {'version': 0},
        'turn': 0, 'history': [], 'latest_review': None, 'latest_response': None,
        'requirements': ['요구사항'], 'diagnosis': {'rubric_scores': [5]*8},
        'strategy': {'stage': 'macro'}, 'issues': ['구성 문제'], 'student_tasks': [],
        'checklist': [], 'optional_suggestions': ['선택 제안'], 'unfamiliar_field': {'kept': True}}
    Store(tmp_path).write('cases/1/system/initial_prescription.json', prescription)
    # These later artifacts must never be loaded into the comparator's input.
    Store(tmp_path).write('cases/1/system/prescription.json', {'later': 'secret later review'})
    Store(tmp_path).write('scores.json', [{'final_score': 99}])
    return case, prescription


def test_entire_initial_prescription_without_later_state(tmp_path):
    case, prescription = initial(tmp_path)
    payload = initial_input(tmp_path, case)
    assert payload == {'question': case['question'], 'document': case['essay'],
                       'initial_prescription': prescription}
    assert payload['initial_prescription']['unfamiliar_field'] == {'kept': True}


@pytest.mark.parametrize('change', [
    {'turn': 1}, {'history': [{'review': 'later'}]}, {'current_text': '수정본'},
    {'latest_review': {'score': 8}}, {'latest_response': {'revision': 'later'}}])
def test_rejects_later_prescription_as_initial(tmp_path, change):
    case, prescription = initial(tmp_path)
    Store(tmp_path).write('cases/1/system/initial_prescription.json', {**prescription, **change}, replace=True)
    with pytest.raises(ValueError, match='initial'): initial_input(tmp_path, case)


def test_one_feedback_and_revision_request_then_resume_without_call(tmp_path, monkeypatch):
    parent, root = tmp_path/'parent', tmp_path/'new'
    case, prescription = initial(parent)
    Store(root).write('cases/1/initial_prescription.json', prescription)
    protocol = {'parent': str(parent), 'config': data(Config()), 'budget_usd': .1}
    before = tree_hashes(parent)
    requested = []
    class FakeProvider:
        def __init__(self, *args): pass
        def request(self, role, payload, schema):
            requested.append((role, deepcopy(payload)))
            return FeedbackRevision(feedback=[{'target':'학생 원문', 'what':'연결', 'how':'정리'}],
                                    text='수정한 글', cannot_apply=[])
        def close(self): pass
    monkeypatch.setattr('writing_feedback.prescription_comparison.StudyProvider', FakeProvider)
    result = generate_one(root, case, protocol)
    assert result['status']=='completed' and result['text']=='수정한 글'
    assert result['feedback'][0]['what']=='연결'
    assert len(requested)==1 and requested[0][1]==initial_input(parent, case)
    assert generate_one(root, case, protocol)==result and len(requested)==1
    assert tree_hashes(parent)==before


def test_parent_change_detected_even_if_mean_score_unchanged(tmp_path):
    parent, root = tmp_path/'parent', tmp_path/'new'
    initial(parent)
    Store(root).write('protocol.json', {'parent': str(parent)})
    Store(root).write('parent_hashes.json', tree_hashes(parent))
    verify_parent(root)
    Store(parent).write('scores.json', [{'final_score': 98}], replace=True)
    with pytest.raises(ValueError, match='immutable'): verify_parent(root)
