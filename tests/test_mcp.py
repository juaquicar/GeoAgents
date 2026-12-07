"""
Servidor MCP: flujo OAuth 2.1 completo y las tools sobre los agentes del usuario.

Ejecutar:
    python manage.py test tests.test_mcp
"""
import base64
import hashlib
import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token

from agents_core.models import Agent, Run
from agents_mcp.models import OAuthClient, OAuthToken

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
RESOURCE = "http://testserver/mcp"


class McpBase(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user = User.objects.create_user("ana", password="pw-ana-1")
        self.other = User.objects.create_user("luis", password="pw-luis-1")
        self.agent = Agent.objects.create(
            name="red", owner=self.user, tool_allowlist=["utils.ping", "utils.now"],
            gis_layers_catalog=[{"name": "tramos", "table": "tramos", "geometry_kind": "line",
                                 "fields": ["id", "tipo"], "field_values": {"tipo": ["a", "b"]}}],
        )
        self.private = Agent.objects.create(name="ajeno", owner=self.other)
        self.browser = Client(enforce_csrf_checks=True)

    # ── OAuth ──
    def register(self, **extra):
        body = {"client_name": "Claude", "redirect_uris": [REDIRECT], **extra}
        return self.client.post("/mcp/oauth/register", json.dumps(body), content_type="application/json")

    def authorize_params(self, client_id, **extra):
        return {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "st-1",
                "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": RESOURCE, **extra}

    def post_form(self, params, **fields):
        page = self.browser.get("/mcp/oauth/authorize", params)
        csrf = page.cookies["csrftoken"].value if "csrftoken" in page.cookies else self.browser.cookies["csrftoken"].value
        return self.browser.post("/mcp/oauth/authorize", {**params, **fields, "csrfmiddlewaretoken": csrf})

    def get_code(self, client_id, username="ana", password="pw-ana-1", **extra):
        params = self.authorize_params(client_id, **extra)
        self.post_form(params, action="login", username=username, password=password)
        response = self.post_form(params, action="decide", decision="allow")
        self.assertEqual(response.status_code, 302, response.content[:300])
        query = parse_qs(urlsplit(response["Location"]).query)
        return query["code"][0], query

    def exchange(self, client_id, code, **extra):
        return self.client.post("/mcp/oauth/token", {
            "grant_type": "authorization_code", "client_id": client_id, "code": code,
            "redirect_uri": REDIRECT, "code_verifier": VERIFIER, **extra,
        })

    def access_token(self, **extra):
        client_id = self.register().json()["client_id"]
        code, _ = self.get_code(client_id, **extra)
        return self.exchange(client_id, code).json()

    # ── MCP ──
    def rpc(self, method, params=None, token=None, request_id=1):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
        return self.client.post("/mcp", json.dumps(body), content_type="application/json", **headers)

    def tool(self, name, arguments=None, token=None):
        response = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, token=token)
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()["result"]


