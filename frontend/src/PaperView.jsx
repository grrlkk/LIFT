import React, {useEffect, useRef, useState} from 'react';
import {initialEnglish, turnCopy, ui} from './paperCopy.js';
import './paper.css';

const q = () => new URLSearchParams(location.search);
const Arrow = () => <span aria-hidden="true">↗</span>;
const textOf = p => p?.summary || p?.decision_reason || '';

function SourceDialog({data, view, turn, lang, close}) {
  const ref = useRef(null), t = ui[lang];
  useEffect(() => {ref.current.showModal();}, []);
  const cases = view === 'compare' ? data.initial.drafts : [data.replanning];
  return <dialog className="paper-dialog" ref={ref} onCancel={close} onClick={e => {if(e.target===ref.current)close();}}>
    <header><div><span className="paper-kicker">SOURCE RECORDS</span><h2>{t.evidence}</h2></div><button onClick={close} aria-label={t.close}>×</button></header>
    <div className="paper-dialog-body">
      {lang==='en'&&<p className="paper-source-note">{t.englishNote}</p>}
      {cases.map(c => <section key={c.row}>
        <h3>test {c.row} · {c.question}</h3>
        {view==='compare' ? <><h4>{t.fullPlan}</h4><p>{c.profile.summary}</p><p>{textOf(c.strategy)}</p><p>{c.strategy.decision_reason}</p><p className="paper-record-path">{c.source}/initial_plan.json</p></> : <>
          <h4>{t.fullFeedback} · {turn.number}</h4>{turn.feedback.map(f=><p key={f.task_id}>{f.student_message}</p>)}
          <h4>{t.fullReview}</h4>{turn.review.assessments.map(a=><article key={a.task_id}><strong>{t[a.uptake]||a.uptake} / {t[a.outcome]||a.outcome}</strong><p>{a.reason}</p></article>)}
          <h4>{t.fullPlan}</h4><p>{textOf(turn.after)}</p><p>{turn.review.reason}</p><p className="paper-record-path">{turn.source}/review.json</p>
        </>}
        <details><summary>{t.original} · {c.original.trim().length.toLocaleString()} {lang==='ko'?'자':'characters'}</summary><p className="paper-original">{c.original}</p></details>
        {view!=='compare'&&<details><summary>{t.after} · {turn.number}</summary><p className="paper-original">{turn.after_text}</p></details>}
      </section>)}
    </div>
  </dialog>;
}

function InitialFigure({data, lang}) {
  const t=ui[lang];
  return <>
    <div className="paper-sheet-title"><div><p className="paper-kicker">01 / INITIAL PLANNING</p><h1>{t.planTitle}</h1></div><span className="paper-record-badge"><i/>{t.recorded}</span></div>
    <div className="paper-question"><span>{t.question}</span><p>{lang==='en'?initialEnglish.question:data.question}</p><div className="paper-requirements"><span>{t.req1}</span><span>{t.req2}</span></div></div>
    <div className="paper-draft-pair">
      {data.drafts.map((draft,i)=>{
        const en=initialEnglish[draft.row],micro=draft.strategy.stage==='micro';
        return <article className={'paper-draft '+(micro?'is-local':'is-structural')} key={draft.row} data-row={draft.row}>
          <header><div className="paper-draft-id"><b>{i===0?'A':'B'}</b><div><h2>{i===0?t.strong:t.weak}</h2><span>test {draft.row}</span></div></div><div className="paper-score"><span>{t.score}</span><strong>{draft.score.total.toFixed(2)}<small> / {draft.score.maximum}</small></strong></div></header>
          <div className="paper-diagnosis"><div className="paper-label">{t.draft}<span className="paper-met">✓ {t.met}</span></div><p>{lang==='en'?en.profile:draft.profile.summary}</p></div>
          <div className="paper-excerpt"><span className="paper-label">{lang==='en'?t.translation:t.excerpt}</span>{(lang==='en'?en.quotes:draft.quotes).map((quote,n)=><blockquote key={n}>“{quote}”</blockquote>)}</div>
          <div className="paper-initial-plan"><div className="paper-label">{t.initialPlan}<span>{String(i+1).padStart(2,'0')}</span></div><h3>{micro?t.micro:t.macro}</h3><p>{lang==='en'?en.plan:textOf(draft.strategy)}</p><div className="paper-plan-route"><span>{micro?(lang==='ko'?'결론 표현 정리':'Refine conclusion'):(lang==='ko'?'반복·흐름 정리':'Reorganise repetition & flow')}</span>{!micro&&<><b>→</b><span>{lang==='ko'?'문장·표현 다듬기':'Refine wording'}</span></>}</div></div>
        </article>;
      })}
    </div>
    <figcaption className="paper-caption"><p><b>(a)</b> {t.planCaption}</p><span>{t.sourceNote}</span></figcaption>
  </>;
}

