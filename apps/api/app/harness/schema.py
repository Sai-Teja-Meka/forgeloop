"""Harness JSON Schema — derived, never hand-written.

The kernel Harness type is the single source of truth. build_harness_schema()
derives the whitelist schema from Harness.model_json_schema() and tightens it;
the canonical rendering is committed at harness.schema.json so external
consumers (the Prompt-7 proposer, CI, humans) read a plain file instead of
importing Python. test_harness_schema.py pins the committed file to the
derivation byte-for-byte, so schema drift fails CI.

Next to the schema lives harness.inert.json: machine-readable metadata naming
the keys that are currently inert (globally, or under a condition such as
provider == anthropic). The proposer must consume it and never propose changes
to a key while its condition holds.
"""

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.kernel.types import Harness

HARNESS_DIR = Path(__file__).parent
SCHEMA_PATH = HARNESS_DIR / "harness.schema.json"
INERT_KNOBS_PATH = HARNESS_DIR / "harness.inert.json"

_DIALECT = "https://json-schema.org/draft/2020-12/schema"


def _forbid_additional_properties(node: Any) -> None:
    """Recursively pin additionalProperties: false on every object schema."""
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            node["additionalProperties"] = False
        for value in node.values():
            _forbid_additional_properties(value)
    elif isinstance(node, list):
        for item in node:
            _forbid_additional_properties(item)


def build_harness_schema() -> dict[str, Any]:
    """Derive the whitelist schema from the kernel Harness type and tighten it.

    Bounds and length caps ride along from the type's Field constraints; the
    only additions are the schema dialect and a belt-and-braces sweep forcing
    additionalProperties: false on every object node (extra="forbid" already
    emits it — the sweep guarantees no future nested model forgets).
    """
    derived = Harness.model_json_schema()
    _forbid_additional_properties(derived)
    return {"$schema": _DIALECT, **derived}


def render_harness_schema() -> str:
    """Canonical serialization: sorted keys, two-space indent, trailing newline."""
    return json.dumps(build_harness_schema(), indent=2, sort_keys=True) + "\n"


def write_harness_schema() -> None:
    SCHEMA_PATH.write_text(render_harness_schema(), encoding="utf-8", newline="\n")


AppliesAt = Literal["ingest", "query"]


class InertCondition(BaseModel, frozen=True, extra="forbid"):
    """`key == equals` — while true, the knob it guards is inert."""

    key: str
    equals: str


class InertKnob(BaseModel, frozen=True, extra="forbid"):
    """One schema key the proposer must not touch while `inert_when` holds."""

    key: str
    applies_at: AppliesAt
    # "always" for globally inert keys, or the condition under which the key
    # has no effect (e.g. temperature when provider == anthropic).
    inert_when: InertCondition | Literal["always"]
    reason: str


class InertKnobs(BaseModel, frozen=True, extra="forbid"):
    schema_file: str = Field(alias="schema")
    # Exhaustive over the schema's leaf keys. "ingest"-time keys (chunking.*)
    # are temporally inert for a query-replay arena: it re-runs queries
    # against an already-ingested corpus, so it can never observe their
    # effect. The proposer must exclude them until the arena supports shadow
    # re-ingestion under a candidate harness.
    applies_at: dict[str, AppliesAt]
    inert_keys: tuple[InertKnob, ...]


def load_inert_knobs() -> InertKnobs:
    raw = json.loads(INERT_KNOBS_PATH.read_text(encoding="utf-8"))
    raw.pop("$comment", None)
    return InertKnobs.model_validate(raw)


def schema_leaf_keys(schema: dict[str, Any]) -> set[str]:
    """Every dotted leaf key the schema whitelists (e.g. "retrieval.top_k")."""

    def walk(node: dict[str, Any], prefix: str, defs: dict[str, Any]) -> set[str]:
        while "$ref" in node:
            node = defs[node["$ref"].removeprefix("#/$defs/")]
        properties: dict[str, Any] = node.get("properties", {})
        if not properties:
            return {prefix}
        keys: set[str] = set()
        for name, child in properties.items():
            path = f"{prefix}.{name}" if prefix else name
            keys |= walk(child, path, defs)
        return keys

    return walk(schema, "", schema.get("$defs", {}))


def resolve_key(schema: dict[str, Any], dotted_key: str) -> dict[str, Any]:
    """Resolve a dotted key like "retrieval.top_k" to its property schema.

    Follows local $refs into $defs. Raises KeyError when the path does not
    exist — the sidecar test uses this to prove every inert key is real.
    """
    defs: dict[str, Any] = schema.get("$defs", {})
    node: dict[str, Any] = schema
    for part in dotted_key.split("."):
        while "$ref" in node:
            ref = node["$ref"]
            prefix = "#/$defs/"
            if not ref.startswith(prefix):
                raise KeyError(f"non-local $ref {ref!r} while resolving {dotted_key!r}")
            node = defs[ref.removeprefix(prefix)]
        node = node["properties"][part]
    return node
