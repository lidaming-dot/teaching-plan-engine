"""Exact three-state research model; historical risk.py remains reproducible.

States 0, 1, 2 denote correct, wrong and unavailable. Frontier elimination
retains shared-ancestor correlations. Exponential frontier width is explicit.
"""

from dataclasses import dataclass
from itertools import product
from collections import defaultdict
from .risk import DEFAULT_ACTIONS


@dataclass(frozen=True)
class Metrics:
    correct: float
    wrong: float
    held: float
    cost: float
    loss: float


@dataclass
class Result:
    allocation: dict
    metrics: Metrics
    planned_cost: float
    loss_history: list


class ExactRisk:
    def __init__(
        self, graph, *, actions=DEFAULT_ACTIONS, error=None, hold_penalty=0.5, max_frontier=12
    ):
        self.graph, self.actions = graph, actions
        self.error = dict(graph.error if error is None else error)
        self.hold_penalty = hold_penalty
        if hold_penalty < 0 or any(not 0 <= p <= 1 for p in self.error.values()):
            raise ValueError("Invalid probability or penalty")
        if sum(graph.weight.values()) <= 0:
            raise ValueError("Positive total delivery weight required")
        if any(not 0 <= a.detection <= 1 or a.cost < 0 for a in actions):
            raise ValueError("Invalid action")
        self.steps = []
        frontier = []
        remaining = set(graph.nodes)
        self.width = 0
        for node in graph.order:
            remaining.remove(node)
            after = [u for u in frontier + [node] if any(v in remaining for v in graph.succs[u])]
            self.width = max(self.width, len(frontier), len(after))
            if self.width > max_frontier:
                raise ValueError("Exact inference frontier exceeds configured limit")
            self.steps.append(
                (
                    node,
                    [frontier.index(u) for u in graph.preds[node]],
                    [graph.pi(u, node) for u in graph.preds[node]],
                    [(frontier + [node]).index(u) for u in after],
                )
            )
            frontier = after
        self.cache = {}

    def evaluate(self, allocation):
        key = tuple(allocation.get(n, 0) for n in self.graph.order)
        if key in self.cache:
            return self.cache[key]
        distribution = {(): 1.0}
        correct = wrong = held = cost = 0.0
        for level, (node, parents, propagation, keep) in zip(key, self.steps):
            action = self.actions[level]
            e, d = self.error[node], action.detection
            nxt = defaultdict(float)
            for state, mass in distribution.items():
                if any(state[j] == 2 for j in parents):
                    probs = (0.0, 0.0, 1.0)
                else:
                    survival = 1.0
                    for j, p in zip(parents, propagation):
                        if state[j] == 1:
                            survival *= 1 - p
                    inherited = 1 - survival
                    q = inherited * (1 - d) + survival * e * (1 - d) * (1 + e * d)
                    b = inherited * d + survival * (e * d) ** 2
                    probs = (1 - q - b, q, b)
                    retry = survival * e * d
                    cost += mass * (
                        action.cost * (1 + retry) + self.graph.exec_cost.get(node, 0) * retry
                    )
                w = self.graph.weight.get(node, 0) * mass
                correct += w * probs[0]
                wrong += w * probs[1]
                held += w * probs[2]
                for outcome, prob in enumerate(probs):
                    if prob:
                        extended = state + (outcome,)
                        nxt[tuple(extended[j] for j in keep)] += mass * prob
            distribution = nxt
        scale = sum(self.graph.weight.values())
        result = Metrics(
            correct / scale,
            wrong / scale,
            held / scale,
            cost,
            (wrong + self.hold_penalty * held) / scale,
        )
        self.cache[key] = result
        return result


def allocate(evaluator, budget, *, mode="risk", seed=0):
    """Finite-gain greedy. Predicted correctness floor is the baseline.

    No guarantee on true correctness under misspecified input probabilities.
    mode='random' uses identical feasibility/positive-gain filters.
    """
    import random

    rng = random.Random(seed)
    actions = evaluator.actions
    current = dict.fromkeys(evaluator.graph.nodes, 0)
    spent = sum(actions[0].cost for _ in current)
    if spent > budget:
        raise ValueError("Budget below baseline")
    metric = evaluator.evaluate(current)
    floor = metric.correct
    history = [metric.loss]
    while True:
        options = []
        for node in current:
            for level in range(current[node] + 1, len(actions)):
                extra = actions[level].cost - actions[current[node]].cost
                if extra <= 0 or spent + extra > budget + 1e-10:
                    continue
                proposal = dict(current, **{node: level})
                value = evaluator.evaluate(proposal)
                gain = metric.loss - value.loss
                if gain > 1e-12 and value.correct >= floor - 1e-12:
                    options.append((gain / extra, proposal, value, extra))
        if not options:
            break
        chosen = rng.choice(options) if mode == "random" else max(options, key=lambda x: x[0])
        _, current, metric, extra = chosen
        spent += extra
        history.append(metric.loss)
    return Result(current, metric, spent, history)


def enumerate_optimum(evaluator, budget):
    """Exhaustive feasible optimum for small graphs, with the same floor."""
    baseline = evaluator.evaluate({})
    nodes, actions = evaluator.graph.nodes, evaluator.actions
    best = Result(dict.fromkeys(nodes, 0), baseline, len(nodes) * actions[0].cost, [baseline.loss])
    if best.planned_cost > budget:
        raise ValueError("Budget below baseline")
    for levels in product(range(len(actions)), repeat=len(nodes)):
        cost = sum(actions[k].cost for k in levels)
        if cost > budget + 1e-10:
            continue
        allocation = dict(zip(nodes, levels))
        value = evaluator.evaluate(allocation)
        if value.correct >= baseline.correct - 1e-12 and value.loss < best.metrics.loss - 1e-12:
            best = Result(allocation, value, cost, [value.loss])
    return best