function RevisionFigure({data, turn, lang, setTurn}) {
  const t=ui[lang],copy=turnCopy[turn.number][lang],next=data.turns.find(x=>x.number===turn.number+1);
  const stopped=turn.review.next_action==='stop',a=turn.assessment;
  const quoteLabels=turn.number===2?(lang==='ko'?['삭제된 문장','수정 후 남은 문장']:['Removed sentence','Remaining example']):turn.number===3?(lang==='ko'?['기존 사례','추가한 문장']:['Existing example','Added sentence']):[t.before,t.after];
  const nextFeedback=lang==='en'?copy.nextFeedback:(next?.feedback.map(f=>f.summary||f.student_message)||[]);
  const countAfter=stopped?0:next?.feedback.length??turn.after.max_items;
  return <>
    <div className="paper-sheet-title"><div><p className="paper-kicker">02 / ADAPTIVE REPLANNING</p><h1>{t.revisionTitle}</h1></div><span className="paper-record-badge"><i/>{t.recorded}</span></div>
    <div className="paper-question"><span>{t.question}</span><p>{lang==='en'?'How does the spread of digital culture affect our lives?':data.question}</p><span className="paper-case-id">test {data.row}</span></div>
    <div className="paper-rounds" aria-label={lang==='ko'?'저장된 수정 회차':'Recorded revision rounds'}>
      {data.turns.map((r,i)=><React.Fragment key={r.number}>{i>0&&<span className="paper-round-arrow" aria-hidden="true">→</span>}<button className={r.number===turn.number?'selected':''} aria-pressed={r.number===turn.number} onClick={()=>setTurn(r.number)}><span>{lang==='ko'?`${r.number}차 수정`:`Round ${r.number}`}</span><strong>{turnCopy[r.number][lang].trail}</strong><i>{r.review.next_action==='stop'?'✓':r.assessment.outcome==='partial'?'◐':'✓'}</i></button></React.Fragment>)}
    </div>
    <div className="paper-revision-grid">
      <section className="paper-feedback"><div className="paper-section-title"><span>01</span><h2>{t.goal}</h2></div><div className="paper-stage">{turn.before.stage==='macro'?(lang==='ko'?'내용·구성':'CONTENT & STRUCTURE'):(lang==='ko'?'내용·표현':'CONTENT & EXPRESSION')}</div><h3>{copy.beforeGoal}</h3><p>{lang==='en'?copy.feedback:turn.feedback.find(f=>f.task_id===turn.selected_task_id).summary}</p><div className="paper-feedback-count"><b>{turn.feedback.length}</b><span>{lang==='ko'?'개의 피드백 중 핵심 항목':'feedback item(s) · key item shown'}</span></div><div className="paper-input-state"><span>{lang==='ko'?'검토 전 처방전':'PRESCRIPTION BEFORE REVIEW'}</span><strong>v{turn.before.plan_version}</strong><p>{copy.beforeGoal}</p></div></section>
      <section className="paper-changes"><div className="paper-section-title"><span>02</span><h2>{t.change}</h2></div><div className={'paper-quote before '+(turn.number===2?'removed':'')}><span>{quoteLabels[0]}</span><p>{lang==='en'?copy.before:turn.before_quote}</p></div><div className="paper-change-arrow" aria-hidden="true">↓</div><div className="paper-quote after"><span>{quoteLabels[1]}</span><p>{lang==='en'?copy.after:turn.after_quote}</p></div><div className="paper-review"><div className="paper-label">{t.review}</div><div className="paper-verdicts"><span>{t.uptake}<b className={a.uptake}>{t[a.uptake]||a.uptake}</b></span><span>{t.outcome}<b className={a.outcome}>{t[a.outcome]||a.outcome}</b></span></div><p>{copy.why}</p></div></section>
      <section className={'paper-next '+(stopped?'is-stopped':'')}><div className="paper-section-title"><span>03</span><h2>{t.decision}</h2></div><span className="paper-decision-tag">{stopped?t.stop:t.continue} <b>{stopped?'✓':'→'}</b></span><h3>{copy.next}</h3><p>{copy.nextDetail}</p><div className="paper-next-tasks"><div className="paper-label">{stopped?t.noTasks:t.next}</div>{nextFeedback.length>0?<ul>{nextFeedback.map((s,i)=><li key={i}><span>0{i+1}</span>{s}</li>)}</ul>:<div className="paper-stop-mark">✓<span>{lang==='ko'?`${turn.review.assessments.filter(a=>a.outcome==='resolved').length}개 과제 해결 · 추가 과제 없음`:`${turn.review.assessments.filter(a=>a.outcome==='resolved').length} tasks resolved · no additional task`}</span></div>}</div></section>
    </div>
    <div className="paper-state-update"><div><span>{t.prescription}</span><strong>v{turn.before.plan_version} <i>→</i> v{turn.after.plan_version}</strong></div><div><span>{t.target}</span><p>{copy.beforeGoal}<b>→</b><strong>{copy.afterGoal}</strong></p></div><div><span>{t.amount}</span><strong>{turn.feedback.length} <i>→</i> {countAfter}<small>{t.items}</small></strong></div></div>
    <figcaption className="paper-caption"><p><b>(b)</b> {t.revisionCaption}</p><span>{lang==='ko'?`test ${data.row} · ${turn.number}차 실제 기록 · 학생 역할: LLM · 판단 요약·원문 발췌`:`test ${data.row} · Recorded round ${turn.number} · LLM student simulator · Translated excerpts and decision summaries`}</span></figcaption>
  </>;
}

