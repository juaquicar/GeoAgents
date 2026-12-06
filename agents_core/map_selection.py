"""
Selección de mapa de un run: qué features resaltar y con qué papel.

El LLM ya no escribe SQL. La selección se saca de los resultados de las tools
(capa + ids + rol) y la consulta que devuelve las geometrías se construye aquí,
con identificadores del catálogo del agente y los ids como parámetros.

Estructura que se guarda en `output_json["map_selection"]`:

    {
      "layers":   [{"layer": "tramos", "role": "result", "ids": ["4", "9"]}],
      "features": [<Feature GeoJSON de apoyo: líneas de conexión, puntos de origen>],
      "truncated": false
    }

Roles: `result` (lo que responde a la pregunta), `source` (de dónde se parte),
`neighbor` (el otro lado de una relación) y `connection` (línea entre ambos).
"""
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_IDS_PER_LAYER = 500
MAX_EXTRA_FEATURES = 200

ROLE_RESULT = "result"
ROLE_SOURCE = "source"
ROLE_NEIGHBOR = "neighbor"
ROLE_CONNECTION = "connection"

# Orden de pintado: el resultado va al final para quedar encima.
_ROLE_ORDER = {ROLE_SOURCE: 0, ROLE_NEIGHBOR: 1, ROLE_CONNECTION: 2, ROLE_RESULT: 3}

_STEP_REF_RE = re.compile(r"\$step:([A-Za-z0-9_\-]+)")


# ── Extracción desde los resultados de las tools ───────────────────────────

def _id_col(catalog_by_name: Dict[str, dict], layer_name: str) -> str:
    return (catalog_by_name.get(layer_name) or {}).get("id_col") or "id"


def _values(rows: Any, key: str) -> List[Any]:
    if not isinstance(rows, list):
        return []
    return [r.get(key) for r in rows if isinstance(r, dict) and r.get(key) is not None]


def _point_feature(point: Any, role: str) -> Optional[dict]:
    if not isinstance(point, dict):
        return None
    try:
        lon, lat = float(point["lon"]), float(point["lat"])
    except (KeyError, TypeError, ValueError):
        return None
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"_feature_type": role},
    }


def _line_feature(lon1, lat1, lon2, lat2) -> Optional[dict]:
    try:
        coords = [[float(lon1), float(lat1)], [float(lon2), float(lat2)]]
    except (TypeError, ValueError):
        return None
    return {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": {"_feature_type": ROLE_CONNECTION},
    }


def _extract(tool: str, data: dict, catalog_by_name: Dict[str, dict]) -> Tuple[list, list]:
    """Devuelve ([(capa, rol, ids)], [features de apoyo]) para el resultado de una tool."""
    entries: List[Tuple[str, str, list]] = []
    extras: List[dict] = []

    def add(layer, role, ids):
        if layer and ids:
            entries.append((layer, role, ids))

    if tool == "spatial.intersects":
        items = data.get("items")
        add(data.get("source_layer"), ROLE_RESULT, _values(items, "source_id"))
        add(data.get("target_layer"), ROLE_NEIGHBOR, _values(items, "target_id"))

    elif tool == "spatial.within_distance":
        add(data.get("source_layer"), ROLE_RESULT, _values(data.get("features"), "fid"))

    elif tool == "spatial.nearest_neighbor":
        pairs = data.get("pairs")
        add(data.get("source_layer"), ROLE_SOURCE, _values(pairs, "src_fid"))
        add(data.get("neighbor_layer"), ROLE_NEIGHBOR, _values(pairs, "nbr_fid"))
        for pair in pairs if isinstance(pairs, list) else []:
            if not isinstance(pair, dict):
                continue
            line = _line_feature(
                pair.get("src_lon"), pair.get("src_lat"), pair.get("nbr_lon"), pair.get("nbr_lat")
            )
            if line:
                extras.append(line)

    elif tool in ("spatial.network_trace", "spatial.route_cost"):
        add(data.get("layer"), ROLE_RESULT, list(data.get("segment_ids") or []))
        if data.get("path_found"):
            for key in ("start_point", "end_point"):
                point = _point_feature(data.get(key), ROLE_SOURCE)
                if point:
                    extras.append(point)

    elif tool == "spatial.network_service_area":
        add(data.get("layer"), ROLE_RESULT, list(data.get("reachable_segment_ids") or []))
        point = _point_feature(data.get("origin_point") or data.get("start_point"), ROLE_SOURCE)
        if point:
            extras.append(point)

    elif tool == "spatial.buffer":
        target = data.get("target_layer")
        add(target, ROLE_RESULT, _values(data.get("items"), _id_col(catalog_by_name, target)))
        source = data.get("source") if isinstance(data.get("source"), dict) else {}
        if source.get("layer") and source.get("id") is not None:
            add(source["layer"], ROLE_SOURCE, [source["id"]])
        else:
            point = _point_feature(source.get("point") or source, ROLE_SOURCE)
            if point:
                extras.append(point)

    elif tool == "spatial.context_pack":
        for key, sub_tool in (("nearby", "spatial.nearby"), ("intersections", "spatial.intersects")):
            for sub in data.get(key) or []:
                if isinstance(sub, dict) and sub.get("ok") and isinstance(sub.get("data"), dict):
                    sub_entries, sub_extras = _extract(sub_tool, sub["data"], catalog_by_name)
                    entries.extend(sub_entries)
                    extras.extend(sub_extras)

    elif isinstance(data.get("items"), list):
        # Tools que devuelven filas de una capa con su columna id original:
        # query_layer, nearby, centroid, count_within, spatial_join, clip...
        layer = data.get("layer") or data.get("source_layer")
        add(layer, ROLE_RESULT, _values(data["items"], _id_col(catalog_by_name, layer)))

    return entries, extras


