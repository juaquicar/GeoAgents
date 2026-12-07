"""
Datos del Authorization Server OAuth 2.1 del servidor MCP.

Secretos, códigos y tokens se guardan solo como hash SHA-256: el valor en
claro se entrega una vez al cliente y no se puede recuperar de la base de
datos.
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

OAUTH_SCOPE = "geoagents"
ACCESS_TOKEN_PREFIX = "gat_"
REFRESH_TOKEN_PREFIX = "grt_"


def hash_secret(raw: str) -> str:
    return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()


class OAuthClient(models.Model):
    """Cliente MCP dado de alta por Dynamic Client Registration (RFC 7591)."""

    AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")

    client_id = models.CharField(max_length=80, unique=True)
    client_secret_hash = models.CharField(max_length=64, blank=True, default="")
    client_name = models.CharField(max_length=200, blank=True, default="")
    redirect_uris = models.JSONField(default=list)
    token_endpoint_auth_method = models.CharField(max_length=32, default="none")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "OAuth client"

    def __str__(self):
        return self.client_name or self.client_id

    @staticmethod
    def new_client_id() -> str:
        return "gac_" + secrets.token_urlsafe(18)

    def allows_redirect(self, uri: str) -> bool:
        return bool(uri) and uri in (self.redirect_uris or [])

    def verify_secret(self, raw: str | None) -> bool:
        if self.token_endpoint_auth_method == "none":
            return True
        return bool(raw) and secrets.compare_digest(hash_secret(raw), self.client_secret_hash)


class OAuthCode(models.Model):
    """Código de autorización: un solo uso, vida corta, ligado a cliente, redirect y PKCE."""

    code_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="codes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    redirect_uri = models.CharField(max_length=500)
    code_challenge = models.CharField(max_length=128)
    scope = models.CharField(max_length=100, default=OAUTH_SCOPE)
    resource = models.CharField(max_length=500, blank=True, default="")
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def issue(cls, **fields):
        raw = secrets.token_urlsafe(32)
        ttl = int(getattr(settings, "AGENTS_MCP_CODE_TTL_S", 120))
        code = cls.objects.create(
            code_hash=hash_secret(raw), expires_at=timezone.now() + timedelta(seconds=ttl), **fields
        )
        return code, raw

    def is_valid(self) -> bool:
        return self.consumed_at is None and self.expires_at > timezone.now()


class OAuthToken(models.Model):
    """Par access + refresh de un usuario para un cliente."""

    access_token_hash = models.CharField(max_length=64, unique=True)
    refresh_token_hash = models.CharField(max_length=64, unique=True)
    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE, related_name="tokens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mcp_tokens")
    scope = models.CharField(max_length=100, default=OAUTH_SCOPE)
    resource = models.CharField(max_length=500, blank=True, default="")
    access_expires_at = models.DateTimeField()
    refresh_expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "OAuth token"

    def __str__(self):
        return f"{self.user} · {self.client}"

    @staticmethod
    def access_ttl_seconds() -> int:
        return int(getattr(settings, "AGENTS_MCP_ACCESS_TOKEN_TTL_S", 3600))

    @classmethod
    def issue(cls, *, client, user, scope, resource):
        raw_access = ACCESS_TOKEN_PREFIX + secrets.token_urlsafe(32)
        raw_refresh = REFRESH_TOKEN_PREFIX + secrets.token_urlsafe(32)
        now = timezone.now()
        refresh_ttl = int(getattr(settings, "AGENTS_MCP_REFRESH_TOKEN_TTL_S", 30 * 24 * 3600))
        token = cls.objects.create(
            access_token_hash=hash_secret(raw_access),
            refresh_token_hash=hash_secret(raw_refresh),
            client=client, user=user, scope=scope, resource=resource,
            access_expires_at=now + timedelta(seconds=cls.access_ttl_seconds()),
            refresh_expires_at=now + timedelta(seconds=refresh_ttl),
        )
        return token, raw_access, raw_refresh

    def access_valid(self) -> bool:
        return self.revoked_at is None and self.access_expires_at > timezone.now()

    def refresh_valid(self) -> bool:
        return self.revoked_at is None and self.refresh_expires_at > timezone.now()

    def revoke(self) -> None:
        if self.revoked_at is None:
            self.revoked_at = timezone.now()
            self.save(update_fields=["revoked_at"])