export default function PaperView() {
  const [data,setData]=useState(null),[error,setError]=useState('');
  const [view,setView]=useState(q().get('view')==='scenario'?'scenario':'compare');
  const [lang,setLang]=useState(q().get('lang')==='en'?'en':'ko');
  const [turnNumber,setTurnNumber]=useState(Number(q().get('turn'))||2);
  const [figure,setFigure]=useState(q().get('figure')==='1'),[source,setSource]=useState(false);
  const t=ui[lang],turn=data?.replanning.turns.find(r=>r.number===turnNumber)||data?.replanning.turns[1];
  const load=()=>{setError('');fetch('/api/paper-scenarios').then(async r=>{const d=await r.json();if(!r.ok)throw Error(d.error||t.error);return d;}).then(setData).catch(e=>setError(e.message));};
  useEffect(load,[]);
  useEffect(()=>{const url=new URL(location.href);url.search='';url.searchParams.set('view',view);url.searchParams.set('lang',lang);if(view==='scenario')url.searchParams.set('turn',turnNumber);if(figure)url.searchParams.set('figure','1');history.replaceState(null,'',url.pathname+url.search);},[view,lang,turnNumber,figure]);
  useEffect(()=>{document.documentElement.lang=lang;const key=e=>{if(e.key==='Escape'&&!source)setFigure(false);};window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);},[lang,source]);
  const filename=view==='compare'?`initial-planning-${lang}`:`adaptive-replanning-${lang}-turn${turn?.number||2}`;
  return <div className={'paper-workspace '+(figure?'paper-figure-mode':'')} lang={lang}>
    <header className="paper-topbar"><a className="paper-brand" href="?view=compare"><span className="paper-brand-icon">P<span>↗</span></span><div>PLAN <i>&</i> REVISE<small>{lang==='ko'?'상태에 맞게 계획하고, 결과를 보고 다시 계획하기':'Plan for the draft. Replan from the revision.'}</small></div></a><div className="paper-top-actions"><div className="paper-language" aria-label="Language"><button aria-pressed={lang==='ko'} onClick={()=>setLang('ko')}>한국어</button><button aria-pressed={lang==='en'} onClick={()=>setLang('en')}>EN</button></div><a href="?view=prescription">{t.lab} <Arrow/></a></div></header>
    <div className="paper-toolbar"><nav aria-label={lang==='ko'?'논문 시나리오':'Paper scenarios'}><button className={view==='compare'?'active':''} onClick={()=>setView('compare')}><span>01</span>{t.planning}</button><button className={view==='scenario'?'active':''} onClick={()=>setView('scenario')}><span>02</span>{t.replanning}</button></nav><div className="paper-tools"><button disabled={!data} onClick={()=>setSource(true)}>{t.evidence} <Arrow/></button><button disabled={!data} onClick={()=>setFigure(!figure)}>{figure?t.back:t.figure} <span aria-hidden="true">⤢</span></button><a className="paper-download" aria-disabled={!data} href={data?`/figures/${filename}.png`:undefined} download>{t.download} ↓</a><button disabled={!data} onClick={()=>window.print()}>{t.pdf}</button></div></div>
    {error?<div className="paper-loading" role="alert"><strong>{t.error}</strong><p>{error}</p><button onClick={load}>{t.retry}</button></div>:!data?<div className="paper-loading" role="status">{t.loading}</div>:<figure className={'paper-sheet '+(view==='compare'?'initial-sheet':'revision-sheet')} data-testid="paper-figure">
      {view==='compare'?<InitialFigure data={data.initial} lang={lang}/>:<RevisionFigure data={data.replanning} turn={turn} lang={lang} setTurn={setTurnNumber}/>}
    </figure>}
    <footer className="paper-bottom"><span>{t.devNote}</span>{view==='scenario'&&data?<div><button disabled={turn.number===1} onClick={()=>setTurnNumber(turn.number-1)}>← {t.previousTurn}</button><span>{turn.number} / {data.replanning.turns.length}</span><button disabled={turn.number===data.replanning.turns.length} onClick={()=>setTurnNumber(turn.number+1)}>{t.nextTurn} →</button></div>:<span>{lang==='ko'?'큰 글씨 · 실제 근거 · 한 화면의 두 판단':'Readable type · Actual evidence · Focused decisions'}</span>}</footer>
    {source&&data&&<SourceDialog data={data} view={view} turn={turn} lang={lang} close={()=>setSource(false)}/>}
  </div>;
}
