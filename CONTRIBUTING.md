# Contributing to GeoAgents

Thanks for your interest. Bug reports, new tools, documentation fixes and test cases are all welcome.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions are released under the project's [AGPL-3.0-or-later License](LICENSE).

## Development setup

```bash
git clone https://github.com/juaquicar/GeoAgents.git
cd GeoAgents
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
docker compose up -d
python manage.py migrate
```

Run the tests before and after your change:

```bash
python manage.py test
python manage.py makemigrations --check --dry-run
```

Tests need PostGIS but no OpenAI key: the LLM is mocked.

## Dependencies

Direct dependencies live in `pyproject.toml`. After changing them, regenerate the lock and the pinned list used by CI:

```bash
uv lock
uv export --no-hashes --no-emit-project --no-annotate --format requirements-txt -o requirements.txt
```

## Working on the viewer

The viewer lives in `frontend/` (Vite). `npm run dev` serves it with hot reload and proxies `/api` to Django on port 8000. The build in `frontend/dist` is committed so that GeoAgents runs without Node: run `npm run build` and commit the result with your change. CI fails if `frontend/dist` does not match the sources.

## Adding a GIS tool

1. Create `agents_gis/tools_<name>.py` with a `BaseTool` subclass decorated with `@register_tool`.
2. Resolve the database through `get_gis_connection(layer)`, passing every layer the query touches. Tools must be read-only.
3. Build SQL with the helpers in `agents_gis/service.py` (`qualified_table`, `quote_col`, parameters for values). Never interpolate user or LLM input into SQL.
4. Import the module in `agents_gis/apps.py` so it is registered at startup.
5. Add planner and synthesizer support if the tool needs it (`agents_llm/`).
6. Add tests against real PostGIS under `tests/` and document the tool in `docs/tools.md`.

## Pull requests

* one topic per pull request, branched from `main`
* tests for new behavior and for bugs you fix
* update `docs/` and `CHANGELOG.md` when behavior changes
* keep tool behavior deterministic and contracts explicit
* never commit credentials, tokens or real customer data, not even in examples or tests

## Documentation language

Documentation is in English. Code comments, prompts and the viewer UI are mostly in Spanish; either language is fine in code comments.

## Reporting bugs

Open an issue with the steps to reproduce, what you expected and what happened. A run trace (`GET /api/runs/{id}/trace/`) helps a lot; remove anything sensitive first.

Security problems should not go in public issues. See [`SECURITY.md`](SECURITY.md).
