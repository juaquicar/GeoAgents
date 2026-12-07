"""
Lo que se ve desde un túnel público.

Con el túnel de Cloudflare activo, toda la aplicación quedaría expuesta a
internet bajo la URL del túnel: el visor, la API y el admin. Solo hace falta
el servidor MCP, así que por un host de túnel no se sirve nada más.
"""
from django.conf import settings
from django.http import HttpResponseNotFound

TUNNEL_HOST_SUFFIX = ".trycloudflare.com"
_PUBLIC_PREFIXES = ("/mcp", "/.well-known/oauth-")


class TunnelScopeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, "AGENTS_MCP_TUNNEL_EXPOSE_ALL", False):
            host = request.META.get("HTTP_HOST", "").split(":")[0].lower()
            if host.endswith(TUNNEL_HOST_SUFFIX) and not request.path.startswith(_PUBLIC_PREFIXES):
                return HttpResponseNotFound("Only the MCP server is available through this tunnel.")
        return self.get_response(request)
