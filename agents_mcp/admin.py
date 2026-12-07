from django.contrib import admin

from .models import OAuthClient, OAuthToken


@admin.register(OAuthClient)
class OAuthClientAdmin(admin.ModelAdmin):
    list_display = ("client_name", "client_id", "token_endpoint_auth_method", "created_at", "last_used_at")
    readonly_fields = ("client_id", "client_secret_hash", "created_at", "last_used_at")
    search_fields = ("client_name", "client_id")


@admin.register(OAuthToken)
class OAuthTokenAdmin(admin.ModelAdmin):
    """Para ver quién está conectado y cortar un acceso (acción «revocar»)."""

    list_display = ("user", "client", "created_at", "last_used_at", "access_expires_at", "revoked_at")
    list_filter = ("revoked_at",)
    readonly_fields = [f.name for f in OAuthToken._meta.fields]
    actions = ["revoke"]

    @admin.action(description="Revoke the selected tokens")
    def revoke(self, request, queryset):
        for token in queryset:
            token.revoke()
