"""
Tests de las teselas vectoriales (MVT) y del contrato de estilo del visor.
Los de endpoint usan PostGIS real (BD de test).
"""
import math
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from agents_core.models import Agent
from agents_gis import mvt

User = get_user_model()

LON, LAT = -3.7038, 40.4168


def tile_for(lon, lat, z):
    n = 1 << z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return x, y


POINT_LAYER = {
    "name": "mvt_pts", "table": "mvt_test_points", "geom_col": "the_geom",
    "id_col": "id", "fields": ["name", "kind"], "filter_fields": ["name"],
    "geometry_kind": "point", "srid": 4326, "geom_type": "POINT",
}
UTM_LAYER = {
    "name": "mvt_lines", "table": "mvt_test_lines_utm", "geom_col": "geom",
    "id_col": "gid", "fields": ["name"], "filter_fields": ["name"],
    "geometry_kind": "line", "srid": 25830, "geom_type": "LINESTRING",
}
POLYGON_LAYER = {
    "name": "mvt_polys", "table": "mvt_test_polys", "geometry_kind": "polygon",
    "geom_type": "MULTIPOLYGON",
}


class MvtTileMathTests(SimpleTestCase):
    def test_tile_zero_covers_the_world(self):
        xmin, ymin, xmax, ymax = mvt.tile_bounds_3857(0, 0, 0)
        self.assertAlmostEqual(xmin, -20037508.342789244)
        self.assertAlmostEqual(ymin, -20037508.342789244)
        self.assertAlmostEqual(xmax, 20037508.342789244)
        self.assertAlmostEqual(ymax, 20037508.342789244)

    def test_y_axis_grows_southwards(self):
        north = mvt.tile_bounds_3857(1, 0, 0)
        south = mvt.tile_bounds_3857(1, 0, 1)
        self.assertEqual(north[1], 0.0)
        self.assertEqual(south[3], 0.0)

    def test_query_bounds_add_the_mvt_buffer(self):
        xmin, _, xmax, _ = mvt.tile_bounds_3857(14, 8000, 6000)
        qxmin, _, qxmax, _ = mvt.tile_query_bounds_3857(14, 8000, 6000)
        margin = (xmax - xmin) * 128 / 4096
        self.assertAlmostEqual(xmin - qxmin, margin)
        self.assertAlmostEqual(qxmax - xmax, margin)

    def test_tile_validity(self):
        self.assertTrue(mvt.tile_is_valid(0, 0, 0))
        self.assertTrue(mvt.tile_is_valid(14, 16383, 16383))
        self.assertFalse(mvt.tile_is_valid(14, 16384, 0))
        self.assertFalse(mvt.tile_is_valid(25, 0, 0))


class MvtStyleContractTests(SimpleTestCase):
    def test_style_layers_by_geometry_kind(self):
        ids = lambda cfg: [l["id"] for l in mvt.build_style_layers(cfg, "#fff")]
        self.assertEqual(ids(POINT_LAYER), ["ui-mvt-mvt_pts-circle"])
        self.assertEqual(ids(UTM_LAYER), ["ui-mvt-mvt_lines-line"])
        self.assertEqual(ids(POLYGON_LAYER), ["ui-mvt-mvt_polys-fill", "ui-mvt-mvt_polys-outline"])

    def test_generic_geometry_gets_all_kinds_filtered(self):
        layers = mvt.build_style_layers(
            {"name": "mix", "table": "mix", "geometry_kind": "point", "geom_type": "GEOMETRY"}, "#fff"
        )
        self.assertEqual([l["type"] for l in layers], ["fill", "line", "line", "circle"])
        self.assertTrue(all("filter" in l for l in layers))

    def test_style_layers_carry_source_layer_and_minzoom(self):
        layer = mvt.build_style_layers(POINT_LAYER, "#123456")[0]
        self.assertEqual(layer["source-layer"], "mvt_pts")
        self.assertEqual(layer["minzoom"], mvt.mvt_min_zoom())
        self.assertEqual(layer["paint"]["circle-color"], "#123456")
        self.assertNotIn("source", layer)

    def test_bridge_orders_polygons_lines_points(self):
        bridge = mvt.build_bridge([POINT_LAYER, UTM_LAYER, POLYGON_LAYER], agent_id=7)
        self.assertEqual([l["name"] for l in bridge["layers"]], ["mvt_polys", "mvt_lines", "mvt_pts"])
        self.assertEqual(
            bridge["layers"][2]["tile_url_template"],
            "/api/gis/tiles/7/mvt_pts/{z}/{x}/{y}.mvt",
        )
        self.assertEqual(len({l["color"] for l in bridge["layers"]}), 3)

    def test_tile_fields_exclude_id_geom_and_are_capped(self):
        cfg = {"id_col": "id", "geom_col": "the_geom",
               "fields": ["id", "the_geom", "geom", 'ra"ro'] + [f"f{i}" for i in range(40)]}
        fields = mvt.layer_mvt_fields(cfg)
        self.assertEqual(len(fields), mvt.mvt_max_fields())
        self.assertEqual(fields[0], "f0")


