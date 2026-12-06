# GeoAgents

[![CI](https://github.com/juaquicar/GeoAgents/actions/workflows/django.yml/badge.svg)](https://github.com/juaquicar/GeoAgents/actions/workflows/django.yml)
[![Python](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/django-6.0-green.svg)](https://www.djangoproject.com/)
[![PostGIS](https://img.shields.io/badge/postgis-required-orange.svg)](https://postgis.net/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**GeoAgents** is an open-source framework for building **AI agents that do real geospatial analysis (GIS)** on top of PostGIS.

You ask a spatial question in natural language. An LLM plans the analysis, deterministic PostGIS tools run it, every step is checked against explicit success criteria, and the answer comes back with the evidence and a full execution trace.

```text
plan -> execute -> verify -> optional replan -> synthesize
```

## Highlights

* **25 spatial tools** on PostGIS: queries, buffers, overlays, spatial joins, clustering, Voronoi, topology checks, network routing and service areas.
* **Multi-step plans** where one step consumes the output of another (`$step:s1.data...`), with independent steps running in parallel.
* **Verification and replanning**: each step can carry a hypothesis and success criteria; a failed or refuted step triggers a new plan that reuses what already succeeded.
* **Bring your own database**: each agent connects to one or more PostGIS databases and gets its layer catalog by introspection.
* **Built-in map viewer** (MapLibre GL) fed by server-rendered vector tiles (MVT), with results highlighted on the map.
* **Safe by default**: read-only GIS sessions, statement timeouts, no LLM-written SQL, per-agent ownership and masked credentials.
* **Full trace through a REST API**: plans, tool calls, timings, LLM token usage and verification results for every run.

GeoAgents is aimed at GIS applications, geospatial platforms, telecom and utility network analysis, digital twins and spatial intelligence systems.

---

## Table of Contents

* [Why GeoAgents?](#why-geoagents)
* [What GeoAgents Does](#what-geoagents-does)
* [Example](#example)
* [Architecture](#architecture)
* [Core Concepts](#core-concepts)

  * [Agents](#agents)
  * [Tools](#tools)
  * [Layer Catalog](#layer-catalog)
  * [Runs, Verification and Trace](#runs-verification-and-trace)
* [Installation](#installation)
* [Configuration](#configuration)
* [Quick Start](#quick-start)
* [API](#api)
* [Map Viewer](#map-viewer)
* [Security](#security)
* [Official Examples and Manual Regression](#official-examples-and-manual-regression)
* [Testing](#testing)
* [Documentation](#documentation)
* [Repository Structure](#repository-structure)
* [Extending GeoAgents](#extending-geoagents)
* [Roadmap](#roadmap)
* [Contributing](#contributing)
* [License](#license)
* [Maintainer](#maintainer)
* [Credits](#credits)

---

## Why GeoAgents?

Most agent frameworks focus on:

* text reasoning
* retrieval
* general APIs

GeoAgents introduces **structured geospatial reasoning**.

The framework provides:

* spatial tool orchestration
* GIS layer inference
* reproducible spatial analysis
* controlled LLM reasoning
* verifiable multi-step execution
* traceable runs through API
* modular architecture

---

## What GeoAgents Does

GeoAgents separates the lifecycle of a geospatial agent into explicit phases:

```text
plan -> execute -> verify -> optional replan -> synthesize
```

This means the framework is not limited to “calling one tool and returning text”. It can:

* build multi-step plans
* pass outputs from one step to another
* verify whether a hypothesis was confirmed or refuted
* replan when a step fails or evidence is insufficient
* persist the full execution trace for inspection and debugging

---

## Example

User question:

```text
Are the points located inside the zones in this area?
```

GeoAgents will typically:

1. generate a spatial plan
2. select the appropriate GIS tool, for example `spatial.intersects`
3. execute the analysis
4. verify the result if applicable
5. synthesize a final response

Example response:

```text
Two intersections were detected between the points and Zone 1.
Points A and B intersect with the polygon area.
```

---

## Architecture

GeoAgents separates **reasoning**, **execution**, **verification**, and **explanation**.

```text
User Query
│
▼
Planner (LLM)
│
▼
Plan Validation
│
▼
Plan Postprocessor / Normalization
│
▼
Runner
│
▼
GIS Tools
│
▼
Verification
│
▼
Optional Replan
│
▼
Synthesizer (LLM)
│
▼
Final Response
```

The runtime cycle can be summarized as:

```text
plan -> execute -> verify -> optional replan -> synthesize
```

Detailed docs:

```text
docs/architecture.md
docs/diagrams.md
```

---

## Core Concepts

### Agents

Agents define:

* system prompt
* allowed tools
* execution profile

Profiles:

```text
compact
rich
investigate
```

An agent does not execute tools by itself. It defines the reasoning and tool boundaries that the runner will use during a `Run`.

More details:

```text
docs/agents.md
```

---

### Tools

GeoAgents uses **GIS tools** to perform deterministic spatial operations.

Available tools:

| Area | Tools |
| --- | --- |
| Query and context | `spatial.query_layer`, `spatial.summary`, `spatial.context_pack`, `spatial.aggregate`, `spatial.measure` |
| Proximity | `spatial.nearby`, `spatial.within_distance`, `spatial.nearest_neighbor`, `spatial.buffer` |
| Relations between layers | `spatial.intersects`, `spatial.spatial_join`, `spatial.count_within`, `spatial.overlay`, `spatial.clip`, `spatial.difference` |
| Geometry processing | `spatial.centroid`, `spatial.convex_hull`, `spatial.dissolve`, `spatial.voronoi` |
| Statistics and patterns | `spatial.grid_stats`, `spatial.cluster_dbscan`, `spatial.topology_check` |
| Networks | `spatial.network_trace`, `spatial.route_cost`, `spatial.network_service_area` |

All GIS tools are read-only.

Tools can participate in:

* single-step analysis
* multi-step workflows
* hypothesis verification
* replan flows

More details:

```text
docs/tools.md
```

---

### Layer Catalog

GeoAgents understands datasets through a **layer catalog**.

Example:

```json
[
  {
    "name": "demo_points",
    "geometry_kind": "point"
  },
  {
    "name": "demo_lines",
    "geometry_kind": "line"
  },
  {
    "name": "demo_polygons",
    "geometry_kind": "polygon"
  }
]
```

This allows the agent to infer likely layers for concepts such as:

```text
points
zones
lines
```

without having to know the exact layer names in advance.

---

### Runs, Verification and Trace

Every execution is persisted as a `Run`.

A run may contain:

* input payload
* final plan
* plan history
* executed tool outputs
* verification summary
* final synthesized text
* full persisted step log

Verification states include:

```text
verified
refuted
inconclusive
not_evaluated
```

This makes the framework observable and suitable for:

* demos
* QA
* debugging
* auditability

API details:

```text
docs/api.md
```

---

## Installation

Requirements: Python 3.12+, PostgreSQL with PostGIS, GDAL/GEOS, and an OpenAI API key to run agents (tests do not need one).

```bash
git clone https://github.com/juaquicar/GeoAgents.git
cd GeoAgents

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt      # or: uv sync

cp .env.example .env                 # then set OPENAI_API_KEY
docker compose up -d                 # PostGIS on localhost:5433

python manage.py migrate
python manage.py createsuperuser
python scripts/bootstrap_geoagents_db.py   # optional: demo layers and a demo agent
python manage.py runserver
```

Open `http://127.0.0.1:8000/` for the chat and map viewer.

---

## Configuration

Settings are read from `.env` (see [`.env.example`](.env.example) for the full list).

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY`, `AGENTS_DEFAULT_LLM_MODEL` | LLM used by the planner and the synthesizer |
| `DJANGO_DEBUG` | `true` for local development |
| `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` | Required when `DJANGO_DEBUG` is not `true` |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | GeoAgents own database |
| `AGENTS_GIS_STATEMENT_TIMEOUT_MS` | Per-statement limit for GIS queries (default 30 s) |
| `GIS_MVT_MIN_ZOOM`, `GIS_MVT_TILE_MAX_FEATURES` | Vector tile limits for the map viewer |

To analyze your own data, add a PostGIS connection to an agent and inspect it to build the layer catalog. See [`docs/inspect_remote_gis.md`](docs/inspect_remote_gis.md).

---

## Quick Start

Create an agent:

```python
from agents_core.models import Agent

agent = Agent.objects.create(
    name="geo-agent",
    system_prompt="You are an expert geospatial AI assistant.",
    profile="rich",
    tool_allowlist=[
        "spatial.intersects",
        "spatial.nearby",
        "spatial.query_layer",
        "spatial.context_pack",
        "spatial.network_trace",
    ],
)
```

Create and execute a run:

```python
from agents_core.models import Run
from agents_core.runner import execute_run

run = Run.objects.create(
    agent=agent,
    user=user,
    input_json={
        "goal": "Check if the points are inside the zones",
        "map_context": {
            "bbox": {
                "west": -6.06,
                "south": 37.32,
                "east": -6.05,
                "north": 37.33
            },
            "zoom": 18
        }
    }
)

run = execute_run(run)

print(run.final_text)
print(run.output_json)
```

Usage guide:

```text
docs/usage.md
```

---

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
GET  /api/gis/tiles/{agent}/{layer}/{z}/{x}/{y}.mvt
```

Full reference: [`docs/api.md`](docs/api.md)

---

## Map Viewer

The bundled frontend (`/`) is a chat plus a MapLibre GL map:

* agent layers are drawn from vector tiles rendered by PostGIS (`ST_AsMVT`), so large layers stay usable
* the current map extent is sent as context with each question
* features in the answer are highlighted on the map
* click a feature to identify it

---

## Security

GeoAgents runs LLM-planned work against your databases, so the defaults are restrictive:

* GIS connections open read-only sessions with a statement timeout
* the LLM never writes SQL: tools build parameterised queries from the agent's layer catalog, and map results are fetched by layer and feature id
* agents belong to a user; only the owner or staff can use or edit them
* database passwords are never returned by the API
* LLM output is sanitized before it is rendered in the browser

To report a vulnerability, see [`SECURITY.md`](SECURITY.md).

---

## Official Examples and Manual Regression

GeoAgents includes a small official set of reproducible examples for:

* demo
* QA
* onboarding
* manual regression

Canonical examples covered:

* simple layer query
* multi-tool workflow with step references
* refuted hypothesis with basic replan

Main docs:

```text
docs/examples.md
docs/manual_regression.md
```

Payloads:

```text
examples/01_simple_layer_query.json
examples/02_multi_tool_with_references.json
examples/03_refuted_hypothesis_with_replan.json
```

These examples are also represented as canonical planner fixtures in:

```text
examples/canonical_plans.py
```

---

## Testing

Tests need a PostGIS database (the `docker compose` one works) and no OpenAI key: the LLM is mocked.

```bash
python manage.py test                              # full suite
python manage.py test tests.test_api_core          # one module
```

The suite covers the REST API, plan validation, multi-step execution, replanning, verification states, map selections, access control, vector tiles and the GIS tools against real PostGIS.

To measure the planner itself against the real LLM (tool, layer and argument choice over a set of goals), see [docs/planner_evals.md](docs/planner_evals.md):

```bash
python manage.py eval_planner --min-pass-rate 0.9   # needs OPENAI_API_KEY
```

---

## Documentation

Full documentation is available in the `docs` folder.

```text
docs/
├── agents.md
├── api.md
├── architecture.md
├── diagrams.md
├── examples.md
├── inspect_remote_gis.md
├── manual_regression.md
├── tools.md
└── usage.md
```

Recommended reading order:

1. `docs/architecture.md`
2. `docs/agents.md`
3. `docs/tools.md`
4. `docs/api.md`
5. `docs/usage.md`
6. `docs/examples.md`
7. `docs/manual_regression.md`

---

## Repository Structure

High-level structure:

```text
GeoAgents/
├── agents_core/
├── agents_gis/
├── agents_llm/
├── agents_tools/
├── docs/
├── examples/
├── geoagents/
├── tests/
├── manage.py
├── requirements.txt
└── README.md
```

Main modules:

* `agents_core`: runner, models, API, serialization, step persistence
* `agents_llm`: planner, prompt client, postprocessor, synthesizer
* `agents_gis`: GIS inference and domain tools
* `agents_tools`: tool registry, execution layer and introspection
* `examples`: canonical examples and reproducible payloads
* `docs`: architecture, API, examples and usage guides

---

## Extending GeoAgents

### Add a new tool

Typical steps:

1. create the implementation file
2. implement the tool
3. register it in the tool registry
4. expose it in introspection if needed
5. add planner/postprocessor support
6. add synthesizer support if needed
7. add tests
8. document it

Relevant locations:

```text
agents_gis/
agents_tools/
agents_llm/plan_postprocessor.py
docs/tools.md
```

### Add new inference logic

Edit:

```text
agents_gis/inference.py
```

Typical inference areas:

```text
infer_intersection_layers
infer_nearby_layer
infer_query_layer
```

### Add new examples

Use:

```text
examples/
docs/examples.md
docs/manual_regression.md
```

---

## Roadmap

Next steps under consideration:

* external job queue for long runs and multi-process deployments
* native tool calling with structured outputs
* semantic memory for plan hints (embeddings)
* pgRouting backend for large networks

See [`CHANGELOG.md`](CHANGELOG.md) for what has already landed.

---

## Contributing

Contributions are welcome. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the development setup, how to add a tool and what a pull request should include.

---

## License

This project is released under the **MIT License**.

---

## Maintainer

GeoAgents is created and maintained by **Juan Manuel Quijada**
Founder & CEO — Stratos Global Solutions

This project explores AI-driven geospatial reasoning and autonomous spatial analysis.

---

## Credits

GeoAgents is an experimental framework exploring the intersection of:

* AI agents
* spatial reasoning
* GIS analytics
* explainable geospatial intelligence
