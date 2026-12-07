import json
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional

from openai import OpenAI
from django.conf import settings


def _coerce_float(value: Any, default: float) -> float:
    try:
        if value is None:
            raise TypeError
        return float(value)
    except (TypeError, ValueError):
        return default


# ── Proveedores ────────────────────────────────────────────────────────────
# OpenAI, OpenCode Go y cualquier servicio compatible hablan la API de chat
# completions con el SDK de OpenAI (cambia la URL base y la clave). Anthropic
# usa su SDK y la Messages API.
#
# La configuración sale, por este orden, de: una configuración puesta para el
# bloque en curso (use_llm_config: la prueba de conexión, las evals), la
# guardada desde el visor (LLMSettings) y las variables de entorno.

OPENAI = "openai"
ANTHROPIC = "anthropic"
OPENCODE_GO = "opencode-go"
OPENAI_COMPATIBLE = "openai-compatible"

_PROVIDERS = {
    OPENAI: {
        "label": "OpenAI",
        "key_setting": "OPENAI_API_KEY",
        "base_url": None,
        "default_model": "gpt-4o-mini",
    },
    ANTHROPIC: {
        "label": "Anthropic",
        "key_setting": "ANTHROPIC_API_KEY",
        "base_url": None,
        "default_model": "claude-opus-5-5",
    },
    OPENCODE_GO: {
        "label": "OpenCode Go",
        "key_setting": "OPENCODE_API_KEY",
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "default_model": "glm-5.4",
    },
    OPENAI_COMPATIBLE: {
        "label": "OpenAI-compatible",
        "key_setting": "AGENTS_LLM_API_KEY",
        "base_url": None,
        "default_model": "",
    },
}

_USER_AGENT = "geoagents/0.1"
# OpenCode Go pide un identificador de sesión estable para enrutar y cachear.
_SESSION_ID = uuid.uuid4().hex


@dataclass(frozen=True)
class LLMConfig:
    provider: str
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    effort: str = ""
    source: str = "environment"  # environment | database | override


_config_override: ContextVar = ContextVar("_geoagent_llm_config", default=None)


def _check_provider(provider: str) -> str:
    provider = (provider or OPENAI).strip().lower()
    if provider not in _PROVIDERS:
        raise RuntimeError(
            f"Unknown AGENTS_LLM_PROVIDER '{provider}'. Use one of: {', '.join(_PROVIDERS)}"
        )
    return provider


def _env_provider() -> str:
    return _check_provider(getattr(settings, "AGENTS_LLM_PROVIDER", "") or OPENAI)


def env_api_key(provider: str) -> str:
    """Clave del proveedor en el entorno. La genérica vale para el proveedor del entorno."""
    generic = getattr(settings, "AGENTS_LLM_API_KEY", "") or ""
    specific = getattr(settings, _PROVIDERS[provider]["key_setting"], "") or ""
    if provider == _env_provider():
        return generic or specific
    return specific


def _env_config() -> LLMConfig:
    return LLMConfig(
        provider=_env_provider(),
        api_key="",
        base_url=getattr(settings, "AGENTS_LLM_BASE_URL", "") or "",
        model=getattr(settings, "AGENTS_DEFAULT_LLM_MODEL", "") or "",
        effort=getattr(settings, "AGENTS_LLM_EFFORT", "") or "",
    )


def stored_llm_settings():
    """
    La fila de LLMSettings guardada desde el visor, o None. Nunca falla: sin
    base de datos (tests sin BD, migración pendiente) manda el entorno.
    """
    if not getattr(settings, "AGENTS_LLM_SETTINGS_FROM_DB", True):
        return None
    try:
        from agents_core.models import LLMSettings

        return LLMSettings.objects.filter(pk=LLMSettings.SINGLETON_ID).first()
    except Exception:
        return None


def llm_config() -> LLMConfig:
    """Configuración en vigor."""
    override = _config_override.get()
    if override is not None:
        return override
    row = stored_llm_settings()
    if row is not None and row.provider:
        return LLMConfig(
            provider=_check_provider(row.provider),
            api_key=row.api_key or "",
            base_url=row.base_url or "",
            model=row.model or "",
            effort=row.effort or "",
            source="database",
        )
    return _env_config()


