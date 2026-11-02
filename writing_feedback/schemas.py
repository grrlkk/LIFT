import os
from pathlib import Path

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.json_schema import SkipJsonSchema


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Source(Model):
    data_origin: Literal["real_student", "synthetic", "unknown"] = "unknown"
    reference: str | None = None


class RubricScore(Model):
    rubric_id: str
    label: str
    score: float
    min_score: float | None = None
    max_score: float | None = None


class Input(Model):
    sample_id: str
    question: str
    essay: str
    rubric_scores: list[RubricScore] = Field(default_factory=list)
    score_source: str | None = None
    score_on_start: bool = False
    rescore: bool = False
    rubric_path: str | None = None
    source: Source = Field(default_factory=Source)

    @field_validator("question", "essay", "sample_id")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("must contain non-whitespace text")
        return value  # Never strip or normalize student text.


class Config(Model):
    backend: Literal["fixture", "live_llm"] = "fixture"
    fixture_path: str | None = None
    tools: Literal["fixture", "native", "unavailable", "precomputed"] = "unavailable"
    precomputed_path: str | None = None
    feak_root: str = Field(default_factory=lambda: os.environ.get("LIFT_FEAK_ROOT", str(Path.home() / "FEAK-Agent")))
    legacy_root: str = str(Path(__file__).resolve().parent / "resources")
    legacy_config: str = "configs/runtime.yaml"
    native_config: str | None = None
    model: str = "gpt-6-luna"
    max_items: int = Field(default=2, ge=1)
    effort_budget: int = Field(default=3, ge=1)
    max_turns: int = Field(default=4, ge=1)
    max_calls: int = Field(default=40, ge=1)
    budget_usd: float = Field(default=0.5, gt=0)
    max_output_tokens: int = Field(default=8192, ge=256)
    seed: int = 42
    policy: Literal["adaptive", "fixed_plan"] = "adaptive"


class Span(Model):
    document_version: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    quote: str


class Evidence(Model):
    kind: Literal["quote", "absence", "answer"] = Field(default="quote",
        description="quote: 글 원문 인용. absence: 글에서 내용 부재. answer: 후속 질문에 학생이 별도로 제출한 답변 인용; 글 원문에는 사용하지 않는다.")
    document_version: int = Field(default=0, ge=0)
    quote: str = ""
    explanation: str
    scope: Span | None = None


class Requirement(Model):
    id: str
    text: str
    summary: str | None = None
    source_type: Literal["question_explicit", "rubric_explicit", "recommendation"]
    source_quote: str
    source_reference: str | None = None
    satisfaction: Literal["met", "unmet", "uncertain", "not_applicable"]
    evidence: list[Evidence]


class ToolResult(Model):
    status: Literal["available", "unavailable", "error"]
    backend: str
    model_or_tool_version: str | None = None
    document_hash: str
    raw: dict[str, Any] | None = None
    rubric_scores: list[RubricScore] = Field(default_factory=list)
    reason: str | None = None


class Diagnosis(Model):
    scorer: ToolResult
    # Read historical runs; current diagnosis never executes or supplies features.
    features: ToolResult | None = Field(default=None, exclude=True)


class DraftProfile(Model):
    document_version: int = Field(ge=0)
    current_level: str
    summary: str
    evidence: list[Evidence]
    # Accept historical records without asking new models to interpret scores.
    score_interpretation: SkipJsonSchema[str | None] = Field(default=None, exclude=True)
    teaching_focus: str
    uncertainty: str


Scaffold = Literal["direct_task", "question", "hint", "sentence_starter", "decompose"]
Stage = Literal["clarify", "macro", "micro", "mixed"]
IssueStatus = Literal["open", "partial", "resolved", "deferred", "invalidated"]


class Support(Model):
    explanation_style: str
    preferred_scaffold: Scaffold
    evidence: list[Evidence]
    uncertainty: str


class Strategy(Model):
    focus: list[str] = Field(description='Existing issue, requirement, or rubric IDs only, e.g. ["issue1"]. Put prose in summary.')
    stage: Stage
    max_items: int = Field(ge=1)
    effort_budget: int = Field(ge=1)
    scaffold: Scaffold
    # Historical fields; new web runs use the configured execution ceiling only.
    max_turns: SkipJsonSchema[int] = Field(default=4, ge=1)
    remaining_turns: SkipJsonSchema[int] = Field(default=4, ge=0)
    plan_version: int = Field(default=1, ge=1)
    decision_reason: str
    summary: str | None = None


class StrategyDelta(Model):
    summary: str | None = None
    focus: list[str] | None = Field(default=None, description='Existing issue, requirement, or rubric IDs only, never prose.')
    stage: Stage | None = None
    max_items: int | None = Field(default=None, ge=1)
    effort_budget: int | None = Field(default=None, ge=1)
    scaffold: Scaffold | None = None
    remaining_turns: SkipJsonSchema[int | None] = Field(default=None, ge=0)


class Issue(Model):
    id: str
    title: str
    category: Literal["student_input", "macro", "micro"]
    document_version: int = Field(ge=0)
    anchors: list[Span]
    evidence: list[Evidence]
    target_outcome: str
    requirement_ids: list[str]
    rubric_ids: list[str]
    severity: int = Field(ge=1, le=3)
    effort: int = Field(ge=1, le=3)
    depends_on: list[str]
    requires_student_input: bool
    status: IssueStatus = "open"
    restructure: bool = False
    full_document_scope: bool = False
    anchor_status: Literal["current", "needs_rediagnosis"] = "current"
    student_question: str | None = None


