"""
Tests del arnés de evaluación del planner (sin LLM real).

Ejecutar:
    python manage.py test tests.test_planner_evals
"""
import io
import json
import os
import tempfile
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from agents_core.models import Agent, Run
from agents_llm.evals import load_suite, run_suite, score_plan, summarize

SUITE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "evals", "planner_cases.json")

PLAN = {"steps": [
    {"id": "s1", "type": "tool", "name": "spatial.query_layer",
     "args": {"layer": "arquetas", "filters": {"codigo": "AR-0042"}}},
    {"id": "s2", "type": "tool", "name": "spatial.nearby", "depends_on": ["s1"],
     "args": {"layer": "portales", "point": "$step:s1.data.items.0.centroid", "radius_m": 50}},
    {"type": "final"},
]}


class ScorePlanTests(SimpleTestCase):
    def test_plan_that_meets_expectations_has_no_failures(self):
        expect = {
            "tools": ["spatial.query_layer", "spatial.nearby"],
            "tools_include": ["spatial.nearby"],
            "tools_forbid": ["spatial.summary"],
            "layers": ["arquetas", "portales"],
            "min_tool_steps": 2, "max_tool_steps": 3,
            "args": [
                {"tool": "spatial.nearby", "path": "radius_m", "equals": 50},
                {"tool": "spatial.nearby", "path": "radius_m", "min": 10, "max": 100},
                {"tool": "spatial.query_layer", "path": "filters.codigo", "equals": "AR-0042"},
                {"tool": "spatial.nearby", "path": "limit", "exists": False},
            ],
        }
        self.assertEqual(score_plan(PLAN, expect), [])
        self.assertEqual(score_plan(PLAN, {}), [])

    def test_each_kind_of_mismatch_is_reported(self):
        failures = score_plan(PLAN, {
            "tools": ["spatial.nearby"],
            "tools_include": ["spatial.intersects"],
            "tools_forbid": ["spatial.query_layer"],
            "layers": ["tramos"],
            "max_tool_steps": 1,
            "args": [
                {"tool": "spatial.nearby", "path": "radius_m", "equals": 100},
                {"tool": "spatial.nearby", "path": "radius_m", "max": 20},
                {"tool": "spatial.nearby", "path": "point.lon"},
                {"tool": "spatial.buffer", "path": "buffer_m"},
            ],
        })
        text = "\n".join(failures)
        self.assertEqual(len(failures), 9, text)
        for fragment in ("se esperaba ['spatial.nearby']", "faltan ['spatial.intersects']",
                         "no debía usar", "faltan ['tramos']", "máximo 1", "se esperaba 100",
                         "fuera de max", "falta spatial.nearby.point.lon", "ninguna llamada a spatial.buffer"):
            self.assertIn(fragment, text)

    def test_step_references_do_not_count_as_layers(self):
        plan = {"steps": [{"type": "tool", "name": "spatial.buffer",
                           "args": {"target_layer": "portales", "source_layer": "$step:s1.data.layer"}}]}
        self.assertEqual(score_plan(plan, {"layers": ["portales"]}), [])
        self.assertTrue(score_plan(plan, {"layers": ["$step:s1.data.layer"]}))

    def test_forbidden_layers_and_expected_values(self):
        ok = {"layers_forbid": ["tramos"], "values": ["AR-0042", 50]}
        self.assertEqual(score_plan(PLAN, ok), [])

        failures = score_plan(PLAN, {"layers_forbid": ["arquetas"], "values": ["AR-0042", "cto"]})
        text = "\n".join(failures)
        self.assertEqual(len(failures), 2, text)
        self.assertIn("no debía usar ['arquetas']", text)
        self.assertIn("ningún paso usa los valores ['cto']", text)

    def test_summary(self):
        results = [
            {"passed": True, "latency_ms": 100, "error": "", "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cached_tokens": 4}},
            {"passed": False, "latency_ms": 300, "error": "ValueError: x", "usage": {}},
        ]
        summary = summarize(results)
        self.assertEqual((summary["cases"], summary["passed"], summary["failed"], summary["errors"]), (2, 1, 1, 1))
        self.assertEqual(summary["pass_rate"], 0.5)
        self.assertEqual((summary["latency_ms_avg"], summary["latency_ms_max"]), (200, 300))
        self.assertEqual((summary["prompt_tokens"], summary["cached_tokens"]), (10, 4))
        self.assertEqual(summarize([])["pass_rate"], 0.0)


class SuiteFileTests(SimpleTestCase):
    def test_bundled_suite_is_valid_and_uses_registered_tools(self):
        from agents_tools.registry import REGISTRY

        suite = load_suite(SUITE_PATH)
        tools = {tool.name for tool in REGISTRY.list()}
        layers = {layer["name"] for layer in suite["catalog"]}
        self.assertGreaterEqual(len(suite["cases"]), 10)
        for case in suite["cases"]:
            expect = case.get("expect") or {}
            named = set(expect.get("tools") or []) | set(expect.get("tools_include") or []) \
                | set(expect.get("tools_forbid") or []) | {c["tool"] for c in expect.get("args") or []}
            self.assertLessEqual(named, tools, case["id"])
            self.assertLessEqual(set(expect.get("layers") or []), layers, case["id"])

    def test_load_suite_rejects_bad_files(self):
        for content in ({"cases": []}, {"cases": [{"id": "a"}]},
                        {"cases": [{"id": "a", "goal": "x"}, {"id": "a", "goal": "y"}]}):
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
                json.dump(content, fh)
            self.addCleanup(os.unlink, fh.name)
            with self.assertRaises(ValueError):
                load_suite(fh.name)