def _consumed_step_ids(plan: dict) -> set:
    """Ids de pasos cuyo resultado usa otro paso posterior (pasos intermedios)."""
    consumed = set()
    for step in (plan or {}).get("steps") or []:
        if not isinstance(step, dict):
            continue
        for dep in step.get("depends_on") or []:
            consumed.add(str(dep))
        consumed.update(_STEP_REF_RE.findall(json.dumps(step.get("args") or {}, default=str)))
    return consumed


def build_map_selection(
    executed_outputs: List[dict],
    catalog: List[dict],
    plan: Optional[dict] = None,
) -> dict:
    """
    Construye la selección de mapa a partir de los pasos ejecutados.

    Los pasos intermedios (su resultado alimenta a otro paso) pasan de
    `result` a `source`: en "portales cerca de la arqueta 7", la arqueta es el
    origen y los portales el resultado.
    """
    catalog_by_name = {
        layer.get("name"): layer for layer in catalog or [] if isinstance(layer, dict)
    }
    consumed = _consumed_step_ids(plan or {})

    merged: Dict[Tuple[str, str], Dict[str, None]] = {}
    extras: List[dict] = []
    truncated = False

    for step in executed_outputs or []:
        if not isinstance(step, dict) or step.get("type") != "tool" or not step.get("ok"):
            continue
        data = step.get("data")
        if not isinstance(data, dict):
            continue
        intermediate = str(step.get("id")) in consumed
        entries, step_extras = _extract(step.get("name") or "", data, catalog_by_name)
        for layer, role, ids in entries:
            if layer not in catalog_by_name:
                continue
            if intermediate and role == ROLE_RESULT:
                role = ROLE_SOURCE
            bucket = merged.setdefault((layer, role), {})
            for raw in ids:
                if isinstance(raw, (dict, list)) or raw is None:
                    continue
                bucket.setdefault(str(raw), None)
        extras.extend(step_extras)

    # Un id que ya es resultado no se repite con otro papel en la misma capa.
    for (layer, role), bucket in merged.items():
        if role == ROLE_RESULT:
            continue
        result_ids = merged.get((layer, ROLE_RESULT)) or {}
        for fid in list(bucket):
            if fid in result_ids:
                del bucket[fid]

    layers = []
    for (layer, role), bucket in sorted(merged.items(), key=lambda kv: _ROLE_ORDER.get(kv[0][1], 0)):
        ids = list(bucket)
        if not ids:
            continue
        if len(ids) > MAX_IDS_PER_LAYER:
            ids = ids[:MAX_IDS_PER_LAYER]
            truncated = True
        layers.append({"layer": layer, "role": role, "ids": ids})

    if len(extras) > MAX_EXTRA_FEATURES:
        extras = extras[:MAX_EXTRA_FEATURES]
        truncated = True

    return {"layers": layers, "features": extras, "truncated": truncated}


