"""
Prueba de conexión PostGIS del visor y selección de esquemas y capas.

Usa la base de datos de tests: crea dos esquemas con tablas de geometría por
una conexión aparte (con commit), que es lo que ve la conexión que se prueba.

Ejecutar:
    python manage.py test tests.test_gis_connection_probe
"""
import psycopg2
from django.contrib.auth import get_user_model
from django.db import connection
from rest_framework.test import APITestCase

from agents_core.models import Agent
from agents_gis.inspect import inspect_agent_gis, probe_connection

SCHEMA_A, SCHEMA_B = "ga_probe_net", "ga_probe_city"


def _conn_cfg(**extra):
    cfg = connection.settings_dict
    return {
        "alias": "main",
        "host": cfg.get("HOST") or "localhost",
        "port": int(cfg.get("PORT") or 5432),
        "db_name": cfg["NAME"],
        "user": cfg["USER"],
        "password": cfg.get("PASSWORD") or "",
        **extra,
    }


def _run_sql(statements):
    cfg = _conn_cfg()
    raw = psycopg2.connect(host=cfg["host"], port=cfg["port"], dbname=cfg["db_name"],
                           user=cfg["user"], password=cfg["password"])
    raw.autocommit = True
    try:
        with raw.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
    finally:
        raw.close()


