"""Observability: request-id correlation, opt-in Sentry/OTel, and the metrics
counters that make a starving loop visible.

Sentry and OpenTelemetry are OPT-IN: init is a no-op unless the SDK is both
installed and configured, so `make verify` neither needs nor pays for them.
The always-on parts — request-id threading and the Redis-backed counters —
carry no external dependency.

The counters are AGGREGATE ONLY: process-wide totals, never keyed by org,
user, or workspace. `/metrics` exposes them; nothing tenant-identifying ever
enters them (rider 2 + the metrics-endpoint privacy rule).
"""

import uuid
from contextvars import ContextVar
from typing import Any, cast

import redis.asyncio as aioredis
import structlog

from app.settings import Settings, get_settings

log = structlog.get_logger()

# The correlation id for the current request/job, bound into structlog
# contextvars so every log line carries it automatically.
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# Counter names are a closed vocabulary — the error/■metric taxonomy. Adding
# one here is deliberate; /metrics reports exactly these.
COUNTER_TRACES_WRITTEN = "traces_written_total"
COUNTER_TRACES_LOST = "traces_lost_total"
COUNTER_LOOP_RUNS_STARTED = "loop_runs_started_total"
COUNTER_UPLOADS_REJECTED = "uploads_rejected_total"
COUNTER_FETCHES_BLOCKED = "fetches_blocked_total"

ALL_COUNTERS = (
    COUNTER_TRACES_WRITTEN,
    COUNTER_TRACES_LOST,
    COUNTER_LOOP_RUNS_STARTED,
    COUNTER_UPLOADS_REJECTED,
    COUNTER_FETCHES_BLOCKED,
)

_METRICS_KEY = "forgeloop:metrics"


def new_request_id() -> str:
    return uuid.uuid4().hex


def bind_request_id(request_id: str) -> None:
    """Set the correlation id for the current context (request or arq job)."""
    _request_id.set(request_id)
    structlog.contextvars.bind_contextvars(request_id=request_id)


def current_request_id() -> str | None:
    return _request_id.get()


_client: "aioredis.Redis | None" = None


def _redis() -> "aioredis.Redis":
    global _client
    if _client is None:
        _client = aioredis.from_url(get_settings().redis_url)  # type: ignore[no-untyped-call]
    return _client


async def incr_counter(name: str, amount: int = 1) -> None:
    """Bump an aggregate counter. Best-effort: a metrics write must never
    break the path it instruments (a lost trace is bad; a crash is worse)."""
    if name not in ALL_COUNTERS:
        raise ValueError(f"unknown counter {name!r}")
    try:
        await cast("Any", _redis().hincrby(_METRICS_KEY, name, amount))
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("metrics.incr_failed", counter=name, error=str(exc))


async def read_counters() -> dict[str, int]:
    """All counters as plain ints, zero-filled — the /metrics payload."""
    try:
        raw = await cast("Any", _redis().hgetall(_METRICS_KEY))
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("metrics.read_failed", error=str(exc))
        raw = {}
    decoded = {
        (k.decode() if isinstance(k, bytes) else k): int(v) for k, v in raw.items()
    }
    return {name: decoded.get(name, 0) for name in ALL_COUNTERS}


def configure_observability(settings: Settings | None = None) -> None:
    """Init Sentry and OTel if (and only if) configured AND installed.

    Both are opt-in extras; absence is a silent no-op so the default dev and
    CI paths carry no external dependency.
    """
    settings = settings or get_settings()
    _init_sentry(settings)
    _init_otel(settings)


def _init_sentry(settings: Settings) -> None:
    if not settings.sentry_dsn:
        return
    try:
        import sentry_sdk
    except ImportError:
        log.warning("sentry.not_installed", hint="pip install sentry-sdk to enable")
        return
    sentry_sdk.init(dsn=settings.sentry_dsn, traces_sample_rate=0.1, environment=settings.env)
    log.info("sentry.enabled", service=settings.service_name)


def _init_otel(settings: Settings) -> None:
    if not settings.otel_exporter_otlp_endpoint:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        log.warning("otel.not_installed", hint="install the opentelemetry extras to enable")
        return
    provider = TracerProvider(resource=Resource.create({"service.name": settings.service_name}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint))
    )
    trace.set_tracer_provider(provider)
    log.info("otel.enabled", service=settings.service_name)
