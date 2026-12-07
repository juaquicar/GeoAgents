"""
Postproceso del plan del LLM.

El plan lo decide el planner. Aquí solo se deja ejecutable:

  * se completan args que salen del contexto (bbox y zoom del mapa, puntos de
    un trazado) y capas que el plan dejó sin nombrar o con un nombre inválido
  * se acotan límites, radios y tolerancias
  * se quitan pasos repetidos o sobre capas que no existen

Y hay una red de seguridad: si el plan no trae ningún paso que se pueda
ejecutar, se construye uno por las palabras clave del objetivo. Las palabras
clave nunca añaden, quitan ni sustituyen pasos de un plan utilizable.
"""
from copy import deepcopy

from agents_gis.inference import (
    infer_intersection_layers,
    infer_nearby_layer,
    infer_query_layer,
    infer_network_layer,
)

_LAYER_ARG_TOOLS = {
    "spatial.query_layer", "spatial.nearby", "spatial.network_trace",
    "spatial.route_cost", "spatial.network_service_area",
}


def normalize_plan(
    plan: dict,
    payload: dict | None = None,
    agent_profile: str = "compact",
    gis_layers_catalog: list | None = None,
    execution_context: dict | None = None,
) -> dict:
    payload = payload or {}
    goal = (payload.get("goal") or "").lower()
    map_context = payload.get("map_context") or {}
    trace_context = payload.get("trace_context") or {}
    gis_layers_catalog = gis_layers_catalog or []
    valid_names = {layer.get("name") for layer in gis_layers_catalog}
    bbox = map_context.get("bbox")

    plan = deepcopy(plan)
    steps = []
    seen = set()

    for step in plan.get("steps", []):
        if step.get("type") == "final":
            continue
        if step.get("type") != "tool":
            steps.append(step)
            continue

        name = step.get("name", "")
        args = _inject_map_context(name, step.get("args") or {}, map_context, trace_context)
        args = _inject_gis_inference(name, args, goal, gis_layers_catalog)
        args = _normalize_tool_args(name, args)

        # Un paso sobre una capa que no existe (ni tras la inferencia) no se puede ejecutar.
        if name == "spatial.intersects" and not (
            args.get("source_layer") in valid_names and args.get("target_layer") in valid_names
        ):
            continue
        if name in _LAYER_ARG_TOOLS and args.get("layer") is not None and args.get("layer") not in valid_names:
            continue

        step["args"] = args
        step = _complete_network_step(step, bbox, trace_context)

        signature = _tool_signature(name, step["args"])
        if signature in seen:
            continue
        seen.add(signature)
        steps.append(step)

    if not any(s.get("type") == "tool" and _step_is_usable(s) for s in steps):
        fallback = _fallback_step(goal, map_context, trace_context, agent_profile or "compact", gis_layers_catalog)
        if fallback:
            # Los pasos de tool que había no se podían ejecutar: se sustituyen.
            steps = [s for s in steps if s.get("type") != "tool"] + [fallback]

    plan["steps"] = _remove_redundant_steps(steps)
    return plan


def _tool_signature(name: str, args: dict) -> tuple:
    return name, repr(sorted(args.items())) if isinstance(args, dict) else repr(args)


def _inject_map_context(
    tool_name: str,
    args: dict,
    map_context: dict,
    trace_context: dict | None = None,
) -> dict:
    args = deepcopy(args or {})
    trace_context = trace_context or {}

    bbox = map_context.get("bbox")
    zoom = map_context.get("zoom")

    if tool_name in {
        "spatial.summary",
        "spatial.context_pack",
        "spatial.intersects",
        "spatial.network_trace",
        "spatial.route_cost",
        "spatial.network_service_area",
    }:
        if "bbox" not in args and bbox:
            args["bbox"] = bbox

    if tool_name == "spatial.query_layer":
        # Solo inyectar bbox si el plan no lo omitió intencionalmente.
        # Si hay filtros de atributo y el plan no incluye bbox, respetamos esa decisión
        # (típicamente búsquedas por id que no deben estar acotadas por zona).
        has_filters = bool(args.get("filters"))
        if "bbox" not in args and bbox and not has_filters:
            args["bbox"] = bbox

    if tool_name in {"spatial.summary", "spatial.context_pack"}:
        if "zoom" not in args and zoom is not None:
            args["zoom"] = zoom

    if tool_name in {"spatial.network_trace", "spatial.route_cost"}:
        if "start_point" not in args and trace_context.get("start_point"):
            args["start_point"] = trace_context["start_point"]
        if "end_point" not in args and trace_context.get("end_point"):
            args["end_point"] = trace_context["end_point"]

    return args


