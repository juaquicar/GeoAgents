"""
Servidor MCP de GeoAgents: `POST /mcp`.

Da a un asistente (Claude, ChatGPT, Claude Code...) los agentes GIS del
usuario: preguntarles en lenguaje natural o llamar directamente a sus tools
espaciales, siempre con los permisos de ese usuario.

Transporte Streamable HTTP en su forma mínima: cada petición JSON-RPC recibe
una respuesta `application/json`; no hay sesión ni stream SSE.

Autenticación por `Authorization: Bearer`:
- un access token OAuth 2.1 emitido por `agents_mcp.oauth` (conectores web,
  Claude Code, MCP Inspector), ligado a este recurso;
- o el token de API del usuario (el de `POST /api/token/`), para scripts y
  clientes a los que se les puede dar una cabecera.
"""
import json
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import oauth
from .models import ACCESS_TOKEN_PREFIX, OAUTH_SCOPE, OAuthToken

logger = logging.getLogger(__name__)

SERVER_NAME = "geoagents"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"

INSTRUCTIONS = """\
GeoAgents: GIS agents that answer questions about spatial data in PostGIS.

Each agent has its own layers (tables with geometry) and a set of read-only
spatial tools. Start with `list_agents`, then `describe_agent` to see the
layers, their fields and the values of their category fields.

Two ways to get an answer:
- `ask_agent`: ask in natural language. The agent plans, runs its tools,
  checks the result and writes the answer. Best for a complete question.
  Pass `session_id` back to keep a conversation going.
- `run_gis_tool`: call one spatial tool yourself with exact arguments
  (`list_gis_tools` gives their schemas). Best when you want the raw data or
  to chain several steps your own way.

Coordinates are WGS84 lon/lat. A bbox is {west, south, east, north}. Layer
and field names must be the ones of the agent's catalog. `get_run_geojson`
returns the features an answer refers to.
"""


class ToolError(Exception):
    """Error que se devuelve al cliente como resultado de la tool (isError)."""


# ── Definición de las tools ────────────────────────────────────────────────

_AGENT = {"type": ["string", "integer"], "description": "Agent id or name (see list_agents)."}
_BBOX = {
    "type": "object",
    "description": "Area of interest in WGS84 degrees.",
    "properties": {k: {"type": "number"} for k in ("west", "south", "east", "north")},
    "required": ["west", "south", "east", "north"],
}

