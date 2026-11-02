export const words = {
  awaiting_revision:'수정본 대기', awaiting_answer:'답변 대기', completed:'완료', stopped:'종료', failed:'오류', queued:'대기', running:'실행 중', done:'완료', waiting:'미실행', error:'오류',
  macro:'내용·구성', micro:'문장·표현', student_input:'학생 질문', mixed:'혼합', clarify:'의도 확인',
  open:'미해결', partial:'일부', resolved:'해결', unresolved:'미해결', uncertain:'판단 유보', deferred:'보류', invalidated:'철회',
  applied:'반영', not_applied:'미반영', met:'충족', unmet:'보완 필요', not_applicable:'해당 없음',
  selected:'선택', deferred_dependency:'선행 과제 대기', deferred_strategy:'전략상 보류', deferred_budget:'분량상 보류', rejected_invalid:'후보 제외',
  continue:'계속', replan:'계획 변경', ask_student:'학생에게 질문', stop:'종료',
  direct_task:'구체적 과제', question:'질문', hint:'힌트', sentence_starter:'시작 문장', decompose:'과제 나누기',
  controller_initial:'총괄 · 초기 진단', controller_review:'총괄 · 검토', feedback_propose:'피드백 · 후보 작성', feedback_render:'피드백 · 표현',
  student_simulator:'학생 LLM · 수정·답변', single_pass_reviewed:'한 차례 수정·검토 완료',
  goals_met:'필요한 목표를 해결했습니다.', budget_exhausted:'실행 한도에 도달했습니다.', uncertainty:'추가 확인이 필요합니다.', no_progress:'진행 상황을 다시 살펴볼 시점입니다.', low_expected_value:'추가 지도 여부를 확인합니다.',
  student_input_required:'검토 완료 · 학생의 추가 답변이 필요합니다.', controller_finished:'총괄 검토 완료 · 남은 과제는 별도 기록했습니다.', deferred_student:'학생 답변 대기',
};
export const word = key => words[key] || key || '—';
export const money = value => '$' + Number(value || 0).toFixed(4);
export const busy = detail => ['queued','running'].includes(detail?.job?.status);
export const essayLength = text => [...text.trim()].length;

// Only an original-draft result from the verified scorer may be called Kanana.
// User-entered scores, fixtures, failed results and later revision scores are excluded.
export function kananaTotal(detail) {
 const s=detail?.initial_diagnosis?.scorer,rows=s?.rubric_scores||[];
 if(s?.status!=='available'||!/^((precomputed:)*verak\.v3\.score\.kanana\.KananaScorer)$/.test(s.backend||'')||rows.length!==8)return null;
 if(new Set(rows.map(r=>r.rubric_id)).size!==8||rows.some(r=>!Number.isFinite(r.score)||r.min_score!==1||r.max_score!==9||r.score<1||r.score>9))return null;
 return {total:rows.reduce((sum,r)=>sum+r.score,0),max:72,version:s.model_or_tool_version,
  signature:rows.map(r=>r.rubric_id).sort().join('|'),rows};
}

export function comparisonDrafts(details,question) {
 const byEssay=new Map();
 const timestamp=d=>d.calls?.find(c=>c.role==='controller_initial')?.started_at||d.job?.created_at||'';
 for(const d of details) {
  if(!d?.initial_plan||d.input?.question!==question||essayLength(d.input?.essay||'')<600)continue;
  const old=byEssay.get(d.input.essay),score=kananaTotal(d),previous=kananaTotal(old);
  if(!old||(score&&!previous)||(!!score===!!previous&&timestamp(d)>timestamp(old)))byEssay.set(d.input.essay,d);
 }
 return [...byEssay.values()].sort((a,b)=>(kananaTotal(b)?.total??-1)-(kananaTotal(a)?.total??-1));
}

export function comparisonLabels(details) {
 const [a,b]=details.map(kananaTotal);
 if(!a||!b||!a.version||a.version!==b.version||a.signature!==b.signature||a.total===b.total)return ['글 A','글 B'];
 return a.total>b.total?['좋은 글','안좋은 글']:['안좋은 글','좋은 글'];
}

