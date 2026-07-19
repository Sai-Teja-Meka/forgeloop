"""Override-friendly FastAPI dependencies for RAG infrastructure.

Tests replace these via app.dependency_overrides; routes never construct
adapters directly.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends

from app.adapters.blob import BlobStore, LocalBlobStore
from app.billing.stripe_gateway import LiveStripeGateway, StripeGateway
from app.kernel.ports import ChatProvider, Embedder
from app.kernel.types import ProviderName
from app.providers.factory import create_provider
from app.queue import ArqEnqueuer, Enqueuer
from app.settings import get_settings

ProviderFactory = Callable[[ProviderName], ChatProvider]

# A factory, not an instance: construction validates configuration and must
# raise inside the route's try (503), never during dependency resolution (500).
StripeGatewayFactory = Callable[[], StripeGateway]

# Fetches a URL under the SSRF guards, returning the body bytes.
UrlFetcher = Callable[[str], Awaitable[bytes]]


def get_embedder() -> Embedder:
    # Lazy import: fastembed pulls onnxruntime; load it only when a route
    # actually needs embeddings (tests override this dependency entirely).
    from app.adapters.embedder import FastembedEmbedder

    return FastembedEmbedder()


def get_blob_store() -> BlobStore:
    return LocalBlobStore(get_settings().blob_dir)


def get_enqueuer() -> Enqueuer:
    return ArqEnqueuer()


def get_provider_factory() -> ProviderFactory:
    def factory(name: ProviderName) -> ChatProvider:
        return create_provider(name, get_settings())

    return factory


def get_judge() -> ChatProvider:
    """The evaluator's judge provider. A separate dependency from the pipeline
    provider factory so tests (and later, config) can vary them independently."""
    return create_provider(get_settings().judge_provider, get_settings())


def get_stripe_gateway_factory() -> StripeGatewayFactory:
    return lambda: LiveStripeGateway(get_settings())


def get_url_fetcher() -> "UrlFetcher":
    # Indirected through a dep so the SSRF-guarded network call is overridable
    # in tests (which assert the guard itself directly, hermetically).
    from app.fetchguard import fetch_url

    return fetch_url


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]
BlobStoreDep = Annotated[BlobStore, Depends(get_blob_store)]
EnqueuerDep = Annotated[Enqueuer, Depends(get_enqueuer)]
ProviderFactoryDep = Annotated[ProviderFactory, Depends(get_provider_factory)]
JudgeDep = Annotated[ChatProvider, Depends(get_judge)]
StripeGatewayDep = Annotated[StripeGatewayFactory, Depends(get_stripe_gateway_factory)]
UrlFetcherDep = Annotated[UrlFetcher, Depends(get_url_fetcher)]
