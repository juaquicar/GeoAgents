# inspect_remote_gis — Usage guide

Management command to inspect a remote PostGIS database and generate the `AGENTS_GIS_LAYERS` layer catalog.

---

## 1. Configure the remote DB in `.env` or `.env.local`

```env
GIS_REMOTE_DB_HOST=my-server.example.com
GIS_REMOTE_DB_PORT=5432
GIS_REMOTE_DB_NAME=my_gis_db
GIS_REMOTE_DB_USER=user
# GIS_REMOTE_DB_PASSWORD=        # omit if there is no password
# GIS_REMOTE_DB_SSLMODE=         # omit to not use SSL

AGENTS_GIS_DB_ALIAS=gis_remote  # enables use of the remote DB in the tools
AGENTS_GIS_SCHEMA=atom           # PostgreSQL schema where the layers live
```

---

## 2. Inspect (display only, without saving)

```bash
python manage.py inspect_remote_gis
```

Uses the `gis_remote` alias and the `public` schema by default.

---

## 3. Inspect and save the catalog

```bash
python manage.py inspect_remote_gis --save
```

Generates `gis_layers_catalog.json` in `BASE_DIR`. When the server is restarted,
`settings.py` loads it automatically as `AGENTS_GIS_LAYERS`.

---

## 4. Specify the DB alias and schema

```bash
python manage.py inspect_remote_gis --db-alias gis_remote --schema my_schema --save
```

---

## 5. Filter tables

```bash
# Include only certain tables
python manage.py inspect_remote_gis --include cables nodos zonas --save

# Exclude tables from the catalog
python manage.py inspect_remote_gis --exclude spatial_ref_sys geography_columns --save
```

---

## 6. Full workflow

```bash
# 1. Configure credentials in .env.local
# 2. Inspect and save
python manage.py inspect_remote_gis --db-alias gis_remote --schema public --save

# 3. Restart the server
python manage.py runserver

# 4. Verify available layers via the API
curl http://127.0.0.1:8000/api/tools/ -H "Authorization: Token $TOKEN"
```

---

## Environment variable reference

| Variable | Description | Default |
|---|---|---|
| `GIS_REMOTE_DB_HOST` | Host of the remote PostGIS | *(empty, disabled)* |
| `GIS_REMOTE_DB_PORT` | Port | `5432` |
| `GIS_REMOTE_DB_NAME` | Database name | *(empty)* |
| `GIS_REMOTE_DB_USER` | User | *(empty)* |
| `GIS_REMOTE_DB_PASSWORD` | Password (optional if there is no auth) | *(empty)* |
| `GIS_REMOTE_DB_SSLMODE` | libpq SSL mode (`disable`, `prefer`, `require`...) | *(empty: libpq default)* |

| `AGENTS_GIS_DB_ALIAS` | Django alias used by the GIS tools | `default` |
| `AGENTS_GIS_SCHEMA` | PostgreSQL schema of the GIS layers | `public` |
| `DB_HOST` | Host of the main Django DB | `127.0.0.1` |
| `DB_PORT` | Port of the main Django DB | `5433` |
| `DB_NAME` | Name of the main Django DB | `geoagents` |
| `DB_USER` | User of the main Django DB | `geoagents` |
| `DB_PASSWORD` | Password of the main Django DB | `geoagents` |

> **SRID note:** the command automatically detects the SRID of each layer from `geometry_columns` and stores it in the catalog's `srid` field. The GIS tools use that value to transform 4326 coordinates to the layer's SRID and back.
