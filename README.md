# GeoAgents

[![CI](https://github.com/juaquicar/GeoAgents/actions/workflows/django.yml/badge.svg)](https://github.com/juaquicar/GeoAgents/actions/workflows/django.yml)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/django-6.0-green.svg)](https://www.djangoproject.com/)
[![PostGIS](https://img.shields.io/badge/postgis-required-orange.svg)](https://postgis.net/)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)

**GeoAgents** is an open-source framework for building **AI agents that do real geospatial analysis (GIS)** on top of PostGIS.

You ask a spatial question in natural language. An LLM plans the analysis, deterministic PostGIS tools run it, every step is checked against explicit success criteria, and the answer comes back with the evidence, the features to draw on a map and a full execution trace.

```text
plan -> execute -> verify -> optional replan -> synthesize
```

> **Status: alpha.** The API can still change between versions. See [Limitations](#limitations) before deploying it.

## Highlights

* **25 spatial tools** on PostGIS: queries, buffers, overlays, spatial joins, clustering, Voronoi, topology checks, network routing and service areas.
* **Multi-step plans** where one step consumes the output of another (`$step:s1.data...`), with independent steps running in parallel.
* **Structured LLM output**: the planner and the synthesizer send a JSON schema, with tool names limited to the agent's allowlist.
* **Verification and replanning**: a step can carry a hypothesis and success criteria; a failed or refuted step triggers a new plan that reuses what already succeeded.
* **Bring your own database**: each agent connects to one or more PostGIS databases and gets its layer catalog by introspection.
* **Built-in map viewer** (MapLibre GL) fed by vector tiles rendered in PostGIS, with the result of each run highlighted on the map.
* **Safe by default**: read-only GIS sessions, statement timeouts, no LLM-written SQL, per-agent ownership and masked credentials.
* **Observable**: plans, tool calls, timings, LLM token usage and verification results for every run, through a REST API.
* **Several LLM providers**: OpenAI, Anthropic (Claude), OpenCode Go and any OpenAI-compatible endpoint.
* **Answers in the user's language**: by default the agent answers in the language of the question; the viewer is available in English and Spanish.
* **MCP server** with OAuth 2.1: Claude, ChatGPT or Claude Code can use your GIS agents, from a public server or through a Cloudflare tunnel.
* **Background runs** with live step-by-step progress, in threads or through a database-backed queue with separate workers.

It is aimed at GIS applications, telecom and utility network analysis, digital twins and other systems that need answers grounded in spatial data.

## Screenshots

| Chat and map | Run trace |
| --- | --- |
| ![A question answered in the chat, with the matching features highlighted on the map](docs/img/viewer-chat.jpg) | ![Step-by-step trace of a run](docs/img/viewer-runs.png) |

![Map page: a route traced over the demo fibre network, highlighted over the agent layers](docs/img/viewer-map.jpg)

| LLM model | PostGIS connection |
| --- | --- |
| ![LLM model page: provider, models offered by the key, a live test call and the planner evaluation](docs/img/viewer-llm.png) | ![Agent form: a tested PostGIS connection with its schemas and layers to choose from](docs/img/viewer-connection.png) |

The demo layers (`demo_points`, `demo_lines`, `demo_polygons`) come from `scripts/bootstrap_geoagents_db.py`, filled with the synthetic network of `scripts/seed_demo_network.py`.

## Contents

* [Screenshots](#screenshots)
* [How it works](#how-it-works)
* [Installation](#installation)
* [Quick start](#quick-start)
* [Use your own data](#use-your-own-data)
* [Tools](#tools)
* [API](#api)
* [MCP server](#mcp-server)
* [Map viewer](#map-viewer)
* [Configuration](#configuration)
* [Security](#security)
* [Testing and evaluation](#testing-and-evaluation)
* [Limitations](#limitations)
* [Documentation](#documentation)
* [Roadmap](#roadmap)
* [Contributing](#contributing)
* [License](#license)

## How it works

```text
question + map extent
        │
        ▼
   Planner (LLM) ──► plan validation and normalization
        │
        ▼
   Runner ──► GIS tools (read-only PostGIS queries)
        │
        ▼
   Verification ──► replan if a step failed or its hypothesis was refuted
        │
        ▼
   Synthesizer (LLM) ──► answer + map selection + trace
```

* An **agent** is a system prompt, a profile (`compact`, `rich` or `investigate`), the tools it may use and the layers it can see.
* A **run** is one question asked to an agent. It stores the plan, every step, the verification summary and the final answer.
* The **layer catalog** describes each layer (table, geometry column, id column, fields). The planner picks layers from it, so questions do not need exact table names.
* The LLM only decides *what* to do. Tools build parameterised SQL themselves, and the features shown on the map come from the tool results (layer + feature ids), not from the model.

More detail in [`docs/architecture.md`](docs/architecture.md) and [`docs/diagrams.md`](docs/diagrams.md).

## Installation

Requirements: Python 3.12+, PostgreSQL with PostGIS, GDAL/GEOS, and an API key for one of the supported LLM providers to run agents (tests do not need one).

```bash
git clone https://github.com/juaquicar/GeoAgents.git
cd GeoAgents

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt      # or: uv sync

cp .env.example .env                 # then set the LLM provider and its API key
docker compose up -d                 # PostGIS on localhost:5433

python manage.py migrate
python manage.py createsuperuser
python scripts/bootstrap_geoagents_db.py   # optional: demo layers and a demo agent
python scripts/seed_demo_network.py        # optional: a larger synthetic fibre network for the demo layers
python manage.py runserver
```

Open `http://127.0.0.1:8000/` for the chat and map viewer, and log in with the user you just created.

## Quick start

With the demo data loaded, ask a question over HTTP:

```bash
# 1. Get a token
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/token/ \
  -d "username=<user>&password=<password>" | python -c "import sys, json; print(json.load(sys.stdin)['token'])")

# 2. Create a run (agent 1 is the demo agent)
curl -s -X POST http://127.0.0.1:8000/api/runs/ \
  -H "Authorization: Token $TOKEN" -H "Content-Type: application/json" \
  -d '{
    "agent": 1,
    "input_json": {
      "goal": "Which points are inside the zones in this area?",
      "map_context": {
        "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33},
        "zoom": 18
      }
    }
  }'

# 3. Execute it and read the result
curl -s -X POST http://127.0.0.1:8000/api/runs/<id>/execute/ -H "Authorization: Token $TOKEN"
curl -s http://127.0.0.1:8000/api/runs/<id>/trace/   -H "Authorization: Token $TOKEN"
curl -s http://127.0.0.1:8000/api/runs/<id>/geojson/ -H "Authorization: Token $TOKEN"
```

The same from Python:

```python
from agents_core.models import Agent, Run
from agents_core.runner import execute_run

agent = Agent.objects.get(name="demo-gis-agent")
run = Run.objects.create(
    agent=agent,
    user=user,
    input_json={
        "goal": "Which points are inside the zones in this area?",
        "map_context": {
            "bbox": {"west": -6.06, "south": 37.32, "east": -6.05, "north": 37.33},
            "zoom": 18,
        },
    },
)
run = execute_run(run)
print(run.final_text)
```

Ready-made payloads live in [`examples/`](examples/), and [`docs/usage.md`](docs/usage.md) walks through the rest.

## Use your own data

1. Create an agent (admin site, viewer or `POST /api/agents/`).
2. Add a PostGIS connection to it. Use a PostgreSQL role that only has `SELECT` on the tables you want to expose.
3. Inspect the connection to build the layer catalog, then keep the layers you want the agent to see.

[`docs/inspect_remote_gis.md`](docs/inspect_remote_gis.md) covers the inspection command and [`docs/agents.md`](docs/agents.md) the agent options.

## Tools

| Area | Tools |
| --- | --- |
| Query and context | `spatial.query_layer`, `spatial.summary`, `spatial.context_pack`, `spatial.aggregate`, `spatial.measure` |
| Proximity | `spatial.nearby`, `spatial.within_distance`, `spatial.nearest_neighbor`, `spatial.buffer` |
| Relations between layers | `spatial.intersects`, `spatial.spatial_join`, `spatial.count_within`, `spatial.overlay`, `spatial.clip`, `spatial.difference` |
| Geometry processing | `spatial.centroid`, `spatial.convex_hull`, `spatial.dissolve`, `spatial.voronoi` |
| Statistics and patterns | `spatial.grid_stats`, `spatial.cluster_dbscan`, `spatial.topology_check` |
| Networks | `spatial.network_trace`, `spatial.route_cost`, `spatial.network_service_area` |

All of them are read-only. Arguments and outputs are documented in [`docs/tools.md`](docs/tools.md); [`CONTRIBUTING.md`](CONTRIBUTING.md) explains how to add one.

## API

All endpoints require token authentication (`Authorization: Token <key>`).

```text
POST /api/token/                      obtain a token

GET  /api/agents/                     agents you own
POST /api/runs/                       create a run
POST /api/runs/{id}/execute/          execute it (add ?async=true to run in the background)
GET  /api/runs/{id}/progress/         status and new steps while it runs
GET  /api/runs/{id}/                  result
GET  /api/runs/{id}/steps/            step log
GET  /api/runs/{id}/trace/            full trace
GET  /api/runs/{id}/geojson/          result features for the map

GET  /api/tools/                      tool catalog
GET  /api/gis/layers/                 layers of an agent
POST /api/gis/connections/test/       test a PostGIS connection; lists its schemas and geometry tables
GET  /api/llm/settings/               LLM provider and model in use (PUT to change them, staff only)
POST /api/llm/models/                 models offered by a provider
POST /api/llm/test/                   real call to check a provider and model before saving
POST /api/llm/evals/                  planner evaluation suite against a provider and model
GET  /api/gis/tiles/{agent}/{layer}/{z}/{x}/{y}.mvt
```

Full reference: [`docs/api.md`](docs/api.md).

## MCP server

GeoAgents speaks the [Model Context Protocol](https://modelcontextprotocol.io) at `/mcp`. An assistant connected to it can list your agents and their layers, ask them questions (`ask_agent`) or call their spatial tools directly (`run_gis_tool`), with your permissions and nothing else.

```bash
claude mcp add --transport http geoagents https://<your server>/mcp
```

The client is authorised with OAuth 2.1 (PKCE, dynamic client registration): it opens the GeoAgents sign-in page and a consent screen. If the server is not reachable from the internet, one command publishes only the MCP endpoint through a Cloudflare tunnel:

```bash
python manage.py mcp_tunnel --serve
```

Tools, clients, tunnel options and security rules: [`docs/mcp.md`](docs/mcp.md).

## Map viewer

The bundled frontend (`/`) is a chat next to a MapLibre GL map:

* agent layers are drawn from vector tiles rendered by PostGIS (`ST_AsMVT`), so large layers stay usable
* the current map extent is sent as context with each question
* each step is shown as it finishes, and the features in the answer are highlighted on the map
* click a feature to identify it
* the interface is available in English and Spanish (it follows the browser language and can be switched at any time)

Its source is in [`frontend/`](frontend/) (Vite, Alpine.js, MapLibre GL, Tailwind CSS 4). The built bundle is committed in `frontend/dist` and served by Django, so running GeoAgents does not need Node. To work on the viewer:

```bash
cd frontend
npm install
npm run dev      # dev server with hot reload; proxies /api to 127.0.0.1:8000
npm run build    # regenerate frontend/dist before committing
```

## Configuration

Settings are read from `.env`. [`.env.example`](.env.example) has the full list; these are the ones you are most likely to touch:

| Variable | Purpose |
| --- | --- |
| `AGENTS_LLM_PROVIDER` | `openai` (default), `anthropic`, `opencode-go` or `openai-compatible` |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENCODE_API_KEY` | API key of the chosen provider (`AGENTS_LLM_API_KEY` works for any of them) |
| `AGENTS_DEFAULT_LLM_MODEL` | Model used by the planner and the synthesizer (empty = the provider's default) |
| `AGENTS_LLM_BASE_URL` | Endpoint for `openai-compatible` (Ollama, vLLM, LiteLLM, OpenRouter...) |
| `AGENTS_RESPONSE_LANGUAGE` | Language of the answers: `auto` (default, the language of the question), a code such as `es` or `en`, or a language name |
| `AGENTS_SYNTHESIZER_MAX_ITEMS` | Results per list that the answer can name (default `25`). Longer lists are cut and the answer says so |
| `DJANGO_DEBUG` | `true` for local development |
| `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` | Required when `DJANGO_DEBUG` is not `true` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | GeoAgents own database |
| `AGENTS_LLM_SETTINGS_FROM_DB` | Let the LLM settings saved from the viewer override the environment (default `true`) |
| `AGENTS_SECRETS_KEY` | Key that encrypts the secrets stored in the database (LLM key, GIS passwords). Empty = derived from `DJANGO_SECRET_KEY` |
| `AGENTS_MCP_ENABLED`, `AGENTS_PUBLIC_BASE_URL`, `AGENTS_MCP_TUNNEL`, `DJANGO_BEHIND_PROXY` | MCP server and how it is published; see [`docs/mcp.md`](docs/mcp.md) |
| `AGENTS_LLM_STRUCTURED_OUTPUTS` | Send a JSON schema to the LLM (default `true`; models without support fall back to plain JSON mode) |
| `AGENTS_GIS_STATEMENT_TIMEOUT_MS` | Per-statement limit for GIS queries (default 30 s) |
| `AGENTS_RUN_EXECUTOR` | Who executes background runs: `thread` (default) or `worker` (database queue + `python manage.py run_worker`) |
| `AGENTS_ASYNC_MAX_RUNS` | Background runs allowed at once per process (default 4) |
| `AGENTS_FINAL_GEOJSON_LIMIT` | Features returned for the map per run (default 500) |
| `GIS_MVT_MIN_ZOOM`, `GIS_MVT_TILE_MAX_FEATURES` | Vector tile limits for the map viewer |

### LLM providers

| Provider | `AGENTS_LLM_PROVIDER` | Key | Default model | Notes |
| --- | --- | --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY` | `gpt-4o-mini` | Chat completions with structured outputs |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | `claude-opus-5-5` | Messages API through the official SDK, with the system prompt cached. `AGENTS_LLM_EFFORT` sets the reasoning effort |
| OpenCode Go | `opencode-go` | `OPENCODE_API_KEY` | `glm-5.4` | OpenAI-compatible endpoint of the [OpenCode Go](https://opencode.ai/docs/go/) subscription. Check its terms of use: it is meant for coding agents |
| Any OpenAI-compatible API | `openai-compatible` | `AGENTS_LLM_API_KEY` | none: set `AGENTS_DEFAULT_LLM_MODEL` | Needs `AGENTS_LLM_BASE_URL` |

A staff user can also choose the provider, key and model from the viewer (**LLM model** page): it lists the models the key gives access to and runs a real test call before saving. What is saved there is stored in the database and takes precedence over these variables, with no restart; `AGENTS_LLM_SETTINGS_FROM_DB=false` turns that off. The same page runs the planner evaluation suite against the chosen model, so you see whether it plans well and not only whether it answers. An agent can also name its own model (`llm_model`), used with the global provider and key.

The saved key and the GIS connection passwords are stored encrypted (Fernet) with a key derived from `AGENTS_SECRETS_KEY`, or from `DJANGO_SECRET_KEY` when that is empty. The API never returns them. If that key changes, the stored secrets can no longer be read and have to be entered again.

Parameters a model rejects (`temperature`, JSON schema) are dropped automatically after the first refusal. The planner evals (below) are the way to check a model before relying on it.

### Background runs and workers

With `?async=true` a run executes in the background. By default it runs in a thread of the web process, which needs nothing else. For production, set `AGENTS_RUN_EXECUTOR=worker` and start one or more workers:

```bash
python manage.py run_worker --concurrency 4
```

Runs are then queued in the GeoAgents database (no broker needed), survive web restarts, and are picked up by whichever worker is free. A run whose worker died is retried once it has been `running` for longer than `AGENTS_RUN_STALE_AFTER_S`.

## Security

GeoAgents runs LLM-planned work against your databases, so the defaults are restrictive:

* GIS connections open read-only sessions with a statement timeout
* the LLM never writes SQL: tools build parameterised queries from the agent's layer catalog, and map results are fetched by layer and feature id
* agents belong to a user; only the owner or staff can use or edit them
* database passwords are never returned by the API
* LLM output is sanitized before it is rendered in the browser

To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

## Testing and evaluation

Tests need a PostGIS database (the `docker compose` one works) and no LLM key: the LLM is mocked.

```bash
python manage.py test                              # full suite
python manage.py test tests.test_api_core          # one module
```

To measure the planner itself against the real LLM (tool, layer and argument choice over a set of goals), see [`docs/planner_evals.md`](docs/planner_evals.md):

```bash
python manage.py eval_planner --min-pass-rate 0.9   # calls the configured LLM
```

## Limitations

* **Providers are not equally tested.** The planner evals have been run against OpenAI models; Anthropic and OpenCode Go are covered by unit tests but have not been checked against the live services.
* **The worker queue is simple.** It is a table polled by the workers: fine for tens of runs per minute, not a replacement for a full job system with priorities or scheduling.
* **Network tools load the segments of the requested extent into memory.** They work well on district-sized networks; very large graphs need a pgRouting backend, which is on the roadmap.
* **The viewer is a reference client**, not a product UI.
* **Goal heuristics know English and Spanish.** The keyword hints that seed the planner, and the fallback step built when the LLM returns a plan with nothing to run, only recognise those two languages; goals in other languages rely on the LLM alone.

## Documentation

| Document | Content |
| --- | --- |
| [`docs/architecture.md`](docs/architecture.md) | Components and the run lifecycle |
| [`docs/mcp.md`](docs/mcp.md) | MCP server: tools, clients, OAuth 2.1 and the Cloudflare tunnel |
| [`docs/diagrams.md`](docs/diagrams.md) | Mermaid diagrams of the framework |
| [`docs/agents.md`](docs/agents.md) | Agents, profiles and tool allowlists |
| [`docs/tools.md`](docs/tools.md) | Reference of every tool |
| [`docs/api.md`](docs/api.md) | REST API reference |
| [`docs/usage.md`](docs/usage.md) | Usage guide |
| [`docs/inspect_remote_gis.md`](docs/inspect_remote_gis.md) | Building a layer catalog from an existing PostGIS |
| [`docs/examples.md`](docs/examples.md) | Official examples |
| [`docs/manual_regression.md`](docs/manual_regression.md) | Manual regression and demo script |
| [`docs/planner_evals.md`](docs/planner_evals.md) | Planner evaluation suite |

Code layout:

* `agents_core`: models, runner, verification, map selection, REST API
* `agents_llm`: planner, plan validation and normalization, synthesizer, evals
* `agents_gis`: GIS tools, layer introspection, vector tiles
* `agents_tools`: tool registry and execution layer
* `frontend/`: chat and map viewer (Vite, Alpine.js, MapLibre GL, Tailwind CSS 4); its build is committed in `frontend/dist`

## Roadmap

Under consideration, in no fixed order:

* semantic memory for plan hints (embeddings)
* pgRouting backend for large networks

[`CHANGELOG.md`](CHANGELOG.md) lists what has already landed.

## Contributing

Contributions are welcome: bug reports, new tools, tests and documentation. [`CONTRIBUTING.md`](CONTRIBUTING.md) covers the development setup, how to add a tool and what a pull request should include. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

GeoAgents is **dual-licensed**:

* **Open source: [GNU AGPL-3.0-or-later](LICENSE), free of charge.** You may use,
  study, change and share it for any purpose, including commercial work. If you
  distribute it, or let people use a modified version over a network, you must
  offer them the complete source of your version under the same licence.
* **Commercial licence, on request.** If you want to build GeoAgents into a
  proprietary product or a closed online service without publishing your
  source, you can buy a commercial licence from the copyright holder, Juan
  Manuel Quijada. Contact him through [GitHub](https://github.com/juaquicar).

The AGPL is a deliberate choice: GeoAgents is mostly used as a network service,
and under a permissive licence anyone could turn it into a closed SaaS without
giving anything back. The AGPL keeps every improvement open; the commercial
licence covers those who cannot work under it.

GeoAgents is created and maintained by **Juan Manuel Quijada**. If you use it in research, [`CITATION.cff`](CITATION.cff) has the citation data.
