"""
Authorization Server OAuth 2.1 del servidor MCP.

Los conectores de los asistentes (Claude.ai, ChatGPT) solo admiten un servidor
MCP remoto por URL + OAuth, y Claude Code o MCP Inspector hacen el mismo flujo.
Lo que descubren y usan:

  1. GET  /.well-known/oauth-protected-resource[/mcp]   (RFC 9728)
  2. GET  /.well-known/oauth-authorization-server       (RFC 8414)
  3. POST /mcp/oauth/register     alta dinámica del cliente (RFC 7591)
  4. GET/POST /mcp/oauth/authorize   login + consentimiento, código con PKCE
  5. POST /mcp/oauth/token        authorization_code | refresh_token

Reglas de seguridad:
- PKCE S256 obligatorio (ni `plain` ni ausencia de challenge).
- Códigos de un solo uso y vida corta, ligados a cliente, redirect_uri y challenge.
- redirect_uri con comparación exacta; solo https, o http en loopback.
- Secretos, códigos y tokens guardados solo como hash; nunca se escriben en el log.
- El token queda ligado al recurso pedido (RFC 8707) y el refresh rota en cada
  uso: presentar uno ya usado revoca todos los del cliente para ese usuario.
- Límite de peticiones en el alta, el login y el token.
"""
import base64
import hashlib
import json
import logging
import secrets
import time
from datetime import timedelta
from urllib.parse import urlencode, urlparse, urlsplit

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.core.cache import cache
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import OAUTH_SCOPE, OAuthClient, OAuthCode, OAuthToken, hash_secret

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
_REGISTER_RATE = 10   # altas por IP y minuto
_LOGIN_RATE = 10      # intentos de login por IP y minuto
_TOKEN_RATE = 60      # llamadas a /token por cliente y minuto


# ── Utilidades ─────────────────────────────────────────────────────────────

def mcp_enabled() -> bool:
    return bool(getattr(settings, "AGENTS_MCP_ENABLED", True))


