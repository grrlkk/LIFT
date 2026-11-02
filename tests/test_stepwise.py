"""Stepwise web tests use explicitly scripted responses, never live quality evidence."""
import copy
import json
from pathlib import Path
import pytest

from writing_feedback.demo import FIXTURES, fixture_config
from writing_feedback.engine import Engine
from writing_feedback.ranking import select
from writing_feedback.schemas import ChecklistItem, Span
from writing_feedback.store import read_json
from writing_feedback.web import Application, Conflict
from test_web import wait

def script_for(tmp_path, name='A', route='single_pass'):
    script=read_json(FIXTURES/f'{name}.json')
    script['input'].update(score_on_start=True,rescore=True)
    plan=script['calls'][0]['response']
    plan['routing']={'mode':route,'reason':'fixture: 테스트에서 지정한 경로'}
    plan['draft_profile']={'document_version':0,'current_level':'fixture 초안',
        'summary':'테스트용 수준','evidence':plan['strengths'],'score_interpretation':'fixture',
        'teaching_focus':'원문에 근거한 과제','uncertainty':'고정 응답 테스트'}
    plan['checklist']=[{'id':'check_'+i['id'],'issue_ids':[i['id']],'label':i['target_outcome'],
        'category':i['category'],'priority':n} for n,i in enumerate(plan['issues'],1)]
    if route=='single_pass':plan['strategy']['remaining_turns']=1
    calls=[script['calls'][0]]
    for call in script['calls'][1:]:
        if call['role']=='feedback_propose':
            for c in call['response']['candidates']:
                c['checklist_ids']=['check_'+i for i in c['issue_ids']]
                c['student_message']=c['action']
            calls.append(call)
        elif call['role']=='controller_review':
            revision=script['submissions'][sum(c['role']=='student_simulator' for c in calls)]['revision']
            calls.extend([{'role':'student_simulator','response':{'text':revision}},call])
    script['calls']=calls
    path=tmp_path/'script.json';path.write_text(json.dumps(script,ensure_ascii=False))
    return script,fixture_config(name).model_copy(update={'fixture_path':str(path)})

def test_one_button_one_phase_and_single_pass_roundtrip(tmp_path):
    script,cfg=script_for(tmp_path)
    app=Application(tmp_path/'runs',cfg,min_essay_chars=1)
    try:
        key=app.start({k:script['input'][k] for k in ['question','essay','score_on_start','rescore']})['id']
        initial=wait(app,key)
        assert initial['usage']['calls']==0
        assert initial['prescription']['execution']['next_step']=='score'
        assert app.tools.scoring_calls==0
        expected=[('score',0),('diagnose',1),('propose',2),('select',2),('simulate',3),('rescore',3),('review',4)]
        previous=initial
        for phase,calls in expected:
            s=previous['prescription']
            assert s['execution']['next_step']==phase
            with pytest.raises(Conflict):app.advance(key,{'state_version':s['state_version']+9})
            app.advance(key,{'state_version':s['state_version']})
            current=wait(app,key)
            assert current['job']['status']=='done',current.get('failure')
            assert current['usage']['calls']==calls
            assert current['prescription']['state_version']>s['state_version']
            trace=current['prescription']['execution']['transitions'][-1]
            assert trace['step']==phase
            if phase=='simulate':
                assert current['prescription']['current_text']==script['input']['essay']
                assert current['prescription']['latest_review'] is None
                assert current['prescription']['latest_response']['origin']=='llm_simulator'
            previous=current
        final=previous['prescription']
        assert final['status']=='completed' and final['turn']==1
        assert final['execution']['next_step'] is None
        assert final['current_text']==script['submissions'][0]['revision']
        assert final['checklist'][0]['status']=='resolved'
        assert final['history'][0]['review']['assessments']
        assert final['history'][0]['feedback'][0]['checklist_ids']
        assert app.tools.scoring_calls==2 and app.tools.feature_calls==0
        with pytest.raises(Conflict):app.advance(key,{'state_version':final['state_version']})
    finally:app.close()

def test_staged_macro_review_unlocks_micro_without_hidden_calls(tmp_path):
    script,cfg=script_for(tmp_path,'B','staged')
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        states=[]
        while state.execution['next_step']:
            state=engine.advance(state_version=state.state_version);states.append(state.model_copy(deep=True))
        selected=[s for s in states if s.execution['last_step']=='select']
        assert len(selected)==2
        assert selected[0].pending_feedback[0].issue_ids==['I_link']
        assert selected[1].pending_feedback[0].issue_ids==['I_space']
        assert selected[0].checklist[1].status=='open'
        assert selected[1].checklist[0].status=='resolved'
        assert state.status=='completed' and state.turn==2
        assert len(list((engine.store.path/'calls').glob('*.json')))==7
    finally:engine.close()

