"""
Tests de robustez del runner: idx de steps bajo concurrencia, reutilización de
resultados tras un replan, steps que no se pueden resolver y timeout por step.

Ejecutar:
    python manage.py test tests.test_runner_robustness
"""
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from django.db.utils import OperationalError
from django.test import TestCase, TransactionTestCase

from agents_core.models import Agent, Run, RunStep
from agents_core.runner import execute_run
from agents_core.steps import log_step
from agents_tools.executor import _is_query_cancelled
from agents_gis.service import StepTimeout, get_gis_connection, step_deadline


def _ok(data):
    return SimpleNamespace(ok=True, data=data, error="")


def _fail(error):
    return SimpleNamespace(ok=False, data={}, error=error)


def _tool_step(step_id, layer, **extra):
    step = {
        "id": step_id,
        "type": "tool",
        "name": "spatial.query_layer",
        "args": {"layer": layer},
        "required": True,
    }
    step.update(extra)
    return step


def _make_run(goal="objetivo de prueba"):
    user = get_user_model().objects.create_user(username=f"u{time.monotonic_ns()}")
    agent = Agent.objects.create(
        name=f"agent-{time.monotonic_ns()}",
        is_active=True,
        tool_allowlist=["spatial.query_layer"],
    )
    return Run.objects.create(agent=agent, user=user, input_json={"goal": goal})