TOOLS = [
    {
        "name": "list_agents",
        "description": "GIS agents you can use, with their layers.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "describe_agent",
        "description": (
            "Layers of an agent: geometry type, fields, which fields can be filtered and the values "
            "of the category fields. Read it before asking or calling a tool."
        ),
        "inputSchema": {"type": "object", "properties": {"agent": _AGENT}, "required": ["agent"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "ask_agent",
        "description": (
            "Ask an agent a question in natural language. It plans, runs its spatial tools and returns "
            "the written answer, what it verified and which features answer the question. "
            "Takes from a few seconds to a minute."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": _AGENT,
                "question": {"type": "string", "description": "The question, in any language."},
                "bbox": _BBOX,
                "zoom": {"type": "number", "description": "Map zoom that goes with bbox (optional)."},
                "session_id": {
                    "type": "string",
                    "description": "Returned by a previous ask_agent; pass it to continue that conversation.",
                },
            },
            "required": ["agent", "question"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_gis_tools",
        "description": "Spatial tools an agent may run, with the JSON schema of their arguments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": _AGENT,
                "tool": {"type": "string", "description": "Only this tool (full schema)."},
            },
            "required": ["agent"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "run_gis_tool",
        "description": (
            "Run one spatial tool of an agent with exact arguments and get its raw result. "
            "No language model is involved. All tools are read-only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": _AGENT,
                "tool": {"type": "string", "description": "Tool name, e.g. spatial.query_layer."},
                "args": {"type": "object", "description": "Arguments, following the tool's schema."},
            },
            "required": ["agent", "tool"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_run",
        "description": "A run launched before: status, answer, the steps it executed and their verification.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "integer"}},
            "required": ["run_id"],
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_run_geojson",
        "description": "GeoJSON FeatureCollection with the features a run's answer refers to.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "integer"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "description": "Default 100."},
            },
            "required": ["run_id"],
        },
        "annotations": {"readOnlyHint": True},
    },
]


# ── Ayudas ─────────────────────────────────────────────────────────────────

def _resolve_agent(user, ref):
    from agents_core.access import visible_agents

    agents = visible_agents(user).filter(is_active=True)
    agent = None
    if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
        agent = agents.filter(pk=int(ref)).first()
    if agent is None and isinstance(ref, str) and ref.strip():
        agent = agents.filter(name__iexact=ref.strip()).first()
    if agent is None:
        raise ToolError(f"Agent not found or not available to you: {ref!r}. Use list_agents.")
    return agent


def _resolve_run(user, run_id):
    from agents_core.models import Run

    try:
        run = Run.objects.select_related("agent").filter(user=user, pk=int(run_id)).first()
    except (TypeError, ValueError):
        run = None
    if run is None:
        raise ToolError(f"Run not found: {run_id!r}")
    return run


def _layer_summary(layer: dict, detail: bool) -> dict:
    keys = ("name", "geometry_kind", "schema", "table")
    if detail:
        keys += ("geom_type", "srid", "id_col", "fields", "filter_fields", "field_values")
    return {k: layer[k] for k in keys if layer.get(k) not in (None, "", [], {})}


def _agent_summary(agent) -> dict:
    layers = list(agent.gis_layers_catalog or [])
    return {
        "id": agent.pk,
        "name": agent.name,
        "profile": agent.profile,
        "about": (agent.system_prompt or "").strip()[:400],
        "layers": [layer.get("name") for layer in layers],
        "tool_count": len(agent.tool_allowlist or []),
    }


def _execute(run):
    from agents_core.background import claim_run
    from agents_core.runner import execute_run

    if not claim_run(run):
        raise ToolError("The run is already executing.")
    return execute_run(run)


def _steps_summary(output: dict) -> list:
    steps = []
    for step in output.get("executed_outputs") or []:
        if not isinstance(step, dict):
            continue
        verification = step.get("verification") or {}
        steps.append({k: v for k, v in {
            "id": step.get("id"),
            "tool": step.get("name"),
            "args": step.get("resolved_args") or step.get("args"),
            "ok": step.get("ok"),
            "latency_ms": step.get("latency_ms"),
            "error": step.get("error") or None,
            "verification": verification.get("status"),
        }.items() if v is not None})
    return steps


def _run_summary(run, with_steps: bool = False) -> dict:
    from agents_core.map_selection import selection_for_run

    output = run.output_json if isinstance(run.output_json, dict) else {}
    selection = selection_for_run(run) if run.status == "succeeded" else {}
    counts = (output.get("verification_summary") or {}).get("counts") or {}
    data = {
        "run_id": run.pk,
        "agent": run.agent.name,
        "status": run.status,
        "answer": run.final_text or "",
        "session_id": run.session_id or None,
        "verification": {k: v for k, v in counts.items() if v},
        "map": [
            {"layer": item.get("layer"), "role": item.get("role"), "features": len(item.get("ids") or [])}
            for item in (selection.get("layers") or [])
        ],
    }
    if run.error:
        data["error"] = run.error
    if with_steps:
        data["question"] = (run.input_json or {}).get("goal")
        data["steps"] = _steps_summary(output)
    return data


# ── Tools ──────────────────────────────────────────────────────────────────

def _tool_list_agents(user, args):
    from agents_core.access import visible_agents

    agents = visible_agents(user).filter(is_active=True).order_by("name")
    return {"agents": [_agent_summary(agent) for agent in agents]}


def _tool_describe_agent(user, args):
    agent = _resolve_agent(user, args.get("agent"))
    layers = list(agent.gis_layers_catalog or [])
    return {
        **_agent_summary(agent),
        "layers": [_layer_summary(layer, detail=True) for layer in layers],
        "tools": sorted(agent.tool_allowlist or []),
        "catalog_updated_at": agent.gis_catalog_updated_at,
    }


def _tool_ask_agent(user, args):
    from agents_core.models import Run

    agent = _resolve_agent(user, args.get("agent"))
    question = str(args.get("question") or "").strip()
    if not question:
        raise ToolError("question is required")

    payload = {"goal": question}
    bbox = args.get("bbox")
    if isinstance(bbox, dict):
        try:
            box = {k: float(bbox[k]) for k in ("west", "south", "east", "north")}
        except (KeyError, TypeError, ValueError):
            raise ToolError("bbox needs numeric west, south, east and north")
        payload["map_context"] = {"bbox": box}
        if args.get("zoom") is not None:
            payload["map_context"]["zoom"] = args.get("zoom")

    session_id = str(args.get("session_id") or "").strip()[:64] or uuid.uuid4().hex
    run = Run.objects.create(agent=agent, user=user, input_json=payload, session_id=session_id)
    return _run_summary(_execute(run))


def _tool_list_gis_tools(user, args):
    from agents_tools.introspection import export_tools_catalog

    agent = _resolve_agent(user, args.get("agent"))
    catalog = export_tools_catalog(agent.tool_allowlist or None)
    only = str(args.get("tool") or "").strip()
    if only:
        catalog = [tool for tool in catalog if tool["name"] == only]
        if not catalog:
            raise ToolError(f"Tool not available for this agent: {only}")
    return {"agent": agent.name, "tools": catalog}


def _tool_run_gis_tool(user, args):
    from agents_core.models import Run

    agent = _resolve_agent(user, args.get("agent"))
    tool = str(args.get("tool") or "").strip()
    tool_args = args.get("args") or {}
    if not tool:
        raise ToolError("tool is required")
    if not isinstance(tool_args, dict):
        raise ToolError("args must be an object")
    allowlist = set(agent.tool_allowlist or [])
    if allowlist and tool not in allowlist:
        raise ToolError(f"Tool not available for this agent: {tool}. Use list_gis_tools.")

    run = Run.objects.create(
        agent=agent, user=user, input_json={"tool_call": {"name": tool, "args": tool_args}},
    )
    run = _execute(run)
    output = run.output_json if isinstance(run.output_json, dict) else {}
    if run.status != "succeeded":
        raise ToolError(output.get("error") or run.error or "The tool failed")
    return {"run_id": run.pk, "tool": tool, "data": output.get("data")}


def _tool_get_run(user, args):
    return _run_summary(_resolve_run(user, args.get("run_id")), with_steps=True)


def _tool_get_run_geojson(user, args):
    from agents_core.map_selection import selection_for_run, selection_to_features
    from agents_gis.context import _current_agent, set_agent_context

    run = _resolve_run(user, args.get("run_id"))
    try:
        limit = max(1, min(int(args.get("limit") or 100), 500))
    except (TypeError, ValueError):
        limit = 100
    token = set_agent_context(run.agent)
    try:
        features, truncated = selection_to_features(
            selection_for_run(run), list(run.agent.gis_layers_catalog or []), limit
        )
    finally:
        _current_agent.reset(token)
    return {"type": "FeatureCollection", "features": features, "run_id": run.pk, "truncated": truncated}


TOOL_HANDLERS = {
    "list_agents": _tool_list_agents,
    "describe_agent": _tool_describe_agent,
    "ask_agent": _tool_ask_agent,
    "list_gis_tools": _tool_list_gis_tools,
    "run_gis_tool": _tool_run_gis_tool,
    "get_run": _tool_get_run,
    "get_run_geojson": _tool_get_run_geojson,
}


def call_tool(user, name, arguments):
    handler = TOOL_HANDLERS[name]   # KeyError = tool desconocida
    try:
        payload = handler(user, arguments or {})
    except ToolError as exc:
        return {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}

    text = json.dumps(payload, ensure_ascii=False, default=str)
    limit = int(getattr(settings, "AGENTS_MCP_MAX_RESULT_CHARS", 60000))
    if len(text) > limit:
        # Un resultado enorme no cabe en el contexto del asistente: se corta y
        # se dice, para que pida menos (limit, filtros, bbox más pequeño).
        return {
            "content": [{"type": "text", "text": (
                text[:limit]
                + f"\n\n[Result cut: {len(text)} characters, only the first {limit} are shown. "
                "Ask for less: a lower limit, filters or a smaller bbox.]"
            )}],
            "isError": False,
        }
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": json.loads(text),
        "isError": False,
    }


# ── JSON-RPC ───────────────────────────────────────────────────────────────

def _rpc_error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _rpc_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def handle_message(user, message):
    """Respuesta JSON-RPC, o None si era una notificación."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _rpc_error(None, -32600, "Invalid Request")
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    is_notification = "id" not in message
    if not isinstance(method, str):
        return None if is_notification else _rpc_error(request_id, -32600, "Invalid Request")
    if is_notification:
        return None

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _rpc_result(request_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "GeoAgents", "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _rpc_result(request_id, {})
    if method == "tools/list":
        return _rpc_result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _rpc_error(request_id, -32602, "arguments must be an object")
        if name not in TOOL_HANDLERS:
            return _rpc_error(request_id, -32602, f"Unknown tool: {name}")
        try:
            return _rpc_result(request_id, call_tool(user, name, arguments))
        except Exception:
            logger.exception("MCP: tool %s failed", name)
            return _rpc_error(request_id, -32603, "Internal error running the tool")
    if method in ("prompts/list", "resources/list", "resources/templates/list"):
        key = {"prompts/list": "prompts", "resources/list": "resources"}.get(method, "resourceTemplates")
        return _rpc_result(request_id, {key: []})
    return _rpc_error(request_id, -32601, f"Method not supported: {method}")


# ── Autenticación ──────────────────────────────────────────────────────────

def _authenticate(request):
    """Usuario del Bearer, o None. El motivo del rechazo va al log, nunca el token."""
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if not header.lower().startswith("bearer "):
        return None   # primer paso normal de un conector: aún no tiene token
    raw = header[7:].strip()

    if raw.startswith(ACCESS_TOKEN_PREFIX):
        token = oauth.resolve_access_token(raw)
        if token is None:
            logger.warning("MCP: 401, unknown, expired or revoked OAuth token")
            return None
        expected = f"{oauth.public_origin(request)}{oauth.MCP_PATH}"
        if token.resource and not oauth.same_resource(token.resource, expected):
            logger.warning(
                "MCP: 401, OAuth token of another resource (client=%s user=%s resource=%r)",
                token.client.client_id, token.user_id, token.resource,
            )
            return None
        now = timezone.now()
        if token.last_used_at is None or token.last_used_at < now - timedelta(minutes=1):
            OAuthToken.objects.filter(pk=token.pk).update(last_used_at=now)
        return token.user

    from rest_framework.authtoken.models import Token

    api_token = Token.objects.select_related("user").filter(key=raw).first()
    if api_token is None or not api_token.user.is_active:
        logger.warning("MCP: 401, unknown API token")
        return None
    return api_token.user


def _unauthorized(request):
    response = JsonResponse(_rpc_error(None, -32001, "Missing, expired or revoked access token"), status=401)
    # RFC 9728: el puntero a los metadatos del recurso es lo que hace que el
    # cliente empiece el flujo OAuth. Se anuncia la URL exacta que usó.
    origin = oauth.public_origin(request)
    response["WWW-Authenticate"] = (
        'Bearer realm="geoagents", '
        f'resource_metadata="{origin}/.well-known/oauth-protected-resource{request.path}", '
        f'scope="{OAUTH_SCOPE}"'
    )
    return response


def _cors(response):
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Headers"] = "Authorization, Content-Type, MCP-Protocol-Version, Mcp-Session-Id"
    response["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response["Access-Control-Expose-Headers"] = "WWW-Authenticate"
    return response


@csrf_exempt
@oauth.require_mcp
def mcp_endpoint(request):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    if request.method != "POST":
        response = HttpResponse(status=405)
        response["Allow"] = "POST"
        return _cors(response)

    user = _authenticate(request)
    if user is None:
        return _cors(_unauthorized(request))
    try:
        message = json.loads(request.body.decode("utf-8") or "null")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _cors(JsonResponse(_rpc_error(None, -32700, "Parse error"), status=400))

    if isinstance(message, list):
        responses = [r for r in (handle_message(user, item) for item in message) if r]
        if not responses:
            return _cors(HttpResponse(status=202))
        return _cors(JsonResponse(responses, safe=False))
    response = handle_message(user, message)
    if response is None:
        return _cors(HttpResponse(status=202))
    return _cors(JsonResponse(response))


@oauth.require_mcp
def health(request):
    return _cors(JsonResponse({"status": "ok", "server": SERVER_NAME, "version": SERVER_VERSION}))
