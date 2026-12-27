"""适配三元绑定、原始编译器和调度器。这个模块只重放依赖关系。"""

from __future__ import annotations

from dataclasses import dataclass

from . import typed_planning_scoped as typed
from .catalog import CAPABILITIES, CAPABILITY_BY_TASK, capability_model_call_upper
from .compiler import GraphCompiler
from .contracts import (
    Budget,
    Plan,
    PlanEdge,
    PlannerResponse,
    PlanTask,
    PlanningContext,
    Resource,
    RuntimeBudgetState,
    Scope,
    TaskGraphCandidate,
)
from .enums import ArtifactUse, TaskStatus
from .graph import GraphValidator
from .scheduler import Scheduler
from .schema import PlanError

SIGNATURES = {
    c.task_type: {
        "required": sorted(c.required_input_kinds),
        "optional": sorted(c.optional_input_kinds),
        "output": c.output_kind,
    }
    for c in CAPABILITIES
}


@dataclass
class Compiled:
    candidate: TaskGraphCandidate
    local_ids: dict[str, str]
    external_needs: dict[str, set[str]]
    diagnostics: list[dict]
    selected: int


def _constraints(graph, plan):
    """原编译器会把绑定投影成种类。先证明本次投影无歧义。"""
    reasons = set()
    nodes = graph["nodes"]
    produced = [n["output"][0] for n in nodes]
    known = {r["artifact"][0] for r in plan["resources"]}
    if len(produced) != len(set(produced)) or set(produced) & known:
        reasons.add("ambiguous_output_kind")
    for node in nodes:
        inputs = node["inputs"]
        waits = node.get("awaits", [])
        for bindings in (inputs, waits):
            if len({b[0] for b in bindings}) != len(bindings):
                reasons.add("duplicate_binding")
        for binding in [node["output"], *inputs, *waits]:
            if binding[1:] != [plan["scope"], "v1"]:
                reasons.add("out_of_scope_or_version")
    if not set(plan["goals"]) <= set(produced):
        reasons.add("missing_goal")
    # 仅允许交付物及其祖先，避免给无关任务分配预算。
    needed = {n["id"] for n in nodes if n["output"][0] in plan["goals"]}
    while True:
        parents = {a for a, b in graph["edges"] if b in needed}
        if parents <= needed:
            break
        needed |= parents
    if any(n["id"] not in needed for n in nodes):
        reasons.add("unused_task")
    return reasons


def choose(plan):
    resources = plan["resources"]
    viable, indexes, diagnostics = [], [], []
    for index, proposed in enumerate(plan["candidates"], 1):
        before = typed.check(proposed, resources, SIGNATURES)
        fixed = typed.repair(proposed, resources, SIGNATURES)
        remaining = set(typed.check(fixed, resources, SIGNATURES)) | _constraints(fixed, plan)
        diagnostics.append(
            {
                "candidate": index,
                "before": before,
                "after": sorted(remaining),
                "edges_before": proposed["edges"],
                "edges_after": fixed["edges"],
                "awaits": {n["id"]: n["awaits"] for n in fixed["nodes"] if n.get("awaits")},
            }
        )
        if not remaining:
            viable.append(fixed)
            indexes.append(index)
    if not viable:
        errors = sorted({code for item in diagnostics for code in item["after"]})
        raise PlanError("没有通过修复和校验的候选图，原因包括 " + ", ".join(errors))
    # 原始 select 在没有合法候选时也会返回下标。此处已先构造非空合法集合。
    pick = typed.select(viable, resources, SIGNATURES)
    for index, candidate in zip(indexes, viable, strict=True):
        diagnostics[index - 1]["agreement_with_selected"] = typed.metrics(candidate, viable[pick])
    return viable[pick], indexes[pick], diagnostics


