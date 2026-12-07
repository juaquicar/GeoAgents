"""
Configuración del LLM desde el visor: proveedor, clave, modelo y una prueba
real antes de guardar. Leer el estado puede hacerlo cualquier usuario; cambiar
la configuración, listar modelos o lanzar la prueba, solo el personal (staff),
porque usan la clave del servidor y hacen que este llame a la URL indicada.
"""
import time

from django.conf import settings

from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from agents_core.models import LLMSettings

from . import client as llm_client

_EFFORTS = {"", "low", "medium", "high", "xhigh", "max"}
_ERROR_MAX_CHARS = 600


def _is_staff(user) -> bool:
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


def _error_text(exc: Exception) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text[:_ERROR_MAX_CHARS]


def _clean(value) -> str:
    return str(value or "").strip()


def candidate_config(data) -> llm_client.LLMConfig:
    """
    Configuración que describe el formulario. Sin clave se usa la guardada, si
    sigue apuntando al mismo proveedor y URL (una clave guardada no se manda a
    otro destino), o la del entorno.
    """
    provider = llm_client._check_provider(_clean(data.get("provider")))
    base_url = _clean(data.get("base_url"))
    effort = _clean(data.get("effort")).lower()
    if effort not in _EFFORTS:
        raise ValueError(f"Unknown effort '{effort}'")
    if base_url and not base_url.lower().startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")

    api_key = _clean(data.get("api_key"))
    if not api_key:
        stored = llm_client.stored_llm_settings()
        if (
            stored is not None
            and stored.api_key
            and stored.provider == provider
            and (stored.base_url or "") == base_url
        ):
            api_key = stored.api_key
    return llm_client.LLMConfig(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        model=_clean(data.get("model")),
        effort=effort,
    )


def settings_payload(user) -> dict:
    cfg = llm_client.llm_config()
    spec = llm_client._PROVIDERS[cfg.provider]
    return {
        "provider": cfg.provider,
        "model": cfg.model,
        "effective_model": cfg.model or spec["default_model"],
        "base_url": cfg.base_url,
        "effort": cfg.effort,
        # Clave propia guardada / alguna clave utilizable (guardada o del entorno).
        "has_api_key": bool(cfg.api_key),
        "configured": bool(cfg.api_key or llm_client.env_api_key(cfg.provider)),
        "source": cfg.source,
        "can_manage": _is_staff(user),
        "providers": llm_client.providers_catalog(),
    }


class StaffWritePermission(permissions.BasePermission):
    message = "Only staff users can change or test the LLM configuration."

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return request.method in permissions.SAFE_METHODS or _is_staff(request.user)


class LLMSettingsAPIView(APIView):
    """GET, PUT y DELETE /api/llm/settings/"""

    permission_classes = [StaffWritePermission]

    def get(self, request):
        return Response(settings_payload(request.user))

    def put(self, request):
        try:
            cfg = candidate_config(request.data)
        except (RuntimeError, ValueError) as exc:
            return Response({"error": _error_text(exc)}, status=400)
        if cfg.provider == llm_client.OPENAI_COMPATIBLE and not cfg.base_url:
            return Response({"error": "base_url is required for openai-compatible"}, status=400)

        LLMSettings(
            provider=cfg.provider,
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            model=cfg.model,
            effort=cfg.effort,
            updated_by=request.user,
        ).save()
        return Response(settings_payload(request.user))

    def delete(self, request):
        """Vuelve a la configuración de las variables de entorno."""
        LLMSettings.objects.all().delete()
        return Response(settings_payload(request.user))


class LLMModelsAPIView(APIView):
    """POST /api/llm/models/ — modelos que ofrece el proveedor del formulario."""

    permission_classes = [StaffWritePermission]

    def post(self, request):
        try:
            cfg = candidate_config(request.data)
            with llm_client.use_llm_config(cfg):
                models = llm_client.list_models()
        except Exception as exc:
            return Response({"ok": False, "error": _error_text(exc), "models": []})
        return Response({"ok": True, "models": models})


_TEST_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "model": {"type": "string"}},
    "required": ["ok", "model"],
    "additionalProperties": False,
}


class LLMTestAPIView(APIView):
    """
    POST /api/llm/test/ — una llamada real con la configuración del formulario,
    por el mismo camino que usan el planner y el sintetizador (respuesta JSON
    con esquema), para saber antes de guardar si el modelo sirve.
    """

    permission_classes = [StaffWritePermission]

    def post(self, request):
        started = time.perf_counter()
        try:
            cfg = candidate_config(request.data)
            with llm_client.use_llm_config(cfg), llm_client.collect_llm_usage() as calls:
                model = llm_client.default_model()
                reply = llm_client.chat_completion_json(
                    system_prompt="You are a connection test. Answer with the JSON object asked for.",
                    user_prompt='Return {"ok": true, "model": "<the name of the model you are>"}.',
                    temperature=0.0,
                    timeout=45.0,
                    json_schema=_TEST_SCHEMA,
                    schema_name="connection_test",
                    strict=True,
                )
        except Exception as exc:
            return Response({
                "ok": False,
                "error": _error_text(exc),
                "latency_ms": int((time.perf_counter() - started) * 1000),
            })
        usage = llm_client.summarize_llm_usage(calls)
        return Response({
            "ok": isinstance(reply, dict) and reply.get("ok") is True,
            "provider": cfg.provider,
            "model": model,
            "reply": reply,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "prompt_tokens": usage["prompt_tokens"],
            "completion_tokens": usage["completion_tokens"],
        })


class LLMEvalsAPIView(APIView):
    """
    POST /api/llm/evals/ — pasa la suite de evaluación del planner con la
    configuración del formulario: no si el modelo responde, sino si planifica
    bien. Llama al LLM una vez por caso (en paralelo) y no guarda nada.
    """

    permission_classes = [StaffWritePermission]

    def post(self, request):
        from .evals import load_suite, run_suite

        started = time.perf_counter()
        try:
            cfg = candidate_config(request.data)
            suite = load_suite(str(settings.AGENTS_PLANNER_EVALS_PATH))
            with llm_client.use_llm_config(cfg):
                model = llm_client.default_model()
                llm_client.get_llm_client()
                report = run_suite(suite, workers=settings.AGENTS_PLANNER_EVALS_WORKERS)
        except Exception as exc:
            return Response({"ok": False, "error": _error_text(exc)})
        return Response({
            "ok": True,
            "provider": cfg.provider,
            "model": model,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "summary": report["summary"],
            "results": [
                {key: r[key] for key in ("id", "goal", "passed", "failures", "tools", "latency_ms")}
                for r in report["results"]
            ],
        })
