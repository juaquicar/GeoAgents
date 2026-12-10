# Contributing to GeoAgents

Thanks for your interest. Bug reports, new tools, documentation fixes and test cases are all welcome.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Contributions are accepted under the terms in [Licensing of contributions](#licensing-of-contributions).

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

## Licensing of contributions

Juan Manuel Quijada holds the copyright on GeoAgents and publishes it under the
[GNU Affero General Public License v3.0 or later](LICENSE). It is dual-licensed:
AGPL for everyone, and a commercial licence for those who cannot work under
the AGPL. So that he can keep offering both, contributions are accepted only
on these terms. By sending a contribution (a pull request, patch, code, tests,
documentation or data) you confirm that:

1. You wrote it yourself, or you otherwise have the right to submit it under
   these terms, and it does not include code you are not allowed to share.
2. You release it to everyone under AGPL-3.0-or-later, like the rest of
   GeoAgents.
3. You also grant Juan Manuel Quijada a perpetual, worldwide, non-exclusive,
   royalty-free and irrevocable licence to use, copy, modify, sublicense and
   distribute your contribution under any other licence, open source or
   commercial, including MIT. This lets him change the project's licence or
   offer it under other terms in the future without asking every contributor
   again.
4. You keep the copyright on your contribution and may use it in any way you
   like.

If you do not agree with these terms, please do not send the contribution.

## Documentation language

Documentation is in English. Code comments, prompts and the viewer UI are mostly in Spanish; either language is fine in code comments.

## Reporting bugs

Open an issue with the steps to reproduce, what you expected and what happened. A run trace (`GET /api/runs/{id}/trace/`) helps a lot; remove anything sensitive first.

Security problems should not go in public issues. See [`SECURITY.md`](SECURITY.md).
