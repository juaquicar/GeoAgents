import threading
import time
from contextlib import contextmanager

from django.conf import settings
from django.db import connections, close_old_connections, transaction


# ── Límites de sesión para BDs GIS de agentes ──────────────────────────────

def gis_statement_timeout_ms() -> int:
    """Timeout por sentencia en las consultas GIS (0 = sin límite)."""
    return int(getattr(settings, "AGENTS_GIS_STATEMENT_TIMEOUT_MS", 30000) or 0)


def _gis_session_options() -> str:
    """
    Parámetros de arranque de sesión para las conexiones GIS de agentes:
    solo lectura y statement_timeout. Las tools GIS únicamente hacen SELECT,
    así que la sesión entera puede ser read-only.

    Se envían como `options` de libpq. Si la BD está detrás de un pooler que
    no admite parámetros de arranque (PgBouncer sin ignore_startup_parameters),
    desactivar con AGENTS_GIS_SESSION_GUARDS=False.
    """
    if not getattr(settings, "AGENTS_GIS_SESSION_GUARDS", True):
        return ""
    parts = ["-c default_transaction_read_only=on"]
    timeout_ms = gis_statement_timeout_ms()
    if timeout_ms > 0:
        parts.append(f"-c statement_timeout={timeout_ms}")
    return " ".join(parts)


# ── Plazo por step ─────────────────────────────────────────────────────────

class StepTimeout(TimeoutError):
    """El step agotó su timeout_s antes de lanzar la consulta."""


@contextmanager
def step_deadline(timeout_s):
    """
    Acota las consultas GIS lanzadas dentro del bloque al tiempo que le queda
    al step. Con timeout_s vacío o 0 no hace nada.

    Al salir restaura statement_timeout en las conexiones usadas: son
    thread-local y pueden reutilizarse (el alias de settings es también la BD
    del ORM), así que no debe quedar un timeout corto pegado a la sesión.
    """
    from agents_gis.context import _step_deadline

    try:
        timeout_s = float(timeout_s or 0)
    except (TypeError, ValueError):
        timeout_s = 0.0
    if timeout_s <= 0:
        yield
        return

    state = {"deadline": time.monotonic() + timeout_s, "conns": []}
    token = _step_deadline.set(state)
    try:
        yield
    finally:
        _step_deadline.reset(token)
        for conn in state["conns"]:
            try:
                if conn.connection is not None and not conn.needs_rollback:
                    with conn.cursor() as cur:
                        cur.execute("RESET statement_timeout")
            except Exception:
                # Conexión rota o cerrada: no queda sesión que restaurar.
                pass


def _apply_step_deadline(conn) -> None:
    """Fija statement_timeout al tiempo restante del step (si hay plazo activo)."""
    from agents_gis.context import get_step_deadline

    state = get_step_deadline()
    if state is None:
        return
    remaining_ms = int((state["deadline"] - time.monotonic()) * 1000)
    if remaining_ms <= 0:
        raise StepTimeout("step timeout exceeded before query")
    global_ms = gis_statement_timeout_ms()
    if global_ms > 0:
        remaining_ms = min(remaining_ms, global_ms)
    with conn.cursor() as cur:
        cur.execute(f"SET statement_timeout = {int(remaining_ms)}")
    if conn not in state["conns"]:
        state["conns"].append(conn)


# ── Registro de aliases de agente ──────────────────────────────────────────

# Las oleadas paralelas del runner registran aliases desde varios hilos.
_alias_lock = threading.Lock()


def _make_agent_db_cfg(conn_cfg: dict) -> dict:
    """
    Construye el dict de configuración de BD con todos los defaults
    que Django 6 espera (los inyecta via configure_settings solo al arrancar,
    no al añadir aliases dinámicamente).
    """
    options = {}
    if conn_cfg.get("sslmode"):
        options["sslmode"] = conn_cfg["sslmode"]
    session_options = _gis_session_options()
    if session_options:
        options["options"] = session_options
    return {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": conn_cfg.get("db_name", ""),
        "USER": conn_cfg.get("user", ""),
        "PASSWORD": conn_cfg.get("password", "") or "",
        "HOST": conn_cfg.get("host", ""),
        "PORT": str(conn_cfg.get("port", 5432)),
        # Defaults que Django 6 no inyecta en aliases dinámicos
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False,
        "TIME_ZONE": None,
        "OPTIONS": options,
        "TEST": {
            "CHARSET": None, "COLLATION": None,
            "MIGRATE": True, "MIRROR": None, "NAME": None,
        },
    }


