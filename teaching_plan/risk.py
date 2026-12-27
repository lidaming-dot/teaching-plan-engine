"""传播风险感知的验收资源分配（Propagation-Risk-aware Verification Allocation，PRVA）。

任务图上的一个节点产出有缺陷时，缺陷只有两种去向：被该节点的验收拦截，或被接纳后作为
输入进入下游。PRVA 把「在哪些节点上投入多强的验收」视为预算约束下的决策问题：

- 每个节点 v 有固有缺陷率 ε_v（由先验或运行信号估计）；
- 上游被接纳的缺陷以传播系数 π_uv 使下游产出带缺陷（噪声或模型）；
- 节点可选验收动作 a ∈ A，检出率 δ(a)、单次成本 c(a)；检出固有缺陷时重试一次，
  检出继承缺陷时拦截并交教师复核（重试无法修复上游带来的错误）；
- 交付节点有权重 w_v，风险 R = Σ_v w_v·q_v，q_v 为节点被接纳却带缺陷的概率。

分配算法按「影响度 × 局部缺陷降幅 / 增量成本」贪心升级验收动作。影响度 I_v = ∂R/∂q_v
由逆拓扑序动态规划一次求出，刻画 v 的缺陷沿依赖传到所有交付物的总敏感度。
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

__all__ = [
    "VerificationAction",
    "DEFAULT_ACTIONS",
    "RiskGraph",
    "NodeState",
    "AllocationResult",
    "SimulationSummary",
    "forward",
    "risk",
    "total_cost",
    "planned_cost",
    "influence",
    "allocate_prva",
    "allocate_random",
    "uniform_allocation",
    "simulate",
    "noisy_estimate",
    "shrink_estimate",
]

# ---------------------------------------------------------------- 模型


@dataclass(frozen=True)
class VerificationAction:
    name: str
    detection: float
    cost: float


#: 默认动作集：规则硬门（零模型调用）、独立模型复核、多角色复议/重复执行交叉核对。
DEFAULT_ACTIONS: tuple[VerificationAction, ...] = (
    VerificationAction("rule_gate", 0.30, 0.0),
    VerificationAction("model_check", 0.70, 1.0),
    VerificationAction("debate_review", 0.85, 3.0),
)


@dataclass
class RiskGraph:
    """带风险参数的任务图。``nodes`` 须为拓扑序或可被拓扑排序。"""

    nodes: list[str]
    edges: list[tuple[str, str]]
    error: dict[str, float]
    weight: dict[str, float]
    propagation: dict[tuple[str, str], float] = field(default_factory=dict)
    exec_cost: dict[str, float] = field(default_factory=dict)
    default_propagation: float = 0.7

    def __post_init__(self) -> None:
        self.preds: dict[str, list[str]] = defaultdict(list)
        self.succs: dict[str, list[str]] = defaultdict(list)
        for u, v in self.edges:
            self.preds[v].append(u)
            self.succs[u].append(v)
        self.order = self._topological()

    def pi(self, u: str, v: str) -> float:
        return self.propagation.get((u, v), self.default_propagation)

    def _topological(self) -> list[str]:
        indegree = {node: len(self.preds[node]) for node in self.nodes}
        ready = [node for node in self.nodes if indegree[node] == 0]
        order: list[str] = []
        while ready:
            node = ready.pop(0)
            order.append(node)
            for child in self.succs[node]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
        if len(order) != len(self.nodes):
            raise ValueError("风险图必须是有向无环图")
        return order


Allocation = dict[str, int]


@dataclass(frozen=True)
class NodeState:
    inherited: float  # c_in：至少一个被接纳的上游缺陷传入的概率
    accepted_defect: float  # q_v
    blocked: float  # b_v：被拦截、转人工复核的概率
    expected_cost: float  # 验收与重试的期望成本


def _node_terms(c_in: float, eps: float, delta: float) -> tuple[float, float, float]:
    """单节点闭式：返回 (q, b, 重试概率)。

    继承缺陷：检出则拦截，漏检则接纳；固有缺陷：检出后重试一次，二次检出则拦截。
    """

    clean = 1.0 - c_in
    q = c_in * (1 - delta) + clean * (eps * (1 - delta) + eps * delta * eps * (1 - delta))
    b = c_in * delta + clean * (eps * delta) ** 2
    retry = clean * eps * delta
    return q, b, retry


def forward(
    graph: RiskGraph,
    allocation: Mapping[str, int],
    actions: Sequence[VerificationAction] = DEFAULT_ACTIONS,
    error: Mapping[str, float] | None = None,
) -> dict[str, NodeState]:
    """按拓扑序计算每个节点的接纳缺陷率、拦截率与期望成本（上游独立近似）。"""

    eps_of = error or graph.error
    states: dict[str, NodeState] = {}
    for node in graph.order:
        survive = 1.0
        for u in graph.preds[node]:
            survive *= 1.0 - graph.pi(u, node) * states[u].accepted_defect
        c_in = 1.0 - survive
        action = actions[allocation.get(node, 0)]
        q, b, retry = _node_terms(c_in, eps_of[node], action.detection)
        cost = action.cost * (1 + retry) + graph.exec_cost.get(node, 0.0) * retry
        states[node] = NodeState(c_in, q, b, cost)
    return states


def risk(states: Mapping[str, NodeState], graph: RiskGraph) -> float:
    return sum(
        graph.weight.get(node, 0.0) * state.accepted_defect for node, state in states.items()
    )


def total_cost(states: Mapping[str, NodeState]) -> float:
    return sum(state.expected_cost for state in states.values())


def influence(
    graph: RiskGraph,
    allocation: Mapping[str, int],
    actions: Sequence[VerificationAction] = DEFAULT_ACTIONS,
    error: Mapping[str, float] | None = None,
    states: Mapping[str, NodeState] | None = None,
) -> dict[str, float]:
    """影响度 I_v = ∂R/∂q_v，逆拓扑序动态规划：

    I_v = w_v + Σ_{s∈Succ(v)} I_s · ∂q_s/∂c_s · ∂c_s/∂q_v，
    ∂q_s/∂c_s = (1-δ_s)(1-ε_s-ε_s²δ_s)，∂c_s/∂q_v = π_vs · Π_{u∈Pred(s), u≠v}(1-π_us q_u)。
    """

    eps_of = error or graph.error
    states = states or forward(graph, allocation, actions, eps_of)
    result: dict[str, float] = {}
    for node in reversed(graph.order):
        value = graph.weight.get(node, 0.0)
        for child in graph.succs[node]:
            delta = actions[allocation.get(child, 0)].detection
            eps = eps_of[child]
            dq_dc = (1 - delta) * (1 - eps - eps * eps * delta)
            others = 1.0
            for u in graph.preds[child]:
                if u != node:
                    others *= 1.0 - graph.pi(u, child) * states[u].accepted_defect
            value += result[child] * dq_dc * graph.pi(node, child) * others
        result[node] = value
    return result


# ---------------------------------------------------------------- 分配策略


@dataclass
class AllocationResult:
    allocation: Allocation
    predicted_risk: float
    predicted_cost: float
    baseline_cost: float
    steps: int


def _upgrade_options(level: int, actions: Sequence[VerificationAction]) -> range:
    return range(level + 1, len(actions))


def planned_cost(
    allocation: Mapping[str, int], actions: Sequence[VerificationAction] = DEFAULT_ACTIONS
) -> float:
    """计划验收成本 Σ_v c(a_v)：每个节点按所选动作验收一次的成本，与缺陷率估计无关。"""

    return sum(actions[level].cost for level in allocation.values())


def allocate_prva(
    graph: RiskGraph,
    budget: float,
    actions: Sequence[VerificationAction] = DEFAULT_ACTIONS,
    error: Mapping[str, float] | None = None,
    *,
    score: str = "influence",
) -> AllocationResult:
    """贪心升级验收动作，直到计划验收成本的增量用尽 ``budget``。

    预算约束取计划验收成本 Σ_v c(a_v)（不含重试），使不同策略在相同预算下可比、且约束本身
    不依赖缺陷率估计；重试带来的额外成本在评价时如实计入实际成本。

    ``score``：
      - ``influence``（PRVA）：增益 = I_v·Δq_v，同时考虑缺陷率估计与依赖结构；
      - ``local``：增益 = Δq_v，只看节点自身缺陷率，忽略结构与交付权重；
      - ``structure``：增益 = I_v^struct·Δq_v^struct，缺陷率取统一均值，只看结构。
    """

    eps_of = dict(error or graph.error)
    if score == "structure":
        mean = sum(eps_of.values()) / max(1, len(eps_of))
        eps_of = dict.fromkeys(eps_of, mean)
    allocation: Allocation = dict.fromkeys(graph.nodes, 0)
    states = forward(graph, allocation, actions, eps_of)
    baseline = total_cost(forward(graph, allocation, actions, error or graph.error))
    spent = 0.0
    steps = 0
    while True:
        infl = influence(graph, allocation, actions, eps_of, states) if score != "local" else None
        best: tuple[float, str, int, float] | None = None
        for node in graph.nodes:
            state = states[node]
            current = actions[allocation[node]]
            q_now, _, _ = _node_terms(state.inherited, eps_of[node], current.detection)
            for level in _upgrade_options(allocation[node], actions):
                option = actions[level]
                extra = option.cost - current.cost
                if extra <= 1e-12 or spent + extra > budget + 1e-9:
                    continue
                q_new, _, _ = _node_terms(state.inherited, eps_of[node], option.detection)
                drop = q_now - q_new
                gain = drop if score == "local" else infl[node] * drop  # type: ignore[index]
                ratio = gain / extra
                if gain > 1e-15 and (best is None or ratio > best[0] + 1e-15):
                    best = (ratio, node, level, extra)
        if best is None:
            break
        _, node, level, extra = best
        allocation[node] = level
        spent += extra
        steps += 1
        states = forward(graph, allocation, actions, eps_of)
    true_states = forward(graph, allocation, actions, error=graph.error)
    return AllocationResult(
        allocation, risk(true_states, graph), total_cost(true_states), baseline, steps
    )


def allocate_random(
    graph: RiskGraph,
    budget: float,
    rng: random.Random,
    actions: Sequence[VerificationAction] = DEFAULT_ACTIONS,
) -> AllocationResult:
    """随机均匀升级：每次随机选一个节点提升一级，直到计划验收成本的增量用尽预算。"""

    allocation: Allocation = dict.fromkeys(graph.nodes, 0)
    baseline = total_cost(forward(graph, allocation, actions))
    spent = 0.0
    steps = 0
    candidates = list(graph.nodes)
    while candidates:
        node = rng.choice(candidates)
        level = allocation[node] + 1
        if level >= len(actions):
            candidates.remove(node)
            continue
        extra = actions[level].cost - actions[allocation[node]].cost
        if spent + extra > budget + 1e-9:
            candidates.remove(node)
            continue
        allocation[node] = level
        spent += extra
        steps += 1
    states = forward(graph, allocation, actions)
    return AllocationResult(allocation, risk(states, graph), total_cost(states), baseline, steps)


def uniform_allocation(graph: RiskGraph, level: int) -> Allocation:
    return dict.fromkeys(graph.nodes, level)


# ---------------------------------------------------------------- 蒙特卡洛仿真


@dataclass(frozen=True)
class SimulationSummary:
    wrong_delivery: float  # 加权：交付但带缺陷的比例
    held_for_review: float  # 加权：被拦截转人工复核（含因上游未交付而无法执行）的比例
    correct_delivery: float
    verification_cost: float  # 每次运行的平均验收与重试成本
    trials: int


def simulate(
    graph: RiskGraph,
    allocation: Mapping[str, int],
    true_error: Mapping[str, float],
    *,
    trials: int,
    rng: random.Random,
    actions: Sequence[VerificationAction] = DEFAULT_ACTIONS,
) -> SimulationSummary:
    """精确模拟缺陷的产生、传播、检出、重试与拦截；上游未交付时下游不执行。"""

    total_weight = sum(graph.weight.get(node, 0.0) for node in graph.nodes) or 1.0
    wrong = held = correct = cost = 0.0
    for _ in range(trials):
        delivered: dict[str, bool] = {}
        defective: dict[str, bool] = {}
        for node in graph.order:
            preds = graph.preds[node]
            if any(not delivered[u] for u in preds):
                delivered[node], defective[node] = False, False
                continue
            inherited = any(defective[u] and rng.random() < graph.pi(u, node) for u in preds)
            action = actions[allocation.get(node, 0)]
            eps = true_error[node]
            cost += action.cost
            if inherited:
                if rng.random() < action.detection:
                    delivered[node], defective[node] = False, False
                else:
                    delivered[node], defective[node] = True, True
                continue
            bad = rng.random() < eps
            if bad and rng.random() < action.detection:
                cost += action.cost + graph.exec_cost.get(node, 0.0)
                bad = rng.random() < eps
                if bad and rng.random() < action.detection:
                    delivered[node], defective[node] = False, False
                    continue
            delivered[node], defective[node] = True, bad
        for node in graph.nodes:
            w = graph.weight.get(node, 0.0)
            if not w:
                continue
            if not delivered[node]:
                held += w
            elif defective[node]:
                wrong += w
            else:
                correct += w
    scale = trials * total_weight
    return SimulationSummary(wrong / scale, held / scale, correct / scale, cost / trials, trials)


def noisy_estimate(
    true_error: Mapping[str, float], sigma: float, rng: random.Random
) -> dict[str, float]:
    """对数正态乘性噪声下的缺陷率估计，用于检验 PRVA 对风险估计误差的稳健性。"""

    if sigma <= 0:
        return dict(true_error)
    return {
        node: min(0.95, max(1e-4, value * math.exp(rng.gauss(0.0, sigma))))
        for node, value in true_error.items()
    }


def shrink_estimate(
    estimate: Mapping[str, float],
    groups: Mapping[str, str],
    noise_sigma: float,
    *,
    min_group: int = 3,
) -> dict[str, float]:
    """缺陷率估计的经验贝叶斯收缩（对数尺度）。

    设 log ε̂_v = log ε_v + σz，同类节点的真实 log ε_v ~ N(μ_g, τ_g²)，则 log ε_v 的后验均值为
    μ_g + λ_g (log ε̂_v − μ_g)，λ_g = τ_g² / (τ_g² + σ²)。μ_g 与 τ_g² 由同类节点的估计值按矩估计：
    μ̂_g 取对数均值，τ̂_g² = max(0, s_g² − σ²)。同类节点少于 ``min_group`` 个时并入全部节点一起估计。

    ``noise_sigma`` 是估计器自身的噪声水平（例如由历史观测次数按二项方差换算），不是真实误差；
    σ = 0 时原样返回。收缩只用估计值本身，不需要真实缺陷率。
    """

    if noise_sigma <= 0 or not estimate:
        return dict(estimate)
    logs = {node: math.log(max(1e-4, value)) for node, value in estimate.items()}
    members: dict[str, list[str]] = defaultdict(list)
    for node in logs:
        members[groups.get(node, node)].append(node)

    def moments(nodes: Sequence[str]) -> tuple[float, float]:
        values = [logs[n] for n in nodes]
        mean = sum(values) / len(values)
        spread = sum((x - mean) ** 2 for x in values) / max(1, len(values) - 1)
        return mean, max(0.0, spread - noise_sigma**2)

    pooled = moments(list(logs))
    result: dict[str, float] = {}
    for nodes in members.values():
        mean, tau2 = moments(nodes) if len(nodes) >= min_group else pooled
        weight = tau2 / (tau2 + noise_sigma**2)
        for node in nodes:
            result[node] = min(0.95, max(1e-4, math.exp(mean + weight * (logs[node] - mean))))
    return result