@contextmanager
def use_llm_config(config: Optional[LLMConfig] = None, **changes):
    """
    Usa otra configuración dentro del bloque: una completa (probar un
    proveedor antes de guardarlo) o la actual con cambios (`model="..."`).
    """
    base = config if config is not None else llm_config()
    token = _config_override.set(replace(base, source="override", **changes))
    try:
        yield
    finally:
        _config_override.reset(token)


def llm_provider() -> str:
    return llm_config().provider


def default_model() -> str:
    cfg = llm_config()
    model = cfg.model or _PROVIDERS[cfg.provider]["default_model"]
    if not model:
        raise RuntimeError("AGENTS_DEFAULT_LLM_MODEL not configured")
    return model


def llm_effort() -> str:
    return llm_config().effort


def _api_key() -> str:
    cfg = llm_config()
    key = cfg.api_key or env_api_key(cfg.provider)
    if not key:
        raise RuntimeError(f"{_PROVIDERS[cfg.provider]['key_setting']} not configured")
    return key


def _base_url() -> Optional[str]:
    cfg = llm_config()
    url = cfg.base_url or _PROVIDERS[cfg.provider]["base_url"]
    if cfg.provider == OPENAI_COMPATIBLE and not url:
        raise RuntimeError("AGENTS_LLM_BASE_URL not configured")
    return url or None


def providers_catalog() -> List[Dict[str, Any]]:
    """Proveedores disponibles, para el formulario del visor."""
    return [
        {
            "id": provider,
            "label": spec["label"],
            "default_model": spec["default_model"],
            "default_base_url": spec["base_url"] or "",
            "needs_base_url": provider == OPENAI_COMPATIBLE,
            "supports_effort": provider == ANTHROPIC,
            "key_setting": spec["key_setting"],
            "has_env_key": bool(env_api_key(provider)),
        }
        for provider, spec in _PROVIDERS.items()
    ]


# ── Cliente compartido ─────────────────────────────────────────────────────
# Un único cliente por proceso reutiliza el pool de conexiones HTTP (sin
# handshake TLS en cada llamada). Se recrea solo si cambia la configuración.

_client_lock = threading.Lock()
_client: Any = None
_client_cfg: Optional[tuple] = None


def _client_config() -> tuple:
    return (
        llm_provider(),
        _api_key(),
        _base_url(),
        _coerce_float(getattr(settings, "AGENTS_OPENAI_TIMEOUT_SECONDS", None), 60.0),
        int(getattr(settings, "AGENTS_OPENAI_MAX_RETRIES", 2) or 0),
    )


def _build_client(cfg: tuple):
    provider, api_key, base_url, timeout, max_retries = cfg
    kwargs: Dict[str, Any] = {"api_key": api_key, "timeout": timeout, "max_retries": max_retries}
    if base_url:
        kwargs["base_url"] = base_url
    if provider == ANTHROPIC:
        try:
            import anthropic
        except ImportError as exc:
            raise RuntimeError(
                "AGENTS_LLM_PROVIDER=anthropic needs the 'anthropic' package"
            ) from exc
        return anthropic.Anthropic(**kwargs)
    if provider == OPENCODE_GO:
        kwargs["default_headers"] = {
            "User-Agent": _USER_AGENT,
            "x-opencode-session": _SESSION_ID,
        }
    return OpenAI(**kwargs)


def get_llm_client():
    """Cliente del proveedor configurado (OpenAI o Anthropic)."""
    global _client, _client_cfg
    cfg = _client_config()
    if _config_override.get() is not None and cfg != _client_cfg:
        # Una configuración de prueba no sustituye al cliente compartido.
        return _build_client(cfg)
    with _client_lock:
        if _client is None or _client_cfg != cfg:
            _client = _build_client(cfg)
            _client_cfg = cfg
        return _client


def get_openai_client():
    return get_llm_client()


def get_openai_client_with_timeout(timeout: float):
    # with_options comparte el pool de conexiones del cliente base.
    return get_openai_client().with_options(timeout=timeout)


# Modelos de OpenAI que no sirven para chat: fuera de la lista del visor.
_NOT_CHAT_MODELS = (
    "embedding", "whisper", "tts", "dall-e", "image", "audio", "realtime",
    "moderation", "transcribe", "sora", "babbage", "davinci", "search",
)