def _planner_reply(system_prompt, user_prompt, **kwargs):
    """LLM simulado: responde según el objetivo del caso."""
    goal = json.loads(user_prompt)["goal"]
    if "portales" in goal:
        return {"steps": [
            {"id": "s1", "type": "tool", "name": "spatial.nearby", "required": True,
             "args": {"layer": "portales", "point": {"lon": -3.7035, "lat": 40.417}, "radius_m": 100}},
            {"type": "final"},
        ]}
    if "roto" in goal:
        return {"steps": "esto no es un plan"}
    return {"steps": [
        {"id": "s1", "type": "tool", "name": "spatial.query_layer", "required": True,
         "args": {"layer": "tramos", "bbox": {"west": -3.708, "south": 40.414, "east": -3.699, "north": 40.42}}},
        {"type": "final"},
    ]}


def _suite():
    suite = load_suite(SUITE_PATH)
    suite["cases"] = [
        {"id": "ok-nearby", "goal": "portales a 100 m", "map_context": suite["cases"][0]["map_context"],
         "expect": {"tools": ["spatial.nearby"], "layers": ["portales"],
                    "args": [{"tool": "spatial.nearby", "path": "radius_m", "equals": 100}]}},
        {"id": "wrong-tool", "goal": "lista los tramos", "map_context": suite["cases"][0]["map_context"],
         "expect": {"tools_include": ["spatial.intersects"]}},
        {"id": "invalid-plan", "goal": "plan roto", "expect": {}},
    ]
    return suite


@override_settings(OPENAI_API_KEY="sk-test")
class RunSuiteTests(TestCase):
    @patch("agents_llm.planner.chat_completion_json", side_effect=_planner_reply)
    def test_run_suite_scores_real_planner_output_without_touching_the_database(self, mock_chat):
        seen = []
        report = run_suite(_suite(), on_result=seen.append)

        by_id = {r["id"]: r for r in report["results"]}
        self.assertTrue(by_id["ok-nearby"]["passed"], by_id["ok-nearby"]["failures"])
        self.assertEqual(by_id["ok-nearby"]["tools"], ["spatial.nearby"])
        self.assertFalse(by_id["wrong-tool"]["passed"])
        self.assertIn("spatial.intersects", by_id["wrong-tool"]["failures"][0])
        self.assertFalse(by_id["invalid-plan"]["passed"])
        self.assertTrue(by_id["invalid-plan"]["error"])
        self.assertEqual(report["summary"]["passed"], 1)
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertEqual(len(seen), 3)
        # El prompt lleva el catálogo de la suite y nada se guarda.
        system_prompt = mock_chat.call_args_list[0].kwargs["system_prompt"]
        self.assertIn('"name":"portales"', system_prompt.split("## Layers\n")[1])
        self.assertFalse(Agent.objects.exists())
        self.assertFalse(Run.objects.exists())

    @patch("agents_llm.planner.chat_completion_json", side_effect=_planner_reply)
    def test_only_and_repeat(self, mock_chat):
        report = run_suite(_suite(), only=["ok-nearby"], repeat=3)
        self.assertEqual([r["attempt"] for r in report["results"]], [1, 2, 3])
        self.assertEqual(report["summary"]["pass_rate"], 1.0)
        self.assertEqual(mock_chat.call_count, 3)


class EvalPlannerCommandTests(TestCase):
    def _suite_file(self):
        fh = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(_suite(), fh)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    @override_settings(OPENAI_API_KEY="")
    def test_requires_api_key(self):
        with self.assertRaisesMessage(CommandError, "OPENAI_API_KEY"):
            call_command("eval_planner", cases=self._suite_file(), stdout=io.StringIO())

    @override_settings(OPENAI_API_KEY="sk-test")
    @patch("agents_llm.planner.chat_completion_json", side_effect=_planner_reply)
    def test_report_and_min_pass_rate(self, _chat):
        out = io.StringIO()
        report_path = tempfile.NamedTemporaryFile(suffix=".json", delete=False).name
        self.addCleanup(os.unlink, report_path)
        call_command("eval_planner", cases=self._suite_file(), model="gpt-test",
                     json_out=report_path, stdout=out)
        self.assertIn("1/3 casos pasan (33%)", out.getvalue())
        with open(report_path, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["model"], "gpt-test")
        self.assertEqual(len(report["results"]), 3)

        with self.assertRaisesMessage(CommandError, "por debajo del mínimo"):
            call_command("eval_planner", cases=self._suite_file(), min_pass_rate=0.9, stdout=io.StringIO())
        with self.assertRaisesMessage(CommandError, "Ningún caso"):
            call_command("eval_planner", cases=self._suite_file(), only=["no-existe"], stdout=io.StringIO())
