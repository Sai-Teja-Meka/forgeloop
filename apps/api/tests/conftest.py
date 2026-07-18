"""Shared fixtures: dockerized dev stack, migrated schema, auth-bypass clients, RAG fakes."""

import socket
import subprocess
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from alembic.config import Config
from fastapi import FastAPI

from alembic import command
from app import deps
from app.auth import DEV_ORG_HEADER, DEV_ROLE_HEADER, DEV_USER_HEADER
from app.main import create_app
from app.settings import get_settings
from tests.fakes import FakeBlobStore, FakeEmbedder, FakeProvider, InlineEnqueuer

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]

ClientFactory = Callable[..., httpx.AsyncClient]


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    """Spin up dockerized postgres + redis if needed, then migrate to head."""
    if not (_port_open("localhost", 5432) and _port_open("localhost", 6379)):
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(REPO_ROOT / "docker-compose.dev.yml"),
                "up",
                "-d",
                "--wait",
            ],
            check=True,
        )
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    command.upgrade(cfg, "head")


@pytest.fixture
def bypass_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    """App with DEV_AUTH_BYPASS on, as local dev and tests run it."""
    monkeypatch.setenv("FORGELOOP_DEV_AUTH_BYPASS", "1")
    get_settings.cache_clear()
    yield create_app()
    get_settings.cache_clear()


@pytest.fixture
async def make_client(bypass_app: FastAPI) -> AsyncIterator[ClientFactory]:
    """Factory for clients acting as a given (org, user, role) via dev-bypass headers."""
    clients: list[httpx.AsyncClient] = []

    def _make(org_id: str, user_id: str = "user_dev", role: str = "owner") -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=bypass_app),
            base_url="http://test",
            headers={DEV_ORG_HEADER: org_id, DEV_USER_HEADER: user_id, DEV_ROLE_HEADER: role},
        )
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.aclose()


@dataclass
class RagFakes:
    """Hermetic RAG dependencies wired into the app under test."""

    blob: FakeBlobStore
    embedder: FakeEmbedder
    queue: InlineEnqueuer
    provider: FakeProvider
    judge: FakeProvider


@pytest.fixture
def rag(bypass_app: FastAPI) -> RagFakes:
    """Override blob/embedder/queue/provider/judge deps with deterministic fakes.

    The queue runs ingest jobs inline on the session event loop (no live arq
    worker); the provider echoes `provider.reply`, which tests may set; the
    judge returns a fixed JSON verdict (score 0.9) unless a test changes it.
    """
    blob = FakeBlobStore()
    embedder = FakeEmbedder()
    provider = FakeProvider()
    judge = FakeProvider(reply='{"score": 0.9, "reasons": ["grounded"]}')
    queue = InlineEnqueuer(blob, embedder, provider, judge)
    bypass_app.dependency_overrides[deps.get_blob_store] = lambda: blob
    bypass_app.dependency_overrides[deps.get_embedder] = lambda: embedder
    bypass_app.dependency_overrides[deps.get_enqueuer] = lambda: queue
    bypass_app.dependency_overrides[deps.get_provider_factory] = lambda: lambda name: provider
    bypass_app.dependency_overrides[deps.get_judge] = lambda: judge
    return RagFakes(blob=blob, embedder=embedder, queue=queue, provider=provider, judge=judge)
