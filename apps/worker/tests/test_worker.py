"""Worker smoke tests."""

from worker.main import WorkerSettings, health_check


async def test_health_check_returns_ok() -> None:
    assert await health_check({}) == "ok"


def test_worker_settings_exposes_health_check() -> None:
    assert health_check in WorkerSettings.functions