class OAuthFlowTests(McpBase):
    def test_discovery_points_to_this_server(self):
        resource = self.client.get("/.well-known/oauth-protected-resource/mcp").json()
        self.assertEqual(resource["resource"], RESOURCE)
        self.assertEqual(resource["authorization_servers"], ["http://testserver"])
        server = self.client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(server["issuer"], "http://testserver")
        self.assertEqual(server["code_challenge_methods_supported"], ["S256"])
        self.assertTrue(server["registration_endpoint"].endswith("/mcp/oauth/register"))

        with override_settings(AGENTS_PUBLIC_BASE_URL="https://gis.example.com"):
            self.assertEqual(
                self.client.get("/.well-known/oauth-protected-resource").json()["resource"],
                "https://gis.example.com/mcp",
            )

    def test_unauthenticated_request_tells_the_client_where_to_start(self):
        response = self.rpc("initialize")
        self.assertEqual(response.status_code, 401)
        header = response["WWW-Authenticate"]
        self.assertIn('resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"', header)
        self.assertEqual(self.rpc("initialize", token="gat_nope").status_code, 401)
        self.assertEqual(self.client.get("/mcp").status_code, 405)

    def test_registration_validates_redirect_uris(self):
        ok = self.register()
        self.assertEqual(ok.status_code, 201)
        self.assertNotIn("client_secret", ok.json())
        self.assertEqual(self.register(redirect_uris=["http://127.0.0.1:5555/cb"]).status_code, 201)
        for bad in (["http://evil.example.com/cb"], ["https://x.example.com/cb#frag"], [], "nope"):
            self.assertEqual(self.register(redirect_uris=bad).status_code, 400, bad)

        secret = self.register(token_endpoint_auth_method="client_secret_post").json()
        stored = OAuthClient.objects.get(client_id=secret["client_id"])
        self.assertNotEqual(stored.client_secret_hash, secret["client_secret"])   # solo el hash

    def test_full_flow_login_consent_token_and_call(self):
        client_id = self.register().json()["client_id"]
        params = self.authorize_params(client_id)

        page = self.browser.get("/mcp/oauth/authorize", params)
        self.assertContains(page, "Sign in to connect")
        self.assertContains(self.post_form(params, action="login", username="ana", password="bad"),
                            "Wrong username or password")
        consent = self.post_form(params, action="login", username="ana", password="pw-ana-1")
        self.assertContains(consent, "Allow access?")
        self.assertContains(consent, "claude.ai")

        response = self.post_form(params, action="decide", decision="allow")
        query = parse_qs(urlsplit(response["Location"]).query)
        self.assertTrue(response["Location"].startswith(REDIRECT))
        self.assertEqual((query["state"], query["iss"]), (["st-1"], ["http://testserver"]))

        tokens = self.exchange(client_id, query["code"][0]).json()
        self.assertEqual(tokens["token_type"], "Bearer")
        self.assertTrue(tokens["access_token"].startswith("gat_"))
        stored = OAuthToken.objects.get()
        self.assertEqual((stored.user, stored.resource), (self.user, RESOURCE))
        self.assertNotIn(tokens["access_token"], json.dumps(list(OAuthToken.objects.values_list(
            "access_token_hash", "refresh_token_hash"))))

        init = self.rpc("initialize", {"protocolVersion": "2025-06-18"}, token=tokens["access_token"]).json()
        self.assertEqual(init["result"]["serverInfo"]["name"], "geoagents")
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")

    def test_denying_goes_back_with_an_error_and_no_code(self):
        client_id = self.register().json()["client_id"]
        params = self.authorize_params(client_id)
        self.post_form(params, action="login", username="ana", password="pw-ana-1")
        response = self.post_form(params, action="decide", decision="deny")
        query = parse_qs(urlsplit(response["Location"]).query)
        self.assertEqual(query["error"], ["access_denied"])
        self.assertNotIn("code", query)

    def test_consent_needs_a_login_and_a_csrf_token(self):
        client_id = self.register().json()["client_id"]
        params = self.authorize_params(client_id)
        # Sin sesión, «allow» no emite nada: vuelve a pedir login.
        self.assertContains(self.post_form(params, action="decide", decision="allow"), "Sign in to connect")
        self.post_form(params, action="login", username="ana", password="pw-ana-1")
        forged = self.browser.post("/mcp/oauth/authorize", {**params, "action": "decide", "decision": "allow"})
        self.assertEqual(forged.status_code, 403)

    def test_bad_client_or_redirect_is_shown_never_redirected(self):
        client_id = self.register().json()["client_id"]
        for params in (
            self.authorize_params("gac_unknown"),
            {**self.authorize_params(client_id), "redirect_uri": "https://evil.example.com/cb"},
        ):
            response = self.browser.get("/mcp/oauth/authorize", params)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("Location", response)

    def test_pkce_is_mandatory_and_checked(self):
        client_id = self.register().json()["client_id"]
        for change in ({"code_challenge": ""}, {"code_challenge_method": "plain"}):
            response = self.browser.get("/mcp/oauth/authorize", {**self.authorize_params(client_id), **change})
            self.assertEqual(parse_qs(urlsplit(response["Location"]).query)["error"], ["invalid_request"])

        code, _ = self.get_code(client_id)
        wrong = self.exchange(client_id, code, code_verifier="w" * 64)
        self.assertEqual(wrong.json()["error"], "invalid_grant")
        # El código se quemó en el intento fallido.
        self.assertEqual(self.exchange(client_id, code).json()["error"], "invalid_grant")

    def test_code_is_single_use_and_bound_to_its_client(self):
        client_id = self.register().json()["client_id"]
        code, _ = self.get_code(client_id)
        self.assertEqual(self.exchange(client_id, code).status_code, 200)
        self.assertEqual(self.exchange(client_id, code).json()["error"], "invalid_grant")

        other_client = self.register().json()["client_id"]
        code, _ = self.get_code(client_id)
        self.assertEqual(self.exchange(other_client, code).json()["error"], "invalid_grant")

    def test_refresh_rotates_and_reuse_revokes_the_family(self):
        client_id = self.register().json()["client_id"]
        code, _ = self.get_code(client_id)
        first = self.exchange(client_id, code).json()
        refresh = lambda token: self.client.post("/mcp/oauth/token", {
            "grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})

        second = refresh(first["refresh_token"]).json()
        self.assertNotEqual(second["access_token"], first["access_token"])
        self.assertEqual(self.rpc("ping", token=first["access_token"]).status_code, 401)
        self.assertEqual(self.rpc("ping", token=second["access_token"]).status_code, 200)

        # El refresh antiguo reaparece: se revoca también el token vigente.
        self.assertEqual(refresh(first["refresh_token"]).json()["error"], "invalid_grant")
        self.assertEqual(self.rpc("ping", token=second["access_token"]).status_code, 401)

    def test_expired_revoked_or_foreign_tokens_are_rejected(self):
        tokens = self.access_token()
        access = tokens["access_token"]
        self.assertEqual(self.rpc("ping", token=access).status_code, 200)

        with override_settings(AGENTS_PUBLIC_BASE_URL="https://other.example.com"):
            self.assertEqual(self.rpc("ping", token=access).status_code, 401)   # emitido para otro recurso

        OAuthToken.objects.update(access_expires_at=timezone.now())
        self.assertEqual(self.rpc("ping", token=access).status_code, 401)

        tokens = self.access_token()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.rpc("ping", token=tokens["access_token"]).status_code, 401)

    def test_disabled_server_does_not_exist(self):
        with override_settings(AGENTS_MCP_ENABLED=False):
            for path in ("/mcp", "/mcp/health", "/.well-known/oauth-authorization-server", "/mcp/oauth/authorize"):
                self.assertEqual(self.client.get(path).status_code, 404, path)


class McpToolsTests(McpBase):
    def setUp(self):
        super().setUp()
        self.token = Token.objects.create(user=self.user).key   # el token de API también vale

    def test_tools_are_listed(self):
        tools = self.rpc("tools/list", token=self.token).json()["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, {
            "list_agents", "describe_agent", "ask_agent", "list_gis_tools", "run_gis_tool",
            "get_run", "get_run_geojson"})
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_only_the_users_agents_are_visible(self):
        data = self.tool("list_agents", token=self.token)["structuredContent"]
        self.assertEqual([a["name"] for a in data["agents"]], ["red"])
        self.assertEqual(data["agents"][0]["layers"], ["tramos"])

        described = self.tool("describe_agent", {"agent": "red"}, token=self.token)["structuredContent"]
        self.assertEqual(described["layers"][0]["field_values"], {"tipo": ["a", "b"]})
        self.assertNotIn("gis_db_connections", json.dumps(described))

        denied = self.tool("describe_agent", {"agent": self.private.pk}, token=self.token)
        self.assertTrue(denied["isError"])

    def test_run_gis_tool_runs_only_allowed_tools_as_the_user(self):
        result = self.tool("run_gis_tool", {"agent": self.agent.pk, "tool": "utils.ping", "args": {"message": "hola"}}, token=self.token)
        self.assertFalse(result["isError"], result)
        run = Run.objects.get(pk=result["structuredContent"]["run_id"])
        self.assertEqual((run.user, run.status), (self.user, "succeeded"))

        blocked = self.tool("run_gis_tool", {"agent": "red", "tool": "spatial.query_layer"}, token=self.token)
        self.assertTrue(blocked["isError"])
        self.assertIn("not available", blocked["content"][0]["text"])

        catalog = self.tool("list_gis_tools", {"agent": "red"}, token=self.token)["structuredContent"]
        self.assertEqual({t["name"] for t in catalog["tools"]}, {"utils.ping", "utils.now"})

    def test_ask_agent_creates_and_executes_a_run_in_a_session(self):
        def fake_execute(run):
            run.status, run.final_text = "succeeded", "Hay 3 tramos."
            run.output_json = {"map_selection": {"layers": [{"layer": "tramos", "role": "result", "ids": ["1", "2"]}]},
                               "verification_summary": {"counts": {"verified": 1, "refuted": 0}}}
            run.save()
            return run

        bbox = {"west": -6.1, "south": 37.3, "east": -6.0, "north": 37.4}
        with patch("agents_core.runner.execute_run", fake_execute):
            first = self.tool("ask_agent", {"agent": "red", "question": "¿Cuántos tramos hay?", "bbox": bbox},
                              token=self.token)["structuredContent"]
            second = self.tool("ask_agent", {"agent": "red", "question": "¿Y de tipo a?",
                                             "session_id": first["session_id"]}, token=self.token)["structuredContent"]
        self.assertEqual(first["answer"], "Hay 3 tramos.")
        self.assertEqual(first["map"], [{"layer": "tramos", "role": "result", "features": 2}])
        self.assertEqual(first["verification"], {"verified": 1})
        run = Run.objects.get(pk=first["run_id"])
        self.assertEqual(run.input_json, {"goal": "¿Cuántos tramos hay?", "map_context": {"bbox": bbox}})
        self.assertEqual(second["session_id"], first["session_id"])

        detail = self.tool("get_run", {"run_id": first["run_id"]}, token=self.token)["structuredContent"]
        self.assertEqual(detail["question"], "¿Cuántos tramos hay?")

        # Los runs de otro usuario no existen para este.
        foreign = Run.objects.create(agent=self.private, user=self.other, input_json={"goal": "x"})
        self.assertTrue(self.tool("get_run", {"run_id": foreign.pk}, token=self.token)["isError"])

    def test_huge_results_are_cut_and_said_so(self):
        with override_settings(AGENTS_MCP_MAX_RESULT_CHARS=80):
            result = self.tool("describe_agent", {"agent": "red"}, token=self.token)
        self.assertNotIn("structuredContent", result)
        self.assertIn("Result cut", result["content"][0]["text"])

    def test_protocol_edges(self):
        self.assertEqual(self.rpc("tools/call", {"name": "nope"}, token=self.token).json()["error"]["code"], -32602)
        self.assertEqual(self.rpc("unknown/method", token=self.token).json()["error"]["code"], -32601)
        notification = self.client.post(
            "/mcp", json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual(notification.status_code, 202)
        bad = self.client.post("/mcp", "{not json", content_type="application/json",
                               HTTP_AUTHORIZATION=f"Bearer {self.token}")
        self.assertEqual(bad.status_code, 400)


class TunnelScopeTests(TestCase):
    HOST = "calm-river-12.trycloudflare.com"

    @override_settings(ALLOWED_HOSTS=["testserver", ".trycloudflare.com"])
    def test_a_tunnel_host_only_reaches_the_mcp_server(self):
        get = lambda path: self.client.get(path, HTTP_HOST=self.HOST, HTTP_X_FORWARDED_PROTO="https")
        self.assertEqual(get("/mcp/health").status_code, 200)
        self.assertEqual(get("/.well-known/oauth-protected-resource/mcp").status_code, 200)
        for path in ("/", "/api/agents/", "/admin/", "/api/token/"):
            self.assertEqual(get(path).status_code, 404, path)
        # Por el host normal todo sigue igual.
        self.assertEqual(self.client.get("/").status_code, 200)
        with override_settings(AGENTS_MCP_TUNNEL_EXPOSE_ALL=True):
            self.assertEqual(get("/").status_code, 200)

    @override_settings(ALLOWED_HOSTS=["testserver", ".trycloudflare.com"],
                       SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
    def test_metadata_through_the_tunnel_uses_its_public_https_url(self):
        data = self.client.get("/.well-known/oauth-protected-resource/mcp",
                               HTTP_HOST=self.HOST, HTTP_X_FORWARDED_PROTO="https").json()
        self.assertEqual(data["resource"], f"https://{self.HOST}/mcp")
