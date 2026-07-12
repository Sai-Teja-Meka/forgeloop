"""Provider factory: request shaping, response parsing, retries, cost accounting."""

import json
import random
from collections.abc import Callable

import httpx
import pytest

from app.kernel.errors import ProviderError
from app.kernel.types import Prompt, ProviderName
from app.providers.factory import ProviderNotConfiguredError, create_provider
from app.providers.http import MAX_ATTEMPTS, HttpChatProvider
from app.providers.pricing import cost_usd
from app.settings import Settings

PROMPT = Prompt(system="be brief", user="Question: why?")


def make_provider(
    name: ProviderName,
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    api_key: str | None = "test-key",
    seed: int = 7,
) -> tuple[HttpChatProvider, list[float]]:
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    provider = HttpChatProvider(
        name,
        api_key=api_key,
        ollama_base_url="http://ollama.test",
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        sleep=record_sleep,
        rng=random.Random(seed),
    )
    return provider, sleeps


async def test_anthropic_request_shape_and_parse() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "answer [1]"}],
                "usage": {"input_tokens": 11, "output_tokens": 7},
            },
        )

    provider, _ = make_provider("anthropic", handler)
    answer = await provider.complete(
        PROMPT, model="claude-opus-4-8", temperature=0.3, max_tokens=64
    )

    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "test-key"
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "be brief"
    assert body["messages"] == [{"role": "user", "content": "Question: why?"}]
    assert body["max_tokens"] == 64
    # Current Claude models reject sampling params — temperature must be omitted.
    assert "temperature" not in body

    assert answer.text == "answer [1]"
    assert answer.provider == "anthropic"
    assert answer.model == "claude-opus-4-8"
    assert answer.usage.input_tokens == 11
    assert answer.usage.output_tokens == 7
    assert answer.usage.latency_ms >= 0


async def test_groq_request_shape_and_parse() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "groq says"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            },
        )

    provider, _ = make_provider("groq", handler)
    answer = await provider.complete(
        PROMPT, model="llama-3.3-70b-versatile", temperature=0.2, max_tokens=32
    )

    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer test-key"
    assert body["messages"][0] == {"role": "system", "content": "be brief"}
    assert body["messages"][1] == {"role": "user", "content": "Question: why?"}
    assert body["temperature"] == 0.2
    assert answer.text == "groq says"
    assert answer.usage.input_tokens == 5


async def test_gemini_request_shape_and_parse() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "gem"}, {"text": "ini"}]}}],
                "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4},
            },
        )

    provider, _ = make_provider("gemini", handler)
    answer = await provider.complete(
        PROMPT, model="gemini-2.0-flash", temperature=0.5, max_tokens=16
    )

    request = seen[0]
    body = json.loads(request.content)
    assert "models/gemini-2.0-flash:generateContent" in str(request.url)
    assert request.headers["x-goog-api-key"] == "test-key"
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert body["generationConfig"] == {"temperature": 0.5, "maxOutputTokens": 16}
    assert answer.text == "gemini"
    assert answer.usage.input_tokens == 9
    assert answer.usage.output_tokens == 4


async def test_ollama_request_shape_parse_and_zero_cost() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        # No prompt_eval_count/eval_count: absent usage must default to 0.
        return httpx.Response(200, json={"message": {"content": "local answer"}})

    provider, _ = make_provider("ollama", handler, api_key=None)
    answer = await provider.complete(PROMPT, model="llama3.2", temperature=0.1, max_tokens=128)

    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "http://ollama.test/api/chat"
    assert "authorization" not in request.headers
    assert body["stream"] is False
    assert body["options"] == {"temperature": 0.1}
    assert answer.text == "local answer"
    assert answer.usage.input_tokens == 0
    assert answer.usage.output_tokens == 0
    assert answer.usage.cost_usd == 0.0


async def test_retries_on_429_with_exponential_jittered_backoff() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429, json={"error": "slow down"})
        return httpx.Response(200, json={"message": {"content": "ok"}})

    provider, sleeps = make_provider("ollama", handler, api_key=None, seed=7)
    answer = await provider.complete(PROMPT, model="llama3.2", temperature=0.0, max_tokens=8)

    assert answer.text == "ok"
    assert calls == 3
    # Deterministic given the seeded rng: base 0.5 * 2^attempt, jitter 0.5-1.5x.
    expected_rng = random.Random(7)
    expected = [min(8.0, 0.5 * 2**attempt) * expected_rng.uniform(0.5, 1.5) for attempt in range(2)]
    assert sleeps == pytest.approx(expected)


async def test_non_retryable_4xx_fails_immediately() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": "bad key"})

    provider, sleeps = make_provider("anthropic", handler)
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(PROMPT, model="claude-opus-4-8", temperature=0.0, max_tokens=8)
    assert excinfo.value.status == 401
    assert calls == 1
    assert sleeps == []


async def test_timeouts_exhaust_retries() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("no route to model")

    provider, sleeps = make_provider("ollama", handler, api_key=None)
    with pytest.raises(ProviderError, match="after 4 attempts"):
        await provider.complete(PROMPT, model="llama3.2", temperature=0.0, max_tokens=8)
    assert calls == MAX_ATTEMPTS
    assert len(sleeps) == MAX_ATTEMPTS - 1


async def test_malformed_payload_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    provider, _ = make_provider("groq", handler)
    with pytest.raises(ProviderError):
        await provider.complete(
            PROMPT, model="llama-3.3-70b-versatile", temperature=0.0, max_tokens=8
        )


def test_cost_table() -> None:
    # claude-opus-4-8: $5/M input, $25/M output.
    assert cost_usd("anthropic", "claude-opus-4-8", 1000, 2000) == pytest.approx(0.055)
    assert cost_usd("ollama", "llama3.2", 10_000, 10_000) == 0.0
    assert cost_usd("anthropic", "unknown-model", 10_000, 10_000) == 0.0


def test_factory_requires_keys_for_hosted_providers() -> None:
    settings = Settings(anthropic_api_key=None, groq_api_key=None, gemini_api_key=None)
    with pytest.raises(ProviderNotConfiguredError):
        create_provider("anthropic", settings)
    with pytest.raises(ProviderNotConfiguredError):
        create_provider("groq", settings)
    with pytest.raises(ProviderNotConfiguredError):
        create_provider("gemini", settings)
    # ollama is keyless by design.
    assert create_provider("ollama", settings).name == "ollama"


def test_factory_builds_configured_providers() -> None:
    settings = Settings(anthropic_api_key="sk-ant-x")
    provider = create_provider("anthropic", settings)
    assert provider.name == "anthropic"