def selection_for_run(run) -> dict:
    """Selección guardada en el run o, en runs antiguos, calculada de sus pasos."""
    output = run.output_json if isinstance(run.output_json, dict) else {}
    stored = output.get("map_selection")
    if isinstance(stored, dict) and isinstance(stored.get("layers"), list):
        return stored
    executed = output.get("executed_outputs") or []
    if not executed and output.get("tool") and isinstance(output.get("data"), dict):
        # Run de tool directa (`tool_call`): su salida es el resultado de la tool.
        executed = [{
            "id": "s1", "type": "tool", "name": output["tool"],
            "ok": bool(output.get("ok")), "data": output["data"],
        }]
    return build_map_selection(
        executed,
        list(getattr(run.agent, "gis_layers_catalog", None) or []),
        output.get("plan") or {},
    )


# ── De la selección a GeoJSON ──────────────────────────────────────────────

def selection_to_features(selection: dict, catalog: List[dict], limit: int) -> Tuple[List[dict], bool]:
    """
    Lee de la BD GIS las geometrías de la selección y devuelve (features, truncado).

    Hay que llamarla con el contexto del agente activo (set_agent_context). Las
    capas se buscan en el catálogo ACTUAL: una capa retirada desde que corrió el
    run ya no se puede leer. Todo el SQL sale del catálogo; los ids viajan como
    parámetros de texto y PostgreSQL los convierte al tipo de la columna, así
    que sirve igual para ids enteros, de texto o uuid y usa su índice.
    """
    from agents_gis.service import (
        geom_to_4326,
        get_layer_srid,
        qualified_table,
        quote_col,
        readonly_gis_cursor,
    )

    catalog_by_name = {
        layer.get("name"): layer for layer in catalog or [] if isinstance(layer, dict)
    }
    features: List[dict] = []
    truncated = bool(selection.get("truncated"))

    for entry in selection.get("layers") or []:
        remaining = limit - len(features)
        if remaining <= 0:
            truncated = True
            break
        layer = catalog_by_name.get(entry.get("layer"))
        ids = [str(i) for i in (entry.get("ids") or []) if i is not None][:MAX_IDS_PER_LAYER]
        if not layer or not layer.get("table") or not ids:
            continue
        if len(ids) > remaining:
            truncated = True

        geom = quote_col(layer.get("geom_col") or "the_geom")
        id_col = quote_col(layer.get("id_col") or "id")
        placeholders = ", ".join(["%s"] * len(ids))
        sql = (
            f"SELECT ST_AsGeoJSON({geom_to_4326(geom, get_layer_srid(layer))}) AS geom_geojson, "
            f"{id_col} AS fid "
            f"FROM {qualified_table(layer)} "
            f"WHERE {id_col} IN ({placeholders}) AND {geom} IS NOT NULL "
            f"LIMIT %s"
        )
        try:
            with readonly_gis_cursor(layer) as cur:
                cur.execute(sql, ids + [remaining])
                rows = cur.fetchall()
        except Exception:
            logger.exception("No se pudo leer la selección de la capa %s", entry.get("layer"))
            continue

        role = entry.get("role") or ROLE_RESULT
        for geom_geojson, fid in rows:
            if not geom_geojson:
                continue
            try:
                geometry = json.loads(geom_geojson)
            except (TypeError, ValueError):
                continue
            features.append({
                "type": "Feature",
                "geometry": geometry,
                "properties": {
                    "fid": fid if isinstance(fid, (str, int, float, bool)) else str(fid),
                    "layer": entry.get("layer"),
                    "_feature_type": role,
                },
            })

    # Las features de apoyo (líneas y puntos) no consumen cupo de la consulta.
    extras = [f for f in selection.get("features") or [] if isinstance(f, dict)]
    features = extras + features
    return features, truncated
