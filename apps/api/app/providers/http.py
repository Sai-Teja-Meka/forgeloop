"""HttpChatProvider: one httpx implementation of the kernel ChatProvider port.

Uniform across all four providers: jittered exponential-backoff retries on
429/5xx/transport errors, latency measured per successful attempt, token and
cost accounting on every call.
"""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.kernel.errors import ProviderError
from app.kernel.types import Answer, Prompt, ProviderName, Usage
from app.providers.pricing import cost_usd
from app.providers.specs import build_request, parse_response

MAX_ATTEMPTS = 4
_BASE_DELAY_S = 0.5
_MAX_DELAY_S = 8.0
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504, 529})


class HttpChatProvider:
    def __init__(
        self,
        name: ProviderName,
        *,
        api_key: str | None,
        ollama_base_url: str,
        client: httpx.AsyncClient,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._name: ProviderName = name
        self._api_key = api_key
        self._ollama_base_url = ollama_base_url
        self._client = client
        self._sleep = sleep if sleep is not None else asyncio.sleep
        self._rng = rng if rng is not None else random.Random()

    @property
    def name(self) -> ProviderName:
        return self._name

    async def complete(
        self, prompt: Prompt, *, model: str, temperature: float, max_tokens: int
    ) -> Answer:
        parts = build_request(
            self._name,
            prompt,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            api_key=self._api_key,
            ollama_base_url=self._ollama_base_url,
        )

        last_error = ""
        for attempt in range(MAX_ATTEMPTS):
            started = time.monotonic()
            try:
                response = await self._client.post(
                    parts.url, headers=parts.headers, json=parts.body
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    return self._to_answer(response.json(), model=model, latency_ms=latency_ms)
                snippet = response.text[:300]
                if response.status_code not in _RETRYABLE_STATUSES:
                    raise ProviderError(
                        f"{self._name} returned {response.status_code}: {snippet}",
                        status=response.status_code,
                    )
                last_error = f"HTTP {response.status_code}: {snippet}"

            if attempt < MAX_ATTEMPTS - 1:
                delay = min(_MAX_DELAY_S, _BASE_DELAY_S * 2**attempt)
                await self._sleep(delay * self._rng.uniform(0.5, 1.5))

        raise ProviderError(f"{self._name} failed after {MAX_ATTEMPTS} attempts ({last_error})")

    def _to_answer(self, payload: dict[str, Any], *, model: str, latency_ms: int) -> Answer:
        parsed = parse_response(self._name, payload)
        return Answer(
            text=parsed.text,
            provider=self._name,
            model=model,
            usage=Usage(
                input_tokens=parsed.input_tokens,
                output_tokens=parsed.output_tokens,
                cost_usd=cost_usd(self._name, model, parsed.input_tokens, parsed.output_tokens),
                latency_ms=latency_ms,
            ),
        )
