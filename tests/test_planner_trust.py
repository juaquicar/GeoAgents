"""
El plan del LLM se respeta cuando ya es bueno, y el cliente se adapta a
modelos que no aceptan `temperature`.

Los dos casos salieron al lanzar la suite de evaluación contra un modelo real.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from agents_llm import client as llm_client
from agents_llm.plan_postprocessor import normalize_plan

BBOX = {"west": -3.708, "south": 40.414, "east": -3.699, "north": 40.42}
CATALOG = [
    {"name": "portales", "table": "portales", "geometry_kind": "point"},
    {"name": "arquetas", "table": "arquetas", "geometry_kind": "point"},
    {"name": "tramos", "table": "tramos", "geometry_kind": "line"},
    {"name": "parcelas", "table": "parcelas", "geometry_kind": "polygon"},
    {"name": "zonas", "table": "zonas", "geometry_kind": "polygon"},
]


def _normalize(goal, tool, args, profile="compact"):
    plan = {"steps": [{"id": "s1", "type": "tool", "name": tool, "args": args}, {"type": "final"}]}
    payload = {"goal": goal, "map_context": {"bbox": BBOX, "zoom": 17}}
    result = normalize_plan(plan, payload, agent_profile=profile, gis_layers_catalog=CATALOG)
    return [s for s in result["steps"] if s.get("type") == "tool"]


class GoalRulesRespectThePlannerTests(SimpleTestCase):
    def test_count_within_is_not_replaced_by_intersects(self):
        # "dentro de" dispara la regla de intersección.
        for profile in ("compact", "rich", "investigate"):
            steps = _normalize(
                "¿Cuántos portales hay dentro de cada parcela?",
                "spatial.count_within",
                {"source_layer": "parcelas", "target_layer": "portales", "bbox": BBOX},
                profile,
            )
            self.assertEqual([s["name"] for s in steps], ["spatial.count_within"], profile)
            self.assertEqual(steps[0]["args"]["source_layer"], "parcelas")

    def test_nearest_neighbor_is_not_replaced_by_nearby(self):
        # "cercana" dispara la regla de proximidad.
        steps = _normalize(
            "Para cada portal de la vista, ¿cuál es su arqueta más cercana?",
            "spatial.nearest_neighbor",
            {"source_layer": "portales", "neighbor_layer": "arquetas", "bbox": BBOX},
        )
        self.assertEqual([s["name"] for s in steps], ["spatial.nearest_neighbor"])
        self.assertEqual(steps[0]["args"]["neighbor_layer"], "arquetas")

    def test_layer_listing_is_not_replaced_by_a_summary(self):
        # "que hay" dispara la regla de resumen general.
        steps = _normalize(
            "Lista los tramos que hay en la vista actual.",
            "spatial.query_layer",
            {"layer": "tramos", "bbox": BBOX, "limit": 50},
        )
        self.assertEqual([s["name"] for s in steps], ["spatial.query_layer"])
        self.assertEqual(steps[0]["args"]["layer"], "tramos")

    def test_summary_goal_without_a_usable_plan_still_gets_context_pack(self):
        plan = {"steps": [{"type": "final"}]}
        payload = {"goal": "Resume qué hay en esta zona", "map_context": {"bbox": BBOX, "zoom": 17}}
        result = normalize_plan(plan, payload, agent_profile="compact", gis_layers_catalog=CATALOG)
        tools = [s["name"] for s in result["steps"] if s.get("type") == "tool"]
        self.assertEqual(tools, ["spatial.context_pack"])

    def test_within_a_point_radius_does_not_add_an_intersects_step(self):
        # "within" dispara la regla de intersección; el plan ya responde con nearby.
        point = {"lon": -3.7035, "lat": 40.417}
        for profile in ("compact", "rich", "investigate"):
            steps = _normalize(
                "Which portales are within 60 m of the point -3.7035, 40.4170?",
                "spatial.nearby",
                {"layer": "portales", "point": point, "radius_m": 60},
                profile,
            )
            self.assertEqual([s["name"] for s in steps], ["spatial.nearby"], profile)

    def test_what_is_near_a_point_does_not_add_a_context_pack(self):
        # "qué hay" dispara la regla de resumen general.
        steps = _normalize(
            "¿Qué hay a menos de 60 m del punto -3.7035, 40.4170?",
            "spatial.nearby",
            {"layer": "portales", "point": {"lon": -3.7035, "lat": 40.417}, "radius_m": 60},
            "rich",
        )
        self.assertEqual([s["name"] for s in steps], ["spatial.nearby"])

    def test_lookup_step_survives_a_nearby_goal(self):
        # "cerca" dispara la regla de proximidad, que en compact dejaba solo
        # nearby y rompía la referencia al paso que localiza el elemento.
        plan = {"steps": [
            {"id": "s1", "type": "tool", "name": "spatial.query_layer",
             "args": {"layer": "arquetas", "filters": {"codigo": "A-12"}, "limit": 1}},
            {"id": "s2", "type": "tool", "name": "spatial.nearby", "depends_on": ["s1"],
             "args": {"layer": "portales", "radius_m": 50,
                      "point": {"lon": "$step:s1.data.items.0.lon", "lat": "$step:s1.data.items.0.lat"}}},
            {"type": "final"},
        ]}
        payload = {"goal": "¿Qué portales hay cerca de la arqueta A-12?",
                   "map_context": {"bbox": BBOX, "zoom": 17}}
        for profile in ("compact", "rich"):
            result = normalize_plan(plan, payload, agent_profile=profile, gis_layers_catalog=CATALOG)
            tools = [s["name"] for s in result["steps"] if s.get("type") == "tool"]
            self.assertEqual(tools, ["spatial.query_layer", "spatial.nearby"], profile)

    def test_incomplete_step_of_another_tool_does_not_block_a_rule(self):
        # Un nearby sin punto no es un plan utilizable: la regla de intersección actúa.
        steps = _normalize(
            "¿Qué tramos intersectan con parcelas?",
            "spatial.nearby",
            {"layer": "tramos"},
        )
        self.assertEqual([s["name"] for s in steps], ["spatial.intersects"])


class PostprocessorIsASafetyNetTests(SimpleTestCase):
    """Las palabras clave del objetivo solo cuentan cuando el plan no trae nada ejecutable."""

    def _tools(self, goal, steps, profile="rich", **payload):
        plan = {"steps": [*steps, {"type": "final"}]}
        payload = {"goal": goal, "map_context": {"bbox": BBOX, "zoom": 17}, **payload}
        result = normalize_plan(plan, payload, agent_profile=profile, gis_layers_catalog=CATALOG)
        self.assertEqual(result["steps"][-1], {"type": "final"})
        return [s for s in result["steps"] if s.get("type") == "tool"]

    def test_a_usable_plan_is_never_extended_or_pruned(self):
        # Antes: "ruta" + "coste" añadía un network_trace de apoyo, y "contexto"
        # un context_pack; en compact, "intersectan" dejaba solo intersects.
        cases = [
            ("Calcula la ruta de menor coste entre los dos puntos y dame el contexto general", [
                {"id": "s1", "type": "tool", "name": "spatial.route_cost", "args": {
                    "layer": "tramos", "start_point": {"lon": -3.707, "lat": 40.415},
                    "end_point": {"lon": -3.70, "lat": 40.419}}},
            ]),
            ("¿Qué tramos intersectan con parcelas? Resume también la zona", [
                {"id": "s1", "type": "tool", "name": "spatial.intersects",
                 "args": {"source_layer": "tramos", "target_layer": "parcelas"}},
                {"id": "s2", "type": "tool", "name": "spatial.query_layer", "args": {"layer": "zonas"}},
            ]),
        ]
        for goal, steps in cases:
            for profile in ("compact", "rich", "investigate"):
                tools = self._tools(goal, steps, profile)
                self.assertEqual([s["name"] for s in tools], [s["name"] for s in steps], (goal, profile))

    def test_planner_decisions_on_a_network_step_are_kept(self):
        step = {"id": "s1", "type": "tool", "name": "spatial.network_trace", "required": False,
                "args": {"layer": "tramos", "start_point": {"lon": -3.707, "lat": 40.415},
                         "end_point": {"lon": -3.70, "lat": 40.419}}}
        (out,) = self._tools("Traza la conexión entre los dos puntos", [step])
        self.assertIs(out["required"], False)
        self.assertNotIn("can_replan", out)
        self.assertNotIn("verification_target", out)
        self.assertEqual(out["success_criteria"], {"path": "data.path_found", "equals": True})
        self.assertEqual(out["args"]["bbox"], BBOX)
        self.assertTrue(out["args"]["include_geom"])

    def test_network_step_without_points_is_completed_from_the_context(self):
        step = {"id": "s1", "type": "tool", "name": "spatial.route_cost", "args": {}}
        start = {"lon": -3.705, "lat": 40.416}
        (out,) = self._tools("ruta", [step], trace_context={"start_point": start})
        self.assertEqual(out["args"]["layer"], "tramos")
        self.assertEqual(out["args"]["start_point"], start)
        self.assertEqual(out["args"]["end_point"], {"lon": BBOX["east"], "lat": BBOX["north"]})
        self.assertEqual(out["args"]["metric"], "cost")

    def test_service_area_gets_an_origin_and_a_real_criteria_path(self):
        step = {"id": "s1", "type": "tool", "name": "spatial.network_service_area",
                "args": {"layer": "tramos"}, "success_criteria": {"path": "data.area", "gt": 0}}
        (out,) = self._tools("zona", [step])
        self.assertEqual(out["success_criteria"], {"path": "data.reachable", "equals": True})
        self.assertAlmostEqual(out["args"]["origin_point"]["lon"], (BBOX["west"] + BBOX["east"]) / 2)

    def test_empty_plan_gets_a_default_step_from_the_goal(self):
        expected = {
            "¿Qué tramos intersectan con parcelas?": "spatial.intersects",
            "Traza la conectividad de la red": "spatial.network_trace",
            "Ruta de menor coste por la red": "spatial.route_cost",
            "Área de servicio de la red desde aquí": "spatial.network_service_area",
            "¿Qué portales hay cerca?": "spatial.nearby",
            "Explora la capa de zonas": "spatial.query_layer",
            "Resume qué hay en esta zona": "spatial.context_pack",
        }
        for goal, tool in expected.items():
            for profile in ("compact", "rich"):
                tools = self._tools(goal, [], profile)
                self.assertEqual([s["name"] for s in tools], [tool], goal)
                self.assertTrue(tools[0]["required"])

    def test_a_goal_that_says_nothing_leaves_the_plan_empty(self):
        self.assertEqual(self._tools("Hola, ¿qué puedes hacer?", []), [])
        # Sin vista de mapa no hay de dónde sacar puntos.
        plan = {"steps": [{"type": "final"}]}
        result = normalize_plan(plan, {"goal": "¿Qué portales hay cerca?"}, gis_layers_catalog=CATALOG)
        self.assertEqual(result["steps"], [{"type": "final"}])

    def test_a_wrong_layer_name_is_not_replaced_by_a_guess(self):
        wrong = {"id": "s1", "type": "tool", "name": "spatial.query_layer", "args": {"layer": "farolas"}}
        good = {"id": "s2", "type": "tool", "name": "spatial.summary", "args": {}}
        tools = self._tools("Lista las farolas de la vista", [wrong, good])
        self.assertEqual([s["name"] for s in tools], ["spatial.summary"])
        # Sin nombre sí se completa: no hay nada que contradecir.
        (filled,) = self._tools("Lista los tramos", [{"id": "s1", "type": "tool", "name": "spatial.query_layer", "args": {}}])
        self.assertEqual(filled["args"]["layer"], "tramos")

    def test_steps_on_unknown_layers_and_repeats_are_dropped(self):
        steps = [
            {"id": "s1", "type": "tool", "name": "spatial.aggregate", "args": {"layer": "tramos", "group_by": ["tipo"]}},
            {"id": "s2", "type": "tool", "name": "spatial.aggregate", "args": {"layer": "tramos", "group_by": ["tipo"]}},
        ]
        self.assertEqual(len(self._tools("Tramos por tipo", steps)), 1)


class LeanPlanTests(SimpleTestCase):
    def test_step_without_criteria_gets_the_one_of_its_tool(self):
        from agents_llm.planner import TOOL_VERIFY_HINTS, apply_default_success_criteria

        plan = {"steps": [
            {"id": "s1", "type": "tool", "name": "spatial.query_layer", "args": {"layer": "tramos"}},
            {"id": "s2", "type": "tool", "name": "spatial.route_cost", "args": {},
             "success_criteria": {"path": "data.path_found", "equals": True}},
            {"id": "s3", "type": "tool", "name": "spatial.nearby", "args": {}},
            {"type": "final"},
        ]}
        steps = apply_default_success_criteria(plan)["steps"]
        self.assertEqual(steps[0]["success_criteria"], TOOL_VERIFY_HINTS["spatial.query_layer"])
        # El criterio que escribe el planner se respeta; una tool sin criterio habitual queda sin él.
        self.assertEqual(steps[1]["success_criteria"], {"path": "data.path_found", "equals": True})
        self.assertNotIn("success_criteria", steps[2])
        # No comparte el dict con la tabla de criterios.
        steps[0]["success_criteria"]["path"] = "x"
        self.assertEqual(TOOL_VERIFY_HINTS["spatial.query_layer"]["path"], "data.items")

    def test_plan_schema_offers_only_what_the_planner_decides(self):
        from agents_llm.schemas import plan_schema

        tool_step = plan_schema(["spatial.nearby"])["properties"]["steps"]["items"]["anyOf"][0]
        self.assertEqual(
            set(tool_step["properties"]),
            {"id", "type", "name", "args", "required", "can_replan", "hypothesis", "success_criteria"},
        )

    def test_examples_are_valid_lean_plans_over_registered_tools(self):
        from agents_llm.plan_validation import validate_plan
        from agents_tools.registry import REGISTRY
        from examples.canonical_plans import CANONICAL_PLANNER_EXAMPLES
        import copy

        registered = {tool.name for tool in REGISTRY.list()}
        allowed_keys = {"id", "type", "name", "args", "required", "can_replan", "hypothesis", "success_criteria"}
        for example in CANONICAL_PLANNER_EXAMPLES:
            with self.subTest(example=example["name"]):
                steps = example["output"]["steps"]
                self.assertEqual(steps[-1], {"type": "final"})
                for step in steps[:-1]:
                    self.assertIn(step["name"], registered)
                    self.assertLessEqual(set(step), allowed_keys)
                    schema = REGISTRY.get(step["name"]).input_schema
                    self.assertLessEqual(set(step["args"]), set(schema["properties"]), step["name"])
                    self.assertLessEqual(set(schema.get("required") or []), set(step["args"]), step["name"])
                validate_plan(copy.deepcopy(example["output"]))


class _TemperatureRejected(Exception):
    status_code = 400
    param = "temperature"


class ClientTemperatureFallbackTests(SimpleTestCase):
    def setUp(self):
        llm_client._no_temperature_models.discard("modelo-razonador")
        self.addCleanup(llm_client._no_temperature_models.discard, "modelo-razonador")

    def _fake_client(self, side_effect):
        fake = MagicMock()
        fake.chat.completions.create.side_effect = side_effect
        return fake

    def test_retries_without_temperature_and_remembers_the_model(self):
        ok = SimpleNamespace(usage=None, choices=[])
        fake = self._fake_client([_TemperatureRejected("temperature not supported"), ok, ok])

        self.assertIs(llm_client._chat(client=fake, model="modelo-razonador", temperature=0.1, messages=[]), ok)
        first, second = fake.chat.completions.create.call_args_list
        self.assertIn("temperature", first.kwargs)
        self.assertNotIn("temperature", second.kwargs)

        # La siguiente llamada ya no la envía: no hay un 400 por petición.
        llm_client._chat(client=fake, model="modelo-razonador", temperature=0.1, messages=[])
        self.assertNotIn("temperature", fake.chat.completions.create.call_args_list[2].kwargs)
        self.assertEqual(fake.chat.completions.create.call_count, 3)

    def test_other_errors_are_not_swallowed(self):
        class Boom(Exception):
            status_code = 400
            param = "messages"

        fake = self._fake_client([Boom("bad messages")])
        with self.assertRaises(Boom):
            llm_client._chat(client=fake, model="modelo-razonador", temperature=0.1, messages=[])
        self.assertEqual(fake.chat.completions.create.call_count, 1)


class _SchemaRejected(Exception):
    status_code = 400
    param = "response_format"


class StructuredOutputsTests(SimpleTestCase):
    def setUp(self):
        llm_client._no_json_schema_models.discard("modelo-antiguo")
        self.addCleanup(llm_client._no_json_schema_models.discard, "modelo-antiguo")

    def _response(self, content='{"final_text": "hola"}'):
        message = SimpleNamespace(content=content)
        return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=message)])

    def _call(self, fake, **extra):
        from unittest.mock import patch

        with patch.object(llm_client, "get_openai_client", return_value=fake):
            return llm_client.chat_completion_json(
                system_prompt="s", user_prompt="u", model="modelo-antiguo", **extra
            )

    def test_schema_is_sent_as_json_schema_response_format(self):
        from agents_llm.schemas import SYNTHESIS_SCHEMA

        fake = MagicMock()
        fake.chat.completions.create.return_value = self._response()
        result = self._call(fake, json_schema=SYNTHESIS_SCHEMA, schema_name="synthesis", strict=True)

        self.assertEqual(result, {"final_text": "hola"})
        fmt = fake.chat.completions.create.call_args.kwargs["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertEqual(fmt["json_schema"], {"name": "synthesis", "schema": SYNTHESIS_SCHEMA, "strict": True})

    def test_without_schema_it_stays_in_json_object_mode(self):
        fake = MagicMock()
        fake.chat.completions.create.return_value = self._response()
        self._call(fake)
        self.assertEqual(fake.chat.completions.create.call_args.kwargs["response_format"], {"type": "json_object"})

    def test_model_without_structured_outputs_falls_back_and_is_remembered(self):
        from agents_llm.schemas import SYNTHESIS_SCHEMA

        fake = MagicMock()
        fake.chat.completions.create.side_effect = [
            _SchemaRejected("response_format json_schema is not supported"),
            self._response(),
            self._response(),
        ]
        self.assertEqual(self._call(fake, json_schema=SYNTHESIS_SCHEMA), {"final_text": "hola"})
        self._call(fake, json_schema=SYNTHESIS_SCHEMA)

        formats = [c.kwargs["response_format"]["type"] for c in fake.chat.completions.create.call_args_list]
        self.assertEqual(formats, ["json_schema", "json_object", "json_object"])

    def test_plan_schema_limits_tool_names_to_the_allowlist(self):
        from agents_llm.schemas import plan_schema

        schema = plan_schema(["spatial.nearby", "spatial.query_layer", "spatial.nearby"])
        tool_step = schema["properties"]["steps"]["items"]["anyOf"][0]
        self.assertEqual(tool_step["properties"]["name"]["enum"], ["spatial.nearby", "spatial.query_layer"])
        # Sin allowlist no se restringe (un enum vacío no admitiría ninguna tool).
        self.assertNotIn("enum", plan_schema([])["properties"]["steps"]["items"]["anyOf"][0]["properties"]["name"])
