"""
sql_guard.py — Validación defensiva de SQL generado por el LLM.

El SQL que llega aquí lo escribe un modelo a partir de texto del usuario y de
atributos de la BD, así que se trata como entrada hostil. Solo se acepta un
único SELECT de solo lectura que cumpla TODO lo siguiente:

  1. Sin comentarios ni dollar-quoting (impiden analizar el texto con fiabilidad).
  2. Sin palabras clave de escritura / DDL / control de sesión.
  3. Sin referencias a catálogos del sistema (pg_*, information_schema).
  4. Solo llama a funciones de una lista permitida (PostGIS ST_* y un puñado
     de agregados y escalares). Esto es lo que corta dblink, lo_*, pg_read_file,
     query_to_xml, set_config, etc. sin tener que enumerarlas.
  5. Solo lee tablas del catálogo de capas, incluidas las de un FROM con comas.

Este validador es la primera barrera, no la única: el SQL validado debe
ejecutarse siempre con agents_gis.service.readonly_gis_cursor (transacción
READ ONLY + statement_timeout).
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Set

# Palabras clave que implican escritura, DDL o cambio de estado de sesión.
_DENY_KEYWORDS = (
    "INSERT", "UPDATE", "DELETE", "MERGE", "DROP", "TRUNCATE", "ALTER", "CREATE",
    "GRANT", "REVOKE", "EXECUTE", "CALL", "DO", "COPY", "VACUUM", "ANALYZE",
    "REINDEX", "CLUSTER", "SET", "RESET", "SHOW", "LOAD", "INTO", "LOCK",
    "LISTEN", "NOTIFY", "PREPARE", "DEALLOCATE", "REFRESH", "COMMENT",
    "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "DECLARE", "FETCH",
)
_DENY_RE = re.compile(r"\b(" + "|".join(_DENY_KEYWORDS) + r")\b", re.IGNORECASE)

_SYSTEM_REF_RE = re.compile(r"\b(pg_\w*|information_schema)\b", re.IGNORECASE)

# Funciones permitidas además de cualquier ST_*.
_ALLOWED_FUNCTIONS = {
    # agregados y ventana
    "count", "sum", "avg", "min", "max", "array_agg", "string_agg",
    "row_number", "rank", "dense_rank",
    # escalares
    "coalesce", "nullif", "greatest", "least", "cast", "round", "abs",
    "floor", "ceil", "lower", "upper", "concat", "length", "trim",
    # set-returning inocuas
    "generate_series", "unnest",
    # PostGIS sin prefijo ST_
    "geometrytype",
}

# Palabras reservadas que pueden ir seguidas de "(" sin ser una llamada.
_PAREN_KEYWORDS = {
    "select", "from", "where", "and", "or", "not", "in", "on", "as", "by",
    "all", "any", "some", "exists", "union", "except", "intersect", "join",
    "lateral", "over", "when", "then", "else", "case", "values", "using",
    "having", "limit", "offset", "distinct", "filter", "partition", "array",
    "with", "recursive", "materialized", "between", "like", "ilike", "is",
}

# Identificador (con o sin comillas dobles) justo antes de un paréntesis.
_CALL_RE = re.compile(r'(?:"([^"]+)"|([A-Za-z_][A-Za-z0-9_$]*))\s*\(')

# Nombre de CTE: <nombre> AS [NOT] [MATERIALIZED] (
_CTE_RE = re.compile(
    r'(?:"([^"]+)"|([A-Za-z_][A-Za-z0-9_]*))\s+AS\s+(?:NOT\s+)?(?:MATERIALIZED\s+)?\(',
    re.IGNORECASE,
)

_FROM_RE = re.compile(r"\b(FROM|JOIN)\b", re.IGNORECASE)

# Palabras que terminan la lista de orígenes de un FROM / JOIN.
_SOURCE_END_RE = re.compile(
    r"\b(WHERE|GROUP|ORDER|LIMIT|OFFSET|HAVING|WINDOW|UNION|EXCEPT|INTERSECT|"
    r"JOIN|INNER|LEFT|RIGHT|FULL|CROSS|NATURAL|ON|USING|FROM)\b",
    re.IGNORECASE,
)

_TABLE_REF_RE = re.compile(
    r'^\s*(?:ONLY\s+)?((?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*)'
    r'(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*))*)',
    re.IGNORECASE,
)


def _mask_string_literals(sql: str) -> str:
    """
    Sustituye el contenido de los literales '...' por espacios, conservando
    longitudes, para que el resto de comprobaciones no vea texto de usuario.
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch != "'":
            out.append(ch)
            i += 1
            continue
        out.append("'")
        i += 1
        closed = False
        while i < n:
            if sql[i] == "'":
                if i + 1 < n and sql[i + 1] == "'":   # comilla escapada ''
                    out.append("  ")
                    i += 2
                    continue
                out.append("'")
                i += 1
                closed = True
                break
            if sql[i] == "\\":
                # E'...\'...' cambia dónde acaba el literal: no lo analizamos.
                raise ValueError("SQL con escapes de barra invertida en literales no permitido")
            out.append(" ")
            i += 1
        if not closed:
            raise ValueError("SQL con literal de texto sin cerrar")
    return "".join(out)


