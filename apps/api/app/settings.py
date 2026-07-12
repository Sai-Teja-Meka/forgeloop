"""Application settings, loaded from environment variables with the FORGELOOP_ prefix."""

from functools import lru_cache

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


@lru_cache
def get_settings() -> Settings:
    return Settings()
