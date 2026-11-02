// Editorial translations of recorded excerpts and decisions. Never model inputs.
// Korean raw text and full source records remain available in the evidence view.
export const initialEnglish = {
  question: 'What influence and meaning does literature have in our lives?',
  6643: {
    profile: 'Specific explanations of literature’s personal, social, cultural and historical roles. The conclusion repeats some earlier points.',
    quotes: ['George Orwell’s 1984 warns of the dangers of totalitarianism, prompting readers to reflect on political freedom and individual rights.'],
    plan: 'Reduce repetition in the conclusion. Preserve the rest of the content and structure.',
    reason: 'The task requirements are met and the overall structure is sound. One local revision is sufficient.',
  },
  7644: {
    profile: 'The draft discusses literature’s influence, but repeated claims and a new introduction midway through weaken its flow.',
    quotes: ['It is a way of talking about how we think and feel.', 'To answer this question, we must first understand what literature is.'],
    plan: 'Consolidate repeated explanations and remove the mid-essay restart. Then refine connections and wording.',
    reason: 'Establish a coherent progression before working on sentence-level expression.',
  },
};

export const turnCopy = {
  1: {
    ko: {title:'결론은 고쳤지만, 남은 설명을 다시 확인한다', brief:'부정적 영향 설명과 균형 있는 결론', why:'전환과 결론은 개선됐지만, 정신 건강의 부정적 결과에 대한 설명은 남아 있다고 판단했습니다.', next:'남은 정신 건강 설명에 집중', nextDetail:'거시 구조를 되풀이하지 않고, 남은 한 항목을 먼저 점검합니다.', beforeGoal:'영향 설명과 결론 보완', afterGoal:'정신 건강 설명 1개로 좁힘', trail:'남은 설명 점검'},
    en: {title:'A revised conclusion still leaves a content question', brief:'Explain negative effects and balance the conclusion.', why:'The transition and conclusion improved, but the controller still found the mental-health explanation incomplete.', next:'Focus on the remaining mental-health claim', nextDetail:'Check the remaining content issue before moving to local editing.', beforeGoal:'Develop effects and conclusion', afterGoal:'Focus on one remaining claim', trail:'Check remaining claim',
      before:'Digital media have brought innovation to many aspects that positively affect our lives.',
      after:'On the other hand, information overload, fake news and privacy problems also affect judgement and private life.',
      assessment:'Negative effects and a balanced conclusion were added, but the mental-health issue remains.',
      feedback:'Explain concrete negative effects and summarise both benefits and risks in the conclusion.',
      nextFeedback:['Develop the mental-health explanation, or explicitly limit its scope to positive effects.']},
  },
  2: {
    ko: {title:'문장 삭제를 확인하고, 다음 수정 목표를 바꾼다', brief:'정신 건강 설명을 보완하거나 범위를 한정', why:'“영향은 복합적”이라는 문장은 삭제됐지만, 남은 사례의 설명 범위는 아직 명확하지 않다고 판단했습니다.', next:'긍정적 효과로 범위를 명시', nextDetail:'새 근거를 만들지 않고, 남아 있는 사례의 범위를 밝힙니다. 문체 불일치도 함께 고칩니다.', beforeGoal:'정신 건강 설명 점검', afterGoal:'범위 명시 + 문체 교정', trail:'범위 명시·문체 교정'},
    en: {title:'The revision changes what the controller asks for next', brief:'Develop the mental-health explanation, or narrow its scope.', why:'The “complex effects” sentence was deleted. The controller judged that the remaining example still needed an explicit scope.', next:'State the positive scope explicitly', nextDetail:'Use the existing example without inventing negative evidence. Also align inconsistent sentence endings.', beforeGoal:'Check mental-health explanation', afterGoal:'Explicit scope + consistent style', trail:'Clarify scope + style',
      before:'However, the effects of these interactions on mental health are complex.',
      after:'On the positive side, online support groups or forums can provide comfort and support to people who feel lonely.',
      assessment:'The “complex effects” sentence was removed, but the positive scope is not yet explicit.',
      feedback:'Add supported negative effects, or make clear that this passage addresses positive effects only.',
      nextFeedback:['Make the support-group example explicitly about positive mental-health effects.', 'Match two sentence endings to the essay’s predominant register.']},
  },
  3: {
    ko: {title:'범위와 문체가 정리되자, 추가 수정 없이 종료한다', brief:'긍정적 효과 명시와 문체 통일', why:'사례의 범위가 명시됐고 지정한 두 문장의 종결 표현도 통일됐습니다. 총괄은 남은 독립 과제가 없다고 판단했습니다.', next:'추가 과제 없이 종료', nextDetail:'남은 실행 횟수가 있어도 새 피드백을 만들지 않습니다.', beforeGoal:'범위 명시 + 문체 교정', afterGoal:'수정 종료', trail:'목표 해결·종료'},
    en: {title:'Once scope and style are resolved, the controller stops', brief:'Make the positive scope explicit and align the writing style.', why:'The example’s scope is explicit and both sentence endings are aligned. The controller found no remaining independent task.', next:'Stop without adding more feedback', nextDetail:'Unused execution capacity is not a reason to create another revision task.', beforeGoal:'Explicit scope + consistent style', afterGoal:'Stop revising', trail:'Resolved → stop',
      before:'On the positive side, online support groups or forums can provide comfort and support to people who feel lonely.',
      after:'This example illustrates the positive effects of online support groups and forums on mental health.',
      assessment:'The example now explicitly identifies its positive mental-health effects.',
      feedback:'Explicitly identify the support-group example as a positive mental-health effect; no invented negative evidence is needed.',
      nextFeedback:[]},
  },
};