def compile_plan(plan: dict, budget: Budget) -> Compiled:
    fixed, selected, diagnostics = choose(plan)
    tasks = [
        PlanTask(n["id"], n["task"], tuple(w[0] for w in n.get("awaits", [])))
        for n in fixed["nodes"]
    ]
    edges = [PlanEdge(a, b) for a, b in fixed["edges"]]
    states = {
        r["artifact"][0]: "awaitable" if r["state"] == "waiting" else "available"
        for r in plan["resources"]
    }
    counts = {r["artifact"][0]: r.get("count", 1) for r in plan["resources"]}
    candidate = GraphCompiler().compile(
        PlannerResponse(Plan(tasks, edges)),
        intent="离线教学计划",
        scope=Scope(plan["scope"], "offline"),
        resource_states=states,
        resource_counts=counts,
    )
    # 原版调度器从 planning_context 读取数量，编译器的修订版从 resource_counts 传回。
    candidate.planning_context = PlanningContext([Resource(k, n) for k, n in counts.items()])
    if candidate.coverage.status != "complete" or len(candidate.edges) != len(edges):
        raise PlanError("编译后存在未覆盖的任务或依赖边。")
    check = GraphValidator().validate(candidate, budget)
    if check.status != "accepted":
        codes = sorted({v.code for v in check.violations})
        raise PlanError("正式任务图未通过校验，原因包括 " + ", ".join(codes))
    local_ids, external_needs = {}, {}
    for task, node in zip(candidate.tasks, fixed["nodes"], strict=True):
        local_ids[task.task_id] = node["id"]
        external_needs[task.task_id] = {binding[0] for binding in node["inputs"]} & states.keys()
    return Compiled(candidate, local_ids, external_needs, diagnostics, selected)


def replay(compiled: Compiled, budget: Budget, arrive: tuple[str, ...]) -> dict:
    """依次假设每批就绪任务成功。停滞后可注入一次资源到达事件。"""
    graph, names = compiled.candidate, compiled.local_ids
    waiting = {k for k, state in graph.resource_states.items() if state == "awaitable"}
    bound = set().union(*compiled.external_needs.values())
    if not set(arrive) <= (waiting & bound) or len(arrive) != len(set(arrive)):
        raise PlanError("到达事件只能指定已绑定且仍在等待的资源，每种资源限一次。")
    current = graph.external_input_kinds - waiting
    statuses = {}
    ready_artifacts = {}
    scheduler = Scheduler()
    initial_upper = scheduler.remaining_upper(graph, statuses) + 1
    events = []
    used = 1
    while len(statuses) < len(graph.tasks):
        remaining = scheduler.remaining_upper(graph, statuses)
        reserved = RuntimeBudgetState(
            used,
            used * 2,
            used * scheduler.budget_gate.token_upper_per_logical_call,
        )
        if not scheduler.budget_gate.allows(budget, reserved, remaining):
            raise PlanError("剩余任务超过可用调用预算。")
        tasks = scheduler.ready_set(
            graph, statuses, ready_artifacts, {k: {"current": True} for k in current}
        )
        # 原调度器只检查每项能力的必需种类。候选显式声明的可选资源也须到齐。
        tasks = [t for t in tasks if compiled.external_needs[t.task_id] <= current]
        if not tasks:
            if arrive:
                events.append({"arrive": list(arrive)})
                current.update(arrive)
                arrive = ()
                continue
            break
        events.append({"ready": [names[t.task_id] for t in tasks], "remaining_upper": remaining})
        for task in tasks:
            statuses[task.task_id] = TaskStatus.SUCCEEDED
            used += capability_model_call_upper(
                CAPABILITY_BY_TASK[task.task_type], graph.resource_counts
            )
            for edge in graph.edges:
                if edge.from_task_id == task.task_id:
                    ready_artifacts[edge.edge_id] = {
                        "current": True,
                        "allowed_uses": [ArtifactUse.DOWNSTREAM_REASONING.value],
                    }
    pending = [t.task_id for t in graph.tasks if t.task_id not in statuses]
    return {
        "events": events,
        "status": "waiting" if pending else "complete",
        "pending": [names[k] for k in pending],
        "blocked_by": {
            names[k]: sorted(compiled.external_needs[k] - current)
            for k in pending
            if compiled.external_needs[k] - current
        },
        "structural_parallelism": scheduler.structural_parallelism(graph),
        "logical_upper": initial_upper,
        "physical_upper": initial_upper * 2,
        "token_upper": initial_upper * scheduler.budget_gate.token_upper_per_logical_call,
    }
