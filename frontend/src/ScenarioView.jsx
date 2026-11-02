import React,{useEffect,useRef,useState} from 'react';
import {scenarioTurn,planTransition,word,kananaTotal,comparisonGroups,comparisonLabels,initialPlanContrast,comparisonStory,changesForTask,replanStory} from './workflow.js';

const routes={single_pass:'한 차례 다듬기',staged:'단계적으로 수정',no_change:'수정 불필요'};
const excerpt=(text,n=110)=>{const chars=[...(text||'')];return chars.length>n?chars.slice(0,n).join('')+'…':text;};
const shortPlan=p=>p?.summary||p?.decision_reason||'아직 정하지 않았습니다.';
const rowOf=d=>d?.input?.source?.reference?.match(/#line=(\d+)/)?.[1];

export default function ScenarioView({detail,onInspect}){
 const state=detail?.prescription,upcoming=['propose','select','capacity'].includes(state?.execution?.next_step);
 const latest=Math.max(1,(state?.turn||0)+(upcoming?1:0));
 const [turn,setTurn]=useState(Math.max(1,state?.turn||1)),[taskIndex,setTaskIndex]=useState(0),[changeIndex,setChangeIndex]=useState(0);
 const [figure,setFigure]=useState(()=>new URLSearchParams(location.search).get('figure')==='1');
 useEffect(()=>{const requested=Number(new URLSearchParams(location.search).get('turn'));setTurn(requested>0?Math.min(requested,latest):Math.max(1,state?.turn||1));},[state?.run_id,state?.turn]);
 useEffect(()=>{setTaskIndex(0);setChangeIndex(0)},[turn,state?.run_id]);
 const t=scenarioTurn(detail,turn),review=t.review,story=replanStory(detail,turn);
 const feedback=t.feedback.length?t.feedback:t.candidates,task=feedback[taskIndex]||feedback[0];
 const assessment=review?.assessments?.find(a=>a.task_id===task?.task_id);
 const matches=changesForTask(t,task),allChanges=t.diff?.changed_sentences||[],changes=matches.length?matches:allChanges;
 const change=changes[Math.min(changeIndex,Math.max(0,changes.length-1))];
 const jumpToTurn=n=>{setTurn(n);const url=new URL(location.href);url.searchParams.set('turn',n);history.replaceState(null,'',url.pathname+url.search)};
 const toggleFigure=()=>{setFigure(!figure);const url=new URL(location.href);if(figure)url.searchParams.delete('figure');else url.searchParams.set('figure','1');history.replaceState(null,'',url.pathname+url.search)};
 return <div className={'replanning-content causal-replanning '+(figure?'replan-figure':'')}>
  <div className="replanning-toolbar"><p>{detail?excerpt(detail.input.question,85):'글을 선택하면 실제 수정과 다음 판단을 보여줍니다.'}</p><div className="turn-selector" aria-label="수정 회차">{Array.from({length:latest},(_,i)=><button key={i} aria-pressed={turn===i+1} className={turn===i+1?'active':''} onClick={()=>jumpToTurn(i+1)}>{i+1}차 {scenarioTurn(detail,i+1).review?'검토':'진행'}</button>)}</div><div className="figure-actions">{figure&&<button onClick={()=>window.print()}>인쇄 / PDF</button>}<button aria-pressed={figure} onClick={toggleFigure}>{figure?'화면으로 돌아가기':'그림 보기'}</button></div></div>
  <div className="causal-headline"><h2>{story.title}</h2></div>
  <div className="revision-flow causal-flow">
   <section className="flow-card feedback-card"><header><span className="step-index">01</span><h2>고치려던 것</h2><span className="flow-next" aria-hidden="true">→</span></header>
    <div className="prior-goal"><span>수정 전 계획</span><p>{shortPlan(t.before)}</p></div>
    {task?<><div className="flow-label">이번 피드백 · {feedback.length}개 중 {taskIndex+1}</div><h3>{excerpt(task.summary||task.action||task.target_outcome,90)}</h3><p className="feedback-instruction">{excerpt(task.student_message||task.action||task.target_outcome,170)}</p>
     {feedback.length>1&&<div className="compact-pager"><button aria-label="이전 피드백" disabled={!taskIndex} onClick={()=>{setTaskIndex(taskIndex-1);setChangeIndex(0)}}>←</button><span>{taskIndex+1} / {feedback.length}</span><button aria-label="다음 피드백" disabled={taskIndex+1>=feedback.length} onClick={()=>{setTaskIndex(taskIndex+1);setChangeIndex(0)}}>→</button></div>}
    </>:<div className="flow-empty"><strong>피드백 작성 전</strong><p>이번 계획의 구체적인 수정 과제가 여기에 표시됩니다.</p></div>}
   </section>
   <section className="flow-card revision-card"><header><span className="step-index">02</span><h2>고친 결과를 확인</h2><span className="flow-next" aria-hidden="true">→</span></header>
    {t.response?<>{change?<><div className="revision-pair"><div className="old-text"><span>수정 전 · 발췌</span><p>{excerpt(change.before,125)||'(새로 추가)'}</p></div><div className="new-text"><span>수정 후 · 발췌</span><p>{excerpt(change.after,125)||'(삭제)'}</p></div></div>
      {changes.length>1&&<div className="compact-pager"><button aria-label="이전 변경 문장" disabled={!changeIndex} onClick={()=>setChangeIndex(changeIndex-1)}>←</button><span>변경 {changeIndex+1} / {changes.length}</span><button aria-label="다음 변경 문장" disabled={changeIndex+1>=changes.length} onClick={()=>setChangeIndex(changeIndex+1)}>→</button></div>}
     </>:<p className="feedback-instruction">{excerpt(t.response.cannot_apply||t.response.answer||'글의 변경 없음',160)}</p>}</>:<div className="flow-empty"><strong>수정본 대기</strong><p>학생 LLM이 피드백을 보고 수정합니다.</p></div>}
    {review&&<div className="observed-result"><span>총괄 검토 · {assessment?`${word(assessment.uptake)} / ${word(assessment.outcome)}`:'전체 결과'}</span><p>{excerpt(assessment?.summary||assessment?.reason||review.reason,155)}</p></div>}
   </section>
   <section className={'flow-card next-plan-card '+(story.microPlanned?'micro-plan':'')} aria-label="검토에 따른 계획 변화"><header><span className="step-index">03</span><h2>그래서, 다음 계획</h2></header>
    <div className="flow-label">{story.transition.label}</div><h3>{review?excerpt(story.transition.summary,140):'수정 결과를 확인한 뒤 정합니다.'}</h3>
    {review&&<><div className="decision-reason"><span>이렇게 바꾼 이유</span><p>{excerpt(story.reason,185)}</p></div><div className="next-checklist"><span>{story.nextLabel}</span>{story.nextFeedback.length?<><ul>{story.nextFeedback.slice(0,2).map(f=><li key={f.task_id}>{excerpt(f.summary||f.action||f.student_message||f.target_outcome,105)}</li>)}</ul>{story.nextFeedback.length>2&&<small>외 {story.nextFeedback.length-2}개 · 다음 회차에서 확인</small>}</>:<p>{story.terminal?story.transition.summary:shortPlan(t.after)}</p>}</div></>}
   </section>
  </div>
  <div className="replan-trail" aria-label="실제 계획 전환 이력">{story.trail.length?story.trail.map(s=><span key={s.turn}><b>{s.turn}차 수정 후</b> {s.from} <i>→</i> {s.to}</span>):<span>수정 결과가 쌓이면 계획의 실제 전환이 여기에 기록됩니다.</span>}</div>
  <div className="replanning-note"><span>test {rowOf(detail)||'—'}행 · {turn}차 실제 기록 · 학생 역할: LLM 시뮬레이터</span><button className="evidence-link" disabled={!task&&!t.response} onClick={()=>onInspect('turn',t)}>판단 이유·수정 내용 전체 보기 ↗</button></div>
 </div>;
}

function DraftCard({detail,label,index,onInspect,onOpen}){
 const p=detail?.initial_plan,score=kananaTotal(detail),story=comparisonStory(p);
 return <section className={'draft-comparison-card '+(label==='좋은 글'?'strong-draft':label==='안좋은 글'?'weak-draft':'')}>
  <header><div><span className="draft-letter">{index===0?'A':'B'}</span><h2>{label}</h2></div><div className="kanana-total"><span>Kanana 총점</span><strong>{score?score.total.toFixed(2):'—'}<small>{score?' / 72':' 미채점'}</small></strong></div></header>
  {p?<><div className="comparison-state"><div className="comparison-section-label"><span>01 초안 상태</span><span>{story.requirementSummary}</span></div><h3>{story.stateTitle}</h3><ul>{story.statePoints.map((point,i)=><li key={i}>{point}</li>)}</ul></div>
   <div className="comparison-plan"><div className="comparison-section-label"><span>02 총괄의 첫 계획</span><span>{routes[p.routing?.mode]||word(p.strategy.stage)}</span></div><h3>{story.title}{story.scope&&<small>{story.scope}</small>}</h3><p>{shortPlan(p.strategy)}</p><ol className="planning-path" aria-label="계획한 수정 순서">{story.steps.map((step,i)=><li key={i}>{i>0&&<b aria-hidden="true">→</b>}<span>{step}</span></li>)}</ol></div>
   <footer><span>test {rowOf(detail)||'—'}행 · {detail.input.essay.trim().length}자</span><button className="evidence-link" onClick={()=>onInspect('comparison',{detail})}>원문·채점·계획 근거 ↗</button><button className="evidence-link" onClick={()=>onOpen(detail.id)}>이 글의 수정 과정 →</button></footer>
  </>:<div className="flow-empty"><strong>초기 계획이 있는 글을 선택하세요.</strong><p>실제 Kanana 점수와 저장된 총괄 계획을 불러옵니다.</p></div>}
 </section>;
}

export function ComparisonView({runs,loadDetail,onInspect,onOpen}){
 const questions=new Map();
 for(const r of runs){if(r.characters<600)continue;const key=r.source?.reference||r.id;if(!questions.has(r.question))questions.set(r.question,new Set());questions.get(r.question).add(key)}
 const eligible=new Set([...questions].filter(([,ids])=>ids.size>=2).map(([q])=>q));
 const runIds=runs.filter(r=>eligible.has(r.question)&&r.characters>=600).map(r=>r.id).sort().join('|');
 const [question,setQuestion]=useState(()=>new URLSearchParams(location.search).get('question')||''),[groups,setGroups]=useState([]),[ids,setIds]=useState([]),[error,setError]=useState(''),[loading,setLoading]=useState(false),[figure,setFigure]=useState(()=>new URLSearchParams(location.search).get('figure')==='1');
 const cache=useRef(new Map());
 useEffect(()=>{let live=true;setLoading(true);setError('');
  const queue=runIds.split('|').filter(Boolean);let cursor=0,failed=false;
  const worker=async()=>{while(cursor<queue.length){const id=queue[cursor++];if(cache.current.has(id))continue;try{const d=await loadDetail(id);if(d.initial_plan)cache.current.set(id,d);}catch{failed=true}}};
  Promise.all(Array.from({length:Math.min(6,queue.length)},worker)).then(()=>{if(!live)return;setGroups(comparisonGroups(queue.map(id=>cache.current.get(id)).filter(Boolean)));setLoading(false);if(failed)setError('일부 실행 기록을 읽지 못했습니다. 읽힌 기록만 표시합니다.');});return()=>{live=false};
 },[runIds]);
 const group=groups.find(g=>g.question===question)||groups.find(initialPlanContrast)||groups[0],selectedQuestion=group?.question||'',details=group?.details||[];
 const defaultIds=group?.ids.join('|')||'';
 useEffect(()=>setIds(defaultIds.split('|').filter(Boolean)),[selectedQuestion,defaultIds]);
 const chosen=ids.map(id=>details.find(d=>d.id===id)),labels=comparisonLabels(chosen);
 const gap=labels.includes('좋은 글')?Math.abs(kananaTotal(chosen[0]).total-kananaTotal(chosen[1]).total):null;
 const selectQuestion=q=>{setQuestion(q);const url=new URL(location.href);url.searchParams.set('question',q);url.searchParams.set('view','compare');history.replaceState(null,'',url.pathname+url.search)};
 const toggleFigure=()=>{const next=!figure;setFigure(next);const url=new URL(location.href);next?url.searchParams.set('figure','1'):url.searchParams.delete('figure');url.searchParams.set('view','compare');if(selectedQuestion)url.searchParams.set('question',selectedQuestion);history.replaceState(null,'',url.pathname+url.search)};
 const sentence=(d,index)=>{const p=d?.initial_plan;if(!p)return '';const s=comparisonStory(p);return `${index===0?'A':'B'}: ${s.title}${s.scope?' ('+s.scope+')':''}.`};
 return <div className={'comparison-content'+(figure?' is-figure':'')}>
  <div className="comparison-toolbar"><label>같은 문항 · {groups.length}쌍<select aria-label="비교 문항" value={selectedQuestion} disabled={loading} onChange={e=>selectQuestion(e.target.value)}>{groups.length?groups.map(g=><option key={g.question} value={g.question}>{initialPlanContrast(g)?'미시 ↔ 거시 · ':''}{g.gap!==null?`${g.gap.toFixed(2)}점 차이 · `:''}{g.question}</option>):<option value="">{loading?'점수와 계획을 불러오는 중…':'비교할 같은 문항의 글이 없습니다.'}</option>}</select></label><div className="figure-question"><span>같은 문항, 서로 다른 첫 계획</span><h1>{selectedQuestion}</h1></div><span>{gap!==null?`Kanana ${gap.toFixed(2)}점 차이`:'같은 과제 · 서로 다른 초안'}</span><div className="figure-actions">{figure&&<button onClick={()=>window.print()}>인쇄 / PDF</button>}<button aria-pressed={figure} onClick={toggleFigure}>{figure?'화면으로 돌아가기':'그림 보기'}</button></div></div>
  {error&&<p className="error" role="alert">{error}</p>}
  <div className="comparison-columns">{[0,1].map(i=><div className="comparison-case" key={i}><select aria-label={'비교 글 '+(i===0?'A':'B')} value={ids[i]||''} disabled={loading} onChange={e=>setIds(ids.map((v,n)=>n===i?e.target.value:v))}><option value="">{loading?'기록 불러오는 중…':'글 선택'}</option>{details.map(d=><option key={d.id} disabled={ids[1-i]===d.id} value={d.id}>{rowOf(d)}행 · {kananaTotal(d)?`Kanana ${kananaTotal(d).total.toFixed(2)}점`:'Kanana 미채점'} · {d.initial_plan.draft_profile?.current_level}</option>)}</select><DraftCard detail={chosen[i]} label={labels[i]} index={i} onInspect={onInspect} onOpen={onOpen}/></div>)}</div>
  <div className="comparison-caption"><p><strong>초안 상태에 따른 서로 다른 첫 계획.</strong> {sentence(chosen[0],0)} {sentence(chosen[1],1)}</p><span>Kanana 8항목 합계 / 72 · 두 초안의 상대 비교 · 진단과 계획은 총괄의 실제 기록</span></div>
 </div>;
}

export function EvidenceView({value}){
 if(value.kind==='comparison'){
  const d=value.record.detail,score=kananaTotal(d);
  return <><h3>같은 문항</h3><p>{d.input.question}</p><h3>Kanana 원문 점수 · {score?score.total.toFixed(2)+' / 72':'미채점'}</h3>{score&&<table><thead><tr><th>항목</th><th>점수 / 9</th></tr></thead><tbody>{score.rows.map(r=><tr key={r.rubric_id}><td>{r.label}</td><td>{r.score.toFixed(2)}</td></tr>)}</tbody></table>}<h3>학생 원문 · test {rowOf(d)}행</h3><p className="preserve">{d.input.essay}</p><EvidenceView value={{kind:'initial',record:d.initial_plan}}/></>;
 }
 if(value.kind==='initial'){
  const p=value.record;
  return <><h3>초안 진단</h3><p>{p.draft_profile?.summary}</p>{p.draft_profile?.evidence?.map((e,i)=><blockquote key={i}>{e.quote}<p>{e.explanation}</p></blockquote>)}<h3>수정 계획</h3><p>{shortPlan(p.strategy)}</p><p>{p.strategy.decision_reason}</p><h3>문항 요구사항</h3>{p.requirements?.map(r=><article className="detail-item" key={r.id}><h3>{r.text} · {word(r.satisfaction)}</h3>{r.evidence.map((e,i)=><p key={i}>{e.quote&&<q>{e.quote}</q>} {e.explanation}</p>)}</article>)}</>;
 }
 const t=value.record;
 return <><p>학생 역할은 LLM 시뮬레이터입니다. 아래 판단은 해당 턴의 총괄 기록입니다.</p><h3>피드백 {t.feedback.length}개</h3>{t.feedback.map(f=><article className="detail-item" key={f.task_id}><p>{f.student_message}</p>{f.allowed_spans?.map((s,i)=><blockquote key={i}>{s.quote}</blockquote>)}</article>)}<h3>실제 수정 · 전 → 후</h3>{t.diff?.changed_sentences?.map((c,i)=><div className="document-pair detail-item" key={i}><p>{c.before||'(추가)'}</p><p>{c.after||'(삭제)'}</p></div>)}{t.response?.cannot_apply&&<p>{t.response.cannot_apply}</p>}{t.response?.answer&&<p>{t.response.answer}</p>}<h3>총괄 검토</h3>{t.review?.assessments.map(a=><article className="detail-item" key={a.task_id}><h3>{word(a.uptake)} · {word(a.outcome)}</h3><p>{a.reason}</p></article>)}<h3>다음 계획과 이유</h3><p>{planTransition(t).summary}</p><p>{t.review?.reason||'검토 전'}</p></>;
}