// Rank actual, same-question pairs within a single scorer configuration.
export function comparisonGroups(details) {
 const groups=[];
 for(const question of new Set(details.map(d=>d.input?.question).filter(Boolean))){
  const drafts=comparisonDrafts(details,question);
  if(drafts.length<2)continue;
  const configurations=new Map();let best=null,contrast=null;
  for(const d of drafts){
   const score=kananaTotal(d);if(!score?.version)continue;
   const key=JSON.stringify([score.version,score.signature]);
   if(!configurations.has(key))configurations.set(key,[]);
   configurations.get(key).push(d);
  }
  for(const same of configurations.values()){
   if(same.length<2)continue;
   const gap=kananaTotal(same[0]).total-kananaTotal(same.at(-1)).total;
   if(!best||gap>best.gap)best={gap,ids:[same[0].id,same.at(-1).id]};
   for(const high of same.filter(d=>d.initial_plan.routing?.mode==='single_pass'&&d.initial_plan.strategy?.stage==='micro')){
    for(const low of same.filter(d=>d.initial_plan.routing?.mode==='staged'&&d.initial_plan.strategy?.stage==='macro')){
     const gap=kananaTotal(high).total-kananaTotal(low).total;
     if(gap>0&&(!contrast||gap>contrast.gap))contrast={gap,ids:[high.id,low.id]};
    }
   }
  }
  // An illustration contrasts decisions when possible; all other drafts remain selectable.
  const pair=contrast||best;
  groups.push({question,details:drafts,gap:pair?.gap??null,ids:pair?.ids||[drafts[0].id,drafts.at(-1).id]});
 }
 return groups.sort((a,b)=>(b.gap??-1)-(a.gap??-1)||a.question.localeCompare(b.question));
}

// Figure selection is based on the recorded decisions, never on score thresholds.
// The full topic list still ranks by score gap; an explicit URL choice takes precedence.
export function initialPlanContrast(group) {
 const [a,b]=(group?.ids||[]).map(id=>group.details.find(d=>d.id===id)?.initial_plan);
 return a?.routing?.mode==='single_pass'&&a?.strategy?.stage==='micro'
  &&b?.routing?.mode==='staged'&&b?.strategy?.stage==='macro';
}

export function comparisonStory(plan) {
 if(!plan)return null;
 const issues=(plan.issues||[]).filter(i=>!['resolved','invalidated'].includes(i.status));
 const stage=plan.strategy?.stage,mode=plan.routing?.mode;
 const local=mode==='single_pass'&&stage==='micro';
 const requirements=plan.requirements||[],met=requirements.filter(r=>r.satisfaction==='met').length;
 const microOnly=local&&issues.length>0&&issues.every(i=>i.category==='micro')&&met===requirements.length;
 const noChange=mode==='no_change';
 const planText=[plan.strategy?.summary,plan.strategy?.decision_reason,plan.routing?.reason].filter(Boolean).join(' ');
 const expressionLater=stage==='macro'&&/(?:이후|그다음|뒤|후에|다음으로)[^.\n]*(?:표현|맞춤법|띄어쓰기)/.test(planText);
 return {
  stateTitle:noChange?'추가 수정이 필요 없는 글':local&&met===requirements.length?'요구 충족 · 큰 틀 유지':local?'큰 틀을 유지할 수 있는 글':stage==='macro'?'내용·구성 보완 필요':stage==='clarify'?'학생의 확인이 필요한 글':'여러 범위를 함께 보완할 글',
  statePoints:local||noChange
   ? (plan.routing?.reason?[plan.routing.reason.match(/^[\s\S]*?(?:[.!?](?:\s|$)|$)/)?.[0].trim()]:plan.strengths?.length?plan.strengths.slice(0,2).map(e=>e.explanation):[plan.draft_profile?.summary||plan.reason]).filter(Boolean)
   : [plan.draft_profile?.summary?.trim().split(/(?<=[.!?])\s+/).at(-1)||plan.reason].filter(Boolean),
  requirementSummary:requirements.length?`문항 요구 ${met}/${requirements.length} 충족`:'문항 요구 판단 기록 없음',
  title:noChange?'수정 없이 종료':microOnly?'미시 보완만':local?'미시 보완 중심':stage==='macro'?'거시 보완 우선':stage==='clarify'?'내용·의도 확인 우선':word(stage)+'부터',
  // Keep the actual scope visible even if the model's stage says "micro".
  scope:local&&issues.some(i=>i.category==='macro')?'내용 보완도 포함':null,
  steps:noChange?['종료']:local?['큰 틀 유지','한 차례 다듬기']:stage==='macro'?['내용·구성 먼저',expressionLater?'문장·표현은 이후':'결과 보고 다음 계획']:stage==='clarify'?['학생에게 확인','답변 보고 다음 계획']:['현재 목표부터','결과 보고 다음 계획'],
 };
}

