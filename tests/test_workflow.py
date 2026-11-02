import json
from pathlib import Path
import socket
import subprocess
import sys

import pytest

from writing_feedback.adapters import Tools, digest
from writing_feedback.demo import FIXTURES, compare_policies, fixture_config, run_demo
from writing_feedback.engine import Engine
from writing_feedback.ranking import candidate_valid, evidence_valid, issues_valid, requirements_valid, select
from writing_feedback.roles import feedback_input, initial_input, review_input
from writing_feedback.schemas import (Config, Evidence, InitialPlan, Input, Proposals, Requirement, Span)
from writing_feedback.store import Store, read_json, read_text
from writing_feedback.providers import resolve_citations


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def blocked(*args,**kwargs):raise AssertionError("offline test attempted network")
    monkeypatch.setattr(socket.socket,"connect",blocked)


def fixture(name='B'):return read_json(FIXTURES/f'{name}.json')


def start(tmp_path,name='B',script=None,**config):
    tmp_path.mkdir(parents=True,exist_ok=True)
    value=fixture(name)
    if script is not None:
        path=tmp_path/'script.json';path.write_text(json.dumps(script,ensure_ascii=False),encoding='utf-8')
        cfg=fixture_config(name).model_copy(update={'fixture_path':str(path),**config})
    else:cfg=fixture_config(name).model_copy(update=config)
    engine=Engine(tmp_path/'run',cfg)
    state=engine.start(value['input'])
    return engine,state


def test_abc_end_to_end_and_reports(tmp_path):
    reports=run_demo(tmp_path/'demo')
    assert len(reports)==3
    a,b,c=[Store(tmp_path/'demo'/n).load() for n in 'ABC']
    assert (a.status,a.turn)==('completed',1)
    assert (b.status,b.turn)==('completed',2)
    assert (c.status,c.turn)==('awaiting_revision',3)
    assert c.current_document.version==1
    assert c.student_tasks[0]['status']=='answered'
    assert all(i.status=='resolved' for i in b.issues)
    assert len(b.history)==2 and b.issues[0].id=='I_link'
    assert 'fixture' in reports[2].read_text()
    assert 'partial' in reports[2].read_text()
    assert 'not_reviewed' in reports[2].read_text()
    assert (reports[2].parent/'trace.csv').exists()
    assert not (reports[2].parent/'turns/0003/review.json').exists()
    assert read_json(reports[2].parent/'manifest.json')['fork']['shared_document_hash']==digest(fixture('B')['input']['essay'])


def test_pending_then_new_process_submission(tmp_path):
    sample=tmp_path/'sample.json';sample.write_text(json.dumps(fixture('A')['input'],ensure_ascii=False))
    config=tmp_path/'config.json';config.write_text(fixture_config('A').model_dump_json())
    root=Path(__file__).resolve().parents[1];run=tmp_path/'cli'
    command=[sys.executable,'-m','writing_feedback']
    first=subprocess.run(command+['start','--input',str(sample),'--config',str(config),'--out',str(run)],cwd=root,capture_output=True,text=True)
    assert first.returncode==0,first.stderr
    assert Store(run).load().status=='awaiting_revision'
    assert len(list((run/'calls').glob('*.json')))==3
    revised=tmp_path/'revision.txt';revised.write_text(fixture('A')['submissions'][0]['revision'])
    second=subprocess.run(command+['submit','--run',str(run),'--revision',str(revised)],cwd=root,capture_output=True,text=True)
    assert second.returncode==0,second.stderr
    assert Store(run).load().status=='completed'


def test_unique_exact_citation_resolves_offsets_and_keeps_raw_call(tmp_path):
    script=fixture('A')
    original=script['calls'][0]['response']
    text=script['input']['essay']
    span=original['issues'][0]['anchors'][0]
    quote=span['quote'];span['start']=len(text)+2;span['end']=len(text)+3
    engine,state=start(tmp_path,'A',script=script)
    call=read_json(engine.store.path/'calls/0001.json')
    assert state.status=='awaiting_revision'
    assert json.loads(call['raw_output'])['issues'][0]['anchors'][0]['start']==len(text)+2
    assert call['resolved_output']['issues'][0]['anchors'][0]['start']==text.index(quote)
    assert call['citation_resolutions'] and len(list((engine.store.path/'calls').glob('*.json')))==3
    engine.close()


