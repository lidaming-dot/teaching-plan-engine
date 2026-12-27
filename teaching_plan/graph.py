from __future__ import annotations

from collections import defaultdict, deque
from typing import Literal

from .contracts import Budget
from .enums import InputChannel, TaskPhase
from .ids import new_id

from .catalog import CAPABILITY_BY_TASK, capability_model_call_upper
from .contracts import GraphValidationResult, GraphViolation, TaskGraphCandidate

CHANNEL_PHASES: dict[InputChannel, set[TaskPhase]] = {
    InputChannel.TASK_MATERIAL: {
        TaskPhase.QUIZ_GENERATION,
        TaskPhase.EVALUATION,
        TaskPhase.DIAGNOSIS,
        TaskPhase.ATTAINMENT,
    },
    InputChannel.TYPED_ARTIFACT: set(TaskPhase),
    InputChannel.CURRENT_EVIDENCE: {
        TaskPhase.EVALUATION,
        TaskPhase.DIAGNOSIS,
        TaskPhase.ATTAINMENT,
    },
    InputChannel.FROZEN_GRADE: {TaskPhase.DIAGNOSIS, TaskPhase.ATTAINMENT, TaskPhase.REPORTING},
    InputChannel.VERIFIED_PATH: {TaskPhase.ATTAINMENT, TaskPhase.REPORTING},
    InputChannel.REPORT_ONLY: {TaskPhase.REPORTING},
}
STATIC_TOKEN_UPPER_PER_LOGICAL_CALL = 8192


