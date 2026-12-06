"""
Teselas vectoriales (MVT) de las capas GIS de un agente.

Sigue el modelo de render de aGIS (agis/ui_mvt): el servidor decide qué se
pinta y cómo, y el frontend solo añade a MapLibre lo que recibe.

- "bridge": contrato de estilo. Por cada capa, la plantilla de URL de teselas y
  las capas de estilo MapLibre ya construidas (ids `ui-mvt-{capa}-{sufijo}`).
- tesela: `ST_AsMVT` sobre la tabla de la capa, recortada a la tesela.

Los límites de la tesela se calculan en Python en EPSG:3857 en vez de con
ST_TileEnvelope: las BDs GIS de los agentes pueden ser PostgreSQL 10 /
PostGIS 2.4, que no la tienen.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from django.conf import settings

from .service import get_layer_srid, qualified_table, quote_col

MVT_EXTENT = 4096
MVT_BUFFER = 128
MVT_TILE_MAXZOOM = 24

# Semilado del mundo en Web Mercator (m)
_WEB_MERCATOR_HALF = 20037508.342789244

# Paleta por capa (misma que usaba el frontend, para no cambiar los colores)
_PALETTE = [
    "#6366f1", "#10b981", "#f59e0b", "#ef4444", "#3b82f6",
    "#8b5cf6", "#ec4899", "#14b8a6", "#f97316", "#84cc16",
]

_RESERVED_COLUMNS = {"geom", "fid"}

# Orden de pintado: polígonos debajo, líneas en medio, puntos encima.
_KIND_ORDER = {"polygon": 0, "line": 1, "point": 2}


def mvt_min_zoom() -> int:
    """Zoom mínimo al que se sirven teselas (por debajo, tabla entera por tesela)."""
    return int(getattr(settings, "GIS_MVT_MIN_ZOOM", 13))


def mvt_source_max_zoom() -> int:
    """Zoom máximo con teselas propias; a más zoom el cliente reutiliza las de este nivel."""
    value = int(getattr(settings, "GIS_MVT_MAX_ZOOM", 18))
    return max(mvt_min_zoom(), min(value, MVT_TILE_MAXZOOM))


def mvt_tile_max_features() -> int:
    """Máximo de features por tesela y capa (0 = sin límite)."""
    return int(getattr(settings, "GIS_MVT_TILE_MAX_FEATURES", 5000))


def mvt_max_fields() -> int:
    """Máximo de atributos por feature dentro de la tesela."""
    return int(getattr(settings, "GIS_MVT_MAX_FIELDS", 12))


# ── Geometría de la tesela ─────────────────────────────────────────────────

def tile_is_valid(z: int, x: int, y: int) -> bool:
    if z < 0 or z > MVT_TILE_MAXZOOM:
        return False
    n = 1 << z
    return 0 <= x < n and 0 <= y < n


def tile_bounds_3857(z: int, x: int, y: int) -> Tuple[float, float, float, float]:
    """(xmin, ymin, xmax, ymax) de la tesela XYZ en EPSG:3857."""
    span = (2 * _WEB_MERCATOR_HALF) / (1 << z)
    xmin = -_WEB_MERCATOR_HALF + x * span
    ymax = _WEB_MERCATOR_HALF - y * span
    return (xmin, ymax - span, xmin + span, ymax)


def tile_query_bounds_3857(z: int, x: int, y: int) -> Tuple[float, float, float, float]:
    """Límites ampliados con el buffer del MVT, para no cortar símbolos en el borde."""
    xmin, ymin, xmax, ymax = tile_bounds_3857(z, x, y)
    margin = (xmax - xmin) * MVT_BUFFER / MVT_EXTENT
    return (xmin - margin, ymin - margin, xmax + margin, ymax + margin)


# ── SQL ────────────────────────────────────────────────────────────────────

def layer_mvt_fields(layer_cfg: Dict[str, Any]) -> List[str]:
    """
    Atributos que viajan en la tesela. Solo unos pocos: la tesela es para
    pintar e identificar, no para descargar la tabla.
    """
    id_col = layer_cfg.get("id_col", "id")
    geom_col = layer_cfg.get("geom_col", "the_geom")
    out: List[str] = []
    for field in layer_cfg.get("fields") or []:
        if not isinstance(field, str) or not field:
            continue
        if field in (id_col, geom_col) or field.lower() in _RESERVED_COLUMNS:
            continue
        if '"' in field:
            continue
        out.append(field)
        if len(out) >= mvt_max_fields():
            break
    return out


def build_tile_sql(layer_cfg: Dict[str, Any], z: int, x: int, y: int) -> Tuple[str, list]:
    """SQL y parámetros que devuelven una fila con la tesela MVT de la capa."""
    table = qualified_table(layer_cfg)
    qgeom = f"src.{quote_col(layer_cfg.get('geom_col', 'the_geom'))}"
    qid = f"src.{quote_col(layer_cfg.get('id_col', 'id'))}"
    srid = get_layer_srid(layer_cfg)

    # Los atributos van como texto acotado: ST_AsMVT de PostGIS antiguos no
    # codifica todos los tipos, y un texto largo engorda cada tesela.
    columns = [f"{qid}::text AS fid"]
    for field in layer_mvt_fields(layer_cfg):
        columns.append(f"left(src.{quote_col(field)}::text, 200) AS {quote_col(field)}")

    geom_3857 = qgeom if srid == 3857 else f"ST_Transform({qgeom}, 3857)"
    # El filtro compara en el SRID nativo de la capa para poder usar su índice GiST.
    query_geom = "bounds.query_geom" if srid == 3857 else f"ST_Transform(bounds.query_geom, {srid})"

    limit = mvt_tile_max_features()
    limit_sql = "LIMIT %s" if limit > 0 else ""

    sql = f"""
        WITH bounds AS (
            SELECT ST_MakeEnvelope(%s, %s, %s, %s, 3857) AS clip_geom,
                   ST_MakeEnvelope(%s, %s, %s, %s, 3857) AS query_geom
        ),
        tile_features AS (
            SELECT {", ".join(columns)},
                   ST_AsMVTGeom({geom_3857}, bounds.clip_geom, {MVT_EXTENT}, {MVT_BUFFER}, true) AS geom
            FROM {table} src, bounds
            WHERE {qgeom} IS NOT NULL
              AND {qgeom} && {query_geom}
            {limit_sql}
        )
        SELECT ST_AsMVT(tile_features, %s, {MVT_EXTENT}, 'geom') AS tile
        FROM tile_features
        WHERE geom IS NOT NULL
    """
    params: list = [*tile_bounds_3857(z, x, y), *tile_query_bounds_3857(z, x, y)]
    if limit > 0:
        params.append(limit)
    params.append(source_layer_name(layer_cfg))
    return sql, params


# ── Contrato de estilo ─────────────────────────────────────────────────────

def source_layer_name(layer_cfg: Dict[str, Any]) -> str:
    return str(layer_cfg.get("name") or layer_cfg.get("table") or "layer")


def style_layer_id(layer_name: str, suffix: str) -> str:
    return f"ui-mvt-{layer_name}-{suffix}"


def _style_kinds(layer_cfg: Dict[str, Any]) -> List[str]:
    """
    Tipos de geometría a pintar. Una columna GEOMETRY genérica puede contener
    cualquiera, así que se emiten los tres con filtro por tipo.
    """
    geom_type = str(layer_cfg.get("geom_type") or "").lower()
    if geom_type in {"geometry", "geometrycollection"}:
        return ["polygon", "line", "point"]
    kind = str(layer_cfg.get("geometry_kind") or "").lower()
    if kind in _KIND_ORDER:
        return [kind]
    return ["polygon", "line", "point"]


def build_style_layers(layer_cfg: Dict[str, Any], color: str, min_zoom: Optional[int] = None) -> List[Dict[str, Any]]:
    """
    Capas de estilo MapLibre de una capa GIS, sin `source` (lo pone el frontend).
    Valores de pintado tomados de las capas genéricas de aGIS: grosores y
    radios interpolados por zoom, polígonos con relleno tenue y contorno.
    """
    name = source_layer_name(layer_cfg)
    minzoom = mvt_min_zoom() if min_zoom is None else min_zoom
    kinds = _style_kinds(layer_cfg)
    mixed = len(kinds) > 1
    base = {"source-layer": name, "minzoom": minzoom}
    layers: List[Dict[str, Any]] = []

    def _with_filter(layer: Dict[str, Any], geometry_type: str) -> Dict[str, Any]:
        if mixed:
            layer["filter"] = ["==", ["geometry-type"], geometry_type]
        return layer

    if "polygon" in kinds:
        layers.append(_with_filter({
            **base, "id": style_layer_id(name, "fill"), "type": "fill",
            "paint": {"fill-color": color, "fill-opacity": 0.12},
        }, "Polygon"))
        layers.append(_with_filter({
            **base, "id": style_layer_id(name, "outline"), "type": "line",
            "layout": {"line-join": "round"},
            "paint": {
                "line-color": color, "line-opacity": 0.9,
                "line-width": ["interpolate", ["linear"], ["zoom"], 13, 0.8, 18, 2, 21, 3],
            },
        }, "Polygon"))

    if "line" in kinds:
        layers.append(_with_filter({
            **base, "id": style_layer_id(name, "line"), "type": "line",
            "layout": {"line-join": "round", "line-cap": "round"},
            "paint": {
                "line-color": color, "line-opacity": 0.9,
                "line-width": ["interpolate", ["linear"], ["zoom"], 13, 1, 15, 1.5, 18, 3, 21, 5],
            },
        }, "LineString"))

    if "point" in kinds:
        layers.append(_with_filter({
            **base, "id": style_layer_id(name, "circle"), "type": "circle",
            "paint": {
                "circle-color": color, "circle-opacity": 0.8,
                "circle-radius": ["interpolate", ["linear"], ["zoom"], 13, 2.5, 15, 5, 18, 7],
                "circle-stroke-color": ["step", ["zoom"], "#000000", 18, "#ffffff"],
                "circle-stroke-opacity": ["step", ["zoom"], 0.6, 18, 1],
                "circle-stroke-width": ["step", ["zoom"], 1, 18, 1.5],
            },
        }, "Point"))

    return layers


def build_bridge(catalog: List[Dict[str, Any]], agent_id: int) -> Dict[str, Any]:
    """
    Contrato de render del catálogo: qué capas hay, de dónde salen sus teselas
    y con qué capas de estilo se pintan, ya en orden de pintado.
    """
    entries = []
    for index, layer_cfg in enumerate(catalog or []):
        name = source_layer_name(layer_cfg)
        if not layer_cfg.get("table") or "/" in name:
            continue
        color = _PALETTE[index % len(_PALETTE)]
        kinds = _style_kinds(layer_cfg)
        entries.append({
            "name": name,
            "geometry_kind": layer_cfg.get("geometry_kind"),
            "color": color,
            "source_layer": name,
            "tile_url_template": f"/api/gis/tiles/{int(agent_id)}/{quote(name, safe='')}/{{z}}/{{x}}/{{y}}.mvt",
            "style_layers": build_style_layers(layer_cfg, color),
            "_order": min(_KIND_ORDER[k] for k in kinds) if len(kinds) == 1 else 0,
        })

    entries.sort(key=lambda e: e["_order"])  # estable: conserva el orden del catálogo
    for entry in entries:
        entry.pop("_order")

    return {
        "min_zoom": mvt_min_zoom(),
        # Zoom máximo al que se piden teselas; por encima MapLibre amplía las de este nivel.
        "max_zoom": mvt_source_max_zoom(),
        "layers": entries,
    }
