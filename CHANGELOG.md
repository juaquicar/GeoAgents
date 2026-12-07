# Changelog

Notable changes to GeoAgents. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

* **MCP server** (`agents_mcp`, `POST /mcp`): Claude, ChatGPT, Claude Code and other MCP clients can use
  the GIS agents of a user. Tools: `list_agents`, `describe_agent`, `ask_agent`, `list_gis_tools`,
  `run_gis_tool`, `get_run`, `get_run_geojson`. It is authorised with OAuth 2.1: discovery documents
  (RFC 9728, RFC 8414), dynamic client registration (RFC 7591), sign-in and consent page, PKCE S256,
  rotating refresh tokens with reuse detection and tokens bound to the resource. The API token of a
  user is accepted too. See `docs/mcp.md`.
* `python manage.py mcp_tunnel` publishes the MCP server of an installation that is not reachable from
  the internet through a Cloudflare tunnel (quick, or named with `--token` / `--config`). Through a
  quick-tunnel host only the MCP endpoint is served. New settings `AGENTS_MCP_ENABLED`,
  `AGENTS_PUBLIC_BASE_URL`, `AGENTS_MCP_TUNNEL`, `DJANGO_BEHIND_PROXY`.
* Stored secrets are encrypted: the LLM key saved from the viewer and the passwords of the agents' GIS
  connections are kept as Fernet tokens (`agents_core.secrets`), with a key derived from
  `AGENTS_SECRETS_KEY` or `DJANGO_SECRET_KEY`. Migration `0018` encrypts what was already stored.
  New dependency: `cryptography`.
* An agent can use its own model: `llm_model` (migration `0019`), with the global provider and key.
* Planner evaluation from the viewer: the **LLM model** page runs the eval suite against the chosen
  provider and model (`POST /api/llm/evals/`) and shows which cases pass, latency and tokens. The suite
  now runs its cases in parallel (`run_suite(workers=...)`, 16 cases in about 13 s).
* **LLM model** page in the viewer: a staff user picks the provider, enters the key (or uses the one from
  the environment), loads the models that key gives access to, runs a real test call and saves. Saved
  settings live in the database (`LLMSettings`, migration `0017`), take precedence over the environment
  and apply without a restart. Endpoints `GET/PUT/DELETE /api/llm/settings/`, `POST /api/llm/models/`
  and `POST /api/llm/test/`; `AGENTS_LLM_SETTINGS_FROM_DB=false` turns the feature off.
* PostGIS connection form with a test button: `POST /api/gis/connections/test/` reports the server and
  PostGIS versions and the schemas and geometry tables of the database, and the viewer lets you choose
  which schemas and layers enter the agent catalog. A connection stores them in `schemas` and `tables`.
* Layers from several schemas in one connection; every catalog entry carries its `schema`, and a table
  name repeated in another schema becomes `<schema>_<table>`.
* LLM providers: `AGENTS_LLM_PROVIDER` selects OpenAI, Anthropic (official SDK, Messages API, cached system
  prompt), OpenCode Go or any OpenAI-compatible endpoint (`AGENTS_LLM_BASE_URL`).
* Answer language: `AGENTS_RESPONSE_LANGUAGE` (`auto` by default: the language of the question) and a
  per-run `language` field. The viewer is available in English and Spanish.
* Worker queue for background runs: with `AGENTS_RUN_EXECUTOR=worker`, `?async=true` queues the run in the
  database and `python manage.py run_worker` executes it. Migration `0016` adds `Run.enqueued_at`.
* `scripts/seed_demo_network.py`: a larger synthetic fibre network for the demo layers.
* Layer introspection records the values of category-like text fields (`field_values`) and the planner
  sees them, so filters match the stored value (`cto`, not `CTO`).
* Structured outputs: the planner and the synthesizer send a JSON schema to the LLM. The plan schema limits
  tool names to the agent's allowlist; the synthesis schema is strict. Models that reject it fall back to
  JSON mode (`AGENTS_LLM_STRUCTURED_OUTPUTS=false` turns it off).
* `eval_planner --json` reports include the final plan and the plan the LLM returned before normalization.
* `python manage.py eval_planner`: scores the planner against a suite of goals (`evals/planner_cases.json`),
  with per-case failures, latency and token usage. See `docs/planner_evals.md`.
