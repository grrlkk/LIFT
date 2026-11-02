"""Student-paced state machine. Educational decisions belong to two roles only."""
from datetime import datetime, timezone
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

from .adapters import Tools, bootstrap, compare, digest
from .providers import Provider
from .ranking import (TERMINAL, candidate_valid, evidence_valid, issues_valid, remap_anchors,
                      requirements_valid, select, span_valid, strategy_valid)
from .roles import Controller, Feedback, feedback_input, initial_input, review_input
from .schemas import ChecklistItem, Config, Diagnosis, Document, Input, Prescription, Task, ToolResult
from .store import Store, data, read_json, read_text


class Engine:
    def __init__(self, directory, config, *, provider=None, tools=None, progress=None):
        self.config, self.store = config, Store(directory)
        bootstrap(config)
        self.provider = provider or Provider(config,self.store)
        self.tools = tools or Tools(config,directory)
        self.controller, self.feedback = Controller(self.provider), Feedback(self.provider)
        self.progress = progress

    def _progress(self, stage, message):
        self.store.event("progress", stage=stage, message=message,
                         turn=getattr(self.provider, 'context', {}).get('turn', 0))
        if self.progress:
            self.progress(stage, message)

    @classmethod
    def reopen(cls, directory):
        return cls(directory, Config.model_validate(read_json(Path(directory)/"manifest.json")["config"]))

    def _rubrics(self, diagnosis):
        return [r.rubric_id for r in diagnosis.scorer.rubric_scores]

    def _feedback_owned(self,state):
        return bool(state.execution and state.execution.get("workflow")=="plan_then_feedback")

    def _goals_met(self,state):
        return not any(i.status not in TERMINAL for i in state.issues) and not any(
            r.source_type in {"question_explicit","rubric_explicit"} and r.satisfaction in {"unmet","uncertain"}
            for r in state.requirements)

    def _actionable(self, state):
        return [i for i in state.issues if i.status not in TERMINAL
                and not (i.status == 'deferred' and i.requires_student_input)]

    def _student_tasks(self, state):
        """Materialize the controller's student-only decisions once per issue."""
        for issue in state.issues:
            if issue.status in TERMINAL or not (issue.requires_student_input or issue.category == 'student_input'):
                continue
            issue.requires_student_input = True
            issue.status = 'deferred'
            task = next((t for t in state.student_tasks if issue.id in t['issue_ids'] and not t.get('answer')), None)
            question = issue.student_question or issue.target_outcome
            if task is None:
                state.student_tasks.append({'task_id': 'student-'+issue.id, 'issue_ids': [issue.id],
                    'question': question, 'status': 'awaiting_student', 'answer': None,
                    'origin': 'controller', 'reason': issue.title})
            else:
                task.update(question=question, status='awaiting_student')

    def _finish(self, state, reason):
        """A reviewed workflow can finish with explicit unresolved/student tasks.

        This never changes issue resolution or turns a technical/limit failure
        into success. The outcome is recorded separately from execution status.
        """
        state.status = 'completed'
        state.stop_reason = 'goals_met' if self._goals_met(state) else reason
        if state.execution is not None:
            state.execution['completion'] = {'workflow_complete': True,
                'goals_met': self._goals_met(state), 'reason': state.stop_reason,
                'unresolved_issue_ids': [i.id for i in state.issues if i.status not in TERMINAL],
                'student_task_ids': [t['task_id'] for t in state.student_tasks if not t.get('answer')]}

    def _fail(self, exc):
        self.store.event("technical_failure", error_type=type(exc).__name__)
        if (self.store.path/"prescription.json").exists():
            current=self.store.load()
            self.store.write(f"failure_before_state_{current.state_version}.json",current)
            current.status="failed"; current.stop_reason=f"technical:{type(exc).__name__}"
            self.store.save(current)
        self.store.checkpoint("failed", error_type=type(exc).__name__)

    def initialize(self, sample):
        """Create the shared prescription without running a model or scorer."""
        sample = Input.model_validate(sample)
        with self.store.lock():
            if (self.store.path / "manifest.json").exists():
                raise ValueError("이미 존재하는 실행입니다")
            run_id = uuid4().hex
            self.store.write("manifest.json", {"run_id":run_id, "created_at":datetime.now(timezone.utc).isoformat(),
                "config":data(self.config), "original_source":data(sample.source), "sample_id":sample.sample_id,
                "feedback_backend":self.config.backend, "scoring_source":"provided" if sample.rubric_scores else self.config.tools if sample.score_on_start else "not_requested",
                "student_response_sources":[], "seed":self.config.seed,
                "mode":"stepwise_simulator", "human_review":{"status":"not_reviewed", "notes":""}})
            document = self.store.snapshot(sample.essay, 0)
            state = Prescription(run_id=run_id, current_document=document,
                original_text=sample.essay, current_text=sample.essay,
                meta={"question":sample.question, "rubric_reference":sample.rubric_path,
                      "original_reference":document.snapshot_path, "source":data(sample.source)},
                execution={"mode":"stepwise_simulator", "workflow":"plan_then_feedback", "next_step":"score", "last_step":"input",
                           "step_index":0, "transitions":[]})
            state.execution.update(next_step="score" if sample.score_on_start and not sample.rubric_scores else "diagnose",
                                   rescore=sample.rescore, scoring_optional=True)
            state.diagnosis=Diagnosis(scorer=ToolResult(
                status="available" if sample.rubric_scores else "unavailable", backend="provided",
                document_hash=digest(sample.essay), rubric_scores=sample.rubric_scores,
                reason=sample.score_source or ("사용자가 입력한 원문 점수" if sample.rubric_scores else "입력 점수 없음 · 글과 문항으로 계획")))
            state.baseline_diagnosis=state.diagnosis.model_copy(deep=True)
            if state.execution["next_step"]!="score": self.store.write("initial_diagnosis.json",state.diagnosis)
            self.store.save(state)
            return state

    def _record_step(self, state, before, phase, actor, reads, next_step):
        changed = [k for k,v in data(state).items() if k not in {"execution", "state_version"} and before.get(k) != v]
        state.execution.update(last_step=phase, next_step=next_step,
                               step_index=state.execution["step_index"]+1)
        lookup=getattr(self.provider,"last_lookup",None)
        state.execution["transitions"].append({"lookup":lookup,"step":phase, "actor":actor, "turn":state.turn+(phase in {"propose","capacity"}),
            "read_fields":reads, "write_fields":changed, "from_version":before["state_version"],
            "to_version":state.state_version+1, "time":datetime.now(timezone.utc).isoformat()})
        self.store.save(state)
        self.store.checkpoint("committed", state.state_version)
        return state

    def _initial_validate(self, plan, sample, diagnosis, rubric_text):
        plan.strategy.max_turns=self.config.max_turns
        plan.strategy.remaining_turns=0 if plan.routing and plan.routing.mode=="no_change" else self.config.max_turns
        requirements_valid(plan.requirements, sample.question, rubric_text, sample.essay, 0)
        issues_valid(plan.issues, plan.requirements, self._rubrics(diagnosis), sample.essay, 0)
        evidence_valid(plan.strengths, sample.essay, 0)
        evidence_valid(plan.support_profile.evidence, sample.essay, 0)
        if not plan.draft_profile or not plan.routing:
            raise ValueError("글 수준 진단과 경로/이유가 필요합니다")
        if plan.draft_profile.document_version != 0:
            raise ValueError("수준 진단의 문서 버전 불일치")
        evidence_valid(plan.draft_profile.evidence, sample.essay, 0)
        strategy_valid(plan.strategy, plan.issues, plan.requirements, self._rubrics(diagnosis), self.config)
        ids = {i.id for i in plan.issues}
        if not plan.checklist:
            if plan.routing.mode == "no_change" and ids:
                raise ValueError("수정 불필요 경로에는 수정 이슈가 없어야 합니다")
            return
        if len({c.id for c in plan.checklist}) != len(plan.checklist):
            raise ValueError("중복 checklist ID")
        if any(not set(c.issue_ids) <= ids for c in plan.checklist):
            raise ValueError("checklist가 없는 이슈를 참조합니다")
        if ids != {i for c in plan.checklist for i in c.issue_ids}:
            raise ValueError("모든 실제 이슈를 전체 checklist에 연결하세요")
        if plan.routing.mode == "no_change" and (ids or plan.strategy.remaining_turns):
            raise ValueError("수정 불필요 경로에는 수정 이슈/남은 턴이 없어야 합니다")

    def advance(self, *, state_version):
        """One button, one committed phase. No automatic simulation/review chain."""
        with self.store.lock():
            state = self.store.load()
            if state.state_version != state_version:
                raise ValueError("state version conflict")
            if not state.execution or not state.execution.get("next_step") or state.status in {"failed","completed","stopped"}:
                raise ValueError("진행할 다음 단계가 없습니다")
            phase = state.execution["next_step"]
            self.provider.last_lookup=None
            before = data(state)
            reads_by_phase = {
                "score":["meta.question","current_text"],
                "diagnose":["meta.question","current_text","current_document","diagnosis.scorer.rubric_scores"],
                "propose":["meta.question","current_text","current_document","requirements","draft_profile","routing","support_profile","strategy","issues","checklist","student_tasks","latest_review"],
                "select":["candidates","issues","requirements","diagnosis","strategy","routing","checklist","current_text","current_document"],
                "capacity":["meta.question","current_text","current_document","requirements","draft_profile","routing","support_profile","strategy","issues","checklist","student_tasks","selection"],
                "simulate":["meta.question","current_text","current_document","pending_feedback","student_tasks"],
                "rescore":["meta.question","latest_response.revision"],
                "review":["meta.question","current_text","current_document","latest_response","pending_feedback","pending_diagnosis.scorer.rubric_scores","requirements","issues","strategy","routing","checklist","student_tasks","unsuccessful"],
            }
            reads = reads_by_phase[phase]
            self.provider.context = {"turn":state.turn+(phase in {"propose","capacity"}), "phase":phase,
                                     "prescription_version":state.state_version, "read_fields":reads}
            text = state.current_text
            next_step, actor = None, "code"
            try:
                if phase == "score":
                    actor = "Kanana LoRA"
                    self._progress("scoring", "Kanana LoRA가 원문을 채점 중")
                    state.diagnosis = self.tools.diagnose(state.meta["question"], text)
                    state.baseline_diagnosis=state.diagnosis.model_copy(deep=True)
                    self.store.write("initial_diagnosis.json", state.diagnosis)
                    next_step = "diagnose"
                elif phase == "diagnose":
                    actor = "총괄"
                    self._progress("diagnosing", "문항 요구를 대조하고 글의 수준·수정 방향을 정리 중")
                    sample = Input(sample_id=state.run_id, question=state.meta["question"], essay=text,
                                   rubric_path=state.meta.get("rubric_reference"))
                    rubric = read_text(sample.rubric_path) if sample.rubric_path else None
                    plan = self.controller.initial(initial_input(sample,state.diagnosis,self.config,rubric,state=state),
                        lambda p:self._initial_validate(p,sample,state.diagnosis,rubric))
                    for field in ("requirements","draft_profile","routing","support_profile","strategy","issues","strengths"):
                        setattr(state, field, getattr(plan,field))
                    if self._feedback_owned(state):
                        state.checklist=[]
                        state.strategy.max_turns=self.config.max_turns
                        state.strategy.remaining_turns=0 if plan.routing.mode=="no_change" else self.config.max_turns
                    else: state.checklist=plan.checklist
                    state.meta["profile_basis"] = "text_requirements_and_rubrics"
                    state.optional_suggestions=plan.optional_suggestions
                    self._student_tasks(state)
                    self.store.write("initial_plan.json",plan)
                    self.store.write("initial_prescription.json",state)
                    if not self._actionable(state) or not state.strategy.remaining_turns:
                        self._finish(state, 'student_input_required' if state.student_tasks else 'controller_finished')
                    else:
                        next_step = "propose"
                elif phase == "propose":
                    actor = "피드백"
                    state.candidates = self._proposals(state,text,data(state.latest_review)).candidates
                    if self._feedback_owned(state): self._feedback_checklist(state)
                    else: self._extend_checklist(state)
                    state.selection = []; state.selected_candidate_ids = []
                    next_step = "select"
                elif phase == "select":
                    self._progress("selecting", "전체 후보에서 우선순위·단계·부담에 따라 이번 과제를 선택 중")
                    selected, state.selection, capacity = select(state.candidates,state,text,
                        strict_stage=state.routing.mode == "staged")
                    if (capacity or not selected) and state.execution.get("capacity_turn") != state.turn+1:
                        next_step = "capacity"
                    elif not selected:
                        state.status = "stopped"; state.stop_reason = "low_expected_value" if capacity else "uncertainty"
                    else:
                        turn = state.turn+1
                        prefix = f"turns/{turn:04}"
                        self.store.write(f"{prefix}/before_state.json",state)
                        state.pending_feedback = [Task(task_id=f"t{turn:03}-{n:02}", issue_ids=c.issue_ids,
                            checklist_ids=c.checklist_ids, student_message=c.student_message, summary=c.summary,
                            response_kind=c.response_kind, target_outcome=c.target_outcome, allowed_spans=c.allowed_spans,
                            support_type=c.support_type, estimated_effort=c.estimated_effort) for n,c in enumerate(selected,1)]
                        state.selected_candidate_ids = [c.candidate_id for c in selected]
                        state.turn = turn; state.strategy.remaining_turns -= 1
                        state.status = "awaiting_"+selected[0].response_kind
                        state.latest_response = None; state.pending_diagnosis = None
                        selected_checks = {c for t in state.pending_feedback for c in t.checklist_ids}
                        for c in state.checklist:
                            if c.id in selected_checks: c.status = "selected"
                        for t in state.pending_feedback:
                            if t.response_kind == "answer":
                                state.student_tasks.append({"task_id":t.task_id,"issue_ids":t.issue_ids,
                                    "question":t.student_message,"status":"awaiting","answer":None})
                        self.store.write(f"{prefix}/candidates.json",{"candidates":state.candidates})
                        self.store.write(f"{prefix}/selection.json",state.selection)
                        self.store.write(f"{prefix}/feedback.json",state.pending_feedback)
                        self.store.write(f"{prefix}/pending_state.json",state)
                        next_step = "simulate"
                elif phase == "capacity":
                    actor = "총괄"
                    cap = self.controller.capacity({**feedback_input(state,text),"selection":state.selection},
                        lambda c:self._delta(state.model_copy(deep=True),c.next_strategy_delta,c.reason))
                    self._delta(state,cap.next_strategy_delta,cap.reason)
                    state.execution["capacity_turn"] = state.turn+1
                    deferred={i.id for i in state.issues if i.requires_student_input and i.status=='deferred'}
                    if state.student_tasks and (cap.action=='ask_student' or (state.strategy.focus and set(state.strategy.focus)<=deferred)):
                        self._finish(state, 'student_input_required')
                    elif cap.action == "stop":
                        self._finish(state, "low_expected_value")
                    else: next_step = "propose"
                elif phase == "simulate":
                    from .simulator import generate_response
                    actor = "학생 LLM 시뮬레이터"
                    self._progress("simulating", "학생 LLM이 이번 체크리스트를 보고 수정 중")
                    response = generate_response(self,state)
                    revision = response["revision"] if response["revision"] is not None else text
                    state.latest_response = {**response,"origin":"llm_simulator",
                        "base_document_version":state.current_document.version,
                        "base_state_version":state.state_version,
                        "diff":compare(text,revision,state.pending_feedback)}
                    next_step = "rescore" if revision != text and state.execution.get("rescore",True) else "review"
                elif phase == "rescore":
                    actor = "Kanana LoRA"
                    self._progress("scoring", "LLM 수정본을 다시 채점 중")
                    state.pending_diagnosis = self.tools.diagnose(state.meta["question"], state.latest_response["revision"])
                    next_step = "review"
                elif phase == "review":
                    actor = "총괄"
                    response = state.latest_response
                    # Inability is reported to the controller, never fabricated as a student answer.
                    kwargs = {"revision":response.get("revision") or text} if state.status == "awaiting_revision" else {
                        "answer":response.get("answer"), "inability":response.get("cannot_apply")}
                    state = self.submit(**kwargs, state_version=state.state_version, origin="llm_simulator",
                        present_next=False, diagnosis_override=state.pending_diagnosis,
                        response_meta=response, _locked=True)
                    next_step = "propose" if state.status == "running" else None
                return self._record_step(state,before,phase,actor,reads,next_step)
            except Exception as exc:
                if self.store.load().status != "failed": self._fail(exc)
                raise

    def _feedback_checklist(self,state):
        """Each feedback candidate is a concrete criterion, stored once in the checklist."""
        checks={c.id:c for c in state.checklist}
        issues={i.id:i for i in state.issues}
        for n,candidate in enumerate(state.candidates,1):
            if not candidate.checklist_ids:
                # Candidate IDs are local to a proposal, never global issue identities.
                key=f"check_t{state.turn+1}_{state.execution.get('step_index',0)}_{n}"
                while key in checks: key += '_new'
                candidate.checklist_ids=[key]
            related=[issues[i] for i in candidate.issue_ids]
            category="student_input" if candidate.response_kind=="answer" else (
                "macro" if any(i.category=="macro" for i in related) else "micro")
            for key in candidate.checklist_ids:
                old=checks.get(key)
                check=ChecklistItem(id=key,issue_ids=candidate.issue_ids,
                    label=candidate.summary or candidate.target_outcome,category=category,
                    priority=candidate.priority or (old.priority if old else n),
                    status=old.status if old else "open")
                checks[key]=check
        state.checklist=list(checks.values())
        if state.routing.mode=="single_pass":
            state.strategy.max_items=max(1,len(state.candidates))
            state.strategy.effort_budget=max(1,sum(c.estimated_effort for c in state.candidates))

    def _extend_checklist(self, state):
        """New controller/feedback issues become visible without deleting older criteria."""
        covered = {i for c in state.checklist for i in c.issue_ids}
        for issue in state.issues:
            if issue.id not in covered and issue.status not in TERMINAL:
                state.checklist.append(ChecklistItem(id="check_"+issue.id,issue_ids=[issue.id],
                    label=issue.target_outcome,category=issue.category,
                    priority=max((c.priority for c in state.checklist),default=0)+1))

    def start(self, sample):
        sample=Input.model_validate(sample)
        with self.store.lock():
            if (self.store.path/"manifest.json").exists():
                raise ValueError("이미 존재하는 실행 폴더입니다; submit으로 재개하세요")
            self.store.write("manifest.json", {"run_id":uuid4().hex,"created_at":datetime.now(timezone.utc).isoformat(),
                "config":data(self.config),"original_source":data(sample.source),"sample_id":sample.sample_id,
                "feedback_backend":self.config.backend,"scoring_source":self.config.tools,
                "student_response_sources":[],"seed":self.config.seed,"human_review":{"status":"not_reviewed","notes":""}})
            self.store.checkpoint("initializing")
            try:
                self.provider.context={"turn":0,"phase":"initial"}
                document=self.store.snapshot(sample.essay,0)
                self._progress("scoring", "총괄의 진단 단계: Kanana LoRA 채점 중")
                diagnosis=self.tools.diagnose(sample.question,sample.essay)
                self.store.write("initial_diagnosis.json",diagnosis)
                rubric_text=read_text(sample.rubric_path) if sample.rubric_path else None
                def validate(plan):
                    requirements_valid(plan.requirements,sample.question,rubric_text,sample.essay,0)
                    issues_valid(plan.issues,plan.requirements,self._rubrics(diagnosis),sample.essay,0)
                    evidence_valid(plan.strengths,sample.essay,0)
                    evidence_valid(plan.support_profile.evidence,sample.essay,0)
                    if plan.draft_profile:
                        if plan.draft_profile.document_version != 0:
                            raise ValueError("수준 진단의 문서 버전 불일치")
                        evidence_valid(plan.draft_profile.evidence,sample.essay,0)
                    strategy_valid(plan.strategy,plan.issues,plan.requirements,self._rubrics(diagnosis),self.config)
                self._progress("diagnosing", "총괄이 글을 읽고 수준·목표·지도 계획을 작성 중")
                plan=self.controller.initial(initial_input(sample,diagnosis,self.config,rubric_text),validate)
                state=Prescription(run_id=read_json(self.store.path/"manifest.json")["run_id"],
                    meta={"question":sample.question,"rubric_reference":sample.rubric_path,
                          "original_reference":document.snapshot_path,"profile_basis":"text_requirements_and_rubrics"},current_document=document,
                    requirements=plan.requirements,diagnosis=diagnosis,strengths=plan.strengths,
                    support_profile=plan.support_profile,strategy=plan.strategy,issues=plan.issues,
                    draft_profile=plan.draft_profile)
                self.store.write("initial_plan.json",plan)
                self.store.save(state)
                self.store.write("initial_prescription.json",state)
                self._present(state,sample.essay)
                self.store.checkpoint("committed",state.state_version)
                return state
            except Exception as exc:
                self._fail(exc)
                raise

    def _delta(self,state,delta,reason):
        updated=state.strategy.model_copy(update={k:v for k,v in data(delta).items() if v is not None})
        if self._feedback_owned(state):
            updated.max_turns=self.config.max_turns
            updated.remaining_turns=max(0,self.config.max_turns-state.turn)
        updated.plan_version+=1; updated.decision_reason=reason
        updated.summary=delta.summary
        strategy_valid(updated,state.issues,state.requirements,self._rubrics(state.baseline_diagnosis or state.diagnosis),self.config,state.turn)
        state.strategy=updated

    def _proposals(self,state,text,recent):
        known_answers="\n".join(t["answer"] for t in state.student_tasks if t.get("answer")) or None
        def refresh(target,result):
            existing={i.id:i for i in target.issues}
            for u in result.anchor_updates:
                if u.issue_id not in existing:raise ValueError("없는 이슈의 anchor 갱신")
                for s in u.anchors:span_valid(s,text,state.current_document.version)
                existing[u.issue_id].anchors=u.anchors
                existing[u.issue_id].document_version=state.current_document.version
                existing[u.issue_id].anchor_status="current"
        def validate(result):
            existing={i.id for i in state.issues}
            for i in result.new_issues:
                if i.id in existing:
                    raise ValueError("기존 이슈를 새 ID/객체로 덮어쓸 수 없음")
                if i.full_document_scope and not self._feedback_owned(state):
                    raise ValueError("전체 문서 재구성은 총괄의 사전 승인 필요")
                evidence_valid(i.evidence,text,state.current_document.version)
            copy=state.model_copy(deep=True)
            refresh(copy,result)
            issues_valid([*copy.issues,*result.new_issues],state.requirements,self._rubrics(state.baseline_diagnosis or state.diagnosis),
                         text,state.current_document.version,known_answers)
            if self._feedback_owned(state):
                for c in result.candidates:
                    candidate_valid(c,copy.issues+result.new_issues,text,state.current_document.version,require_edit_scope=False)
                    if not c.student_message or not c.student_message.strip():
                        raise ValueError("학생에게 전달할 피드백 설명이 필요합니다")
                    for key in c.checklist_ids:
                        existing_check=next((v for v in state.checklist if v.id==key),None)
                        if existing_check and set(existing_check.issue_ids)!=set(c.issue_ids):
                            raise ValueError("기존 점검 항목의 이슈 연결을 다른 문제로 바꿀 수 없습니다")
            if state.execution and not self._feedback_owned(state):
                checks = {c.id:set(c.issue_ids) for c in state.checklist}
                checks.update({"check_"+i.id:{i.id} for i in result.new_issues})
                for c in result.candidates:
                    if not c.student_message or not c.student_message.strip():
                        raise ValueError("후보에 학생에게 제시할 student_message가 필요합니다")
                    if not c.checklist_ids or not set(c.checklist_ids) <= checks.keys():
                        raise ValueError("후보를 처방전 checklist_ids에 연결하세요")
                    if any(not checks[k].intersection(c.issue_ids) for k in c.checklist_ids):
                        raise ValueError("후보와 체크리스트의 issue_ids가 다릅니다")
        self._progress("proposing", "피드백 에이전트가 처방전에 맞춰 과제 후보를 작성 중")
        result=self.feedback.propose(feedback_input(state,text,recent),validate)
        refresh(state,result)
        state.issues.extend(result.new_issues)
        return result

    def _present(self,state,text,recent=None,force_answer=False):
        active=[i for i in state.issues if i.status not in TERMINAL]
        if not active:
            state.status="completed" if self._goals_met(state) else "stopped"
            state.stop_reason="goals_met" if self._goals_met(state) else "uncertainty";state.pending_feedback=[]
            self.store.save(state);return
        if state.turn >= state.strategy.max_turns or state.strategy.remaining_turns == 0:
            state.status="stopped";state.stop_reason="budget_exhausted";state.pending_feedback=[]
            self.store.save(state);return
        turn=state.turn+1
        self.provider.context={"turn":turn,"phase":"feedback"}
        prefix=f"turns/{turn:04}"
        self.store.write(f"{prefix}/before_state.json",state)
        proposals=self._proposals(state,text,recent)
        self.store.write(f"{prefix}/candidates.json",proposals)
        self._progress("selecting", "우선순위와 이번 턴 부담에 따라 과제를 선택 중")
        selected,records,needs_capacity=select(proposals.candidates,state,text)
        if force_answer:
            choices=[c for c in proposals.candidates if c.response_kind=="answer"]
            selected,records,needs_capacity=select(choices,state,text)
            records.extend({"candidate_id":c.candidate_id,"issue_ids":c.issue_ids,"decision":"deferred_strategy",
                            "reason":"총괄이 먼저 학생 답변 요청"} for c in proposals.candidates if c.response_kind!="answer")
        self.store.write(f"{prefix}/selection.json",records)
        if needs_capacity:
            def validate(cap):
                copy=state.model_copy(deep=True)
                self._delta(copy,cap.next_strategy_delta,cap.reason)
            cap=self.controller.capacity({**feedback_input(state,text,recent),"selection":records},validate)
            self.store.write(f"{prefix}/capacity_replan.json",cap)
            if cap.action=="stop":
                state.status="stopped";state.stop_reason="low_expected_value";self.store.save(state);return
            self._delta(state,cap.next_strategy_delta,cap.reason)
            proposals=self._proposals(state,text,{"capacity_reason":cap.reason})
            self.store.write(f"{prefix}/candidates_retry.json",proposals)
            selected,records,needs_capacity=select(proposals.candidates,state,text)
            if cap.action=="ask_student":
                selected=[c for c in selected if c.response_kind=="answer"]
            self.store.write(f"{prefix}/selection_retry.json",records)
        if not selected:
            state.status="stopped";state.stop_reason="uncertainty" if not needs_capacity else "low_expected_value"
            self.store.save(state);return
        self._progress("rendering", "선택한 과제를 학생용 체크리스트로 표현 중")
        rendered=self.feedback.render(selected,state,text)
        messages={r.candidate_id:r.student_message for r in rendered.items}
        tasks=[Task(task_id=f"t{turn:03}-{n:02}",issue_ids=c.issue_ids,student_message=messages[c.candidate_id],summary=c.summary,
                    response_kind=c.response_kind,target_outcome=c.target_outcome,allowed_spans=c.allowed_spans,
                    support_type=c.support_type,estimated_effort=c.estimated_effort) for n,c in enumerate(selected,1)]
        state.turn=turn; state.strategy.remaining_turns-=1; state.pending_feedback=tasks
        state.status="awaiting_answer" if tasks[0].response_kind=="answer" else "awaiting_revision"
        for t in tasks:
            if t.response_kind=="answer":
                state.student_tasks.append({"task_id":t.task_id,"issue_ids":t.issue_ids,"question":t.student_message,
                                            "status":"awaiting","answer":None})
        self.store.write(f"{prefix}/feedback.json",tasks)
        (self.store.path/f"{prefix}/feedback.md").write_text("\n\n".join(f"- {t.student_message}" for t in tasks)+"\n",encoding="utf-8")
        self.store.event("feedback_presented",turn=turn,task_ids=[t.task_id for t in tasks])
        self.store.save(state)
        self.store.write(f"{prefix}/pending_state.json",state)

    def _validate_review(self,result,state,before,after,version,answer):
        if result.draft_profile:
            if result.draft_profile.document_version != version:
                raise ValueError("수준 진단의 문서 버전 불일치")
            evidence_valid(result.draft_profile.evidence,after,version,answer)
        answer="\n".join([t["answer"] for t in state.student_tasks if t.get("answer")]+([answer] if answer else [])) or None
        if sorted(a.task_id for a in result.assessments)!=sorted(t.task_id for t in state.pending_feedback):
            raise ValueError(f"assessments.task_id는 이번 feedback의 {[t.task_id for t in state.pending_feedback]}만 각 1회. 다른 이슈는 issue_updates로 갱신")
        old={i.id:i for i in state.issues}
        if len({u.issue_id for u in result.issue_updates})!=len(result.issue_updates):
            raise ValueError("중복 이슈 상태 갱신")
        for a in result.assessments:
            evidence_valid(a.before_evidence,before,state.current_document.version)
            evidence_valid(a.after_evidence,after,version,answer)
            if not a.before_evidence or not a.after_evidence:
                raise ValueError("반영/해결 판정에는 전후 근거 필요")
        for u in result.issue_updates:
            if u.issue_id not in old or not u.evidence or not u.reason.strip():
                raise ValueError("없는 이슈 또는 갱신 근거 없음")
            evidence_valid(u.evidence,after,version,answer)
            if old[u.issue_id].status in TERMINAL and u.status not in {"open","partial",old[u.issue_id].status}:
                raise ValueError("종결 이슈 재개는 open/partial과 현재 근거 필요")
            if u.anchors is not None:
                for s in u.anchors:span_valid(s,after,version)
        task_by_id={t.task_id:t for t in state.pending_feedback}
        updates={i.id:i.status for i in result.new_or_remaining_issues}
        updates.update({u.issue_id:u.status for u in result.issue_updates})
        for a in result.assessments:
            if a.outcome in {"unresolved","uncertain"} and all(updates.get(k)=="resolved" for k in task_by_id[a.task_id].issue_ids):
                raise ValueError("미해결 목표의 모든 이슈를 해결로 바꿀 수 없음")
        required={r.id for r in state.requirements}
        if len({r.requirement_id for r in result.requirement_updates})!=len(result.requirement_updates):
            raise ValueError("중복 요구사항 갱신")
        for r in result.requirement_updates:
            if r.requirement_id not in required:raise ValueError("없는 요구사항 갱신")
            evidence_valid(r.evidence,after,version,answer)
        for i in result.new_or_remaining_issues:
            evidence_valid(i.evidence,after,version,answer)
        copy=state.model_copy(deep=True)
        self._apply_review(copy,result,before,after,version,answer,validation=True)
        issues_valid(copy.issues,copy.requirements,self._rubrics(copy.baseline_diagnosis or copy.diagnosis),after,version,answer)
        self._delta(copy,result.next_strategy_delta,result.reason)
        tasks={t.task_id:t for t in state.pending_feedback}
        required_reconsider=set()
        for a in result.assessments:
            if a.outcome!="resolved":
                required_reconsider.update(i for i in tasks[a.task_id].issue_ids if state.unsuccessful.get(i,0)>=1)
        if not self._feedback_owned(state) and not required_reconsider <= {r.issue_id for r in result.reconsideration}:
            raise ValueError("2회 연속 미해결 이슈는 분해/질문/철회/중단 재검토 필요")

    def _apply_review(self,state,review,before,after,version,answer,validation=False):
        if review.draft_profile:
            state.draft_profile=review.draft_profile
            state.meta["profile_basis"]="text_requirements_and_rubrics"
        if before!=after:remap_anchors(state.issues,before,after,version)
        # Full remaining issues refresh the same ID; explicit status updates win.
        merged={i.id:i for i in state.issues}
        merged.update({i.id:i.model_copy(deep=True) for i in review.new_or_remaining_issues})
        state.issues=list(merged.values())
        for u in review.issue_updates:
            i=next(i for i in state.issues if i.id==u.issue_id)
            i.status=u.status;i.evidence=u.evidence
            if u.anchors is not None:
                i.anchors=u.anchors;i.anchor_status="current";i.document_version=version
            for name in ('requires_student_input','student_question','depends_on','restructure'):
                if getattr(u,name) is not None: setattr(i,name,getattr(u,name))
        for update in review.requirement_updates:
            r=next(r for r in state.requirements if r.id==update.requirement_id)
            r.satisfaction=update.satisfaction;r.evidence=update.evidence
        if self._feedback_owned(state):
            self._student_tasks(state)
        state.optional_suggestions=list(dict.fromkeys([*state.optional_suggestions,*review.optional_suggestions]))

    def submit(self, *, revision=None, answer=None, state_version=None, document_version=None, origin="human",
               present_next=True, diagnosis_override=None, response_meta=None, inability=None, _locked=False):
        if not inability and (revision is None)==(answer is None):raise ValueError("revision/answer 중 하나만 제출")
        value=revision if revision is not None else (answer or inability)
        if not value.strip():raise ValueError("빈 학생 응답")
        if origin not in {"human","scripted","llm_simulator"}:raise ValueError("학생 출처 오류")
        with (nullcontext() if _locked else self.store.lock()):
            state=self.store.load()
            if state_version is not None and state.state_version!=state_version:raise ValueError("state version conflict")
            if document_version is not None and state.current_document.version!=document_version:raise ValueError("document version conflict")
            kind="revision" if revision is not None else "answer"
            response_hash=digest(kind+"\0"+value)
            if response_hash in state.submission_hashes and not (origin=='llm_simulator' and state.execution):
                raise ValueError("중복 학생 제출")
            if state.status not in {"awaiting_revision","awaiting_answer"}:raise ValueError("학생 응답을 기다리는 상태가 아님")
            if state.status!="awaiting_"+kind:raise ValueError(f"현재 pending은 {state.status}; {kind} 제출 불가")
            before=self.store.text(state);after=revision if revision is not None else before
            version=state.current_document.version+(after!=before)
            prefix=f"turns/{state.turn:04}"
            self.store.checkpoint("review_pending",state.state_version,turn=state.turn)
            response={**(response_meta or {}),"kind":kind,"origin":origin,"answer":answer,"revision":revision,
                      "base_document_version":state.current_document.version,"base_state_version":state.state_version,
                      "response_hash":response_hash}
            try:
                if not state.execution: self.provider.context={"turn":state.turn,"phase":"review"}
                self.store.write(f"{prefix}/student_response.json",response)
                document=self.store.snapshot(after,version) if after!=before else state.current_document
                self._progress("reviewing", "학생 수정 결과 검토 준비")
                if diagnosis_override is not None:
                    diagnosis=diagnosis_override
                elif after!=before and state.execution and not state.execution.get("rescore",True):
                    diagnosis=Diagnosis(scorer=ToolResult(status="unavailable",backend="not_requested",
                        document_hash=digest(after),reason="수정본 재채점 미실행 · 원문 점수는 baseline_diagnosis 참조"))
                else:
                    diagnosis=self.tools.diagnose(state.meta["question"],after) if after!=before else state.diagnosis
                diff=compare(before,after,state.pending_feedback)
                self.store.write(f"{prefix}/diff.json",diff)
                self.store.write(f"{prefix}/diagnosis.json",diagnosis)
                self._progress("reviewing", "총괄이 항목별 반영·해결 여부와 다음 계획을 검토 중")
                review=self.controller.review(review_input(state,before,after,response,diagnosis,diff,version),
                    lambda r:self._validate_review(r,state,before,after,version,answer))
                self.store.write(f"{prefix}/review.json",review)
                return self._commit_review(state,review,before,after,response,document,diagnosis,diff,present_next)
            except Exception as exc:
                self._fail(exc)
                raise

    def recover_review(self, *, state_version):
        """Retry only an uncommitted review, preserving the saved submission/scoring."""
        with self.store.lock():
            state=self.store.load()
            if state.state_version != state_version:raise ValueError("state version conflict")
            prefix=f"turns/{state.turn:04}"
            if not (state.status=="failed" and state.execution and state.execution.get("next_step")=="review"
                    and state.pending_feedback and not (self.store.path/f"{prefix}/review.json").exists()):
                raise ValueError("재시도할 미완료 총괄 검토가 없습니다")
            before_state=data(state)
            before=self.store.text(state)
            response=read_json(self.store.path/f"{prefix}/student_response.json")
            after=response["revision"] if response["revision"] is not None else before
            version=state.current_document.version+(after!=before)
            if response["base_document_version"] != state.current_document.version:
                raise ValueError("저장된 제출물의 문서 버전이 다릅니다")
            document=Document(version=version,content_hash=digest(after),snapshot_path=f"documents/v{version:03}.txt")
            if read_text(self.store.path/document.snapshot_path)!=after:
                raise ValueError("저장된 수정본이 제출물과 다릅니다")
            diagnosis=Diagnosis.model_validate(read_json(self.store.path/f"{prefix}/diagnosis.json"))
            diff=read_json(self.store.path/f"{prefix}/diff.json")
            if diagnosis.scorer.document_hash!=digest(after):
                raise ValueError("저장된 채점 결과의 문서가 다릅니다")
            self.provider.context={"turn":state.turn,"phase":"review","recovery":True,
                "prescription_version":state.state_version,
                "read_fields":["current_text","latest_response","pending_feedback","requirements","issues","strategy","checklist"]}
            self.store.event("review_retry",turn=state.turn,from_state_version=state.state_version,
                reused=[f"{prefix}/student_response.json",f"{prefix}/diagnosis.json",f"{prefix}/diff.json",document.snapshot_path])
            try:
                self._progress("reviewing","저장된 수정본으로 총괄 검토 재시도 중 · 수정·재채점 재실행 없음")
                review=self.controller.review(review_input(state,before,after,response,diagnosis,diff,version),
                    lambda r:self._validate_review(r,state,before,after,version,response.get("answer")))
                self.store.write(f"{prefix}/review.json",review)
                state=self._commit_review(state,review,before,after,response,document,diagnosis,diff,False)
                return self._record_step(state,before_state,"review","총괄",self.provider.context["read_fields"],
                    "propose" if state.status=="running" else None)
            except Exception as exc:
                self._fail(exc)
                raise

    def resume_technical(self, *, state_version):
        """Resume an interrupted phase, never regenerate a committed revision."""
        with self.store.lock():
            state=self.store.load()
            if state.state_version!=state_version: raise ValueError('state version conflict')
            phase=(state.execution or {}).get('next_step')
            if state.status=='stopped' and state.stop_reason=='uncertainty' and state.execution.get('last_step')=='select':
                phase='select' if state.candidates else 'capacity'
                state.execution.pop('capacity_turn',None)
            elif state.status!='failed' or phase not in {'diagnose','propose','capacity','simulate','review'}:
                raise ValueError('No recoverable technical phase')
            if phase=='review' and (self.store.path/f'turns/{state.turn:04}/student_response.json').exists():
                raise ValueError('Use recover_review to reuse the saved submission')
            previous=data(state)
            state.status='awaiting_'+state.pending_feedback[0].response_kind if state.pending_feedback else 'running'
            state.stop_reason=None
            state.execution['next_step']=phase
            self.store.event('technical_resume',phase=phase,previous_status=previous['status'],
                             previous_reason=previous['stop_reason'],state_version=state_version)
            self.store.save(state)
            return state

    def _commit_review(self,state,review,before,after,response,document,diagnosis,diff,present_next):
        prefix=f"turns/{state.turn:04}"
        answer=response.get("answer");origin=response["origin"]
        response_hash=response["response_hash"];version=document.version
        closed_before={i.id for i in state.issues if i.status in TERMINAL}
        refreshed=[i.id for i in review.new_or_remaining_issues if i.id in {old.id for old in state.issues}]
        old_strategy=data(state.strategy)
        if self.config.policy=="adaptive":
            self._apply_review(state,review,before,after,version,answer)
            self._delta(state,review.next_strategy_delta,review.reason)
        else:
            # Comparison: observations are stored, but the initial teaching
            # order and scaffold are not updated from this review.
            remap_anchors(state.issues,before,after,version)
        taskmap={t.task_id:t for t in state.pending_feedback}
        for a in review.assessments:
            for key in taskmap[a.task_id].issue_ids:
                state.unsuccessful[key]=0 if a.outcome=="resolved" else state.unsuccessful.get(key,0)+1
        for t in state.student_tasks:
            if t["task_id"] in taskmap and answer is not None:
                t.update(status="answered",answer=answer,origin=origin)
        state.current_document=document;state.diagnosis=diagnosis
        state.submission_hashes.append(response_hash)
        state.history.append({"turn":state.turn,"path":prefix,"action":review.next_action,
            "reason":review.reason,"strategy_before":old_strategy,"strategy_after":data(state.strategy),
            "review_policy_use":self.config.policy=="adaptive","refreshed_issue_ids":refreshed})
        if state.execution:
            state.current_text=after; state.latest_review=review; state.pending_diagnosis=None
            state.history[-1].update(feedback=data(list(taskmap.values())),response=response,review=data(review),diff=diff)
            assessments={a.task_id:a for a in review.assessments}
            for task in taskmap.values():
                for check in state.checklist:
                    if check.id in task.checklist_ids: check.status=assessments[task.task_id].outcome
            statuses={i.id:i.status for i in state.issues}
            for check in state.checklist:
                if all(statuses[i] in TERMINAL for i in check.issue_ids):
                    check.status="resolved" if all(statuses[i]=="resolved" for i in check.issue_ids) else "invalidated"
                elif check.status in {"resolved","invalidated"}:
                    check.status="open"
            if not self._feedback_owned(state): self._extend_checklist(state)
        state.pending_feedback=[];state.status="running";state.stop_reason=None
        active=self._actionable(state) if self._feedback_owned(state) else [i for i in state.issues if i.status not in TERMINAL]
        if not active:
            if self._feedback_owned(state):
                self._finish(state,'student_input_required' if state.student_tasks else 'controller_finished')
            else:
                state.status="completed" if self._goals_met(state) else "stopped"
                state.stop_reason="goals_met" if self._goals_met(state) else "uncertainty"
        elif state.execution and not state.execution.get("scoring_optional") and state.routing.mode=="single_pass":
            state.status="stopped";state.stop_reason="single_pass_reviewed"
        elif self.config.policy=="adaptive" and review.next_action=="stop":
            if self._feedback_owned(state): self._finish(state,review.stop_reason if review.stop_reason!='goals_met' else 'controller_finished')
            else:
                state.status="stopped";state.stop_reason=review.stop_reason if review.stop_reason!="goals_met" else "uncertainty"
        elif state.turn>=state.strategy.max_turns or state.strategy.remaining_turns==0:
            state.status="stopped";state.stop_reason="budget_exhausted"
        if state.status=="running" and state.execution and state.execution.get("scoring_optional") and state.routing.mode=="single_pass":
            state.routing.mode="staged"
            state.routing.reason=review.reason
        self.store.save(state)
        self.store.write(f"{prefix}/after_state.json",state)
        manifest=read_json(self.store.path/"manifest.json")
        manifest["student_response_sources"]=sorted(set(manifest["student_response_sources"]+[origin]))
        self.store.write("manifest.json",manifest,replace=True)
        self.store.event("review_committed",turn=state.turn,next_action=review.next_action,policy=self.config.policy)
        if state.status=="running" and present_next:
            recent={"feedback":data(list(taskmap.values())),"review":data(review),"student_answer":answer}
            if self.config.policy=="fixed_plan":recent={"feedback":data(list(taskmap.values()))}
            self._present(state,after,recent,force_answer=review.next_action=="ask_student" and self.config.policy=="adaptive")
        self.store.checkpoint("committed",state.state_version)
        return state

    def close(self):
        self.provider.close();self.tools.close()
