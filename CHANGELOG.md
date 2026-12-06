# Changelog

Notable changes to GeoAgents. Format based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

* Vector tile (MVT) endpoints and a MapLibre style bridge; the map viewer draws agent layers from tiles.
* Agent ownership (`Agent.owner`): only the owner or staff can use or edit an agent.
* Whitelist validator for LLM-generated SQL, executed in a `READ ONLY` transaction with a statement timeout.
* `llm_usage` in run results: token usage and latency per LLM stage.
* `timeout_s` on a step now cancels the running query in PostgreSQL.
* Short-lived cache of network segments shared by the network tools (`AGENTS_GIS_NETWORK_CACHE_TTL_S`).
* `CONTRIBUTING.md`, `SECURITY.md` and project metadata in `pyproject.toml` and `CITATION.cff`.

### Changed

* GIS tools resolve the database connection per layer and refuse to mix layers from different databases.
* The API no longer returns GIS connection passwords (`has_password` instead).
* `DEBUG` is opt-in (`DJANGO_DEBUG`); `DJANGO_SECRET_KEY` is required outside debug.
* After a replan, steps identical to ones that already succeeded reuse their result.
* A step whose dependency or `$step:` reference cannot be resolved is marked as skipped and follows its `on_fail` policy instead of failing the run.
* Planner prompt reordered for provider prefix caching and sent as compact JSON.
* `spatial.nearby` uses the spatial index through a bounding-box prefilter.
* Dependencies declared in `pyproject.toml`; `requirements.txt` is exported from `uv.lock`.
* CI runs against a PostGIS service and checks migrations.

### Fixed

* Layers on a non-default GIS connection were queried on the default database.
* Duplicate step indexes when tool steps ran in parallel.
* Database sessions left open by parallel tool threads.
* Unsanitized LLM markdown rendered in the frontend.

### Removed

* Stray files from the repository root (`6.0`, `=6`, `SCRATCH.txt`, `.idea/`, `.env.local`).

## [0.1.0]

Initial public version: planner, runner, verification, replanning, synthesizer, GIS tools and REST API.
