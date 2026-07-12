"""rewrite_query(): no-op passthrough when disabled.

INERT knob (v1): the enabled branch is only deterministic whitespace
normalization, not true LLM rewriting (see CLAUDE.md field notes). The
self-improvement loop must not propose rewrite_enabled until a real
implementation lands.
"""

from .types import Harness


def rewrite_query(query: str, harness: Harness) -> str:
    if not harness.query.rewrite_enabled:
        return query
    return " ".join(query.split())
