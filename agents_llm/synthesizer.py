from __future__ import annotations

from typing import Any, Dict, List
import json

from .client import chat_completion_json, chat_completion_text
from .schemas import SYNTHESIS_SCHEMA


SYNTHESIZER_SYSTEM_PROMPT = """
You are the results analyst of a GIS agent framework. Write a clear, useful final answer based strictly on the evidence provided.

General rules:
- Do not invent data: no layers, entities, distances, areas, lengths or counts that are not in the structured facts.
- Do not make geometric inferences that the tools did not demonstrate. Do not say a geometry is "on the boundary", "partially inside" or "fully contained" unless the data shows it. If a topological relation is not demonstrated, say so.
- If a tool did not run, do not state conclusions that depend on it.
- count_total > 0 means matching elements exist; count_total = 0 means that query found none.
- Use clear, careful geospatial language. Accuracy comes before style.
- Language: write final_text in the language named by answer_language. If it is "auto", use the language of the goal.

Rules per tool:
- spatial.intersects: say "an intersection was detected between X and Y". Do not claim containment. intersection_geom_type = POINT is a point intersection, not a shared location.
- spatial.nearby: talk about proximity and distances; mention the closest element and its distance when available.
- spatial.query_layer: describe the query: layer, total elements and sample names or ids.
- spatial.summary: counts per layer and geometry types found.
- spatial.context_pack: general spatial context only, no specific topological conclusions.
- spatial.network_trace: if path_found = false, say no route was found and give the technical reason when present.
- spatial.route_cost: with a route, give total cost, length and number of segments; without one, say so and why.
- spatial.aggregate: distribution by group: dominant group, number of groups, grouping fields.
- spatial.buffer: elements inside the radius: radius, source (point or layer feature), total and the closest one.
- spatial.dissolve: resulting groups: layer, dissolve field, number of groups, merged area of the main ones.
- spatial.centroid: layer, total elements and sample coordinates.
- spatial.count_within: how many target_layer elements fall in each source_layer feature; mention the ones with most.
- spatial.spatial_join: which attributes were attached and from which layer, the join_type and any features without a match.
- spatial.clip: how many features were clipped and the resulting areas or lengths.
- spatial.difference: original area, remaining area and how many features were subtracted.
- spatial.grid_stats: cells with the highest concentration, cell size and number of non-empty cells.
- spatial.cluster_dbscan: number of clusters, the largest one and the outliers, with the eps_m and min_points used.

Verification:
- verification_summary takes priority over any free interpretation.
- A "refuted" hypothesis is not a confirmed finding. Say explicitly when one is "inconclusive". A "verified" one can be used as evidence.
- Do not say there are no intersections unless spatial.intersects ran and count_total is 0.

Profile:
- "compact": brief and direct, a single section.
- "rich": some more detail and context.
- "investigate": a more analytical and thorough conclusion, still based on evidence.
- For "rich" and "investigate" prefer: a one or two sentence summary, the main findings as a list, and a conclusion.

If session_context is present it holds earlier successful turns of the conversation (goal, final_text). Use it for continuity on follow-up questions without repeating its content.

Return exactly this JSON and nothing else:
{"final_text": "..."}
"""

_LANGUAGE_NAMES = {
    "es": "Spanish", "en": "English", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "ca": "Catalan", "gl": "Galician", "eu": "Basque", "nl": "Dutch",
}


def answer_language(requested: str = "") -> str:
    """
    Idioma de la respuesta: el pedido en el run, o AGENTS_RESPONSE_LANGUAGE.
    Acepta un código ("es", "en-GB") o un nombre; "auto" sigue el idioma del
    objetivo.
    """
    from django.conf import settings as dj_settings

    value = (requested or getattr(dj_settings, "AGENTS_RESPONSE_LANGUAGE", "") or "auto").strip()
    if value.lower() == "auto":
        return "auto"
    return _LANGUAGE_NAMES.get(value.lower().replace("_", "-").split("-")[0], value)


def _safe_get(data: Any, path: List[Any], default=None):
    cur = data
    for key in path:
        try:
            if isinstance(cur, list) and isinstance(key, int):
                cur = cur[key]
            elif isinstance(cur, dict):
                cur = cur.get(key)
            else:
                return default
        except Exception:
            return default
        if cur is None:
            return default
    return cur


def _facts_from_spatial_summary(data: Dict[str, Any]) -> List[str]:
    facts = []
    layers = data.get("layers", []) or []

    facts.append(
        f"spatial.summary queried {len(layers)} layers in the analyzed bbox."
    )

    for layer in layers:
        name = layer.get("name", "")
        count = layer.get("count", 0)
        facts.append(f"Layer '{name}' contains {count} features within the bbox.")

        geom_types = layer.get("geom_types", []) or []
        for gt in geom_types:
            geom_type = gt.get("geom_type")
            n = gt.get("n")
            if geom_type is not None and n is not None:
                facts.append(f"'{name}' has {n} geometries of type {geom_type}.")

    return facts


def _facts_from_context_pack(data: Dict[str, Any]) -> List[str]:
    facts = []
    executive = data.get("executive_summary", {}) or {}
    highlights = data.get("highlights", []) or []

    if executive:
        facts.append(
            f"spatial.context_pack detected {executive.get('total_features_detected', 0)} features in total."
        )
        facts.append(
            f"{executive.get('total_layers_consulted', 0)} layers were queried and {executive.get('non_empty_layers', 0)} contained features."
        )

    for h in highlights[:5]:
        facts.append(f"Highlight: {h}")

    return facts