def get_or_register_agent_alias(agent_pk: int, conn_cfg: dict) -> str:
    """
    Registra la BD de un agente como alias Django (idempotente) y devuelve el alias.
    Formato: _agent_<pk>__<conn_alias>
    """
    alias = f"_agent_{agent_pk}__{conn_cfg.get('alias', 'default')}"
    db_cfg = _make_agent_db_cfg(conn_cfg)

    with _alias_lock:
        current_cfg = connections.databases.get(alias)
        if current_cfg != db_cfg:
            connections.databases[alias] = db_cfg
            if current_cfg is not None:
                # Forzar nueva conexión cuando cambian host/db/credenciales.
                try:
                    connections[alias].close()
                except Exception:
                    pass
            # Limpiar el wrapper cacheado para forzar recreación con la nueva config
            try:
                delattr(connections._connections, alias)
            except AttributeError:
                pass
    return alias


# ── Conexión GIS (context-aware) ───────────────────────────────────────────

def _agent_conn_cfg_for_layer(agent, layer_cfg: dict = None) -> dict:
    """Config de conexión del agente que corresponde a una capa (o la default)."""
    conns = agent.gis_db_connections
    conn_cfg = None
    if layer_cfg and layer_cfg.get("_db_alias"):
        db_alias_name = layer_cfg["_db_alias"]
        conn_cfg = next((c for c in conns if c.get("alias") == db_alias_name), None)
        if conn_cfg is None:
            raise ValueError(
                f"La capa '{layer_cfg.get('name')}' apunta a la conexión "
                f"'{db_alias_name}', que ya no existe en el agente. "
                "Vuelve a inspeccionar el catálogo."
            )
    if not conn_cfg:
        conn_cfg = next((c for c in conns if c.get("is_default")), None) or conns[0]
    return conn_cfg


def resolve_gis_alias(*layer_cfgs) -> str:
    """
    Alias Django de la BD donde viven las capas indicadas.

    Con varias capas, todas deben estar en la misma conexión: una sentencia SQL
    no puede cruzar bases de datos, así que se rechaza en vez de consultar la
    BD equivocada.
    """
    from agents_gis.context import get_current_agent
    agent = get_current_agent()
    layers = [l for l in layer_cfgs if l]

    if not (agent and agent.gis_db_connections):
        return getattr(settings, "AGENTS_GIS_DB_ALIAS", "default")

    if not layers:
        return get_or_register_agent_alias(agent.pk, _agent_conn_cfg_for_layer(agent))

    resolved = {}
    for layer in layers:
        conn_cfg = _agent_conn_cfg_for_layer(agent, layer)
        resolved.setdefault(conn_cfg.get("alias", "default"), conn_cfg)

    if len(resolved) > 1:
        names = ", ".join(
            f"{l.get('name')}→{_agent_conn_cfg_for_layer(agent, l).get('alias', 'default')}"
            for l in layers
        )
        raise ValueError(
            f"Las capas están en conexiones GIS distintas ({names}); "
            "esta operación necesita que estén en la misma base de datos."
        )

    return get_or_register_agent_alias(agent.pk, next(iter(resolved.values())))


def get_gis_connection(*layer_cfgs):
    """
    Devuelve la conexión de BD para las herramientas GIS.

    Orden de resolución:
    1. Si hay un agente en contexto con gis_db_connections:
       a. Si las capas tienen '_db_alias', usa esa conexión del agente.
       b. Si no, usa la conexión marcada como is_default (o la primera).
    2. Fallback: alias de settings.AGENTS_GIS_DB_ALIAS.

    Pasa siempre las capas que intervienen en la consulta: sin ellas se usa la
    conexión por defecto, que es incorrecta para capas de otra conexión.
    """
    alias = resolve_gis_alias(*layer_cfgs)

    close_old_connections()
    conn = connections[alias]
    # Django 6 requiere PG≥14, pero las BDs GIS de agentes pueden ser versiones
    # anteriores (ej. PG 10). Silenciamos el check de versión solo en esta
    # conexión de instancia; no afecta a ninguna otra conexión del proceso.
    conn.check_database_version_supported = lambda: None
    try:
        conn.ensure_connection()
    except Exception:
        conn.close()
        conn.check_database_version_supported = lambda: None
        conn.ensure_connection()
    _apply_step_deadline(conn)
    return conn


@contextmanager
def readonly_gis_cursor(*layer_cfgs):
    """
    Cursor dentro de una transacción READ ONLY con statement_timeout.

    Es la única vía para ejecutar SQL que no hemos construido nosotros
    (final_sql del LLM): aunque el validador falle, PostgreSQL rechaza
    cualquier escritura y corta las consultas largas. Funciona también sobre
    el alias de settings, donde no hay límites de sesión.
    """
    conn = get_gis_connection(*layer_cfgs)
    with transaction.atomic(using=conn.alias):
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            timeout_ms = gis_statement_timeout_ms()
            if timeout_ms > 0:
                cur.execute("SET LOCAL statement_timeout = %s", [timeout_ms])
            yield cur


