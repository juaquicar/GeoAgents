"""
Tests de la ejecución de runs en segundo plano y del endpoint de progreso.

Ejecutar:
    python manage.py test tests.test_async_runs
"""
import threading
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from agents_core import background
from agents_core.models import Agent, Run, RunStep
from agents_core.steps import log_step

PLAN = {"steps": [
    {"id": "s1", "type": "tool", "name": "spatial.query_layer",
     "args": {"layer": "portales"}, "required": True},
    {"type": "final"},
]}


def _setup(test):
    test.user = get_user_model().objects.create_user(username=f"async-{test.id()[-40:]}")
    test.agent = Agent.objects.create(
        name=f"async-agent-{test.id()[-40:]}", owner=test.user, is_active=True,
        tool_allowlist=["spatial.query_layer"],
    )
    test.client_api = APIClient()
    test.client_api.force_authenticate(test.user)


def _new_run(test, **extra):
    return Run.objects.create(
        agent=test.agent, user=test.user, input_json={"goal": "portales"}, **extra
    )


class AsyncExecuteTests(TransactionTestCase):
    """Hilos reales: necesitan ver datos confirmados, de ahí TransactionTestCase."""

    def setUp(self):
        _setup(self)

    @patch("agents_core.runner.synthesize_run", return_value={"final_text": "hecho"})
    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run", return_value=PLAN)
    def test_async_execute_returns_202_and_finishes_in_background(self, _plan, mock_invoke, _synth):
        release = threading.Event()

        def slow_tool(*, run, tool_name, args, user, timeout_s=0):
            release.wait(timeout=10)
            log_step(run, kind="tool", name=tool_name, output_json={"ok": True}, latency_ms=7)
            return SimpleNamespace(ok=True, data={"layer": "portales", "items": []}, error=""), 7

        mock_invoke.side_effect = slow_tool
        run = _new_run(self)

        resp = self.client_api.post(f"/api/runs/{run.pk}/execute/?async=true")
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertEqual(resp.data["status"], "running")

        # Mientras corre: no se puede lanzar otra vez y el progreso no está cerrado.
        again = self.client_api.post(f"/api/runs/{run.pk}/execute/", {"async": True}, format="json")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.client_api.post(f"/api/runs/{run.pk}/execute/").status_code, 409)
        progress = self.client_api.get(f"/api/runs/{run.pk}/progress/").data
        self.assertFalse(progress["done"])
        self.assertEqual(progress["final_text"], "")

        release.set()
        self.assertTrue(background.wait_for_background_run(run.pk, timeout=20))

        progress = self.client_api.get(f"/api/runs/{run.pk}/progress/").data
        self.assertTrue(progress["done"])
        self.assertEqual(progress["status"], "succeeded")
        self.assertEqual(progress["final_text"], "hecho")
        names = [s["name"] for s in progress["steps"]]
        self.assertEqual(names[0], "run.start")
        self.assertIn("llm.plan", names)
        self.assertIn("spatial.query_layer", names)
        self.assertEqual(names[-1], "run.end")
        self.assertEqual(progress["last_idx"], progress["steps"][-1]["idx"])
        # Los pasos del progreso no arrastran entradas ni salidas.
        self.assertNotIn("output_json", progress["steps"][0])
        self.assertEqual(background.active_background_runs(), 0)
        self.assertEqual(mock_invoke.call_count, 1)

    @override_settings(AGENTS_ASYNC_MAX_RUNS=1)
    @patch("agents_core.runner.synthesize_run", return_value={"final_text": "hecho"})
    @patch("agents_core.runner.plan_run")
    def test_async_execute_is_limited(self, mock_plan, _synth):
        release = threading.Event()

        def slow_plan(*args, **kwargs):
            release.wait(timeout=10)
            return {"steps": [{"type": "final"}]}

        mock_plan.side_effect = slow_plan
        first, second = _new_run(self), _new_run(self)
        try:
            self.assertEqual(
                self.client_api.post(f"/api/runs/{first.pk}/execute/?async=true").status_code, 202
            )
            busy = self.client_api.post(f"/api/runs/{second.pk}/execute/?async=true")
            self.assertEqual(busy.status_code, 429)
            second.refresh_from_db()
            self.assertEqual(second.status, "queued")
        finally:
            release.set()
            self.assertTrue(background.wait_for_background_run(first.pk, timeout=20))

    @patch("agents_core.runner.execute_run", side_effect=RuntimeError("explota"))
    def test_unexpected_error_marks_run_failed(self, _execute):
        run = _new_run(self)
        with self.assertLogs("agents_core.background", level="ERROR"):
            self.assertEqual(
                self.client_api.post(f"/api/runs/{run.pk}/execute/?async=true").status_code, 202
            )
            self.assertTrue(background.wait_for_background_run(run.pk, timeout=20))
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertIn("explota", run.error)
        self.assertIsNotNone(run.ended_at)