export function changesForTask(turn,task) {
 const changes=turn.diff?.changed_sentences||[],spans=task?.allowed_spans||[];
 return changes.filter(c=>(c.before_sentences||[]).some(s=>spans.some(p=>s.start<p.end&&p.start<s.end)));
}

// Only labels/topology are static. Status and contents come from saved engine artifacts.
export function stagesFor(detail, turn=1) {
  const t = detail?.turns?.find(t=>t.turn===turn);
  const activeTurn = detail?.job?.turn ?? detail?.prescription?.turn ?? 0;
  const phase = detail?.job?.stage;
  const active = (stages, expectedTurn) => busy(detail) && stages.includes(phase) && activeTurn===expectedTurn;
  const callsFor = (role, contextTurn) => (detail?.calls||[]).filter(c=>c.role===role && (c.context?.turn===contextTurn || (contextTurn===0 && !c.context && role==='controller_initial')));
  const errorFor = (role, contextTurn) => !busy(detail) && callsFor(role,contextTurn).at(-1)?.status && callsFor(role,contextTurn).at(-1)?.status!=='validated';
  const stage=(id,title,actor,output,options={})=>({id,title,actor,output,turn,...options,
    status: options.running?'running':options.error?'error':output!==null&&output!==undefined?'done':'waiting'});
  const result=[];
  if(turn===1) {
    result.push(stage('input','문항과 글 접수','학생',detail?.input,{summary:detail?.input?`${[...detail.input.essay].length}자 · 입력한 원문 보존`:'문항과 학생 글을 입력하세요.'}));
    const score=detail?.initial_diagnosis?.scorer;
    result.push(stage('score','Kanana 채점','도구',score,{running:active(['scoring'],0),error:score&&score.status!=='available',summary:score?`${score.rubric_scores.length}개 항목 · ${score.status==='available'?'채점 완료':'채점 오류'}`:'입력한 글을 기존 LoRA 채점기로 채점합니다.'}));
    const plan=detail?.initial_plan;
    result.push(stage('diagnosis','글의 수준과 문제 진단','총괄',plan,{running:active(['diagnosing'],0),error:errorFor('controller_initial',0),calls:callsFor('controller_initial',0),
      summary:plan?.draft_profile?.current_level || (plan?`${plan.issues.length}개 이슈 확인`:'글 자체를 읽고 수준을 판단합니다.')}));
    const prescription=detail?.initial_prescription;
    result.push(stage('prescription','공유 처방전 작성','코드',prescription,{summary:prescription?`${prescription.issues.length}개 이슈 · ${prescription.strategy.remaining_turns}턴 계획`:'지도 방향, 우선순위, 턴 계획을 공유 상태로 기록합니다.'}));
  }
  result.push(stage('candidates','구체적인 과제 후보 작성','피드백',t?.candidates,{running:active(['proposing'],turn),error:errorFor('feedback_propose',turn),calls:callsFor('feedback_propose',turn),summary:t?.candidates?`${t.candidates.candidates.length}개 후보 생성`:'처방전에 맞춰 학생이 실행할 수 있는 행동을 제안합니다.'}));
  result.push(stage('selection','우선순위에 따라 과제 선택','코드',t?.selection??null,{running:active(['selecting'],turn),summary:t?.selection?`${t.selection.filter(s=>s.decision==='selected').length}개 선택 · ${t.selection.filter(s=>s.decision!=='selected').length}개 보류·제외`:'선행 관계와 이번 턴 분량으로 선택합니다.'}));
  result.push(stage('checklist','이번 턴 체크리스트 전달','피드백',t?.feedback?.length?t.feedback:null,{running:active(['rendering'],turn),error:errorFor('feedback_render',turn),calls:callsFor('feedback_render',turn),summary:t?.feedback?.length?`${t.feedback.length}개 과제 · ${t.feedback[0].response_kind==='answer'?'학생 답변':'학생 수정본'} 요청`:'선택된 후보를 학생용 피드백으로 표현합니다.'}));
  result.push(stage('response','학생 수정·답변 접수','학생',t?.response,{summary:t?.response?`${t.response.kind==='answer'?'질문 답변':'수정본'} 제출됨`:'학생 응답을 제출하면 검토로 이어집니다.'}));
  if(t?.response?.revision!==null && t?.response?.kind==='revision') {
    const score=t?.diagnosis?.scorer;
    result.push(stage('rescore','수정본 재채점','도구',score,{running:active(['scoring'],turn),error:score&&score.status!=='available',summary:score?`${score.rubric_scores.length}개 항목 재확인`:'바뀐 글을 동일한 채점기로 읽습니다.'}));
  }
  result.push(stage('review','반영과 해결을 나눠 검토','총괄',t?.review,{running:active(['reviewing'],turn),error:errorFor('controller_review',turn),calls:callsFor('controller_review',turn),summary:t?.review?.reason||'제시한 과제와 실제 수정·답변을 비교합니다.'}));
  result.push(stage('replan','처방전 갱신·다음 지도 결정','코드',t?.after_state,{summary:t?.review?`${word(t.review.next_action)} · ${t?.after_state?.strategy.remaining_turns ?? '—'}턴 남음`:'남은 문제와 학생의 반응에 맞춰 계획을 바꿉니다.'}));
  return result;
}

