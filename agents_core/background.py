"""
Ejecución de runs en segundo plano.

`POST /api/runs/{id}/execute/?async=true` responde al momento y el run corre
en un hilo del propio proceso; el cliente sigue el avance con
`GET /api/runs/{id}/progress/`. No hace falta cola ni broker.

Límites de este modelo: los hilos mueren con el proceso. Un run que se quede
en `running` tras un reinicio se puede volver a lanzar pasado
`AGENTS_RUN_STALE_AFTER_S`.
"""
import logging
import threading
from datetime import timedelta
from typing import Dict, Optional

from django.conf import settings
from django.db import connections
from django.db.models import Q
from django.utils import timezone

from .models import Run

logger = logging.getLogger(__name__)

STARTED = "started"
ALREADY_RUNNING = "already_running"
BUSY = "busy"

_lock = threading.Lock()
_threads: Dict[int, threading.Thread] = {}


def _max_background_runs() -> int:
    return int(getattr(settings, "AGENTS_ASYNC_MAX_RUNS", 4))


def _stale_after_s() -> int:
    return int(getattr(settings, "AGENTS_RUN_STALE_AFTER_S", 900))


def claim_run(run: Run) -> bool:
    """
    Marca el run como `running` de forma atómica. Devuelve False si ya lo está
    ejecutando otra petición: así un doble clic no lanza el run dos veces.
    """
    now = timezone.now()
    stale_before = now - timedelta(seconds=_stale_after_s())
    claimed = (
        Run.objects.filter(pk=run.pk)
        .filter(~Q(status="running") | Q(started_at__lt=stale_before) | Q(started_at__isnull=True))
        .update(status="running", started_at=now, ended_at=None, error="")
    )
    if claimed:
        run.status, run.started_at, run.ended_at, run.error = "running", now, None, ""
    return bool(claimed)


def active_background_runs() -> int:
    with _lock:
        return sum(1 for thread in _threads.values() if thread.is_alive())


def _execute(run_id: int) -> None:
    from .runner import execute_run

    try:
        run = Run.objects.select_related("agent", "user").get(pk=run_id)
        execute_run(run)
    except Exception as exc:  # execute_run ya captura lo suyo; esto es la red.
        logger.exception("Run %s falló en segundo plano", run_id)
        Run.objects.filter(pk=run_id, status="running").update(
            status="failed", error=str(exc)[:2000], ended_at=timezone.now()
        )
    finally:
        connections.close_all()
        with _lock:
            _threads.pop(run_id, None)


def start_background_run(run: Run) -> str:
    """Reserva el run y lo lanza en un hilo. Devuelve STARTED, ALREADY_RUNNING o BUSY."""
    with _lock:
        alive = sum(1 for thread in _threads.values() if thread.is_alive())
        if alive >= _max_background_runs():
            return BUSY
        if not claim_run(run):
            return ALREADY_RUNNING
        thread = threading.Thread(
            target=_execute, args=(run.pk,), name=f"geoagents-run-{run.pk}", daemon=True
        )
        _threads[run.pk] = thread
        thread.start()
    return STARTED


def wait_for_background_run(run_id: int, timeout: Optional[float] = None) -> bool:
    """Espera a que termine el hilo del run. True si ya no está en marcha."""
    with _lock:
        thread = _threads.get(run_id)
    if thread is None:
        return True
    thread.join(timeout)
    return not thread.is_alive()
