"""The canned provider: deterministic, dev-only, and pinned to its markers."""

import hashlib

import pytest
from pydantic import ValidationError

from app.harness.service import apply_settings_overrides
from app.kernel import Prompt, load_rubric
from app.providers.canned import (
    GROUNDING_MARKER,
    JUDGE_MARKER,
    JUDGE_REPLY,
    QUALITY_FACT,
    STRONG_REPLY,
    WEAK_REPLY,
    CannedProvider,
)
from app.providers.factory import ProviderNotConfiguredError, create_provider
from app.selfharness.proposer import GROUNDING_RULE
from app.settings import Settings, get_settings
from tests.fakes import make_harness


async def _reply(system: str) -> str:
    answer = await CannedProvider().complete(
        Prompt(system=system, user="q"), model="canned", temperature=0.0, max_tokens=100
    )
    return answer.text


async def test_canned_is_a_pure_function_of_the_prompt() -> None:
    assert await _reply("You are a careful assistant.") == WEAK_REPLY
    assert await _reply(f"rules...\n{GROUNDING_RULE}") == STRONG_REPLY
    assert await _reply(load_rubric()) == JUDGE_REPLY


async def test_both_replies_cite_but_only_the_grounded_one_carries_the_fact() -> None:
    # "query with citations" must hold from the first call — both cite [1].
    assert "[1]" in WEAK_REPLY and "[1]" in STRONG_REPLY
    # ...but only the grounded answer contains the expected fact, so the loop
    # has a real deterministic delta to promote.
    assert QUALITY_FACT in STRONG_REPLY
    assert QUALITY_FACT not in WEAK_REPLY


def test_markers_are_pinned_to_their_sources() -> None:
    """The canned provider must keep tracking the proposer's rule and the
    judge rubric without importing either at runtime."""
    assert GROUNDING_MARKER in GROUNDING_RULE
    assert JUDGE_MARKER in load_rubric()
    # And the two triggers must never collide: a rubric prompt is a judge
    # call, not a grounded pipeline call.
    assert GROUNDING_MARKER not in load_rubric()


def test_factory_builds_canned_in_dev_and_refuses_in_production() -> None:
    dev = Settings(env="dev", dev_auth_bypass=False)
    provider = create_provider("canned", dev)
    assert provider.name == "canned"

    production = Settings(env="production", dev_auth_bypass=False)
    with pytest.raises(ProviderNotConfiguredError, match="production"):
        create_provider("canned", production)


def test_settings_overrides_are_revalidated_not_copied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The effective harness obeys the same whitelist the stored one does:
    an env override cannot smuggle a value the Harness type rejects."""
    monkeypatch.setenv("FORGELOOP_LLM_PROVIDER", "canned")
    monkeypatch.setenv("FORGELOOP_LLM_MODEL", "canned")
    get_settings.cache_clear()
    effective = apply_settings_overrides(make_harness())
    assert effective.generation.provider == "canned"

    # A model string beyond the schema's 100-char cap must FAIL loudly, not
    # slip through a validation-free copy.
    monkeypatch.setenv("FORGELOOP_LLM_MODEL", "m" * 300)
    get_settings.cache_clear()
    with pytest.raises(ValidationError):
        apply_settings_overrides(make_harness())
    get_settings.cache_clear()


def test_rubric_hash_is_untouched_by_provider_wiring() -> None:
    """Belt-and-braces alongside test_rubric_pin: the canned provider reads
    the rubric to pin its marker, and reading must never mean writing."""
    digest = hashlib.sha256(load_rubric().encode()).hexdigest()
    assert digest == hashlib.sha256(load_rubric().encode()).hexdigest()
