"""Kernel types are frozen and validate their bounds.

The Harness shape mirrors the Prompt-4 mutable-key schema exactly; these tests
lock the bounds so a mode template that validates here is a valid harness seed.
"""

import uuid

import pytest
from pydantic import ValidationError

from app.kernel.types import (
    Chunk,
    ChunkingConfig,
    Document,
    GenerationConfig,
    Harness,
    PromptConfig,
    RetrievalConfig,
    Usage,
)
from tests.fakes import make_harness

HASH = "a" * 64


def test_harness_validates_from_template_shape() -> None:
    harness = make_harness()
    assert isinstance(harness, Harness)
    assert harness.chunking.size == 300
    assert harness.generation.provider == "ollama"
    assert harness.query.rewrite_enabled is False


def test_models_are_frozen() -> None:
    harness = make_harness()
    with pytest.raises(ValidationError):
        harness.chunking = ChunkingConfig(size=10, overlap=0)  # type: ignore[misc]

    doc = Document(filename="a.txt", kind="txt", text="hello")
    with pytest.raises(ValidationError):
        doc.text = "changed"  # type: ignore[misc]


def test_harness_rejects_unknown_keys_at_every_level() -> None:
    """The whitelist is executable: extra keys fail validation, top-level or nested."""
    base = make_harness().model_dump()

    with pytest.raises(ValidationError, match="judge_rubric"):
        Harness.model_validate({**base, "judge_rubric": "evil"})

    nested = {**base, "retrieval": {**base["retrieval"], "secret_boost": 2}}
    with pytest.raises(ValidationError, match="secret_boost"):
        Harness.model_validate(nested)


@pytest.mark.parametrize(("size", "overlap"), [(100, 100), (100, 150), (0, 0), (100, -1)])
def test_chunking_rejects_bad_size_overlap(size: int, overlap: int) -> None:
    with pytest.raises(ValidationError):
        ChunkingConfig(size=size, overlap=overlap)


@pytest.mark.parametrize("temperature", [-0.1, 1.5])
def test_generation_temperature_is_bounded(temperature: float) -> None:
    with pytest.raises(ValidationError):
        GenerationConfig(provider="ollama", model="llama3.2", temperature=temperature)


def test_generation_rejects_unknown_provider() -> None:
    with pytest.raises(ValidationError):
        GenerationConfig.model_validate(
            {"provider": "openai", "model": "gpt", "temperature": 0.0}
        )


def test_prompt_blocks_have_length_caps() -> None:
    with pytest.raises(ValidationError):
        PromptConfig(system_blocks=("x" * 2001,))
    with pytest.raises(ValidationError):
        PromptConfig(system_blocks=("ok",), answer_rules=("x" * 501,))
    with pytest.raises(ValidationError):
        PromptConfig(system_blocks=("",))


def test_prompt_block_counts_are_capped() -> None:
    """Per-block caps alone would still allow unbounded prompt growth."""
    with pytest.raises(ValidationError):
        PromptConfig(system_blocks=("block",) * 21)
    with pytest.raises(ValidationError):
        PromptConfig(system_blocks=("ok",), refusal_rules=("rule",) * 21)


@pytest.mark.parametrize("top_k", [0, 51])
def test_retrieval_top_k_is_bounded(top_k: int) -> None:
    with pytest.raises(ValidationError):
        RetrievalConfig(top_k=top_k, hybrid_alpha=0.0, rerank_enabled=False)


def test_retrieval_hybrid_alpha_is_bounded() -> None:
    with pytest.raises(ValidationError):
        RetrievalConfig(top_k=5, hybrid_alpha=1.5, rerank_enabled=False)


def test_chunk_validates_ord_and_hash() -> None:
    with pytest.raises(ValidationError):
        Chunk(ord=-1, text="x", hash=HASH)
    with pytest.raises(ValidationError):
        Chunk(ord=0, text="x", hash="not-a-sha256")


def test_usage_counts_are_non_negative() -> None:
    with pytest.raises(ValidationError):
        Usage(input_tokens=-1, output_tokens=0, cost_usd=0.0, latency_ms=0)


def test_document_rejects_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        Document.model_validate({"filename": "a.xls", "kind": "xls", "text": "x"})


def test_scored_chunk_roundtrips_ids() -> None:
    from tests.fakes import make_scored_chunk

    chunk_id = uuid.uuid4()
    scored = make_scored_chunk(chunk_id=chunk_id, score=0.75)
    assert scored.chunk_id == chunk_id
    assert scored.score == 0.75
