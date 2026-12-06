"""
Tests de la selección de mapa: lo que un run resalta sale de los resultados de
las tools (capa + ids) y la consulta la construye el backend. El LLM no
escribe SQL.

Ejecutar:
    python manage.py test tests.test_map_selection
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from agents_core.map_selection import (
    MAX_IDS_PER_LAYER,
    build_map_selection,
    selection_for_run,
    selection_to_features,
)
from agents_core.models import Agent, Run
from agents_core.runner import execute_run
from agents_gis.context import _current_agent, set_agent_context
from agents_llm import synthesizer

PORTALES = {
    "name": "portales", "table": "msel_portales", "geom_col": "the_geom",
    "id_col": "id", "geometry_kind": "point", "srid": 4326,
}
TRAMOS = {
    "name": "tramos", "table": "msel_tramos", "geom_col": "geom",
    "id_col": "gid", "geometry_kind": "line", "srid": 25830,
}
ARQUETAS = {
    "name": "arquetas", "table": "msel_arquetas", "geom_col": "the_geom",
    "id_col": "uuid", "geometry_kind": "point", "srid": 4326,
}
CATALOG = [PORTALES, TRAMOS, ARQUETAS]


def _step(step_id, name, data, ok=True):
    return {"id": step_id, "type": "tool", "name": name, "ok": ok, "data": data}


def _by_layer(selection):
    return {(e["layer"], e["role"]): e["ids"] for e in selection["layers"]}


class BuildMapSelectionTests(SimpleTestCase):
    def test_items_use_the_layer_id_column(self):
        outputs = [
            _step("s1", "spatial.query_layer", {
                "layer": "tramos",
                "items": [{"gid": 4, "id": 999}, {"gid": 9}, {"otro": 1}],
            }),
        ]
        selection = build_map_selection(outputs, CATALOG)
        self.assertEqual(_by_layer(selection), {("tramos", "result"): ["4", "9"]})
        self.assertFalse(selection["truncated"])

    def test_intermediate_step_becomes_source(self):
        plan = {"steps": [
            {"id": "s1", "type": "tool", "name": "spatial.query_layer", "args": {"layer": "arquetas"}},
            {"id": "s2", "type": "tool", "name": "spatial.nearby", "depends_on": ["s1"],
             "args": {"layer": "portales", "point": "$step:s1.data.items.0.centroid"}},
        ]}
        outputs = [
            _step("s1", "spatial.query_layer", {"layer": "arquetas", "items": [{"uuid": "a-1"}]}),
            _step("s2", "spatial.nearby", {"layer": "portales", "items": [{"id": 1}, {"id": 2}]}),
        ]
        selection = build_map_selection(outputs, CATALOG, plan)
        self.assertEqual(_by_layer(selection), {
            ("arquetas", "source"): ["a-1"],
            ("portales", "result"): ["1", "2"],
        })
        # El resultado va al final para pintarse encima.
        self.assertEqual(selection["layers"][-1]["role"], "result")

    def test_reference_in_args_marks_step_as_intermediate_without_depends_on(self):
        plan = {"steps": [
            {"id": "s1", "type": "tool", "args": {}},
            {"id": "s2", "type": "tool", "args": {"source_id": "$step:s1.data.items.0.id"}},
        ]}
        outputs = [_step("s1", "spatial.query_layer", {"layer": "portales", "items": [{"id": 7}]})]
        self.assertEqual(
            _by_layer(build_map_selection(outputs, CATALOG, plan)), {("portales", "source"): ["7"]}
        )

    def test_intersects_within_distance_and_buffer(self):
        outputs = [
            _step("s1", "spatial.intersects", {
                "source_layer": "tramos", "target_layer": "portales",
                "items": [{"source_id": 1, "target_id": 10}, {"source_id": 1, "target_id": 11}],
            }),
            _step("s2", "spatial.within_distance", {
                "source_layer": "arquetas", "features": [{"fid": "u-1"}, {"fid": "u-2"}],
            }),
            _step("s3", "spatial.buffer", {
                "target_layer": "portales", "source": {"type": "layer_element", "layer": "arquetas", "id": "u-9"},
                "items": [{"id": 20}],
            }),
        ]
        selection = _by_layer(build_map_selection(outputs, CATALOG))
        self.assertEqual(selection[("tramos", "result")], ["1"])
        self.assertEqual(selection[("portales", "neighbor")], ["10", "11"])
        self.assertEqual(selection[("portales", "result")], ["20"])
        self.assertEqual(selection[("arquetas", "result")], ["u-1", "u-2"])
        self.assertEqual(selection[("arquetas", "source")], ["u-9"])

    def test_nearest_neighbor_adds_connection_lines(self):
        outputs = [_step("s1", "spatial.nearest_neighbor", {
            "source_layer": "portales", "neighbor_layer": "arquetas",
            "pairs": [{"src_fid": 1, "src_lon": -3.7, "src_lat": 40.4,
                       "nbr_fid": "u-1", "nbr_lon": -3.71, "nbr_lat": 40.41}],
        })]
        selection = build_map_selection(outputs, CATALOG)
        self.assertEqual(_by_layer(selection), {
            ("portales", "source"): ["1"], ("arquetas", "neighbor"): ["u-1"],
        })
        line = selection["features"][0]
        self.assertEqual(line["properties"]["_feature_type"], "connection")
        self.assertEqual(line["geometry"]["coordinates"], [[-3.7, 40.4], [-3.71, 40.41]])

    def test_network_trace_selects_path_segments_and_endpoints(self):
        outputs = [_step("s1", "spatial.network_trace", {
            "layer": "tramos", "path_found": True, "segment_ids": [3, 4, 4, 5],
            "start_point": {"lon": -3.7, "lat": 40.4}, "end_point": {"lon": -3.6, "lat": 40.5},
        })]
        selection = build_map_selection(outputs, CATALOG)
        self.assertEqual(_by_layer(selection), {("tramos", "result"): ["3", "4", "5"]})
        self.assertEqual(
            [f["geometry"]["type"] for f in selection["features"]], ["Point", "Point"]
        )

    def test_context_pack_reads_nested_results(self):
        outputs = [_step("s1", "spatial.context_pack", {
            "nearby": [
                {"ok": True, "data": {"layer": "portales", "items": [{"id": 5}]}},
                {"ok": False, "data": {"layer": "portales", "items": [{"id": 6}]}},
            ],
            "intersections": [],
        })]
        self.assertEqual(
            _by_layer(build_map_selection(outputs, CATALOG)), {("portales", "result"): ["5"]}
        )

    def test_ignores_failed_steps_and_layers_outside_the_catalog(self):
        outputs = [
            _step("s1", "spatial.query_layer", {"layer": "portales", "items": [{"id": 1}]}, ok=False),
            _step("s2", "spatial.query_layer", {"layer": "pg_shadow", "items": [{"id": 1}]}),
            _step("s3", "spatial.aggregate", {"layer": "portales", "groups": [{"count": 3}]}),
            {"type": "final"},
        ]
        self.assertEqual(build_map_selection(outputs, CATALOG)["layers"], [])

    def test_result_id_is_not_repeated_with_another_role(self):
        outputs = [
            _step("s1", "spatial.query_layer", {"layer": "portales", "items": [{"id": 1}, {"id": 2}]}),
            _step("s2", "spatial.nearest_neighbor", {
                "source_layer": "portales", "neighbor_layer": "arquetas",
                "pairs": [{"src_fid": 1, "nbr_fid": "u-1"}],
            }),
        ]
        selection = _by_layer(build_map_selection(outputs, CATALOG))
        self.assertEqual(selection[("portales", "result")], ["1", "2"])
        self.assertNotIn(("portales", "source"), selection)

    def test_caps_ids_per_layer(self):
        items = [{"id": i} for i in range(MAX_IDS_PER_LAYER + 50)]
        selection = build_map_selection(
            [_step("s1", "spatial.query_layer", {"layer": "portales", "items": items})], CATALOG
        )
        self.assertEqual(len(selection["layers"][0]["ids"]), MAX_IDS_PER_LAYER)
        self.assertTrue(selection["truncated"])


class SynthesizerPromptTests(SimpleTestCase):
    def test_synthesizer_no_longer_asks_for_sql(self):
        self.assertFalse(hasattr(synthesizer, "SYNTHESIZER_SQL_ADDENDUM"))
        self.assertNotIn("final_sql", synthesizer.SYNTHESIZER_SYSTEM_PROMPT)
        self.assertNotIn("SELECT", synthesizer.SYNTHESIZER_SYSTEM_PROMPT)
        # response_format=json_object exige que el prompt pida JSON.
        self.assertIn("JSON", synthesizer.SYNTHESIZER_SYSTEM_PROMPT)

    def test_synthesize_run_returns_only_text(self):
        with patch.object(
            synthesizer, "chat_completion_json",
            return_value={"final_text": "hola", "final_sql": "DROP TABLE x"},
        ) as chat:
            result = synthesizer.synthesize_run(
                goal="g", agent_name="a", agent_profile="compact",
                plan={"steps": []}, step_outputs=[],
            )
        self.assertEqual(result, {"final_text": "hola"})
        prompt = json.loads(chat.call_args.kwargs["user_prompt"])
        self.assertNotIn("gis_layers_catalog", prompt)


class SelectionGeoJsonTests(TestCase):
    """De la selección a geometrías, contra PostGIS."""

    @classmethod
    def setUpClass(cls):
        cls._close_patch = patch("agents_gis.service.close_old_connections", lambda: None)
        cls._close_patch.start()
        cls.addClassCleanup(cls._close_patch.stop)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        with connection.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            cur.execute(
                "CREATE TABLE msel_portales (id serial PRIMARY KEY, the_geom geometry(Point, 4326))"
            )
            cur.execute(
                "INSERT INTO msel_portales (the_geom) "
                "SELECT ST_SetSRID(ST_MakePoint(-3.70 + i * 0.001, 40.40), 4326) "
                "FROM generate_series(1, 20) i"
            )
            cur.execute(
                "CREATE TABLE msel_tramos (gid text PRIMARY KEY, geom geometry(LineString, 25830))"
            )
            cur.execute(
                "INSERT INTO msel_tramos VALUES "
                "('T-1', ST_Transform(ST_SetSRID(ST_MakeLine(ST_MakePoint(-3.70, 40.40), "
                "ST_MakePoint(-3.69, 40.41)), 4326), 25830)), ('T-2', NULL)"
            )
            cur.execute(
                "CREATE TABLE msel_arquetas (uuid uuid PRIMARY KEY, the_geom geometry(Point, 4326))"
            )
            cur.execute(
                "INSERT INTO msel_arquetas VALUES "
                "('11111111-1111-1111-1111-111111111111', ST_SetSRID(ST_MakePoint(-3.7, 40.4), 4326))"
            )
        cls.user = get_user_model().objects.create_user(username="msel-user")
        cls.agent = Agent.objects.create(
            name="msel-agent", owner=cls.user, is_active=True, gis_layers_catalog=CATALOG,
        )

    def _features(self, selection, limit=100, catalog=None):
        token = set_agent_context(self.agent)
        try:
            return selection_to_features(selection, CATALOG if catalog is None else catalog, limit)
        finally:
            _current_agent.reset(token)

    def test_reads_geometries_for_integer_text_and_uuid_ids(self):
        selection = {"layers": [
            {"layer": "arquetas", "role": "source", "ids": ["11111111-1111-1111-1111-111111111111"]},
            {"layer": "tramos", "role": "result", "ids": ["T-1", "T-2", "no-existe"]},
            {"layer": "portales", "role": "result", "ids": ["1", "2"]},
        ]}
        features, truncated = self._features(selection)
        self.assertFalse(truncated)
        by_layer = {}
        for feature in features:
            by_layer.setdefault(feature["properties"]["layer"], []).append(feature)
        self.assertEqual(sorted(f["properties"]["fid"] for f in by_layer["portales"]), [1, 2])
        self.assertEqual(by_layer["arquetas"][0]["properties"]["_feature_type"], "source")
        # T-2 no tiene geometría; la de T-1 sale reproyectada a WGS84.
        self.assertEqual(len(by_layer["tramos"]), 1)
        lon, lat = by_layer["tramos"][0]["geometry"]["coordinates"][0]
        self.assertAlmostEqual(lon, -3.70, places=4)
        self.assertAlmostEqual(lat, 40.40, places=4)

    def test_limit_truncates(self):
        selection = {"layers": [
            {"layer": "portales", "role": "result", "ids": [str(i) for i in range(1, 21)]},
        ]}
        features, truncated = self._features(selection, limit=5)
        self.assertEqual(len(features), 5)
        self.assertTrue(truncated)

    def test_ids_travel_as_parameters(self):
        selection = {"layers": [
            {"layer": "tramos", "role": "result", "ids": ["T-1'); DROP TABLE msel_tramos; --"]},
            # Id que no encaja con la columna entera: la capa se omite sin romper el resto.
            {"layer": "portales", "role": "result", "ids": ["1 OR 1=1"]},
            {"layer": "arquetas", "role": "result", "ids": ["11111111-1111-1111-1111-111111111111"]},
        ]}
        with self.assertLogs("agents_core.map_selection", level="ERROR"):
            features, _ = self._features(selection)
        self.assertEqual([f["properties"]["layer"] for f in features], ["arquetas"])
        with connection.cursor() as cur:
            cur.execute("SELECT count(*) FROM msel_tramos")
            self.assertEqual(cur.fetchone()[0], 2)

    def test_layer_removed_from_catalog_is_not_read(self):
        selection = {"layers": [{"layer": "portales", "role": "result", "ids": ["1"]}]}
        features, _ = self._features(selection, catalog=[TRAMOS])
        self.assertEqual(features, [])

    def test_extra_features_are_returned_as_is(self):
        line = {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
                "properties": {"_feature_type": "connection"}}
        features, _ = self._features({"layers": [], "features": [line]})
        self.assertEqual(features, [line])

    # ── API ────────────────────────────────────────────────────────────────

    def _client(self):
        client = APIClient()
        client.force_authenticate(self.user)
        return client

    def test_geojson_endpoint_uses_stored_selection(self):
        run = Run.objects.create(
            agent=self.agent, user=self.user, status="succeeded",
            output_json={"map_selection": {
                "layers": [{"layer": "portales", "role": "result", "ids": ["3"]}],
                "features": [], "truncated": False,
            }},
        )
        resp = self._client().get(f"/api/runs/{run.pk}/geojson/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["type"], "FeatureCollection")
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["features"][0]["properties"]["fid"], 3)

    def test_geojson_endpoint_computes_selection_for_old_runs(self):
        run = Run.objects.create(
            agent=self.agent, user=self.user, status="succeeded",
            output_json={
                "plan": {"steps": []},
                "executed_outputs": [
                    _step("s1", "spatial.query_layer", {"layer": "portales", "items": [{"id": 4}]}),
                ],
            },
        )
        # Run antiguo sin selección guardada: se calcula de sus pasos.
        self.assertEqual(
            selection_for_run(run)["layers"], [{"layer": "portales", "role": "result", "ids": ["4"]}]
        )
        resp = self._client().get(f"/api/runs/{run.pk}/geojson/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([f["properties"]["fid"] for f in resp.data["features"]], [4])
        self.assertNotIn("final_sql", self._client().get(f"/api/runs/{run.pk}/").data)

    def test_geojson_endpoint_works_for_direct_tool_runs(self):
        run = Run.objects.create(
            agent=self.agent, user=self.user, status="succeeded",
            output_json={
                "ok": True, "tool": "spatial.query_layer", "error": "",
                "data": {"layer": "portales", "items": [{"id": 4}]},
            },
        )
        resp = self._client().get(f"/api/runs/{run.pk}/geojson/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([f["properties"]["fid"] for f in resp.data["features"]], [4])

    def test_geojson_endpoint_is_empty_when_nothing_to_show(self):
        run = Run.objects.create(agent=self.agent, user=self.user, status="succeeded")
        resp = self._client().get(f"/api/runs/{run.pk}/geojson/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["features"], [])

    # ── Runner ─────────────────────────────────────────────────────────────

    @patch("agents_core.runner.synthesize_run", return_value={"final_text": "ok"})
    @patch("agents_core.runner.invoke_tool")
    @patch("agents_core.runner.plan_run")
    def test_runner_stores_map_selection(self, mock_plan, mock_invoke, mock_synth):
        self.agent.tool_allowlist = ["spatial.query_layer"]
        self.agent.save(update_fields=["tool_allowlist"])
        run = Run.objects.create(agent=self.agent, user=self.user, input_json={"goal": "portales"})
        mock_plan.return_value = {"steps": [
            {"id": "s1", "type": "tool", "name": "spatial.query_layer",
             "args": {"layer": "portales"}, "required": True},
            {"type": "final"},
        ]}
        mock_invoke.return_value = (
            SimpleNamespace(ok=True, data={"layer": "portales", "items": [{"id": 2}, {"id": 5}]}, error=""),
            1,
        )

        execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        self.assertFalse(hasattr(run, "final_sql"))
        self.assertEqual(
            run.output_json["map_selection"]["layers"],
            [{"layer": "portales", "role": "result", "ids": ["2", "5"]}],
        )
        self.assertNotIn("gis_layers_catalog", mock_synth.call_args.kwargs)
        resp = self._client().get(f"/api/runs/{run.pk}/geojson/")
        self.assertEqual(sorted(f["properties"]["fid"] for f in resp.data["features"]), [2, 5])