class LogStepConcurrencyTests(TransactionTestCase):
    """log_step desde varios hilos nunca repite idx."""

    def test_parallel_log_step_assigns_unique_idx(self):
        run = _make_run()
        threads_n, per_thread = 8, 10
        errors = []
        start = threading.Barrier(threads_n)

        def worker():
            try:
                start.wait(timeout=10)
                for _ in range(per_thread):
                    log_step(run, kind="tool", name="t")
            except Exception as exc:  # pragma: no cover - se comprueba abajo
                errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker) for _ in range(threads_n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        self.assertEqual(errors, [])
        idxs = list(RunStep.objects.filter(run=run).values_list("idx", flat=True))
        self.assertEqual(len(idxs), threads_n * per_thread)
        self.assertEqual(len(set(idxs)), len(idxs))
        self.assertEqual(sorted(idxs), list(range(1, len(idxs) + 1)))


@patch("agents_core.runner.synthesize_run", return_value={"final_text": "ok", "final_sql": ""})
class RunnerReplanAndSkipTests(TestCase):
    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_replan_reuses_identical_successful_steps(self, mock_plan, mock_invoke, _synth):
        run = _make_run()
        mock_plan.side_effect = [
            {"steps": [
                _tool_step("s1", "portales"),
                _tool_step("s2", "no_existe", depends_on=["s1"], on_fail="abort"),
                {"type": "final"},
            ]},
            {"steps": [
                _tool_step("s1", "portales"),
                _tool_step("s3", "calles", depends_on=["s1"]),
                {"type": "final"},
            ]},
        ]
        calls = []

        def fake_invoke(*, run, tool_name, args, user, timeout_s=0):
            calls.append(args["layer"])
            if args["layer"] == "no_existe":
                return _fail("layer not found"), 1
            return _ok({"items": [{"id": 7}], "layer": args["layer"]}), 1

        mock_invoke.side_effect = fake_invoke

        execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        self.assertEqual(run.output_json["replan_count"], 1)
        # "portales" solo se consulta una vez pese a estar en los dos planes.
        self.assertEqual(calls, ["portales", "no_existe", "calles"])

        outputs = run.output_json["executed_outputs"]
        reused = [o for o in outputs if o.get("reused")]
        self.assertEqual(len(reused), 1)
        self.assertEqual(reused[0]["id"], "s1")
        self.assertTrue(reused[0]["ok"])
        self.assertEqual(reused[0]["data"]["items"], [{"id": 7}])
        self.assertEqual(reused[0]["attempt_count"], 0)
        self.assertTrue(
            RunStep.objects.filter(run=run, kind="tool", output_json__reused=True).exists()
        )

    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_failed_steps_are_not_reused(self, mock_plan, mock_invoke, _synth):
        run = _make_run()
        mock_plan.side_effect = [
            {"steps": [_tool_step("s1", "portales", on_fail="abort"), {"type": "final"}]},
            {"steps": [_tool_step("s1", "portales", on_fail="continue"), {"type": "final"}]},
        ]
        mock_invoke.side_effect = [(_fail("boom"), 1), (_ok({"items": []}), 1)]

        execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        self.assertEqual(mock_invoke.call_count, 2)

    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_optional_step_with_unresolvable_reference_is_skipped(
        self, mock_plan, mock_invoke, _synth
    ):
        run = _make_run()
        dependent = _tool_step("s2", "calles", required=False, depends_on=["s1"])
        dependent["args"]["id"] = "$step:s1.data.items.0.id"
        mock_plan.return_value = {"steps": [
            _tool_step("s1", "portales", required=False, on_fail="continue"),
            dependent,
            _tool_step("s3", "parcelas"),
            {"type": "final"},
        ]}
        mock_invoke.side_effect = lambda **kw: (
            (_fail("sin datos"), 1) if kw["args"]["layer"] == "portales" else (_ok({"n": 1}), 1)
        )

        execute_run(run)
        run.refresh_from_db()

        # Antes: ValueError al resolver la referencia y run fallido.
        self.assertEqual(run.status, "succeeded", run.error)
        by_id = {o["id"]: o for o in run.output_json["executed_outputs"]}
        self.assertTrue(by_id["s2"]["skipped"])
        self.assertFalse(by_id["s2"]["ok"])
        self.assertIn("s1", by_id["s2"]["error"])
        self.assertTrue(by_id["s3"]["ok"])
        # s2 no llegó a invocarse.
        layers = [c.kwargs["args"]["layer"] for c in mock_invoke.call_args_list]
        self.assertNotIn("calles", layers)

    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_required_step_with_missing_dependency_triggers_replan(
        self, mock_plan, mock_invoke, _synth
    ):
        run = _make_run()
        mock_plan.side_effect = [
            {"steps": [_tool_step("s2", "calles", depends_on=["fantasma"]), {"type": "final"}]},
            {"steps": [_tool_step("s1", "portales"), {"type": "final"}]},
        ]
        mock_invoke.return_value = (_ok({"n": 1}), 1)

        execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        self.assertEqual(run.output_json["replan_count"], 1)
        self.assertEqual(mock_invoke.call_count, 1)

    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_statement_timeout_error_is_reported_as_step_timeout(
        self, mock_plan, mock_invoke, _synth
    ):
        run = _make_run()
        mock_plan.return_value = {"steps": [
            _tool_step("s1", "portales", required=False, on_fail="continue", timeout_s=5),
            {"type": "final"},
        ]}
        mock_invoke.return_value = (
            _fail("OperationalError: canceling statement due to statement timeout"), 5000,
        )

        execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        self.assertEqual(mock_invoke.call_args.kwargs["timeout_s"], 5)
        step = run.output_json["executed_outputs"][0]
        self.assertFalse(step["ok"])
        self.assertTrue(step["attempts"][0]["timeout_exceeded"])
        self.assertIn("step timeout exceeded", step["error"])


class StepDeadlineTests(TestCase):
    """El plazo del step cancela la consulta en PostgreSQL."""

    @classmethod
    def setUpClass(cls):
        # get_gis_connection() llama a close_old_connections(), que cerraría la
        # conexión del test dentro de su transacción.
        cls._close_patch = patch("agents_gis.service.close_old_connections", lambda: None)
        cls._close_patch.start()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._close_patch.stop()

    def _statement_timeout(self):
        with connection.cursor() as cur:
            cur.execute("SHOW statement_timeout")
            return cur.fetchone()[0]

    def test_query_is_cancelled_when_deadline_expires(self):
        before = self._statement_timeout()
        started = time.monotonic()
        with step_deadline(0.3):
            conn = get_gis_connection()
            with self.assertRaises(OperationalError) as ctx:
                with transaction.atomic(using=conn.alias):
                    with conn.cursor() as cur:
                        cur.execute("SELECT pg_sleep(5)")
        elapsed = time.monotonic() - started

        # SQLSTATE query_canceled; el texto del mensaje depende del idioma del servidor.
        self.assertEqual(ctx.exception.__cause__.pgcode, "57014")
        self.assertTrue(_is_query_cancelled(ctx.exception))
        self.assertLess(elapsed, 3)
        # La sesión no se queda con el timeout corto.
        self.assertEqual(self._statement_timeout(), before)

    def test_expired_deadline_refuses_new_queries(self):
        with step_deadline(0.05):
            time.sleep(0.1)
            with self.assertRaises(StepTimeout):
                get_gis_connection()

    def test_without_timeout_nothing_changes(self):
        before = self._statement_timeout()
        with step_deadline(0):
            get_gis_connection()
            self.assertEqual(self._statement_timeout(), before)