def _inject_gis_inference(
    tool_name: str,
    args: dict,
    goal: str,
    gis_layers_catalog: list | None,
) -> dict:
    args = deepcopy(args or {})
    gis_layers_catalog = gis_layers_catalog or []
    valid_layer_names = {layer.get("name") for layer in gis_layers_catalog}

    def _is_valid_layer(name: str | None) -> bool:
        return bool(name) and name in valid_layer_names

    if tool_name == "spatial.intersects":
        inferred = infer_intersection_layers(goal, gis_layers_catalog)
        if not _is_valid_layer(args.get("source_layer")):
            args["source_layer"] = inferred.get("source_layer")
        if not _is_valid_layer(args.get("target_layer")):
            args["target_layer"] = inferred.get("target_layer")

    elif tool_name == "spatial.nearby":
        if not _is_valid_layer(args.get("layer")):
            args["layer"] = infer_nearby_layer(goal, gis_layers_catalog)

    elif tool_name == "spatial.query_layer":
        if not _is_valid_layer(args.get("layer")):
            args["layer"] = infer_query_layer(goal, gis_layers_catalog)

    elif tool_name in {"spatial.network_trace", "spatial.route_cost", "spatial.network_service_area"}:
        if not _is_valid_layer(args.get("layer")):
            args["layer"] = infer_network_layer(goal, gis_layers_catalog)

    return args


def _normalize_tool_args(tool_name: str, args: dict) -> dict:
    args = deepcopy(args or {})

    if tool_name in {"spatial.summary", "spatial.context_pack"}:
        if "per_layer_limit" in args:
            try:
                args["per_layer_limit"] = max(1, min(int(args["per_layer_limit"]), 50))
            except Exception:
                args["per_layer_limit"] = 10

        if "simplify_meters" in args:
            try:
                args["simplify_meters"] = max(0.0, min(float(args["simplify_meters"]), 50.0))
            except Exception:
                args["simplify_meters"] = 0.0

        if args.get("layers") == []:
            args.pop("layers", None)

        if "random_sample" in args:
            args["random_sample"] = bool(args["random_sample"])

        if "include_geom" in args:
            args["include_geom"] = bool(args["include_geom"])

    if tool_name in {"spatial.query_layer", "spatial.nearby", "spatial.intersects"}:
        if "limit" in args:
            try:
                args["limit"] = max(1, min(int(args["limit"]), 200))
            except Exception:
                args["limit"] = 50
        else:
            args["limit"] = 50

        if "offset" in args:
            try:
                args["offset"] = max(0, int(args["offset"]))
            except Exception:
                args["offset"] = 0
        else:
            args["offset"] = 0

        if "simplify_meters" in args:
            try:
                args["simplify_meters"] = max(0.0, min(float(args["simplify_meters"]), 50.0))
            except Exception:
                args["simplify_meters"] = 0.0

        if "include_geom" in args:
            args["include_geom"] = bool(args["include_geom"])

    if tool_name == "spatial.nearby":
        if "radius_m" in args:
            try:
                args["radius_m"] = max(1.0, min(float(args["radius_m"]), 50000.0))
            except Exception:
                args["radius_m"] = 250.0
        else:
            args["radius_m"] = 250.0

    if tool_name in {"spatial.network_trace", "spatial.route_cost"}:
        if "include_geom" in args:
            args["include_geom"] = bool(args["include_geom"])
        else:
            args["include_geom"] = True

        if "max_snap_distance_m" in args:
            try:
                args["max_snap_distance_m"] = max(1.0, min(float(args["max_snap_distance_m"]), 5000.0))
            except Exception:
                args["max_snap_distance_m"] = 250.0
        else:
            args["max_snap_distance_m"] = 250.0

    return args


def _is_valid_lonlat_point(point: dict | None) -> bool:
    return isinstance(point, dict) and point.get("lon") is not None and point.get("lat") is not None


def _has_route_args(args: dict) -> bool:
    return (
        bool(args.get("layer"))
        and _is_valid_lonlat_point(args.get("start_point"))
        and _is_valid_lonlat_point(args.get("end_point"))
    )


# Args sin los que la tool no puede ejecutarse. Una tool que no está aquí se
# da por utilizable: sus args los comprueba ella misma.
_REQUIRED_ARGS_CHECKS = {
    "spatial.intersects": lambda a: bool(a.get("source_layer")) and bool(a.get("target_layer")),
    "spatial.nearby": lambda a: bool(a.get("layer")) and bool(a.get("point")),
    "spatial.query_layer": lambda a: bool(a.get("layer")),
    "spatial.network_trace": _has_route_args,
    "spatial.route_cost": _has_route_args,
    "spatial.network_service_area": lambda a: bool(a.get("layer")) and _is_valid_lonlat_point(a.get("origin_point")),
}

