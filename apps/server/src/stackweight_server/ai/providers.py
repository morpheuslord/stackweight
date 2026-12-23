"""Plain HTTP calls to the AI providers Stackweight can use.

Each provider is reached through its documented HTTP API with the shared ``httpx`` client, so
no provider SDK is needed. OpenRouter, Anthropic and OpenAI are only ever called on their
official hosts; Ollama runs where the administrator says (``base_url``), usually in the same
homelab. Error messages never repeat what the provider answered, so a key or prompt echoed in
an error body cannot reach the browser or the logs.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Final, Literal

import httpx

from stackweight_server.errors import ServerError

type ProviderName = Literal["openrouter", "anthropic", "openai", "ollama"]

PROVIDERS: Final[tuple[ProviderName, ...]] = ("openrouter", "anthropic", "openai", "ollama")
PROVIDER_LABELS: Final[dict[str, str]] = {
    "none": "Off",
    "openrouter": "OpenRouter",
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "ollama": "Ollama",
}
#: The fixed API roots of the hosted providers. Only Ollama takes a base URL.
OFFICIAL_BASE: Final[dict[str, str]] = {
    "openrouter": "https://openrouter.ai/api/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "openai": "https://api.openai.com/v1",
}
DEFAULT_OLLAMA_URL: Final = "http://ollama:11434"
ANTHROPIC_VERSION: Final = "2023-06-01"
_MAX_MODELS: Final = 500
_MAX_REPLY_CHARS: Final = 20_000


class AiProviderError(ServerError):
    """The provider could not be reached or refused the call. The message is safe to show."""


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    """Everything needed to call one provider.

    Attributes:
        provider: Which provider.
        model: The model id, as the provider names it.
        api_key: The key in plain text, only in memory; ``None`` for Ollama without one.
        base_url: Ollama's address; ignored for the hosted providers.
    """

    provider: ProviderName
    model: str
    api_key: str | None
    base_url: str | None = None

    def __repr__(self) -> str:
        """Never show the key."""
        return f"ProviderConfig(provider={self.provider!r}, model={self.model!r})"


@dataclass(frozen=True, slots=True)
class Completion:
    """A provider's answer and what it cost to get.

    Attributes:
        text: The reply text.
        model: The model that answered (the provider's own name for it, when it says).
        input_tokens: Prompt size as the provider counted it, when it says.
        output_tokens: Reply size as the provider counted it, when it says.
        duration_ms: Time from sending to the full reply.
    """

    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int


def api_root(provider: str, base_url: str | None) -> str:
    """The URL every call for ``provider`` starts with."""
    if provider == "ollama":
        return (base_url or DEFAULT_OLLAMA_URL).rstrip("/")
    return OFFICIAL_BASE[provider]


def egress_host(provider: str, base_url: str | None) -> str | None:
    """The host the API server must reach for ``provider``, for the settings screen."""
    if provider not in PROVIDERS:
        return None
    return httpx.URL(api_root(provider, base_url)).host or None


def _headers(config: ProviderConfig) -> dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "stackweight-server"}
    key = config.api_key
    if config.provider == "anthropic":
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if key:
            headers["x-api-key"] = key
    elif key:
        headers["Authorization"] = f"Bearer {key}"
    if config.provider == "openrouter":
        headers["X-Title"] = "Stackweight"
    return headers


def _explain_status(provider: str, status: int) -> str:
    name = PROVIDER_LABELS.get(provider, provider)
    if status in (401, 403):
        return f"{name} refused the API key ({status}). Check the key in Admin settings."
    if status == 404:
        return f"{name} does not know that model or address (404). Pick another model."
    if status == 402:
        return f"{name} says the account has no credit left (402)."
    if status == 429:
        return f"{name} is rate limiting this server (429). Wait and try again."
    if status >= 500:
        return f"{name} had an error of its own ({status}). Try again later."
    return f"{name} refused the request ({status})."


async def _send(
    http: httpx.AsyncClient,
    config: ProviderConfig,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None,
    timeout: float,
) -> object:
    url = api_root(config.provider, config.base_url) + path
    name = PROVIDER_LABELS[config.provider]
    try:
        async with asyncio.timeout(timeout):
            response = await http.request(
                method,
                url,
                json=body,
                headers=_headers(config),
                timeout=httpx.Timeout(timeout),
            )
    except TimeoutError as exc:
        raise AiProviderError(f"{name} did not answer within {timeout:g} seconds.") from exc
    except httpx.TimeoutException as exc:
        raise AiProviderError(f"{name} did not answer within {timeout:g} seconds.") from exc
    except httpx.HTTPError as exc:
        raise AiProviderError(
            f"This server could not connect to {name} at {httpx.URL(url).host}. "
            "Check that the API server can reach it."
        ) from exc
    if response.is_redirect:
        raise AiProviderError(f"{name} answered with a redirect, which is not followed.")
    if response.status_code >= 400:
        raise AiProviderError(_explain_status(config.provider, response.status_code))
    try:
        return response.json()
    except ValueError as exc:
        raise AiProviderError(f"{name} sent an answer that is not JSON.") from exc


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _reply(provider: str, data: object) -> tuple[str, str | None, int | None, int | None]:
    """Pull the text, model and token counts out of a provider's answer."""
    if not isinstance(data, dict):
        raise AiProviderError(f"{PROVIDER_LABELS[provider]} sent an answer in an unknown shape.")
    text: object = None
    model = data.get("model")
    raw_usage = data.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    tokens_in: int | None
    tokens_out: int | None
    if provider == "anthropic":
        parts = data.get("content")
        if isinstance(parts, list):
            text = "".join(
                str(p.get("text", ""))
                for p in parts
                if isinstance(p, dict) and p.get("type") == "text"
            )
        tokens_in, tokens_out = _int(usage.get("input_tokens")), _int(usage.get("output_tokens"))
    elif provider == "ollama":
        message = data.get("message")
        if isinstance(message, dict):
            text = message.get("content")
        tokens_in, tokens_out = _int(data.get("prompt_eval_count")), _int(data.get("eval_count"))
    else:
        choices = data.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict):
                text = message.get("content")
        tokens_in = _int(usage.get("prompt_tokens"))
        tokens_out = _int(usage.get("completion_tokens"))
    if not isinstance(text, str) or not text.strip():
        raise AiProviderError(f"{PROVIDER_LABELS[provider]} sent an empty answer.")
    return (
        text.strip()[:_MAX_REPLY_CHARS],
        model if isinstance(model, str) else None,
        tokens_in,
        tokens_out,
    )


