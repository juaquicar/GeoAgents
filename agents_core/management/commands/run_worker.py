"""
Worker de runs en segundo plano.

    python manage.py run_worker --concurrency 4

Recoge los runs encolados con `AGENTS_RUN_EXECUTOR=worker` y los ejecuta. Se
pueden arrancar varios procesos a la vez: la cola está en la base de datos y
cada run lo reserva un solo worker.
"""
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connections

from agents_core.background import claim_next_queued_run, run_claimed


class Command(BaseCommand):
    help = "Ejecuta los runs encolados (AGENTS_RUN_EXECUTOR=worker)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--concurrency", type=int, default=0,
            help="Runs simultáneos (por defecto, AGENTS_ASYNC_MAX_RUNS).",
        )
        parser.add_argument(
            "--poll-interval", type=float, default=1.0,
            help="Segundos de espera entre consultas cuando la cola está vacía.",
        )
        parser.add_argument(
            "--once", action="store_true",
            help="Procesa lo que haya en la cola y termina.",
        )

    def handle(self, *args, **opts):
        concurrency = opts["concurrency"] or int(getattr(settings, "AGENTS_ASYNC_MAX_RUNS", 4))
        concurrency = max(1, concurrency)
        stop = threading.Event()

        def loop():
            try:
                while not stop.is_set():
                    run = claim_next_queued_run()
                    if run is None:
                        if opts["once"]:
                            return
                        stop.wait(opts["poll_interval"])
                        continue
                    self.stdout.write(f"run {run.pk}: start")
                    run_claimed(run.pk)
                    self.stdout.write(f"run {run.pk}: done")
            finally:
                connections.close_all()

        if not opts["once"]:
            # Con SIGTERM o Ctrl+C se deja de coger trabajo y se espera a que
            # terminen los runs en curso.
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *_: stop.set())
            self.stdout.write(f"Worker en marcha ({concurrency} runs simultáneos).")

        threads = [
            threading.Thread(target=loop, name=f"geoagents-worker-{i}", daemon=True)
            for i in range(concurrency)
        ]
        for thread in threads:
            thread.start()
        while any(thread.is_alive() for thread in threads):
            for thread in threads:
                thread.join(0.5)
        self.stdout.write("Worker detenido.")
