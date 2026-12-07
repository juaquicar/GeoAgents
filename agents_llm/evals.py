"""
Evaluación del planner: casos con un objetivo y lo que se espera del plan.

Sirve para medir antes y después de tocar el prompt del planner, cambiar de
modelo o recortar el catálogo de tools. Cada caso se planifica con el LLM real
(`plan_run`) y el plan resultante se puntúa con comprobaciones deterministas;
no se ejecuta ninguna tool.

Formato del fichero de casos (ver evals/planner_cases.json):

    {
      "catalog": [ ...capas en el formato de Agent.gis_layers_catalog... ],
      "tool_allowlist": ["spatial.nearby", ...],   # opcional: todas las tools
      "profile": "compact",                        # opcional
      "cases": [
        {
          "id": "nearby-portales",
          "goal": "¿Qué portales hay a 100 m del punto?",
          "map_context": {"bbox": {...}, "zoom": 17},
          "expect": {
            "tools": ["spatial.nearby"],          # secuencia exacta de tools
            "tools_include": ["spatial.nearby"],  # deben aparecer (cualquier orden)
            "tools_forbid": ["spatial.summary"],  # no deben aparecer
            "layers": ["portales"],               # capas que deben usarse
            "max_tool_steps": 2,
            "args": [{"tool": "spatial.nearby", "path": "radius_m", "equals": 100}]
          }
        }
      ]
    }

En `args`, `path` es una ruta con puntos dentro de los args de la primera
llamada a esa tool, y admite `equals`, `min`, `max` y `exists`.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

_MISSING = object()


# ── Puntuación (determinista, sin LLM) ─────────────────────────────────────

def plan_tool_steps(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        step for step in (plan or {}).get("steps") or []
        if isinstance(step, dict) and step.get("type") == "tool"
    ]


def _layers_in(value: Any, under_layer_key: bool = False) -> set:
    """Nombres de capa usados en unos args: valores bajo claves que contienen 'layer'."""
    found = set()
    if isinstance(value, dict):
        for key, sub in value.items():
            found |= _layers_in(sub, under_layer_key or "layer" in str(key).lower())
    elif isinstance(value, list):
        for sub in value:
            found |= _layers_in(sub, under_layer_key)
    elif under_layer_key and isinstance(value, str) and not value.startswith("$step:"):
        found.add(value)
    return found


def _scalars_in(value: Any) -> set:
    """Todos los valores escalares que aparecen en unos args, a cualquier nivel."""
    if isinstance(value, dict):
        return set().union(*(_scalars_in(sub) for sub in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_scalars_in(sub) for sub in value)) if value else set()
    return {value} if isinstance(value, (str, int, float)) and not isinstance(value, bool) else set()


def _dig(value: Any, path: str) -> Any:
    for part in str(path).split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return _MISSING
    return value


def _check_arg(steps: List[Dict[str, Any]], check: Dict[str, Any]) -> Optional[str]:
    tool, path = check.get("tool"), check.get("path", "")
    step = next((s for s in steps if s.get("name") == tool), None)
    if step is None:
        return f"args: no hay ninguna llamada a {tool}"
    value = _dig(step.get("args") or {}, path)
    label = f"{tool}.{path}"
    if check.get("exists") is False:
        return None if value is _MISSING else f"args: {label} no debería estar"
    if value is _MISSING:
        return f"args: falta {label}"
    if "equals" in check and value != check["equals"]:
        return f"args: {label} = {value!r}, se esperaba {check['equals']!r}"
    for bound, bad in (("min", lambda v, b: v < b), ("max", lambda v, b: v > b)):
        if bound in check:
            try:
                if bad(float(value), float(check[bound])):
                    return f"args: {label} = {value!r} fuera de {bound} {check[bound]!r}"
            except (TypeError, ValueError):
                return f"args: {label} = {value!r} no es numérico"
    return None


def score_plan(plan: Dict[str, Any], expect: Dict[str, Any]) -> List[str]:
    """Devuelve la lista de fallos del plan frente a lo esperado (vacía = pasa)."""
    steps = plan_tool_steps(plan)
    tools = [step.get("name") for step in steps]
    failures: List[str] = []

    if "tools" in expect and tools != list(expect["tools"]):
        failures.append(f"tools: {tools}, se esperaba {list(expect['tools'])}")
    missing = [t for t in expect.get("tools_include") or [] if t not in tools]
    if missing:
        failures.append(f"tools: faltan {missing} (plan: {tools})")
    forbidden = [t for t in expect.get("tools_forbid") or [] if t in tools]
    if forbidden:
        failures.append(f"tools: no debía usar {forbidden}")
    if "max_tool_steps" in expect and len(tools) > int(expect["max_tool_steps"]):
        failures.append(f"pasos: {len(tools)} tools, máximo {expect['max_tool_steps']}")
    if "min_tool_steps" in expect and len(tools) < int(expect["min_tool_steps"]):
        failures.append(f"pasos: {len(tools)} tools, mínimo {expect['min_tool_steps']}")

    if expect.get("layers"):
        used = set()
        for step in steps:
            used |= _layers_in(step.get("args") or {})
        missing_layers = [layer for layer in expect["layers"] if layer not in used]
        if missing_layers:
            failures.append(f"capas: faltan {missing_layers} (usadas: {sorted(used)})")

    if expect.get("layers_forbid"):
        used = set()
        for step in steps:
            used |= _layers_in(step.get("args") or {})
        wrong_layers = [layer for layer in expect["layers_forbid"] if layer in used]
        if wrong_layers:
            failures.append(f"capas: no debía usar {wrong_layers}")

    if expect.get("values"):
        present = set()
        for step in steps:
            present |= _scalars_in(step.get("args") or {})
        missing_values = [v for v in expect["values"] if v not in present]
        if missing_values:
            failures.append(f"args: ningún paso usa los valores {missing_values}")

    for check in expect.get("args") or []:
        failure = _check_arg(steps, check)
        if failure:
            failures.append(failure)

    return failures


def summarize(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    latencies = sorted(r["latency_ms"] for r in results)
    return {
        "cases": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "errors": sum(1 for r in results if r.get("error")),
        "latency_ms_avg": int(sum(latencies) / total) if total else 0,
        "latency_ms_max": latencies[-1] if latencies else 0,
        "prompt_tokens": sum(r["usage"].get("prompt_tokens", 0) for r in results),
        "completion_tokens": sum(r["usage"].get("completion_tokens", 0) for r in results),
        "cached_tokens": sum(r["usage"].get("cached_tokens", 0) for r in results),
    }


# ── Ejecución ──────────────────────────────────────────────────────────────

def load_suite(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        suite = json.load(fh)
    if not isinstance(suite.get("cases"), list) or not suite["cases"]:
        raise ValueError("El fichero de casos no tiene 'cases'.")
    seen = set()
    for case in suite["cases"]:
        if not case.get("id") or not case.get("goal"):
            raise ValueError("Cada caso necesita 'id' y 'goal'.")
        if case["id"] in seen:
            raise ValueError(f"Caso repetido: {case['id']}")
        seen.add(case["id"])
    return suite


def run_case(case: Dict[str, Any], agent) -> Dict[str, Any]:
    """Planifica un caso con el LLM y lo puntúa. No ejecuta tools ni guarda nada."""
    from agents_core.models import Run
    from agents_gis.context import _current_agent, set_agent_context
    from .client import collect_llm_usage, summarize_llm_usage
    from .planner import plan_run

    payload = {"goal": case["goal"], "map_context": case.get("map_context") or {}}
    run = Run(agent=agent, input_json=payload)
    plan, error = {}, ""
    token = set_agent_context(agent)
    started = time.perf_counter()
    try:
        with collect_llm_usage() as calls:
            try:
                plan = plan_run(run, payload)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
    finally:
        _current_agent.reset(token)
    latency_ms = int((time.perf_counter() - started) * 1000)

    failures = [f"plan inválido: {error}"] if error else score_plan(plan, case.get("expect") or {})
    return {
        "id": case["id"],
        "goal": case["goal"],
        "passed": not failures,
        "failures": failures,
        "error": error,
        "tools": [step.get("name") for step in plan_tool_steps(plan)],
        # Plan final y el que devolvió el LLM antes de normalizar: si difieren,
        # el fallo puede estar en la normalización y no en el modelo.
        "plan": plan.get("steps") or [],
        "raw_plan": ((plan.get("_meta") or {}).get("raw_plan") or {}).get("steps") or [],
        "latency_ms": latency_ms,
        "usage": summarize_llm_usage(calls),
    }


def run_suite(suite: Dict[str, Any], only: Optional[List[str]] = None, repeat: int = 1,
              on_result=None, workers: int = 1) -> Dict[str, Any]:
    """
    Ejecuta la suite con un agente temporal que no se guarda en la base de datos.
    Con `workers` > 1 los casos se planifican en paralelo (los resultados salen
    en el orden de la suite).
    """
    from agents_core.models import Agent
    from agents_tools.registry import REGISTRY

    allowlist = suite.get("tool_allowlist")
    if not allowlist:
        allowlist = [tool.name for tool in REGISTRY.list()]
    agent = Agent(
        name=suite.get("agent_name") or "planner-evals",
        system_prompt=suite.get("system_prompt") or "Eres un agente espacial analítico.",
        profile=suite.get("profile") or "compact",
        tool_allowlist=list(allowlist),
        gis_layers_catalog=list(suite.get("catalog") or []),
        is_active=True,
    )

    cases = [c for c in suite["cases"] if not only or c["id"] in only]
    jobs = []
    for case in cases:
        case_agent = agent
        if case.get("profile") and case["profile"] != agent.profile:
            case_agent = Agent(
                name=agent.name, system_prompt=agent.system_prompt, profile=case["profile"],
                tool_allowlist=agent.tool_allowlist, gis_layers_catalog=agent.gis_layers_catalog,
                is_active=True,
            )
        jobs.extend((case, case_agent, attempt + 1) for attempt in range(max(1, repeat)))

    def run_job(job):
        case, case_agent, attempt = job
        result = run_case(case, case_agent)
        result["attempt"] = attempt
        return result

    results = []
    if workers <= 1:
        for job in jobs:
            results.append(run_job(job))
            if on_result:
                on_result(results[-1])
    else:
        from concurrent.futures import ThreadPoolExecutor
        from contextvars import copy_context
        from django.db import connections

        def in_thread(job, context):
            # Cada hilo lleva una copia del contexto: la configuración del LLM
            # en uso viaja con él y el agente y el uso de tokens no se mezclan.
            try:
                return context.run(run_job, job)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(in_thread, jobs, [copy_context() for _ in jobs]):
                results.append(result)
                if on_result:
                    on_result(result)
    return {"summary": summarize(results), "results": results}
