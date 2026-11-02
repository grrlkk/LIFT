import test from 'node:test';
import assert from 'node:assert/strict';
import { stagesFor, currentStage, strategyChanges, prescriptionAt, essayLength, replanStory } from './workflow.js';
const get=(d,id,turn=1)=>stagesFor(d,turn).find(s=>s.id===id);

test('causal view uses the actual subsequent checklist and never invents a micro step',()=>{
 const detail={prescription:{history:[{turn:1,strategy_before:{stage:'macro'},strategy_after:{stage:'micro'},review:{next_action:'replan',reason:'구성 해결, 띄어쓰기 남음'}}]},turns:[
  {turn:1,after_state:{status:'running'}},{turn:2,feedback:[{task_id:'t2',summary:'띄어쓰기 수정'}]}]};
 const story=replanStory(detail,1);
 assert.equal(story.title,'내용·구성 → 문법·맞춤법·표현');
 assert.equal(story.nextFeedback[0].summary,'띄어쓰기 수정');
 assert.equal(story.reason,'구성 해결, 띄어쓰기 남음');
 assert.equal(story.microPlanned,true);
 detail.prescription.history[0].strategy_after.stage='macro';
 detail.prescription.history[0].review.next_action='stop';
 detail.turns[0].after_state.status='completed';
 const ended=replanStory(detail,1);
 assert.equal(ended.title,'내용·구성 → 종료');
 assert.equal(ended.microPlanned,false);
 assert.equal(replanStory({},1).title,'수정 결과를 보고 결정');
});

test('empty form has no model result or simulated completion',()=>{
  assert(stagesFor(null).every(s=>s.status==='waiting' && s.output==null));
});
test('running phase comes from backend job and completed output from artifacts',()=>{
  const d={input:{question:'q',essay:'text'},job:{status:'running',stage:'scoring',turn:0}};
  assert.equal(get(d,'input').status,'done');assert.equal(get(d,'score').status,'running');
  assert.equal(get(d,'diagnosis').status,'waiting');
  d.job.stage='diagnosing';d.initial_diagnosis={scorer:{status:'available',rubric_scores:[]}};
  assert.equal(get(d,'score').status,'done');assert.equal(get(d,'diagnosis').status,'running');
  assert.equal(currentStage(stagesFor(d),d,1),'diagnosis');
});
test('scores cannot create a diagnosis, checklist, review, or success',()=>{
  const d={job:{status:'done'},initial_diagnosis:{scorer:{status:'available',rubric_scores:[{score:9}]}},turns:[]};
  for(const id of ['diagnosis','prescription','checklist','review','replan'])assert.equal(get(d,id).status,'waiting');
});
test('each turn reads its own candidate and selection artifacts',()=>{
  const d={job:{status:'done'},turns:[{turn:1,candidates:{candidates:[{action:'first'}]},selection:[]},{turn:2,candidates:{candidates:[{action:'second'}]},selection:[{decision:'selected'}]}]};
  assert.equal(get(d,'candidates',2).output.candidates[0].action,'second');
  assert.equal(get(d,'selection',1).status,'done');
  assert.equal(get(d,'selection',2).summary,'1개 선택 · 0개 보류·제외');
});
test('failed output is visible and a real repair stays running',()=>{
  const d={job:{status:'failed'},calls:[{role:'controller_initial',status:'invalid',context:{turn:0}}]};
  assert.equal(get(d,'diagnosis').status,'error');
  d.job={status:'running',stage:'diagnosing',turn:0};assert.equal(get(d,'diagnosis').status,'running');
});
test('student answer does not fabricate a rescore stage',()=>{
  const d={job:{status:'done'},turns:[{turn:1,response:{kind:'answer',answer:'a',revision:null}}]};
  assert(!get(d,'rescore'));assert.equal(get(d,'response').output.answer,'a');
  assert.equal(get(d,'review').status,'waiting');
});
test('plan changes are a comparison of stored strategy fields',()=>{
  assert.deepEqual(strategyChanges({max_items:2,remaining_turns:2},{max_items:1,remaining_turns:3}),[
    {key:'max_items',before:2,after:1},{key:'remaining_turns',before:2,after:3}]);
});
test('prescription replay never leaks a future checklist or review into diagnosis',()=>{
  const initial={state_version:1,pending_feedback:[]};
  const pending={state_version:2,pending_feedback:[{task_id:'t1'}]};
  const after={state_version:3,pending_feedback:[]};
  const d={initial_plan:{draft_profile:{current_level:'진단'}},initial_prescription:initial,
    prescription:after,turns:[{turn:1,before_state:initial,pending_state:pending,after_state:after}]};
  assert.equal(prescriptionAt(d,1,'score'),null);
  assert.deepEqual(prescriptionAt(d,1,'diagnosis').pending_feedback,[]);
  assert.equal(prescriptionAt(d,1,'selection'),initial);
  assert.equal(prescriptionAt(d,1,'review'),pending);
  assert.equal(prescriptionAt(d,1,'replan'),after);
  assert.equal(prescriptionAt(d,2,'candidates'),null);
});
test('length policy counts code points and ignores only outer whitespace',()=>{
  assert.equal(essayLength('  한 글🙂\n'),4);
  assert.equal(essayLength('가'.repeat(599)),599);
  assert.equal(essayLength('가'.repeat(600)),600);
});