def test_citation_resolution_never_guesses_missing_ambiguous_or_wrong_version():
    document='같은 말. 같은 말. 고유한 말.'
    spans=[{'document_version':v,'start':100,'end':200,'quote':q}
           for v,q in [(0,'없는 말'),(0,'같은 말.'),(1,'고유한 말.')]]
    assert resolve_citations(spans,{'document':document,'document_version':0})==[]
    assert all(s['start']==100 for s in spans)
    versions=[{'document_version':0,'start':99,'end':100,'quote':'전 문장'},
              {'document_version':1,'start':99,'end':100,'quote':'후 문장'}]
    assert len(resolve_citations(versions,{'before':'전 문장','before_document_version':0,
                                          'after':'새로운 후 문장','after_document_version':1}))==2
    assert [s['start'] for s in versions]==[0,4]


def test_utf8_crlf_preserved_without_normalization(tmp_path):
    store=Store(tmp_path/'run');store.path.mkdir()
    original='  나는 즐겁다.🙂\r\n\r\n먹고 잤다.\n'
    doc=store.snapshot(original,0)
    assert (store.path/doc.snapshot_path).read_bytes()==original.encode('utf-8')
    assert read_text(store.path/doc.snapshot_path)==original
    with pytest.raises(FileExistsError):store.snapshot('덮어쓰기',0)
    sample=fixture('A')['input'];sample['essay']=original
    assert Input.model_validate(sample).essay==original
    sample['question']=' \n'
    with pytest.raises(ValueError):Input.model_validate(sample)


def test_absent_tool_contract_never_fabricates_scores(tmp_path):
    tools=Tools(Config(tools='unavailable'),tmp_path)
    result=tools.diagnose('문항','먹고 잤다.')
    assert result.scorer.status=='unavailable' and result.scorer.rubric_scores==[]
    assert result.features is None and tools.feature_calls == 0


def test_native_failure_has_no_surrogate_score(tmp_path,monkeypatch):
    tools=Tools(Config(tools='native'),tmp_path)
    def failure():raise RuntimeError('test backend failure')
    monkeypatch.setattr(tools,'_native',failure)
    result=tools.diagnose('문항','원문')
    assert result.scorer.status=='error'
    assert result.scorer.rubric_scores==[] and result.features is None
    assert tools.feature_calls == 0


def test_unmet_required_goal_cannot_be_zero_turn_success(tmp_path):
    value=fixture('B');plan=value['calls'][0]['response'];plan['issues']=[];plan['strategy'].update(focus=['R1'],remaining_turns=0)
    engine,state=start(tmp_path,'B',script=value)
    assert state.status=='stopped' and state.stop_reason=='uncertainty'
    engine.close()


def test_capacity_replan_is_bounded_and_not_minor_substitution(tmp_path):
    value=fixture('B');value['calls'][0]['response']['strategy']['effort_budget']=1
    cap={'next_strategy_delta':{'focus':['I_link'],'stage':'macro','max_items':1,'effort_budget':2,
          'scaffold':'decompose','remaining_turns':4},'action':'replan','reason':'핵심 과제를 두 단위 작업량으로 제시한다'}
    value['calls'][2:]=[{'role':'controller_review','response':cap},value['calls'][1],value['calls'][2]]
    engine,state=start(tmp_path,'B',script=value)
    assert state.pending_feedback[0].issue_ids==['I_link']
    assert len(list((engine.store.path/'calls').glob('*.json')))==5
    assert (engine.store.path/'turns/0001/selection_retry.json').exists()
    engine.close()


