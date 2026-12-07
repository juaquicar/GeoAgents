"""
URLs del servidor MCP. Los metadatos `.well-known` van en la raíz del sitio
(geoagents/urls.py): es donde los clientes los buscan.
"""
from django.urls import path

from . import oauth, server

urlpatterns = [
    path("mcp", server.mcp_endpoint, name="mcp"),
    path("mcp/", server.mcp_endpoint),
    path("mcp/health", server.health, name="mcp-health"),
    path("mcp/oauth/register", oauth.register, name="mcp-oauth-register"),
    path("mcp/oauth/authorize", oauth.authorize, name="mcp-oauth-authorize"),
    path("mcp/oauth/token", oauth.token, name="mcp-oauth-token"),
    path(".well-known/oauth-protected-resource", oauth.protected_resource_metadata),
    path(".well-known/oauth-protected-resource/<path:resource_path>", oauth.protected_resource_metadata),
    path(".well-known/oauth-authorization-server", oauth.authorization_server_metadata),
    # Algunos clientes prueban también la ruta con el path del recurso al final.
    path(".well-known/oauth-authorization-server/<path:resource_path>", oauth.authorization_server_metadata),
]