// Historical inspection must not display future prescription fields.
export function prescriptionAt(detail, turn, stage) {
  if(!detail || ['input','score'].includes(stage))return null;
  const t=detail.turns?.find(t=>t.turn===turn);
  if(stage==='diagnosis')return detail.initial_plan ? {...detail.initial_plan,pending_feedback:[],status:'진단 제안'}:null;
  if(stage==='prescription')return detail.initial_prescription;
  if(stage==='replan')return t?.after_state || t?.pending_state || t?.before_state || null;
  if(['checklist','response','rescore','review'].includes(stage))return t?.pending_state || t?.before_state || null;
  return t?.before_state || (turn===1 ? detail.initial_prescription:null);
}

export function handoffFor(stage) {
  const map={
    input:['문항 + 학생 원문','입력을 보존','원문 스냅샷','채점기로 전달'],
    score:['학생 원문','Kanana LoRA 채점','항목별 점수','별도 채점 기록으로 보존'],
    diagnosis:['문항 + 원문','총괄이 진단','글의 수준 · 이슈 · 지도 계획','공유 처방전에 기록'],
    prescription:['총괄의 진단 제안','코드가 상태 저장','공유 처방전','피드백 에이전트가 읽음'],
    candidates:['공유 처방전 + 원문','피드백이 과제 구체화','실행할 과제 후보','코드가 우선순위로 선택'],
    selection:['과제 후보 + 처방전의 계획','코드가 과제 선택','선택 · 보류와 이유','선택된 후보만 피드백에 전달'],
    checklist:['선택된 과제','피드백이 설명 작성','학생용 체크리스트','처방전에 저장하고 학생 응답 대기'],
    response:['체크리스트 + 학생 응답','제출 내용 보존','수정본 또는 질문 답변','총괄 검토로 전달'],
    rescore:['학생의 수정본','동일한 채점기로 재채점','수정본 점수','별도 채점 기록으로 보존'],
    review:['피드백 + 실제 응답 + 전후 근거','총괄이 반영과 해결 판단','항목별 검토 · 다음 계획 제안','처방전 갱신에 사용'],
    replan:['총괄의 검토 제안','공유 처방전 갱신','이슈 상태 · 지도 계획의 변화','계속이면 다음 턴의 과제 후보 생성'],
  };
  return map[stage]||[];
}

export function currentStage(stages, detail, turn) {
  const running=stages.find(s=>s.status==='running');
  if(running)return running.id;
  if(detail?.job?.status==='failed')return stages.find(s=>s.status==='error')?.id || 'diagnosis';
  if(detail?.prescription?.turn===turn && ['awaiting_answer','awaiting_revision'].includes(detail.prescription.status))return 'checklist';
  return [...stages].reverse().find(s=>s.status==='done')?.id || 'input';
}