def require_mcp(view):
    """404 en todo el servidor MCP cuando está desactivado."""
    def wrapped(request, *args, **kwargs):
        if not mcp_enabled():
            raise Http404()
        return view(request, *args, **kwargs)
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def public_origin(request) -> str:
    """
    URL pública del servidor, sin barra final. `AGENTS_PUBLIC_BASE_URL` manda;
    si no está, la de la petición (que detrás de un proxy o de un túnel es la
    pública gracias a Host y X-Forwarded-Proto).
    """
    configured = (getattr(settings, "AGENTS_PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
    return configured or request.build_absolute_uri("/").rstrip("/")


def _json(data, status=200):
    response = JsonResponse(data, status=status)
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    # Sin cookies de por medio: cualquier origen puede leer la respuesta
    # (clientes MCP que corren en un navegador, como MCP Inspector).
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Headers"] = "Authorization, Content-Type, MCP-Protocol-Version"
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def _oauth_error(error, description="", status=400):
    return _json({"error": error, "error_description": description}, status=status)


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR") or "unknown"


def _rate_ok(key: str, limit: int) -> bool:
    cache_key = f"mcpoauth:{key}:{int(time.time() // 60)}"
    count = cache.get(cache_key, 0)
    if count >= limit:
        return False
    cache.set(cache_key, count + 1, timeout=90)
    return True


def valid_redirect_uri(uri) -> bool:
    """https obligatorio, salvo loopback (clientes nativos como Claude Code)."""
    if not isinstance(uri, str) or not uri or len(uri) > 500:
        return False
    try:
        parsed = urlparse(uri)
    except ValueError:
        return False
    if parsed.fragment:
        return False
    if parsed.scheme == "https" and parsed.netloc:
        return True
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")


def verify_pkce(code_verifier, code_challenge) -> bool:
    if not code_verifier or not code_challenge or not (43 <= len(code_verifier) <= 128):
        return False
    try:
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    except UnicodeEncodeError:
        return False
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(expected, code_challenge)


def same_resource(a: str, b: str) -> bool:
    return (a or "").rstrip("/") == (b or "").rstrip("/")


def _redirect_with_params(request, redirect_uri, params):
    params = dict(params)
    params.setdefault("iss", public_origin(request))
    separator = "&" if urlsplit(redirect_uri).query else "?"
    return HttpResponseRedirect(f"{redirect_uri}{separator}{urlencode(params)}")


# ── Metadatos de descubrimiento ────────────────────────────────────────────

@require_mcp
@require_http_methods(["GET", "OPTIONS"])
def protected_resource_metadata(request, resource_path=""):
    """RFC 9728: dice qué Authorization Server protege el recurso MCP."""
    origin = public_origin(request)
    path = f"/{resource_path}" if resource_path else MCP_PATH
    return _json({
        "resource": f"{origin}{path}",
        "resource_name": "GeoAgents MCP",
        "authorization_servers": [origin],
        "scopes_supported": [OAUTH_SCOPE],
        "bearer_methods_supported": ["header"],
    })


@require_mcp
@require_http_methods(["GET", "OPTIONS"])
def authorization_server_metadata(request, resource_path=""):
    """RFC 8414: endpoints y capacidades del Authorization Server."""
    origin = public_origin(request)
    return _json({
        "issuer": origin,
        "authorization_endpoint": f"{origin}/mcp/oauth/authorize",
        "token_endpoint": f"{origin}/mcp/oauth/token",
        "registration_endpoint": f"{origin}/mcp/oauth/register",
        "scopes_supported": [OAUTH_SCOPE],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": list(OAuthClient.AUTH_METHODS),
        "code_challenge_methods_supported": ["S256"],
        "authorization_response_iss_parameter_supported": True,
    })


# ── Alta dinámica de clientes (RFC 7591) ───────────────────────────────────

@csrf_exempt
@require_mcp
@require_http_methods(["POST", "OPTIONS"])
def register(request):
    if request.method == "OPTIONS":
        return _json({})
    if not _rate_ok(f"register:{_client_ip(request)}", _REGISTER_RATE):
        return _oauth_error("temporarily_unavailable", "Rate limit", status=429)

    try:
        body = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, ValueError):
        return _oauth_error("invalid_client_metadata", "Invalid JSON")
    if not isinstance(body, dict):
        return _oauth_error("invalid_client_metadata", "The JSON body must be an object")

    redirect_uris = body.get("redirect_uris") or []
    if not isinstance(redirect_uris, list) or not redirect_uris:
        return _oauth_error("invalid_redirect_uri", "redirect_uris is required")
    if len(redirect_uris) > 5:
        return _oauth_error("invalid_redirect_uri", "Too many redirect_uris")
    for uri in redirect_uris:
        if not valid_redirect_uri(uri):
            return _oauth_error("invalid_redirect_uri", f"Invalid redirect_uri: {str(uri)[:80]}")

    auth_method = body.get("token_endpoint_auth_method") or "none"
    if auth_method not in OAuthClient.AUTH_METHODS:
        return _oauth_error("invalid_client_metadata", "Unsupported token_endpoint_auth_method")

    client = OAuthClient(
        client_id=OAuthClient.new_client_id(),
        client_name=str(body.get("client_name") or "")[:200],
        redirect_uris=redirect_uris,
        token_endpoint_auth_method=auth_method,
    )
    raw_secret = None
    if auth_method != "none":
        raw_secret = secrets.token_urlsafe(32)
        client.client_secret_hash = hash_secret(raw_secret)
    client.save()
    logger.info("MCP OAuth: client %s registered (%s)", client.client_id, auth_method)

    response = {
        "client_id": client.client_id,
        "client_id_issued_at": int(client.created_at.timestamp()),
        "redirect_uris": client.redirect_uris,
        "token_endpoint_auth_method": auth_method,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": OAUTH_SCOPE,
    }
    if client.client_name:
        response["client_name"] = client.client_name
    if raw_secret is not None:
        response["client_secret"] = raw_secret
        response["client_secret_expires_at"] = 0
    return _json(response, status=201)


# ── Autorización: login + consentimiento ───────────────────────────────────

_AUTHORIZE_PARAMS = (
    "response_type", "client_id", "redirect_uri", "state", "code_challenge",
    "code_challenge_method", "scope", "resource",
)


def _parse_authorize_request(params):
    """
    Devuelve (contexto, error_redirigible, error_fatal). Un error es fatal
    cuando el cliente o su redirect_uri no son de fiar: entonces no se redirige
    a ningún sitio y se muestra en pantalla.
    """
    client_id = params.get("client_id")
    redirect_uri = params.get("redirect_uri")
    if not client_id or not redirect_uri:
        return None, None, "client_id or redirect_uri is missing."
    client = OAuthClient.objects.filter(client_id=client_id).first()
    if client is None:
        return None, None, "Unknown client_id."
    if not client.allows_redirect(redirect_uri):
        return None, None, "redirect_uri does not match the one registered for this client."

    if params.get("response_type") != "code":
        return None, (redirect_uri, "unsupported_response_type", "Only response_type=code"), None
    if not params.get("code_challenge"):
        return None, (redirect_uri, "invalid_request", "PKCE is required (code_challenge)"), None
    if (params.get("code_challenge_method") or "plain") != "S256":
        return None, (redirect_uri, "invalid_request", "code_challenge_method must be S256"), None

    return {
        "client": client,
        "redirect_uri": redirect_uri,
        "state": params.get("state") or "",
        "code_challenge": params.get("code_challenge"),
        "resource": params.get("resource") or "",
    }, None, None


@never_cache
@require_mcp
@require_http_methods(["GET", "POST"])
def authorize(request):
    source = request.POST if request.method == "POST" else request.GET
    ctx, redirectable, fatal = _parse_authorize_request(source)
    if fatal:
        return render(request, "agents_mcp/error.html", {"error": fatal}, status=400)
    if redirectable:
        redirect_uri, error, description = redirectable
        params = {"error": error, "error_description": description}
        if source.get("state"):
            params["state"] = source.get("state")
        return _redirect_with_params(request, redirect_uri, params)

    action = source.get("action") if request.method == "POST" else ""
    login_error = ""
    if action == "login":
        if not _rate_ok(f"login:{_client_ip(request)}", _LOGIN_RATE):
            login_error = "Too many attempts. Wait a minute."
        else:
            user = authenticate(
                request, username=source.get("username") or "", password=source.get("password") or ""
            )
            if user is not None and user.is_active:
                login(request, user)
            else:
                login_error = "Wrong username or password."
    elif action == "logout":
        logout(request)

    page = {
        "client_name": ctx["client"].client_name or "MCP client",
        "redirect_hostname": urlsplit(ctx["redirect_uri"]).hostname or "",
        "params": [(name, source.get(name) or "") for name in _AUTHORIZE_PARAMS],
        "login_error": login_error,
    }
    if not request.user.is_authenticated:
        return render(request, "agents_mcp/authorize.html", {**page, "step": "login"})
    if action != "decide":
        return render(request, "agents_mcp/authorize.html", {
            **page, "step": "consent", "username": request.user.get_username(),
        })

    def back(params):
        if ctx["state"]:
            params["state"] = ctx["state"]
        return _redirect_with_params(request, ctx["redirect_uri"], params)

    if source.get("decision") != "allow":
        return back({"error": "access_denied", "error_description": "The user denied access."})

    _code, raw_code = OAuthCode.issue(
        client=ctx["client"],
        user=request.user,
        redirect_uri=ctx["redirect_uri"],
        code_challenge=ctx["code_challenge"],
        resource=ctx["resource"],
    )
    logger.info("MCP OAuth: code issued client=%s user=%s", ctx["client"].client_id, request.user.pk)
    return back({"code": raw_code})


# ── Token ──────────────────────────────────────────────────────────────────

def _authenticate_client(request):
    client_id = request.POST.get("client_id")
    client_secret = request.POST.get("client_secret")

    header = request.headers.get("Authorization", "")
    if header[:6].lower() == "basic ":
        try:
            decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None, _oauth_error("invalid_client", "Malformed Basic auth", status=401)
        basic_id, _, basic_secret = decoded.partition(":")
        client_id = client_id or basic_id
        client_secret = client_secret or basic_secret

    if not client_id:
        return None, _oauth_error("invalid_client", "client_id is required", status=401)
    client = OAuthClient.objects.filter(client_id=client_id).first()
    if client is None or not client.verify_secret(client_secret):
        return None, _oauth_error("invalid_client", "Client authentication failed", status=401)
    return client, None


@csrf_exempt
@require_mcp
@require_http_methods(["POST", "OPTIONS"])
def token(request):
    if request.method == "OPTIONS":
        return _json({})
    client, error = _authenticate_client(request)
    if error is not None:
        return error
    if not _rate_ok(f"token:{client.client_id}", _TOKEN_RATE):
        return _oauth_error("temporarily_unavailable", "Rate limit", status=429)

    grant_type = request.POST.get("grant_type")
    if grant_type == "authorization_code":
        return _grant_authorization_code(request, client)
    if grant_type == "refresh_token":
        return _grant_refresh_token(request, client)
    return _oauth_error("unsupported_grant_type", f"Unsupported grant_type: {grant_type}")


def _token_response(token_obj, raw_access, raw_refresh):
    return _json({
        "access_token": raw_access,
        "token_type": "Bearer",
        "expires_in": OAuthToken.access_ttl_seconds(),
        "refresh_token": raw_refresh,
        "scope": token_obj.scope,
    })


def _purge_expired():
    """Limpieza de paso: lo caducado hace tiempo ya no sirve ni para auditar."""
    now = timezone.now()
    OAuthCode.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
    OAuthToken.objects.filter(refresh_expires_at__lt=now - timedelta(days=7)).delete()


def _grant_authorization_code(request, client):
    raw_code = request.POST.get("code")
    if not raw_code:
        return _oauth_error("invalid_request", "code is required")

    code = OAuthCode.objects.select_related("user").filter(code_hash=hash_secret(raw_code)).first()
    if code is None or not code.is_valid():
        return _oauth_error("invalid_grant", "Invalid, expired or already used code")

    # Un solo uso: se consume antes de cualquier otra comprobación.
    code.consumed_at = timezone.now()
    code.save(update_fields=["consumed_at"])

    if code.client_id != client.id:
        return _oauth_error("invalid_grant", "The code does not belong to this client")
    if code.redirect_uri != request.POST.get("redirect_uri"):
        return _oauth_error("invalid_grant", "redirect_uri does not match")
    if not verify_pkce(request.POST.get("code_verifier"), code.code_challenge):
        return _oauth_error("invalid_grant", "Invalid PKCE code_verifier")
    if not code.user.is_active:
        return _oauth_error("invalid_grant", "The user is disabled")

    _purge_expired()
    token_obj, raw_access, raw_refresh = OAuthToken.issue(
        client=client, user=code.user, scope=code.scope, resource=code.resource,
    )
    OAuthClient.objects.filter(pk=client.pk).update(last_used_at=timezone.now())
    logger.info("MCP OAuth: access token issued client=%s user=%s", client.client_id, code.user_id)
    return _token_response(token_obj, raw_access, raw_refresh)


def _grant_refresh_token(request, client):
    raw_refresh = request.POST.get("refresh_token")
    if not raw_refresh:
        return _oauth_error("invalid_request", "refresh_token is required")

    old = OAuthToken.objects.select_related("user").filter(
        refresh_token_hash=hash_secret(raw_refresh)
    ).first()
    if old is None or old.client_id != client.id:
        return _oauth_error("invalid_grant", "Invalid refresh_token")
    if old.revoked_at is not None:
        # Un refresh ya rotado que vuelve a aparecer es señal de robo: se corta
        # toda la familia de tokens de este cliente para el usuario.
        revoked = OAuthToken.objects.filter(
            client=client, user=old.user, revoked_at__isnull=True
        ).update(revoked_at=timezone.now())
        logger.warning(
            "MCP OAuth: reused refresh token client=%s user=%s; %s tokens revoked",
            client.client_id, old.user_id, revoked,
        )
        return _oauth_error("invalid_grant", "refresh_token already used")
    if not old.refresh_valid():
        return _oauth_error("invalid_grant", "Expired refresh_token")
    if not old.user.is_active:
        old.revoke()
        return _oauth_error("invalid_grant", "The user is disabled")

    old.revoke()
    token_obj, raw_access, new_refresh = OAuthToken.issue(
        client=client, user=old.user, scope=old.scope, resource=old.resource,
    )
    return _token_response(token_obj, raw_access, new_refresh)


# ── Resolución del Bearer (la usa el endpoint MCP) ─────────────────────────

def resolve_access_token(raw_token):
    """OAuthToken válido para un Bearer, o None. Nunca escribe el token en el log."""
    if not raw_token:
        return None
    token_obj = OAuthToken.objects.select_related("user", "client").filter(
        access_token_hash=hash_secret(raw_token)
    ).first()
    if token_obj is None or not token_obj.access_valid():
        return None
    if not token_obj.user.is_active:
        token_obj.revoke()
        return None
    return token_obj
