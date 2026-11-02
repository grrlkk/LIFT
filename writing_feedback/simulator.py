"""Experimental student, never called automatically in student mode."""
from pydantic import Field
from .adapters import digest
from .schemas import Model
from .store import data


class Patch(Model):
    task_id: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    expected_text: str
    replacement_text: str


class Simulation(Model):
    base_document_version: int
    base_document_hash: str
    patches: list[Patch]
    answer: str | None = None
    cannot_apply: str | None = None


class FullTextSimulation(Model):
    text: str | None = None
    cannot_apply: str | None = None


def generate_response(engine, state):
    """Generate only; scoring and controller review are separate user-driven steps."""
    def validate(response):
        if not response.cannot_apply:
            if not response.text or not response.text.strip():
                raise ValueError("text에 이번 과제의 응답을 쓰거나 cannot_apply에 이유를 적으세요")
    kind = "answer" if state.status == "awaiting_answer" else "revision"
    from .roles import prescription_view
    view=prescription_view(state,{'question':'/meta/question','document':'/current_text',
        'document_version':'/current_document/version','checklist':'/pending_feedback'})
    result = engine.provider.request("student_simulator", {
        **view, "mode":"full_text",
        "requested_response_kind":kind,
        "confirmed_student_answers":[{"answer":t["answer"],"origin":t.get("origin","unknown")} for t in state.student_tasks if t.get("answer")],
    }, FullTextSimulation, validate)
    return {"revision":result.text if kind=="revision" else None,
            "answer":result.text if kind=="answer" else None, "cannot_apply":result.cannot_apply}


def apply_patches(text, version, tasks, simulation):
    if simulation.base_document_version!=version or simulation.base_document_hash!=digest(text):
        raise ValueError("patch base document version/hash mismatch")
    if simulation.answer is not None and simulation.patches:
        raise ValueError("answer와 patches는 동시에 제출할 수 없음")
    by_id={t.task_id:t for t in tasks}
    patches=sorted(simulation.patches,key=lambda p:(p.start,p.end))
    for p in patches:
        if p.task_id not in by_id or by_id[p.task_id].response_kind!="revision":
            raise ValueError("patch가 수정 과제 ID를 참조하지 않음")
        if not 0<=p.start<=p.end<=len(text) or text[p.start:p.end]!=p.expected_text:
            raise ValueError("patch expected_text/range mismatch")
        if not any(s.document_version==version and s.start<=p.start<=p.end<=s.end
                   for s in by_id[p.task_id].allowed_spans):
            raise ValueError("patch outside allowed spans")
    for a,b in zip(patches,patches[1:]):
        # Adjacent nonempty replacements are legal. An insertion at either
        # boundary of another patch, or two same-position insertions, conflicts.
        if a.end>b.start or (a.end==b.start and (a.start==a.end or b.start==b.end)):
            raise ValueError("overlapping patches or conflicting boundary insertion")
    result=text
    for p in reversed(patches):result=result[:p.start]+p.replacement_text+result[p.end:]
    return result


def simulate(engine, *, behavior="제시된 과제에만 응답한다", virtual_answer=None):
    state=engine.store.load();text=engine.store.text(state)
    if state.status not in {"awaiting_revision","awaiting_answer"}:raise ValueError("pending 학생 과제 없음")
    def validate(value):
        apply_patches(text,state.current_document.version,state.pending_feedback,value)
        if state.status=="awaiting_answer" and (not value.answer or value.patches):
            raise ValueError("질문에는 답변만 필요")
        if state.status=="awaiting_revision" and value.answer is not None:
            raise ValueError("수정 과제에는 patch 응답 필요")
    payload={"question":state.meta["question"],"document":text,
        "base_document_version":state.current_document.version,"base_document_hash":digest(text),
        "checklist":data(state.pending_feedback),"behavior_condition":behavior,"virtual_student_answer":virtual_answer}
    try:
        response=engine.provider.request("student_simulator",payload,Simulation,validate)
    except Exception as exc:
        engine.store.event("simulator_failed",turn=state.turn,error_type=type(exc).__name__)
        raise
    engine.store.write(f"turns/{state.turn:04}/simulation.json",response)
    if response.cannot_apply:
        engine.store.event("simulator_cannot_apply",turn=state.turn,reason=response.cannot_apply)
        return state
    revised=apply_patches(text,state.current_document.version,state.pending_feedback,response)
    return engine.submit(answer=response.answer,origin="llm_simulator",state_version=state.state_version,
        document_version=state.current_document.version) if response.answer is not None else engine.submit(
            revision=revised,origin="llm_simulator",state_version=state.state_version,document_version=state.current_document.version)
