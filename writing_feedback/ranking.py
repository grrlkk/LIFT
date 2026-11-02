"""Validate citations/IDs and select tasks deterministically, without case labels."""
from difflib import SequenceMatcher

TERMINAL = {"resolved", "invalidated"}


def span_valid(span, text, version):
    if span.document_version != version or not 0 <= span.start <= span.end <= len(text):
        raise ValueError("span 문서 버전/범위 불일치")
    if text[span.start:span.end] != span.quote:
        raise ValueError("span 원문 인용 불일치")


def evidence_valid(evidence, text, version, answer=None):
    for e in evidence:
        if e.document_version != version:
            raise ValueError("근거 문서 버전 불일치")
        if not e.explanation.strip():
            raise ValueError("근거 설명 필요")
        if e.kind == "quote" and (not e.quote or e.quote not in text):
            raise ValueError("원문에 없는 근거 인용")
        if e.kind == "answer" and (not answer or not e.quote or e.quote not in answer):
            raise ValueError("kind=answer는 후속 질문에 별도 제출된 학생 답변용입니다. 글 원문 인용은 kind=quote로 기록하세요.")
        if e.kind == "absence":
            if e.quote or e.scope is None:
                raise ValueError("부재 판단은 가짜 인용 대신 검토 범위가 필요")
        if e.scope:
            span_valid(e.scope, text, version)


def requirements_valid(requirements, question, rubric_text, text, version):
    if len({r.id for r in requirements}) != len(requirements):
        raise ValueError("중복 requirement ID")
    for r in requirements:
        if r.source_type != "recommendation":
            source = question if r.source_type == "question_explicit" else rubric_text
            if not source or not r.source_quote or r.source_quote not in source:
                raise ValueError("명시 요구사항의 출처 인용이 없음")
        evidence_valid(r.evidence, text, version)


def issues_valid(issues, requirements, rubrics, text, version, answer=None):
    ids, reqs = {i.id for i in issues}, {r.id for r in requirements}
    if len(ids) != len(issues):
        raise ValueError("중복 issue ID")
    for i in issues:
        if not set(i.requirement_ids) <= reqs or not set(i.rubric_ids) <= set(rubrics):
            raise ValueError("없는 requirement/rubric ID")
        if not set(i.depends_on) <= ids:
            raise ValueError("없는 선행 issue ID")
        if i.status in TERMINAL:
            continue  # Historical citations stay tied to their original snapshot.
        if not i.evidence:
            raise ValueError("근거 없는 이슈")
        evidence_valid([e for e in i.evidence if e.document_version == version], text, version, answer)
        if i.anchor_status == "current":
            if i.document_version != version:
                raise ValueError("옛 문서 anchor를 새 문서에 재사용할 수 없음")
            for s in i.anchors:
                span_valid(s, text, version)
    graph = {i.id:i.depends_on for i in issues}
    done, visiting = set(), set()
    def visit(key):
        if key in visiting:
            raise ValueError("순환 의존성")
        if key in done:
            return
        visiting.add(key)
        for parent in graph[key]:
            visit(parent)
        visiting.remove(key)
        done.add(key)
    for key in ids:
        visit(key)


def strategy_valid(strategy, issues, requirements, rubric_ids, config, turn=0):
    known = {i.id for i in issues} | {r.id for r in requirements} | set(rubric_ids)
    if not set(strategy.focus) <= known:
        raise ValueError("focus는 검증된 issue/requirement/rubric ID여야 함")
    if strategy.max_turns > config.max_turns or strategy.remaining_turns > config.max_turns - turn:
        raise ValueError("설정된 턴 예산 초과")
    if strategy.remaining_turns > strategy.max_turns - turn:
        raise ValueError("remaining_turns가 최대 턴 수와 불일치")


