# MCP server

GeoAgents is also a [Model Context Protocol](https://modelcontextprotocol.io) server. An assistant such as Claude or ChatGPT, or a coding agent such as Claude Code, can use the GIS agents of a GeoAgents user: ask them questions in natural language, or call their spatial tools directly and reason over the raw results.

* **Endpoint:** `POST https://<your server>/mcp` (Streamable HTTP, JSON responses).
* **Authentication:** OAuth 2.1 with PKCE and dynamic client registration, which is what remote MCP clients expect. The API token of a user also works, for scripts.
* **Permissions:** the ones of the user who authorised the connection. Agents they cannot use do not exist for the client, and every tool is read-only.

## Tools

| Tool | What it does |
| --- | --- |
| `list_agents` | Agents the user can use, with their layers |
| `describe_agent` | Layers of an agent: geometry, fields, filterable fields and the values of the category fields |
| `ask_agent` | A question in natural language. The agent plans, runs its tools, verifies and writes the answer. Returns the answer, what was verified, which features answer it, the `run_id` and a `session_id` to continue the conversation |
| `list_gis_tools` | Spatial tools the agent may run, with the JSON schema of their arguments |
| `run_gis_tool` | Runs one spatial tool with exact arguments and returns its raw result. No language model involved |
| `get_run` | A previous run: status, answer, executed steps and their verification |
| `get_run_geojson` | GeoJSON with the features a run's answer refers to |

`ask_agent` uses the LLM configured in GeoAgents. `run_gis_tool` does not: the assistant plans by itself and GeoAgents only executes, which costs no tokens on the server.

Results longer than `AGENTS_MCP_MAX_RESULT_CHARS` (60,000) are cut, and the text says so, so the assistant asks for less.

## Connecting a client

**Claude (web or desktop):** Settings → Connectors → Add custom connector, and paste the URL of the endpoint. The browser opens the GeoAgents sign-in page; sign in and press *Allow*.

**Claude Code:**

```bash
claude mcp add --transport http geoagents https://<your server>/mcp
```

**With an API token** (no browser; for scripts and clients that accept headers):

```bash
claude mcp add --transport http geoagents http://localhost:8000/mcp \
  --header "Authorization: Bearer <token from POST /api/token/>"
```

## Where the server is reachable

A remote MCP client connects from the internet, so the endpoint needs a public HTTPS URL.

### The server is already public

Nothing to start. Behind a reverse proxy that terminates TLS, set:

```env
DJANGO_BEHIND_PROXY=true                         # trust X-Forwarded-Proto from the proxy
AGENTS_PUBLIC_BASE_URL=https://gis.example.com   # optional: fixes the URL announced to clients
```

The proxy has to forward `/mcp` and `/.well-known/` to GeoAgents and must not buffer or strip the `Authorization` header.

### The server is not public: Cloudflare tunnel

For an installation on a laptop or inside a private network, one command publishes the MCP server through a [Cloudflare tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/). It needs `cloudflared` installed and no open ports.

```bash
python manage.py mcp_tunnel --serve      # starts the server and the tunnel
```

It prints the URL to give to the client and checks that the endpoint answers through it:

```text
  URL del MCP:  https://calm-river-12.trycloudflare.com/mcp
```

With a server that is already running, start it with `AGENTS_MCP_TUNNEL=true` and run `python manage.py mcp_tunnel` (`--port` if it is not 8000).

This is a *quick tunnel*: it needs no Cloudflare account, but the URL changes every time it is opened and the connector has to be added again. For a fixed URL, create a named tunnel in Cloudflare pointing to the local port and use it:

```bash
python manage.py mcp_tunnel --token <tunnel token> --hostname mcp.example.com
python manage.py mcp_tunnel --config ~/.cloudflared/geoagents.yml --hostname mcp.example.com
```

With a named tunnel, add its hostname to `DJANGO_ALLOWED_HOSTS` and `https://<hostname>` to `DJANGO_CSRF_TRUSTED_ORIGINS`, and set `DJANGO_BEHIND_PROXY=true`.

**What a quick tunnel exposes.** Through a `*.trycloudflare.com` host only `/mcp` and the OAuth discovery documents are served; the viewer, the REST API and the admin answer 404 (`agents_mcp.middleware`). `AGENTS_MCP_TUNNEL_EXPOSE_ALL=true` lifts that restriction. Anyone who has the URL can reach the sign-in page, so the accounts need real passwords.

## How authorisation works

1. The client calls `/mcp` without a token and gets `401` with `WWW-Authenticate: Bearer resource_metadata="…"`.
2. It reads `/.well-known/oauth-protected-resource/mcp` (RFC 9728) and `/.well-known/oauth-authorization-server` (RFC 8414).
3. It registers itself at `POST /mcp/oauth/register` (RFC 7591).
4. It sends the user to `/mcp/oauth/authorize`: sign-in with the GeoAgents account, then a consent screen.
5. It exchanges the code at `POST /mcp/oauth/token` and calls `/mcp` with `Authorization: Bearer`.

Security rules:

* PKCE with S256 is mandatory.
* Authorisation codes are single-use, live 2 minutes and are bound to the client, the redirect URI and the PKCE challenge.
* Redirect URIs are compared exactly and must be `https`, or `http` on loopback.
* Access tokens live 1 hour and refresh tokens 30 days. A refresh token is replaced on every use; presenting one that was already used revokes every token of that client for that user.
* A token is bound to the resource it was requested for (RFC 8707): one issued for another URL is rejected.
* Client secrets, codes and tokens are stored only as SHA-256 hashes.
* Registration, sign-in and the token endpoint are rate-limited.

To see who is connected and cut an access: Django admin → *MCP server* → *OAuth tokens* → action *Revoke the selected tokens*. Disabling a user invalidates their tokens.

## Configuration

| Variable | Purpose |
| --- | --- |
| `AGENTS_MCP_ENABLED` | Serve the MCP endpoint and its OAuth server (default `true`). With `false` all of it answers 404 |
| `AGENTS_PUBLIC_BASE_URL` | Public URL announced to clients. Empty = the one of the request |
| `DJANGO_BEHIND_PROXY` | Trust `X-Forwarded-Proto` (set it only behind a proxy that sets that header) |
| `AGENTS_MCP_TUNNEL` | Accept `*.trycloudflare.com` hosts, for `mcp_tunnel` |
| `AGENTS_MCP_TUNNEL_EXPOSE_ALL` | Serve the whole application through the tunnel, not only MCP (default `false`) |
| `AGENTS_MCP_ACCESS_TOKEN_TTL_S`, `AGENTS_MCP_REFRESH_TOKEN_TTL_S` | Token lifetimes (3600 s and 30 days) |
| `AGENTS_MCP_MAX_RESULT_CHARS` | Maximum size of a tool result (60000) |
| `CLOUDFLARE_TUNNEL_TOKEN` | Default for `mcp_tunnel --token` |

## Limits

* The rate limits use Django's cache. With the default per-process cache they apply per worker process; configure a shared cache (Redis, Memcached) to make them global.
* The transport answers each request with JSON. There is no SSE stream, so a long `ask_agent` shows no progress until it ends.
* Clients are registered dynamically. Client ID Metadata Documents are not supported.