export const ui = {
  ko: {planning:'초안 맞춤 계획',replanning:'수정 반응 재계획',lab:'실험실 열기',recorded:'실제 실행 기록',figure:'그림 보기',back:'화면으로 돌아가기',evidence:'원문·전체 근거',download:'PNG 저장',pdf:'PDF 저장',question:'문항',requirements:'문항 요구',req1:'삶에 미치는 영향',req2:'문학이 갖는 의미',planTitle:'같은 과제, 서로 다른 수정의 출발점',planSub:'총괄은 점수와 글의 실제 상태를 함께 보고 첫 계획을 정합니다.',strong:'양호한 글',weak:'구성이 미흡한 글',score:'Kanana 원문 점수',draft:'초안에서 확인한 것',excerpt:'원문 근거 · 발췌',translation:'원문 근거 · 영어 번역 발췌',initialPlan:'총괄의 첫 계획',micro:'미시 보완만',macro:'거시 보완 먼저',met:'문항 요구 충족',planCaption:'동일한 문항에서도 초안의 상태에 따라 첫 계획이 달라진다. A는 결론 표현만 다듬고, B는 반복과 흐름부터 정리한다.',sourceNote:'test.jsonl 실제 글 · Kanana 8항목 합계 / 72 · 총괄 판단의 요약·발췌',devNote:'선정한 개발 사례 · 성능 비교 결과가 아님',revisionTitle:'수정 결과를 보고, 다음 계획을 갱신한다',revisionSub:'학생 역할은 LLM 시뮬레이터입니다. 각 회차는 저장된 실제 실행을 재생합니다.',round:'수정',goal:'이번 피드백',change:'실제로 바뀐 글',decision:'총괄의 다음 판단',before:'수정 전',after:'수정 후',review:'수정 결과에 대한 총괄 검토',uptake:'피드백 반영',outcome:'목표 해결',next:'다음 피드백',stop:'종료',continue:'계속',prescription:'공유 처방전 갱신',version:'계획 버전',target:'수정 목표',amount:'피드백 개수',revisionCaption:'총괄은 수정 여부와 목표 해결을 구분해 판단하고, 남은 문제에 맞춰 다음 피드백을 바꾼다.',nextTurn:'다음 수정 보기',previousTurn:'이전 수정',close:'닫기',original:'학생 원문',source:'기록 출처',fullReview:'총괄 검토 원문',fullFeedback:'실제 피드백 전체',fullPlan:'실제 계획과 이유',noTasks:'추가 피드백 없음',items:'개',applied:'반영',partial:'일부',not_applied:'미반영',resolved:'해결',unresolved:'미해결',unknown:'판단 보류',loading:'실제 실행 기록을 불러오는 중입니다.',error:'기록을 불러오지 못했습니다.',retry:'다시 불러오기',englishNote:'영문은 설명과 발췌의 번역입니다. 원문은 근거 보기에서 확인할 수 있습니다.'},
  en: {planning:'Initial planning',replanning:'Adaptive replanning',lab:'Open workbench',recorded:'RECORDED RUN',figure:'Figure view',back:'Back to screen',evidence:'Source & evidence',download:'Save PNG',pdf:'Save PDF',question:'WRITING TASK',requirements:'Task requirements',req1:'Influence on our lives',req2:'Meaning of literature',planTitle:'Same task. Different starting points for revision.',planSub:'The controller considers both the rubric scores and the actual draft.',strong:'Stronger draft',weak:'Draft needing structural work',score:'Original Kanana score',draft:'What the controller observes',excerpt:'Original excerpt',translation:'Translated excerpt',initialPlan:'Initial controller plan',micro:'Local refinement only',macro:'Structural revision first',met:'Task requirements met',planCaption:'Initial plans differ with draft condition: refine the conclusion in A; address repetition and flow first in B.',sourceNote:'Real essays from test.jsonl · Kanana: sum of 8 rubric scores / 72 · Excerpts and summaries of recorded decisions',devNote:'Selected development scenarios · Not a performance comparison',revisionTitle:'The next plan responds to the actual revision.',revisionSub:'A student LLM performs the revision. Each round replays a saved model run.',round:'Round',goal:'Feedback to act on',change:'What actually changed',decision:'What the controller decides next',before:'Before revision',after:'After revision',review:'CONTROLLER REVIEW',uptake:'Feedback uptake',outcome:'Goal resolution',next:'Next feedback',stop:'Stop',continue:'Continue',prescription:'SHARED PRESCRIPTION UPDATED',version:'Plan version',target:'Revision target',amount:'Feedback items',revisionCaption:'The controller distinguishes feedback uptake from goal resolution, then adapts the next task to the remaining problem.',nextTurn:'Next revision',previousTurn:'Previous revision',close:'Close',original:'Original student draft',source:'Record source',fullReview:'Full controller review (Korean)',fullFeedback:'Full feedback (Korean)',fullPlan:'Recorded plan & rationale (Korean)',noTasks:'No further feedback',items:'items',applied:'Applied',partial:'Partial',not_applied:'Not applied',resolved:'Resolved',unresolved:'Unresolved',unknown:'Uncertain',loading:'Loading recorded model runs…',error:'The saved records could not be loaded.',retry:'Try again',englishNote:'English text translates or summarises Korean records. The source view preserves the original wording.'},
};
