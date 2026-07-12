"""Per-provider request shaping and response parsing — pure data in, pure data out."""

from dataclasses import dataclass
from typing import Any

from app.kernel.errors import ProviderError
from app.kernel.types import Prompt, ProviderName

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


@dataclass(frozen=True)
class HttpRequestParts:
    url: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass(frozen=True)
class ParsedCompletion:
    text: str
    input_tokens: int
    output_tokens: int


def build_request(
    name: ProviderName,
    prompt: Prompt,
    *,
    model: str,
    temperature: float,
    max_tokens: int,
    api_key: str | None,
    ollama_base_url: str,
) -> HttpRequestParts:
    if name == "anthropic":
        return HttpRequestParts(
            url=ANTHROPIC_URL,
            headers={"x-api-key": api_key or "", "anthropic-version": "2023-06-01"},
            body={
                "model": model,
                "max_tokens": max_tokens,
                # Current Claude models reject sampling parameters (400), so the
                # harness temperature is deliberately not forwarded here.
                "system": prompt.system,
                "messages": [{"role": "user", "content": prompt.user}],
            },
        )
    if name == "groq":
        return HttpRequestParts(
            url=GROQ_URL,
            headers={"Authorization": f"Bearer {api_key or ''}"},
            body={
                "model": model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": prompt.system},
                    {"role": "user", "content": prompt.user},
                ],
            },
        )
    if name == "gemini":
        return HttpRequestParts(
            url=f"{GEMINI_BASE}/models/{model}:generateContent",
            headers={"x-goog-api-key": api_key or ""},
            body={
                "systemInstruction": {"parts": [{"text": prompt.system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt.user}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            },
        )
    return HttpRequestParts(
        url=f"{ollama_base_url.rstrip('/')}/api/chat",
        headers={},
        body={
            "model": model,
            "stream": False,
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
        },
    )


def parse_response(name: ProviderName, payload: dict[str, Any]) -> ParsedCompletion:
    try:
        if name == "anthropic":
            text = "".join(
                block["text"] for block in payload["content"] if block.get("type") == "text"
            )
            usage = payload.get("usage", {})
            return ParsedCompletion(
                text=text,
                input_tokens=int(usage.get("input_tokens", 0)),
                output_tokens=int(usage.get("output_tokens", 0)),
            )
        if name == "groq":
            usage = payload.get("usage", {})
            return ParsedCompletion(
                text=payload["choices"][0]["message"]["content"],
                input_tokens=int(usage.get("prompt_tokens", 0)),
                output_tokens=int(usage.get("completion_tokens", 0)),
            )
        if name == "gemini":
            parts = payload["candidates"][0]["content"]["parts"]
            usage = payload.get("usageMetadata", {})
            return ParsedCompletion(
                text="".join(part.get("text", "") for part in parts),
                input_tokens=int(usage.get("promptTokenCount", 0)),
                output_tokens=int(usage.get("candidatesTokenCount", 0)),
            )
        return ParsedCompletion(
            text=payload["message"]["content"],
            input_tokens=int(payload.get("prompt_eval_count", 0)),
            output_tokens=int(payload.get("eval_count", 0)),
        )
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError(f"{name} returned an unexpected response shape: {exc!r}") from exc
