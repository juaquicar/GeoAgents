# Security Policy

## Supported versions

GeoAgents is in early development. Security fixes are applied to the `main` branch.

## Reporting a vulnerability

Please do not open a public issue for security problems.

Report them privately through GitHub: on the repository page, go to **Security → Report a vulnerability**. Include what is affected, how to reproduce it and the impact you expect.

Confirmed reports are fixed on `main` and credited in the changelog unless you prefer otherwise.

## Scope notes

GeoAgents executes LLM-planned queries against PostGIS databases. Reports are especially useful for:

* ways to make a tool or the map result read tables outside the agent's layer catalog, or around the read-only session limits
* access to agents, runs or GIS layers owned by another user
* exposure of stored database credentials
* injection through layer names, filters or LLM output rendered in the frontend

## Deployment recommendations

* run with `DJANGO_DEBUG=false` and set `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`
* give agents a PostgreSQL role with `SELECT` only on the layers they need
* keep `AGENTS_GIS_SESSION_GUARDS` enabled unless a connection pooler rejects startup parameters