# ── Schema GIS (context-aware) ─────────────────────────────────────────────

def get_gis_schema(layer_cfg: dict = None) -> str:
    """
    Devuelve el esquema PostgreSQL para las capas GIS.
    Con layer_cfg, el de la conexión a la que pertenece esa capa.
    """
    from agents_gis.context import get_current_agent
    agent = get_current_agent()
    if agent and agent.gis_db_connections:
        return _agent_conn_cfg_for_layer(agent, layer_cfg).get("schema") or "public"
    return getattr(settings, "AGENTS_GIS_SCHEMA", "public")


# ── Catálogo de capas (context-aware) ──────────────────────────────────────

def get_agent_gis_layers(agent=None) -> list:
    """
    Devuelve el catálogo de capas activo.
    Prioridad: agente pasado > agente en contexto > settings.AGENTS_GIS_LAYERS.
    """
    if agent is None:
        from agents_gis.context import get_current_agent
        agent = get_current_agent()
    if agent:
        return list(agent.gis_layers_catalog or [])
    return list(getattr(settings, "AGENTS_GIS_LAYERS", []))


def _get_layer_cfg(layer_name: str):
    """Busca la configuración de una capa por nombre (context-aware)."""
    from agents_gis.context import get_current_agent
    agent = get_current_agent()
    layers = (agent.gis_layers_catalog or []) if agent else getattr(settings, "AGENTS_GIS_LAYERS", [])
    for layer in layers:
        if layer.get("name") == layer_name:
            return layer
    return None


# ── Utilidades SQL ─────────────────────────────────────────────────────────

def qualified_table(layer_cfg: dict) -> str:
    """Devuelve schema.tabla o solo tabla según la configuración."""
    schema = layer_cfg.get("schema") or get_gis_schema(layer_cfg)
    table = layer_cfg["table"]
    if schema and schema != "public":
        return f'"{schema}"."{table}"'
    return f'"{table}"'


def quote_col(name: str) -> str:
    """Envuelve un nombre de columna en comillas dobles."""
    return f'"{name}"'


def get_layer_srid(layer_cfg: dict) -> int:
    """Devuelve el SRID de la capa (campo 'srid' o '_srid', por defecto 4326)."""
    return int(layer_cfg.get("srid") or layer_cfg.get("_srid") or 4326)


def geom_to_4326(expr: str, srid: int) -> str:
    """Envuelve una expresión de geometría con ST_Transform a 4326 si el SRID no es 4326."""
    if srid == 4326:
        return expr
    return f"ST_Transform({expr}, 4326)"


def bbox_in_layer_srid(srid: int) -> str:
    """SQL fragment para un envelope de bbox 4326 convertido al SRID de la capa."""
    if srid == 4326:
        return "ST_MakeEnvelope(%s, %s, %s, %s, 4326)"
    return f"ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), {srid})"


def radius_bbox_prefilter(qgeom: str, srid: int, lon: float, lat: float, radius_m: float):
    """
    Condición `geom && caja` (indexable con GIST) que contiene todo lo que está
    a radius_m del punto. Devuelve (sql, params), o ("", []) cuando no es
    seguro acotar por caja.

    Es solo un prefiltro: el resultado exacto lo sigue dando ST_DWithin. La
    caja lleva un 10 % + 10 m de margen para absorber la distorsión del buffer
    geodésico y de la reproyección. Cerca de los polos o del antimeridiano la
    caja deja de ser fiable, y ahí no se aplica.
    """
    if not (0 < radius_m <= 100_000) or abs(lat) > 80 or abs(lon) > 178:
        return "", []
    box = (
        "ST_Envelope(ST_Buffer("
        "ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)::geometry)"
    )
    if srid != 4326:
        # Se densifica antes de reproyectar: los lados de la caja se curvan.
        box = f"ST_Envelope(ST_Transform(ST_Segmentize({box}, 0.01), {int(srid)}))"
    return f"{qgeom} && {box}", [lon, lat, radius_m * 1.1 + 10.0]


def point_in_layer_srid(srid: int) -> str:
    """SQL fragment para un punto lon/lat 4326 convertido al SRID de la capa."""
    if srid == 4326:
        return "ST_SetSRID(ST_MakePoint(%s, %s), 4326)"
    return f"ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), {srid})"


def _json_safe(value):
    """Convierte tipos no serializables a JSON a su representación string."""
    import datetime
    import decimal
    import uuid
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return None
    return value


def _fetchall_dict(cursor):
    cols = [c[0] for c in cursor.description]
    return [
        {k: _json_safe(v) for k, v in zip(cols, row)}
        for row in cursor.fetchall()
    ]