def test_requirement_provenance_and_recommendation():
    text='이유를 적었다.'
    r=Requirement(id='r',text='반론 추가',source_type='recommendation',source_quote='',satisfaction='unmet',evidence=[])
    requirements_valid([r],'이유를 설명하시오.',None,text,0)
    r.source_type='question_explicit'
    with pytest.raises(ValueError):requirements_valid([r],'이유를 설명하시오.',None,text,0)
    with pytest.raises(ValueError):evidence_valid([Evidence(quote='없는 문장',explanation='문제')],text,0)
    with pytest.raises(ValueError):evidence_valid([Evidence(kind='absence',quote='',explanation='없다')],text,0)


def test_dependency_budget_and_no_same_turn_unlock(tmp_path):
    engine,state=start(tmp_path)
    text=engine.store.text(state);candidates=Proposals.model_validate(fixture()['calls'][1]['response']).candidates
    selected,records,capacity=select(candidates,state,text)
    assert [c.candidate_id for c in selected]==['c1']
    assert records[0]['decision']=='deferred_dependency'
    state.strategy.effort_budget=1
    chosen,records,capacity=select(candidates,state,text)
    assert chosen==[] and capacity
    state.strategy.effort_budget=3;state.strategy.max_items=1
    state.issues[1].depends_on=[]
    chosen,records,capacity=select(candidates,state,text)
    assert len(chosen)==1 and sum(c.estimated_effort for c in chosen)<=3
    engine.close()


def test_cycle_invalid_ids_and_overlapping_macro_block(tmp_path):
    engine,state=start(tmp_path);text=engine.store.text(state)
    state.issues[0].depends_on=['I_space']
    with pytest.raises(ValueError,match='순환'):issues_valid(state.issues,state.requirements,[],text,0)
    state.issues[0].depends_on=[];state.issues[1].depends_on=[]
    state.issues[0].restructure=True;state.issues[1].anchors=state.issues[0].anchors
    props=Proposals.model_validate(fixture()['calls'][1]['response']);props.candidates[1].allowed_spans=state.issues[1].anchors
    chosen,records,_=select(props.candidates,state,text)
    assert len(chosen)==1 and any(r['decision']=='deferred_dependency' for r in records)
    props.candidates[0].issue_ids=['not_real']
    with pytest.raises(ValueError):candidate_valid(props.candidates[0],state.issues,text,0)
    state.issues[0].requirement_ids=['invented']
    with pytest.raises(ValueError):issues_valid(state.issues,state.requirements,[],text,0)
    engine.close()


def test_question_context_is_not_an_edit_permission(tmp_path):
    engine,state=start(tmp_path)
    text=engine.store.text(state)
    candidate=Proposals.model_validate(fixture()['calls'][1]['response']).candidates[0]
    candidate.response_kind='answer'
    candidate.allowed_spans=[Span(document_version=0,start=0,end=len(text),quote=text)]
    chosen,records,_=select([candidate],state,text)
    assert len(chosen)==1 and records[0]['decision']=='selected'
    assert engine.store.text(state)==text
    candidate.allowed_spans[0].quote='원문에 없는 인용'
    with pytest.raises(ValueError,match='인용 불일치'):
        candidate_valid(candidate,state.issues,text,0)
    candidate.allowed_spans[0].quote=text
    candidate.response_kind='revision'
    with pytest.raises(ValueError,match='범위'):
        candidate_valid(candidate,state.issues,text,0)
    engine.close()


def test_answer_only_does_not_score_or_insert(tmp_path):
    value=fixture('C');engine,state=start(tmp_path,'B',script=value)
    engine.submit(**value['submissions'][0],origin='scripted')
    state=engine.store.load();version=state.current_document.version;text=engine.store.text(state)
    score_calls=engine.tools.scoring_calls
    result=engine.submit(**value['submissions'][1],origin='scripted')
    assert result.current_document.version==version and engine.store.text(result)==text
    assert engine.tools.scoring_calls==score_calls
    assert value['submissions'][1]['answer'] not in engine.store.text(result)
    assert result.pending_feedback[0].response_kind=='revision'
    engine.close()


