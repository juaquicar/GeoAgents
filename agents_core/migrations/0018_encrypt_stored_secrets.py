from django.db import migrations

import agents_core.secrets
from agents_core.secrets import decrypt, encrypt


def _rewrite(apps, schema_editor, transform):
    Agent = apps.get_model("agents_core", "Agent")
    for agent in Agent.objects.exclude(gis_db_connections=[]):
        conns = agent.gis_db_connections
        if not isinstance(conns, list):
            continue
        changed = False
        for conn in conns:
            if isinstance(conn, dict) and conn.get("password"):
                new = transform(conn["password"])
                changed = changed or new != conn["password"]
                conn["password"] = new
        if changed:
            Agent.objects.filter(pk=agent.pk).update(gis_db_connections=conns)

    # El campo cifra al guardar; la clave del LLM en claro se lee con SQL directo.
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT id, api_key FROM agents_core_llmsettings WHERE api_key <> ''")
        for pk, value in cur.fetchall():
            cur.execute("UPDATE agents_core_llmsettings SET api_key = %s WHERE id = %s", [transform(value), pk])


def encrypt_all(apps, schema_editor):
    _rewrite(apps, schema_editor, encrypt)


def decrypt_all(apps, schema_editor):
    _rewrite(apps, schema_editor, decrypt)


class Migration(migrations.Migration):
    dependencies = [("agents_core", "0017_llmsettings")]

    operations = [
        migrations.AlterField(
            model_name="llmsettings",
            name="api_key",
            field=agents_core.secrets.EncryptedTextField(blank=True, default=""),
        ),
        migrations.RunPython(encrypt_all, decrypt_all),
    ]
