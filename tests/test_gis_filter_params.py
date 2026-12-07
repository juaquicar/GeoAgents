"""
Tests de regresión: orden de parámetros SQL en tools de dos capas cuando se
combinan bbox y filtros de atributos de ambas capas.

Los filtros son de texto y el bbox numérico: si los parámetros se desordenan,
PostgreSQL falla (varchar = numeric) o devuelve resultados incorrectos.

Ejecutar:
    python manage.py test tests.test_gis_filter_params
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.signals import request_finished
from django.db import close_old_connections, connection
from django.test import override_settings
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from agents_core.models import Agent


POINTS_TABLE = "test_fparams_points"
LINES_TABLE = "test_fparams_lines"
ZONES_TABLE = "test_fparams_zones"
POINTS = "test_fp_points"
LINES = "test_fp_lines"
ZONES = "test_fp_zones"

# Deja fuera la zona/punto/tramo "lejos" (lon ≈ -5.99)
BBOX = {"west": -6.005, "south": 36.995, "east": -5.995, "north": 37.005}

TOOLS = [
    "spatial.nearest_neighbor", "spatial.within_distance", "spatial.intersects",
    "spatial.difference", "spatial.spatial_join", "spatial.clip",
]


def _layer(name, table, kind):
    return {
        "name": name,
        "table": table,
        "geom_col": "the_geom",
        "id_col": "id",
        "fields": ["name", "category"],
        "filter_fields": ["name", "category"],
        "geometry_kind": kind,
        "srid": 4326,
    }


CATALOG = [
    _layer(POINTS, POINTS_TABLE, "point"),
    _layer(LINES, LINES_TABLE, "line"),
    _layer(ZONES, ZONES_TABLE, "polygon"),
]


@override_settings(AGENTS_GIS_DB_ALIAS="default", AGENTS_GIS_SCHEMA="public")
class FilterParamsOrderTests(APITestCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._patcher = patch("agents_gis.service.close_old_connections", lambda: None)
        cls._patcher.start()
        request_finished.disconnect(close_old_connections)

        with connection.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis;")
            for tbl in (POINTS_TABLE, LINES_TABLE, ZONES_TABLE):
                cur.execute(f"DROP TABLE IF EXISTS {tbl};")

            # Zonas de ~89 x 111 m; el parque solapa el 40 % este de zona_res
            cur.execute(f"""
                CREATE TABLE {ZONES_TABLE} (
                    id integer PRIMARY KEY,
                    name varchar(50),
                    category varchar(50),
                    the_geom geometry(Polygon, 4326) NOT NULL
                );
                INSERT INTO {ZONES_TABLE} VALUES
                (1, 'zona_res', 'residential',
                   ST_MakeEnvelope(-6.001, 37.0, -6.0, 37.001, 4326)),
                (2, 'zona_com', 'commercial',
                   ST_MakeEnvelope(-5.999, 37.0, -5.998, 37.001, 4326)),
                (3, 'zona_res_lejos', 'residential',
                   ST_MakeEnvelope(-5.991, 37.0, -5.990, 37.001, 4326)),
                (4, 'zona_parque', 'park',
                   ST_MakeEnvelope(-6.0004, 37.0, -6.0, 37.001, 4326));
            """)
            cur.execute(f"""
                CREATE TABLE {POINTS_TABLE} (
                    id integer PRIMARY KEY,
                    name varchar(50),
                    category varchar(50),
                    the_geom geometry(Point, 4326) NOT NULL
                );
                INSERT INTO {POINTS_TABLE} VALUES
                (1, 'cto_en_res',   'cto', ST_GeomFromText('POINT(-6.0005 37.0005)', 4326)),
                (2, 'cto_en_com',   'cto', ST_GeomFromText('POINT(-5.9985 37.0005)', 4326)),
                (3, 'ont_en_res',   'ont', ST_GeomFromText('POINT(-6.0006 37.0006)', 4326)),
                (4, 'cto_fuera',    'cto', ST_GeomFromText('POINT(-5.9905 37.0005)', 4326));
            """)
            cur.execute(f"""
                CREATE TABLE {LINES_TABLE} (
                    id integer PRIMARY KEY,
                    name varchar(50),
                    category varchar(50),
                    the_geom geometry(LineString, 4326) NOT NULL
                );
                INSERT INTO {LINES_TABLE} VALUES
                (1, 'trunk_a', 'trunk',
                   ST_GeomFromText('LINESTRING(-6.002 37.0005, -5.997 37.0005)', 4326)),
                (2, 'drop_a', 'drop',
                   ST_GeomFromText('LINESTRING(-6.0007 36.9995, -6.0007 37.0015)', 4326)),
                (3, 'trunk_lejos', 'trunk',
                   ST_GeomFromText('LINESTRING(-5.992 37.0005, -5.989 37.0005)', 4326));
            """)

    @classmethod
    def tearDownClass(cls):
        cls._patcher.stop()
        request_finished.connect(close_old_connections)
        try:
            with connection.cursor() as cur:
                for tbl in (POINTS_TABLE, LINES_TABLE, ZONES_TABLE):
                    cur.execute(f"DROP TABLE IF EXISTS {tbl};")
        finally:
            super().tearDownClass()

    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="fparams_user", password="secret")
        self.token = Token.objects.create(user=self.user)
        self.agent = Agent.objects.create(
            name="fparams-test-agent",
            profile="investigate",
            is_active=True,
            tool_allowlist=TOOLS,
            gis_db_connections=[],
            gis_layers_catalog=CATALOG,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")

    def _run_tool(self, name, args):
        """Ejecuta la tool vía API y devuelve su `data` (falla si no es ok)."""
        create = self.client.post(reverse("runs-list"), {
            "agent": self.agent.id,
            "input_json": {"goal": "filter params test",
                           "tool_call": {"name": name, "args": args}},
        }, format="json")
        self.assertEqual(create.status_code, 201)
        execute = self.client.post(
            reverse("runs-execute", kwargs={"pk": create.data["id"]}), {}, format="json"
        )
        self.assertEqual(execute.status_code, 200)
        out = execute.data["output_json"]
        self.assertTrue(out["ok"], out)
        return out["data"]

    # ── spatial.nearest_neighbor ──────────────────────────────────────────────

    def test_nearest_neighbor_bbox_and_both_filters(self):
        """bbox + filtro fuente + filtro vecino + max_distance_m a la vez."""
        data = self._run_tool("spatial.nearest_neighbor", {
            "source_layer": POINTS,
            "neighbor_layer": ZONES,
            "neighbor_fields": ["name"],
            "max_distance_m": 200,
            "bbox": BBOX,
            "source_filters": {"category": "cto"},
            "neighbor_filters": {"category": "commercial"},
        })
        pairs = {p["src_fid"]: p for p in data["pairs"]}
        self.assertEqual(set(pairs), {1, 2})
        self.assertEqual({p["nbr_name"] for p in pairs.values()}, {"zona_com"})
        self.assertEqual(pairs[2]["distance_m"], 0)
        self.assertTrue(100 < pairs[1]["distance_m"] < 200, pairs[1])

    def test_nearest_neighbor_max_distance_excludes_far_sources(self):
        """El parámetro de distancia no se confunde con los del bbox."""
        data = self._run_tool("spatial.nearest_neighbor", {
            "source_layer": POINTS,
            "neighbor_layer": ZONES,
            "max_distance_m": 50,
            "bbox": BBOX,
            "source_filters": {"category": "cto"},
            "neighbor_filters": {"category": "commercial"},
        })
        self.assertEqual([p["src_fid"] for p in data["pairs"]], [2])

    # ── spatial.within_distance ───────────────────────────────────────────────

    def test_within_distance_bbox_and_both_filters(self):
        """bbox + filtro fuente + filtro referencia, con y sin min_distance."""
        args = {
            "source_layer": POINTS,
            "reference_layer": LINES,
            "distance_m": 30,
            "bbox": BBOX,
            "source_filters": {"category": "cto"},
            "reference_filters": {"category": "drop"},
        }
        data = self._run_tool("spatial.within_distance", {**args, "include_min_distance": True})
        self.assertEqual(data["total_within_distance"], 1)
        self.assertEqual([f["fid"] for f in data["features"]], [1])
        # 0.0002° de longitud ≈ 22 m en EPSG:3857
        self.assertTrue(15 < data["features"][0]["min_distance_m"] < 30, data["features"])

        data = self._run_tool("spatial.within_distance", {**args, "include_min_distance": False})
        self.assertEqual(data["total_within_distance"], 1)
        self.assertEqual([f["fid"] for f in data["features"]], [1])
        self.assertNotIn("min_distance_m", data["features"][0])

    def test_within_distance_returns_the_closest_first(self):
        args = {
            "source_layer": POINTS,
            "reference_layer": ZONES,
            "distance_m": 250,
            "bbox": BBOX,
            "reference_filters": {"category": "commercial"},
        }
        data = self._run_tool("spatial.within_distance", args)
        # El 2 está dentro de la zona comercial; el 1 y el 3, a ~170 y ~180 m.
        self.assertEqual([f["fid"] for f in data["features"]], [2, 1, 3])
        distances = [f["min_distance_m"] for f in data["features"]]
        self.assertEqual(distances, sorted(distances))

        # Con límite se quedan los más cercanos, no los de id más bajo.
        data = self._run_tool("spatial.within_distance", {**args, "limit": 1})
        self.assertEqual([f["fid"] for f in data["features"]], [2])
        self.assertEqual(data["total_within_distance"], 3)

        data = self._run_tool("spatial.within_distance", {**args, "include_min_distance": False})
        self.assertEqual([f["fid"] for f in data["features"]], [1, 2, 3])

    # ── spatial.intersects ────────────────────────────────────────────────────

    def test_intersects_bbox_and_both_filters(self):
        """bbox + filtro source + filtro target; también con geometría simplificada."""
        args = {
            "source_layer": LINES,
            "target_layer": ZONES,
            "bbox": BBOX,
            "source_filters": {"category": "trunk"},
            "target_filters": {"category": "residential"},
        }
        for extra in ({}, {"include_geom": True, "simplify_meters": 1}):
            with self.subTest(extra=extra):
                data = self._run_tool("spatial.intersects", {**args, **extra})
                self.assertEqual(data["count_total"], 1)
                pairs = [(it["source_id"], it["target_id"]) for it in data["items"]]
                self.assertEqual(pairs, [(1, 1)])
                # trunk_a cruza zona_res de lado a lado: 0.001° ≈ 89 m
                self.assertTrue(85 < data["items"][0]["intersection_length_m"] < 93, data["items"])
                if extra:
                    self.assertIn("LineString", data["items"][0]["intersection_geojson"])

    # ── spatial.difference ────────────────────────────────────────────────────

    def test_difference_with_subtract_filters(self):
        """Capas con el mismo nombre de columna de geometría + filtro de subtract."""
        data = self._run_tool("spatial.difference", {
            "source_layer": ZONES,
            "source_id": 1,
            "subtract_layer": ZONES,
            "subtract_filters": {"category": "park"},
        })
        self.assertEqual(data["subtracted_features"], 1)
        self.assertEqual(data["attributes"]["name"], "zona_res")
        ratio = data["difference_area_m2"] / data["original_area_m2"]
        self.assertAlmostEqual(ratio, 0.6, places=2)
        self.assertIn("Polygon", data["difference_geom"])

    def test_difference_filter_without_matches_keeps_area(self):
        """Si el filtro no deja nada que restar, el área no cambia."""
        data = self._run_tool("spatial.difference", {
            "source_layer": ZONES,
            "source_id": 1,
            "subtract_layer": ZONES,
            "subtract_filters": {"category": ["commercial", "industrial"]},
            "include_geom": False,
        })
        self.assertEqual(data["subtracted_features"], 0)
        self.assertAlmostEqual(data["difference_area_m2"], data["original_area_m2"], places=3)

    # ── spatial.spatial_join ──────────────────────────────────────────────────

    def test_spatial_join_bbox_and_source_filters(self):
        """Ambos modos con bbox + filtro: cada cto recibe su zona."""
        for join_type in ("nearest", "contains"):
            with self.subTest(join_type=join_type):
                data = self._run_tool("spatial.spatial_join", {
                    "source_layer": POINTS,
                    "join_layer": ZONES,
                    "join_type": join_type,
                    "join_fields": ["name", "category"],
                    "bbox": BBOX,
                    "source_filters": {"category": "cto"},
                })
                joined = {it["id"]: (it["join_name"], it["join_category"]) for it in data["items"]}
                self.assertEqual(joined, {
                    1: ("zona_res", "residential"),
                    2: ("zona_com", "commercial"),
                })
                if join_type == "nearest":
                    self.assertEqual({it["join_distance_m"] for it in data["items"]}, {0})

    # ── spatial.clip ──────────────────────────────────────────────────────────

    def test_clip_by_bbox_with_source_filters(self):
        """Recorte por bbox (sin clip_layer) + filtro, con y sin geometría."""
        narrow = {"west": -6.001, "south": 36.995, "east": -6.0, "north": 37.005}
        for include_geom in (True, False):
            with self.subTest(include_geom=include_geom):
                data = self._run_tool("spatial.clip", {
                    "source_layer": LINES,
                    "bbox": narrow,
                    "source_filters": {"category": "trunk"},
                    "include_geom": include_geom,
                })
                self.assertEqual([it["name"] for it in data["items"]], ["trunk_a"])
                # Solo queda el tramo dentro del bbox: 0.001° ≈ 89 m
                self.assertTrue(85 < data["items"][0]["clipped_length_m"] < 93, data["items"])
                self.assertEqual("clipped_geom" in data["items"][0], include_geom)

    def test_clip_by_layer_with_source_filters(self):
        """Recorte por feature de otra capa + filtro de source."""
        data = self._run_tool("spatial.clip", {
            "source_layer": LINES,
            "clip_layer": ZONES,
            "clip_id": 1,
            "source_filters": {"category": ["drop"]},
            "include_geom": False,
        })
        self.assertEqual([it["name"] for it in data["items"]], ["drop_a"])
        # drop_a atraviesa la zona de sur a norte: 0.001° de latitud ≈ 111 m
        self.assertTrue(107 < data["items"][0]["clipped_length_m"] < 115, data["items"])
