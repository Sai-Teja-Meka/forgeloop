"""The mutable body: per-workspace versioned harness configuration.

The kernel Harness type is the single source of truth for what the future
self-improvement loop may touch. This package derives the committed JSON
Schema whitelist from it (schema.py), carries the machine-readable inert-knob
sidecar next to that schema, and manages the immutable harness_versions
ledger (service.py) plus key-level diffs between versions (diff.py).
"""

from app.harness.schema import (
    INERT_KNOBS_PATH,
    SCHEMA_PATH,
    build_harness_schema,
    load_inert_knobs,
    render_harness_schema,
    resolve_key,
    schema_leaf_keys,
)

__all__ = [
    "INERT_KNOBS_PATH",
    "SCHEMA_PATH",
    "build_harness_schema",
    "load_inert_knobs",
    "render_harness_schema",
    "resolve_key",
    "schema_leaf_keys",
]