class ClaimAndProgressTests(TestCase):
    def setUp(self):
        _setup(self)

    def test_claim_is_exclusive_until_the_run_goes_stale(self):
        run = _new_run(self)
        self.assertTrue(background.claim_run(run))
        self.assertEqual(run.status, "running")
        self.assertFalse(background.claim_run(run))

        # Un run que lleva demasiado en "running" (proceso reiniciado) se puede relanzar.
        Run.objects.filter(pk=run.pk).update(started_at=timezone.now() - timedelta(hours=1))
        self.assertTrue(background.claim_run(run))

    def test_finished_run_can_be_executed_again(self):
        run = _new_run(self, status="failed", error="antes falló")
        self.assertTrue(background.claim_run(run))
        run.refresh_from_db()
        self.assertEqual((run.status, run.error), ("running", ""))

    @patch("agents_core.views.execute_run")
    def test_sync_execute_still_returns_the_finished_run(self, mock_execute):
        def finish(run):
            run.status = "succeeded"
            run.save(update_fields=["status"])
            return run

        mock_execute.side_effect = finish
        run = _new_run(self)
        resp = self.client_api.post(f"/api/runs/{run.pk}/execute/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "succeeded")

    def test_progress_returns_only_steps_after_idx(self):
        run = _new_run(self)
        log_step(run, kind="system", name="run.start")
        log_step(run, kind="llm", name="llm.plan", latency_ms=120)
        log_step(run, kind="tool", name="spatial.nearby", output_json={"ok": False}, error="boom")
        log_step(run, kind="tool", name="spatial.query_layer", output_json={"ok": True, "reused": True})

        full = self.client_api.get(f"/api/runs/{run.pk}/progress/").data
        self.assertEqual([s["idx"] for s in full["steps"]], [1, 2, 3, 4])
        self.assertEqual(full["status"], "queued")
        self.assertFalse(full["done"])

        tail = self.client_api.get(f"/api/runs/{run.pk}/progress/?after=2").data
        self.assertEqual([s["name"] for s in tail["steps"]], ["spatial.nearby", "spatial.query_layer"])
        self.assertFalse(tail["steps"][0]["ok"])
        self.assertEqual(tail["steps"][0]["error"], "boom")
        self.assertTrue(tail["steps"][1]["ok"])
        self.assertTrue(tail["steps"][1]["reused"])

        empty = self.client_api.get(f"/api/runs/{run.pk}/progress/?after=4").data
        self.assertEqual(empty["steps"], [])
        self.assertEqual(empty["last_idx"], 4)
        # Un `after` inválido no rompe: se trata como 0.
        self.assertEqual(
            len(self.client_api.get(f"/api/runs/{run.pk}/progress/?after=x").data["steps"]), 4
        )

    def test_progress_is_private_to_the_run_owner(self):
        run = _new_run(self)
        other = APIClient()
        other.force_authenticate(get_user_model().objects.create_user(username="async-intruso"))
        self.assertEqual(other.get(f"/api/runs/{run.pk}/progress/").status_code, 404)
        self.assertEqual(other.post(f"/api/runs/{run.pk}/execute/?async=true").status_code, 404)


@override_settings(AGENTS_RUN_EXECUTOR="worker")
class WorkerQueueTests(TransactionTestCase):
    def setUp(self):
        _setup(self)

    def test_async_execute_enqueues_instead_of_starting_a_thread(self):
        run = _new_run(self)
        response = self.client_api.post(f"/api/runs/{run.pk}/execute/?async=true")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["status"], "queued")
        run.refresh_from_db()
        self.assertIsNotNone(run.enqueued_at)
        self.assertEqual(background.active_background_runs(), 0)

    def test_queue_is_fifo_and_each_run_is_claimed_once(self):
        first, second = _new_run(self), _new_run(self)
        not_enqueued = _new_run(self)
        self.assertEqual(background.enqueue_run(first), background.QUEUED)
        self.assertEqual(background.enqueue_run(second), background.QUEUED)

        self.assertEqual(background.claim_next_queued_run().pk, first.pk)
        self.assertEqual(background.enqueue_run(first), background.ALREADY_RUNNING)
        self.assertEqual(background.claim_next_queued_run().pk, second.pk)
        self.assertIsNone(background.claim_next_queued_run())
        not_enqueued.refresh_from_db()
        self.assertEqual(not_enqueued.status, "queued")

    @override_settings(AGENTS_RUN_STALE_AFTER_S=60)
    def test_stale_running_run_is_picked_up_again(self):
        run = _new_run(self)
        background.enqueue_run(run)
        background.claim_next_queued_run()
        self.assertIsNone(background.claim_next_queued_run())
        Run.objects.filter(pk=run.pk).update(started_at=timezone.now() - timedelta(seconds=120))
        self.assertEqual(background.claim_next_queued_run().pk, run.pk)

    @patch("agents_core.runner.synthesize_run", return_value={"final_text": "hecho"})
    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run", return_value=PLAN)
    def test_worker_command_drains_the_queue(self, _plan, mock_invoke, _synth):
        from io import StringIO
        from django.core.management import call_command

        mock_invoke.return_value = (SimpleNamespace(ok=True, data={"items": []}, error=""), 1)
        runs = [_new_run(self) for _ in range(3)]
        for run in runs:
            background.enqueue_run(run)

        call_command("run_worker", "--once", "--concurrency", "2", stdout=StringIO())

        for run in runs:
            run.refresh_from_db()
            self.assertEqual(run.status, "succeeded", run.error)
            self.assertEqual(run.final_text, "hecho")

    @patch("agents_core.runner.execute_run", side_effect=RuntimeError("boom"))
    def test_worker_marks_unexpected_errors_as_failed(self, _execute):
        from io import StringIO
        from django.core.management import call_command

        run = _new_run(self)
        background.enqueue_run(run)
        call_command("run_worker", "--once", "--concurrency", "1", stdout=StringIO())
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")
        self.assertIn("boom", run.error)
