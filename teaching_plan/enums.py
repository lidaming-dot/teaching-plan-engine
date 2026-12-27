from enum import StrEnum


class TaskPhase(StrEnum):
    ORCHESTRATION = "orchestration"
    QUIZ_GENERATION = "quiz_generation"
    EVALUATION = "evaluation"
    DIAGNOSIS = "diagnosis"
    ATTAINMENT = "attainment"
    REPORTING = "reporting"
    MEMORY_MAINTENANCE = "memory_maintenance"


class AgentRole(StrEnum):
    INTENT_DECOMPOSER = "intent_decomposer"
    QUIZ_GENERATOR = "quiz_generator"
    RUBRIC_NORMALIZER = "rubric_normalizer"
    CALIBRATED_JUDGE = "calibrated_judge"
    EVIDENCE_ADVOCATE = "evidence_advocate"
    EVIDENCE_SKEPTIC = "evidence_skeptic"
    ROUTE_VERIFIER = "route_verifier"
    TRUST_SEMANTIC_REVIEWER = "trust_semantic_reviewer"
    FEEDBACK_COMPOSER = "feedback_composer"
    DIAGNOSTICIAN = "diagnostician"
    CANDIDATE_EXTRACTOR = "candidate_extractor"
    ATTAINMENT_ANALYST = "attainment_analyst"
    ATTAINMENT_SEMANTIC_MAPPER = "attainment_semantic_mapper"
    ATTAINMENT_EXPLAINER = "attainment_explainer"
    TEACHER_REPORTER = "teacher_reporter"


class ArtifactUse(StrEnum):
    DOWNSTREAM_REASONING = "downstream_reasoning"
    EVENT_STORAGE = "event_storage"
    CANDIDATE_EXTRACTION = "candidate_extraction"
    MEMORY_UPDATE = "memory_update"
    OFFICIAL_DECISION = "official_decision"
    DEGRADED_DISPLAY = "degraded_display"


class TaskStatus(StrEnum):
    PLANNED = "planned"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    STALE = "stale"
    CANCELLED = "cancelled"


class InputChannel(StrEnum):
    TASK_MATERIAL = "task_material"
    TYPED_ARTIFACT = "typed_artifact"
    CURRENT_EVIDENCE = "current_evidence"
    FROZEN_GRADE = "frozen_grade"
    VERIFIED_PATH = "verified_path"
    REPORT_ONLY = "report_only"
