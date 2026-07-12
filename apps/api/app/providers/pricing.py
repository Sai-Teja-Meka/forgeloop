"""Static price table: USD per 1M tokens (input, output).

Estimates as of 2026-07 — update alongside model changes. Unknown models and
all local ollama models cost 0.
"""

PRICES: dict[str, tuple[float, float]] = {
    "anthropic:claude-opus-4-8": (5.00, 25.00),
    "anthropic:claude-sonnet-5": (3.00, 15.00),
    "anthropic:claude-haiku-4-5": (1.00, 5.00),
    "groq:llama-3.3-70b-versatile": (0.59, 0.79),
    "gemini:gemini-2.0-flash": (0.10, 0.40),
}


def cost_usd(provider: str, model: str, input_tokens: int, output_tokens: int) -> float:
    rate_in, rate_out = PRICES.get(f"{provider}:{model}", (0.0, 0.0))
    return (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000
