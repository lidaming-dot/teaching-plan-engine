from __future__ import annotations

from collections import defaultdict

from .contracts import Budget, TaskSpec
from .enums import TaskStatus

from .catalog import CAPABILITY_BY_TASK, capability_model_call_upper
from .contracts import RuntimeBudgetState, TaskGraphCandidate


class RuntimeBudgetGate:
    token_upper_per_logical_call = 8192

    def allows(
        self, budget: Budget, used: RuntimeBudgetState, remaining_logical_upper: int
    ) -> bool:
        remaining_physical_upper = remaining_logical_upper * 2
        remaining_token_upper = remaining_logical_upper * self.token_upper_per_logical_call
        return (
            used.logical_calls + remaining_logical_upper <= budget.max_logical_calls
            and used.physical_attempts + remaining_physical_upper <= budget.max_physical_attempts
            and used.tokens + remaining_token_upper <= budget.max_tokens
        )


class Scheduler:
    def __init__(self):
        self.budget_gate = RuntimeBudgetGate()

    def ready_set(
        self,
        graph: TaskGraphCandidate,
        statuses: dict[str, TaskStatus],
        available_artifacts: dict[str, dict],
        external_artifacts: dict[str, dict] | None = None,
    ) -> list[TaskSpec]:
        incoming = defaultdict(list)
        for edge in graph.edges:
            incoming[edge.to_task_id].append(edge)
        external_kinds = (
            set(graph.external_input_kinds)
            if external_artifacts is None
            else {kind for kind, value in external_artifacts.items() if value.get("current", True)}
        )
        ready = []
        for task in graph.tasks:
            if statuses.get(task.task_id, task.status) != TaskStatus.PLANNED:
                continue
            ok = True
            capability = CAPABILITY_BY_TASK.get(task.task_type)
            incoming_kinds = {
                edge.artifact_kind
                for edge in incoming[task.task_id]
                if edge.edge_id in available_artifacts
            }
            if (
                capability
                and not capability.required_input_kinds <= incoming_kinds | external_kinds
            ):
                continue
            for edge in incoming[task.task_id]:
                artifact = available_artifacts.get(edge.edge_id)
                if edge.required and artifact is None:
                    ok = False
                    break
                if artifact:
                    if edge.freshness_required and not artifact.get("current", True):
                        ok = False
                        break
                    if edge.required_use.value not in artifact.get("allowed_uses", []):
                        ok = False
                        break
                    if artifact.get("forced") and not edge.allow_forced:
                        ok = False
                        break
            if ok:
                ready.append(task)
        return sorted(ready, key=lambda t: (-self._downstream_depth(t.task_id, graph), t.task_id))

    def remaining_upper(self, graph: TaskGraphCandidate, statuses: dict[str, TaskStatus]) -> int:
        resource_counts = (
            {
                resource.artifact_kind: resource.estimated_count
                for resource in graph.planning_context.resources
            }
            if graph.planning_context
            else {}
        )
        return sum(
            capability_model_call_upper(CAPABILITY_BY_TASK[t.task_type], resource_counts)
            for t in graph.tasks
            if statuses.get(t.task_id, t.status) not in {TaskStatus.SUCCEEDED, TaskStatus.CANCELLED}
            and t.task_type in CAPABILITY_BY_TASK
        )

    @staticmethod
    def structural_parallelism(graph: TaskGraphCandidate) -> int:
        indegree = {t.task_id: 0 for t in graph.tasks}
        adj = defaultdict(list)
        for e in graph.edges:
            indegree[e.to_task_id] += 1
            adj[e.from_task_id].append(e.to_task_id)
        wave = [n for n, d in indegree.items() if d == 0]
        widest = 0
        while wave:
            widest = max(widest, len(wave))
            nxt = []
            for n in wave:
                for child in adj[n]:
                    indegree[child] -= 1
                    if indegree[child] == 0:
                        nxt.append(child)
            wave = nxt
        return widest

    @staticmethod
    def _downstream_depth(task_id: str, graph: TaskGraphCandidate) -> int:
        adj = defaultdict(list)
        for e in graph.edges:
            adj[e.from_task_id].append(e.to_task_id)

        def visit(node: str, seen: set[str]) -> int:
            return (
                0
                if node in seen or not adj[node]
                else 1 + max(visit(n, seen | {node}) for n in adj[node])
            )

        return visit(task_id, set())
