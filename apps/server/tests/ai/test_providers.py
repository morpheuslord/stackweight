"""Calls to each AI provider, against mocked HTTP only."""

import json

import httpx
import pytest

from stackweight_server.ai.providers import (
    AiProviderError,
    ProviderConfig,
    complete,
    egress_host,
    list_models,
)

KEY = "sk-test-provider-key-9876"


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler, follow_redirects=False)


def _recording(
    answer: dict[str, object], status: int = 200
) -> tuple[list[httpx.Request], httpx.MockTransport]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=answer)

    return seen, httpx.MockTransport(handler)


async def test_openai_chat_completion() -> None:
    seen, transport = _recording(
        {
            "model": "gpt-test",
            "choices": [{"message": {"content": " The API is busiest. "}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 9},
        }
    )
    async with _client(transport) as http:
        done = await complete(
            http,
            ProviderConfig("openai", "gpt-test", KEY),
            system="sys",
            prompt="hello",
            max_tokens=50,
            timeout=5,
        )
    assert done.text == "The API is busiest."
    assert (done.input_tokens, done.output_tokens, done.model) == (120, 9, "gpt-test")
    request = seen[0]
    assert str(request.url) == "https://api.openai.com/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["max_completion_tokens"] == 50
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


async def test_anthropic_messages() -> None:
    seen, transport = _recording(
        {
            "model": "claude-test",
            "content": [{"type": "text", "text": "Cost is mostly the database."}],
            "usage": {"input_tokens": 80, "output_tokens": 7},
        }
    )
    async with _client(transport) as http:
        done = await complete(
            http,
            ProviderConfig("anthropic", "claude-test", KEY),
            system="sys",
            prompt="hello",
            max_tokens=60,
            timeout=5,
        )
    assert done.text == "Cost is mostly the database." and done.output_tokens == 7
    request = seen[0]
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["system"] == "sys" and body["max_tokens"] == 60
    assert body["messages"] == [{"role": "user", "content": "hello"}]


async def test_openrouter_and_ollama() -> None:
    seen, transport = _recording({"choices": [{"message": {"content": "ok"}}]})
    async with _client(transport) as http:
        done = await complete(
            http,
            ProviderConfig("openrouter", "meta/test", KEY),
            system="s",
            prompt="p",
            max_tokens=10,
            timeout=5,
        )
    assert done.model == "meta/test" and done.input_tokens is None
    assert str(seen[0].url) == "https://openrouter.ai/api/v1/chat/completions"
    seen, transport = _recording(
        {"message": {"content": "local"}, "prompt_eval_count": 5, "eval_count": 2}
    )
    async with _client(transport) as http:
        done = await complete(
            http,
            ProviderConfig("ollama", "llama3", None, "http://10.0.0.5:11434"),
            system="s",
            prompt="p",
            max_tokens=10,
            timeout=5,
        )
    assert (done.text, done.input_tokens, done.output_tokens) == ("local", 5, 2)
    assert str(seen[0].url) == "http://10.0.0.5:11434/api/chat"
    assert "authorization" not in seen[0].headers
    assert json.loads(seen[0].content)["stream"] is False


@pytest.mark.parametrize(
    ("status", "words"),
    [(401, "refused the API key"), (404, "model"), (429, "rate limiting"), (503, "error")],
)
async def test_errors_never_echo_the_answer(status: int, words: str) -> None:
    _, transport = _recording({"error": {"message": f"bad key {KEY}"}}, status)
    async with _client(transport) as http:
        with pytest.raises(AiProviderError) as caught:
            await complete(
                http,
                ProviderConfig("openai", "gpt-test", KEY),
                system="s",
                prompt="p",
                max_tokens=10,
                timeout=5,
            )
    assert words in str(caught.value) and KEY not in str(caught.value)


async def test_unreachable_timeout_and_empty() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    config = ProviderConfig("ollama", "llama3", None, "http://ollama:11434")
    for handler, words in ((down, "could not connect"), (slow, "did not answer")):
        async with _client(httpx.MockTransport(handler)) as http:
            with pytest.raises(AiProviderError, match=words):
                await complete(http, config, system="s", prompt="p", max_tokens=5, timeout=5)
    _, transport = _recording({"message": {"content": "  "}})
    async with _client(transport) as http:
        with pytest.raises(AiProviderError, match="empty"):
            await complete(http, config, system="s", prompt="p", max_tokens=5, timeout=5)


async def test_model_lists() -> None:
    seen, transport = _recording({"data": [{"id": "b-model"}, {"id": "a-model"}, {"x": 1}]})
    async with _client(transport) as http:
        names = await list_models(http, ProviderConfig("anthropic", "", KEY))
    assert names == ["a-model", "b-model"]
    assert str(seen[0].url) == "https://api.anthropic.com/v1/models"
    _, transport = _recording({"models": [{"name": "llama3:8b"}, {"name": "qwen2"}]})
    async with _client(transport) as http:
        names = await list_models(http, ProviderConfig("ollama", "", None, "http://ollama:11434"))
    assert names == ["llama3:8b", "qwen2"]


def test_egress_hosts() -> None:
    assert egress_host("openai", "http://evil.example") == "api.openai.com"
    assert egress_host("anthropic", None) == "api.anthropic.com"
    assert egress_host("openrouter", None) == "openrouter.ai"
    assert egress_host("ollama", None) == "ollama"
    assert egress_host("ollama", "http://192.168.1.20:11434") == "192.168.1.20"
    assert egress_host("none", None) is None
