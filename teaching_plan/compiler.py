"""确定性编译：把模型的语义计划变成可执行任务图。

这一层是授权边界。模型提出「做哪些任务、谁依赖谁」，其余一切——正式编号、执行角色、
业务阶段、输出类型、边上传递的产物类型、作用域、版本——都由能力目录与调用方数据填充。
模型无法通过生成文本给自己授予角色、用途或版本。
"""

from __future__ import annotations

from .enums import ArtifactUse
from .contracts import InputSpec, Scope, TaskSpec
from .ids import new_id

from .catalog import CAPABILITY_BY_TASK
from .contracts import (
    QUERY_PLANNER_PROMPT_VERSION,
    IntentCoverageResult,
    PlannerResponse,
    TaskGraphCandidate,
)


class GraphCompiler:
    """把 :class:`PlannerResponse` 编译成 :class:`TaskGraphCandidate`。"""

    def compile(
        self,
        response: PlannerResponse,
        *,
        intent: str,
        scope: Scope,
        resource_states: dict[str, str],
        resource_counts: dict[str, int] | None = None,
    ) -> TaskGraphCandidate:
        tasks: list[TaskSpec] = []
        formal_id: dict[str, str] = {}
        local_type: dict[str, str] = {}
        declined: list[str] = []

        for proposed in response.plan.tasks:
            capability = CAPABILITY_BY_TASK.get(proposed.task_type)
            if capability is None:
                # 分类法外的任务类型。记录而不静默丢弃——教师必须能看到哪部分意图没有执行。
                # 离线入口已先核对目录。此处分支也支持单独调用编译器。
                declined.append(proposed.task_type)
                continue
            task_id = new_id(proposed.task_type)
            formal_id[proposed.local_id] = task_id
            local_type[proposed.local_id] = proposed.task_type
            tasks.append(
                TaskSpec(
                    task_id=task_id,
                    task_type=proposed.task_type,
                    task_phase=capability.task_phase,
                    description=proposed.objective or f"{intent} / {proposed.task_type}",
                    assigned_role=capability.allowed_role,
                    payload_refs=[],
                    required_output_kind=capability.output_kind,
                    awaits=sorted(set(proposed.awaits)),
                    course_id=scope.course_id,
                    term_id=scope.term_id,
                    learner_id=scope.learner_id,
                    rubric_version="rubric-v1",
                    syllabus_version="syllabus-v1",
                    budget_ref="budget:run",
                )
            )

        edges: list[InputSpec] = []
        for proposed_edge in response.plan.edges:
            upstream = formal_id.get(proposed_edge.from_id)
            downstream = formal_id.get(proposed_edge.to_id)
            if not upstream or not downstream:
                # 端点指向被丢弃或不存在的任务，边随之失效。
                continue
            upstream_capability = CAPABILITY_BY_TASK.get(local_type.get(proposed_edge.from_id, ""))
            edges.append(
                InputSpec(
                    edge_id=new_id("edge"),
                    from_task_id=upstream,
                    to_task_id=downstream,
                    # 边上传递什么，由上游能力的输出类型决定，模型不参与。
                    artifact_kind=upstream_capability.output_kind
                    if upstream_capability
                    else "task_result",
                    # 离线重放按必需边判断就绪，缺失的上游产物阻塞下游。
                    required=True,
                    required_use=ArtifactUse.DOWNSTREAM_REASONING,
                )
            )

        resolvable = {
            kind for kind, status in resource_states.items() if status in {"available", "awaitable"}
        }
        produced = {CAPABILITY_BY_TASK[task.task_type].output_kind for task in tasks}

        coverage = IntentCoverageResult(
            intent_summary=intent,
            covered_task_types=sorted({task.task_type for task in tasks}),
            declined_task_types=sorted(set(declined)),
            decline_reasons={},
            unmapped_goals=list(response.analysis.uncovered),
            status="partial" if declined or response.analysis.uncovered else "complete",
        )
        return TaskGraphCandidate(
            graph_candidate_id=new_id("graph_candidate"),
            intent_summary=intent,
            scope=scope,
            tasks=tasks,
            edges=edges,
            external_input_kinds=resolvable - produced,
            prompt_version=QUERY_PLANNER_PROMPT_VERSION,
            resource_states=dict(resource_states),
            resource_counts=dict(resource_counts or {}),
            intent_analysis=response.analysis,
            coverage=coverage,
        )
