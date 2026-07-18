"""arq entrypoint for the self-improvement loop.

The API enqueues "run_loop" with a committed loop_runs row id; the worker
executes the full mine -> propose -> arena -> gate pass with real adapters.
Bulk replays live here, off the request path, by design.
"""

import uuid
from typing import Any

from app.db import get_sessionmaker
from app.kernel import ChatProvider, ProviderName
from app.providers.factory import create_provider
from app.selfharness.loop import execute_loop_run
from app.settings import get_settings


async def run_loop(ctx: dict[str, Any], loop_run_id: str) -> str:
    """arq task: one end-to-end loop pass. Outcomes land on the run row;
    execute_loop_run never raises (a retry could double-promote)."""
    settings = get_settings()

    def provider_factory(name: ProviderName) -> ChatProvider:
        return create_provider(name, settings)

    # Lazy import: fastembed pulls onnxruntime; only the worker pays for it.
    from app.adapters.embedder import FastembedEmbedder

    async with get_sessionmaker()() as session:
        await execute_loop_run(
            uuid.UUID(loop_run_id),
            session=session,
            embedder=FastembedEmbedder(),
            provider_factory=provider_factory,
            judge=create_provider(settings.judge_provider, settings),
        )
    return loop_run_id