class MvtTileEndpointTests(TestCase):
    @classmethod
    def setUpClass(cls):
        # get_gis_connection() llama a close_old_connections(), que cerraría la
        # conexión de test (está dentro de la transacción envolvente del TestCase).
        cls._close_patch = patch("agents_gis.service.close_old_connections", lambda: None)
        cls._close_patch.start()
        cls.addClassCleanup(cls._close_patch.stop)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        with connection.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            cur.execute(
                "CREATE TABLE mvt_test_points (id serial PRIMARY KEY, name text, kind text, "
                "the_geom geometry(Point, 4326))"
            )
            cur.execute(
                "INSERT INTO mvt_test_points (name, kind, the_geom) VALUES "
                "('sol', 'plaza', ST_SetSRID(ST_MakePoint(%s, %s), 4326)), "
                "('lejos', 'x', ST_SetSRID(ST_MakePoint(2.17, 41.38), 4326))",
                [LON, LAT],
            )
            cur.execute(
                "CREATE TABLE mvt_test_lines_utm (gid serial PRIMARY KEY, name text, "
                "geom geometry(LineString, 25830))"
            )
            cur.execute(
                "INSERT INTO mvt_test_lines_utm (name, geom) VALUES ('tramo', ST_Transform("
                "ST_SetSRID(ST_MakeLine(ST_MakePoint(%s, %s), ST_MakePoint(%s, %s)), 4326), 25830))",
                [LON - 0.001, LAT, LON + 0.001, LAT],
            )
        cls.user = User.objects.create_user(username="mvt_user", password="x")
        cls.other = User.objects.create_user(username="mvt_other", password="x")
        # Sin gis_db_connections: las capas se leen del alias global (BD de test)
        cls.agent = Agent.objects.create(
            name="mvt_agent", owner=cls.user, gis_layers_catalog=[POINT_LAYER, UTM_LAYER]
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.z = 16
        self.x, self.y = tile_for(LON, LAT, self.z)

    def tile_url(self, layer, z=None, x=None, y=None, agent=None):
        agent = self.agent.pk if agent is None else agent
        return (f"/api/gis/tiles/{agent}/{layer}/"
                f"{self.z if z is None else z}/{self.x if x is None else x}/{self.y if y is None else y}.mvt")

    def decode_count(self, layer_cfg, tile):
        """Nº de features que entran en la tesela (misma consulta, sin codificar a MVT)."""
        sql, params = mvt.build_tile_sql(layer_cfg, self.z, self.x, self.y)
        inner = sql.split("SELECT ST_AsMVT")[0] + "SELECT count(*) FROM tile_features WHERE geom IS NOT NULL"
        with connection.cursor() as cur:
            cur.execute(inner, params[:-1])
            return cur.fetchone()[0]

    def test_point_tile_contains_only_features_in_tile(self):
        response = self.client.get(self.tile_url("mvt_pts"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/vnd.mapbox-vector-tile")
        self.assertIn("private", response["Cache-Control"])
        body = response.content
        self.assertGreater(len(body), 0)
        # Nombre de la capa y atributos viajan como texto dentro del protobuf
        self.assertIn(b"mvt_pts", body)
        self.assertIn(b"sol", body)
        self.assertIn(b"plaza", body)
        self.assertNotIn(b"lejos", body)
        self.assertEqual(self.decode_count(POINT_LAYER, body), 1)

    def test_projected_layer_is_reprojected_into_the_tile(self):
        response = self.client.get(self.tile_url("mvt_lines"))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"tramo", response.content)

    def test_empty_tile_returns_204(self):
        response = self.client.get(self.tile_url("mvt_pts", x=self.x + 500))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")

    def test_below_min_zoom_returns_204_without_query(self):
        x, y = tile_for(LON, LAT, 5)
        with self.assertNumQueries(0, using="default"):
            response = self.client.get(self.tile_url("mvt_pts", z=5, x=x, y=y, agent=0))
        # agent=0 → catálogo global, donde la capa de test no existe
        self.assertEqual(response.status_code, 404)

        with override_settings(GIS_MVT_MIN_ZOOM=10):
            response = self.client.get(self.tile_url("mvt_pts", z=5, x=x, y=y))
        self.assertEqual(response.status_code, 204)

    def test_tile_feature_limit(self):
        with override_settings(GIS_MVT_TILE_MAX_FEATURES=1):
            sql, params = mvt.build_tile_sql(POINT_LAYER, self.z, self.x, self.y)
        self.assertIn("LIMIT %s", sql)
        self.assertEqual(params[-2], 1)
        with override_settings(GIS_MVT_TILE_MAX_FEATURES=0):
            sql, _ = mvt.build_tile_sql(POINT_LAYER, self.z, self.x, self.y)
        self.assertNotIn("LIMIT", sql)

    def test_unknown_layer_and_bad_tile(self):
        self.assertEqual(self.client.get(self.tile_url("no_existe")).status_code, 404)
        self.assertEqual(self.client.get(self.tile_url("mvt_pts", z=3, x=99, y=0)).status_code, 400)

    def test_requires_authentication_and_agent_access(self):
        self.assertIn(APIClient().get(self.tile_url("mvt_pts")).status_code, (401, 403))
        other = APIClient()
        other.force_authenticate(self.other)
        self.assertEqual(other.get(self.tile_url("mvt_pts")).status_code, 404)
        self.assertEqual(other.get(f"/api/gis/mvt/bridge/?agent_id={self.agent.pk}").status_code, 404)

    def test_bridge_endpoint(self):
        response = self.client.get(f"/api/gis/mvt/bridge/?agent_id={self.agent.pk}")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([l["name"] for l in data["layers"]], ["mvt_lines", "mvt_pts"])
        self.assertEqual(data["layers"][1]["style_layers"][0]["id"], "ui-mvt-mvt_pts-circle")
        self.assertEqual(data["min_zoom"], mvt.mvt_min_zoom())
