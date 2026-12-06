"""
Ejecución de runs en segundo plano.

`POST /api/runs/{id}/execute/?async=true` responde al momento y el cliente
sigue el avance con `GET /api/runs/{id}/progress/`. Quién ejecuta el run lo
decide `AGENTS_RUN_EXECUTOR`:

- `thread` (por defecto): un hilo del propio proceso web. No hace falta nada
  más, pero los hilos mueren con el proceso.
- `worker`: el run queda en cola en la base de datos y lo recoge
  `python manage.py run_worker`, en uno o varios procesos aparte. La cola
  sobrevive a los reinicios del servidor web y no necesita broker.

En ambos modos, un run que se quede en `running` más de
`AGENTS_RUN_STALE_AFTER_S` se da por colgado: el worker lo recoge de nuevo y
en modo `thread` se puede volver a lanzar.
"""
import logging
import threading
from datetime import timedelta
from typing import Dict, Optional

from django.conf import settings
from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Run

logger = logging.getLogger(__name__)

STARTED = "started"
ALREADY_RUNNING = "already_running"
BUSY = "busy"
QUEUED = "queued"

_lock = threading.Lock()
_threads: Dict[int, threading.Thread] = {}


def _max_background_runs() -> int:
    return int(getattr(settings, "AGENTS_ASYNC_MAX_RUNS", 4))


def _stale_after_s() -> int:
    return int(getattr(settings, "AGENTS_RUN_STALE_AFTER_S", 900))


def uses_worker() -> bool:
    return str(getattr(settings, "AGENTS_RUN_EXECUTOR", "thread")).strip().lower() == "worker"


def _not_running(now) -> Q:
    stale_before = now - timedelta(seconds=_stale_after_s())
    return ~Q(status="running") | Q(started_at__lt=stale_before) | Q(started_at__isnull=True)


def enqueue_run(run: Run) -> str:
    """Deja el run en la cola del worker. Devuelve QUEUED o ALREADY_RUNNING."""
    now = timezone.now()
    queued = (
        Run.objects.filter(pk=run.pk)
        .filter(_not_running(now))
        .update(status="queued", enqueued_at=now, started_at=None, ended_at=None, error="")
    )
    if not queued:
        return ALREADY_RUNNING
    run.status, run.enqueued_at, run.started_at, run.ended_at, run.error = (
        "queued", now, None, None, "",
    )
    return QUEUED


def claim_next_queued_run() -> Optional[Run]:
    """
    Reserva el run más antiguo de la cola (o uno encolado que se quedó colgado
    en `running`). `SKIP LOCKED` permite varios workers sin que se pisen.
    """
    now = timezone.now()
    stale_before = now - timedelta(seconds=_stale_after_s())
    with transaction.atomic():
        run = (
            Run.objects.select_for_update(skip_locked=True)
            .filter(enqueued_at__isnull=False)
            .filter(Q(status="queued") | Q(status="running", started_at__lt=stale_before))
            .order_by("enqueued_at", "pk")
            .first()
        )
        if run is None:
            return None
        Run.objects.filter(pk=run.pk).update(
            status="running", started_at=now, ended_at=None, error=""
        )
    return Run.objects.select_related("agent", "user").get(pk=run.pk)


def run_claimed(run_id: int) -> None:
    """Ejecuta un run ya reservado; cualquier error inesperado lo deja en `failed`."""
    from .runner import execute_run

    try:
        run = Run.objects.select_related("agent", "user").get(pk=run_id)
        execute_run(run)
    except Exception as exc:  # execute_run ya captura lo suyo; esto es la red.
        logger.exception("Run %s falló en segundo plano", run_id)
        Run.objects.filter(pk=run_id, status="running").update(
            status="failed", error=str(exc)[:2000], ended_at=timezone.now()
        )


def claim_run(run: Run) -> bool:
    """
    Marca el run como `running` de forma atómica. Devuelve False si ya lo está
    ejecutando otra petición: así un doble clic no lanza el run dos veces.
    """
    now = timezone.now()
    claimed = (
        Run.objects.filter(pk=run.pk)
        .filter(_not_running(now))
        .update(status="running", started_at=now, ended_at=None, error="", enqueued_at=None)
    )
    if claimed:
        run.status, run.started_at, run.ended_at, run.error = "running", now, None, ""
    return bool(claimed)


def active_background_runs() -> int:
    with _lock:
        return sum(1 for thread in _threads.values() if thread.is_alive())


def _execute(run_id: int) -> None:
    try:
        run_claimed(run_id)
    finally:
        connections.close_all()
        with _lock:
            _threads.pop(run_id, None)


def start_background_run(run: Run) -> str:
    """
    Lanza el run en segundo plano: en un hilo (STARTED, o BUSY si no cabe) o en
    la cola del worker (QUEUED). ALREADY_RUNNING si ya está en marcha.
    """
    if uses_worker():
        return enqueue_run(run)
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