_SERVICE_AREA_PATHS = {
    "data.reachable",
    "data.reachable_segment_count",
    "data.reachable_node_count",
    "data.total_reachable_length_m",
}

_NETWORK_DEFAULTS = {
    "spatial.network_trace": ("A network route joins the two points", {"path": "data.path_found", "equals": True}),
    "spatial.route_cost": ("A network route with a cost can be computed between the two points",
                           {"path": "data.total_cost", "gt": 0}),
    "spatial.network_service_area": ("The network is reachable from the origin",
                                     {"path": "data.reachable", "equals": True}),
}


def _step_is_usable(step: dict) -> bool:
    """Un paso de tool con los args que su tool necesita para ejecutarse."""
    checker = _REQUIRED_ARGS_CHECKS.get(step.get("name"))
    return checker(step.get("args") or {}) if checker else True


def _complete_network_step(step: dict, bbox: dict | None, trace_context: dict) -> dict:
    """
    Deja ejecutable un paso de red que el plan ya trae: sin puntos, la ruta va
    de esquina a esquina de la vista y el área de servicio sale de su centro.
    """
    name = step.get("name")
    if name not in _NETWORK_DEFAULTS:
        return step

    args = step["args"]
    if name == "spatial.network_service_area":
        if not _is_valid_lonlat_point(args.get("origin_point")) and bbox:
            args["origin_point"] = _bbox_center(bbox)
        args.setdefault("include_geom", True)
        args.setdefault("max_snap_distance_m", 250.0)
    elif bbox:
        if not args.get("start_point"):
            args["start_point"] = _bbox_corner_start(bbox)
        if not args.get("end_point"):
            args["end_point"] = _bbox_corner_end(bbox)
    if name != "spatial.network_trace":
        args.setdefault("metric", "cost")

    hypothesis, criteria = _NETWORK_DEFAULTS[name]
    if not (step.get("hypothesis") or "").strip():
        step["hypothesis"] = hypothesis
    existing = step.get("success_criteria") or {}
    # El LLM tiende a inventar paths como "data.area" para el área de servicio.
    if not existing or (name == "spatial.network_service_area" and existing.get("path") not in _SERVICE_AREA_PATHS):
        step["success_criteria"] = dict(criteria)
    return step


def _fallback_step(
    goal: str,
    map_context: dict,
    trace_context: dict,
    profile: str,
    gis_layers_catalog: list,
) -> dict | None:
    """
    Paso por defecto para un plan sin nada ejecutable, según las palabras clave
    del objetivo. None si el objetivo no dice lo bastante o falta contexto.
    """
    bbox = map_context.get("bbox")

    def step(tool: str, args: dict) -> dict:
        new = {"id": "s1", "type": "tool", "name": tool, "args": _normalize_tool_args(tool, args), "required": True}
        if tool in _NETWORK_DEFAULTS:
            new["hypothesis"], new["success_criteria"] = _NETWORK_DEFAULTS[tool][0], dict(_NETWORK_DEFAULTS[tool][1])
            new["can_replan"] = True
        return new

    if _goal_is_intersection(goal):
        inferred = infer_intersection_layers(goal, gis_layers_catalog)
        if inferred.get("source_layer") and inferred.get("target_layer"):
            return step("spatial.intersects", {
                "source_layer": inferred["source_layer"], "target_layer": inferred["target_layer"],
                "limit": 20, **({"bbox": bbox} if bbox else {}),
            })
        return None

    is_route_cost = _goal_is_route_cost(goal)
    if is_route_cost or _goal_is_network_trace(goal):
        layer = infer_network_layer(goal, gis_layers_catalog)
        start = trace_context.get("start_point") or (_bbox_corner_start(bbox) if bbox else None)
        end = trace_context.get("end_point") or (_bbox_corner_end(bbox) if bbox else None)
        if not (layer and start and end):
            return None
        return step("spatial.route_cost" if is_route_cost else "spatial.network_trace", {
            "layer": layer, "start_point": start, "end_point": end,
            **({"metric": "cost"} if is_route_cost else {}), **({"bbox": bbox} if bbox else {}),
        })

    if _goal_is_network_service_area(goal):
        layer = infer_network_layer(goal, gis_layers_catalog)
        if not (layer and bbox):
            return None
        return step("spatial.network_service_area", {
            "layer": layer, "origin_point": _bbox_center(bbox), "metric": "cost",
            "include_geom": True, "max_snap_distance_m": 250.0, "bbox": bbox,
        })

    if _goal_is_nearby(goal):
        layer = infer_nearby_layer(goal, gis_layers_catalog)
        if not (layer and bbox):
            return None
        return step("spatial.nearby", {"layer": layer, "point": _bbox_center(bbox), "radius_m": 250, "limit": 10})

    if _goal_is_layer_exploration(goal):
        layer = infer_query_layer(goal, gis_layers_catalog)
        if not layer:
            return None
        return step("spatial.query_layer", {"layer": layer, "limit": 50, **({"bbox": bbox} if bbox else {})})

    if _goal_is_general_summary(goal) and bbox:
        return step("spatial.context_pack", {
            "bbox": bbox, "zoom": map_context.get("zoom"),
            "profile": "compact" if profile == "compact" else "rich",
        })

    return None


