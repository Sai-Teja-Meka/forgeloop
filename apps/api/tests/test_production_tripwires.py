"""Production tripwires FIRE — asserted, never assumed (Prompt 11 amendment 2).

FORGELOOP_ENV=production must refuse dev conveniences that would silently
weaken a real deployment: the auth bypass and the deterministic canned
provider. The deploy runbooks run the same assertions as a smoke step.
"""

import pytest
from pydantic import ValidationError

from app.providers.factory import ProviderNotConfiguredError, create_provider
from app.settings import Settings


def test_production_refuses_dev_auth_bypass() -> None:
    Settings(env="production", dev_auth_bypass=False)  # fine
    with pytest.raises(ValidationError, match="DEV_AUTH_BYPASS"):
        Settings(env="production", dev_auth_bypass=True)


def test_production_refuses_canned_as_llm_provider() -> None:
    Settings(env="dev", llm_provider="canned")  # fine outside production
    with pytest.raises(ValidationError, match="canned"):
        Settings(env="production", llm_provider="canned")


def test_production_refuses_canned_as_judge_provider() -> None:
    with pytest.raises(ValidationError, match="canned"):
        Settings(env="production", judge_provider="canned")


def test_a_real_production_config_starts() -> None:
    settings = Settings(
        env="production",
        git_sha="abc1234",
        llm_provider="anthropic",
        judge_provider="anthropic",
        anthropic_api_key="sk-test",
    )
    assert settings.env == "production"
    assert settings.git_sha == "abc1234"


def test_factory_also_refuses_canned_in_production() -> None:
    """Defense in depth: even if settings were bypassed, the factory won't
    construct the canned provider in production."""
    production = Settings(env="production", dev_auth_bypass=False)
    with pytest.raises(ProviderNotConfiguredError, match="production"):
        create_provider("canned", production)
