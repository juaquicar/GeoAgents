import json
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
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


def _api_key() -> str:
    key = getattr(settings, "OPENAI_API_KEY", "") or ""
    if not key:
        raise RuntimeError("OPENAI_API_KEY not configured")
    return key


# ── Cliente compartido ─────────────────────────────────────────────────────
# Un único cliente por proceso reutiliza el pool de conexiones HTTP (sin
# handshake TLS en cada llamada). Se recrea solo si cambia la configuración.

_client_lock = threading.Lock()
_client: Optional[OpenAI] = None
_client_cfg: Optional[tuple] = None


def get_openai_client() -> OpenAI:
    global _client, _client_cfg
    cfg = (
        _api_key(),
        _coerce_float(getattr(settings, "AGENTS_OPENAI_TIMEOUT_SECONDS", None), 60.0),
        int(getattr(settings, "AGENTS_OPENAI_MAX_RETRIES", 2) or 0),
    )
    with _client_lock:
        if _client is None or _client_cfg != cfg:
            _client = OpenAI(api_key=cfg[0], timeout=cfg[1], max_retries=cfg[2])
            _client_cfg = cfg
        return _client


def get_openai_client_with_timeout(timeout: float) -> OpenAI:
    # with_options comparte el pool de conexiones del cliente base.
    return get_openai_client().with_options(timeout=timeout)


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


def _record_usage(response, model: str, latency_ms: int) -> None:
    sink = _usage_sink.get()
    if sink is None:
        return
    usage = getattr(response, "usage", None)
    details = getattr(usage, "prompt_tokens_details", None)

    def _int(obj, attr):
        value = getattr(obj, attr, None) if obj is not None else None
        return int(value) if isinstance(value, (int, float)) else 0

    sink.append(
        {
            "model": model,
            "prompt_tokens": _int(usage, "prompt_tokens"),
            "completion_tokens": _int(usage, "completion_tokens"),
            "cached_tokens": _int(details, "cached_tokens"),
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


def _chat(*, client: OpenAI, model: Optional[str], **kwargs):
    model = model or getattr(settings, "AGENTS_DEFAULT_LLM_MODEL", "gpt-4o-mini")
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

    response = _chat(
        client=client,
        model=model,
        temperature=temperature,
        response_format=(
            {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": json_schema, "strict": strict},
            }
            if json_schema and getattr(settings, "AGENTS_LLM_STRUCTURED_OUTPUTS", True)
            else _JSON_OBJECT
        ),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )

    content = response.choices[0].message.content or "{}"
    return json.loads(content)


def chat_completion_text(
    *,
    system_prompt: str,
    user_prompt: str,
    model: Optional[str] = None,
    temperature: float = 0.2,
) -> str:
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
