"""
Tests del endurecimiento de seguridad:
- sql_guard: el SQL del LLM solo puede leer capas del catálogo.
- Agentes: propiedad, y credenciales GIS que nunca salen por la API.
- Conexiones GIS: cada capa se consulta en su propia conexión.
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from agents_core.models import Agent, Run
from agents_core.sql_guard import allowed_sql_tables, layers_for_sql, validate_sql
from agents_gis.context import _current_agent, set_agent_context
from agents_gis.service import get_gis_schema, qualified_table, resolve_gis_alias

User = get_user_model()

ALLOWED = ["public.parcelas", "red.tramos", "public.farolas"]


class SqlGuardTests(SimpleTestCase):
    def assertRejected(self, sql, allowed=ALLOWED):
        with self.assertRaises(ValueError, msg=sql):
            validate_sql(sql, allowed)

    def test_accepts_highlight_query_shapes(self):
        accepted = [
            "SELECT ST_AsGeoJSON(ST_Transform(t.the_geom, 4326)) AS geom_geojson, t.id AS fid, "
            "'result' AS _feature_type FROM public.parcelas t WHERE t.id IN (1,2,3) AND "
            "ST_Intersects(t.the_geom, ST_Transform(ST_MakeEnvelope(-3.7,40.4,-3.6,40.5,4326),25830)) "
            "LIMIT :limit",
            "SELECT ST_AsGeoJSON(t.geom) AS geom_geojson, t.id AS fid, 'source' AS _feature_type "
            "FROM red.tramos t WHERE t.id = 5 UNION ALL "
            "SELECT ST_AsGeoJSON(ST_MakeLine(ST_Centroid(a.geom), ST_Centroid(b.geom))), NULL, 'connection' "
            "FROM red.tramos a, farolas b WHERE a.id=1 AND b.id=2 LIMIT 100;",
            'WITH r AS (SELECT id, geom FROM "red"."tramos") '
            "SELECT ST_AsGeoJSON(r.geom) AS geom_geojson, r.id AS fid, 'result' AS _feature_type "
            "FROM r JOIN parcelas p ON ST_Intersects(r.geom, p.the_geom) LIMIT 10",
        ]
        for sql in accepted:
            self.assertTrue(validate_sql(sql, ALLOWED), sql)

    def test_string_literals_are_not_scanned_as_sql(self):
        sql = "SELECT id AS fid FROM parcelas WHERE name = 'it''s; DROP TABLE x -- pg_shadow'"
        self.assertEqual(validate_sql(sql, ALLOWED), sql)

    def test_rejects_tables_outside_catalog(self):
        self.assertRejected("SELECT * FROM auth_user")
        self.assertRejected("SELECT * FROM otro.parcelas")
        # La tabla sin esquema solo equivale a public.<tabla>
        self.assertRejected("SELECT * FROM tramos")

    def test_rejects_tables_hidden_in_joins_and_subqueries(self):
        self.assertRejected("SELECT * FROM parcelas t, auth_user u")
        self.assertRejected("SELECT * FROM parcelas p,\nauth_user")
        self.assertRejected("SELECT 1 FROM parcelas JOIN auth_user u ON true")
        self.assertRejected("SELECT 1 FROM parcelas, (SELECT * FROM auth_user) u")
        self.assertRejected("SELECT (SELECT password FROM auth_user LIMIT 1) FROM parcelas")
        self.assertRejected("SELECT 1 FROM parcelas CROSS JOIN LATERAL (SELECT 1 FROM auth_user) u")
        self.assertRejected("SELECT 1 FROM red.tramos WHERE id IN (SELECT id FROM secret.tramos)")

    def test_rejects_system_catalogs(self):
        self.assertRejected("SELECT * FROM parcelas t, pg_shadow s")
        self.assertRejected("SELECT * FROM information_schema.tables")

    def test_rejects_functions_outside_allowlist(self):
        for call in (
            "dblink('host=x', 'select 1')",
            "lo_get(1)",
            "query_to_xml('select 1', true, true, '')",
            "set_config('a', 'b', false)",
            "current_setting('x')",
            '"pg_sleep"(10)',
            "version()",
        ):
            self.assertRejected(f"SELECT {call} FROM parcelas")

    def test_rejects_writes_and_multiple_statements(self):
        self.assertRejected("UPDATE parcelas SET a = 1")
        self.assertRejected("SELECT 1 FROM parcelas; DELETE FROM parcelas")
        self.assertRejected("SELECT 1 INTO x FROM parcelas")
        self.assertRejected("WITH d AS (DELETE FROM parcelas RETURNING id) SELECT id FROM d")

    def test_rejects_constructs_that_defeat_the_scanner(self):
        self.assertRejected("SELECT 1 FROM parcelas /* x */")
        self.assertRejected("SELECT 1 FROM parcelas -- x")
        self.assertRejected("SELECT $$a$$ FROM parcelas")
        self.assertRejected("SELECT E'\\'' , pg_sleep(1) FROM parcelas")
        self.assertRejected("SELECT 'sin cerrar FROM parcelas")

    def test_allowed_sql_tables_qualifies_with_schema(self):
        catalog = [{"table": "a"}, {"table": "b", "schema": "red"}, {"name": "sin_tabla"}]
        self.assertEqual(allowed_sql_tables(catalog), ["public.a", "red.b"])
        self.assertEqual(allowed_sql_tables(catalog, "gis"), ["gis.a", "red.b"])

    def test_layers_for_sql_finds_catalog_layers(self):
        catalog = [
            {"name": "parcelas", "table": "parcelas"},
            {"name": "tramos", "table": "tramos", "schema": "red"},
            {"name": "farolas", "table": "farolas"},
        ]
        found = layers_for_sql("SELECT 1 FROM parcelas p JOIN red.tramos t ON true", catalog)
        self.assertEqual([layer["name"] for layer in found], ["parcelas", "tramos"])


CONN_MAIN = {
    "alias": "main", "host": "db1.example.com", "port": 5432, "db_name": "gis",
    "user": "reader", "password": "s3cret", "schema": "public", "is_default": True,
}
CONN_AUX = {
    "alias": "aux", "host": "db2.example.com", "port": 5432, "db_name": "gis2",
    "user": "reader", "password": "0tra", "schema": "red",
}


class GisConnectionResolutionTests(SimpleTestCase):
    """Cada capa debe consultarse en la conexión de la que procede."""

    def setUp(self):
        self.agent = Agent(pk=987654, name="multi", gis_db_connections=[CONN_MAIN, CONN_AUX])
        self.token = set_agent_context(self.agent)
        self.layer_main = {"name": "parcelas", "table": "parcelas", "_db_alias": "main"}
        self.layer_aux = {"name": "tramos", "table": "tramos", "_db_alias": "aux"}

    def tearDown(self):
        _current_agent.reset(self.token)
        for alias in list(connections.databases):
            if alias.startswith("_agent_987654__"):
                del connections.databases[alias]

    def test_layer_resolves_to_its_own_connection(self):
        self.assertEqual(resolve_gis_alias(self.layer_main), "_agent_987654__main")
        self.assertEqual(resolve_gis_alias(self.layer_aux), "_agent_987654__aux")
        self.assertEqual(connections.databases["_agent_987654__aux"]["HOST"], "db2.example.com")

    def test_without_layer_uses_default_connection(self):
        self.assertEqual(resolve_gis_alias(), "_agent_987654__main")
        self.assertEqual(resolve_gis_alias(None), "_agent_987654__main")

    def test_layers_from_different_connections_are_rejected(self):
        with self.assertRaisesMessage(ValueError, "conexiones GIS distintas"):
            resolve_gis_alias(self.layer_main, self.layer_aux)
        # Dos capas de la misma conexión sí pueden cruzarse
        other_aux = {"name": "nodos", "table": "nodos", "_db_alias": "aux"}
        self.assertEqual(resolve_gis_alias(self.layer_aux, other_aux), "_agent_987654__aux")

    def test_layer_pointing_to_removed_connection_is_rejected(self):
        with self.assertRaisesMessage(ValueError, "ya no existe"):
            resolve_gis_alias({"name": "x", "table": "x", "_db_alias": "borrada"})

    def test_schema_comes_from_the_layer_connection(self):
        self.assertEqual(get_gis_schema(self.layer_aux), "red")
        self.assertEqual(qualified_table(self.layer_aux), '"red"."tramos"')
        self.assertEqual(qualified_table(self.layer_main), '"parcelas"')

    def test_agent_connections_are_read_only_with_timeout(self):
        resolve_gis_alias(self.layer_main)
        options = connections.databases["_agent_987654__main"]["OPTIONS"]["options"]
        self.assertIn("default_transaction_read_only=on", options)
        self.assertIn("statement_timeout=30000", options)

    @override_settings(AGENTS_GIS_SESSION_GUARDS=False)
    def test_session_guards_can_be_disabled(self):
        resolve_gis_alias(self.layer_main)
        self.assertNotIn("options", connections.databases["_agent_987654__main"]["OPTIONS"])


class AgentAccessApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="x")
        self.other = User.objects.create_user(username="other", password="x")
        self.staff = User.objects.create_user(username="staff", password="x", is_staff=True)
        self.owned = Agent.objects.create(
            name="propio", owner=self.owner, gis_db_connections=[dict(CONN_MAIN)]
        )
        self.shared = Agent.objects.create(name="compartido", gis_db_connections=[dict(CONN_MAIN)])
        # Guardar conexiones dispara la introspección: aquí los hosts son falsos.
        inspect_patch = patch("agents_core.views._run_inspect", return_value=None)
        self.run_inspect = inspect_patch.start()
        self.addCleanup(inspect_patch.stop)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_password_is_never_returned(self):
        for user in (self.owner, self.staff, self.other):
            response = self.client_for(user).get("/api/agents/")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("s3cret", response.content.decode())

    def test_owner_sees_connection_without_password(self):
        data = self.client_for(self.owner).get(f"/api/agents/{self.owned.pk}/").json()
        conn = data["gis_db_connections"][0]
        self.assertTrue(data["can_manage"])
        self.assertEqual(conn["host"], "db1.example.com")
        self.assertTrue(conn["has_password"])
        self.assertNotIn("password", conn)

    def test_non_manager_sees_only_alias_of_shared_agent(self):
        data = self.client_for(self.other).get(f"/api/agents/{self.shared.pk}/").json()
        self.assertFalse(data["can_manage"])
        self.assertEqual(
            data["gis_db_connections"],
            [{"alias": "main", "schema": "public", "is_default": True}],
        )

    def test_other_user_cannot_see_or_edit_owned_agent(self):
        client = self.client_for(self.other)
        ids = [a["id"] for a in client.get("/api/agents/").json()]
        self.assertNotIn(self.owned.pk, ids)
        self.assertIn(self.shared.pk, ids)
        self.assertEqual(client.get(f"/api/agents/{self.owned.pk}/").status_code, 404)
        self.assertEqual(
            client.patch(f"/api/agents/{self.owned.pk}/", {"name": "x"}, format="json").status_code,
            404,
        )

    def test_shared_agent_is_read_only_for_non_staff(self):
        client = self.client_for(self.other)
        response = client.patch(f"/api/agents/{self.shared.pk}/", {"name": "x"}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(client.delete(f"/api/agents/{self.shared.pk}/").status_code, 403)
        self.assertEqual(client.post(f"/api/agents/{self.shared.pk}/inspect/").status_code, 403)

        response = self.client_for(self.staff).patch(
            f"/api/agents/{self.shared.pk}/", {"system_prompt": "nuevo"}, format="json"
        )
        self.assertEqual(response.status_code, 200)

    def test_create_assigns_owner(self):
        response = self.client_for(self.other).post("/api/agents/", {"name": "nuevo"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Agent.objects.get(name="nuevo").owner, self.other)

    def test_update_without_password_keeps_stored_one(self):
        conn = {k: v for k, v in CONN_MAIN.items() if k != "password"}
        conn.update({"schema": "catastro", "has_password": True})
        response = self.client_for(self.owner).patch(
            f"/api/agents/{self.owned.pk}/", {"system_prompt": "x", "gis_db_connections": [conn]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.owned.refresh_from_db()
        stored = self.owned.gis_db_connections[0]
        self.assertEqual(stored["password"], "s3cret")
        self.assertEqual(stored["schema"], "catastro")
        self.assertNotIn("has_password", stored)

    def test_changing_host_drops_stored_password(self):
        conn = {k: v for k, v in CONN_MAIN.items() if k != "password"}
        conn["host"] = "attacker.example.com"
        response = self.client_for(self.owner).patch(
            f"/api/agents/{self.owned.pk}/", {"gis_db_connections": [conn]}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.owned.refresh_from_db()
        self.assertEqual(self.owned.gis_db_connections[0]["password"], "")

    def test_cannot_create_run_on_invisible_agent(self):
        response = self.client_for(self.other).post(
            "/api/runs/", {"agent": self.owned.pk, "input_json": {}}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Run.objects.filter(agent=self.owned).exists())

        response = self.client_for(self.other).post(
            "/api/runs/", {"agent": self.shared.pk, "input_json": {}}, format="json"
        )
        self.assertEqual(response.status_code, 201)

    def test_features_endpoint_hides_invisible_agent(self):
        response = self.client_for(self.other).get(
            f"/api/gis/features/?agent_id={self.owned.pk}&layer=x&west=0&south=0&east=1&north=1"
        )
        self.assertEqual(response.status_code, 404)