import {scenarioTurn,planTransition} from './workflow.js';
test('scenario inspection uses historical plans, never the newest plan',()=>{
 const d={initial_plan:{strategy:{stage:'macro'}},prescription:{turn:2,strategy:{stage:'micro'},latest_response:{revision:'future'},history:[{turn:1,strategy_before:{stage:'macro'},strategy_after:{stage:'macro'},review:{next_action:'replan'},feedback:[{task_id:'t1'}]}]},turns:[{turn:1,after_state:{status:'running'}}]};
 const t=scenarioTurn(d,1);assert.equal(t.after.stage,'macro');assert.equal(t.response,null);assert.equal(t.feedback[0].task_id,'t1');
});
test('scenario shows pending revision only in its own turn',()=>{
 const d={prescription:{turn:2,latest_response:{revision:'new',diff:{changed_sentences:[{before:'a',after:'b'}]}},history:[]},turns:[]};
 assert.equal(scenarioTurn(d,2).response.revision,'new');assert.equal(scenarioTurn(d,1).response,null);
});
test('unexecuted review has no fabricated transition or result',()=>{
 const d={initial_plan:{strategy:{stage:'macro'}},prescription:{turn:0,candidates:[{candidate_id:'c'}],history:[]},turns:[]};
 const t=scenarioTurn(d,1);assert.equal(t.review,null);assert.equal(t.after,null);assert.equal(t.before.stage,'macro');assert.equal(t.candidates.length,1);
});
test('replanning shows a reduced assignment even when the macro stage stays the same',()=>{
 const t={before:{stage:'macro',max_items:2,scaffold:'decompose',focus:['a','b']},after:{stage:'macro',max_items:1,scaffold:'question',focus:['b'],summary:'남은 연결만 묻는다'},review:{next_action:'replan'},status:'running'};
 const result=planTransition(t);assert.equal(result.label,'계획 조정');assert.equal(result.summary,'남은 연결만 묻는다');assert(result.changes.includes('과제 분량 2 → 1개 이내'));
});
test('a stop proposal does not falsely label an uncompleted run successful',()=>{
 const t={before:{stage:'macro'},after:{stage:'macro'},review:{next_action:'stop',reason:'종료 제안'},status:'running'};
 assert.notEqual(planTransition(t).label,'수정 종료');
 t.status='stopped';assert.equal(planTransition(t).label,'실행 중단');
 t.status='completed';assert.equal(planTransition(t).label,'수정 종료');
});
test('elapsed turn capacity is not itself a changed educational plan',()=>{
 const t={before:{stage:'micro',max_items:1,remaining_turns:3},after:{stage:'micro',max_items:1,remaining_turns:2},review:{next_action:'continue'},status:'running'};
 assert.equal(planTransition(t).label,'계획 유지');
});