def test_labels_and_partial_conditions_do_not_enter_roles(tmp_path):
    run_demo(tmp_path/'demo')
    forbidden=['scenario_labels','expected_outcomes','partial_condition','behavior_condition','synthetic_A','synthetic_B','synthetic_C','evaluation_private']
    for p in (tmp_path/'demo').glob('*/calls/*.json'):
        value=read_json(p);payload=json.dumps(value['input'],ensure_ascii=False)
        assert all(s not in payload for s in forbidden)
        assert 'sample_id' not in value['input']


def test_stale_duplicate_and_wrong_response_preserve_state(tmp_path):
    engine,state=start(tmp_path,'A');original=(engine.store.path/'prescription.json').read_bytes()
    with pytest.raises(ValueError,match='conflict'):engine.submit(revision='수정본',state_version=100)
    with pytest.raises(ValueError,match='pending'):engine.submit(answer='답변')
    assert (engine.store.path/'prescription.json').read_bytes()==original
    revision=fixture('A')['submissions'][0]['revision'];engine.submit(revision=revision)
    original=(engine.store.path/'prescription.json').read_bytes()
    with pytest.raises(ValueError,match='중복'):engine.submit(revision=revision)
    assert (engine.store.path/'prescription.json').read_bytes()==original
    engine.close()


def test_applied_but_unresolved_and_last_turn_budget(tmp_path):
    value=fixture('A');plan=value['calls'][0]['response'];plan['strategy'].update(max_turns=1,remaining_turns=1)
    review=value['calls'][3]['response'];review['assessments'][0]['outcome']='unresolved';review['issue_updates'][0]['status']='partial'
    review.update(next_action='continue',stop_reason=None)
    engine,state=start(tmp_path,'A',script=value,max_turns=1)
    final=engine.submit(**value['submissions'][0])
    saved=read_json(engine.store.path/'turns/0001/review.json')['assessments'][0]
    assert (saved['uptake'],saved['outcome'])==('applied','unresolved')
    assert final.status=='stopped' and final.stop_reason=='budget_exhausted'
    assert len(list((engine.store.path/'calls').glob('*.json')))==4
    engine.close()


def test_zero_turn_completion(tmp_path):
    value=fixture('A');plan=value['calls'][0]['response'];plan['issues']=[];plan['strategy'].update(focus=[],remaining_turns=0)
    engine,state=start(tmp_path,'A',script=value)
    assert state.status=='completed' and state.turn==0
    assert not (engine.store.path/'turns').exists()
    engine.close()


def test_one_json_repair_and_explicit_failure(tmp_path):
    value=fixture('A');good=value['calls'][0]
    value['calls'].insert(0,{'role':'controller_initial','response':'not json'})
    engine,state=start(tmp_path/'good','A',script=value)
    assert state.status=='awaiting_revision'
    assert read_json(engine.store.path/'calls/0002.json')['attempt']==1
    engine.close()
    value['calls'][1]={'role':'controller_initial','response':'also invalid'}
    path=tmp_path/'badscript.json';path.write_text(json.dumps(value,ensure_ascii=False))
    engine=Engine(tmp_path/'bad',fixture_config('A').model_copy(update={'fixture_path':str(path)}))
    with pytest.raises(ValueError):engine.start(fixture('A')['input'])
    assert read_json(engine.store.path/'checkpoint.json')['phase']=='failed'
    assert len(list((engine.store.path/'calls').glob('*.json')))==2
    assert (engine.store.path/'documents/v000.txt').read_text()==fixture('A')['input']['essay']
    engine.close()


def test_failed_review_keeps_prior_document_and_submission(tmp_path):
    value=fixture('A');value['calls'][3:]=[{'role':'controller_review','response':'invalid'}]*2
    engine,state=start(tmp_path,'A',script=value)
    with pytest.raises(ValueError):engine.submit(**value['submissions'][0])
    current=engine.store.load()
    assert current.status=='failed' and current.current_document.version==0
    assert current.pending_feedback==state.pending_feedback
    assert (engine.store.path/'documents/v001.txt').exists()
    assert (engine.store.path/'turns/0001/student_response.json').exists()
    engine.close()