class Routing(Model):
    mode: Literal["single_pass", "staged", "no_change"]
    reason: str


class ChecklistItem(Model):
    id: str
    issue_ids: list[str] = Field(min_length=1)
    label: str
    category: Literal["macro", "micro", "student_input"]
    priority: int = Field(ge=1)
    status: Literal["open", "selected", "resolved", "partial", "unresolved", "uncertain", "deferred", "invalidated"] = "open"


class InitialPlan(Model):
    routing: Routing | None = None
    # Read old plans; checklist authorship now belongs to feedback proposals.
    checklist: SkipJsonSchema[list[ChecklistItem]] = Field(default_factory=list)
    draft_profile: DraftProfile | None = None
    requirements: list[Requirement]
    support_profile: Support
    strategy: Strategy
    issues: list[Issue]
    strengths: list[Evidence]
    reason: str
    optional_suggestions: list[str] = Field(default_factory=list)


class Candidate(Model):
    candidate_id: str
    issue_ids: list[str] = Field(min_length=1)
    checklist_ids: list[str] = Field(default_factory=list)
    student_message: str | None = None
    summary: str | None = None
    priority: int | None = Field(default=None, ge=1)
    action: str
    response_kind: Literal["revision", "answer"]
    target_outcome: str
    allowed_spans: list[Span]
    support_type: Scaffold
    estimated_effort: int = Field(ge=1, le=3)


class AnchorUpdate(Model):
    issue_id: str
    anchors: list[Span]


class Proposals(Model):
    new_issues: list[Issue]
    candidates: list[Candidate]
    anchor_updates: list[AnchorUpdate] = Field(default_factory=list)


class RenderedItem(Model):
    candidate_id: str
    student_message: str


class Rendered(Model):
    items: list[RenderedItem]


class Task(Model):
    task_id: str
    issue_ids: list[str]
    checklist_ids: list[str] = Field(default_factory=list)
    student_message: str
    summary: str | None = None
    response_kind: Literal["revision", "answer"]
    target_outcome: str
    allowed_spans: list[Span]
    support_type: Scaffold
    estimated_effort: int


class Assessment(Model):
    task_id: str
    uptake: Literal["applied", "partial", "not_applied", "uncertain"]
    outcome: Literal["resolved", "partial", "unresolved", "uncertain"]
    before_evidence: list[Evidence]
    after_evidence: list[Evidence]
    meaning_or_authorship_concern: str | None
    reason: str
    summary: str | None = None


class IssueUpdate(Model):
    issue_id: str
    status: IssueStatus
    evidence: list[Evidence]
    reason: str
    anchors: list[Span] | None = None
    requires_student_input: bool | None = None
    student_question: str | None = None
    depends_on: list[str] | None = None
    restructure: bool | None = None


class RequirementUpdate(Model):
    requirement_id: str
    satisfaction: Literal["met", "unmet", "uncertain", "not_applicable"]
    evidence: list[Evidence]


class Reconsideration(Model):
    issue_id: str
    action: Literal["decompose", "question", "invalidate", "stop"]
    reason: str


class Review(Model):
    draft_profile: DraftProfile | None = None
    assessments: list[Assessment]
    issue_updates: list[IssueUpdate]
    requirement_updates: list[RequirementUpdate]
    new_or_remaining_issues: list[Issue]
    reconsideration: list[Reconsideration]
    next_action: Literal["continue", "replan", "ask_student", "stop"]
    next_strategy_delta: StrategyDelta
    reason: str
    stop_reason: Literal["goals_met", "no_progress", "uncertainty", "low_expected_value"] | None = None
    optional_suggestions: list[str] = Field(default_factory=list)


class CapacityPlan(Model):
    next_strategy_delta: StrategyDelta
    action: Literal["replan", "ask_student", "stop"]
    reason: str


class Document(Model):
    version: int
    content_hash: str
    snapshot_path: str


class Prescription(Model):
    schema_version: str = "1.4"
    baseline_diagnosis: Diagnosis | None = None
    execution: dict[str, Any] | None = None
    routing: Routing | None = None
    original_text: str | None = None
    current_text: str | None = None
    checklist: list[ChecklistItem] = Field(default_factory=list)
    candidates: list[Candidate] = Field(default_factory=list)
    selection: list[dict[str, Any]] = Field(default_factory=list)
    selected_candidate_ids: list[str] = Field(default_factory=list)
    latest_response: dict[str, Any] | None = None
    latest_review: Review | None = None
    pending_diagnosis: Diagnosis | None = None
    draft_profile: DraftProfile | None = None
    run_id: str
    state_version: int = 0
    meta: dict[str, Any]
    current_document: Document
    requirements: list[Requirement] = Field(default_factory=list)
    diagnosis: Diagnosis | None = None
    strengths: list[Evidence] = Field(default_factory=list)
    support_profile: Support | None = None
    strategy: Strategy | None = None
    issues: list[Issue] = Field(default_factory=list)
    pending_feedback: list[Task] = Field(default_factory=list)
    student_tasks: list[dict[str, Any]] = Field(default_factory=list)
    history: list[dict[str, Any]] = Field(default_factory=list)
    turn: int = 0
    status: Literal["running", "awaiting_revision", "awaiting_answer", "completed", "stopped", "failed"] = "running"
    stop_reason: str | None = None
    submission_hashes: list[str] = Field(default_factory=list)
    unsuccessful: dict[str, int] = Field(default_factory=dict)
    optional_suggestions: list[str] = Field(default_factory=list)