import {kananaTotal,comparisonDrafts,comparisonLabels,comparisonGroups,initialPlanContrast,comparisonStory,changesForTask} from './workflow.js';
const scoredDraft=(id,score,essay='가'.repeat(600))=>({id,input:{question:'same question',essay},initial_plan:{strategy:{stage:'micro'}},initial_diagnosis:{scorer:{status:'available',backend:'precomputed:verak.v3.score.kanana.KananaScorer',model_or_tool_version:'frozen-v1',rubric_scores:Array.from({length:8},(_,i)=>({rubric_id:'r'+i,score,min_score:1,max_score:9}))}}});
test('comparison totals require eight real original Kanana scores, never fabricated or revision scores',()=>{
 const d=scoredDraft('one',7);assert.equal(kananaTotal(d).total,56);
 d.initial_diagnosis.scorer.status='error';assert.equal(kananaTotal(d),null);
 d.initial_diagnosis.scorer.status='available';d.initial_diagnosis.scorer.backend='provided';assert.equal(kananaTotal(d),null);
 d.initial_diagnosis.scorer.backend='fixture';assert.equal(kananaTotal(d),null);
 d.initial_diagnosis.scorer.backend='verak.v3.score.kanana.KananaScorer';d.initial_diagnosis.scorer.rubric_scores.pop();assert.equal(kananaTotal(d),null);
 d.prescription={pending_diagnosis:scoredDraft('revision',9).initial_diagnosis};assert.equal(kananaTotal(d),null);
});
test('comparison selects different originals for exactly the same question and deduplicates retries',()=>{
 const high=scoredDraft('high',8),low=scoredDraft('low',4,'나'.repeat(600)),other=scoredDraft('other',9,'다'.repeat(600));other.input.question='other question';
 const unscored={...high,id:'unscored',initial_diagnosis:null},short=scoredDraft('short',9,'short');
 assert.deepEqual(comparisonDrafts([unscored,low,other,high,short],'same question').map(d=>d.id),['high','low']);
});
test('good and weak are relative labels only for comparable non-tied totals',()=>{
 const a=scoredDraft('a',8),b=scoredDraft('b',4);assert.deepEqual(comparisonLabels([a,b]),['좋은 글','안좋은 글']);
 assert.deepEqual(comparisonLabels([b,a]),['안좋은 글','좋은 글']);
 b.initial_diagnosis.scorer.model_or_tool_version='other';assert.deepEqual(comparisonLabels([a,b]),['글 A','글 B']);
 assert.deepEqual(comparisonLabels([a,null]),['글 A','글 B']);
 assert.deepEqual(comparisonLabels([a,a]),['글 A','글 B']);
});
test('replanning evidence selects actual changes inside the selected task scope',()=>{
 const inScope={before:'target',before_sentences:[{start:5,end:10}]},elsewhere={before:'elsewhere',before_sentences:[{start:20,end:30}]};
 const t={diff:{changed_sentences:[elsewhere,inScope]}},task={allowed_spans:[{start:4,end:11}]};
 assert.deepEqual(changesForTask(t,task),[inScope]);assert.deepEqual(changesForTask(t,null),[]);
});
test('topic ranking defaults to the largest comparable original-score gap',()=>{
 const high=scoredDraft('high',8),low=scoredDraft('low',3,'나'.repeat(600));
 const a=scoredDraft('a',7),b=scoredDraft('b',6,'다'.repeat(600));a.input.question=b.input.question='second question';
 const incompatible=scoredDraft('incompatible',1,'라'.repeat(600));incompatible.initial_diagnosis.scorer.model_or_tool_version='different-device';
 const groups=comparisonGroups([a,b,low,high,incompatible]);
 assert.equal(groups.length,2);assert.equal(groups[0].gap,40);assert.deepEqual(groups[0].ids,['high','low']);
 assert.equal(groups[1].gap,8);
});

test('the figure default requires recorded local and structural plans, not a score gap',()=>{
 const high=scoredDraft('h',8),low=scoredDraft('l',2,'나'.repeat(600));
 high.initial_plan.routing={mode:'staged'};high.initial_plan.strategy.stage='macro';
 low.initial_plan.routing={mode:'staged'};low.initial_plan.strategy.stage='macro';
 const group=comparisonGroups([high,low])[0];
 assert.equal(initialPlanContrast(group),false);
 high.initial_plan.routing.mode='single_pass';high.initial_plan.strategy.stage='micro';
 assert.equal(initialPlanContrast(group),true);
 low.initial_plan.strategy.stage='clarify';assert.equal(initialPlanContrast(group),false);
});
test('a real contrast can use a different good draft while retaining the highest-scored macro draft',()=>{
 const highest=scoredDraft('highest',9),local=scoredDraft('local',8,'라'.repeat(600)),weak=scoredDraft('weak',3,'나'.repeat(600));
 for(const d of [highest,weak]){d.initial_plan.routing={mode:'staged'};d.initial_plan.strategy.stage='macro';}
 local.initial_plan.routing={mode:'single_pass'};
 const group=comparisonGroups([highest,local,weak])[0];
 assert.deepEqual(group.ids,['local','weak']);assert.equal(group.gap,40);
 assert.equal(group.details.length,3);assert.equal(group.details[0].id,'highest');
});
test('a micro stage with a content issue must not be described as micro-only',()=>{
 const plan={routing:{mode:'single_pass'},strategy:{stage:'micro'},requirements:[{satisfaction:'met'}],
  strengths:[{explanation:'원문에서 확인한 강점'}],issues:[{category:'macro'},{category:'micro'}]};
 const story=comparisonStory(plan);
 assert.equal(story.title,'미시 보완 중심');assert.equal(story.scope,'내용 보완도 포함');
 assert.deepEqual(story.statePoints,['원문에서 확인한 강점']);
 plan.issues.shift();assert.equal(comparisonStory(plan).title,'미시 보완만');
 plan.requirements[0].satisfaction='uncertain';assert.notEqual(comparisonStory(plan).title,'미시 보완만');
});
test('clarification and no-change plans keep their actual meaning in figure captions',()=>{
 const p={strategy:{stage:'clarify'},routing:{mode:'staged'},draft_profile:{summary:'경험 확인이 필요'},requirements:[{satisfaction:'uncertain'}]};
 assert.equal(comparisonStory(p).title,'내용·의도 확인 우선');
 assert.equal(comparisonStory(p).requirementSummary,'문항 요구 0/1 충족');
 p.routing.mode='no_change';assert.equal(comparisonStory(p).title,'수정 없이 종료');
 assert.deepEqual(comparisonStory(p).steps,['종료']);assert.equal(comparisonStory(null),null);
});