def test_second_failure_requires_reconsideration(tmp_path):
    value=fixture('C');value['calls'][6]['response']['reconsideration']=[]
    value['calls'][7:]=[value['calls'][6]]
    engine,state=start(tmp_path,'B',script=value)
    engine.submit(**value['submissions'][0])
    with pytest.raises(ValueError):engine.submit(**value['submissions'][1])
    assert engine.store.load().status=='failed'
    engine.close()


def test_fixed_adaptive_common_branchpoint(tmp_path):
    engine,state=start(tmp_path,'B');engine.close()
    report=compare_policies(tmp_path/'run',fixture('C')['submissions'][0]['revision'],tmp_path/'comparison',
        fixture_adaptive=FIXTURES/'C.json',fixture_fixed=FIXTURES/'fixed.json')
    comparison=read_json(report.parent/'comparison.json')
    assert all(comparison['common_conditions'].values())
    assert comparison['policies']['adaptive']['strategy']['scaffold']=='question'
    assert comparison['policies']['fixed_plan']['strategy']['scaffold']=='direct_task'
    assert Store(report.parent/'fixed_plan').load().issues[0].status=='open'


def test_student_outside_scope_revision_is_accepted(tmp_path):
    value=fixture('A');revision=value['submissions'][0]['revision']+'\n나는 이 제안을 직접 해보고 싶다.'
    engine,state=start(tmp_path,'A')
    result=engine.submit(revision=revision)
    assert engine.store.text(result)==revision
    assert any('직접' in c['after'] for c in read_json(engine.store.path/'turns/0001/diff.json')['character_changes'])
    engine.close()


def test_single_writer_lock(tmp_path):
    store=Store(tmp_path/'run')
    with store.lock():
        with pytest.raises(ValueError,match='writer'):
            with Store(tmp_path/'run').lock():pass


def test_closed_issues_are_not_reselected(tmp_path):
    engine,state=start(tmp_path);state.issues[0].status='invalidated'
    props=Proposals.model_validate(fixture()['calls'][1]['response'])
    selected,records,_=select(props.candidates,state,engine.store.text(state))
    assert any(r['candidate_id']=='c1' and r['decision']=='rejected_invalid' for r in records)
    assert [c.candidate_id for c in selected]==['c2']
    engine.close()


def test_absence_scope_uses_explicit_bounds_without_inventing_claim():
    value={'kind':'absence','quote':'','explanation':'요구한 근거가 없음',
           'scope':{'document_version':0,'start':0,'end':4,'quote':''}}
    changes=resolve_citations(value,{'document':'실제 글','document_version':0})
    assert value['quote']=='' and value['explanation']=='요구한 근거가 없음'
    assert value['scope']['quote']=='실제 글' and len(changes)==1
    value['scope'].update(end=99,quote='')
    assert resolve_citations(value,{'document':'실제 글','document_version':0})==[]
    assert value['scope']['quote']==''


def test_macro_can_need_student_content_without_conflicting_categories():
    from writing_feedback.schemas import Issue, Candidate
    from writing_feedback.ranking import issues_valid, candidate_valid
    issue=Issue(id='i',title='이유 필요',category='macro',document_version=0,anchors=[],
        evidence=[{'kind':'quote','document_version':0,'quote':'주장','explanation':'이유 없음'}],
        target_outcome='이유를 묻는다',requirement_ids=[],rubric_ids=[],severity=2,effort=1,
        depends_on=[],requires_student_input=True,restructure=True)
    issues_valid([issue],[],[],'주장',0)
    candidate=Candidate(candidate_id='c',issue_ids=['i'],action='묻는다',response_kind='answer',
        target_outcome='학생 이유 확인',allowed_spans=[],support_type='question',estimated_effort=1)
    candidate_valid(candidate,[issue],'주장',0)
    candidate.response_kind='revision'
    with pytest.raises(ValueError,match='학생 내용'):candidate_valid(candidate,[issue],'주장',0)