export function strategyChanges(before, after) {
  if(!before||!after)return [];
  return ['focus','stage','max_items','effort_budget','scaffold','remaining_turns'].filter(k=>JSON.stringify(before[k])!==JSON.stringify(after[k])).map(key=>({key,before:before[key],after:after[key]}));
}

// A turn always uses its own immutable snapshots, never a later plan.
export function scenarioTurn(detail, number) {
 const s=detail?.prescription,t=detail?.turns?.find(t=>t.turn===number),h=s?.history?.find(h=>h.turn===number);
 const pending=s?.turn===number && !h;
 const response=t?.response||h?.response||(pending?s?.latest_response:null);
 const feedback=t?.feedback?.length?t.feedback:h?.feedback||(pending?s?.pending_feedback:[])||[];
 return {number,feedback,response,diff:t?.diff||h?.diff||response?.diff,
  review:t?.review||h?.review||null,
  before:h?.strategy_before||t?.before_state?.strategy||t?.pending_state?.strategy||(number===1?detail?.initial_plan?.strategy:null),
  after:h?.strategy_after||t?.after_state?.strategy||null,
  status:t?.after_state?.status||null,stopReason:t?.after_state?.stop_reason||null,
  candidates:t?.candidates?.candidates||(s?.turn+1===number?s?.candidates:[])||[]};
}

// Explain actual decisions, including a narrower goal within the same stage.
export function planTransition(turn) {
 if(!turn.review)return {label:'검토 전',summary:'수정 결과를 확인한 뒤 결정합니다.',changes:[]};
 const {before,after,review,status}=turn;
 const terminal=['completed','stopped'].includes(status);
 const changes=[];
 if(terminal)changes.push(`${word(before?.stage)} → ${status==='completed'?'완료':'중단'}`);
 else if(before?.stage!==after?.stage)changes.push(`${word(before?.stage)} → ${word(after?.stage)}`);
 else changes.push(`${word(before?.stage)} 단계 유지`);
 if(!terminal&&before?.max_items!==after?.max_items)changes.push(`과제 분량 ${before?.max_items} → ${after?.max_items}개 이내`);
 if(!terminal&&before?.scaffold!==after?.scaffold)changes.push(`${word(before?.scaffold)} → ${word(after?.scaffold)}`);
 const changed=strategyChanges(before,after).some(c=>c.key!=='remaining_turns');
 return {label:terminal?(status==='completed'?'수정 종료':'실행 중단'):changed||review.next_action==='replan'?'계획 조정':review.next_action==='ask_student'?'학생에게 질문':'계획 유지',
  summary:terminal?(review.next_strategy_delta?.summary||review.reason):(after?.summary||after?.decision_reason||review.reason),changes};
}

// A causal explanation of recorded decisions, not a prescribed macro→micro path.
export function replanStory(detail, number) {
 const turn=scenarioTurn(detail,number),transition=planTransition(turn);
 const next=scenarioTurn(detail,number+1);
 const terminal=['completed','stopped'].includes(turn.status);
 const stages={macro:'내용·구성',micro:'문법·맞춤법·표현',mixed:'내용과 표현',clarify:'학생에게 확인'};
 const from=stages[turn.before?.stage]||'현재 목표',to=stages[turn.after?.stage]||'다음 목표';
 const title=!turn.review?'수정 결과를 보고 결정':terminal
  ? `${from} → ${turn.status==='completed'?'종료':'중단'}`
  :turn.before?.stage!==turn.after?.stage?`${from} → ${to}`
  :transition.label==='계획 조정'?'남은 문제에 맞춰 목표 조정':'현재 목표를 이어서 지도';
 return {title,terminal,transition,nextFeedback:terminal?[]:next.feedback,
  reason:turn.review?.reason||'',
  nextLabel:terminal?'검토 후 결정':next.feedback.length?'실제로 이어진 다음 체크리스트':'다음 체크리스트의 목표',
  // Display micro work only when it was actually planned/performed.
  microPlanned:!terminal&&turn.after?.stage==='micro',
  trail:Array.from({length:number},(_,i)=>scenarioTurn(detail,i+1)).filter(t=>t.review).map(t=>({
   turn:t.number,from:stages[t.before?.stage]||'검토',to:['completed','stopped'].includes(t.status)
    ?(t.status==='completed'?'종료':'중단'):(stages[t.after?.stage]||'검토')}))};
}
