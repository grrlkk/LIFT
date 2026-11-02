"""Input wiring tests use the user's existing test.jsonl, not authored essays."""
from types import SimpleNamespace
import json
from pathlib import Path
import pytest

from writing_feedback.adapters import Tools, digest
from writing_feedback.data import DEFAULT_DATASET, load_sample
from writing_feedback.roles import initial_input
from writing_feedback.schemas import Config, Input


pytestmark = pytest.mark.skipif(not Path(DEFAULT_DATASET).is_file(), reason="Requires LIFT_DATASET pointing to the private student corpus")

@pytest.mark.parametrize('row_number',[1,2,3])
def test_source_rows_use_verified_parser_without_labels(row_number):
    config=Config()
    sample=load_sample(config,DEFAULT_DATASET,row_number)
    from writing_feedback._compat.data.loader import iter_source, source_question_essay
    row=next(r for line,r in iter_source(Path(DEFAULT_DATASET)) if line==row_number)
    assert (sample.question,sample.essay)==source_question_essay(row)
    assert sample.source.data_origin=='real_student'
    assert sample.source.reference.endswith(f'#line={row_number}')
    assert set(sample.model_dump())=={'sample_id','question','essay','rubric_path','source','rubric_scores','score_source','score_on_start','rescore'}
    assert sample.rubric_scores==[] and sample.score_source is None
    assert not {'assistant','grader_1_scores','grader_2_scores','genre','learner'} & sample.model_dump().keys()


def test_grade_and_level_are_not_inputs(tmp_path):
    config=Config();sample=load_sample(config)
    with pytest.raises(ValueError):Input.model_validate({**sample.model_dump(),'learner':{'grade':'중1'}})
    with pytest.raises(ValueError):Input.model_validate({**sample.model_dump(),'level':'low'})
    diagnosis=Tools(Config(tools='unavailable'),tmp_path).diagnose(sample.question,sample.essay)
    payload=initial_input(sample,diagnosis,config,None)
    assert not {'learner','grade','level','genre','sample_id'} & payload.keys()


def test_unknown_genre_does_not_gate_numerical_scoring(tmp_path,monkeypatch):
    tools=Tools(Config(tools='native'),tmp_path)
    native=SimpleNamespace(genres={},fingerprint='test-stub')
    adapter=SimpleNamespace(backend=native,_ensure_backend=lambda:native)
    seen=[]
    def score(text,question,use_cache=True):
        assert native.genres[digest(question)]=={'genre':None}
        seen.append((text,question,use_cache))
        return {'r':5.0},None
    adapter.score=score
    monkeypatch.setattr(tools,'_native',lambda:SimpleNamespace(scorer=adapter))
    monkeypatch.setattr(tools,'runtime_status',lambda:{'stub':True})
    tools.contract={'rubric_names_ko':{'r':'test-only'},'rubric_keys':['r'],'sources':{}}
    sample=load_sample(Config())
    result=tools.score(sample.question,sample.essay,use_cache=False)
    assert result.status=='available' and result.raw['genre'] is None and not result.raw['genre_required']
    assert seen==[(sample.essay,sample.question,False)]


def test_source_invalid_row_is_explicit():
    with pytest.raises(ValueError):load_sample(Config(),row_number=0)