def _facts_from_intersects(data: Dict[str, Any]) -> List[str]:
    facts = []
    count_total = data.get("count_total", 0)
    source_layer = data.get("source_layer", "")
    target_layer = data.get("target_layer", "")

    facts.append(
        f"spatial.intersects found {count_total} intersections between '{source_layer}' and '{target_layer}'."
    )

    items = data.get("items", []) or []
    for item in items[:10]:
        source_name = item.get("source_name") or item.get("source_label") or item.get("left_name") or item.get("source_id")
        target_name = item.get("target_name") or item.get("target_label") or item.get("right_name") or item.get("target_id")
        geom_type = item.get("intersection_geom_type") or item.get("geom_type") or item.get("geometry_type")
        if source_name and target_name:
            if geom_type:
                facts.append(
                    f"Intersection detected between '{source_name}' and '{target_name}' with resulting geometry {geom_type}."
                )
            else:
                facts.append(
                    f"Intersection detected between '{source_name}' and '{target_name}'."
                )

    return facts


def _facts_from_nearby(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    point = data.get("point", {}) or {}
    radius_m = data.get("radius_m")
    count_total = data.get("count_total")
    if count_total is None:
        count_total = data.get("count")
    items = data.get("items") or data.get("features") or data.get("results") or []
    if count_total is None:
        count_total = len(items)

    radio_str = f" (radius {radius_m} m)" if radius_m is not None else ""
    facts.append(
        f"spatial.nearby found {count_total} features in layer '{layer}'{radio_str} "
        f"around point ({point.get('lon')}, {point.get('lat')})."
    )

    if items:
        closest = items[0]
        closest_name = closest.get("name") or closest.get("label") or str(closest.get("id", ""))
        closest_dist = closest.get("distance_m")
        if closest_dist is not None:
            facts.append(f"Closest feature: '{closest_name}' at {closest_dist:.1f} m.")

    for item in items[1:5]:
        name = item.get("name") or item.get("label") or str(item.get("id", ""))
        distance_m = item.get("distance_m")
        if distance_m is not None:
            facts.append(f"Nearby feature '{name}' at {distance_m:.1f} m.")
        else:
            facts.append(f"Nearby feature '{name}'.")

    return facts


def _facts_from_query_layer(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    items = data.get("items") or data.get("features") or data.get("results") or []
    count_total = data.get("count_total")
    if count_total is None:
        count_total = data.get("count")
    if count_total is None:
        count_total = len(items)

    facts.append(
        f"spatial.query_layer returned {count_total} features from layer '{layer}'."
    )

    for item in items[:5]:
        name = item.get("name") or item.get("label") or str(item.get("id", ""))
        geom_type = item.get("geom_type") or item.get("geometry_type")
        lon = item.get("lon")
        lat = item.get("lat")
        length_m = item.get("length_m")
        area_m2 = item.get("area_m2")

        parts = [f"Feature '{name}'"]
        if geom_type:
            parts.append(f"type {geom_type}")
        if lon is not None and lat is not None:
            parts.append(f"at ({lon:.5f}, {lat:.5f})")
        if length_m and float(length_m) > 0:
            parts.append(f"length {float(length_m):.1f} m")
        if area_m2 and float(area_m2) > 0:
            parts.append(f"area {float(area_m2):.1f} m²")
        facts.append(", ".join(parts) + ".")

    return facts


def _facts_from_network_trace(data: Dict[str, Any]) -> List[str]:
    facts = []

    path_found = bool(
        data.get("path_found")
        or data.get("ok_path")
        or len(data.get("segments", []) or data.get("features", []) or []) > 0
    )
    reason = data.get("reason") or data.get("status_reason")
    node_count = data.get("node_count")
    total_length_m = data.get("total_length_m") or data.get("length_m")
    start_snap_distance_m = data.get("start_snap_distance_m") or data.get("start_snap_m")
    end_snap_distance_m = data.get("end_snap_distance_m") or data.get("end_snap_m")

    if path_found:
        facts.append("spatial.network_trace found a valid route.")
    else:
        facts.append("spatial.network_trace did not find a valid route.")

    if reason:
        facts.append(f"Technical reason reported by spatial.network_trace: {reason}.")

    if node_count is not None:
        facts.append(f"The network node count was {node_count}.")

    if total_length_m is not None:
        facts.append(f"The estimated total route length is {total_length_m} meters.")

    if start_snap_distance_m is not None:
        facts.append(f"The start snap distance was {start_snap_distance_m} meters.")

    if end_snap_distance_m is not None:
        facts.append(f"The end snap distance was {end_snap_distance_m} meters.")

    segments = data.get("segments", []) or data.get("features", []) or []
    if segments:
        facts.append(f"{len(segments)} route segments were generated.")

    for seg in segments[:10]:
        name = seg.get("name") or seg.get("segment_name") or seg.get("label")
        if name:
            facts.append(f"Route segment detected: '{name}'.")

    return facts


def _facts_from_aggregate(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    group_by = data.get("group_by") or []
    total_groups = data.get("total_groups", 0)
    groups = data.get("groups") or []
    aggs = data.get("aggs") or []

    group_by_str = ", ".join(group_by) if group_by else "?"
    facts.append(
        f"spatial.aggregate grouped layer '{layer}' by [{group_by_str}]: {total_groups} distinct groups."
    )

    if aggs:
        agg_desc = ", ".join(f"{a['func']}({a['field']})" for a in aggs)
        facts.append(f"Aggregations computed: {agg_desc}.")

    if groups:
        top = groups[0]
        top_key = {k: top.get(k) for k in group_by if k in top}
        top_count = top.get("count")
        facts.append(
            f"Dominant group: {top_key} with {top_count} features."
        )

    for g in groups[1:5]:
        key = {k: g.get(k) for k in group_by if k in g}
        count = g.get("count")
        facts.append(f"Group {key}: {count} features.")

    return facts


def _facts_from_buffer(data: Dict[str, Any]) -> List[str]:
    facts = []
    target_layer = data.get("target_layer", "")
    buffer_m = data.get("buffer_m")
    source = data.get("source") or {}
    count_total = data.get("count_total", 0)
    items = data.get("items") or []

    if source.get("type") == "point":
        src_str = f"point ({source.get('lon')}, {source.get('lat')})"
    else:
        src_str = f"feature {source.get('id')} of layer '{source.get('layer')}'"

    facts.append(
        f"spatial.buffer found {count_total} features of '{target_layer}' "
        f"within a {buffer_m} m radius around {src_str}."
    )

    if items:
        closest = items[0]
        closest_name = closest.get("name") or closest.get("label") or str(closest.get("id", ""))
        closest_dist = closest.get("distance_m")
        if closest_dist is not None:
            facts.append(f"Closest feature to the buffer: '{closest_name}' at {closest_dist:.1f} m.")

    for item in items[1:5]:
        name = item.get("name") or item.get("label") or str(item.get("id", ""))
        dist = item.get("distance_m")
        if dist is not None:
            facts.append(f"Feature '{name}' at {dist:.1f} m.")
        else:
            facts.append(f"Feature '{name}' within the buffer.")

    return facts


def _facts_from_route_cost(data: Dict[str, Any]) -> List[str]:
    facts = []
    path_found = bool(data.get("path_found"))
    reason = data.get("reason")
    layer = data.get("layer", "")
    metric = data.get("metric", "cost")
    total_cost = data.get("total_cost")
    total_length_m = data.get("total_length_m")
    segment_ids = data.get("segment_ids") or []
    start_snap_m = data.get("start_snap_m")
    end_snap_m = data.get("end_snap_m")

    if path_found:
        facts.append(f"spatial.route_cost found a route in layer '{layer}' (metric: {metric}).")
        if total_cost is not None:
            facts.append(f"Total route cost: {total_cost:.4f}.")
        if total_length_m is not None:
            facts.append(f"Total route length: {total_length_m:.1f} m.")
        if segment_ids:
            facts.append(f"The route traverses {len(segment_ids)} segments (IDs: {segment_ids[:10]}).")
        if start_snap_m is not None:
            facts.append(f"Start snap distance: {start_snap_m:.1f} m.")
        if end_snap_m is not None:
            facts.append(f"End snap distance: {end_snap_m:.1f} m.")
    else:
        facts.append(f"spatial.route_cost found no route in layer '{layer}'.")
        if reason:
            facts.append(f"Reason: {reason}.")

    return facts


def _facts_from_dissolve(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    dissolve_field = data.get("dissolve_field", "")
    total_groups = data.get("total_groups", 0)
    features = data.get("dissolved_features") or []

    facts.append(
        f"spatial.dissolve merged layer '{layer}' by field '{dissolve_field}': "
        f"{total_groups} resulting groups."
    )
    for f in features[:5]:
        val = f.get(dissolve_field, "?")
        count = f.get("feature_count", "?")
        area = f.get("dissolved_area_m2")
        if area is not None:
            facts.append(f"Group '{val}': {count} original features, merged area {area:.1f} m².")
        else:
            facts.append(f"Group '{val}': {count} original features.")
    return facts


def _facts_from_centroid(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    count_total = data.get("count_total", 0)
    items = data.get("items") or []

    facts.append(f"spatial.centroid extracted {count_total} centroids from layer '{layer}'.")
    for item in items[:5]:
        lon = item.get("centroid_lon")
        lat = item.get("centroid_lat")
        fid = item.get("id") or item.get("fid")
        if lon is not None and lat is not None:
            facts.append(f"Centroid of feature {fid}: ({lon:.5f}, {lat:.5f}).")
    return facts


def _extract_dissolve_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    features = data.get("dissolved_features") or []
    return {
        "tool": "spatial.dissolve",
        "layer": data.get("layer"),
        "dissolve_field": data.get("dissolve_field"),
        "total_groups": data.get("total_groups", len(features)),
        "groups_sample": features[:10],
    }


def _extract_centroid_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    items = data.get("items") or []
    return {
        "tool": "spatial.centroid",
        "layer": data.get("layer"),
        "count_total": data.get("count_total", len(items)),
        "items_sample": items[:10],
    }


def _facts_from_count_within(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    tgt = data.get("target_layer", "")
    items = data.get("items") or []
    facts.append(f"spatial.count_within: count of '{tgt}' within each feature of '{src}'.")
    for item in items[:5]:
        fid = item.get("id") or item.get("fid")
        count = item.get("count_within", 0)
        facts.append(f"Feature {fid}: {count} features of '{tgt}' inside it.")
    return facts


def _facts_from_spatial_join(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    join = data.get("join_layer", "")
    join_type = data.get("join_type", "")
    count = data.get("count_total", len(data.get("items") or []))
    facts.append(
        f"spatial.spatial_join ({join_type}): attached attributes from '{join}' to {count} features of '{src}'."
    )
    return facts


def _facts_from_clip(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    clip_layer = data.get("clip_layer") or "bbox"
    items = data.get("items") or []
    facts.append(f"spatial.clip clipped {len(items)} features of '{src}' to the geometry of '{clip_layer}'.")
    for item in items[:3]:
        fid = item.get("id") or item.get("fid")
        area = item.get("clipped_area_m2")
        length = item.get("clipped_length_m")
        if area and float(area) > 0:
            facts.append(f"Feature {fid}: clipped area {float(area):.1f} m².")
        elif length and float(length) > 0:
            facts.append(f"Feature {fid}: clipped length {float(length):.1f} m.")
    return facts


def _facts_from_difference(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    sub = data.get("subtract_layer", "")
    orig = data.get("original_area_m2")
    diff = data.get("difference_area_m2")
    sub_count = data.get("subtracted_features", 0)
    facts.append(
        f"spatial.difference: original area of '{src}' {orig:.1f} m², "
        f"remaining area after subtracting '{sub}': {diff:.1f} m² "
        f"({sub_count} features subtracted)."
        if orig is not None and diff is not None else
        f"spatial.difference run on '{src}' subtracting '{sub}'."
    )
    return facts


def _facts_from_grid_stats(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    cell_size = data.get("cell_size_m")
    non_empty = data.get("non_empty_cells", len(data.get("cells") or []))
    cells = data.get("cells") or []
    facts.append(
        f"spatial.grid_stats: {non_empty} cells containing features of '{layer}' "
        f"(resolution {cell_size} m)."
    )
    if cells:
        top = cells[0]
        facts.append(f"Densest cell: col={top.get('col')}, row={top.get('row')}, count={top.get('count')}.")
    return facts


def _facts_from_cluster_dbscan(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    eps_m = data.get("eps_m")
    min_pts = data.get("min_points")
    n_clusters = data.get("cluster_count", 0)
    noise = data.get("noise_count", 0)
    total = data.get("total_features", 0)
    facts.append(
        f"spatial.cluster_dbscan on '{layer}' (eps={eps_m} m, min_points={min_pts}): "
        f"{n_clusters} clusters found, {noise} outliers out of {total} total features."
    )
    summary = data.get("cluster_summary") or []
    real = [s for s in summary if s.get("cluster_id") != -1]
    if real:
        top = real[0]
        facts.append(
            f"Largest cluster: id={top.get('cluster_id')}, "
            f"{top.get('count')} features, centroid "
            f"({top.get('centroid_lon', 0):.5f}, {top.get('centroid_lat', 0):.5f})."
        )
    return facts


def _extract_count_within_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.count_within",
        "source_layer": data.get("source_layer"),
        "target_layer": data.get("target_layer"),
        "items": (data.get("items") or [])[:10],
    }


def _extract_spatial_join_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.spatial_join",
        "source_layer": data.get("source_layer"),
        "join_layer": data.get("join_layer"),
        "join_type": data.get("join_type"),
        "count_total": data.get("count_total"),
        "items_sample": (data.get("items") or [])[:5],
    }


def _extract_clip_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.clip",
        "source_layer": data.get("source_layer"),
        "clip_layer": data.get("clip_layer"),
        "count_total": data.get("count_total"),
        "items_sample": (data.get("items") or [])[:5],
    }


def _extract_difference_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.difference",
        "source_layer": data.get("source_layer"),
        "subtract_layer": data.get("subtract_layer"),
        "original_area_m2": data.get("original_area_m2"),
        "difference_area_m2": data.get("difference_area_m2"),
        "subtracted_features": data.get("subtracted_features"),
    }


def _extract_grid_stats_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    cells = data.get("cells") or []
    return {
        "tool": "spatial.grid_stats",
        "layer": data.get("layer"),
        "cell_size_m": data.get("cell_size_m"),
        "non_empty_cells": data.get("non_empty_cells", len(cells)),
        "top_cells": cells[:10],
    }


def _extract_cluster_dbscan_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.cluster_dbscan",
        "layer": data.get("layer"),
        "eps_m": data.get("eps_m"),
        "min_points": data.get("min_points"),
        "cluster_count": data.get("cluster_count"),
        "noise_count": data.get("noise_count"),
        "total_features": data.get("total_features"),
        "cluster_summary": data.get("cluster_summary") or [],
    }


def _facts_from_convex_hull(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    count = data.get("feature_count", 0)
    area = data.get("hull_area_m2")
    lon = data.get("centroid_lon")
    lat = data.get("centroid_lat")
    area_str = f", area={area:,.0f} m²" if area else ""
    coord_str = f", centroid ({lon:.5f}, {lat:.5f})" if lon and lat else ""
    facts.append(
        f"spatial.convex_hull of '{layer}': {count} features included{area_str}{coord_str}."
    )
    return facts


def _extract_convex_hull_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.convex_hull",
        "layer": data.get("layer"),
        "feature_count": data.get("feature_count"),
        "hull_area_m2": data.get("hull_area_m2"),
        "centroid_lon": data.get("centroid_lon"),
        "centroid_lat": data.get("centroid_lat"),
    }


def _facts_from_voronoi(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    count = data.get("polygon_count", 0)
    facts.append(
        f"spatial.voronoi of '{layer}': {count} Voronoi polygons generated."
    )
    polys = data.get("polygons") or []
    if polys:
        areas = [p.get("voronoi_area_m2", 0) for p in polys if p.get("voronoi_area_m2")]
        if areas:
            facts.append(
                f"Mean area of influence: {sum(areas)/len(areas):,.0f} m² "
                f"(range {min(areas):,.0f}–{max(areas):,.0f} m²)."
            )
    return facts


def _extract_voronoi_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    polys = data.get("polygons") or []
    return {
        "tool": "spatial.voronoi",
        "layer": data.get("layer"),
        "polygon_count": data.get("polygon_count"),
        "polygons_sample": polys[:5],
    }


def _facts_from_measure(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    geo_type = data.get("geometry_type", "")
    group_by = data.get("group_by")
    if group_by:
        groups = data.get("groups") or []
        facts.append(
            f"spatial.measure of '{layer}' grouped by '{group_by}': {len(groups)} groups."
        )
        for g in groups[:3]:
            if geo_type == "line":
                val = g.get("total_length_m")
                metric = f"length={val:,.0f} m" if val else ""
            elif geo_type == "polygon":
                val = g.get("total_area_m2")
                metric = f"area={val:,.0f} m²" if val else ""
            else:
                val = g.get("feature_count")
                metric = f"count={val}" if val else ""
            facts.append(f"  {g.get(group_by, '?')}: {metric}")
    else:
        totals = data.get("totals") or {}
        if geo_type == "line":
            total_l = totals.get("total_length_m")
            avg_l = totals.get("avg_length_m")
            facts.append(
                f"spatial.measure of '{layer}' (lines): "
                f"total length={total_l:,.0f} m, mean={avg_l:,.0f} m/feature."
                if total_l else f"spatial.measure of '{layer}': no length data."
            )
        elif geo_type == "polygon":
            total_a = totals.get("total_area_m2")
            facts.append(
                f"spatial.measure of '{layer}' (polygons): total area={total_a:,.0f} m²."
                if total_a else f"spatial.measure of '{layer}': no area data."
            )
        else:
            cnt = totals.get("feature_count", 0)
            facts.append(f"spatial.measure of '{layer}': {cnt} points.")
    return facts


def _extract_measure_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.measure",
        "layer": data.get("layer"),
        "geometry_type": data.get("geometry_type"),
        "group_by": data.get("group_by"),
        "totals": data.get("totals"),
        "groups_sample": (data.get("groups") or [])[:10],
    }


def _facts_from_overlay(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer_a = data.get("layer_a", "")
    layer_b = data.get("layer_b", "")
    mode = data.get("mode", "")
    area = data.get("result_area_m2", 0)
    is_empty = data.get("is_empty", False)
    if is_empty:
        facts.append(
            f"spatial.overlay ({mode}) between '{layer_a}' and '{layer_b}': empty result (no overlap)."
        )
    else:
        facts.append(
            f"spatial.overlay ({mode}) between '{layer_a}' and '{layer_b}': result area={area:,.0f} m²."
        )
    return facts


def _extract_overlay_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.overlay",
        "layer_a": data.get("layer_a"),
        "layer_b": data.get("layer_b"),
        "mode": data.get("mode"),
        "result_area_m2": data.get("result_area_m2"),
        "is_empty": data.get("is_empty"),
    }


def _facts_from_nearest_neighbor(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    nbr = data.get("neighbor_layer", "")
    n = data.get("pair_count", 0)
    max_d = data.get("max_distance_m")
    max_str = f" (max {max_d} m)" if max_d else ""
    facts.append(
        f"spatial.nearest_neighbor '{src}' → '{nbr}'{max_str}: {n} pairs found."
    )
    pairs = data.get("pairs") or []
    if pairs:
        dists = [p.get("distance_m", 0) for p in pairs if p.get("distance_m") is not None]
        if dists:
            facts.append(
                f"Mean distance to neighbor: {sum(dists)/len(dists):,.1f} m "
                f"(min {min(dists):,.1f} m, max {max(dists):,.1f} m)."
            )
    return facts


def _extract_nearest_neighbor_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.nearest_neighbor",
        "source_layer": data.get("source_layer"),
        "neighbor_layer": data.get("neighbor_layer"),
        "pair_count": data.get("pair_count"),
        "pairs_sample": (data.get("pairs") or [])[:5],
    }


def _facts_from_within_distance(data: Dict[str, Any]) -> List[str]:
    facts = []
    src = data.get("source_layer", "")
    ref = data.get("reference_layer", "")
    dist = data.get("distance_m", 0)
    total = data.get("total_within_distance", 0)
    facts.append(
        f"spatial.within_distance: {total} features of '{src}' within {dist} m of '{ref}'."
    )
    return facts


def _extract_within_distance_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.within_distance",
        "source_layer": data.get("source_layer"),
        "reference_layer": data.get("reference_layer"),
        "distance_m": data.get("distance_m"),
        "total_within_distance": data.get("total_within_distance"),
        "features_sample": (data.get("features") or [])[:5],
    }


def _facts_from_topology_check(data: Dict[str, Any]) -> List[str]:
    facts = []
    layer = data.get("layer", "")
    total = data.get("total_features_checked", 0)
    invalid = data.get("invalid_geometry_count", 0)
    clean = data.get("is_topologically_clean", False)
    if clean:
        facts.append(f"spatial.topology_check of '{layer}': {total} features checked, no issues detected.")
    else:
        facts.append(
            f"spatial.topology_check of '{layer}': {total} features checked, "
            f"{invalid} invalid/empty geometries found."
        )
        overlap_pairs = data.get("overlapping_pairs_count")
        if overlap_pairs is not None and overlap_pairs > 0:
            facts.append(f"Additionally, {overlap_pairs} overlapping pairs detected.")
    return facts


def _extract_topology_check_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    return {
        "tool": "spatial.topology_check",
        "layer": data.get("layer"),
        "total_features_checked": data.get("total_features_checked"),
        "invalid_geometry_count": data.get("invalid_geometry_count"),
        "is_topologically_clean": data.get("is_topologically_clean"),
        "invalid_features": (data.get("invalid_features") or [])[:10],
        "overlapping_pairs_count": data.get("overlapping_pairs_count"),
    }


def _extract_intersects_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    features = data.get("features") or data.get("items") or data.get("results") or []
    total = data.get("count_total")
    if total is None:
        total = data.get("count")
    if total is None:
        total = len(features)

    pairs = []
    for feat in features[:10]:
        source_name = feat.get("source_name") or feat.get("source_label") or feat.get("left_name") or feat.get("source_id")
        target_name = feat.get("target_name") or feat.get("target_label") or feat.get("right_name") or feat.get("target_id")
        geom_type = feat.get("intersection_geom_type") or feat.get("geom_type") or feat.get("geometry_type")
        pairs.append(
            {
                "source": source_name,
                "target": target_name,
                "intersection_geom_type": geom_type,
            }
        )

    return {
        "tool": "spatial.intersects",
        "total_matches": total,
        "source_layer": data.get("source_layer"),
        "target_layer": data.get("target_layer"),
        "pairs": pairs,
        "supports_intersection": True,
        "supports_containment": False,
    }


def _extract_query_layer_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    items = data.get("items") or data.get("features") or data.get("results") or []
    total = data.get("count_total")
    if total is None:
        total = data.get("count")
    if total is None:
        total = len(items)

    sample = []
    for feat in items[:3]:
        lon = feat.get("lon")
        lat = feat.get("lat")
        sample.append(
            {
                "id": feat.get("id"),
                "name": feat.get("name"),
                "geom_type": feat.get("geom_type") or feat.get("geometry_type"),
                "lon": lon,
                "lat": lat,
                "length_m": feat.get("length_m"),
                "area_m2": feat.get("area_m2"),
            }
        )

    # Todos los IDs — el LLM los necesita para generar WHERE id IN (...)
    all_ids = [feat.get("id") for feat in items if feat.get("id") is not None]

    return {
        "tool": "spatial.query_layer",
        "layer": data.get("layer"),
        "total_features": total,
        "result_ids": all_ids[:50],
        "sample": sample,
    }


def _extract_nearby_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    items = data.get("items") or data.get("features") or data.get("results") or []
    total = data.get("count_total")
    if total is None:
        total = data.get("count")
    if total is None:
        total = len(items)

    sample = []
    for feat in items[:3]:
        sample.append(
            {
                "id": feat.get("id"),
                "name": feat.get("name"),
                "distance_m": feat.get("distance_m"),
                "geom_type": feat.get("geom_type") or feat.get("geometry_type"),
            }
        )

    closest = None
    if items:
        f = items[0]
        closest = {
            "name": f.get("name") or str(f.get("id", "")),
            "distance_m": f.get("distance_m"),
        }

    all_ids = [feat.get("id") for feat in items if feat.get("id") is not None]

    return {
        "tool": "spatial.nearby",
        "layer": data.get("layer"),
        "radius_m": data.get("radius_m"),
        "point": data.get("point"),
        "total_features": total,
        "result_ids": all_ids[:50],
        "closest": closest,
        "sample": sample,
    }


def _extract_context_pack_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    executive = data.get("executive_summary", {}) or {}
    layers = data.get("layers") or data.get("layer_summaries") or []
    highlights = data.get("highlights") or []

    normalized_layers = []
    total_features = executive.get("total_features_detected")
    if total_features is None:
        total_features = 0

    if not total_features:
        for layer in layers:
            total_features += layer.get("count") or layer.get("feature_count") or 0

    for layer in layers[:20]:
        count = layer.get("count") or layer.get("feature_count") or 0
        normalized_layers.append(
            {
                "name": layer.get("name"),
                "count": count,
                "geometry_type": layer.get("geometry_type") or layer.get("dominant_geometry_type"),
                "sample_names": layer.get("sample_names") or [],
            }
        )

    return {
        "tool": "spatial.context_pack",
        "total_layers": executive.get("total_layers_consulted", len(layers)),
        "non_empty_layers": executive.get("non_empty_layers"),
        "total_features": total_features,
        "layers": normalized_layers,
        "highlights": highlights[:10],
    }


def _extract_network_trace_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}

    segments = data.get("segments") or data.get("features") or []
    total_segments = len(segments)

    path_found = bool(
        data.get("path_found")
        or data.get("ok_path")
        or total_segments > 0
    )

    reason = data.get("reason") or data.get("status_reason")
    node_count = data.get("node_count")
    total_length_m = data.get("total_length_m") or data.get("length_m")
    start_snap_distance_m = data.get("start_snap_distance_m") or data.get("start_snap_m")
    end_snap_distance_m = data.get("end_snap_distance_m") or data.get("end_snap_m")

    segment_names = []
    for seg in segments[:20]:
        name = seg.get("name") or seg.get("segment_name") or seg.get("label")
        if name:
            segment_names.append(name)

    return {
        "tool": "spatial.network_trace",
        "path_found": path_found,
        "reason": reason,
        "node_count": node_count,
        "total_segments": total_segments,
        "total_length_m": total_length_m,
        "start_snap_distance_m": start_snap_distance_m,
        "end_snap_distance_m": end_snap_distance_m,
        "segment_names": segment_names,
    }


def _extract_aggregate_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    groups = data.get("groups") or []
    group_by = data.get("group_by") or []
    aggs = data.get("aggs") or []

    top_group = None
    if groups:
        g = groups[0]
        top_group = {k: g.get(k) for k in group_by if k in g}
        top_group["count"] = g.get("count")
        for a in aggs:
            alias = a.get("alias") or f"{a.get('func')}_{a.get('field')}"
            if alias in g:
                top_group[alias] = g[alias]

    return {
        "tool": "spatial.aggregate",
        "layer": data.get("layer"),
        "group_by": group_by,
        "aggs": [{"func": a.get("func"), "field": a.get("field")} for a in aggs],
        "total_groups": data.get("total_groups", len(groups)),
        "top_group": top_group,
        "groups_sample": groups[:10],
    }


def _extract_buffer_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    items = data.get("items") or []
    source = data.get("source") or {}

    closest = None
    if items:
        f = items[0]
        closest = {
            "name": f.get("name") or str(f.get("id", "")),
            "distance_m": f.get("distance_m"),
        }

    return {
        "tool": "spatial.buffer",
        "target_layer": data.get("target_layer"),
        "buffer_m": data.get("buffer_m"),
        "source": source,
        "count_total": data.get("count_total", 0),
        "closest": closest,
        "items_sample": items[:10],
    }


def _extract_route_cost_facts(step_output: Dict[str, Any]) -> Dict[str, Any]:
    data = step_output.get("data") or {}
    path_found = bool(data.get("path_found"))
    segment_ids = data.get("segment_ids") or []

    return {
        "tool": "spatial.route_cost",
        "layer": data.get("layer"),
        "metric": data.get("metric"),
        "path_found": path_found,
        "reason": data.get("reason"),
        "total_cost": data.get("total_cost"),
        "total_length_m": data.get("total_length_m"),
        "segment_count": len(segment_ids),
        "start_snap_m": data.get("start_snap_m"),
        "end_snap_m": data.get("end_snap_m"),
    }


def extract_structured_facts(step_outputs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    facts = []

    for step in step_outputs:
        if step.get("type") != "tool":
            continue
        if not step.get("ok"):
            continue

        tool_name = step.get("name", "")
        if tool_name == "spatial.intersects":
            facts.append(_extract_intersects_facts(step))
        elif tool_name == "spatial.query_layer":
            facts.append(_extract_query_layer_facts(step))
        elif tool_name == "spatial.nearby":
            facts.append(_extract_nearby_facts(step))
        elif tool_name == "spatial.context_pack":
            facts.append(_extract_context_pack_facts(step))
        elif tool_name == "spatial.network_trace":
            facts.append(_extract_network_trace_facts(step))
        elif tool_name == "spatial.aggregate":
            facts.append(_extract_aggregate_facts(step))
        elif tool_name == "spatial.buffer":
            facts.append(_extract_buffer_facts(step))
        elif tool_name == "spatial.route_cost":
            facts.append(_extract_route_cost_facts(step))
        elif tool_name == "spatial.dissolve":
            facts.append(_extract_dissolve_facts(step))
        elif tool_name == "spatial.centroid":
            facts.append(_extract_centroid_facts(step))
        elif tool_name == "spatial.count_within":
            facts.append(_extract_count_within_facts(step))
        elif tool_name == "spatial.spatial_join":
            facts.append(_extract_spatial_join_facts(step))
        elif tool_name == "spatial.clip":
            facts.append(_extract_clip_facts(step))
        elif tool_name == "spatial.difference":
            facts.append(_extract_difference_facts(step))
        elif tool_name == "spatial.grid_stats":
            facts.append(_extract_grid_stats_facts(step))
        elif tool_name == "spatial.cluster_dbscan":
            facts.append(_extract_cluster_dbscan_facts(step))
        elif tool_name == "spatial.convex_hull":
            facts.append(_extract_convex_hull_facts(step))
        elif tool_name == "spatial.voronoi":
            facts.append(_extract_voronoi_facts(step))
        elif tool_name == "spatial.measure":
            facts.append(_extract_measure_facts(step))
        elif tool_name == "spatial.overlay":
            facts.append(_extract_overlay_facts(step))
        elif tool_name == "spatial.nearest_neighbor":
            facts.append(_extract_nearest_neighbor_facts(step))
        elif tool_name == "spatial.within_distance":
            facts.append(_extract_within_distance_facts(step))
        elif tool_name == "spatial.topology_check":
            facts.append(_extract_topology_check_facts(step))

    return facts


def build_tool_facts(step_outputs: List[Dict[str, Any]]) -> List[str]:
    facts: List[str] = []

    for step in step_outputs:
        if step.get("type") != "tool":
            continue

        tool_name = step.get("name", "")
        ok = step.get("ok", False)
        data = step.get("data", {}) or {}
        error = step.get("error", "")

        if not ok:
            facts.append(f"Tool '{tool_name}' failed with error: {error}")
            continue

        if tool_name == "spatial.summary":
            facts.extend(_facts_from_spatial_summary(data))
        elif tool_name == "spatial.context_pack":
            facts.extend(_facts_from_context_pack(data))
        elif tool_name == "spatial.intersects":
            facts.extend(_facts_from_intersects(data))
        elif tool_name == "spatial.nearby":
            facts.extend(_facts_from_nearby(data))
        elif tool_name == "spatial.query_layer":
            facts.extend(_facts_from_query_layer(data))
        elif tool_name == "spatial.network_trace":
            facts.extend(_facts_from_network_trace(data))
        elif tool_name == "spatial.aggregate":
            facts.extend(_facts_from_aggregate(data))
        elif tool_name == "spatial.buffer":
            facts.extend(_facts_from_buffer(data))
        elif tool_name == "spatial.route_cost":
            facts.extend(_facts_from_route_cost(data))
        elif tool_name == "spatial.dissolve":
            facts.extend(_facts_from_dissolve(data))
        elif tool_name == "spatial.centroid":
            facts.extend(_facts_from_centroid(data))
        elif tool_name == "spatial.count_within":
            facts.extend(_facts_from_count_within(data))
        elif tool_name == "spatial.spatial_join":
            facts.extend(_facts_from_spatial_join(data))
        elif tool_name == "spatial.clip":
            facts.extend(_facts_from_clip(data))
        elif tool_name == "spatial.difference":
            facts.extend(_facts_from_difference(data))
        elif tool_name == "spatial.grid_stats":
            facts.extend(_facts_from_grid_stats(data))
        elif tool_name == "spatial.cluster_dbscan":
            facts.extend(_facts_from_cluster_dbscan(data))
        elif tool_name == "spatial.convex_hull":
            facts.extend(_facts_from_convex_hull(data))
        elif tool_name == "spatial.voronoi":
            facts.extend(_facts_from_voronoi(data))
        elif tool_name == "spatial.measure":
            facts.extend(_facts_from_measure(data))
        elif tool_name == "spatial.overlay":
            facts.extend(_facts_from_overlay(data))
        elif tool_name == "spatial.nearest_neighbor":
            facts.extend(_facts_from_nearest_neighbor(data))
        elif tool_name == "spatial.within_distance":
            facts.extend(_facts_from_within_distance(data))
        elif tool_name == "spatial.topology_check":
            facts.extend(_facts_from_topology_check(data))
        else:
            facts.append(f"Tool '{tool_name}' ran successfully.")

    return facts


def build_verification_summary(step_outputs: List[Dict[str, Any]]) -> Dict[str, Any]:
    summary = {
        "verified": [],
        "refuted": [],
        "inconclusive": [],
        "not_evaluated": [],
    }

    for step in step_outputs:
        if step.get("type") != "tool":
            continue

        verification = step.get("verification") or {}
        status = verification.get("status") or "not_evaluated"

        item = {
            "id": step.get("id"),
            "tool": step.get("name"),
            "hypothesis": verification.get("hypothesis") or step.get("hypothesis"),
            "target": verification.get("target") or step.get("verification_target"),
            "reason": verification.get("reason"),
            "observed": verification.get("observed"),
            "criteria": verification.get("criteria") or step.get("success_criteria") or {},
            "ok": step.get("ok"),
            "error": step.get("error"),
        }

        if status not in summary:
            status = "not_evaluated"
        summary[status].append(item)

    summary["counts"] = {
        key: len(value)
        for key, value in summary.items()
        if isinstance(value, list)
    }
    return summary


_LARGE_DATA_KEYS = {"items", "features", "results", "segments", "layers", "highlights", "pairs"}
_STEP_SAMPLE_SIZE = 5  # items máximos por array en step_outputs enviados al LLM


def _truncate_step_output(step: Dict[str, Any]) -> Dict[str, Any]:
    """Elimina arrays masivos del output de una tool, conservando metadatos y muestra pequeña."""
    import copy
    step = copy.deepcopy(step)
    data = step.get("data")
    if not isinstance(data, dict):
        return step

    for key in list(data.keys()):
        if key in _LARGE_DATA_KEYS and isinstance(data[key], list):
            original_len = len(data[key])
            data[key] = data[key][:_STEP_SAMPLE_SIZE]
            if original_len > _STEP_SAMPLE_SIZE:
                data[f"{key}_total"] = original_len
                data[f"{key}_truncated"] = True
    step["data"] = data
    return step


def build_synthesizer_user_prompt(
    *,
    goal: str,
    agent_name: str,
    agent_profile: str,
    plan: Dict[str, Any],
    step_outputs: List[Dict[str, Any]],
    session_context: List[Dict[str, Any]] | None = None,
    language: str = "",
) -> str:
    executed_tool_names = [
        step.get("name")
        for step in step_outputs
        if step.get("type") == "tool"
    ]

    tool_facts = build_tool_facts(step_outputs)
    structured_facts = extract_structured_facts(step_outputs)
    verification_summary = build_verification_summary(step_outputs)

    # Resumen compacto del plan (solo tipo + nombre de tool) para reducir tokens
    plan_summary = [
        {"type": s.get("type"), "tool": s.get("tool") or s.get("name")}
        for s in (plan.get("steps") or [])
        if s.get("type") == "tool"
    ]

    payload = {
        "answer_language": answer_language(language),
        "goal": goal,
        "agent_name": agent_name,
        "agent_profile": agent_profile,
        "executed_tool_names": executed_tool_names,
        "plan_tools": plan_summary,
        "tool_facts": tool_facts,
        "structured_facts": structured_facts,
        "verification_summary": verification_summary,
    }
    if session_context:
        # Solo enviamos los turnos exitosos con final_text — el synthesizer no necesita ver fallos
        prev = [
            {"goal": t["goal"], "final_text": t.get("final_text", "")}
            for t in session_context
            if t.get("ok") and t.get("final_text")
        ]
        if prev:
            payload["session_context"] = prev

    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def synthesize_run(
    *,
    goal: str,
    agent_name: str,
    agent_profile: str,
    plan: Dict[str, Any],
    step_outputs: List[Dict[str, Any]],
    session_context: List[Dict[str, Any]] | None = None,
    language: str = "",
) -> Dict[str, str]:
    """
    Devuelve un dict con 'final_text'. Lo que se resalta en el mapa no lo
    decide el LLM: sale de los resultados de las tools (agents_core.map_selection).
    """
    user_prompt = build_synthesizer_user_prompt(
        goal=goal,
        agent_name=agent_name,
        agent_profile=agent_profile,
        plan=plan,
        step_outputs=step_outputs,
        session_context=session_context,
        language=language,
    )
    from django.conf import settings as dj_settings
    synthesizer_timeout = float(
        getattr(dj_settings, "AGENTS_SYNTHESIZER_TIMEOUT_SECONDS", 120.0)
    )
    system_prompt = SYNTHESIZER_SYSTEM_PROMPT
    result = chat_completion_json(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        temperature=0.1,
        timeout=synthesizer_timeout,
        json_schema=SYNTHESIS_SCHEMA,
        schema_name="synthesis",
        strict=True,
    )
    return {
        "final_text": str(result.get("final_text") or ""),
    }