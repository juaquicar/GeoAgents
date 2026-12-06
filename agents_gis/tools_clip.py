"""
Tool: spatial.clip
Recorta los features de source_layer a la geometría de un feature de clip_layer
(o a un bbox), devolviendo la geometría intersectada exacta.

Útil para:
  - "Dame los tramos de red que pasan por esta parcela"
  - "Recorta los edificios al límite del distrito"
  - "¿Qué parte de la zona verde está dentro de la parcela X?"
"""
from agents_tools.base import BaseTool, ToolResult
from agents_tools.registry import register_tool

from agents_gis.service import (
    _fetchall_dict, _get_layer_cfg, get_gis_connection, qualified_table,
    quote_col, get_layer_srid, geom_to_4326, bbox_in_layer_srid,
)


@register_tool
class SpatialClipTool(BaseTool):
    name = "spatial.clip"
    description = (
        "Clips the features of source_layer to the geometry of a specific feature "
        "of clip_layer (or to a bbox). Returns the exact intersected geometry (ST_Intersection), "
        "not the whole feature. Ideal for precise overlap analysis."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "source_layer": {
                "type": "string",
                "description": "Layer to clip.",
            },
            "clip_layer": {
                "type": "string",
                "description": "Layer that provides the clip geometry.",
            },
            "clip_id": {
                "description": "ID of the clip_layer feature used as the clip geometry.",
            },
            "bbox": {
                "type": "object",
                "description": "Alternative to clip_layer+clip_id: clip by WGS84 bbox.",
                "properties": {
                    "west": {"type": "number"}, "south": {"type": "number"},
                    "east": {"type": "number"}, "north": {"type": "number"},
                },
                "required": ["west", "south", "east", "north"],
            },
            "source_filters": {"type": "object"},
            "include_geom": {
                "type": "boolean",
                "description": "If true, includes the clipped geometry (GeoJSON). Default true.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of clipped features to return (1-200, default 50).",
            },
        },
        "required": ["source_layer"],
    }

    def invoke(self, *, args, run=None, user=None, **kwargs) -> ToolResult:
        src_name = (args.get("source_layer") or "").strip()
        if not src_name:
            return ToolResult(ok=False, error="source_layer is required")

        clip_layer_name = (args.get("clip_layer") or "").strip()
        clip_id = args.get("clip_id")
        bbox = args.get("bbox")

        if not clip_layer_name and not bbox:
            return ToolResult(ok=False, error="Either clip_layer+clip_id or bbox is required")
        if clip_layer_name and not clip_id:
            return ToolResult(ok=False, error="clip_id is required when clip_layer is provided")

        src = _get_layer_cfg(src_name)
        if not src:
            return ToolResult(ok=False, error=f"Unknown source_layer: {src_name}")

        clip = None
        if clip_layer_name:
            clip = _get_layer_cfg(clip_layer_name)
            if not clip:
                return ToolResult(ok=False, error=f"Unknown clip_layer: {clip_layer_name}")

        include_geom = args.get("include_geom", True)
        limit = int(args.get("limit") or 50)
        limit = max(1, min(limit, 200))
        src_filters = args.get("source_filters") or {}

        src_id = src.get("id_col", "id")
        src_fields = src.get("fields", [])
        src_filter_fields = set(src.get("filter_fields") or []) | {src_id}
        src_geom_col = src.get("geom_col", "the_geom")
        src_srid = get_layer_srid(src)
        src_g = f'a.{quote_col(src_geom_col)}'
        src_4326 = geom_to_4326(src_g, src_srid)

        # Geometría de recorte: siempre una subconsulta "clip" de una fila, así la SQL
        # es la misma en ambos modos y los parámetros siguen su orden:
        # subconsulta clip (JOIN) → filtros source (WHERE) → LIMIT.
        if clip:
            clip_geom_col = clip.get("geom_col", "the_geom")
            clip_srid = get_layer_srid(clip)
            clip_id_col = clip.get("id_col", "id")
            clip_subquery = (
                f"(SELECT {geom_to_4326(quote_col(clip_geom_col), clip_srid)} AS geom "
                f" FROM {qualified_table(clip)} "
                f" WHERE {quote_col(clip_id_col)} = %s LIMIT 1)"
            )
            clip_params = [clip_id]
        else:
            clip_subquery = "(SELECT ST_MakeEnvelope(%s, %s, %s, %s, 4326) AS geom)"
            clip_params = [float(bbox["west"]), float(bbox["south"]),
                           float(bbox["east"]), float(bbox["north"])]

        # WHERE source
        where_params = []
        src_where = [f"a.{quote_col(src_geom_col)} IS NOT NULL"]
        src_filters = {k: v for k, v in src_filters.items()
                       if v is not None and not isinstance(v, dict)}
        for k in src_filters:
            if k not in src_filter_fields:
                return ToolResult(ok=False, error=f"source_filters field not allowed: {k}")
        for k, v in src_filters.items():
            if isinstance(v, list):
                placeholders = ", ".join(["%s"] * len(v))
                src_where.append(f"a.{quote_col(k)} IN ({placeholders})")
                where_params.extend(v)
            else:
                src_where.append(f"a.{quote_col(k)} = %s")
                where_params.append(v)

        src_select = [f"a.{quote_col(src_id)}"] + [f"a.{quote_col(f)}" for f in src_fields]
        src_select_sql = ", ".join(src_select)
        intersection_expr = f"ST_Intersection({src_4326}, clip.geom)"
        geom_sql = f", ST_AsGeoJSON({intersection_expr}) AS clipped_geom" if include_geom else ""
        where_sql = " AND ".join(src_where)

        sql = f"""
            SELECT {src_select_sql},
                   ST_Area({intersection_expr}::geography)::float AS clipped_area_m2,
                   ST_Length({intersection_expr}::geography)::float AS clipped_length_m
                   {geom_sql}
            FROM {qualified_table(src)} a
            JOIN {clip_subquery} clip ON ST_Intersects({src_4326}, clip.geom)
            WHERE {where_sql}
              AND NOT ST_IsEmpty({intersection_expr})
            LIMIT %s
        """
        params = clip_params + where_params + [limit]

        with get_gis_connection(src, clip).cursor() as cur:
            cur.execute(sql, params)
            items = _fetchall_dict(cur)

        return ToolResult(
            ok=True,
            data={
                "source_layer": src_name,
                "clip_layer": clip_layer_name or None,
                "clip_id": clip_id,
                "bbox": bbox,
                "include_geom": include_geom,
                "count_total": len(items),
                "items": items,
            },
        )
