"""Observability: request-id correlation, the lost-trace counter, and the
token-gated /metrics endpoint. Not marked tribulation — these are always-on
guards and belong in the fast per-commit suite."""

import uuid

import pytest

from app import deps
from app.obs import (
    ALL_COUNTERS,
    COUNTER_TRACES_LOST,
    configure_observability,
    incr_counter,
    read_counters,
)
from app.settings import Settings, get_settings
from tests.conftest import ClientFactory, RagFakes
from tests.fakes import FakeBlobStore, FakeEmbedder


def _org() -> str:
    return f"org_{uuid.uuid4().hex[:12]}"


# ── request-id correlation ───────────────────────────────────────────────────


async def test_response_carries_a_request_id(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    response = await client.post("/workspaces", json={"name": "W", "mode": "docs_qa"})
    assert response.headers["X-Request-Id"]  # minted when absent


async def test_an_inbound_request_id_is_echoed(rag: RagFakes, make_client: ClientFactory) -> None:
    client = make_client(_org())
    rid = "req-" + uuid.uuid4().hex
    response = await client.post(
        "/workspaces", json={"name": "W", "mode": "docs_qa"}, headers={"X-Request-Id": rid}
    )
    assert response.headers["X-Request-Id"] == rid


# ── the lost-trace counter (rider 2) ─────────────────────────────────────────


async def test_counters_start_zero_filled_and_increment() -> None:
    before = await read_counters()
    assert set(before) == set(ALL_COUNTERS)  # every counter present, even at 0
    await incr_counter(COUNTER_TRACES_LOST)
    after = await read_counters()
    assert after[COUNTER_TRACES_LOST] == before[COUNTER_TRACES_LOST] + 1


def test_unknown_counters_are_rejected() -> None:
    import anyio

    with pytest.raises(ValueError, match="unknown counter"):
        anyio.run(incr_counter, "not_a_real_counter")


async def test_a_failed_trace_enqueue_is_counted_not_just_logged(
    rag: RagFakes, make_client: ClientFactory, bypass_app: object
) -> None:
    """A starving miner must be visible: a dropped trace bumps traces_lost."""

    class BrokenQueue:
        async def enqueue(self, job: str, *args: str) -> None:
            raise RuntimeError("redis is down")

    # Ingest still needs the real inline queue; only the trace write breaks.
    # The query route enqueues the trace via the injected enqueuer.
    from app.queue import Enqueuer

    class SplitQueue:
        """Real ingest, broken trace-write — isolates the lost-trace path."""

        def __init__(self) -> None:
            from tests.fakes import InlineEnqueuer

            self._inline = InlineEnqueuer(FakeBlobStore(), FakeEmbedder())

        async def enqueue(self, job: str, *args: str) -> None:
            if job == "write_trace":
                raise RuntimeError("redis is down")
            await self._inline.enqueue(job, *args)

    queue: Enqueuer = SplitQueue()
    bypass_app.dependency_overrides[deps.get_enqueuer] = lambda: queue  # type: ignore[attr-defined]

    client = make_client(_org())
    workspace_id = (
        await client.post("/workspaces", json={"name": "W", "mode": "docs_qa"})
    ).json()["id"]

    before = (await read_counters())[COUNTER_TRACES_LOST]
    answer = await client.post(f"/workspaces/{workspace_id}/query", json={"question": "hi?"})
    assert answer.status_code == 200  # the user's answer is never sacrificed
    after = (await read_counters())[COUNTER_TRACES_LOST]
    assert after == before + 1  # ...but the dropped trace is counted


# ── /metrics: aggregate-only, token-gated ────────────────────────────────────


async def test_metrics_is_open_when_no_token_is_set(
    rag: RagFakes, make_client: ClientFactory
) -> None:
    client = make_client(_org())
    response = await client.get("/metrics")
    assert response.status_code == 200
    body = response.json()
    assert set(body["counters"]) == set(ALL_COUNTERS)
    assert body["trace_loss_alert_threshold"] == 10
    # Aggregate only: no tenant identifiers anywhere in the payload.
    assert "org_" not in response.text and "user_" not in response.text


async def test_metrics_requires_the_token_when_set(
    rag: RagFakes, make_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FORGELOOP_METRICS_TOKEN", "s3cret")
    get_settings.cache_clear()
    try:
        client = make_client(_org())
        assert (await client.get("/metrics")).status_code == 401
        assert (
            await client.get("/metrics", headers={"X-Metrics-Token": "wrong"})
        ).status_code == 401
        assert (
            await client.get("/metrics", headers={"X-Metrics-Token": "s3cret"})
        ).status_code == 200
        assert (
            await client.get("/metrics", headers={"Authorization": "Bearer s3cret"})
        ).status_code == 200
    finally:
        get_settings.cache_clear()


# ── Sentry/OTel opt-in: a no-op when unconfigured ────────────────────────────


def test_observability_init_is_a_noop_without_config() -> None:
    # Neither DSN nor OTLP endpoint set: must not raise, must not require the
    # (uninstalled) SDKs.
    configure_observability(Settings(sentry_dsn=None, otel_exporter_otlp_endpoint=None))


def test_observability_init_warns_but_survives_when_sdk_missing() -> None:
    # DSN set but sentry-sdk not installed (the default here): guarded no-op.
    configure_observability(Settings(sentry_dsn="https://x@example.com/1"))
