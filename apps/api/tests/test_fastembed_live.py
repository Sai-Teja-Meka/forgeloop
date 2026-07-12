"""Live fastembed test — opt-in because the first run downloads the ONNX model."""

import os

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("FORGELOOP_TEST_FASTEMBED"),
    reason="set FORGELOOP_TEST_FASTEMBED=1 to exercise the real embedding model",
)


async def test_real_model_dimension_and_determinism() -> None:
    from app.adapters.embedder import FastembedEmbedder

    embedder = FastembedEmbedder()
    [first] = await embedder.embed(["the harbor is quiet tonight"])
    [second] = await embedder.embed(["the harbor is quiet tonight"])
    assert len(first) == embedder.dim == 384
    assert first == second
