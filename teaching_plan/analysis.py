"""将编译后的计划投影为风险图，并用同一个三态模型比较不同策略。"""

from dataclasses import asdict
import random

from .planning import Compiled
from .risk import DEFAULT_ACTIONS, RiskGraph, allocate_prva, forward, planned_cost, risk, simulate
from .risk_v2 import ExactRisk, allocate, enumerate_optimum
from .schema import PlanError


def risk_graph(compiled: Compiled, params: dict) -> RiskGraph:
    graph, names = compiled.candidate, compiled.local_ids
    nodes = {names[t.task_id]: t.required_output_kind for t in graph.tasks}
    if not set(nodes.values()) <= params["nodes"].keys():
        raise PlanError("入选图的每种输出都需有对应的风险参数。")
    by_id = {name: params["nodes"][kind] for name, kind in nodes.items()}
    return RiskGraph(
        nodes=list(nodes),
        edges=[(names[e.from_task_id], names[e.to_task_id]) for e in graph.edges],
        error={k: v["error"] for k, v in by_id.items()},
        weight={k: v["weight"] for k, v in by_id.items()},
        exec_cost={k: v.get("retry_cost", 0) for k, v in by_id.items()},
        default_propagation=params["propagation"],
    )


def _describe(evaluator: ExactRisk, allocation: dict) -> dict:
    levels = {n: allocation.get(n, 0) for n in evaluator.graph.nodes}
    return {
        "actions": {n: DEFAULT_ACTIONS[k].name for n, k in levels.items()},
        "planned_cost": planned_cost(levels),
        "metrics": asdict(evaluator.evaluate(levels)),
    }


def assess(compiled: Compiled, params: dict, budget: float, compare: bool, trials: int) -> dict:
    graph = risk_graph(compiled, params)
    evaluator = ExactRisk(graph, hold_penalty=params["hold_penalty"], max_frontier=6)
    result = allocate(evaluator, budget)
    report = {
        "budget": budget,
        "frontier_width": evaluator.width,
        "baseline": _describe(evaluator, {}),
        "greedy": _describe(evaluator, result.allocation),
        "loss_history": result.loss_history,
    }
    if compare:
        if len(graph.nodes) > 6:
            raise PlanError("穷举比较仅适用于六个节点以内。")
        optimum = enumerate_optimum(evaluator, budget)
        approximate = allocate_prva(graph, budget)
        historical = _describe(evaluator, approximate.allocation)
        states = forward(graph, approximate.allocation)
        historical["independent_wrong_estimate"] = risk(states, graph) / sum(graph.weight.values())
        report["comparison"] = {
            "optimum": _describe(evaluator, optimum.allocation),
            "greedy_loss_gap": max(0.0, result.metrics.loss - optimum.metrics.loss),
            "influence_strategy": historical,
        }
    if trials:
        summary = simulate(
            graph, result.allocation, graph.error, trials=trials, rng=random.Random(42)
        )
        report["simulation"] = {"seed": 42, **asdict(summary)}
    return report