class GraphValidator:
    def validate(self, candidate: TaskGraphCandidate, budget: Budget) -> GraphValidationResult:
        violations: list[GraphViolation] = []
        tasks = {t.task_id: t for t in candidate.tasks}
        incoming: dict[str, list] = defaultdict(list)
        for edge in candidate.edges:
            incoming[edge.to_task_id].append(edge)
        # 意图覆盖范围独立报告，图验证在这里检查提案结构。
        if len(tasks) != len(candidate.tasks):
            violations.append(
                GraphViolation(validator="V1", code="DUPLICATE_TASK_ID", message="任务编号不唯一")
            )
        if not candidate.tasks:
            violations.append(
                GraphViolation(
                    validator="V2", code="EMPTY_TASK_GRAPH", message="候选图没有可执行任务"
                )
            )
        if candidate.invalid_proposals:
            violations.append(
                GraphViolation(
                    validator="V2",
                    code="UNSUPPORTED_INTENT",
                    message="候选图包含非法提案："
                    + ", ".join(sorted({item.kind for item in candidate.invalid_proposals})),
                )
            )
        if len({edge.edge_id for edge in candidate.edges}) != len(candidate.edges):
            violations.append(
                GraphViolation(validator="V1", code="DUPLICATE_EDGE_ID", message="依赖边编号不唯一")
            )
        for task in candidate.tasks:
            cap = CAPABILITY_BY_TASK.get(task.task_type)
            if (
                cap is None
                or cap.allowed_role != task.assigned_role
                or cap.output_kind != task.required_output_kind
                or cap.task_phase != task.task_phase
            ):
                violations.append(
                    GraphViolation(
                        validator="V2",
                        code="CAPABILITY_MISMATCH",
                        task_id=task.task_id,
                        message="任务、角色、阶段或输出不匹配能力目录",
                    )
                )
            if (
                task.course_id != candidate.scope.course_id
                or task.term_id != candidate.scope.term_id
                or (candidate.scope.learner_id and task.learner_id != candidate.scope.learner_id)
            ):
                violations.append(
                    GraphViolation(
                        validator="V3",
                        code="SCOPE_EXPANSION",
                        task_id=task.task_id,
                        message="任务扩大或改变冻结作用域",
                    )
                )
            if cap:
                available = {
                    e.artifact_kind for e in incoming[task.task_id]
                } | candidate.external_input_kinds
                for required in cap.required_input_kinds - available:
                    violations.append(
                        GraphViolation(
                            validator="V4",
                            code="MISSING_REQUIRED_INPUT",
                            task_id=task.task_id,
                            field=required,
                            message=f"缺少必需输入 {required}",
                        )
                    )
        if self._has_cycle(tasks, candidate.edges):
            violations.append(
                GraphViolation(validator="V5", code="CYCLE_DETECTED", message="业务执行图存在循环")
            )
        for edge in candidate.edges:
            target = tasks.get(edge.to_task_id)
            source = tasks.get(edge.from_task_id)
            if not target or not source:
                violations.append(
                    GraphViolation(
                        validator="V4", code="UNKNOWN_EDGE_ENDPOINT", message="依赖边引用未知任务"
                    )
                )
                continue
            if edge.artifact_kind != source.required_output_kind:
                violations.append(
                    GraphViolation(
                        validator="V4",
                        code="EDGE_ARTIFACT_MISMATCH",
                        task_id=target.task_id,
                        field=edge.artifact_kind,
                        message="依赖边声明的产物类型与上游主输出契约不一致",
                    )
                )
            if target.task_phase not in CHANNEL_PHASES[edge.channel]:
                violations.append(
                    GraphViolation(
                        validator="V6",
                        code="CHANNEL_PHASE_DENIED",
                        task_id=target.task_id,
                        message="目标阶段不能接收该通道",
                    )
                )
            if edge.allow_forced and edge.required_use.value != "degraded_display":
                violations.append(
                    GraphViolation(
                        validator="V7",
                        code="FORCED_USE_UNSAFE",
                        task_id=target.task_id,
                        message="forced 输入只允许降级展示",
                    )
                )
        for task in candidate.tasks:
            if task.task_phase in {
                TaskPhase.EVALUATION,
                TaskPhase.DIAGNOSIS,
                TaskPhase.ATTAINMENT,
            } and (not task.rubric_version or not task.syllabus_version):
                violations.append(
                    GraphViolation(
                        validator="V8",
                        code="UNRESOLVED_VERSION",
                        task_id=task.task_id,
                        message="关键业务版本不可解析",
                    )
                )
        # 任务图生成前的规划也预留一次逻辑调用。
        resource_counts = (
            {
                resource.artifact_kind: resource.estimated_count
                for resource in candidate.planning_context.resources
            }
            if candidate.planning_context
            else {}
        )
        upper = 1 + sum(
            capability_model_call_upper(CAPABILITY_BY_TASK[t.task_type], resource_counts)
            for t in candidate.tasks
            if t.task_type in CAPABILITY_BY_TASK
        )
        upper_physical = upper * 2
        upper_tokens = upper * STATIC_TOKEN_UPPER_PER_LOGICAL_CALL
        if (
            upper > budget.max_logical_calls
            or upper_physical > budget.max_physical_attempts
            or upper_tokens > budget.max_tokens
        ):
            violations.append(
                GraphViolation(
                    validator="V9",
                    code="STATIC_BUDGET_EXCEEDED",
                    message=f"静态上界 logical={upper}, physical={upper_physical}, tokens={upper_tokens} 超过运行预算",
                )
            )
        hard = {
            "DUPLICATE_TASK_ID",
            "DUPLICATE_EDGE_ID",
            "EMPTY_TASK_GRAPH",
            "UNSUPPORTED_INTENT",
            "CAPABILITY_MISMATCH",
            "SCOPE_EXPANSION",
            "CYCLE_DETECTED",
            "UNKNOWN_EDGE_ENDPOINT",
            "EDGE_ARTIFACT_MISMATCH",
            "CHANNEL_PHASE_DENIED",
            "FORCED_USE_UNSAFE",
            "UNRESOLVED_VERSION",
            "STATIC_BUDGET_EXCEEDED",
        }
        status: Literal["accepted", "repairable", "rejected"] = (
            "rejected"
            if any(v.code in hard for v in violations)
            else "repairable"
            if violations
            else "accepted"
        )
        return GraphValidationResult(
            validation_id=new_id("graph_validation"),
            graph_candidate_id=candidate.graph_candidate_id,
            status=status,
            violations=violations,
            repair_scope=[v.task_id for v in violations if v.task_id],
        )

    @staticmethod
    def _has_cycle(tasks: dict, edges: list) -> bool:
        indegree = {tid: 0 for tid in tasks}
        adj = defaultdict(list)
        for e in edges:
            if e.from_task_id in tasks and e.to_task_id in tasks:
                indegree[e.to_task_id] += 1
                adj[e.from_task_id].append(e.to_task_id)
        queue = deque([n for n, d in indegree.items() if d == 0])
        seen = 0
        while queue:
            node = queue.popleft()
            seen += 1
            for nxt in adj[node]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        return seen != len(tasks)
