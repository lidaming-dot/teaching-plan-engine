"""用独立事件树、反例和固定种子的仿真对照两代风险算法。"""

from itertools import product
from pathlib import Path
import random
import unittest

from teaching_plan import analyze, load_plan
from teaching_plan.risk import (
    DEFAULT_ACTIONS,
    RiskGraph,
    VerificationAction,
    forward,
    influence,
    noisy_estimate,
    risk,
    shrink_estimate,
    simulate,
)
from teaching_plan.risk_v2 import ExactRisk, allocate, enumerate_optimum


def diamond():
    return RiskGraph(
        nodes=["root", "left", "right", "out"],
        edges=[("root", "left"), ("root", "right"), ("left", "out"), ("right", "out")],
        error={"root": 0.2, "left": 0.0, "right": 0.0, "out": 0.0},
        weight={"out": 1.0},
        default_propagation=1.0,
    )


def brute_events(graph, levels):
    """小图专用。枚举每个节点的独立事件，保留完整历史，不做前沿消元。"""
    wrong, held, cost = 0.0, 0.0, 0.0
    scale = sum(graph.weight.values())

    def extend(history, probability):
        nonlocal wrong, held, cost
        if len(history) == len(graph.order):
            for node, weight in graph.weight.items():
                if history[node] == "bad":
                    wrong += probability * weight / scale
                if history[node] == "held":
                    held += probability * weight / scale
            return
        node = graph.order[len(history)]
        action = DEFAULT_ACTIONS[levels[node]]
        parents = graph.preds[node]

        def finish(state, mass):
            if mass > 0:
                extend({**history, node: state}, probability * mass)

        if any(history[a] == "held" for a in parents):
            finish("held", 1)
            return
        cost += probability * action.cost
        bad_parents = [a for a in parents if history[a] == "bad"]
        for signals in product((False, True), repeat=len(bad_parents)):
            chance = 1.0
            for signal, parent in zip(signals, bad_parents, strict=True):
                chance *= graph.pi(parent, node) if signal else 1 - graph.pi(parent, node)
            detect = action.detection
            if any(signals):
                finish("held", chance * detect)
                finish("bad", chance * (1 - detect))
                continue
            defect = graph.error[node]
            finish("ok", chance * (1 - defect))
            finish("bad", chance * defect * (1 - detect))
            retry = chance * defect * detect
            cost += probability * retry * (action.cost + graph.exec_cost.get(node, 0))
            finish("ok", retry * (1 - defect))
            finish("bad", retry * defect * (1 - detect))
            finish("held", retry * defect * detect)

    extend({}, 1.0)
    return wrong, held, cost


class ThreeStateModel(unittest.TestCase):
    def test_shared_ancestor_changes_the_answer(self):
        graph = diamond()
        actions = (VerificationAction("pass", 0.0, 0.0),)
        exact = ExactRisk(graph, actions=actions).evaluate({})
        approximate = risk(forward(graph, {}, actions), graph)
        self.assertAlmostEqual(exact.wrong, 0.2)
        self.assertAlmostEqual(approximate, 0.36)
        self.assertEqual(exact.held, 0.0)

    def test_single_node_retry_accounting(self):
        graph = RiskGraph(["x"], [], {"x": 0.2}, {"x": 1}, exec_cost={"x": 3})
        actions = (VerificationAction("half", 0.5, 2),)
        metrics = ExactRisk(graph, actions=actions).evaluate({})
        self.assertAlmostEqual(metrics.wrong, 0.11)
        self.assertAlmostEqual(metrics.held, 0.01)
        self.assertAlmostEqual(metrics.correct, 0.88)
        self.assertAlmostEqual(metrics.cost, 2.5)
        self.assertAlmostEqual(metrics.loss, 0.115)

    def test_blocked_descendants_do_not_consume_checks(self):
        graph = RiskGraph(["a", "b"], [("a", "b")], {"a": 1, "b": 1}, {"b": 1})
        actions = (VerificationAction("detect_all", 1.0, 1),)
        result = ExactRisk(graph, actions=actions).evaluate({})
        self.assertEqual((result.held, result.wrong, result.cost), (1.0, 0.0, 2.0))

    def test_frontier_matches_full_event_tree_for_all_assignments(self):
        graph = diamond()
        graph.error.update(left=0.33, right=0.24, out=0.11)
        graph.propagation.update({("root", "left"): 0.2, ("right", "out"): 0.6})
        graph.weight.update(root=0.4, left=0.6, out=3)
        graph.exec_cost.update(left=1.5, out=2)
        model = ExactRisk(graph)
        self.assertEqual(model.width, 2)
        for assignment in product(range(3), repeat=4):
            levels = dict(zip(graph.nodes, assignment, strict=True))
            expected = brute_events(graph, levels)
            actual = model.evaluate(levels)
            self.assertAlmostEqual(actual.correct + actual.wrong + actual.held, 1.0)
            for x, y in zip(expected, (actual.wrong, actual.held, actual.cost), strict=True):
                self.assertAlmostEqual(x, y, places=12)

    def test_ordering_and_invalid_models(self):
        with self.assertRaises(ValueError):
            RiskGraph(["a", "b"], [("a", "b"), ("b", "a")], {}, {})
        with self.assertRaisesRegex(ValueError, "frontier"):
            ExactRisk(diamond(), max_frontier=1)
        with self.assertRaises(ValueError):
            ExactRisk(diamond(), hold_penalty=-1)
        with self.assertRaises(ValueError):
            ExactRisk(diamond(), error={"root": 1.2})
        with self.assertRaises(ValueError):
            ExactRisk(diamond(), actions=[VerificationAction("invalid", -0.1, 0)])
        no_delivery = diamond()
        no_delivery.weight.clear()
        with self.assertRaises(ValueError):
            ExactRisk(no_delivery)

    def test_simulation_cross_check(self):
        graph = diamond()
        graph.error.update(left=0.2, right=0.12, out=0.2)
        graph.default_propagation = 0.8
        levels = dict(root=1, left=0, right=2, out=1)
        predicted = ExactRisk(graph).evaluate(levels)
        observed = simulate(graph, levels, graph.error, trials=30_000, rng=random.Random(42))
        self.assertAlmostEqual(predicted.held, observed.held_for_review, delta=0.015)
        self.assertAlmostEqual(predicted.wrong, observed.wrong_delivery, delta=0.015)
        self.assertAlmostEqual(predicted.cost, observed.verification_cost, delta=0.04)


