import json
from typing import Any, Dict, List, Optional

from agents_tools.introspection import export_tools_catalog
from agents_gis.introspection import export_gis_layers_catalog
from agents_core.heuristics import build_planner_heuristics

from .client import chat_completion_json
from .examples import PLANNER_EXAMPLES
from examples.canonical_plans import CANONICAL_PLANNER_EXAMPLES
from .plan_postprocessor import normalize_plan
from .schemas import plan_schema
from .plan_validation import validate_plan, validate_plan_gis_references

PLANNER_SYSTEM_PROMPT = """
You are the planner of a general-purpose GIS agent framework. Given a goal, return a JSON object with a "steps" array: the tool calls that will gather the evidence needed to answer it. Return only JSON.

## Plan format
- Each step has "type": "tool" or "final". The last step is always {"type": "final"}.
- A tool step has a short unique "id" ("s1", "s2"), a "name" taken only from the Tools section, and "args".
- Optional fields of a tool step:
  - "required": true/false. Use false when the step is not essential.
  - "hypothesis": a verifiable statement in natural language.
  - "verification_target": what exactly the step checks.
  - "success_criteria": one object with "path" and a single operator (equals, gt, gte, lt, lte, exists, non_empty, in), e.g. {"path": "data.items", "non_empty": true}. Use the "verify" hint of the tool when there is one.
  - "depends_on": ids of earlier steps. "on_fail": "abort" or "continue".
  - "timeout_s", "max_retries", "retry_backoff_s".
  - "can_replan": true only when a failure or weak evidence justifies a new plan.
- To use a previous result in args, reference it as "$step:<id>.<path>", e.g. "$step:s1.data.items.0.lon".
- Keep plans short and free of redundant steps. Profile "compact": usually a single tool. "rich": a bit more detail. "investigate": several steps when each one adds evidence.

## Layers and context
- Layer names (layer, source_layer, target_layer, ...) come only from the Layers section. Never invent layers or take them from prior knowledge.
- Filters may only use the filter_fields of that layer. When the layer lists field_values for a field, those are its actual values: use them exactly as written (matching is case-sensitive) and map the user's words to them.
- The agent instructions describe the domain. Use them to map the user's vocabulary (e.g. "parcel", "segment", "stand") to the right layer.
- When a tool takes bbox and map_context.bbox exists, pass it. Pass map_context.zoom when the tool accepts zoom and it helps.

## Choosing the tool (first match wins)
1. Route, path, trace or connection between two points over a network -> spatial.network_trace or spatial.route_cost.
2. Reachable area or service coverage from an origin over a network -> spatial.network_service_area.
3. Elements near a point -> spatial.nearby. Elements within X metres of a layer feature (line, polygon...) -> spatial.buffer with source_layer + source_id.
4. Intersection, overlap or crossing between two layers, or elements contained in another layer -> spatial.intersects.
5. Counts by type or category, distribution, predominance, sum or average of a field -> spatial.aggregate.
6. How many features of one layer fall inside each feature of another ("street lights per park") -> spatial.count_within.
7. Attach attributes of one layer to another by spatial relation ("which district is each tree in") -> spatial.spatial_join.
8. Clip geometries to another layer or feature -> spatial.clip. Free or uncovered area, geometric difference -> spatial.difference.
9. Density per grid cell, heat map -> spatial.grid_stats. Natural groupings, hot spots, dense zones -> spatial.cluster_dbscan.
10. Merge or dissolve geometries grouped by a field -> spatial.dissolve.
11. Centroids or representative points -> spatial.centroid. Outer extent of a set of features -> spatial.convex_hull. Influence zones from points -> spatial.voronoi.
12. Lengths, areas, perimeters -> spatial.measure. Layer-level overlay of two polygon layers (intersect, union, difference) -> spatial.overlay.
13. For each feature, the closest feature of another layer -> spatial.nearest_neighbor. Features within X metres of another layer's features -> spatial.within_distance.
14. Invalid geometries, topological overlaps, layer integrity -> spatial.topology_check.
15. Inventory, listing, specific fields, or a layer mentioned by name -> spatial.query_layer or spatial.summary.
16. Only for a truly generic goal ("what is in this area", "summarise the surroundings") that names no layer, operation or domain term -> spatial.context_pack.

Never use spatial.context_pack when the goal names a layer, asks for a specific operation, asks about a network or graph, or heuristics.initial_tools suggests another tool.
A goal about a network without explicit origin and destination: use spatial.summary for counts and spatial.query_layer to list elements; keep network_trace and route_cost for explicit endpoints.

## Request fields
- heuristics: hints from past runs (initial_tools, fallback_tools, pattern_hints). They are suggestions, not orders.
- execution_context (replanning): steps already run, their results and verifications. Do not repeat steps that succeeded. After a failure or a refuted hypothesis, propose a different strategy with new tools or args. Keep the repaired plan as short as possible.
- session_context: previous turns of the same conversation (goal, ok, final_text, tools_used or tools_tried). Use it to resolve follow-ups ("and those of type X?", "same area"). If the previous turn used a bbox and the new goal gives none, reuse it. If a turn has ok=false, do not repeat its tools with the same args.

The Examples section shows the expected style and structure. Layer names in the examples are placeholders: use the real ones from Layers.
"""

