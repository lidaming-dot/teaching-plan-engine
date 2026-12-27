from .enums import AgentRole as A
from .enums import TaskPhase as P

from .contracts import Capability

CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        capability_id="cap_quiz_v1",
        task_type="generate_diagnostic_quiz",
        allowed_role=A.QUIZ_GENERATOR,
        task_phase=P.QUIZ_GENERATION,
        required_input_kinds={"course_configuration"},
        optional_input_kinds={"learner_state", "user_preference"},
        output_kind="diagnostic_item",
        max_model_calls=1,
        intent_tags=["出题", "诊断题", "测验", "quiz"],
        verification_profile_id="verify-diagnostic-item-v1",
    ),
    Capability(
        capability_id="cap_grade_v1",
        task_type="grade_submission",
        allowed_role=A.CALIBRATED_JUDGE,
        task_phase=P.EVALUATION,
        required_input_kinds={"diagnostic_item", "student_submission", "rubric"},
        optional_input_kinds={"course_knowledge", "scoring_exemplar"},
        output_kind="grade_result",
        max_model_calls=0,
        budget_scale_kind="rubric",
        max_model_calls_per_unit=6,
        intent_tags=["评分", "批改", "grade"],
        verification_profile_id="verify-grade-result-v1",
    ),
    Capability(
        capability_id="cap_feedback_v1",
        task_type="compose_feedback",
        allowed_role=A.FEEDBACK_COMPOSER,
        task_phase=P.REPORTING,
        required_input_kinds={"grade_result"},
        optional_input_kinds={"learner_state", "user_preference"},
        output_kind="feedback_report",
        max_model_calls=1,
        intent_tags=["评语", "反馈", "feedback"],
        verification_profile_id="verify-feedback-report-v1",
    ),
    Capability(
        capability_id="cap_diagnose_v1",
        task_type="diagnose_learning_state",
        allowed_role=A.DIAGNOSTICIAN,
        task_phase=P.DIAGNOSIS,
        required_input_kinds={"grade_result", "student_submission", "diagnostic_item"},
        optional_input_kinds={"learner_state"},
        output_kind="diagnostic_result",
        max_model_calls=2,
        intent_tags=["诊断", "薄弱", "学情", "diagnose"],
        verification_profile_id="verify-diagnostic-result-v1",
    ),
    Capability(
        capability_id="cap_attainment_v1",
        task_type="analyze_attainment",
        allowed_role=A.ATTAINMENT_ANALYST,
        task_phase=P.ATTAINMENT,
        required_input_kinds={"course_configuration"},
        optional_input_kinds={"grade_result"},
        output_kind="attainment_conclusion",
        max_model_calls=10,
        intent_tags=["达成度", "attainment"],
        verification_profile_id="verify-attainment-conclusion-v1",
    ),
    Capability(
        capability_id="cap_report_v1",
        task_type="compose_teacher_report",
        allowed_role=A.TEACHER_REPORTER,
        task_phase=P.REPORTING,
        required_input_kinds={"attainment_conclusion"},
        optional_input_kinds={"grade_result", "learner_state"},
        output_kind="teacher_report",
        max_model_calls=1,
        intent_tags=["教师报告", "教学报告", "report"],
        verification_profile_id="verify-teacher-report-v1",
    ),
)

CAPABILITY_BY_TASK = {c.task_type: c for c in CAPABILITIES}


def capability_model_call_upper(
    capability: Capability, resource_counts: dict[str, int] | None = None
) -> int:
    """Return the input-sensitive static upper bound declared by a capability."""

    if not capability.budget_scale_kind:
        return capability.max_model_calls
    count = max(1, (resource_counts or {}).get(capability.budget_scale_kind, 1))
    return capability.max_model_calls + capability.max_model_calls_per_unit * count
