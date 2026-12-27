"""公开入口和文件格式的边界。所有数据来自合成样例或内存。"""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from teaching_plan import analyze, load_plan, PlanError
from teaching_plan.__main__ import DEFAULT_PLAN, main
from teaching_plan.schema import MAX_BYTES


class InputBoundary(unittest.TestCase):
    def setUp(self):
        self.plan = load_plan(DEFAULT_PLAN)

    def test_file_size_encoding_and_duplicate_keys(self):
        for raw in (
            b"{" * (MAX_BYTES + 1),
            b"\xff",
            b'{"a":1,"a":2}',
            b'{"a":NaN}',
            b"[" * 1200 + b"]" * 1200,
            b'{"a":' + b"[" * 10 + b"]" * 10 + b"}",
            b"{",
        ):
            with (
                self.subTest(sample=raw[:20]),
                patch.object(Path, "open", return_value=BytesIO(raw)),
            ):
                with self.assertRaises(PlanError):
                    load_plan("input.json")
        with patch.object(Path, "open", return_value=BytesIO(b'\xef\xbb\xbf{"a": 1}')):
            self.assertEqual(load_plan("input.json"), {"a": 1})

    def test_control_fields_and_duplicates(self):
        for key in ("assigned_role", "channel", "allow_forced", "scope", "required_use", "status"):
            with self.subTest(key=key):
                data = deepcopy(self.plan)
                data["candidates"][0]["nodes"][0][key] = "override"
                with self.assertRaises(PlanError):
                    analyze(data)
        data = deepcopy(self.plan)
        data["resources"].append(data["resources"][0])
        with self.assertRaises(PlanError):
            analyze(data)
        data = deepcopy(self.plan)
        data["goals"].append(data["goals"][0])
        with self.assertRaises(PlanError):
            analyze(data)

    def test_reject_invalid_values_across_input_shapes(self):
        mutations = [
            (("scope",), "bad identifier"),
            (("resources", 0, "state"), "missing"),
            (("resources", 0, "artifact", 1), "outside"),
            (("resources", 0, "count"), True),
            (("resources", 0, "count"), -1),
            (("candidates",), []),
            (("candidates",), self.plan["candidates"] * 5),
            (("candidates", 0, "edges", 0), ["missing"]),
            (("candidates", 0, "nodes", 0, "inputs"), [["?"]]),
            (("limits", "max_tokens"), 1.5),
            (("risk", "nodes", "teacher_report", "weight"), 0),
            (("risk", "nodes", "teacher_report", "weight"), 1e-12),
            (("risk", "nodes", "diagnostic_item", "weight"), 1),
            (("risk", "nodes", "diagnostic_item", "error"), 1.1),
            (("risk", "nodes", "diagnostic_item", "retry_cost"), -1),
            (("risk", "hold_penalty"), float("nan")),
            (("risk", "propagation"), float("inf")),
        ]
        for path, value in mutations:
            with self.subTest(path=path):
                data = deepcopy(self.plan)
                cursor = data
                for field in path[:-1]:
                    cursor = cursor[field]
                cursor[path[-1]] = value
                with self.assertRaises(PlanError):
                    analyze(data)
        del self.plan["risk"]["nodes"]["diagnostic_item"]
        with self.assertRaisesRegex(PlanError, "风险参数"):
            analyze(self.plan)

    def test_invalid_options_and_unused_arrival(self):
        for args in (
            {"budget": float("nan")},
            {"budget": -1},
            {"budget": 19},
            {"budget": True},
            {"trials": 100_001},
            {"trials": 0.5},
            {"compare": 1},
            {"arrive": "student_submission"},
            {"arrive": ["rubric"]},
            {"arrive": ["student_submission"] * 2},
            {"arrive": ["unused"]},
        ):
            with self.subTest(args=args), self.assertRaises(PlanError):
                analyze(self.plan, **args)
        self.plan["resources"].append(
            {"artifact": ["learner_state", "workshop", "v1"], "state": "waiting"}
        )
        with self.assertRaises(PlanError):
            analyze(self.plan, arrive=["learner_state"])


class CommandLine(unittest.TestCase):
    def run_entry(self, *args):
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            code = main(list(args))
        return code, output.getvalue(), error.getvalue()

    def test_default_and_release(self):
        code, out, err = self.run_entry()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("grade 直接等待 student_submission", out)
        code, out, err = self.run_entry(
            "--arrive", "student_submission", "--trials", "100", "--compare"
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("summary / feedback / diagnosis", out)
        self.assertIn("穷举", out)
        self.assertIn("模拟 100 次", out)

    def test_json_is_machine_readable_and_deterministic(self):
        args = (str(DEFAULT_PLAN), "--compare", "--json", "--trials", "200")
        code, out, err = self.run_entry(*args)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, self.run_entry(*args)[1])
        data = json.loads(out)
        self.assertEqual(data["schedule"]["token_upper"], 229376)
        risk = data["risk_if_inputs_arrive"]
        self.assertEqual(risk["comparison"]["greedy_loss_gap"], 0)
        self.assertEqual(risk["simulation"]["trials"], 200)
        self.assertAlmostEqual(risk["greedy"]["metrics"]["loss"], 0.11682438925652439)

    def test_invalid_json_and_domain_errors_go_to_stderr(self):
        for args in (("--budget", "inf"), ("--trials", "-2"), ("--arrive", "missing")):
            with self.subTest(args=args):
                code, out, err = self.run_entry(*args, "--json")
                self.assertEqual((code, out), (2, ""))
                self.assertIn("error", json.loads(err))
        with patch.object(Path, "open", side_effect=OSError("private path")):
            code, out, err = self.run_entry("--json")
            self.assertEqual((code, out), (2, ""))
            self.assertNotIn("private path", err)