def candidate_valid(c, issues, text, version, *, require_edit_scope=True):
    by_id = {i.id:i for i in issues}
    if len(set(c.issue_ids)) != len(c.issue_ids) or not set(c.issue_ids) <= by_id.keys():
        raise ValueError("없는/중복 issue 참조")
    related = [by_id[k] for k in c.issue_ids]
    if any(i.status in TERMINAL for i in related):
        raise ValueError("해결/철회 이슈")
    if c.response_kind == "revision" and any((i.requires_student_input or i.category=="student_input")
            and (require_edit_scope or i.status!='deferred') for i in related):
        raise ValueError("학생 내용이 필요한 이슈를 대필 수정 과제로 바꿀 수 없음")
    if c.response_kind == "revision" and not c.allowed_spans:
        raise ValueError("수정 과제의 허용 범위 없음")
    for s in c.allowed_spans:
        span_valid(s, text, version)
        if c.response_kind == "answer" or not require_edit_scope:
            # In full-text simulation targets are observations, not patch permissions.
            continue
        if not any(a.start <= s.start <= s.end <= a.end and a.document_version == version
                   for i in related for a in i.anchors):
            raise ValueError("이슈 근거 범위를 벗어난 후보")
        if s.start == 0 and s.end == len(text) and not any(i.category == "macro" and i.full_document_scope for i in related):
            raise ValueError("승인되지 않은 전체 문서 수정 범위")


def overlapping(a, b):
    return a.start < b.end and b.start < a.end


