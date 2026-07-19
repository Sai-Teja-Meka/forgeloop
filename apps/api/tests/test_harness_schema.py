"""The committed harness JSON Schema is DERIVED — drift fails CI here.

Also proves the inert-knob sidecar (harness.inert.json) stays machine-readable
and truthful: every key it names resolves into the schema, and conditional
entries reference real enum values.
"""

import json
from typing import Any

import pytest

from app.harness import (
    INERT_KNOBS_PATH,
    SCHEMA_PATH,
    load_inert_knobs,
    render_harness_schema,
    resolve_key,
    schema_leaf_keys,
)
from app.harness.schema import InertCondition


def _committed_schema() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return data


def test_committed_schema_matches_derivation_byte_for_byte() -> None:
    """The regeneration contract: kernel Harness type is the single source of
    truth. If this fails, run `uv run python scripts/gen_harness_schema.py`
    and commit the result — never hand-edit the schema file."""
    assert SCHEMA_PATH.read_bytes() == render_harness_schema().encode("utf-8")


def test_every_object_in_the_schema_forbids_additional_properties() -> None:
    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False, f"open object: {node}"
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(_committed_schema())


@pytest.mark.parametrize(
    ("key", "constraints"),
    [
        ("chunking.size", {"minimum": 1, "maximum": 2000}),
        ("retrieval.top_k", {"minimum": 1, "maximum": 50}),
        ("retrieval.hybrid_alpha", {"minimum": 0.0, "maximum": 1.0}),
        ("generation.temperature", {"minimum": 0.0, "maximum": 1.0}),
        ("generation.model", {"minLength": 1, "maxLength": 100}),
        ("prompt.system_blocks", {"minItems": 1, "maxItems": 20}),
        ("prompt.answer_rules", {"maxItems": 20}),
        ("prompt.refusal_rules", {"maxItems": 20}),
    ],
)
def test_safety_bounds_are_pinned(key: str, constraints: dict[str, Any]) -> None:
    node = resolve_key(_committed_schema(), key)
    for name, expected in constraints.items():
        assert node.get(name) == expected, f"{key}: expected {name}={expected}, got {node}"


def test_prompt_block_length_caps_are_pinned() -> None:
    schema = _committed_schema()
    assert resolve_key(schema, "prompt.system_blocks")["items"]["maxLength"] == 2000
    assert resolve_key(schema, "prompt.answer_rules")["items"]["maxLength"] == 500
    assert resolve_key(schema, "prompt.refusal_rules")["items"]["maxLength"] == 500


def test_provider_enum_is_pinned() -> None:
    node = resolve_key(_committed_schema(), "generation.provider")
    assert node["enum"] == ["anthropic", "groq", "gemini", "ollama", "canned"]


def test_sidecar_lists_exactly_the_v1_inert_knobs() -> None:
    knobs = load_inert_knobs()
    assert knobs.schema_file == SCHEMA_PATH.name
    by_key = {knob.key: knob.inert_when for knob in knobs.inert_keys}
    assert by_key == {
        "query.rewrite_enabled": "always",
        "retrieval.rerank_enabled": "always",
        "retrieval.hybrid_alpha": "always",
        "generation.temperature": InertCondition(
            key="generation.provider", equals="anthropic"
        ),
    }


def test_applies_at_covers_exactly_the_schema_leaf_keys() -> None:
    """Every whitelisted key must be classified ingest-time or query-time;
    adding a key to the kernel Harness forces classifying it here."""
    knobs = load_inert_knobs()
    assert set(knobs.applies_at) == schema_leaf_keys(_committed_schema())


def test_chunking_keys_are_ingest_time_everything_else_query_time() -> None:
    """chunking.* is temporally inert for a query-replay arena: it applies at
    ingest, so replaying queries against an already-ingested corpus can never
    observe a chunking change. The proposer must exclude ingest-time keys
    until the arena supports shadow re-ingestion."""
    knobs = load_inert_knobs()
    ingest_keys = {key for key, when in knobs.applies_at.items() if when == "ingest"}
    assert ingest_keys == {"chunking.size", "chunking.overlap"}


def test_inert_entries_agree_with_the_applies_at_map() -> None:
    knobs = load_inert_knobs()
    for knob in knobs.inert_keys:
        assert knob.applies_at == knobs.applies_at[knob.key], knob.key


def test_sidecar_keys_resolve_into_the_schema() -> None:
    """An inert entry naming a key outside the whitelist would be a lie."""
    schema = _committed_schema()
    for knob in load_inert_knobs().inert_keys:
        resolve_key(schema, knob.key)  # KeyError = sidecar names a ghost key
        if isinstance(knob.inert_when, InertCondition):
            condition_node = resolve_key(schema, knob.inert_when.key)
            assert knob.inert_when.equals in condition_node["enum"]
        assert knob.reason, f"{knob.key}: inert entries must explain themselves"


def test_sidecar_sits_next_to_the_schema() -> None:
    assert INERT_KNOBS_PATH.parent == SCHEMA_PATH.parent
    assert INERT_KNOBS_PATH.exists() and SCHEMA_PATH.exists()
