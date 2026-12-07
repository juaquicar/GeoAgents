"""
Cifrado de los secretos que se guardan en la base de datos: la clave del LLM
y las contraseñas de las conexiones GIS de los agentes.

Un valor cifrado es `enc:v1:<token Fernet>`. La clave sale de
`AGENTS_SECRETS_KEY` o, si no está, de `SECRET_KEY`. Cambiar esa clave deja
ilegibles los secretos guardados: hay que volver a escribirlos.

Un valor sin el prefijo se toma como texto en claro (filas anteriores al
cifrado, conexiones definidas en código), así que `decrypt` vale para ambos.
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    secret = getattr(settings, "AGENTS_SECRETS_KEY", "") or settings.SECRET_KEY
    digest = hashlib.sha256(b"geoagents.secrets:" + secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def is_encrypted(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt(value: str) -> str:
    """Cifra un texto. Vacío y ya cifrado se devuelven tal cual."""
    if not value or is_encrypted(value):
        return value or ""
    return PREFIX + _fernet().encrypt(str(value).encode("utf-8")).decode("ascii")


def decrypt(value: str) -> str:
    """
    Texto en claro de un valor guardado. Si no se puede descifrar (cambió la
    clave), devuelve "" y lo deja en el log: quien lo usa verá que falta el
    secreto, no un token cifrado enviado como contraseña.
    """
    if not is_encrypted(value):
        return value or ""
    try:
        return _fernet().decrypt(value[len(PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.warning(
            "Stored secret cannot be decrypted: AGENTS_SECRETS_KEY / DJANGO_SECRET_KEY "
            "changed since it was saved. Enter it again."
        )
        return ""


class EncryptedTextField(models.TextField):
    """TextField que se guarda cifrado y se lee en claro."""

    def from_db_value(self, value, expression, connection):
        return decrypt(value) if value else value

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return encrypt(value) if value else value


def encrypt_connections(connections) -> list:
    """Copia de `gis_db_connections` con las contraseñas cifradas."""
    out = []
    for conn in connections or []:
        if isinstance(conn, dict) and conn.get("password"):
            conn = {**conn, "password": encrypt(conn["password"])}
        out.append(conn)
    return out
