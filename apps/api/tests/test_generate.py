"""generate(): delegates to the ChatProvider with the harness generation config."""

import pytest

from app.kernel.errors import KernelError
from app.kernel.generate import DEFAULT_MAX_TOKENS, generate
from app.kernel.types import GenerationConfig, Prompt
from tests.fakes import FakeProvider

PROMPT = Prompt(system="be brief", user="question")


async def test_delegates_model_temperature_and_max_tokens() -> None:
    provider = FakeProvider("fine [1]", name="ollama")
    config = GenerationConfig(provider="ollama", model="llama3.2", temperature=0.3)
    result = await generate(provider, PROMPT, config)
    assert result.text == "fine [1]"
    assert provider.calls == [
        {
            "prompt": PROMPT,
            "model": "llama3.2",
            "temperature": 0.3,
            "max_tokens": DEFAULT_MAX_TOKENS,
        }
    ]


async def test_provider_name_mismatch_is_a_misassembly_error() -> None:
    provider = FakeProvider(name="groq")
    config = GenerationConfig(provider="ollama", model="llama3.2", temperature=0.0)
    with pytest.raises(KernelError, match="mismatch"):
        await generate(provider, PROMPT, config)