def list_models(limit: int = 500) -> List[str]:
    """Modelos que ofrece el proveedor de la configuración en vigor."""
    provider = llm_provider()
    client = get_llm_client().with_options(timeout=20.0, max_retries=0)
    names = []
    for model in client.models.list():
        name = getattr(model, "id", None)
        if name:
            names.append(str(name))
        if len(names) >= limit:
            break
    if provider == OPENAI:
        names = [n for n in names if not any(part in n.lower() for part in _NOT_CHAT_MODELS)]
    return sorted(set(names))


# ── Registro de consumo ────────────────────────────────────────────────────

_usage_sink: ContextVar = ContextVar("_geoagent_llm_usage", default=None)


@contextmanager
def collect_llm_usage():
    """
    Recoge el consumo de las llamadas al LLM hechas dentro del bloque.

    Devuelve una lista a la que cada llamada añade
    {model, prompt_tokens, completion_tokens, cached_tokens, latency_ms}.
    """
    calls: List[Dict[str, Any]] = []
    token = _usage_sink.set(calls)
    try:
        yield calls
    finally:
        _usage_sink.reset(token)


def _usage_int(obj, attr) -> int:
    value = getattr(obj, attr, None) if obj is not None else None
    return int(value) if isinstance(value, (int, float)) else 0


def _record_usage(response, model: str, latency_ms: int) -> None:
    sink = _usage_sink.get()
    if sink is None:
        return
    usage = getattr(response, "usage", None)
    if isinstance(getattr(usage, "input_tokens", None), (int, float)):
        # Anthropic: input_tokens no incluye lo leído ni lo escrito en caché.
        cached = _usage_int(usage, "cache_read_input_tokens")
        prompt = (
            _usage_int(usage, "input_tokens")
            + cached
            + _usage_int(usage, "cache_creation_input_tokens")
        )
        completion = _usage_int(usage, "output_tokens")
    else:
        details = getattr(usage, "prompt_tokens_details", None)
        prompt = _usage_int(usage, "prompt_tokens")
        completion = _usage_int(usage, "completion_tokens")
        cached = _usage_int(details, "cached_tokens")

    sink.append(
        {
            "model": model,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "cached_tokens": cached,
            "latency_ms": latency_ms,
        }
    )