# Criterio de verificación recomendado por tool: va en la línea "verify" del
# catálogo que ve el planner.
TOOL_VERIFY_HINTS: Dict[str, Dict[str, Any]] = {
    "spatial.query_layer": {"path": "data.items", "non_empty": True},
    "spatial.summary": {"path": "data.layers", "non_empty": True},
    "spatial.network_trace": {"path": "data.path_found", "equals": True},
    "spatial.route_cost": {"path": "data.total_cost", "gt": 0},
    "spatial.aggregate": {"path": "data.groups", "non_empty": True},
    "spatial.dissolve": {"path": "data.dissolved_features", "non_empty": True},
    "spatial.count_within": {"path": "data.items", "non_empty": True},
    "spatial.spatial_join": {"path": "data.items", "non_empty": True},
    "spatial.clip": {"path": "data.items", "non_empty": True},
    "spatial.difference": {"path": "data.difference_area_m2", "gt": 0},
    "spatial.grid_stats": {"path": "data.cells", "non_empty": True},
    "spatial.cluster_dbscan": {"path": "data.cluster_count", "gt": 0},
    "spatial.centroid": {"path": "data.items", "non_empty": True},
    "spatial.convex_hull": {"path": "data.hull_area_m2", "gt": 0},
    "spatial.voronoi": {"path": "data.polygon_count", "gt": 0},
    "spatial.measure": {"path": "data.totals", "non_empty": True},
    "spatial.overlay": {"path": "data.is_empty", "equals": False},
    "spatial.nearest_neighbor": {"path": "data.pair_count", "gt": 0},
    "spatial.within_distance": {"path": "data.total_within_distance", "gt": 0},
    "spatial.topology_check": {"path": "data.is_topologically_clean", "equals": True},
}

# Avisos que no se deducen del esquema de la tool.
TOOL_PLANNER_NOTES: Dict[str, str] = {
    "spatial.query_layer": (
        "Results are in data.items (not data.features); every item has lon and lat (centroid): "
        "use them for coordinates, never table fields. bbox is optional: omit it when looking up "
        "by id or attribute. Filter values are scalars or lists of scalars; operator objects "
        'like {"gt": 5} are not supported.'
    ),
    "spatial.buffer": (
        "source_point and source_layer+source_id are mutually exclusive: a point source uses "
        "source_point, a layer feature uses source_layer+source_id."
    ),
    "spatial.route_cost": (
        'The cost is in data.total_cost (there is no data.cost). {"path": "data.path_found", '
        '"equals": true} also verifies that a route exists.'
    ),
    "spatial.summary": "Verify with data.layers, not data.count_total.",
    "spatial.measure": 'With group_by, verify with {"path": "data.groups", "non_empty": true}.',
    "spatial.voronoi": "Point layers only.",
    "spatial.cluster_dbscan": "cluster_id -1 means noise; cluster_count counts real clusters.",
    "spatial.count_within": "source_layer is the container (polygons); target_layer is what gets counted.",
    "spatial.overlay": "Pass bbox to bound the computation.",
    "spatial.topology_check": "check_overlaps=true is expensive on large layers: use it with bbox.",
}

