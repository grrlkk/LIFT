"""Role-specific views of the shared prescription, with auditable JSON paths."""
from .adapters import units
from .schemas import InitialPlan, Proposals, Rendered, Review, CapacityPlan
from .store import data
from . import references


def prescription_view(state, fields):
    """Read explicit JSON pointers; no model call, fuzzy retrieval, or executable query."""
    root=data(state)
    result={}
    for name,path in fields.items():
        value=root
        for part in path.lstrip('/').split('/'):
            part=part.replace('~1','/').replace('~0','~')
            value=value[int(part)] if isinstance(value,list) else value[part]
        result[name]=value
    result['_prescription_lookup']={'state_version':state.state_version,'reader':'code',
        'paths':[{'input_field':name,'path':path} for name,path in fields.items()]}
    return result


def rubric_catalog(diagnosis):
    return [{'rubric_id':r.rubric_id,'label':r.label} for r in diagnosis.scorer.rubric_scores]


def initial_input(sample, diagnosis, config, rubric_text, state=None):
    payload={'question':sample.question,'document':sample.essay,'document_version':0}
    if state is not None:
        payload=prescription_view(state,{'question':'/meta/question','document':'/current_text',
                                        'document_version':'/current_document/version','score_input':'/diagnosis'})
        payload.pop('score_input')
    return {**payload,'units':units(sample.essay,0),'rubric_text':rubric_text,
        'rubric_catalog':rubric_catalog(diagnosis),
        'rubric_scores':data(diagnosis.scorer.rubric_scores),
        'score_context':{'document_version':0,'status':diagnosis.scorer.status,'source':diagnosis.scorer.backend,'note':diagnosis.scorer.reason},
        'defaults':{'max_items':config.max_items,'effort_budget':config.effort_budget}}


def feedback_input(state, text, recent=None):
    payload=prescription_view(state,{'question':'/meta/question','document':'/current_text',
        'document_version':'/current_document/version','requirements':'/requirements',
        'support_profile':'/support_profile','strategy':'/strategy','draft_profile':'/draft_profile',
        'routing':'/routing','checklist':'/checklist','issues':'/issues','student_tasks':'/student_tasks'})
    issues=payload.pop('issues');tasks=payload.pop('student_tasks')
    # Older CLI states keep their text in an immutable external document snapshot.
    payload['document']=text
    if not state.execution:payload.pop('_prescription_lookup')
    return {**payload,'units':units(text,state.current_document.version),
        'execution_mode':state.execution.get('mode') if state.execution else 'student',
        'checklist_author': 'feedback' if state.execution and state.execution.get('workflow')=='plan_then_feedback' else 'legacy_controller',
        'active_issues':[i for i in issues if i['status'] not in {'resolved','invalidated'}
                         and not (i['status']=='deferred' and i['requires_student_input'])],
        'student_tasks':tasks,
        'closed_issue_ids':[i['id'] for i in issues if i['status'] in {'resolved','invalidated'}],
        'confirmed_student_answers':[{'task_id':t['task_id'],'answer':t['answer'],'origin':t.get('origin','unknown')} for t in tasks if t.get('answer')],
        'recent':recent}


def review_input(state, before, after, response, diagnosis, diff, next_version):
    payload=prescription_view(state,{'question':'/meta/question','before':'/current_text',
        'before_document_version':'/current_document/version','feedback':'/pending_feedback',
        'routing':'/routing','checklist':'/checklist','requirements':'/requirements',
        'issues':'/issues','previous_strategy':'/strategy','turn':'/turn',
        'previous_unsuccessful_counts':'/unsuccessful','student_tasks':'/student_tasks',
        'baseline_score_input':'/baseline_diagnosis'})
    payload.pop('baseline_score_input')
    tasks=payload.pop('student_tasks')
    payload['before']=before
    if not state.execution:payload.pop('_prescription_lookup')
    return {**payload,'after':after,'after_document_version':next_version,'after_units':units(after,next_version),
        'student_answer':response.get('answer'),'student_response_origin':response.get('origin'),
        'cannot_apply':response.get('cannot_apply'),
        'student_tasks':tasks,
        'confirmed_student_answers':[{'task_id':t['task_id'],'answer':t['answer'],'origin':t.get('origin','unknown')} for t in tasks if t.get('answer')],
        'diff':diff,'rubric_catalog':rubric_catalog(state.baseline_diagnosis or diagnosis),
        'original_rubric_scores':data((state.baseline_diagnosis or state.diagnosis).scorer.rubric_scores) if state.baseline_diagnosis or state.current_document.version==0 else [],
        'original_scores_document_version':0,
        'current_rubric_scores':data(diagnosis.scorer.rubric_scores),
        'current_score_context':{'document_version':next_version,'status':diagnosis.scorer.status,'note':diagnosis.scorer.reason},
        'remaining_capacity':state.strategy.max_turns-state.turn}


class Controller:
    def __init__(self, provider): self.provider=provider
    def initial(self, payload, validate):
        return references.request(self.provider,'controller_initial',payload,InitialPlan,references.Initial,validate)
    def review(self, payload, validate):
        return references.request(self.provider,'controller_review',payload,Review,references.Review,validate)
    def capacity(self, payload, validate):
        return self.provider.request('controller_review',{**payload,'mode':'capacity_replan'},CapacityPlan,validate)


class Feedback:
    def __init__(self, provider): self.provider=provider
    def propose(self, payload, validate):
        return references.request(self.provider,'feedback_propose',payload,Proposals,references.Proposals,validate)
    def render(self, selected, state, text):
        def validate(result):
            if sorted(x.candidate_id for x in result.items) != sorted(c.candidate_id for c in selected):
                raise ValueError('선택한 과제마다 정확히 한 학생용 설명 필요')
            if any(not x.student_message.strip() for x in result.items):
                raise ValueError('빈 학생용 피드백')
        return self.provider.request('feedback_render', {'selected_tasks':data(selected),
            'source_context':[s.quote for c in selected for s in c.allowed_spans],
            'support_profile':data(state.support_profile)}, Rendered,validate)