def test_same_issue_distinct_checklist_items_can_both_be_selected(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(3):s=engine.advance(state_version=s.state_version)
        original=s.candidates[0]
        extra=original.model_copy(deep=True);extra.candidate_id='another';extra.checklist_ids=['another_check']
        s.checklist.append(ChecklistItem(id='another_check',issue_ids=extra.issue_ids,label='독립적인 확인 사항',category='micro',priority=2))
        s.strategy.max_items=2;s.strategy.effort_budget=6
        selected,_,_=select([original,extra],s,s.current_text)
        assert len(selected)==2
        extra.checklist_ids=original.checklist_ids
        assert len(select([original,extra],s,s.current_text)[0])==1
    finally:engine.close()


def test_web_feedback_target_is_observed_not_an_edit_permission(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(3):s=engine.advance(state_version=s.state_version)
        candidate=s.candidates[0]
        candidate.allowed_spans=[Span(document_version=0,start=0,end=len(s.current_text),quote=s.current_text)]
        selected,records,_=select([candidate],s,s.current_text)
        assert len(selected)==1 and records[0]['decision']=='selected'
        # Provenance still matters; a fabricated quotation isn't valid data.
        candidate.allowed_spans[0].quote='없는 원문 인용'
        assert not select([candidate],s,s.current_text)[0]
    finally:engine.close()

def test_single_pass_replans_when_review_finds_remaining_work(tmp_path):
    script,cfg=script_for(tmp_path)
    review=script['calls'][-1]['response']
    review['issue_updates'][0]['status']='partial'
    review['assessments'][0]['outcome']='partial'
    review['next_strategy_delta']['remaining_turns']=1
    review['next_action']='continue';review['stop_reason']=None
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        while state.execution['last_step']!='review':state=engine.advance(state_version=state.state_version)
        assert state.status=='running' and state.execution['next_step']=='propose'
        assert state.routing.mode=='staged'
        assert state.turn==1 and state.checklist[0].status=='partial'
    finally:engine.close()



def test_no_change_finishes_after_diagnosis_without_inventing_feedback(tmp_path):
    script,cfg=script_for(tmp_path)
    plan=script['calls'][0]['response']
    plan.update(routing={'mode':'no_change','reason':'fixture: 실제 수정 없음'},issues=[],checklist=[])
    plan['strategy'].update(focus=[],remaining_turns=0)
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        for _ in range(2):state=engine.advance(state_version=state.state_version)
        assert state.status=='completed' and state.turn==0
        assert state.execution['next_step'] is None
        assert len(list((engine.store.path/'calls').glob('*.json')))==1
    finally:engine.close()


def test_cannot_apply_is_reviewed_as_limitation_without_fabricated_response(tmp_path):
    script,cfg=script_for(tmp_path)
    script['calls'][2]['response']={'text':None,'cannot_apply':'학생의 의도를 알 수 없음'}
    review=script['calls'][-1]['response']
    for a in review['assessments']:
        a['after_evidence']=copy.deepcopy(a['before_evidence'])
        a.update(uptake='not_applied',outcome='unresolved')
    review['issue_updates'][0].update(status='open',anchors=None,evidence=copy.deepcopy(review['assessments'][0]['before_evidence']))
    review['stop_reason']='uncertainty'
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        while state.execution['next_step']:state=engine.advance(state_version=state.state_version)
        assert state.current_text==script['input']['essay']
        assert state.latest_response['cannot_apply'] and state.latest_response['answer'] is None
        assert state.latest_review.assessments[0].outcome=='unresolved'
        assert engine.tools.scoring_calls==1
        record=read_json(engine.store.path/'calls/0004.json')
        assert record['input']['cannot_apply']=='학생의 의도를 알 수 없음'
        assert record['input']['student_answer'] is None
    finally:engine.close()


def test_existing_remaining_issue_is_merged_and_explicit_update_wins(tmp_path):
    from writing_feedback.store import data
    script,cfg=script_for(tmp_path)
    review=script['calls'][-1]['response']
    after=script['submissions'][0]['revision']
    existing=copy.deepcopy(script['calls'][0]['response']['issues'][0])
    existing.update(document_version=1,status='partial',title='갱신한 기존 이슈',
        anchors=[{'document_version':1,'start':0,'end':len(after),'quote':after}],
        evidence=copy.deepcopy(review['issue_updates'][0]['evidence']))
    review['new_or_remaining_issues']=[existing]
    review['assessments'][0]['summary']='표현이 명확해져 목표를 해결함'
    script['calls'][1]['response']['candidates'][0]['summary']='어색한 표현을 명확하게 고치기'
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        while state.execution['next_step']:state=engine.advance(state_version=state.state_version)
        assert len(state.issues)==1 and state.issues[0].status=='resolved'
        assert state.issues[0].title=='갱신한 기존 이슈'
        assert state.history[0]['refreshed_issue_ids']==[existing['id']]
        assert state.history[0]['feedback'][0]['summary']=='어색한 표현을 명확하게 고치기'
        assert state.latest_review.assessments[0].summary=='표현이 명확해져 목표를 해결함'
    finally:engine.close()


def test_failed_review_recovery_preserves_artifacts_without_resimulation_or_rescoring(tmp_path):
    script,cfg=script_for(tmp_path)
    good=copy.deepcopy(script['calls'][-1])
    bad=copy.deepcopy(good);bad['response']['issue_updates'][0]['issue_id']='unknown'
    script['calls'][-1:]=[bad,copy.deepcopy(bad),good]
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    app=Application(tmp_path/'runs',cfg,min_essay_chars=1)
    try:
        key=app.start({k:script['input'][k] for k in ['question','essay','score_on_start','rescore']})['id']
        detail=wait(app,key)
        while detail['job']['status']!='failed':
            app.advance(key,{'state_version':detail['prescription']['state_version']})
            detail=wait(app,key)
        assert detail['can_retry_review'] and app.tools.scoring_calls==2
        root=app.path(key)
        keep=['documents/v000.txt','documents/v001.txt','turns/0001/student_response.json',
              'turns/0001/diagnosis.json','turns/0001/diff.json','calls/0004.json','calls/0005.json']
        saved={f:(root/f).read_bytes() for f in keep}
        old=detail['prescription']['state_version']
        with pytest.raises(Conflict):app.recover_review(key,{'state_version':old-1})
        app.recover_review(key,{'state_version':old})
        result=wait(app,key)
        assert result['job']['status']=='done',result['failure']
        assert result['prescription']['status']=='completed'
        assert result['prescription']['state_version']>old
        assert result['prescription']['stop_reason']=='goals_met'
        assert result['prescription']['execution']['next_step'] is None
        assert result['prescription']['execution']['transitions'][-1]['from_version']==old
        assert result['usage']['calls']==6
        assert result['calls'][-1]['role']=='controller_review'
        assert result['calls'][-1]['context']['recovery']
        assert app.tools.scoring_calls==2 and not result['can_retry_review']
        assert all((root/f).read_bytes()==blob for f,blob in saved.items())
        assert len(result['prescription']['submission_hashes'])==1
        with pytest.raises(Conflict):app.recover_review(key,{'state_version':result['prescription']['state_version']})
    finally:app.close()


def test_controller_payloads_include_scores_but_not_raw_tool_output(tmp_path):
    from writing_feedback.roles import initial_input,review_input
    from writing_feedback.schemas import Input,DraftProfile
    from writing_feedback.store import data
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        for _ in range(2):state=engine.advance(state_version=state.state_version)
        sample=Input.model_validate(script['input'])
        before=initial_input(sample,state.diagnosis,cfg,None)
        previous=review_input(state,sample.essay,sample.essay,{},state.diagnosis,{},0)
        for r in state.diagnosis.scorer.rubric_scores:r.score+=1000
        state.diagnosis.scorer.raw={'score_interpretation':'비교용 점수 설명'}
        state.draft_profile.summary='이전 점수에 따른 설명'
        assert initial_input(sample,state.diagnosis,cfg,None)['rubric_scores']!=before['rubric_scores']
        assert 'raw' not in initial_input(sample,state.diagnosis,cfg,None)
        assert review_input(state,sample.essay,sample.essay,{},state.diagnosis,{},0)['current_rubric_scores']!=previous['current_rubric_scores']
        assert 'score_interpretation' not in DraftProfile.model_json_schema()['properties']
        assert 'score_interpretation' not in data(state.draft_profile)
        assert state.meta['profile_basis']=='text_requirements_and_rubrics'
    finally:engine.close()


def test_planner_does_not_author_checklist_and_feedback_sets_priority(tmp_path):
    from writing_feedback.schemas import InitialPlan,Strategy,StrategyDelta
    script,cfg=script_for(tmp_path,'B','staged')
    script['calls'][0]['response']['checklist']=[]
    first=script['calls'][1]['response']['candidates']
    for n,c in enumerate(first):
        c['checklist_ids']=[];c['priority']=n+3;c['summary']=f'피드백이 작성한 항목 {n}'
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(2):s=engine.advance(state_version=s.state_version)
        assert s.requirements and s.strategy and s.issues and s.checklist==[]
        assert 'checklist' not in InitialPlan.model_json_schema()['properties']
        assert 'remaining_turns' not in Strategy.model_json_schema()['properties']
        assert 'remaining_turns' not in StrategyDelta.model_json_schema()['properties']
        s=engine.advance(state_version=s.state_version)
        assert len(s.checklist)==len(first)
        assert [(c.label,c.priority) for c in s.checklist]==[(c['summary'],c['priority']) for c in first]
        assert all(c.checklist_ids for c in s.candidates)
    finally:engine.close()


def test_each_lookup_records_actual_version_paths_and_model_payload(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        states=[]
        while s.execution['next_step']:
            before=s.state_version;s=engine.advance(state_version=before)
            trace=s.execution['transitions'][-1];lookup=trace['lookup']
            if trace['step'] in {'score','select','rescore'}:
                assert lookup is None
            else:
                assert lookup['state_version']==before
                record=read_json(engine.store.path/f"calls/{lookup['call_id']}.json")
                assert record['lookup']['paths']==lookup['paths']
                assert '_prescription_lookup' not in record['input']
                if trace['step']=='propose':
                    assert record['input']['document']==script['input']['essay']
                    assert record['input']['strategy']['summary']==s.strategy.summary
                    assert '/strategy' in [p['path'] for p in lookup['paths']]
                    assert record['input']['checklist']==[]
                if trace['step']=='simulate':
                    assert record['input']['checklist'][0]['task_id']==s.pending_feedback[0].task_id
    finally:engine.close()


def test_new_workflow_continues_by_review_not_model_turn_count(tmp_path):
    script,cfg=script_for(tmp_path,'B','staged')
    for c in script['calls']:
        if c['role']=='controller_review':c['response']['next_strategy_delta']['remaining_turns']=0
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        while s.execution['next_step']:
            s=engine.advance(state_version=s.state_version)
            if s.execution['last_step']=='review' and s.turn==1:
                assert s.status=='running' and s.execution['next_step']=='propose'
                assert s.strategy.remaining_turns==cfg.max_turns-1
        assert s.turn==2 and s.status=='completed'
    finally:engine.close()


def test_resolved_criterion_not_repeated_while_another_same_issue_remains(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(3):s=engine.advance(state_version=s.state_version)
        candidate=s.candidates[0]
        s.checklist[0].status='resolved'
        selected,records,_=select(s.candidates,s,s.current_text)
        assert not selected and records[0]['reason']=='이미 해결·철회된 점검 항목'
        extra=candidate.model_copy(deep=True);extra.candidate_id='another';extra.checklist_ids=['remaining']
        s.checklist.append(ChecklistItem(id='remaining',label='다른 확인 사항',issue_ids=extra.issue_ids,category='micro',priority=2))
        selected,_,_=select([candidate,extra],s,s.current_text)
        assert [c.candidate_id for c in selected]==['another']
    finally:engine.close()


def test_provided_scores_skip_all_scoring_and_remain_original_only(tmp_path):
    from writing_feedback.roles import review_input
    from writing_feedback.store import data
    from writing_feedback.adapters import digest
    script,cfg=script_for(tmp_path)
    scores=[{'rubric_id':'provided_criterion','label':'사용자가 제공한 기준','score':2.5}]
    script['input'].update(score_on_start=False,rescore=False,rubric_scores=scores,score_source='외부 채점 입력')
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        assert state.execution['next_step']=='diagnose'
        while state.execution['next_step']:state=engine.advance(state_version=state.state_version)
        assert engine.tools.scoring_calls==0
        initial=read_json(engine.store.path/'calls/0001.json')['input']
        assert initial['rubric_scores']==data(state.baseline_diagnosis.scorer.rubric_scores)
        assert initial['rubric_scores'][0]['score']==2.5
        review=read_json(engine.store.path/'calls/0004.json')['input']
        assert review['current_rubric_scores']==[]
        assert review['original_rubric_scores']==initial['rubric_scores']
        assert review['original_scores_document_version']==0
        assert state.diagnosis.scorer.document_hash==digest(state.current_text)
        assert state.diagnosis.scorer.status=='unavailable'
        assert state.status=='completed'
    finally:engine.close()


def test_default_no_scores_never_calls_scorer(tmp_path):
    script,cfg=script_for(tmp_path)
    script['input'].pop('score_on_start');script['input'].pop('rescore')
    engine=Engine(tmp_path/'run',cfg)
    try:
        state=engine.initialize(script['input'])
        while state.execution['next_step']:state=engine.advance(state_version=state.state_version)
        assert engine.tools.scoring_calls==0
        assert read_json(engine.store.path/'calls/0001.json')['input']['rubric_scores']==[]
        assert state.status=='completed'
    finally:engine.close()


def test_export_incomplete_initial_plan_does_not_invent_result(tmp_path):
    from writing_feedback.reporting import export
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        engine.initialize(script['input'])
        report=export(engine.store.path).read_text()
        assert '초기 계획 미완료' in report and '초기 전략:' not in report
    finally:engine.close()
