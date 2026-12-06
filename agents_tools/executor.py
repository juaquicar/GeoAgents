from __future__ import annotations
from typing import Any, Dict, Tuple

from agents_core.steps import log_step, timed
from agents_core.models import Run

from .registry import REGISTRY
from .base import ToolResult


def _is_query_cancelled(exc: BaseException) -> bool:
    """True si PostgreSQL canceló la consulta (SQLSTATE 57014)."""
    seen = 0
    while exc is not None and seen < 5:
        if getattr(exc, "pgcode", None) == "57014":
            return True
        exc = exc.__cause__
        seen += 1
    return False


def invoke_tool(
    *,
    run: Run,
    tool_name: str,
    args: Dict[str, Any],
    user=None,
    timeout_s: float = 0,
) -> Tuple[ToolResult, int]:
    """
    Ejecuta una tool:
    - valida args
    - mide latencia
    - registra RunStep(kind='tool')

    Con timeout_s > 0, las consultas GIS de la tool se cancelan en PostgreSQL
    cuando se agota el plazo.
    """
    from agents_gis.service import step_deadline

    tool = REGISTRY.get(tool_name)

    err = tool.validate(args)
    if err:
        log_step(
            run,
            kind="tool",
            name=tool_name,
            input_json={"args": args},
            output_json={},
            latency_ms=0,
            error=err,
        )
        return ToolResult(ok=False, error=err), 0

    def _call():
        try:
            with step_deadline(timeout_s):
                return tool.invoke(args=args, run=run, user=user)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if _is_query_cancelled(exc):
                # El texto del servidor depende de su idioma (lc_messages);
                # se etiqueta por SQLSTATE para que el runner lo reconozca.
                label = "step timeout exceeded" if timeout_s else "statement timeout"
                error = f"{label}: {error}"
            return ToolResult(ok=False, error=error)

    result, latency_ms = timed(_call)

    log_step(
        run,
        kind="tool",
        name=tool_name,
        input_json={"args": args},
        output_json={"ok": result.ok, "data": result.data, "error": result.error},
        latency_ms=latency_ms,
        error=result.error if not result.ok else "",
    )

    return result, latency_ms