class GisConnectionProbeTests(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _run_sql([
            "CREATE EXTENSION IF NOT EXISTS postgis",
            f"DROP SCHEMA IF EXISTS {SCHEMA_A} CASCADE",
            f"DROP SCHEMA IF EXISTS {SCHEMA_B} CASCADE",
            f"CREATE SCHEMA {SCHEMA_A}",
            f"CREATE SCHEMA {SCHEMA_B}",
            f"CREATE TABLE {SCHEMA_A}.nodes (id serial PRIMARY KEY, kind varchar(20), geom geometry(Point, 4326))",
            f"CREATE TABLE {SCHEMA_A}.cables (id serial PRIMARY KEY, name text, geom geometry(LineString, 25830))",
            f"CREATE TABLE {SCHEMA_B}.nodes (id serial PRIMARY KEY, name text, geom geometry(Point, 4326))",
            f"CREATE TABLE {SCHEMA_B}.districts (id serial PRIMARY KEY, name text, geom geometry(Polygon, 4326))",
            f"CREATE TABLE {SCHEMA_B}.notes (id serial PRIMARY KEY, body text)",
            f"INSERT INTO {SCHEMA_A}.nodes (kind, geom) VALUES ('cto', ST_SetSRID(ST_MakePoint(-6, 37), 4326)), "
            f"('ont', ST_SetSRID(ST_MakePoint(-6.001, 37), 4326))",
        ])

    @classmethod
    def tearDownClass(cls):
        _run_sql([f"DROP SCHEMA IF EXISTS {SCHEMA_A} CASCADE", f"DROP SCHEMA IF EXISTS {SCHEMA_B} CASCADE"])
        super().tearDownClass()

    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user("owner", password="x")
        self.other = User.objects.create_user("other", password="x")
        self.client.force_authenticate(self.owner)

    def _schemas(self, result):
        return {s["name"]: {t["name"]: t for t in s["tables"]} for s in result["schemas"]}

    def test_probe_lists_schemas_and_geometry_tables(self):
        result = probe_connection(_conn_cfg())
        self.assertTrue(result["postgis_version"])
        self.assertTrue(result["server_version"])
        schemas = self._schemas(result)
        self.assertEqual(set(schemas[SCHEMA_A]), {"nodes", "cables"})
        # Una tabla sin geometría no es una capa.
        self.assertEqual(set(schemas[SCHEMA_B]), {"nodes", "districts"})
        cables = schemas[SCHEMA_A]["cables"]
        self.assertEqual((cables["geometry_kind"], cables["srid"], cables["geom_col"]), ("line", 25830, "geom"))
        self.assertEqual(schemas[SCHEMA_B]["districts"]["geometry_kind"], "polygon")
        self.assertGreaterEqual(result["table_count"], 4)

    def test_endpoint_reports_success_and_failure_without_raising(self):
        ok = self.client.post("/api/gis/connections/test/", {"connection": _conn_cfg()}, format="json").json()
        self.assertTrue(ok["ok"])
        self.assertIn(SCHEMA_A, self._schemas(ok))

        bad = self.client.post("/api/gis/connections/test/", {
            "connection": _conn_cfg(db_name="ga_no_such_database"),
        }, format="json")
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(bad.json()["ok"])
        self.assertIn("ga_no_such_database", bad.json()["error"])

        missing = self.client.post("/api/gis/connections/test/", {"connection": {"host": "x"}}, format="json").json()
        self.assertFalse(missing["ok"])
        self.assertIn("db_name", missing["error"])

        self.client.force_authenticate(None)
        response = self.client.post("/api/gis/connections/test/", {"connection": _conn_cfg()}, format="json")
        self.assertIn(response.status_code, (401, 403))

    def test_inspect_follows_the_chosen_schemas_and_tables(self):
        agent = Agent(name="probe", gis_db_connections=[_conn_cfg(schemas=[SCHEMA_A, SCHEMA_B])])
        catalog = inspect_agent_gis(agent)
        by_name = {layer["name"]: layer for layer in catalog}
        # Dos tablas "nodes": la segunda lleva el esquema en el nombre.
        self.assertEqual(set(by_name), {"cables", "nodes", f"{SCHEMA_B}_nodes", "districts"})
        self.assertEqual(by_name["nodes"]["schema"], SCHEMA_A)
        self.assertEqual(by_name[f"{SCHEMA_B}_nodes"]["schema"], SCHEMA_B)
        self.assertEqual(by_name[f"{SCHEMA_B}_nodes"]["table"], "nodes")
        self.assertEqual(by_name["nodes"]["field_values"], {"kind": ["cto", "ont"]})

        agent.gis_db_connections = [_conn_cfg(
            schemas=[SCHEMA_A, SCHEMA_B], tables=[f"{SCHEMA_A}.cables", f"{SCHEMA_B}.districts"],
        )]
        self.assertEqual({layer["name"] for layer in inspect_agent_gis(agent)}, {"cables", "districts"})

        # Conexión antigua: solo `schema`.
        agent.gis_db_connections = [_conn_cfg(schema=SCHEMA_B)]
        self.assertEqual({layer["name"] for layer in inspect_agent_gis(agent)}, {"nodes", "districts"})

    def test_saving_an_agent_keeps_the_selection_and_builds_the_catalog(self):
        conn = _conn_cfg(schemas=[SCHEMA_A], tables=[f"{SCHEMA_A}.nodes"], _probe={"ok": True}, has_password=True)
        response = self.client.post("/api/agents/", {"name": "sel", "gis_db_connections": [conn]}, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        saved = data["gis_db_connections"][0]
        self.assertEqual(saved["schemas"], [SCHEMA_A])
        self.assertEqual(saved["schema"], SCHEMA_A)
        self.assertEqual(saved["tables"], [f"{SCHEMA_A}.nodes"])
        self.assertNotIn("_probe", saved)
        self.assertNotIn("password", saved)
        self.assertEqual([layer["name"] for layer in data["gis_layers_catalog"]], ["nodes"])

        # Las consultas van al esquema de la capa, no al de la conexión.
        from agents_gis.service import qualified_table
        self.assertEqual(qualified_table(data["gis_layers_catalog"][0]), f'"{SCHEMA_A}"."nodes"')

    def test_stored_password_is_used_only_by_who_manages_the_agent(self):
        cfg = _conn_cfg()
        if not cfg["password"]:
            self.skipTest("La base de tests no usa contraseña")
        agent = Agent.objects.create(name="pw", owner=self.owner, gis_db_connections=[cfg])
        blank = {**cfg, "password": ""}

        ok = self.client.post("/api/gis/connections/test/", {"connection": blank, "agent_id": agent.id}, format="json").json()
        self.assertTrue(ok["ok"], ok)

        # Otro destino: la contraseña guardada no se reutiliza.
        moved = {**blank, "user": "somebody_else"}
        self.assertFalse(self.client.post(
            "/api/gis/connections/test/", {"connection": moved, "agent_id": agent.id}, format="json",
        ).json()["ok"])

        self.client.force_authenticate(self.other)
        response = self.client.post("/api/gis/connections/test/", {"connection": blank, "agent_id": agent.id}, format="json")
        self.assertEqual(response.status_code, 404)