_BBOX_KEYS = {"west", "south", "east", "north"}
_POINT_KEYS = {"lon", "lat"}
# Campos de un step de ejemplo que solo repiten el valor por defecto.
_EXAMPLE_DEFAULTS = {"depends_on": [], "timeout_s": 0, "max_retries": 0, "retry_backoff_s": 0}


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _arg_type(schema: Dict[str, Any]) -> str:
    """Tipo de un argumento en una línea: 'bbox', '[string]', 'a|b', '{field*: string}'..."""
    if not isinstance(schema, dict):
        return "any"
    if schema.get("enum"):
        return "|".join(str(v) for v in schema["enum"])
    kind = schema.get("type") or "any"
    if isinstance(kind, list):
        kind = "|".join(kind)
    if kind == "array":
        return f"[{_arg_type(schema.get('items') or {})}]"
    props = schema.get("properties") or {}
    if kind == "object" and props:
        if set(props) == _BBOX_KEYS:
            return "bbox"
        if set(props) == _POINT_KEYS:
            return "point"
        required = set(schema.get("required") or [])
        inner = ", ".join(
            f"{name}{'*' if name in required else ''}: {_arg_type(sub)}"
            for name, sub in props.items()
        )
        return "{" + inner + "}"
    return kind


def render_tools_catalog(tools_catalog: List[Dict[str, Any]]) -> str:
    """
    Catálogo de tools como texto: una línea por argumento en vez del JSON
    Schema completo, que repetía la definición de bbox en cada tool.
    """
    blocks = []
    for tool in tools_catalog:
        name = tool.get("name", "")
        lines = [f"### {name}", (tool.get("description") or "").strip()]
        schema = tool.get("input_schema") or {}
        required = set(schema.get("required") or [])
        for arg, sub in (schema.get("properties") or {}).items():
            line = f"- {arg}{'*' if arg in required else ''} ({_arg_type(sub)})"
            description = (sub.get("description") or "").strip() if isinstance(sub, dict) else ""
            lines.append(f"{line}: {description}" if description else line)
        if name in TOOL_PLANNER_NOTES:
            lines.append(f"note: {TOOL_PLANNER_NOTES[name]}")
        if name in TOOL_VERIFY_HINTS:
            lines.append(f"verify: {_compact_json(TOOL_VERIFY_HINTS[name])}")
        blocks.append("\n".join(line for line in lines if line))
    return "\n\n".join(blocks)


def render_layers_catalog(layers: List[Dict[str, Any]]) -> str:
    keys = ("name", "id_col", "geometry_kind", "fields", "filter_fields", "field_values")
    return "\n".join(
        _compact_json({k: layer[k] for k in keys if layer.get(k) not in (None, "", [])})
        for layer in layers
    )


def render_examples(examples: List[Dict[str, Any]]) -> str:
    lines = []
    for example in examples:
        steps = [
            {k: v for k, v in step.items() if _EXAMPLE_DEFAULTS.get(k, object()) != v}
            for step in example.get("output", {}).get("steps", [])
        ]
        goal = example.get("input", {}).get("goal", "")
        lines.append(_compact_json({"goal": goal, "plan": {"steps": steps}}))
    return "\n".join(lines)


def build_planner_system_prompt(run) -> str:
    """
    Reglas del planner más todo lo que no cambia entre peticiones del mismo
    agente: tools, ejemplos, capas e instrucciones del agente. Al ir en el
    prompt de sistema, los proveedores lo cachean entero.
    """
    agent = run.agent
    allowlist = getattr(agent, "tool_allowlist", []) or []
    examples = filter_planner_examples_by_allowlist(
        PLANNER_EXAMPLES + CANONICAL_PLANNER_EXAMPLES, allowlist
    )
    sections = [
        PLANNER_SYSTEM_PROMPT.strip(),
        "## Tools\n`*` marks a required argument. bbox = {west, south, east, north} in WGS84. "
        "point = {lon, lat}.\n\n" + render_tools_catalog(export_tools_catalog(allowlist)),
        "## Examples\nAll examples assume map_context = "
        '{"bbox":{"west":-6.06,"south":37.32,"east":-6.05,"north":37.33},"zoom":18}.\n'
        + render_examples(examples),
        "## Layers\n"
        + render_layers_catalog(export_gis_layers_catalog(compact_for_planner=True)),
        "## Agent\n"
        + _compact_json(
            {
                "name": agent.name,
                "profile": getattr(agent, "profile", "compact"),
                "instructions": agent.system_prompt,
            }
        ),
    ]
    return "\n\n".join(sections)


def filter_planner_examples_by_allowlist(examples, allowlist):
    allowed = set(allowlist or [])
    if not allowed:
        return examples

    out = []
    for ex in examples:
        steps = ex.get("output", {}).get("steps", [])
        ok = True
        for step in steps:
            if step.get("type") == "tool" and step.get("name") not in allowed:
                ok = False
                break
        if ok:
            out.append(ex)
    return out


