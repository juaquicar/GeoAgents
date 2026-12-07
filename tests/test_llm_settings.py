"""
Configuración del LLM desde el visor: lo guardado en base de datos manda sobre
el entorno, la clave no sale por la API y la prueba usa la configuración del
formulario sin tocar la guardada.

Ejecutar:
    python manage.py test tests.test_llm_settings
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APITestCase

from agents_core.models import LLMSettings
from agents_llm import client as llm_client

ENV = dict(
    AGENTS_LLM_PROVIDER="openai", OPENAI_API_KEY="sk-env", ANTHROPIC_API_KEY="",
    OPENCODE_API_KEY="", AGENTS_LLM_API_KEY="", AGENTS_LLM_BASE_URL="",
    AGENTS_DEFAULT_LLM_MODEL="gpt-env", AGENTS_LLM_EFFORT="",
)


def _reset_client(test):
    for attr in ("_client", "_client_cfg"):
        setattr(llm_client, attr, None)
        test.addCleanup(setattr, llm_client, attr, None)


@override_settings(**ENV)
class LLMSettingsAPITests(APITestCase):
    def setUp(self):
        _reset_client(self)
        User = get_user_model()
        self.staff = User.objects.create_user("boss", password="x", is_staff=True)
        self.user = User.objects.create_user("plain", password="x")
        self.client.force_authenticate(self.staff)

    def test_without_a_stored_row_the_environment_applies(self):
        data = self.client.get("/api/llm/settings/").json()
        self.assertEqual(data["source"], "environment")
        self.assertEqual((data["provider"], data["model"]), ("openai", "gpt-env"))
        self.assertTrue(data["configured"])
        self.assertFalse(data["has_api_key"])
        self.assertTrue(data["can_manage"])
        self.assertEqual({p["id"] for p in data["providers"]},
                         {"openai", "anthropic", "opencode-go", "openai-compatible"})
        self.assertNotIn("api_key", data)

    def test_saved_settings_take_over_and_never_return_the_key(self):
        response = self.client.put("/api/llm/settings/", {
            "provider": "anthropic", "api_key": "sk-ant-secret", "model": "claude-opus-5-5", "effort": "high",
        }, format="json")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["source"], "database")
        self.assertTrue(data["has_api_key"])
        self.assertNotIn("sk-ant-secret", response.content.decode())

        self.assertEqual(llm_client.llm_provider(), "anthropic")
        self.assertEqual(llm_client.default_model(), "claude-opus-5-5")
        self.assertEqual(llm_client.llm_effort(), "high")
        self.assertEqual(llm_client._api_key(), "sk-ant-secret")
        self.assertEqual(LLMSettings.objects.get().updated_by, self.staff)

    def test_empty_key_keeps_the_stored_one_only_for_the_same_target(self):
        put = lambda body: self.client.put("/api/llm/settings/", body, format="json")
        put({"provider": "openai-compatible", "api_key": "k1", "base_url": "http://a/v1", "model": "m"})
        put({"provider": "openai-compatible", "api_key": "", "base_url": "http://a/v1", "model": "m2"})
        self.assertEqual(LLMSettings.objects.get().api_key, "k1")
        self.assertEqual(LLMSettings.objects.count(), 1)

        # Otra URL: la clave guardada no viaja a otro servidor.
        put({"provider": "openai-compatible", "api_key": "", "base_url": "http://b/v1", "model": "m2"})
        self.assertEqual(LLMSettings.objects.get().api_key, "")

    def test_stored_provider_without_key_uses_its_environment_key(self):
        self.client.put("/api/llm/settings/", {"provider": "openai", "model": "gpt-db"}, format="json")
        self.assertEqual(llm_client._api_key(), "sk-env")
        self.assertEqual(llm_client.default_model(), "gpt-db")
        # El modelo del entorno era de otro ajuste: con modelo vacío vale el del proveedor.
        self.client.put("/api/llm/settings/", {"provider": "openai", "model": ""}, format="json")
        self.assertEqual(llm_client.default_model(), "gpt-4o-mini")

    def test_delete_goes_back_to_the_environment(self):
        self.client.put("/api/llm/settings/", {"provider": "anthropic", "api_key": "k"}, format="json")
        data = self.client.delete("/api/llm/settings/").json()
        self.assertEqual((data["source"], data["provider"]), ("environment", "openai"))
        self.assertFalse(LLMSettings.objects.exists())

    def test_invalid_input_is_rejected(self):
        for body in (
            {"provider": "nope"},
            {"provider": "openai", "effort": "extreme"},
            {"provider": "openai-compatible", "api_key": "k"},
            {"provider": "openai-compatible", "api_key": "k", "base_url": "ftp://x"},
        ):
            response = self.client.put("/api/llm/settings/", body, format="json")
            self.assertEqual(response.status_code, 400, body)
        self.assertFalse(LLMSettings.objects.exists())

    def test_only_staff_can_change_list_or_test(self):
        self.client.force_authenticate(self.user)
        data = self.client.get("/api/llm/settings/").json()
        self.assertFalse(data["can_manage"])
        self.assertEqual(self.client.put("/api/llm/settings/", {"provider": "openai"}, format="json").status_code, 403)
        self.assertEqual(self.client.delete("/api/llm/settings/").status_code, 403)
        self.assertEqual(self.client.post("/api/llm/models/", {"provider": "openai"}, format="json").status_code, 403)
        self.assertEqual(self.client.post("/api/llm/test/", {"provider": "openai"}, format="json").status_code, 403)
        self.client.force_authenticate(None)
        self.assertIn(self.client.get("/api/llm/settings/").status_code, (401, 403))

    def test_models_are_listed_with_the_form_credentials(self):
        seen = {}

        class FakeClient:
            def __init__(self, **kwargs):
                seen.update(kwargs)
                self.models = SimpleNamespace(list=lambda: [
                    SimpleNamespace(id="gpt-b"), SimpleNamespace(id="gpt-a"),
                    SimpleNamespace(id="text-embedding-3-small"), SimpleNamespace(id="whisper-1"),
                ])

            def with_options(self, **kwargs):
                return self

        with patch.object(llm_client, "OpenAI", FakeClient):
            data = self.client.post("/api/llm/models/", {"provider": "openai", "api_key": "sk-form"}, format="json").json()
        self.assertEqual(data, {"ok": True, "models": ["gpt-a", "gpt-b"]})
        self.assertEqual(seen["api_key"], "sk-form")
        # Probar no guarda nada ni cambia el cliente compartido.
        self.assertFalse(LLMSettings.objects.exists())
        self.assertIsNone(llm_client._client)

    def test_models_error_is_reported_not_raised(self):
        class Broken:
            def __init__(self, **kwargs):
                raise RuntimeError("401 invalid api key")

        with patch.object(llm_client, "OpenAI", Broken):
            data = self.client.post("/api/llm/models/", {"provider": "openai", "api_key": "bad"}, format="json").json()
        self.assertFalse(data["ok"])
        self.assertIn("invalid api key", data["error"])

    def test_connection_test_calls_the_model_of_the_form(self):
        calls = []

        def create(**kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true, "model": "x"}'))],
                usage=SimpleNamespace(prompt_tokens=30, completion_tokens=8, prompt_tokens_details=None),
            )

        class FakeClient:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

            def with_options(self, **kwargs):
                return self

        with patch.object(llm_client, "OpenAI", FakeClient):
            data = self.client.post("/api/llm/test/", {
                "provider": "openai-compatible", "api_key": "k", "base_url": "http://localhost:11434/v1",
                "model": "llama-test",
            }, format="json").json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["model"], "llama-test")
        self.assertEqual((data["prompt_tokens"], data["completion_tokens"]), (30, 8))
        self.assertEqual(calls[0]["model"], "llama-test")
        self.assertEqual(calls[0]["response_format"]["type"], "json_schema")
        # Fuera de la prueba sigue mandando el entorno.
        self.assertEqual(llm_client.default_model(), "gpt-env")

    def test_connection_test_reports_the_provider_error(self):
        class FakeClient:
            def __init__(self, **kwargs):
                def create(**kw):
                    raise RuntimeError("model 'nope' not found")
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

            def with_options(self, **kwargs):
                return self

        with patch.object(llm_client, "OpenAI", FakeClient):
            data = self.client.post("/api/llm/test/", {"provider": "openai", "model": "nope"}, format="json").json()
        self.assertFalse(data["ok"])
        self.assertIn("not found", data["error"])

    def test_config_override_changes_only_the_block(self):
        with llm_client.use_llm_config(model="other"):
            self.assertEqual(llm_client.default_model(), "other")
            self.assertEqual(llm_client.llm_provider(), "openai")
        self.assertEqual(llm_client.default_model(), "gpt-env")

    @override_settings(AGENTS_LLM_SETTINGS_FROM_DB=False)
    def test_database_settings_can_be_switched_off(self):
        LLMSettings(provider="anthropic", api_key="k").save()
        self.assertEqual(llm_client.llm_provider(), "openai")


@override_settings(**ENV)
class AgentModelAndEvalsTests(APITestCase):
    def setUp(self):
        _reset_client(self)
        self.staff = get_user_model().objects.create_user("boss2", password="x", is_staff=True)
        self.client.force_authenticate(self.staff)

    def test_an_agent_runs_with_its_own_model(self):
        from agents_core import runner
        from agents_core.models import Agent, Run

        seen = []
        with patch.object(runner, "_execute_run", lambda run: seen.append(llm_client.default_model()) or run):
            for model in ("", "gpt-agent"):
                agent = Agent.objects.create(name=f"m-{model}", llm_model=model)
                runner.execute_run(Run(agent=agent, input_json={}))
        self.assertEqual(seen, ["gpt-env", "gpt-agent"])
        self.assertEqual(llm_client.default_model(), "gpt-env")

        response = self.client.post("/api/agents/", {"name": "api", "llm_model": "gpt-x"}, format="json")
        self.assertEqual(response.json()["llm_model"], "gpt-x")

    def test_evals_run_the_suite_with_the_form_model_in_parallel(self):
        from agents_llm import evals

        suite = {"cases": [{"id": f"c{i}", "goal": f"goal {i}"} for i in range(5)]}
        models = []

        def fake_case(case, agent):
            models.append(llm_client.default_model())
            ok = case["id"] != "c3"
            return {"id": case["id"], "goal": case["goal"], "passed": ok,
                    "failures": [] if ok else ["wrong tool"], "error": "", "tools": ["spatial.summary"],
                    "plan": [], "raw_plan": [], "latency_ms": 10,
                    "usage": {"prompt_tokens": 100, "completion_tokens": 5, "cached_tokens": 0}}

        with patch.object(evals, "load_suite", lambda path: suite), patch.object(evals, "run_case", fake_case), \
                patch.object(llm_client, "get_llm_client", lambda: None):
            data = self.client.post("/api/llm/evals/", {"provider": "openai", "model": "gpt-form"}, format="json").json()
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["model"], "gpt-form")
        self.assertEqual(models, ["gpt-form"] * 5)             # el contexto viaja a los hilos
        self.assertEqual([r["id"] for r in data["results"]], ["c0", "c1", "c2", "c3", "c4"])
        self.assertEqual((data["summary"]["passed"], data["summary"]["failed"]), (4, 1))
        self.assertEqual(data["results"][3]["failures"], ["wrong tool"])
        self.assertNotIn("plan", data["results"][0])

        self.client.force_authenticate(get_user_model().objects.create_user("plain2", password="x"))
        self.assertEqual(self.client.post("/api/llm/evals/", {"provider": "openai"}, format="json").status_code, 403)
