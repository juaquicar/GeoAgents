"""
Los secretos guardados (clave del LLM, contraseñas GIS) van cifrados en la
base de datos y se usan en claro.

Ejecutar:
    python manage.py test tests.test_secrets
"""
from django.db import connection
from django.test import TestCase, override_settings

from agents_core.models import Agent, LLMSettings
from agents_core.secrets import PREFIX, decrypt, encrypt
from agents_gis.service import _make_agent_db_cfg


def _raw(sql):
    with connection.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


class SecretsTests(TestCase):
    def test_round_trip_and_plain_text_passthrough(self):
        token = encrypt("pässword ñ")
        self.assertTrue(token.startswith(PREFIX))
        self.assertNotIn("pässword", token)
        self.assertEqual(decrypt(token), "pässword ñ")
        self.assertEqual(encrypt(token), token)          # no se cifra dos veces
        self.assertEqual(decrypt("legacy-plain"), "legacy-plain")
        self.assertEqual((encrypt(""), decrypt("")), ("", ""))

    def test_a_changed_key_gives_an_empty_secret_not_the_token(self):
        token = encrypt("secret")
        with override_settings(AGENTS_SECRETS_KEY="another-key"):
            with self.assertLogs("agents_core.secrets", level="WARNING"):
                self.assertEqual(decrypt(token), "")

    def test_llm_key_is_stored_encrypted_and_read_in_clear(self):
        LLMSettings(provider="openai", api_key="sk-live-123").save()
        stored = _raw("SELECT api_key FROM agents_core_llmsettings")
        self.assertTrue(stored.startswith(PREFIX))
        self.assertNotIn("sk-live-123", stored)
        self.assertEqual(LLMSettings.objects.get().api_key, "sk-live-123")

    def test_gis_password_is_stored_encrypted_and_used_in_clear(self):
        conn = {"alias": "main", "host": "h", "port": 5432, "db_name": "d", "user": "u", "password": "pg-pass"}
        agent = Agent.objects.create(name="enc", gis_db_connections=[conn])
        stored = _raw("SELECT gis_db_connections::text FROM agents_core_agent WHERE name = 'enc'")
        self.assertNotIn("pg-pass", stored)
        agent.refresh_from_db()
        saved = agent.gis_db_connections[0]
        self.assertTrue(saved["password"].startswith(PREFIX))
        self.assertEqual(_make_agent_db_cfg(saved)["PASSWORD"], "pg-pass")

        # Guardar otra vez no vuelve a cifrar.
        agent.save()
        agent.refresh_from_db()
        self.assertEqual(agent.gis_db_connections[0]["password"], saved["password"])