def _build_session_context(run) -> Optional[List[Dict[str, Any]]]:
    """
    Recupera los últimos runs de la misma sesión (excluyendo el actual)
    y devuelve un resumen condensado para el planner.
    Incluye tanto runs exitosos como fallidos para que el planner evite
    repetir estrategias que ya fallaron en la misma conversación.
    """
    session_id = getattr(run, "session_id", "") or ""
    if not session_id:
        return None

    try:
        from agents_core.models import Run as RunModel
        previous = (
            RunModel.objects.filter(
                agent=run.agent,
                session_id=session_id,
                status__in=["succeeded", "failed"],
            )
            .exclude(pk=run.pk)
            .order_by("-created_at")[:5]
        )
        history = []
        for prev in reversed(list(previous)):
            succeeded = prev.status == "succeeded"
            entry: Dict[str, Any] = {
                "run_id": prev.pk,
                "goal": (prev.input_json or {}).get("goal", ""),
                "ok": succeeded,
            }
            out = prev.output_json or {}
            executed = out.get("executed_outputs", [])
            if succeeded:
                entry["final_text"] = (prev.final_text or "")[:500]
                tools_used = [
                    s.get("name") for s in executed
                    if s.get("type") == "tool" and s.get("ok")
                ]
                if tools_used:
                    entry["tools_used"] = tools_used
            else:
                tools_tried = [
                    s.get("name") for s in executed
                    if s.get("type") == "tool"
                ]
                if tools_tried:
                    entry["tools_tried"] = tools_tried
                error = (prev.error or "").strip()
                if error:
                    entry["error"] = error[:200]
            history.append(entry)
        return history if history else None
    except Exception:
        return None


def build_planner_user_prompt(
    run,
    payload: Dict[str, Any],
    execution_context: Optional[Dict[str, Any]] = None,
) -> str:
    """Lo propio de cada petición; lo estable va en build_planner_system_prompt."""
    extra: Dict[str, Any] = {
        "heuristics": build_planner_heuristics(run, payload),
        "map_context": payload.get("map_context", {}),
    }

    session_context = _build_session_context(run)
    if session_context:
        extra["session_context"] = session_context

    if execution_context:
        extra["execution_context"] = execution_context

    extra["goal"] = payload.get("goal", "")

    # JSON compacto: la indentación no aporta nada al modelo y son tokens.
    return _compact_json(extra)


def _normalize_success_criteria(criteria: Any) -> Dict[str, Any]:
    if criteria is None:
        return {}

    if not isinstance(criteria, dict):
        raise ValueError("Planner success_criteria must be an object")

    normalized = dict(criteria)

    path = normalized.get("path")
    if path is not None and not isinstance(path, str):
        raise ValueError("Planner success_criteria.path must be a string")

    supported_ops = {
        "equals",
        "gt",
        "gte",
        "lt",
        "lte",
        "exists",
        "non_empty",
        "in",
    }
    present_ops = [op for op in supported_ops if op in normalized]
    if normalized and not path:
        raise ValueError("Planner success_criteria requires path when operators are present")
    if len(present_ops) > 1:
        raise ValueError("Planner success_criteria supports only one operator per step")

    return normalized



def plan_run(
    run,
    payload: Dict[str, Any],
    execution_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    user_prompt = build_planner_user_prompt(
        run,
        payload,
        execution_context=execution_context,
    )

    raw_result = chat_completion_json(
        system_prompt=build_planner_system_prompt(run),
        user_prompt=user_prompt,
        temperature=0.1,
        json_schema=plan_schema(getattr(run.agent, "tool_allowlist", None) or []),
        schema_name="plan",
    )

    validated_result = validate_plan(raw_result)
    gis_layers_catalog = export_gis_layers_catalog()

    normalized_result = normalize_plan(
        validated_result,
        payload=payload,
        agent_profile=getattr(run.agent, "profile", "compact"),
        gis_layers_catalog=gis_layers_catalog,
        execution_context=execution_context,
    )

    normalized_result = validate_plan(normalized_result)

    allowed = set(getattr(run.agent, "tool_allowlist", []) or [])
    for i, step in enumerate(normalized_result.get("steps", [])):
        if step.get("type") == "tool":
            name = step.get("name")
            if allowed and name not in allowed:
                raise ValueError(
                    f"Planner proposed a non-allowed tool at step {i}: {name}"
                )

    normalized_result = validate_plan_gis_references(
        normalized_result,
        gis_layers_catalog,
    )

    return {
        "steps": normalized_result.get("steps", []),
        "_meta": {
            "raw_plan": raw_result,
            "validated_plan": validated_result,
            "normalized_plan": normalized_result,
            "execution_context": execution_context or {},
        },
    }