def summarize_llm_usage(calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Totales de una lista de llamadas recogida con collect_llm_usage()."""
    keys = ("prompt_tokens", "completion_tokens", "cached_tokens", "latency_ms")
    return {
        "calls": len(calls),
        **{k: sum(int(c.get(k) or 0) for c in calls) for k in keys},
    }


# Parámetros opcionales que algunos modelos rechazan con un 400: los de
# razonamiento solo admiten la `temperature` por defecto, y no todos aceptan
# `response_format` con esquema. Se aprende del primer rechazo y no se vuelven
# a enviar a ese modelo.
_no_temperature_models: set = set()
_no_json_schema_models: set = set()

_JSON_OBJECT = {"type": "json_object"}


def _rejected_param(exc: Exception) -> str:
    """Devuelve 'temperature' o 'response_format' si el 400 se debe a uno de ellos."""
    if getattr(exc, "status_code", None) != 400:
        return ""
    text = f"{getattr(exc, 'param', '') or ''} {exc}".lower()
    if "temperature" in text:
        return "temperature"
    if "response_format" in text or "json_schema" in text:
        return "response_format"
    return ""


def _uses_json_schema(kwargs: dict) -> bool:
    return (kwargs.get("response_format") or {}).get("type") == "json_schema"


def _chat(*, client, model: Optional[str], **kwargs):
    model = model or default_model()
    if model in _no_temperature_models:
        kwargs.pop("temperature", None)
    if model in _no_json_schema_models and _uses_json_schema(kwargs):
        kwargs["response_format"] = _JSON_OBJECT

    started = time.perf_counter()
    while True:
        try:
            response = client.chat.completions.create(model=model, **kwargs)
            break
        except Exception as exc:
            rejected = _rejected_param(exc)
            if rejected == "temperature" and "temperature" in kwargs:
                _no_temperature_models.add(model)
                kwargs.pop("temperature")
            elif rejected == "response_format" and _uses_json_schema(kwargs):
                _no_json_schema_models.add(model)
                kwargs["response_format"] = _JSON_OBJECT
            else:
                raise
    _record_usage(response, model, int((time.perf_counter() - started) * 1000))
    return response


# ── Anthropic (Messages API) ───────────────────────────────────────────────

_ANTHROPIC_MAX_TOKENS = 16000
_JSON_ONLY = "\n\nReturn only the JSON object, with no text before or after it."


def _anthropic_text(
    *,
    client,
    model: Optional[str],
    system_prompt: str,
    user_prompt: str,
    json_schema: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Llamada a Claude. No se envía `temperature`: los modelos actuales la
    rechazan. `json_schema` solo se pasa con esquemas cerrados, que es lo que
    admite `output_config.format`.
    """
    import anthropic

    model = model or default_model()
    kwargs: Dict[str, Any] = {
        "model": model,
        "max_tokens": _ANTHROPIC_MAX_TOKENS,
        # El prompt de sistema es estable entre llamadas: se cachea.
        "system": [
            {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
        ],
        "messages": [{"role": "user", "content": user_prompt}],
    }
    output_config: Dict[str, Any] = {}
    effort = llm_effort()
    if effort:
        output_config["effort"] = effort
    if json_schema and model not in _no_json_schema_models:
        output_config["format"] = {"type": "json_schema", "schema": json_schema}
    if output_config:
        kwargs["output_config"] = output_config

    started = time.perf_counter()
    try:
        response = client.messages.create(**kwargs)
    except anthropic.BadRequestError as exc:
        text = str(exc).lower()
        if "format" not in output_config or not ("output_config" in text or "schema" in text):
            raise
        _no_json_schema_models.add(model)
        output_config.pop("format")
        if output_config:
            kwargs["output_config"] = output_config
        else:
            kwargs.pop("output_config")
        response = client.messages.create(**kwargs)
    _record_usage(response, model, int((time.perf_counter() - started) * 1000))

    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined to answer this request")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("The model response was cut off by max_tokens")
    return "".join(block.text for block in response.content if block.type == "text")


def _parse_json(text: str) -> Dict[str, Any]:
    """JSON de una respuesta de texto, tolerando vallas de código y texto alrededor."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(text[start : end + 1])


def chat_completion_json(
    *,
    system_prompt: str,
    user_prompt: str,
    model: Optional[str] = None,
    temperature: float = 0.2,
    timeout: Optional[float] = None,
    json_schema: Optional[Dict[str, Any]] = None,
    schema_name: str = "response",
    strict: bool = False,
) -> Dict[str, Any]:
    """
    Llama al LLM y devuelve su respuesta JSON.

    Con `json_schema` se piden structured outputs; si el modelo no los admite
    se cae a modo JSON libre. `strict=True` exige un esquema cerrado
    (`additionalProperties: false` y todas las propiedades en `required`).
    """
    if timeout is not None:
        client = get_openai_client_with_timeout(timeout)
    else:
        client = get_openai_client()
    structured = bool(json_schema) and getattr(settings, "AGENTS_LLM_STRUCTURED_OUTPUTS", True)

    if llm_provider() == ANTHROPIC:
        # Claude solo acepta esquemas cerrados; con uno abierto (el del plan,
        # cuyos args dependen de la tool) se pide JSON por instrucción.
        use_schema = structured and strict
        return _parse_json(
            _anthropic_text(
                client=client,
                model=model,
                system_prompt=system_prompt if use_schema else system_prompt + _JSON_ONLY,
                user_prompt=user_prompt,
                json_schema=json_schema if use_schema else None,
            )
        )

    response = _chat(
        client=client,
        model=model,
        temperature=temperature,
        response_format=(
            {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": json_schema, "strict": strict},
            }
            if structured
            else _JSON_OBJECT
        ),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )

    return _parse_json(response.choices[0].message.content or "{}")


def chat_completion_text(
    *,
    system_prompt: str,
    user_prompt: str,
    model: Optional[str] = None,
    temperature: float = 0.2,
) -> str:
    if llm_provider() == ANTHROPIC:
        return _anthropic_text(
            client=get_openai_client(),
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

    response = _chat(
        client=get_openai_client(),
        model=model,
        temperature=temperature,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )

    return response.choices[0].message.content or ""
