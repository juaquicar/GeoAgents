"""
Lógica de introspección GIS reutilizable.
Se usa al guardar un Agente (auto-inspect) y desde el management command.
"""
import psycopg2
from django.db import connections, close_old_connections

from agents_core.secrets import decrypt

# Tipos de geometría PostGIS → geometry_kind
_GEOM_KIND_MAP = {
    "point": "point",
    "multipoint": "point",
    "linestring": "line",
    "multilinestring": "line",
    "linestringz": "line",
    "multilinestringz": "line",
    "polygon": "polygon",
    "multipolygon": "polygon",
    "geometry": "point",
    "geometrycollection": "point",
}

_SKIP_TYPES = {
    "geometry", "geography", "bytea", "oid", "xid", "cid", "tid",
}

_SYSTEM_COLS = {
    "tableoid", "cmax", "xmax", "cmin", "xmin", "ctid",
}


def _fetchall_dict(cursor):
    cols = [c[0] for c in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _infer_id_col(columns: list) -> str:
    for col in columns:
        if col["name"] in ("id", "gid", "ogc_fid", "objectid", "fid"):
            return col["name"]
    for col in columns:
        if col["data_type"] in ("integer", "bigint", "smallint", "serial", "bigserial"):
            return col["name"]
    return "id"


def _infer_geometry_kind(geom_type: str) -> str:
    key = (geom_type or "").lower()
    return _GEOM_KIND_MAP.get(key, "point")


def _inspect_tables(cursor, schema: str) -> list:
    cursor.execute(
        """
        SELECT f_table_schema AS schema, f_table_name AS table_name,
               f_geometry_column AS geom_col, type AS geom_type, srid
        FROM geometry_columns
        WHERE f_table_schema = %s
        ORDER BY f_table_name
        """,
        [schema],
    )
    return _fetchall_dict(cursor)


def _inspect_columns(cursor, schema: str, table: str) -> list:
    cursor.execute(
        """
        SELECT column_name AS name, data_type
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """,
        [schema, table],
    )
    rows = _fetchall_dict(cursor)
    return [
        r for r in rows
        if r["name"] not in _SYSTEM_COLS
        and r["data_type"].lower() not in _SKIP_TYPES
    ]


_TEXT_TYPES = {"character varying", "text", "character"}
_VALUES_MAX_COLUMNS = 15     # columnas de texto que se muestrean por tabla
_VALUES_SCAN_ROWS = 5000     # filas que se miran por columna
_VALUES_MAX_DISTINCT = 12    # con más valores distintos no es una categoría
_VALUES_MAX_LENGTH = 40


def sample_field_values(cursor, schema: str, table: str, columns: list) -> dict:
    """
    Valores distintos de las columnas que funcionan como categoría (pocos
    valores, cortos). El planner los necesita para escribir filtros que
    coincidan con el dato real ("cto", no "CTO"). Mira solo las primeras
    filas de la tabla, así que el coste no depende de su tamaño.
    """
    from psycopg2 import sql

    values = {}
    for column in columns[:_VALUES_MAX_COLUMNS]:
        cursor.execute(
            sql.SQL(
                "SELECT DISTINCT v FROM (SELECT {col}::text AS v FROM {tbl} "
                "WHERE {col} IS NOT NULL LIMIT %s) s LIMIT %s"
            ).format(col=sql.Identifier(column), tbl=sql.Identifier(schema, table)),
            [_VALUES_SCAN_ROWS, _VALUES_MAX_DISTINCT + 1],
        )
        found = [row[0] for row in cursor.fetchall()]
        if 0 < len(found) <= _VALUES_MAX_DISTINCT and all(
            len(v) <= _VALUES_MAX_LENGTH for v in found
        ):
            values[column] = sorted(found)
    return values


_CONNECT_TIMEOUT_S = 10


def _psycopg2_connect(conn_cfg: dict):
    """Abre una conexión psycopg2 directa (sin Django) a partir del dict de conexión."""
    params = {
        "host":     conn_cfg.get("host", ""),
        "port":     int(conn_cfg.get("port") or 5432),
        "dbname":   conn_cfg.get("db_name", ""),
        "user":     conn_cfg.get("user", ""),
        "password": decrypt(conn_cfg.get("password", "") or ""),
        "connect_timeout": _CONNECT_TIMEOUT_S,
    }
    sslmode = (conn_cfg.get("sslmode") or "").strip()
    if sslmode:
        params["sslmode"] = sslmode
    return psycopg2.connect(**params)


def connection_schemas(conn_cfg: dict) -> list:
    """Esquemas que se inspeccionan: `schemas` o, en conexiones antiguas, `schema`."""
    schemas = [str(s).strip() for s in (conn_cfg.get("schemas") or []) if str(s).strip()]
    if not schemas:
        schemas = [(conn_cfg.get("schema") or "public").strip() or "public"]
    return list(dict.fromkeys(schemas))


def connection_tables(conn_cfg: dict):
    """Capas elegidas como {"esquema.tabla"}, o None si entran todas."""
    tables = {str(t).strip() for t in (conn_cfg.get("tables") or []) if str(t).strip()}
    return tables or None


def probe_connection(conn_cfg: dict) -> dict:
    """
    Prueba una conexión y dice qué hay en ella: versión del servidor, versión
    de PostGIS y, por esquema, las tablas con geometría. Es lo que el visor
    enseña para elegir esquemas y capas. Lanza la excepción de psycopg2 si no
    se puede conectar.
    """
    raw_conn = _psycopg2_connect(conn_cfg)
    try:
        raw_conn.set_session(readonly=True, autocommit=True)
        with raw_conn.cursor() as cur:
            cur.execute("SHOW server_version")
            # "18.1 (Ubuntu 18.1-1.pgdg24.04+2)" -> "18.1"
            server_version = (cur.fetchone()[0] or "").split(" ")[0]
            cur.execute("SELECT current_database()")
            database = cur.fetchone()[0]
            cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'postgis'")
            row = cur.fetchone()
            postgis_version = row[0] if row else None

            schemas = {}
            if postgis_version:
                cur.execute(
                    """
                    SELECT g.f_table_schema AS schema, g.f_table_name AS table_name,
                           g.f_geometry_column AS geom_col, g.type AS geom_type, g.srid,
                           c.reltuples::bigint AS estimated_rows, c.relkind
                    FROM geometry_columns g
                    LEFT JOIN pg_namespace n ON n.nspname = g.f_table_schema
                    LEFT JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = g.f_table_name
                    ORDER BY g.f_table_schema, g.f_table_name
                    """
                )
                for item in _fetchall_dict(cur):
                    rows = item.get("estimated_rows")
                    schemas.setdefault(item["schema"], []).append({
                        "name": item["table_name"],
                        "geom_col": item["geom_col"],
                        "geom_type": item["geom_type"] or "GEOMETRY",
                        "geometry_kind": _infer_geometry_kind(item["geom_type"]),
                        "srid": int(item["srid"]) if item.get("srid") else 0,
                        # reltuples es -1 en tablas sin ANALYZE.
                        "estimated_rows": int(rows) if rows is not None and rows >= 0 else None,
                        "is_view": item.get("relkind") in ("v", "m"),
                    })
    finally:
        raw_conn.close()

    schema_list = [
        {"name": name, "tables": tables} for name, tables in sorted(schemas.items())
    ]
    return {
        "server_version": server_version,
        "database": database,
        "postgis_version": postgis_version,
        "schemas": schema_list,
        "table_count": sum(len(s["tables"]) for s in schema_list),
    }


def inspect_agent_gis(agent) -> list:
    """
    Inspecciona todas las conexiones GIS del agente y devuelve el catálogo de capas.
    De cada conexión entran los esquemas de `schemas` y, si hay lista `tables`
    ("esquema.tabla"), solo esas capas. Cada entrada incluye '_db_alias'
    indicando de qué conexión proviene.

    Usa psycopg2 directamente para evitar problemas con el ConnectionHandler de Django.
    Lanza RuntimeError si alguna conexión falla.
    """
    catalog = []
    used_names = set()
    for conn_cfg in (agent.gis_db_connections or []):
        conn_alias_name = conn_cfg.get("alias", "default")
        chosen_tables = connection_tables(conn_cfg)

        try:
            raw_conn = _psycopg2_connect(conn_cfg)
        except Exception as exc:
            raise RuntimeError(
                f"Error al conectar con '{conn_alias_name}' "
                f"({conn_cfg.get('host')}:{conn_cfg.get('port')}/{conn_cfg.get('db_name')}): {exc}"
            ) from exc

        try:
            for schema in connection_schemas(conn_cfg):
                with raw_conn.cursor() as cur:
                    tables = _inspect_tables(cur, schema)

                for tbl in tables:
                    table_name = tbl["table_name"]
                    if chosen_tables is not None and f"{schema}.{table_name}" not in chosen_tables:
                        continue
                    with raw_conn.cursor() as cur:
                        cols = _inspect_columns(cur, schema, table_name)

                    geom_col = tbl["geom_col"]
                    geom_type = tbl["geom_type"] or "GEOMETRY"
                    geometry_kind = _infer_geometry_kind(geom_type)
                    data_cols = [c["name"] for c in cols if c["name"] != geom_col]
                    id_col = _infer_id_col([c for c in cols if c["name"] != geom_col])
                    fields = [c for c in data_cols if c != id_col]

                    # El nombre de la capa es el de la tabla; si ya lo usa otra
                    # (mismo nombre en otro esquema o conexión) se le antepone
                    # el esquema, y el alias si aun así coincide.
                    name = table_name
                    if name in used_names:
                        name = f"{schema}_{table_name}"
                    if name in used_names:
                        name = f"{conn_alias_name}_{schema}_{table_name}"
                    used_names.add(name)

                    entry = {
                        "name": name,
                        "table": table_name,
                        "schema": schema,
                        "geom_col": geom_col,
                        "id_col": id_col,
                        "fields": fields,
                        "filter_fields": fields,
                        "geometry_kind": geometry_kind,
                        "srid": int(tbl["srid"]) if tbl.get("srid") else 4326,
                        "geom_type": geom_type,
                        "_db_alias": conn_alias_name,
                    }

                    text_cols = [
                        c["name"] for c in cols
                        if c["name"] in fields and c["data_type"].lower() in _TEXT_TYPES
                    ]
                    # El muestreo es una ayuda: si falla (permisos, tipos raros) el
                    # catálogo se genera igual, sin valores.
                    try:
                        with raw_conn.cursor() as cur:
                            field_values = sample_field_values(cur, schema, table_name, text_cols)
                    except Exception:
                        raw_conn.rollback()
                        field_values = {}
                    if field_values:
                        entry["field_values"] = field_values

                    catalog.append(entry)
        finally:
            raw_conn.close()

    return catalog
