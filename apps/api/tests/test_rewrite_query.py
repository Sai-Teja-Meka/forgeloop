"""rewrite_query(): passthrough when disabled, whitespace-normalize when enabled."""

from app.kernel.rewrite_query import rewrite_query
from tests.fakes import make_harness


def test_disabled_returns_the_query_untouched() -> None:
    harness = make_harness(query={"rewrite_enabled": False})
    query = "  what   is\tthe   answer? "
    assert rewrite_query(query, harness) is query


def test_enabled_collapses_whitespace() -> None:
    harness = make_harness(query={"rewrite_enabled": True})
    assert rewrite_query("  what   is\tthe   answer? ", harness) == "what is the answer?"


def test_enabled_leaves_clean_queries_alone() -> None:
    harness = make_harness(query={"rewrite_enabled": True})
    assert rewrite_query("already clean", harness) == "already clean"
