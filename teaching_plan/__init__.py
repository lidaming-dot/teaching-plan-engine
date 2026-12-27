"""离线教学计划的候选修复、编译、就绪重放与复核分配。"""

from .analysis import assess
from .ids import replay_ids
from .planning import compile_plan, replay
from .schema import PlanError, load_plan, number, validate

__all__ = ["analyze", "load_plan", "PlanError"]


def analyze(
    plan: dict,
    *,
    budget: float = 3,
    arrive: tuple[str, ...] = (),
    compare: bool = False,
    trials: int = 0,
) -> dict:
    """检查并重放一份计划。预算单位由原算法默认的三种复核动作定义。"""
    limits = validate(plan)
    number(budget, "复核预算", 18)
    if type(trials) is not int or not 0 <= trials <= 100_000:
        raise PlanError("模拟次数需为 0 到 100000 之间的整数。")
    if not isinstance(arrive, (tuple, list)) or not all(isinstance(a, str) for a in arrive):
        raise PlanError("到达事件须为资源种类列表。")
    if type(compare) is not bool:
        raise PlanError("比较开关须为布尔值。")
    with replay_ids():
        compiled = compile_plan(plan, limits)
    graph, names = compiled.candidate, compiled.local_ids
    schedule = replay(compiled, limits, tuple(arrive))
    return {
        "selected": compiled.selected,
        "candidates": compiled.diagnostics,
        "tasks": [
            {
                "id": names[t.task_id],
                "formal_id": t.task_id,
                "task": t.task_type,
                "role": t.assigned_role.value,
                "phase": t.task_phase.value,
                "output": t.required_output_kind,
                "awaits": t.awaits,
            }
            for t in graph.tasks
        ],
        "edges": [
            {"from": names[e.from_task_id], "to": names[e.to_task_id], "kind": e.artifact_kind}
            for e in graph.edges
        ],
        "schedule": schedule,
        "risk_if_inputs_arrive": assess(compiled, plan["risk"], budget, compare, trials),
    }
