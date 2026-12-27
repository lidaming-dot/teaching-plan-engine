"""从显式绑定到执行就绪，不依赖模型或任何外部系统。"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest

from teaching_plan import analyze, load_plan, PlanError
from teaching_plan import typed_planning_scoped as typed
from teaching_plan.compiler import GraphCompiler
from teaching_plan.contracts import (
    Budget,
    Plan,
    PlanEdge,
    PlannerResponse,
    PlanTask,
    RuntimeBudgetState,
    Scope,
)
from teaching_plan.enums import AgentRole, InputChannel, TaskStatus
from teaching_plan.graph import GraphValidator
from teaching_plan.planning import SIGNATURES, compile_plan
from teaching_plan.scheduler import Scheduler
from teaching_plan.schema import validate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def workshop():
    return load_plan(EXAMPLES / "workshop.json")


def consensus():
    return load_plan(EXAMPLES / "consensus.json")


class Bindings(unittest.TestCase):
    def test_repair_is_conservative_and_idempotent(self):
        data = workshop()
        raw = data["candidates"][0]
        raw["edges"].extend([["dangling", "grade"], ["quiz", "quiz"]])
        old = deepcopy(raw)
        fixed = typed.repair(raw, data["resources"], SIGNATURES)
        self.assertEqual(raw, old)
        self.assertEqual(fixed, typed.repair(fixed, data["resources"], SIGNATURES))
        self.assertEqual([], typed.check(fixed, data["resources"], SIGNATURES))
        self.assertEqual(len(fixed["edges"]), 7)
        self.assertIn(["grade", "feedback"], fixed["edges"])
        self.assertNotIn(["quiz", "feedback"], fixed["edges"])
        self.assertEqual(fixed["nodes"][1]["awaits"], [["student_submission", "workshop", "v1"]])

    def test_ambiguous_producers_never_repaired_by_guessing(self):
        data = consensus()
        raw = data["candidates"][2]
        raw["nodes"].append({**raw["nodes"][0], "id": "another"})
        raw["edges"] = []
        repaired = typed.repair(raw, data["resources"], SIGNATURES)
        self.assertEqual(repaired["edges"], [])
        self.assertIn("ambiguous_producer", typed.check(repaired, data["resources"], SIGNATURES))

    def test_ambiguous_external_resource(self):
        data = workshop()
        data["resources"].append(
            {"artifact": ["grade_result", "workshop", "v1"], "state": "available"}
        )
        with self.assertRaisesRegex(PlanError, "ambiguous_producer"):
            analyze(data)

    def test_cycle_is_never_introduced(self):
        a, b = ["a", "one", "v1"], ["b", "one", "v1"]
        graph = {
            "nodes": [
                {"id": "x", "task": "X", "inputs": [b], "output": a},
                {"id": "y", "task": "Y", "inputs": [a], "output": b},
            ],
            "edges": [],
        }
        catalog = {"X": {"required": ["b"], "output": "a"}, "Y": {"required": ["a"], "output": "b"}}
        fixed = typed.repair(graph, [], catalog)
        self.assertEqual(len(fixed["edges"]), 1)
        self.assertEqual(typed.check(fixed, [], catalog), ["unsatisfied_input"])
        fixed["edges"] = [["x", "y"], ["y", "x"]]
        self.assertIn("cycle", typed.check(fixed, [], catalog))

    def test_version_failure_cannot_win_by_repetition(self):
        data = workshop()
        bad = data["candidates"][1]
        data["candidates"] = [bad, bad, bad, data["candidates"][0]]
        result = analyze(data)
        self.assertEqual(result["selected"], 4)
        self.assertIn("out_of_scope_or_version", result["candidates"][0]["after"])
        with self.assertRaisesRegex(PlanError, "unsatisfied_input"):
            analyze({**data, "candidates": [bad]})

    def test_consensus_is_independent_of_proposal_labels(self):
        data = consensus()
        result = analyze(data)
        self.assertEqual(result["selected"], 2)
        agreement = [item["agreement_with_selected"] for item in result["candidates"]]
        self.assertEqual([entry["node_f1"] for entry in agreement], [1, 1, 1])
        self.assertEqual([entry["edge_f1"] for entry in agreement], [1, 1, 1])
        self.assertEqual([entry["binding_f1"] for entry in agreement], [10 / 11, 1, 8 / 9])
        equivalent = deepcopy(data["candidates"][1])
        for i, n in enumerate(equivalent["nodes"]):
            n["id"] = f"id{i}"
        equivalent["edges"] = [["id0", "id1"]]
        self.assertTrue(typed.metrics(equivalent, data["candidates"][1])["exact"])

    def test_rejects_unbound_or_extraneous_nodes(self):
        raw = workshop()
        raw["candidates"] = raw["candidates"][:1]
        for error in (
            "duplicate_identity",
            "unknown_task",
            "signature",
            "duplicate_binding",
            "invalid_wait",
            "missing_goal",
            "unused_task",
            "out_of_scope_or_version",
        ):
            with self.subTest(error=error):
                data = deepcopy(raw)
                nodes = data["candidates"][0]["nodes"]
                if error == "duplicate_identity":
                    nodes[1]["id"] = "quiz"
                elif error == "unknown_task":
                    nodes[0]["task"] = "unknown"
                elif error == "signature":
                    nodes[1]["inputs"].pop()
                elif error == "duplicate_binding":
                    nodes[1]["inputs"].append(nodes[1]["inputs"][0])
                elif error == "invalid_wait":
                    nodes[0]["awaits"] = nodes[0]["inputs"]
                elif error == "missing_goal":
                    nodes.pop()
                elif error == "unused_task":
                    data["goals"].remove("feedback_report")
                    data["risk"]["nodes"]["feedback_report"]["weight"] = 0
                else:
                    nodes[-1]["output"][1] = "different"
                with self.assertRaisesRegex(PlanError, error):
                    analyze(data)


class CompilerAndValidator(unittest.TestCase):
    def setUp(self):
        self.plan = workshop()
        self.limits = validate(self.plan)
        self.compiled = compile_plan(self.plan, self.limits)
        self.graph = self.compiled.candidate

    def check(self, graph, code, status="rejected"):
        result = GraphValidator().validate(graph, self.limits)
        self.assertEqual(result.status, status)
        self.assertIn(code, {v.code for v in result.violations})

    def test_roles_and_types_are_assigned_by_catalog(self):
        grade = self.graph.tasks[1]
        self.assertNotEqual(grade.task_id, "grade")
        self.assertEqual(grade.assigned_role, AgentRole.CALIBRATED_JUDGE)
        self.assertEqual(grade.required_output_kind, "grade_result")
        self.assertEqual(grade.awaits, ["student_submission"])
        self.assertEqual(self.graph.edges[0].artifact_kind, "diagnostic_item")
        self.assertEqual(self.graph.resource_counts["rubric"], 2)

    def test_original_compiler_reports_declined_task(self):
        response = PlannerResponse(
            Plan(
                [PlanTask("q", "generate_diagnostic_quiz"), PlanTask("x", "unknown")],
                [PlanEdge("q", "x")],
            )
        )
        result = GraphCompiler().compile(
            response,
            intent="synthetic",
            scope=Scope("workshop", "offline"),
            resource_states={},
        )
        self.assertEqual(result.coverage.status, "partial")
        self.assertEqual(result.coverage.declined_task_types, ["unknown"])
        self.assertEqual(result.edges, [])

    def test_task_contract_violations(self):
        for code, patch in [
            ("DUPLICATE_TASK_ID", {"task_id": self.graph.tasks[0].task_id}),
            ("CAPABILITY_MISMATCH", {"assigned_role": AgentRole.QUIZ_GENERATOR}),
            ("SCOPE_EXPANSION", {"term_id": "other"}),
            ("UNRESOLVED_VERSION", {"rubric_version": None}),
        ]:
            with self.subTest(code=code):
                graph = deepcopy(self.graph)
                graph.tasks[1] = replace(graph.tasks[1], **patch)
                self.check(graph, code)

    def test_edge_contract_violations(self):
        for code, patch in [
            ("DUPLICATE_EDGE_ID", {"edge_id": self.graph.edges[1].edge_id}),
            ("CYCLE_DETECTED", {"to_task_id": self.graph.tasks[0].task_id}),
            ("UNKNOWN_EDGE_ENDPOINT", {"to_task_id": "missing"}),
            ("EDGE_ARTIFACT_MISMATCH", {"artifact_kind": "invalid"}),
            ("CHANNEL_PHASE_DENIED", {"channel": InputChannel.REPORT_ONLY}),
            ("FORCED_USE_UNSAFE", {"allow_forced": True}),
        ]:
            with self.subTest(code=code):
                graph = deepcopy(self.graph)
                graph.edges[0] = replace(graph.edges[0], **patch)
                self.check(graph, code)

    def test_missing_required_input_is_repairable(self):
        self.graph.edges.pop(0)
        self.check(self.graph, "MISSING_REQUIRED_INPUT", status="repairable")

    def test_budget_thresholds(self):
        self.assertEqual(Scheduler().remaining_upper(self.graph, {}), 27)
        self.assertEqual(analyze(self.plan)["schedule"]["logical_upper"], 28)
        for name in self.plan["limits"]:
            with self.subTest(name=name):
                plan = deepcopy(self.plan)
                plan["limits"][name] -= 1
                with self.assertRaisesRegex(PlanError, "STATIC_BUDGET_EXCEEDED"):
                    analyze(plan)
        self.plan["resources"][1]["count"] = 1
        self.assertEqual(analyze(self.plan)["schedule"]["logical_upper"], 22)

    def test_runtime_gate_includes_consumption(self):
        gate = Scheduler().budget_gate
        limits = Budget(2, 4, 16384)
        self.assertTrue(gate.allows(limits, RuntimeBudgetState(1, 2, 8192), 1))
        for args in ((2, 2, 8192), (1, 3, 8192), (1, 2, 8193)):
            with self.subTest(args=args):
                self.assertFalse(gate.allows(limits, RuntimeBudgetState(*args), 1))


class Readiness(unittest.TestCase):
    def test_wait_and_release_are_distinct(self):
        data = workshop()
        unchanged = deepcopy(data)
        waiting = analyze(data)["schedule"]
        self.assertEqual(waiting["status"], "waiting")
        self.assertEqual(waiting["events"], [{"ready": ["quiz"], "remaining_upper": 27}])
        self.assertEqual(
            waiting["blocked_by"],
            {"grade": ["student_submission"], "diagnosis": ["student_submission"]},
        )
        done = analyze(data, arrive=("student_submission",))["schedule"]
        self.assertEqual(done["status"], "complete")
        self.assertEqual(done["events"][1], {"arrive": ["student_submission"]})
        self.assertEqual(
            [x["ready"] for x in done["events"] if "ready" in x],
            [["quiz"], ["grade"], ["summary", "feedback", "diagnosis"], ["report"]],
        )
        self.assertEqual(done["structural_parallelism"], 3)
        self.assertEqual(data, unchanged)

    def test_explicit_optional_binding_is_respected(self):
        data = consensus()
        data["resources"][-1]["state"] = "waiting"
        data["candidates"] = data["candidates"][1:2]
        blocked = analyze(data)["schedule"]
        self.assertEqual(blocked["blocked_by"], {"grade-2": ["scoring_exemplar"]})
        self.assertEqual(
            analyze(data, arrive=["scoring_exemplar"])["schedule"]["status"], "complete"
        )

    def test_stale_forced_missing_or_wrong_use_cannot_enable_downstream(self):
        plan = workshop()
        graph = compile_plan(plan, validate(plan)).candidate
        edge = graph.edges[0]
        incoming = {k: {"current": True} for k in graph.external_input_kinds}
        scheduler = Scheduler()
        statuses = {graph.tasks[0].task_id: TaskStatus.SUCCEEDED}
        valid = {"allowed_uses": ["downstream_reasoning"], "current": True}
        ready = scheduler.ready_set(graph, statuses, {edge.edge_id: valid}, incoming)
        self.assertEqual(ready, [graph.tasks[1]])
        for artifact in (
            None,
            {**valid, "current": False},
            {**valid, "forced": True},
            {"allowed_uses": ["degraded_display"]},
        ):
            with self.subTest(artifact=artifact):
                artifacts = {} if artifact is None else {edge.edge_id: artifact}
                self.assertEqual(scheduler.ready_set(graph, statuses, artifacts, incoming), [])
        incoming["student_submission"]["current"] = False
        self.assertEqual(scheduler.ready_set(graph, statuses, {edge.edge_id: valid}, incoming), [])
        statuses[graph.tasks[1].task_id] = TaskStatus.CANCELLED
        self.assertEqual(scheduler.remaining_upper(graph, statuses), 14)

    def test_identifiers_are_repeatable_even_with_overlapping_calls(self):
        data = consensus()
        expected = analyze(data)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(analyze, [data] * 12))
        self.assertTrue(all(result == expected for result in results))