def _normalize_ident(raw: str) -> str:
    """'"Public" . "Parcelas"' → 'public.parcelas'."""
    parts = [p.strip().strip('"').lower() for p in raw.split(".")]
    return ".".join(parts)


def _split_top_level_commas(text: str) -> List[str]:
    items, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(text[start:i])
            start = i + 1
    items.append(text[start:])
    return items


def _source_list_after(masked: str, pos: int) -> str:
    """Texto de la lista de orígenes que sigue a un FROM/JOIN, a profundidad 0."""
    depth, i, n = 0, pos, len(masked)
    while i < n:
        ch = masked[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and (ch.isalpha() or ch == "_"):
            m = _SOURCE_END_RE.match(masked, i)
            if m and (i == 0 or not (masked[i - 1].isalnum() or masked[i - 1] in '_"')):
                break
            # saltar el identificador completo
            while i < n and (masked[i].isalnum() or masked[i] in "_$"):
                i += 1
            continue
        i += 1
    return masked[pos:i]


def _referenced_tables(masked: str) -> Set[str]:
    tables: Set[str] = set()
    for m in _FROM_RE.finditer(masked):
        for item in _split_top_level_commas(_source_list_after(masked, m.end())):
            item = item.strip()
            if not item:
                raise ValueError("SQL con cláusula FROM vacía o mal formada")
            if item.upper().startswith("LATERAL"):
                item = item[len("LATERAL"):].strip()
            if item.startswith("("):
                continue  # subconsulta: sus FROM internos se analizan aparte
            ref = _TABLE_REF_RE.match(item)
            if not ref:
                raise ValueError(f"Origen de datos no reconocido en FROM: '{item[:40]}'")
            rest = item[ref.end():].lstrip()
            if rest.startswith("("):
                continue  # función en FROM: ya validada contra la lista de funciones
            tables.add(_normalize_ident(ref.group(1)))
    return tables


def _allowed_table_set(allowed_tables: Iterable[str]) -> Set[str]:
    allowed: Set[str] = set()
    for t in allowed_tables:
        name = _normalize_ident(str(t))
        if not name:
            continue
        allowed.add(name)
        if "." in name:
            schema, bare = name.split(".", 1)
            # La tabla sin cualificar solo equivale a la del search_path por defecto.
            if schema == "public":
                allowed.add(bare)
        else:
            allowed.add(f"public.{name}")
    return allowed


def validate_sql(
    sql: str,
    allowed_tables: Optional[List[str]] = None,
) -> str:
    """
    Valida el SQL generado por el LLM.

    Devuelve el SQL limpio si es válido.
    Lanza ValueError con el motivo si no lo es.

    :param sql: Sentencia SQL a validar.
    :param allowed_tables: Tablas permitidas ("tabla" o "esquema.tabla").
        Si es None o vacía se omite la whitelist de tablas; los llamantes que
        ejecutan el SQL deben pasarla siempre (ver allowed_sql_tables).
    """
    if not sql or not sql.strip():
        raise ValueError("SQL vacío")

    sql = sql.strip()
    while sql.endswith(";"):
        sql = sql[:-1].rstrip()

    if "\x00" in sql:
        raise ValueError("SQL con caracteres no permitidos")

    masked = _mask_string_literals(sql)

    if "--" in masked or "/*" in masked or "*/" in masked:
        raise ValueError("SQL con comentarios no permitido")
    if "$" in masked:
        raise ValueError("SQL con dollar-quoting o parámetros posicionales no permitido")
    if ";" in masked:
        raise ValueError("Solo se permite una sentencia SQL")
    if masked.count("(") != masked.count(")"):
        raise ValueError("SQL con paréntesis desbalanceados")
    if masked.count('"') % 2:
        raise ValueError("SQL con identificador entre comillas sin cerrar")

    # Debe empezar por SELECT (o CTE: WITH ... SELECT)
    if not re.match(r"^\s*(WITH|SELECT)\b", masked, re.IGNORECASE):
        raise ValueError("Solo se permiten sentencias SELECT")

    # El contenido de los identificadores entre comillas no son palabras clave,
    # pero sí cuentan como nombres de función / tabla más abajo.
    unquoted = re.sub(r'"[^"]*"', lambda m: '"' + "x" * (len(m.group()) - 2) + '"', masked)

    match = _DENY_RE.search(unquoted)
    if match:
        raise ValueError(f"SQL contiene operación no permitida: '{match.group()}'")

    match = _SYSTEM_REF_RE.search(masked)
    if match:
        raise ValueError(f"SQL referencia un catálogo del sistema: '{match.group()}'")

    cte_names = {
        (m.group(1) or m.group(2)).lower() for m in _CTE_RE.finditer(masked)
    }

    for m in _CALL_RE.finditer(masked):
        name = (m.group(1) or m.group(2)).lower()
        if m.group(1) is None and name in _PAREN_KEYWORDS:
            continue
        if name in cte_names:
            continue  # "nombre AS (" de un CTE con lista de columnas
        if name.startswith("st_") or name in _ALLOWED_FUNCTIONS:
            continue
        raise ValueError(f"Función no permitida en SQL: '{name}'")

    referenced = _referenced_tables(masked)

    if allowed_tables:
        allowed_set = _allowed_table_set(allowed_tables) | cte_names
        for table in sorted(referenced):
            if table not in allowed_set:
                raise ValueError(f"Tabla no autorizada en SQL: '{table}'")

    return sql


def referenced_sql_tables(sql: str) -> Set[str]:
    """Tablas ("tabla" o "esquema.tabla", en minúsculas) que lee un SQL ya validado."""
    return _referenced_tables(_mask_string_literals(sql.strip().rstrip(";")))


def layers_for_sql(sql: str, catalog: Iterable[dict], default_schema: str = "public") -> List[dict]:
    """Capas del catálogo a las que hace referencia el SQL (para elegir conexión)."""
    referenced = referenced_sql_tables(sql)
    out = []
    for layer in catalog or []:
        names = _allowed_table_set(allowed_sql_tables([layer], default_schema))
        if names & referenced:
            out.append(layer)
    return out


def allowed_sql_tables(catalog: Iterable[dict], default_schema: str = "public") -> List[str]:
    """
    Lista de tablas ("esquema.tabla") que el SQL del LLM puede leer, a partir
    del catálogo de capas del agente.
    """
    out: List[str] = []
    for layer in catalog or []:
        table = (layer.get("table") or "").strip()
        if not table:
            continue
        if "." in table:
            out.append(table)
            continue
        schema = (layer.get("schema") or default_schema or "public").strip()
        out.append(f"{schema}.{table}")
    return out
