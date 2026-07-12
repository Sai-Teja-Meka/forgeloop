"""Application settings, loaded from environment variables with the FORGELOOP_ prefix."""

from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGELOOP_",
        env_file=".env",
        extra="ignore",
    )

    env: str = "dev"
    database_url: str = "postgresql+asyncpg://forgeloop:forgeloop@localhost:5432/forgeloop"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: list[str] = ["http://localhost:3000"]

    # Clerk: the issuer is the instance's Frontend API URL
    # (e.g. https://your-app.clerk.accounts.dev); JWKS is derived from it.
    clerk_issuer: str | None = None

    # Injects a fake user instead of verifying Clerk JWTs. Local/test only.
    dev_auth_bypass: bool = False

    @property
    def clerk_jwks_url(self) -> str | None:
        if self.clerk_issuer is None:
            return None
        return f"{self.clerk_issuer.rstrip('/')}/.well-known/jwks.json"

    @model_validator(mode="after")
    def _refuse_bypass_in_production(self) -> "Settings":
        if self.dev_auth_bypass and self.env == "production":
            raise ValueError("FORGELOOP_DEV_AUTH_BYPASS must not be enabled when ENV=production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
