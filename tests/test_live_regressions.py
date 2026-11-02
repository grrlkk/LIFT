"""Offline regressions for failures observed in the October 17 live pilot."""
import copy
import json
from pathlib import Path
import pytest

from test_stepwise import script_for
from writing_feedback.engine import Engine
from writing_feedback.ranking import select, evidence_valid
from writing_feedback.references import Citation, Profile, materialize, compact_payload
from writing_feedback.schemas import DraftProfile


def test_proposal_local_candidate_id_cannot_inherit_other_issue_resolution(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(3): s=engine.advance(state_version=s.state_version)
        previous=s.checklist[0]
        previous.status='resolved'
        new=s.issues[0].model_copy(deep=True);new.id='new-issue'
        s.issues.append(new)
        c=s.candidates[0]
        c.issue_ids=[new.id];c.checklist_ids=[]
        s.turn+=1
        engine._feedback_checklist(s)
        created=next(check for check in s.checklist if check.id in c.checklist_ids)
        assert created.id!=previous.id and created.status=='open'
        assert previous.issue_ids!=created.issue_ids
        assert select([c],s,s.current_text)[0]==[c]
    finally: engine.close()


def test_current_controller_focus_overrides_stale_dependency_without_silent_stop(tmp_path):
    script,cfg=script_for(tmp_path)
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        for _ in range(3): s=engine.advance(state_version=s.state_version)
        parent=s.issues[0].model_copy(deep=True)
        parent.id='macro-before';parent.category='macro';parent.restructure=True;parent.status='partial'
        s.issues.append(parent)
        s.issues[0].depends_on=[parent.id]
        s.strategy.focus=[s.issues[0].id];s.strategy.stage='micro'
        chosen,records,_=select(s.candidates,s,s.current_text,strict_stage=True)
        assert chosen
        assert records[0]['dependency_observation']['issue_ids']==[parent.id]
        # After review an old macro issue may have only a local correction left.
        s.issues[0].category='macro'
        chosen,records,_=select(s.candidates,s,s.current_text,strict_stage=True)
        assert chosen and records[0]['stage_observation']['current_stage']=='micro'
    finally: engine.close()


def test_controller_student_question_is_not_simulated_or_marked_resolved(tmp_path):
    script,cfg=script_for(tmp_path)
    plan=script['calls'][0]['response']
    i=plan['issues'][0]
    i.update(requires_student_input=True,student_question='실제로 어떤 경험을 했나요?')
    plan['requirements'][0]['satisfaction']='unmet'
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        while s.execution['next_step']: s=engine.advance(state_version=s.state_version)
        engine._student_tasks(s)
        assert s.status=='completed' and s.turn==0
        assert s.stop_reason=='student_input_required'
        assert not s.execution['completion']['goals_met']
        assert s.issues[0].status=='deferred'
        assert len(s.student_tasks)==1 and s.student_tasks[0]['answer'] is None
        assert s.current_text==script['input']['essay']
    finally: engine.close()


def test_student_only_issue_does_not_block_independent_revision(tmp_path):
    script,cfg=script_for(tmp_path)
    plan=script['calls'][0]['response']
    student=copy.deepcopy(plan['issues'][0]);student.update(id='needs-student',
        category='student_input',requires_student_input=True,student_question='의도한 뜻은 무엇인가요?')
    plan['issues'].append(student);plan['checklist']=[]
    Path(cfg.fixture_path).write_text(json.dumps(script,ensure_ascii=False))
    engine=Engine(tmp_path/'run',cfg)
    try:
        s=engine.initialize(script['input'])
        while s.execution['next_step']: s=engine.advance(state_version=s.state_version)
        assert s.turn==1 and s.current_text!=script['input']['essay']
        assert s.status=='completed' and not s.execution['completion']['goals_met']
        assert len(s.student_tasks)==1
    finally: engine.close()


def test_compact_citations_have_code_owned_versions_offsets_and_exact_text():
    text='첫 문장입니다. 둘째 문장입니다.'
    payload={'document':text,'document_version':3}
    value=Profile(current_level='검토',summary='확인',teaching_focus='표현',uncertainty='',
        evidence=[Citation(kind='quote',unit_ids=['v3:s2'],explanation='선택한 문장'),
                  Citation(kind='absence',unit_ids=[],explanation='전체 글에 요구 내용 없음')])
    resolved=materialize(value,payload,DraftProfile)
    assert resolved.document_version==3
    assert resolved.evidence[0].quote=='둘째 문장입니다.'
    assert resolved.evidence[1].scope.quote==text
    evidence_valid(resolved.evidence,text,3)
    view=compact_payload(payload)
    assert 'document' not in view and view['document_units'][1]['id']=='s2'
    value.evidence[0].unit_ids=['v0:s2']
    with pytest.raises(ValueError,match='Unknown or changed sentence ID'):materialize(value,payload,DraftProfile)


def test_response_parser_uses_explicit_final_phase_and_preserves_commentary():
    from writing_feedback.providers import final_response
    metadata={'raw_output':[
        {'type':'message','phase':'commentary','content':[{'type':'output_text','text':'{"wrong":1}'}]},
        {'type':'message','phase':'final_answer','content':[{'type':'output_text','text':'{"right":2}'}]}]}
    assert final_response('{"wrong":1}{"right":2}',metadata)=='{"right":2}'
    assert final_response('{"plain":3}',{})=='{"plain":3}'


def test_bare_ids_are_document_local_and_old_citations_map_only_exact_unchanged_text():
    value=Profile(current_level='검토',summary='확인',teaching_focus='표현',uncertainty='',
        evidence=[Citation(kind='quote',unit_ids=['s2'],explanation='현재 문장')])
    payload={'before':'첫 문장입니다. 둘째 문장입니다.','before_document_version':0,
             'after':'새 첫 문장입니다. 둘째 문장입니다.','after_document_version':1}
    out=materialize(value,payload,DraftProfile)
    assert out.evidence[0].quote=='둘째 문장입니다.' and out.evidence[0].document_version==1
    value.evidence[0].unit_ids=['v0:s2']
    assert materialize(value,payload,DraftProfile).evidence[0].quote=='둘째 문장입니다.'
    value.evidence[0].unit_ids=['v0:s1']
    # Exact substrings are preserved too; no index-based substitution of changed text.
    assert materialize(value,payload,DraftProfile).evidence[0].quote=='첫 문장입니다.'
    payload['after']='전혀 다른 내용입니다. 둘째 문장입니다.'
    with pytest.raises(ValueError):materialize(value,payload,DraftProfile)


def test_compact_schema_never_asks_model_to_count_character_offsets():
    from writing_feedback.references import Initial,Proposals,Review
    for schema in (Initial,Proposals,Review):
        output=json.dumps(schema.model_json_schema())
        assert '"start"' not in output and '"end"' not in output
        assert '"document_version"' not in output


def test_review_payload_contains_both_complete_versions_after_compaction():
    from writing_feedback.adapters import bootstrap,units
    from writing_feedback.schemas import Config
    bootstrap(Config())
    before='첫 문장입니다. 원래 둘째 문장입니다.'
    after='수정된 첫 문장입니다. 새 둘째 문장입니다. 마지막 문장입니다.'
    payload={'before':before,'after':after,'before_document_version':0,'after_document_version':1,
             'after_units':units(after,1),'feedback':[]}
    result=compact_payload(payload)
    assert [u['text'] for u in result['before_units']]==[u['text'] for u in units(before,0)]
    assert [u['text'] for u in result['after_units']]==[u['text'] for u in units(after,1)]
    assert result['after_units'][-1]=={'id':'s3','text':'마지막 문장입니다.'}
    assert 'before' not in result and 'after' not in result