def select(candidates, state, text, *, strict_stage=False):
    by_id = {i.id:i for i in state.issues}
    requirements = {r.id:r for r in state.requirements}
    deficits = {}
    if state.diagnosis.scorer.status == "available":
        for r in state.diagnosis.scorer.rubric_scores:
            if r.min_score is not None and r.max_score is not None and r.max_score > r.min_score:
                deficits[r.rubric_id] = (r.max_score - r.score) / (r.max_score-r.min_score)
    records, ready, seen = [], [], set()
    for c in candidates:
        record = {"candidate_id":c.candidate_id, "issue_ids":c.issue_ids}
        try:
            candidate_valid(c, state.issues, text, state.current_document.version,
                            require_edit_scope=not bool(state.execution))
            if c.candidate_id in seen:
                raise ValueError("중복 candidate ID")
            seen.add(c.candidate_id)
        except ValueError as exc:
            records.append({**record, "decision":"rejected_invalid", "reason":str(exc)})
            continue
        related = [by_id[k] for k in c.issue_ids]
        if any(i.status=='deferred' and i.requires_student_input for i in related):
            records.append({**record,'decision':'deferred_student','reason':'총괄이 학생 과제로 분리함; 독립적인 수정 계속'})
            continue
        closed_checks={s.id for s in state.checklist if s.status in TERMINAL}
        if c.checklist_ids and set(c.checklist_ids) <= closed_checks:
            records.append({**record,"decision":"deferred_strategy","reason":"이미 해결·철회된 점검 항목"})
            continue
        dependencies = sorted({p for i in related for p in i.depends_on if by_id[p].status not in TERMINAL})
        restructures = sorted({m.id for i in related if i.category == "micro"
            for m in state.issues if m.restructure and m.category=="macro" and not m.requires_student_input and m.status not in TERMINAL
            and any(overlapping(a,b) for a in i.anchors for b in m.anchors)})
        relevant = any(set([i.id, *i.requirement_ids, *i.rubric_ids]) & set(state.strategy.focus) for i in related)
        modern = state.execution and state.execution.get('workflow')=='plan_then_feedback'
        if (dependencies or restructures) and modern and relevant:
            record['dependency_observation'] = {'issue_ids':sorted(set(dependencies+restructures)),
                'reason':'이전 의존 관계보다 총괄이 현재 명시한 목표를 우선함'}
        elif dependencies or restructures:
            records.append({**record, "decision":"deferred_dependency", "reason":f"선행 미해결: {sorted(set(dependencies+restructures))}"})
            continue
        if any(i.anchor_status != "current" for i in related) and not modern:
            records.append({**record, "decision":"deferred_strategy", "reason":"위치 재진단 필요"})
            continue
        explicit = any(requirements[r].source_type == "question_explicit" and requirements[r].satisfaction == "unmet"
                       for i in related for r in i.requirement_ids)
        relevant = any(set([i.id, *i.requirement_ids, *i.rubric_ids]) & set(state.strategy.focus) for i in related)
        in_stage = state.strategy.stage == "mixed" or any(i.category == state.strategy.stage or
            (state.strategy.stage == "clarify" and c.response_kind == "answer") for i in related)
        if strict_stage and not in_stage and modern and relevant:
            record['stage_observation']={'previous_issue_categories':[i.category for i in related],
                'current_stage':state.strategy.stage,'reason':'같은 이슈의 남은 수정 범위를 총괄이 현재 목표로 명시함'}
        elif strict_stage and not in_stage:
            records.append({**record, "decision":"deferred_strategy", "reason":f"총괄의 이번 단계는 {state.strategy.stage}"})
            continue
        deficit = max([deficits.get(r,0) for i in related for r in i.rubric_ids] or [0])
        position = min([s.start for s in c.allowed_spans] or [len(text)])
        priority = min([s.priority for s in state.checklist if s.id in c.checklist_ids] or [999])
        key = (-int(explicit), -int(relevant), -int(in_stage), priority, -max(i.severity for i in related),
               -deficit, c.estimated_effort, position, tuple(sorted(c.issue_ids)), c.candidate_id)
        ready.append((key,c,record))
    ready.sort(key=lambda pair:pair[0])
    if ready and ready[0][1].estimated_effort > state.strategy.effort_budget:
        records += [{"candidate_id":c.candidate_id, "issue_ids":c.issue_ids,
                     "decision":"deferred_budget", "reason":"최우선 과제가 예산보다 커 분해/재계획 필요"} for _,c,_ in ready]
        return [], records, True
    selected, used, covered, response_kind = [], 0, set(), None
    for key, c, record in ready:
        decision, reason = "selected", "명시 요구·현재 목표/단계·심각도·검증된 점수 부족·부담·위치/ID 순"
        criteria = {"check:"+k for k in c.checklist_ids} if c.checklist_ids else {"issue:"+k for k in c.issue_ids}
        if covered.intersection(criteria):
            decision, reason = "deferred_strategy", "같은 점검 항목의 과제 중복"
        elif response_kind and response_kind != c.response_kind:
            decision, reason = "deferred_strategy", "이번 묶음은 한 종류의 학생 응답을 기다림"
        elif len(selected) >= state.strategy.max_items or used+c.estimated_effort > state.strategy.effort_budget:
            decision, reason = "deferred_budget", "과제 수 또는 상대 작업량 예산"
        else:
            selected.append(c)
            covered.update(criteria)
            used += c.estimated_effort
            response_kind = c.response_kind
        records.append({**record,
                        "decision":decision, "reason":reason, "rank_key":list(key)})
    return selected, records, False


def remap_anchors(issues, before, after, version):
    """Only exact unchanged spans or unique quotations survive automatically."""
    blocks = SequenceMatcher(None,before,after,autojunk=False).get_matching_blocks()
    for i in issues:
        if i.status in TERMINAL:
            continue
        mapped = []
        for s in i.anchors:
            positions = [(b.b+s.start-b.a, b.b+s.end-b.a) for b in blocks
                         if b.a <= s.start and s.end <= b.a+b.size and s.start < s.end]
            if not positions and s.quote and after.count(s.quote) == 1:
                a=after.index(s.quote); positions=[(a,a+len(s.quote))]
            if not positions:
                break
            a,b=positions[0]
            mapped.append(s.model_copy(update={"document_version":version,"start":a,"end":b}))
        if len(mapped) == len(i.anchors):
            i.anchors = mapped
            i.document_version = version
            i.anchor_status = "current"
            # Evidence remains historical until the controller explicitly updates it.
        else:
            i.anchor_status = "needs_rediagnosis"