* Background runs: `POST /api/runs/{id}/execute/?async=true` returns `202` and runs in a thread;
  `GET /api/runs/{id}/progress/?after=<idx>` reports status and new steps. The viewer uses it to show live progress.
* Vector tile (MVT) endpoints and a MapLibre style bridge; the map viewer draws agent layers from tiles.
* Agent ownership (`Agent.owner`): only the owner or staff can use or edit an agent.
* `llm_usage` in run results: token usage and latency per LLM stage.
* `timeout_s` on a step now cancels the running query in PostgreSQL.
* Short-lived cache of network segments shared by the network tools (`AGENTS_GIS_NETWORK_CACHE_TTL_S`).
* Screenshots of the viewer in the README; `docs/` translated to English.
* `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and pull request templates, and project
  metadata in `pyproject.toml` and `CITATION.cff`.

### Changed

* A plan step that names a layer that does not exist is dropped instead of being pointed at a guessed
  layer; a step with no layer at all is still completed. Measured first: in 48 real plans neither the
  layer inference nor the keyword fallback changed anything.
* The plan postprocessor is now a safety net instead of a second planner (1,237 → 536 lines). It still
  fills in context arguments, infers missing layers, clamps limits and drops repeated or impossible
  steps, but goal keywords no longer add, remove or replace steps of a usable plan: no extra
  `network_trace` next to a `route_cost`, no `context_pack` because the goal says "context", no pruning
  by agent profile. A network step keeps the `required` and `can_replan` the planner chose. Only a plan
  with nothing executable gets one default step built from the goal.
* GIS connections give up after 10 seconds when the server does not answer, instead of hanging the request.
* `eval_planner --model` no longer goes through `override_settings`: it uses `use_llm_config(model=...)`,
  which also works when the LLM settings come from the database.
* Leaner plans. The planner writes `id`, `name` and `args` per step and adds `required`, `success_criteria`,
  `hypothesis` or `can_replan` only when they differ from the default. A step without `success_criteria`
  gets the criterion of its tool, `depends_on` comes from the `$step:` references, and the plan schema no
  longer offers timeouts, retries, `on_fail` or `verification_target` (hand-written plans can still use
  them). A two-step plan went from 562 to 242 output tokens; the eval suite keeps 32/32 with 20% fewer
  output tokens and 13% less latency.
* Planner examples rewritten in English, in the lean format and as a single set in
  `examples/canonical_plans.py` (12 examples instead of 14; `agents_llm/examples.py` is gone). They now
  cover attribute filters, `count_within` and a lookup by name followed by a search around it. About 7,200
  input tokens per plan instead of 8,000.
* `scripts/seed_demo_network.py` gives the demo agent instructions that describe its network (what a CTO,
  an ONT or a manhole is and in which layer each one lives), so "clients near CTO-22" filters by category.
* Planner evals: `layers_forbid` and `values` checks, an `equipos` layer with `field_values` in the base
  suite and two cases that depend on it (16 cases).
* The keyword rules that post-process a plan no longer add or remove steps when the planner already chose
  another usable tool. "Which elements are within 60 m of this point" got an extra `spatial.intersects`
  ("within"), "qué hay a menos de 60 m" an extra `spatial.context_pack`, and with the `compact` profile a
  plan that looked up a feature and then searched near it lost the lookup step.
* `spatial.within_distance` returns the closest features first (when `include_min_distance` is on, the
  default) instead of ordering by id, so a limit keeps the nearest ones.
* The synthesizer sees whole result lists instead of the first 3 to 10 elements: up to
  `AGENTS_SYNTHESIZER_MAX_ITEMS` (25) per list, with every attribute the tool returned and without
  geometries. Each list says how many elements it holds and how many exist, so an answer names all the
  results or states that it shows a part. Before, a question such as "which clients are within 50 m"
  got 5 names out of 10.

* Planner prompt rewritten: tools are listed as one-line signatures instead of full JSON Schemas, everything
  that is stable for an agent (rules, tools, examples, layers) moved to the system prompt so providers cache
  it, and the request carries only the goal and its context. About 8,000 input tokens per plan instead of
  14,000, with the same eval results (28/28).
* Planner and synthesizer prompts, tool descriptions and the facts passed to the synthesizer are now in
  English; API error messages too.
* The viewer builds with Tailwind CSS 4 (Vite plugin, no PostCSS config); `npm audit` reports no advisories.
* `AGENTS_DEFAULT_LLM_MODEL` may be left empty to use the provider's default model.
* The viewer is now a Vite project in `frontend/` (Alpine.js, MapLibre GL 5 and Tailwind CSS bundled instead of
  loaded from CDNs). Its build is committed in `frontend/dist` and served by Django through WhiteNoise,
  also with `DJANGO_DEBUG=false`. `templates/index.html` is gone.
* `scripts/bootstrap_geoagents_db.py` gives the demo agent its layer catalog and every registered tool.
* Executing a run that is already running returns `409` instead of running it twice.
* The LLM no longer writes SQL. What a run highlights on the map is a selection (layer + feature ids + role)
  taken from the tool results and stored in `output_json.map_selection`; `GET /api/runs/{id}/geojson/` builds
  the query from the agent's layer catalog. It also works for runs created before this change.
* `GET /api/runs/{id}/geojson/` returns an empty collection (not a 400) when there is nothing to show, and
  reports `truncated`. `AGENTS_FINAL_GEOJSON_LIMIT` now defaults to 500.
* GIS tools resolve the database connection per layer and refuse to mix layers from different databases.
* The API no longer returns GIS connection passwords (`has_password` instead).
* `DEBUG` is opt-in (`DJANGO_DEBUG`); `DJANGO_SECRET_KEY` is required outside debug.
* After a replan, steps identical to ones that already succeeded reuse their result.
* A step whose dependency or `$step:` reference cannot be resolved is marked as skipped and follows its `on_fail` policy instead of failing the run.
* Planner prompt reordered for provider prefix caching and sent as compact JSON.
* `spatial.nearby` uses the spatial index through a bounding-box prefilter.
* Dependencies declared in `pyproject.toml`; `requirements.txt` is exported from `uv.lock`.
* CI runs against a PostGIS service and checks migrations.

### Removed

* `final_sql` from the run API, the SQL part of the synthesizer prompt and `agents_core/sql_guard.py`.
  Migration `0015` drops the `Run.final_sql` column; the SQL stored in old runs is deleted with it.
* Stray files and internal working notes from the repository (`6.0`, `=6`, `SCRATCH.txt`, `SET_LLAMADAS.md`,
  `TODO_STATUS.md`, `.idea/`, `.env.local`).

### Fixed

* `spatial.count_within`, `spatial.intersects`, `spatial.nearest_neighbor` and `spatial.within_distance`
  bound their SQL parameters in the wrong order when a bbox and attribute filters were combined, and failed
  with a type error.
* `spatial.spatial_join` failed in its default `nearest` mode, `spatial.clip` failed when clipping by bbox
  only, and `spatial.difference` failed when both layers used the same geometry column name.
* Pressing Enter in the chat did not send the message (a key modifier Alpine does not have).
* The chat map collapsed to 300 px high after the Tailwind 4 upgrade (MapLibre's stylesheet overrode the
  positioning utilities).
* Plan normalization replaced correct tool choices with generic ones picked by goal keywords: `count_within`
  became `intersects` ("dentro de"), `nearest_neighbor` became `nearby` ("cercana") and a layer listing became
  `context_pack` ("que hay"). Found by running the planner evals against a real model (11/14 → 14/14).
* LLM calls failed with models that only accept the default `temperature`; the client now retries without it.
* The demo agent created by the bootstrap script had no layer catalog, so its tools failed with `Unknown layer`.
* `GET /api/runs/{id}/geojson/` returned nothing for runs that call one tool directly (`tool_call`).
* Viewer: "Ver en el mapa" did nothing the first time the map page was opened, and the map could stay at 400x300 px.
* Layers on a non-default GIS connection were queried on the default database.
* Duplicate step indexes when tool steps ran in parallel.
* Database sessions left open by parallel tool threads.
* Unsanitized LLM markdown rendered in the frontend.

## [0.1.0]

Initial public version: planner, runner, verification, replanning, synthesizer, GIS tools and REST API.