class Allocation(unittest.TestCase):
    def test_greedy_can_miss_the_optimum(self):
        plan = load_plan(Path(__file__).resolve().parents[1] / "examples" / "workshop.json")
        report = analyze(plan, budget=7, compare=True)["risk_if_inputs_arrive"]
        self.assertAlmostEqual(report["greedy"]["metrics"]["loss"], 0.08676685785457171)
        self.assertEqual(report["greedy"]["planned_cost"], 6)
        optimum = report["comparison"]["optimum"]
        self.assertEqual(optimum["planned_cost"], 7)
        self.assertAlmostEqual(optimum["metrics"]["loss"], 0.08315899571996613)
        self.assertAlmostEqual(report["comparison"]["greedy_loss_gap"], 0.00360786213460558)
        self.assertGreater(optimum["metrics"]["cost"], optimum["planned_cost"])

    def test_budget_loss_descent_and_correctness_floor(self):
        graph = diamond()
        model = ExactRisk(graph)
        for budget in range(13):
            optimum = enumerate_optimum(model, budget)
            for mode in ("risk", "random"):
                with self.subTest(budget=budget, mode=mode):
                    result = allocate(model, budget, mode=mode)
                    self.assertLessEqual(result.planned_cost, budget)
                    self.assertGreaterEqual(
                        result.metrics.correct, model.evaluate({}).correct - 1e-12
                    )
                    self.assertGreaterEqual(result.metrics.loss, optimum.metrics.loss - 1e-12)
                    self.assertTrue(
                        all(a > b for a, b in zip(result.loss_history, result.loss_history[1:]))
                    )
        priced = ExactRisk(graph, actions=(VerificationAction("fixed", 0.5, 1),))
        for allocator in (allocate, enumerate_optimum):
            with self.assertRaises(ValueError):
                allocator(priced, 3)

    def test_sensitivity_in_chain(self):
        graph = RiskGraph(["a", "b"], [("a", "b")], {"a": 0.1, "b": 0.2}, {"b": 1})
        values = influence(graph, {})
        self.assertAlmostEqual(values["b"], 1)
        self.assertAlmostEqual(values["a"], 0.7 * 0.7 * (1 - 0.2 - 0.2**2 * 0.3))

    def test_shrinkage_uses_group_and_returns_unmodified_data_for_zero_noise(self):
        estimates = {"a": 0.1, "b": 0.2, "c": 0.4, "other": 0.9}
        groups = {"a": "same", "b": "same", "c": "same", "other": "small"}
        self.assertEqual(shrink_estimate(estimates, groups, 0), estimates)
        self.assertEqual(noisy_estimate(estimates, 0, random.Random(42)), estimates)
        output = shrink_estimate(estimates, groups, 2)
        for item in "abc":
            self.assertAlmostEqual(output[item], 0.2)
        self.assertAlmostEqual(output["other"], (0.1 * 0.2 * 0.4 * 0.9) ** 0.25)
