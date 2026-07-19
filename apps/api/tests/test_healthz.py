"""Integration test: /healthz reports live db and redis status."""

import httpx

from app import __version__
from app.main import create_app


async def test_healthz_reports_all_dependencies_ok() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["db"] == "ok"
    assert body["redis"] == "ok"
    # git_sha is always present — "unknown" in dev, the real sha in a deploy.
    assert isinstance(body["git_sha"], str) and body["git_sha"]
