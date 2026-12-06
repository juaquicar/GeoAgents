"""
Tests de los proveedores de LLM y del idioma de las respuestas.

Ejecutar:
    python manage.py test tests.test_llm_providers
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from agents_llm import client as llm_client
from agents_llm.schemas import SYNTHESIS_SCHEMA
from agents_llm.synthesizer import answer_language, build_synthesizer_user_prompt


def _reset_client(test):
    llm_client._client = None
    llm_client._client_cfg = None
    test.addCleanup(setattr, llm_client, "_client", None)
    test.addCleanup(setattr, llm_client, "_client_cfg", None)


class ProviderConfigTests(SimpleTestCase):
    def setUp(self):
        _reset_client(self)

    @override_settings(AGENTS_LLM_PROVIDER="openai", OPENAI_API_KEY="sk-o", AGENTS_DEFAULT_LLM_MODEL="")
    def test_openai_is_the_default(self):
        client = llm_client.get_llm_client()
        self.assertEqual(type(client).__name__, "OpenAI")
        self.assertEqual(client.api_key, "sk-o")
        self.assertEqual(llm_client.default_model(), "gpt-4o-mini")

    @override_settings(
        AGENTS_LLM_PROVIDER="opencode-go", OPENCODE_API_KEY="go-key",
        AGENTS_LLM_API_KEY="", AGENTS_LLM_BASE_URL="", AGENTS_DEFAULT_LLM_MODEL="",
    )
    def test_opencode_go_uses_its_endpoint_key_and_headers(self):
        client = llm_client.get_llm_client()
        self.assertEqual(type(client).__name__, "OpenAI")
        self.assertEqual(str(client.base_url).rstrip("/"), "https://opencode.ai/inference/go/openai/v1")
        self.assertEqual(client.api_key, "go-key")
        headers = client.default_headers
        self.assertTrue(headers["User-Agent"].startswith("geoagents/"))
        self.assertTrue(headers["x-opencode-session"])
        self.assertEqual(llm_client.default_model(), "glm-5.4")

    @override_settings(
        AGENTS_LLM_PROVIDER="openai-compatible", AGENTS_LLM_API_KEY="k",
        AGENTS_LLM_BASE_URL="http://localhost:11434/v1", AGENTS_DEFAULT_LLM_MODEL="llama",
    )
    def test_openai_compatible_needs_base_url_and_model(self):
        client = llm_client.get_llm_client()
        self.assertEqual(str(client.base_url).rstrip("/"), "http://localhost:11434/v1")
        self.assertEqual(llm_client.default_model(), "llama")
        with override_settings(AGENTS_LLM_BASE_URL=""):
            with self.assertRaisesMessage(RuntimeError, "AGENTS_LLM_BASE_URL"):
                llm_client.get_llm_client()
        with override_settings(AGENTS_DEFAULT_LLM_MODEL=""):
            with self.assertRaisesMessage(RuntimeError, "AGENTS_DEFAULT_LLM_MODEL"):
                llm_client.default_model()

    @override_settings(AGENTS_LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant", AGENTS_LLM_API_KEY="",
                       AGENTS_LLM_BASE_URL="", AGENTS_DEFAULT_LLM_MODEL="")
    def test_anthropic_uses_its_own_sdk(self):
        client = llm_client.get_llm_client()
        self.assertEqual(type(client).__name__, "Anthropic")
        self.assertEqual(client.api_key, "sk-ant")
        self.assertEqual(llm_client.default_model(), "claude-opus-5-5")

    @override_settings(AGENTS_LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY="", AGENTS_LLM_API_KEY="")
    def test_missing_key_names_the_setting(self):
        with self.assertRaisesMessage(RuntimeError, "ANTHROPIC_API_KEY"):
            llm_client.get_llm_client()

    @override_settings(AGENTS_LLM_PROVIDER="nope")
    def test_unknown_provider(self):
        with self.assertRaisesMessage(RuntimeError, "Unknown AGENTS_LLM_PROVIDER"):
            llm_client.llm_provider()


def _claude_response(text, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(
            input_tokens=20, output_tokens=7,
            cache_read_input_tokens=900, cache_creation_input_tokens=80,
        ),
    )


@override_settings(AGENTS_LLM_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant",
                   AGENTS_DEFAULT_LLM_MODEL="claude-opus-5-5", AGENTS_LLM_EFFORT="")
class AnthropicCallTests(SimpleTestCase):
    def _call(self, response, **kwargs):
        calls = []

        def create(**kw):
            calls.append(kw)
            return response

        fake = SimpleNamespace(messages=SimpleNamespace(create=create))
        with patch.object(llm_client, "get_openai_client", return_value=fake):
            with llm_client.collect_llm_usage() as usage:
                out = llm_client.chat_completion_json(system_prompt="rules", user_prompt="{}", **kwargs)
        return out, calls[0], usage

    def test_strict_schema_goes_through_output_config(self):
        out, sent, usage = self._call(
            _claude_response('{"final_text": "ok"}'), json_schema=SYNTHESIS_SCHEMA, strict=True
        )
        self.assertEqual(out, {"final_text": "ok"})
        self.assertEqual(sent["output_config"]["format"]["schema"], SYNTHESIS_SCHEMA)
        self.assertNotIn("temperature", sent)
        self.assertEqual(sent["system"][0]["text"], "rules")
        self.assertEqual(sent["system"][0]["cache_control"], {"type": "ephemeral"})
        # prompt_tokens incluye lo leído y lo escrito en caché, como en OpenAI.
        self.assertEqual(usage[0]["prompt_tokens"], 1000)
        self.assertEqual(usage[0]["cached_tokens"], 900)
        self.assertEqual(usage[0]["completion_tokens"], 7)

    def test_open_schema_is_requested_by_instruction_and_parsed_leniently(self):
        out, sent, _ = self._call(
            _claude_response('```json\n{"steps": [{"type": "final"}]}\n```'),
            json_schema={"type": "object"}, strict=False,
        )
        self.assertEqual(out, {"steps": [{"type": "final"}]})
        self.assertNotIn("output_config", sent)
        self.assertIn("Return only the JSON object", sent["system"][0]["text"])

    @override_settings(AGENTS_LLM_EFFORT="low")
    def test_effort_setting(self):
        _, sent, _ = self._call(_claude_response("{}"))
        self.assertEqual(sent["output_config"], {"effort": "low"})

    def test_refusal_is_an_error(self):
        with self.assertRaisesMessage(RuntimeError, "declined"):
            self._call(_claude_response("", stop_reason="refusal"))


class AnswerLanguageTests(SimpleTestCase):
    def _payload(self, **kwargs):
        return json.loads(build_synthesizer_user_prompt(
            goal="g", agent_name="a", agent_profile="compact", plan={"steps": []},
            step_outputs=[], **kwargs,
        ))

    @override_settings(AGENTS_RESPONSE_LANGUAGE="auto")
    def test_auto_follows_the_goal(self):
        self.assertEqual(answer_language(), "auto")
        self.assertEqual(self._payload()["answer_language"], "auto")

    @override_settings(AGENTS_RESPONSE_LANGUAGE="es")
    def test_setting_and_per_run_override(self):
        self.assertEqual(self._payload()["answer_language"], "Spanish")
        self.assertEqual(self._payload(language="en-GB")["answer_language"], "English")
        self.assertEqual(self._payload(language="Klingon")["answer_language"], "Klingon")
