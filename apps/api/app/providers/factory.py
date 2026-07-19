"""create_provider(): per-workspace provider selection with explicit configuration.

Settings are passed in — the factory never reads the environment itself.
"""

from functools import lru_cache

import httpx

from app.kernel.ports import ChatProvider
from app.kernel.types import ProviderName
from app.providers.canned import CannedProvider
from app.providers.http import HttpChatProvider
from app.settings import Settings


class ProviderNotConfiguredError(RuntimeError):
    """A hosted provider was selected but its API key is missing."""


@lru_cache(maxsize=1)
def _shared_client() -> httpx.AsyncClient:
    # One pooled client per process; generous read timeout for slow local models.
    return httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))


def create_provider(
    name: ProviderName,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> ChatProvider:
    if name == "canned":
        # Deterministic dev/test provider; refused in production, same
        # tripwire doctrine as the auth bypass.
        if settings.env == "production":
            raise ProviderNotConfiguredError(
                "provider 'canned' is a dev/test provider and is not available in production"
            )
        return CannedProvider()
    keys: dict[ProviderName, str | None] = {
        "anthropic": settings.anthropic_api_key,
        "groq": settings.groq_api_key,
        "gemini": settings.gemini_api_key,
        "ollama": None,
    }
    api_key = keys[name]
    if name != "ollama" and not api_key:
        raise ProviderNotConfiguredError(
            f"provider '{name}' is not configured (missing API key)"
        )
    return HttpChatProvider(
        name,
        api_key=api_key,
        ollama_base_url=settings.ollama_base_url,
        client=client if client is not None else _shared_client(),
    )
