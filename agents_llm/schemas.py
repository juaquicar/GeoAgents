"""
Esquemas JSON de las respuestas del LLM (structured outputs).

Se envían como `response_format={"type": "json_schema", ...}`. El de síntesis
es estricto: el modelo solo puede devolver `{"final_text": "..."}`. El del plan
no puede serlo, porque `args` cambia con cada tool; aun así fija la forma de
cada paso y limita `name` a las tools permitidas del agente, que es donde un
modelo se inventa nombres. La validación de `plan_validation` sigue siendo la
que manda: el esquema reduce los planes malformados, no la sustituye.
"""
from typing import Any, Dict, Iterable

SYNTHESIS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {"final_text": {"type": "string"}},
    "required": ["final_text"],
    "additionalProperties": False,
}


def plan_schema(tool_names: Iterable[str]) -> Dict[str, Any]:
    """Esquema de un plan cuyos pasos solo pueden usar `tool_names`."""
    names = sorted({str(name) for name in tool_names if name})
    name_schema: Dict[str, Any] = {"type": "string"}
    if names:
        name_schema["enum"] = names

    tool_step = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "type": {"type": "string", "enum": ["tool"]},
            "name": name_schema,
            "args": {"type": "object"},
            "depends_on": {"type": "array", "items": {"type": "string"}},
            "required": {"type": "boolean"},
            "on_fail": {"type": "string", "enum": ["abort", "continue"]},
            "can_replan": {"type": "boolean"},
            "hypothesis": {"type": "string"},
            "verification_target": {"type": "string"},
            "success_criteria": {"type": "object"},
            "timeout_s": {"type": "number"},
            "max_retries": {"type": "integer"},
            "retry_backoff_s": {"type": "number"},
        },
        "required": ["type", "name", "args"],
    }
    final_step = {
        "type": "object",
        "properties": {"type": {"type": "string", "enum": ["final"]}},
        "required": ["type"],
    }
    return {
        "type": "object",
        "properties": {
            "steps": {"type": "array", "items": {"anyOf": [tool_step, final_step]}},
        },
        "required": ["steps"],
    }