async def complete(
    http: httpx.AsyncClient,
    config: ProviderConfig,
    *,
    system: str,
    prompt: str,
    max_tokens: int,
    timeout: float,
) -> Completion:
    """Send one system instruction and one user message; return the reply.

    Raises:
        AiProviderError: The provider could not be reached, refused, or answered nothing.
    """
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    path: str
    body: dict[str, Any]
    if config.provider == "anthropic":
        path = "/messages"
        body = {
            "model": config.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
        }
    elif config.provider == "ollama":
        path = "/api/chat"
        body = {
            "model": config.model,
            "messages": messages,
            "stream": False,
            "options": {"num_predict": max_tokens, "temperature": 0.2},
        }
    elif config.provider == "openai":
        path = "/chat/completions"
        body = {"model": config.model, "messages": messages, "max_completion_tokens": max_tokens}
    else:
        path = "/chat/completions"
        body = {
            "model": config.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.2,
        }
    started = time.perf_counter()
    data = await _send(http, config, "POST", path, body=body, timeout=timeout)
    text, model, tokens_in, tokens_out = _reply(config.provider, data)
    return Completion(
        text=text,
        model=model or config.model,
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        duration_ms=round((time.perf_counter() - started) * 1000),
    )


async def list_models(
    http: httpx.AsyncClient, config: ProviderConfig, *, timeout: float = 15.0
) -> list[str]:
    """Return the model ids the provider offers this key, sorted.

    Raises:
        AiProviderError: The provider could not be reached or refused the key.
    """
    path = "/api/tags" if config.provider == "ollama" else "/models"
    data = await _send(http, config, "GET", path, body=None, timeout=timeout)
    items: object = (
        data.get("models" if config.provider == "ollama" else "data")
        if isinstance(data, dict)
        else None
    )
    key = "name" if config.provider == "ollama" else "id"
    names = {
        str(item[key])
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and isinstance(item.get(key), str) and 0 < len(item[key]) <= 200
    }
    return sorted(names)[:_MAX_MODELS]
