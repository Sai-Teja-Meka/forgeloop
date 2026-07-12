"""Mode templates: the five ragai modes, schema-checked forever.

Every YAML in app/modes/ must validate as a kernel Harness — that is what lets
Prompt 4 seed harness_versions v1 from a template verbatim.
"""

import pytest

from app.kernel.types import Harness
from app.modes import UnknownModeError, available_modes, load_mode

EXPECTED_MODES = {
    "codebase_assistant",
    "docs_qa",
    "knowledge_base",
    "news_summarizer",
    "product_catalog",
}


def test_the_five_ragai_modes_ship() -> None:
    assert available_modes() == frozenset(EXPECTED_MODES)


@pytest.mark.parametrize("name", sorted(EXPECTED_MODES))
def test_every_template_validates_as_a_harness(name: str) -> None:
    harness = load_mode(name)
    assert isinstance(harness, Harness)
    # Dev-first: every shipped template runs keyless on local ollama.
    assert harness.generation.provider == "ollama"
    # Inert knobs ship disabled (see CLAUDE.md field notes).
    assert harness.query.rewrite_enabled is False
    assert harness.retrieval.rerank_enabled is False
    assert harness.retrieval.hybrid_alpha == 0.0


def test_docs_qa_defaults() -> None:
    harness = load_mode("docs_qa")
    assert harness.chunking.size == 300
    assert harness.chunking.overlap == 50
    assert harness.retrieval.top_k == 5


def test_templates_differ_where_it_matters() -> None:
    assert load_mode("codebase_assistant").generation.temperature == 0.0
    assert load_mode("news_summarizer").retrieval.top_k > load_mode("docs_qa").retrieval.top_k
    assert load_mode("product_catalog").chunking.size < load_mode("docs_qa").chunking.size


def test_unknown_mode_raises() -> None:
    with pytest.raises(UnknownModeError):
        load_mode("no_such_mode")


def test_loader_is_cached() -> None:
    assert load_mode("docs_qa") is load_mode("docs_qa")
