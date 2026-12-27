"""离线适配层。只表达编译、校验和调度实际消费的字段，外部输入由 schema 检查。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .enums import AgentRole, ArtifactUse, InputChannel, TaskPhase, TaskStatus

QUERY_PLANNER_PROMPT_VERSION = "offline-plan-v1"


@dataclass
class Capability:
    capability_id: str
    task_type: str
    allowed_role: AgentRole
    task_phase: TaskPhase
    required_input_kinds: set[str]
    optional_input_kinds: set[str]
    output_kind: str
    max_model_calls: int
    intent_tags: list[str]
    verification_profile_id: str
    budget_scale_kind: str | None = None
    max_model_calls_per_unit: int = 0


@dataclass(frozen=True)
class Scope:
    course_id: str
    term_id: str
    learner_id: str | None = None


@dataclass
class TaskSpec:
    task_id: str
    task_type: str
    task_phase: TaskPhase
    description: str
    assigned_role: AgentRole
    payload_refs: list[str]
    required_output_kind: str
    awaits: list[str]
    course_id: str
    term_id: str
    learner_id: str | None
    rubric_version: str | None
    syllabus_version: str | None
    budget_ref: str
    status: TaskStatus = TaskStatus.PLANNED


@dataclass
class InputSpec:
    edge_id: str
    from_task_id: str
    to_task_id: str
    artifact_kind: str
    required: bool
    required_use: ArtifactUse
    channel: InputChannel = InputChannel.TYPED_ARTIFACT
    allow_forced: bool = False
    freshness_required: bool = True


@dataclass(frozen=True)
class PlanTask:
    local_id: str
    task_type: str
    awaits: tuple[str, ...] = ()
    objective: str = ""


@dataclass(frozen=True)
class PlanEdge:
    from_id: str
    to_id: str


@dataclass(frozen=True)
class Plan:
    tasks: list[PlanTask]
    edges: list[PlanEdge]


@dataclass(frozen=True)
class Analysis:
    uncovered: tuple[str, ...] = ()


@dataclass(frozen=True)
class PlannerResponse:
    plan: Plan
    analysis: Analysis = Analysis()


@dataclass
class IntentCoverageResult:
    intent_summary: str
    covered_task_types: list[str]
    declined_task_types: list[str]
    decline_reasons: dict[str, str]
    unmapped_goals: list[str]
    status: Literal["partial", "complete"]


@dataclass(frozen=True)
class Resource:
    artifact_kind: str
    estimated_count: int


@dataclass(frozen=True)
class PlanningContext:
    resources: list[Resource]


@dataclass(frozen=True)
class InvalidProposal:
    kind: str


@dataclass
class TaskGraphCandidate:
    graph_candidate_id: str
    intent_summary: str
    scope: Scope
    tasks: list[TaskSpec]
    edges: list[InputSpec]
    external_input_kinds: set[str]
    prompt_version: str
    resource_states: dict[str, str]
    resource_counts: dict[str, int]
    intent_analysis: Analysis
    coverage: IntentCoverageResult
    invalid_proposals: list[InvalidProposal] = field(default_factory=list)
    planning_context: PlanningContext | None = None


@dataclass(frozen=True)
class Budget:
    max_logical_calls: int = 100
    max_physical_attempts: int = 200
    max_tokens: int = 200_000


@dataclass(frozen=True)
class RuntimeBudgetState:
    logical_calls: int = 0
    physical_attempts: int = 0
    tokens: int = 0


@dataclass(frozen=True)
class GraphViolation:
    validator: str
    code: str
    message: str
    task_id: str | None = None
    field: str | None = None


@dataclass
class GraphValidationResult:
    validation_id: str
    graph_candidate_id: str
    status: Literal["accepted", "repairable", "rejected"]
    violations: list[GraphViolation]
    repair_scope: list[str]
