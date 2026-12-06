import time
from typing import Any, Dict, Optional, Tuple

from django.db import connections, router

from .models import Run, RunStep


def _next_step_idx(run: Run) -> int:
    """
    Incrementa Run.step_seq y devuelve el valor nuevo en una sola sentencia.

    UPDATE ... RETURNING es atómico: dos hilos de una oleada paralela nunca
    reciben el mismo idx (con UPDATE + refresh_from_db sí podía pasar).
    """
    conn = connections[router.db_for_write(Run)]
    table = conn.ops.quote_name(Run._meta.db_table)
    pk_col = conn.ops.quote_name(Run._meta.pk.column)
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE {table} SET step_seq = step_seq + 1 WHERE {pk_col} = %s RETURNING step_seq",
            [run.pk],
        )
        row = cur.fetchone()
    if row is None:
        raise Run.DoesNotExist(f"Run {run.pk} no existe")
    return int(row[0])


def log_step(
    run: Run,
    kind: str,
    name: str = "",
    input_json: Optional[Dict[str, Any]] = None,
    output_json: Optional[Dict[str, Any]] = None,
    latency_ms: int = 0,
    error: str = "",
) -> RunStep:
    """
    Registra un paso del run con idx incremental atómico.
    """

    idx = _next_step_idx(run)
    run.step_seq = idx

    step = RunStep.objects.create(
        run=run,
        idx=idx,
        kind=kind,
        name=name,
        input_json=input_json or {},
        output_json=output_json or {},
        latency_ms=int(latency_ms or 0),
        error=error or "",
    )

    return step


def timed(fn, *args, **kwargs) -> Tuple[Any, int]:
    """
    Ejecuta fn y devuelve (resultado, latency_ms)
    """
    t0 = time.perf_counter()
    res = fn(*args, **kwargs)
    dt = (time.perf_counter() - t0) * 1000.0
    return res, int(dt)