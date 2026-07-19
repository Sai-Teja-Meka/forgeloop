"""Application settings, loaded from environment variables with the FORGELOOP_ prefix."""

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.kernel.types import ProviderName


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGELOOP_",
        env_file=".env",
        extra="ignore",
    )

    env: str = "dev"
    # Deploy stamp: the image's git sha, surfaced in /healthz and the web
    # footer so a running box is always traceable to a commit. "unknown" in
    # local dev; the Dockerfiles and deploy workflow inject the real value.
    git_sha: str = "unknown"
    database_url: str = "postgresql+asyncpg://forgeloop:forgeloop@localhost:5432/forgeloop"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: list[str] = ["http://localhost:3000"]

    # Clerk: the issuer is the instance's Frontend API URL
    # (e.g. https://your-app.clerk.accounts.dev); JWKS is derived from it.
    clerk_issuer: str | None = None

    # Injects a fake user instead of verifying Clerk JWTs. Local/test only.
    dev_auth_bypass: bool = False

    # --- RAG / LLM ---
    # Global provider/model override; None means each workspace's mode template
    # decides (all shipped templates default to ollama, so dev needs no keys).
    llm_provider: ProviderName | None = None
    llm_model: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    anthropic_api_key: str | None = None
    groq_api_key: str | None = None
    gemini_api_key: str | None = None
    # Local blob store root; relative paths resolve against the process cwd
    # (apps/api for the API server, apps/worker for the worker — keep them on
    # the same absolute path in multi-process setups via the env var).
    blob_dir: Path = Path("var/blobs")

    # Trace retention: the worker's daily cron deletes traces older than this.
    trace_ttl_days: int = 90

    # The evaluator's judge. Both values feed evaluator_config_hash, so
    # changing either makes new reports incomparable with old ones — that is
    # the point, not a bug. Defaults keep dev free and local.
    judge_provider: ProviderName = "ollama"
    judge_model: str = "llama3.2"

    # --- Billing (Stripe) ---
    # All optional: without them the API runs free-plan-only (checkout/portal
    # return 503) and the webhook rejects everything unsigned.
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    stripe_price_pro: str | None = None
    stripe_price_team: str | None = None
    # Where Checkout/Portal send the browser back to.
    web_base_url: str = "http://localhost:3000"

    # --- Observability ---
    # All optional. Sentry/OTel init to no-ops unless both the SDK is installed
    # AND the endpoint is configured (see docs — they are opt-in extras).
    sentry_dsn: str | None = None
    otel_exporter_otlp_endpoint: str | None = None
    service_name: str = "forgeloop-api"
    # /metrics is exempt from the USER-auth wall (it serves aggregate counters,
    # never tenant data), but not from all auth: when set, callers must present
    # this token. Unset means open — production MUST set it or firewall /metrics.
    metrics_token: str | None = None
    # Lost traces above this many in a window is the alert condition (docs/perf).
    trace_loss_alert_threshold: int = 10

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

    @model_validator(mode="after")
    def _refuse_canned_in_production(self) -> "Settings":
        # The canned provider is deterministic dev/test scaffolding; a
        # production box configured to use it would silently serve fake
        # answers. Fail to START, symmetric with the auth-bypass tripwire
        # (the factory refuses it too — defense in depth).
        if self.env == "production" and "canned" in (self.llm_provider, self.judge_provider):
            raise ValueError(
                "the 'canned' provider is dev/test only and must not be selected when "
                "ENV=production (FORGELOOP_LLM_PROVIDER / FORGELOOP_JUDGE_PROVIDER)"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
