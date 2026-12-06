"""
Tests del bloque de optimización: cliente LLM compartido y registro de consumo,
orden del prompt del planner, prefiltro espacial de spatial.nearby y caché de
tramos de red.

Ejecutar:
    python manage.py test tests.test_optimizations
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from agents_core.models import Agent, Run
from agents_core.runner import execute_run
from agents_gis import service, tools_network_trace
from agents_gis.context import _current_agent, set_agent_context
from agents_gis.tools_nearby import SpatialNearbyTool
from agents_llm import client as llm_client
from agents_llm.planner import build_planner_system_prompt, build_planner_user_prompt

LON, LAT = -3.7038, 40.4168

PTS_4326 = {
    "name": "opt_pts", "table": "opt_test_points", "geom_col": "the_geom",
    "id_col": "id", "fields": ["name"], "filter_fields": ["name"],
    "geometry_kind": "point", "srid": 4326,
}
PTS_UTM = {
    "name": "opt_pts_utm", "table": "opt_test_points_utm", "geom_col": "geom",
    "id_col": "gid", "fields": ["name"], "filter_fields": ["name"],
    "geometry_kind": "point", "srid": 25830,
}


def _fake_response(prompt=100, completion=20, cached=64, content="{}"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(
            prompt_tokens=prompt,
            completion_tokens=completion,
            prompt_tokens_details=SimpleNamespace(cached_tokens=cached),
        ),
    )


@override_settings(OPENAI_API_KEY="sk-test")
class LlmClientTests(SimpleTestCase):
    def test_client_is_shared_between_calls(self):
        self.assertIs(llm_client.get_openai_client(), llm_client.get_openai_client())

    def test_client_is_rebuilt_when_config_changes(self):
        first = llm_client.get_openai_client()
        with override_settings(OPENAI_API_KEY="sk-other"):
            self.assertIsNot(llm_client.get_openai_client(), first)

    def test_max_retries_comes_from_settings(self):
        with override_settings(AGENTS_OPENAI_MAX_RETRIES=5):
            self.assertEqual(llm_client.get_openai_client().max_retries, 5)

    def test_usage_is_collected_only_inside_the_block(self):
        fake = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=lambda **kw: _fake_response(content='{"a": 1}'))
            )
        )
        with patch.object(llm_client, "get_openai_client", return_value=fake):
            with llm_client.collect_llm_usage() as calls:
                out = llm_client.chat_completion_json(system_prompt="s", user_prompt="u")
                llm_client.chat_completion_text(system_prompt="s", user_prompt="u")
            # Fuera del bloque no hay dónde anotar y no falla.
            llm_client.chat_completion_text(system_prompt="s", user_prompt="u")

        self.assertEqual(out, {"a": 1})
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["prompt_tokens"], 100)
        self.assertEqual(calls[0]["cached_tokens"], 64)
        total = llm_client.summarize_llm_usage(calls)
        self.assertEqual(total["calls"], 2)
        self.assertEqual(total["prompt_tokens"], 200)
        self.assertEqual(total["completion_tokens"], 40)

    def test_response_without_usage_does_not_break(self):
        fake = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **kw: SimpleNamespace(
                        choices=[SimpleNamespace(message=SimpleNamespace(content="hola"))]
                    )
                )
            )
        )
        with patch.object(llm_client, "get_openai_client", return_value=fake):
            with llm_client.collect_llm_usage() as calls:
                self.assertEqual(
                    llm_client.chat_completion_text(system_prompt="s", user_prompt="u"), "hola"
                )
        self.assertEqual(calls[0]["prompt_tokens"], 0)


class PlannerPromptTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="opt_planner")
        self.agent = Agent.objects.create(
            name="opt-agent", is_active=True, gis_layers_catalog=[PTS_4326, PTS_UTM],
        )
        self.run = Run.objects.create(agent=self.agent, user=user, input_json={})
        token = set_agent_context(self.agent)
        self.addCleanup(_current_agent.reset, token)

    def _prompt(self, goal, bbox_west):
        return build_planner_user_prompt(
            self.run,
            {"goal": goal, "map_context": {"bbox": {"west": bbox_west}, "zoom": 17}},
        )

    def test_static_part_lives_in_the_system_prompt(self):
        # Tools, ejemplos y catálogo de capas van en el prompt de sistema, que
        # es idéntico entre peticiones del mismo agente (cacheable entero).
        system = build_planner_system_prompt(self.run)
        for section in ("## Tools", "## Examples", "## Layers", "## Agent"):
            self.assertIn(section, system)
        self.assertIn("spatial.query_layer", system)
        self.assertIn(PTS_4326["name"], system)
        self.assertEqual(system, build_planner_system_prompt(self.run))

        user = self._prompt("cuenta los portales de la zona", -3.70)
        self.assertLess(len(user), len(system) / 5)
        self.assertNotIn("tools_catalog", user)

    def test_tools_are_rendered_as_compact_signatures(self):
        from agents_llm.planner import render_tools_catalog

        text = render_tools_catalog([{
            "name": "spatial.demo",
            "description": "Demo tool.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "layer": {"type": "string", "description": "Layer name."},
                    "bbox": {"type": "object", "properties": {
                        k: {"type": "number"} for k in ("west", "south", "east", "north")}},
                    "mode": {"type": "string", "enum": ["a", "b"]},
                    "aggs": {"type": "array", "items": {"type": "object", "properties": {
                        "field": {"type": "string"}}, "required": ["field"]}},
                },
                "required": ["layer"],
            },
        }])
        self.assertIn("- layer* (string): Layer name.", text)
        self.assertIn("- bbox (bbox)", text)
        self.assertIn("- mode (a|b)", text)
        self.assertIn("- aggs ([{field*: string}])", text)
        self.assertNotIn("properties", text)

    def test_goal_goes_last_and_json_is_compact(self):
        prompt = self._prompt("cuenta los portales", -3.70)
        data = json.loads(prompt)
        self.assertEqual(list(data)[-1], "goal")
        self.assertEqual(data["goal"], "cuenta los portales")
        self.assertNotIn("\n", prompt)


class NearbyPrefilterTests(TestCase):
    """El prefiltro por caja no cambia el resultado de spatial.nearby."""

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
                "CREATE TABLE opt_test_points (id serial PRIMARY KEY, name text, "
                "the_geom geometry(Point, 4326))"
            )
            # Malla de 41x41 puntos, ~±9 km alrededor del centro.
            cur.execute(
                "INSERT INTO opt_test_points (name, the_geom) "
                "SELECT 'p' || i || '_' || j, "
                "ST_SetSRID(ST_MakePoint(%s + i * 0.005, %s + j * 0.004), 4326) "
                "FROM generate_series(-20, 20) i, generate_series(-20, 20) j",
                [LON, LAT],
            )
            cur.execute("CREATE INDEX ON opt_test_points USING gist (the_geom)")
            cur.execute(
                "CREATE TABLE opt_test_points_utm AS "
                "SELECT id AS gid, name, ST_Transform(the_geom, 25830)::geometry(Point, 25830) AS geom "
                "FROM opt_test_points"
            )
            cur.execute("CREATE INDEX ON opt_test_points_utm USING gist (geom)")
            cur.execute("ANALYZE opt_test_points")
            cur.execute("ANALYZE opt_test_points_utm")
        cls.agent = Agent.objects.create(
            name="opt-nearby", is_active=True, gis_layers_catalog=[PTS_4326, PTS_UTM],
        )

    def setUp(self):
        token = set_agent_context(self.agent)
        self.addCleanup(_current_agent.reset, token)

    def _ids(self, layer, radius_m, point=None):
        res = SpatialNearbyTool().invoke(args={
            "layer": layer["name"],
            "point": point or {"lon": LON, "lat": LAT},
            "radius_m": radius_m,
            "limit": 5000,
        })
        self.assertTrue(res.ok, res.error)
        # La tool limita los items devueltos y count_total cuenta todos. En el
        # corte hay puntos de la malla a la misma distancia, así que se comparan
        # las distancias (deterministas) y los ids solo cuando caben todos.
        items = res.data["items"]
        total = res.data["count_total"]
        distances = [round(item["distance_m"], 3) for item in items]
        ids = sorted(item[layer["id_col"]] for item in items) if total <= len(items) else None
        return total, distances, ids

    def test_same_results_with_and_without_prefilter(self):
        off_center = {"lon": LON + 0.0123, "lat": LAT - 0.0077}
        for layer in (PTS_4326, PTS_UTM):
            for radius_m in (30, 450, 2000, 7500, 50_000):
                for point in (None, off_center):
                    with self.subTest(layer=layer["name"], radius_m=radius_m, point=point):
                        with_prefilter = self._ids(layer, radius_m, point)
                        with patch(
                            "agents_gis.tools_nearby.radius_bbox_prefilter",
                            return_value=("", []),
                        ):
                            without = self._ids(layer, radius_m, point)
                        self.assertEqual(with_prefilter, without)
        # El caso no es trivial: hay radios que dejan puntos dentro y fuera.
        self.assertTrue(0 < self._ids(PTS_UTM, 2000)[0] < 41 * 41)

    def test_prefilter_lets_the_planner_use_the_spatial_index(self):
        for layer in (PTS_4326, PTS_UTM):
            qgeom = service.quote_col(layer["geom_col"])
            sql, params = service.radius_bbox_prefilter(qgeom, layer["srid"], LON, LAT, 300)
            with connection.cursor() as cur:
                cur.execute(
                    f"EXPLAIN SELECT 1 FROM {layer['table']} WHERE {sql}", params
                )
                plan = "\n".join(r[0] for r in cur.fetchall())
            self.assertIn("Index", plan, plan)
            self.assertNotIn("Seq Scan", plan, plan)

    def test_prefilter_is_skipped_where_a_box_is_not_reliable(self):
        self.assertEqual(service.radius_bbox_prefilter('"g"', 4326, 0, 89, 100), ("", []))
        self.assertEqual(service.radius_bbox_prefilter('"g"', 4326, 179.9, 0, 100), ("", []))
        self.assertEqual(service.radius_bbox_prefilter('"g"', 4326, 0, 0, 0), ("", []))


LINE_LAYER = {
    "name": "opt_lines", "table": "opt_lines", "geom_col": "geom", "id_col": "id",
    "fields": ["name"], "geometry_kind": "line", "srid": 4326,
}


class NetworkRowsCacheTests(SimpleTestCase):
    def setUp(self):
        tools_network_trace.clear_network_rows_cache()
        self.addCleanup(tools_network_trace.clear_network_rows_cache)
        self.fetches = []

        def fake_fetch(layer, args, include_geom):
            self.fetches.append(args.get("bbox"))
            return [{"id": len(self.fetches)}]

        p = patch.object(tools_network_trace, "_fetch_network_rows_uncached", fake_fetch)
        p.start()
        self.addCleanup(p.stop)

    def _fetch(self, bbox, include_geom=False, **extra):
        return tools_network_trace._fetch_network_rows(
            LINE_LAYER, {"bbox": bbox, **extra}, include_geom
        )

    def test_same_layer_and_bbox_hits_the_database_once(self):
        bbox = {"west": -3.71, "south": 40.41, "east": -3.70, "north": 40.42}
        # Los puntos de la ruta no forman parte de la clave: solo capa y bbox.
        first = self._fetch(bbox, start_point={"lon": -3.705, "lat": 40.415})
        second = self._fetch(dict(bbox), start_point={"lon": -3.701, "lat": 40.411})
        self.assertEqual(len(self.fetches), 1)
        self.assertEqual(first, second)

    def test_different_bbox_or_geometry_flag_is_a_different_entry(self):
        bbox = {"west": -3.71, "south": 40.41, "east": -3.70, "north": 40.42}
        self._fetch(bbox)
        self._fetch({**bbox, "east": -3.69})
        self._fetch(bbox, include_geom=True)
        self.assertEqual(len(self.fetches), 3)

    def test_entries_expire(self):
        bbox = {"west": 0, "south": 0, "east": 1, "north": 1}
        with patch.object(tools_network_trace.time, "monotonic", return_value=1000.0):
            self._fetch(bbox)
        with patch.object(tools_network_trace.time, "monotonic", return_value=1000.0 + 31):
            self._fetch(bbox)
        self.assertEqual(len(self.fetches), 2)

    @override_settings(AGENTS_GIS_NETWORK_CACHE_TTL_S=0)
    def test_ttl_zero_disables_the_cache(self):
        bbox = {"west": 0, "south": 0, "east": 1, "north": 1}
        self._fetch(bbox)
        self._fetch(bbox)
        self.assertEqual(len(self.fetches), 2)

    def test_cache_is_bounded(self):
        for i in range(tools_network_trace._NETWORK_CACHE_MAX_ENTRIES + 10):
            self._fetch({"west": i, "south": 0, "east": i + 1, "north": 1})
        self.assertLessEqual(
            len(tools_network_trace._network_rows_cache),
            tools_network_trace._NETWORK_CACHE_MAX_ENTRIES,
        )


class RunLlmUsageTests(TestCase):
    def test_run_output_reports_llm_usage_per_stage(self):
        user = get_user_model().objects.create_user(username="opt_usage")
        agent = Agent.objects.create(
            name="opt-usage", is_active=True, tool_allowlist=["spatial.query_layer"],
        )
        run = Run.objects.create(agent=agent, user=user, input_json={"goal": "contar"})

        def fake_plan(run, payload, execution_context=None):
            llm_client._record_usage(_fake_response(1200, 80, 1024), "m", 40)
            return {"steps": [{"type": "final"}]}

        def fake_synth(**kwargs):
            llm_client._record_usage(_fake_response(300, 50, 0), "m", 25)
            return {"final_text": "hecho"}

        with patch("agents_core.runner.plan_run", side_effect=fake_plan), \
                patch("agents_core.runner.synthesize_run", side_effect=fake_synth):
            execute_run(run)
        run.refresh_from_db()

        self.assertEqual(run.status, "succeeded", run.error)
        usage = run.output_json["llm_usage"]
        self.assertEqual([s["stage"] for s in usage["stages"]], ["plan", "synthesize"])
        self.assertEqual(usage["total"]["calls"], 2)
        self.assertEqual(usage["total"]["prompt_tokens"], 1500)
        self.assertEqual(usage["total"]["cached_tokens"], 1024)
        plan_step = run.steps.get(name="llm.plan")
        self.assertEqual(plan_step.latency_ms, 40)