def _remove_redundant_steps(steps: list) -> list:
    """context_pack ya trae los conteos de summary. Deja un único `final` al final."""
    has_context_pack = any(s.get("type") == "tool" and s.get("name") == "spatial.context_pack" for s in steps)
    out = [
        s for s in steps
        if s.get("type") != "final"
        and not (has_context_pack and s.get("type") == "tool" and s.get("name") == "spatial.summary")
    ]
    return out + [{"type": "final"}]


def _goal_is_general_summary(goal: str) -> bool:
    keywords = [
        "resume", "resumen", "analiza", "analizar",
        "qué hay", "que hay", "qué existe",
        "contexto espacial", "trozo de mapa",
        "elementos detectados", "hazme un resumen", "resumir",
    ]
    return any(k in goal for k in keywords)


def _goal_is_nearby(goal: str) -> bool:
    keywords = [
        "cerca", "cercano", "proximidad",
        "alrededor", "nearby", "near",
    ]
    return any(k in goal for k in keywords)


def _goal_is_intersection(goal: str) -> bool:
    keywords = [
        "intersección", "interseccion",
        "intersecta", "intersectan",
        "dentro de", "caen dentro",
        "están dentro", "estan dentro",
        "solapan", "solape",
        "cruzan", "cross", "within", "contains",
    ]
    return any(k in goal for k in keywords)


def _goal_is_layer_exploration(goal: str) -> bool:
    keywords = [
        "explora la capa", "explorar la capa",
        "consulta la capa", "query layer", "ver la capa",
    ]
    return any(k in goal for k in keywords)


def _goal_is_network_trace(goal: str) -> bool:
    g = (goal or "").lower()
    keywords = [
        "traza",
        "trace",
        "conecta",
        "conectar",
        "conectividad",
        "segmentos que conectan",
        "tramos que conectan",
    ]
    return any(k in g for k in keywords)


def _goal_is_network_service_area(goal: str) -> bool:
    g = (goal or "").lower()
    return any(k in g for k in [
        "area de servicio",
        "área de servicio",
        "cobertura de red",
        "área alcanzable",
        "area alcanzable",
        "alcanzable desde",
        "network_service_area",
        "service area",
        "servicearea",
    ])


def _goal_is_route_cost(goal: str) -> bool:
    g = (goal or "").lower()

    has_route = any(k in g for k in [
        "ruta",
        "route",
        "camino",
        "path",
        "trazado",
    ])

    has_cost = any(k in g for k in [
        "coste",
        "costo",
        "cost",
        "métrica",
        "metrica",
        "penalización",
        "penalizacion",
    ])

    return has_route and has_cost


def _bbox_center(bbox: dict | None) -> dict:
    if not bbox:
        return {"lon": 0.0, "lat": 0.0}

    west = _to_float_or_default(bbox.get("west"), 0.0)
    east = _to_float_or_default(bbox.get("east"), 0.0)
    south = _to_float_or_default(bbox.get("south"), 0.0)
    north = _to_float_or_default(bbox.get("north"), 0.0)

    return {
        "lon": (west + east) / 2.0,
        "lat": (south + north) / 2.0,
    }


def _bbox_corner_start(bbox: dict | None) -> dict:
    if not bbox:
        return {"lon": 0.0, "lat": 0.0}
    return {
        "lon": _to_float_or_default(bbox.get("west"), 0.0),
        "lat": _to_float_or_default(bbox.get("south"), 0.0),
    }


def _bbox_corner_end(bbox: dict | None) -> dict:
    if not bbox:
        return {"lon": 0.0, "lat": 0.0}
    return {
        "lon": _to_float_or_default(bbox.get("east"), 0.0),
        "lat": _to_float_or_default(bbox.get("north"), 0.0),
    }


def _to_float_or_default(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
