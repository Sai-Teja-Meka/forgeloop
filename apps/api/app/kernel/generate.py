"""generate(): one provider call, parameterized entirely by the harness."""

from .errors import KernelError
from .ports import ChatProvider
from .types import Answer, GenerationConfig, Prompt

# Kernel-owned response budget; deliberately NOT a harness key (the Prompt-4
# schema has no max_tokens), so the loop can never propose unbounded outputs.
DEFAULT_MAX_TOKENS = 1024


async def generate(
    provider: ChatProvider,
    prompt: Prompt,
    generation: GenerationConfig,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> Answer:
    if provider.name != generation.provider:
        raise KernelError(
            f"provider mismatch: injected '{provider.name}' but harness "
            f"wants '{generation.provider}'"
        )
    return await provider.complete(
        prompt, model=generation.model, temperature=generation.temperature, max_tokens=max_tokens
    )
